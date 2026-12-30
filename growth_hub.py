from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import db
import premium_hub


ALLOWED_DIALER_OUTCOMES = {
    "no_answer",
    "interested",
    "meeting_booked",
    "won",
    "unsubscribed",
}

_PLAYBOOK_TRACK_COLS = {
    ("A", "sent"): "a_sent",
    ("A", "reply"): "a_replies",
    ("A", "win"): "a_wins",
    ("B", "sent"): "b_sent",
    ("B", "reply"): "b_replies",
    ("B", "win"): "b_wins",
}


def _rate(num: int, den: int) -> float:
    return round((num / den) * 100.0, 1) if den > 0 else 0.0


def _serialize_playbook(row: Any) -> Dict[str, Any]:
    d = dict(row)
    a_sent = int(d.get("a_sent") or 0)
    a_rep = int(d.get("a_replies") or 0)
    a_win = int(d.get("a_wins") or 0)
    b_sent = int(d.get("b_sent") or 0)
    b_rep = int(d.get("b_replies") or 0)
    b_win = int(d.get("b_wins") or 0)
    a_rep_rate = _rate(a_rep, a_sent)
    a_win_rate = _rate(a_win, a_sent)
    b_rep_rate = _rate(b_rep, b_sent)
    b_win_rate = _rate(b_win, b_sent)
    winner = "insufficient"
    if (a_sent >= 3 or b_sent >= 3) and (d.get("script_b") or "").strip():
        score_a = (a_win_rate * 2.0) + a_rep_rate
        score_b = (b_win_rate * 2.0) + b_rep_rate
        if abs(score_a - score_b) < 0.5:
            winner = "tie"
        else:
            winner = "A" if score_a > score_b else "B"
    d.update(
        {
            "a_sent": a_sent,
            "a_replies": a_rep,
            "a_wins": a_win,
            "b_sent": b_sent,
            "b_replies": b_rep,
            "b_wins": b_win,
            "a_reply_rate": a_rep_rate,
            "a_win_rate": a_win_rate,
            "b_reply_rate": b_rep_rate,
            "b_win_rate": b_win_rate,
            "winner": winner,
        }
    )
    return d


def _build_default_wa_greeting(name: str, extra: str) -> str:
    first = (name or "").strip().split(" ")[0] or "bonjour"
    return f"Bonjour {first} 👋 {extra}".strip()


# ---------------------------------------------------------------------------
# 1. POWER DIALER / FILE DE RELANCE RAPIDE
# ---------------------------------------------------------------------------

def get_dialer_queue(
    workspace_id: int = 1,
    tag: str = "",
    status: str = "",
    min_score: int = 0,
    stale_days: int = 0,
    search: str = "",
    only_with_phone: bool = False,
    limit: int = 50,
) -> Dict[str, Any]:
    """Load prioritized contacts queue for fast 1-by-1 closing."""
    limit = max(1, min(int(limit or 50), 200))
    clauses = ["COALESCE(workspace_id, 1) = ?"]
    params: List[Any] = [int(workspace_id or 1)]

    clean_status = (status or "").strip().lower()
    if clean_status:
        clauses.append("LOWER(COALESCE(status, 'new')) = ?")
        params.append(clean_status)
    else:
        clauses.append("LOWER(COALESCE(status, 'new')) != 'unsubscribed'")

    clean_tag = (tag or "").strip().lower()
    if clean_tag:
        clauses.append("LOWER(COALESCE(tags, '')) LIKE ?")
        params.append(f"%{clean_tag}%")

    if int(min_score or 0) > 0:
        clauses.append("COALESCE(lead_score, 0) >= ?")
        params.append(int(min_score))

    if only_with_phone:
        clauses.append("TRIM(COALESCE(phone, '')) != ''")

    if int(stale_days or 0) > 0:
        cutoff = (datetime.now() - timedelta(days=int(stale_days))).isoformat(timespec="seconds")
        clauses.append("(COALESCE(last_contacted_at, '') = '' OR last_contacted_at < ?)")
        params.append(cutoff)

    q = (search or "").strip().lower()
    if q:
        like = f"%{q}%"
        clauses.append(
            "(LOWER(COALESCE(full_name,'')) LIKE ? OR LOWER(COALESCE(email,'')) LIKE ? "
            "OR LOWER(COALESCE(phone,'')) LIKE ? OR LOWER(COALESCE(company,'')) LIKE ?)"
        )
        params.extend([like, like, like, like])

    where_sql = " AND ".join(clauses)
    with db.get_conn() as conn:
        total_matching = int(
            conn.execute(f"SELECT COUNT(*) FROM contacts WHERE {where_sql}", tuple(params)).fetchone()[0] or 0
        )
        rows = conn.execute(
            f"""
            SELECT id, full_name, first_name, last_name, email, phone, company, country,
                   tags, notes, status, lead_score, deal_value, source_type, last_contacted_at,
                   referral_code, created_at, updated_at
            FROM contacts
            WHERE {where_sql}
            ORDER BY COALESCE(lead_score, 0) DESC,
                     CASE WHEN COALESCE(last_contacted_at, '') = '' THEN 0 ELSE 1 END ASC,
                     id DESC
            LIMIT ?
            """,
            tuple(params + [limit]),
        ).fetchall()

        cids = [int(r["id"]) for r in rows]
        act_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        task_map: Dict[int, int] = defaultdict(int)
        if cids:
            ph = ",".join("?" for _ in cids)
            act_rows = conn.execute(
                f"""
                SELECT contact_id, kind, content, created_at
                FROM contact_activities
                WHERE contact_id IN ({ph})
                ORDER BY id DESC
                """,
                tuple(cids),
            ).fetchall()
            for a in act_rows:
                cid = int(a["contact_id"])
                if len(act_map[cid]) < 3:
                    act_map[cid].append(dict(a))

            t_rows = conn.execute(
                f"""
                SELECT contact_id, COUNT(*) AS cnt
                FROM contact_tasks
                WHERE contact_id IN ({ph}) AND COALESCE(done, 0) = 0
                GROUP BY contact_id
                """,
                tuple(cids),
            ).fetchall()
            for t in t_rows:
                task_map[int(t["contact_id"])] = int(t["cnt"] or 0)

    items = []
    for r in rows:
        d = dict(r)
        cid = int(d["id"])
        d["recent_activities"] = act_map.get(cid, [])
        d["pending_tasks"] = task_map.get(cid, 0)
        items.append(d)

    return {"items": items, "total_matching": total_matching}


def log_dialer_outcome(
    contact_id: int,
    outcome: str,
    note: str = "",
    next_followup_days: int = 0,
    workspace_id: int = 1,
) -> Dict[str, Any]:
    """Record a quick closing outcome, update CRM status/score, log activity, and schedule follow-up task."""
    clean_outcome = (outcome or "").strip().lower()
    if clean_outcome not in ALLOWED_DIALER_OUTCOMES:
        return {"ok": False, "error": f"Résultat invalide: {outcome}"}

    now = datetime.now().isoformat(timespec="seconds")
    note_clean = (note or "").strip()
    days = max(0, min(int(next_followup_days or 0), 90))
    ws_id = int(workspace_id or 1)

    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(contact_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Contact introuvable."}

        cur_status = (row["status"] or "new").strip().lower()
        cur_score = int(row["lead_score"] or 0)
        new_status = cur_status
        new_score = cur_score

        labels = {
            "no_answer": "📵 Relance rapide : Injoignable",
            "interested": "🔥 Relance rapide : Intéressé",
            "meeting_booked": "📅 Relance rapide : RDV pris",
            "won": "🏆 Relance rapide : Vendu / Inscrit !",
            "unsubscribed": "🚫 Relance rapide : Ne plus contacter",
        }
        if clean_outcome == "no_answer":
            if cur_status == "new":
                new_status = "contacted"
            if days == 0:
                days = 2
        elif clean_outcome == "interested":
            if cur_status not in ("client",):
                new_status = "followup"
            new_score = min(100, cur_score + 15)
        elif clean_outcome == "meeting_booked":
            if cur_status not in ("client",):
                new_status = "followup"
            new_score = min(100, cur_score + 25)
        elif clean_outcome == "won":
            new_status = "client"
            new_score = 100
            days = 0
        elif clean_outcome == "unsubscribed":
            new_status = "unsubscribed"
            days = 0

        conn.execute(
            """
            UPDATE contacts
            SET status = ?, lead_score = ?, last_contacted_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_status, new_score, now, now, int(contact_id)),
        )

        act_text = labels[clean_outcome]
        if note_clean:
            act_text = f"{act_text} — {note_clean}"
        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'call', ?, ?)",
            (int(contact_id), act_text, now),
        )

        task_created = None
        if days > 0:
            due = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
            title_prefix = "Rappeler (injoignable)" if clean_outcome == "no_answer" else "Suivi commercial"
            task_title = f"{title_prefix} : {row['full_name'] or row['email']}"
            if note_clean:
                task_title = f"{task_title} — {note_clean[:80]}"
            cur_t = conn.execute(
                """
                INSERT INTO contact_tasks (contact_id, title, due_date, done, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                (int(contact_id), task_title, due, now),
            )
            task_created = {"id": cur_t.lastrowid, "title": task_title, "due_date": due}

        updated = dict(conn.execute("SELECT * FROM contacts WHERE id = ?", (int(contact_id),)).fetchone())

    return {"ok": True, "outcome": clean_outcome, "contact": updated, "task_created": task_created}


# ---------------------------------------------------------------------------
# 2. ENTONNOIR DE CONVERSION & ROI PAR SOURCE / TAG
# ---------------------------------------------------------------------------

def _empty_funnel_bucket(label: str) -> Dict[str, Any]:
    return {
        "label": label,
        "leads": 0,
        "contacted": 0,
        "replied": 0,
        "appointments": 0,
        "clients": 0,
        "revenue": 0.0,
    }


def _finalize_bucket(b: Dict[str, Any]) -> Dict[str, Any]:
    leads = int(b["leads"])
    clients = int(b["clients"])
    b["contact_rate"] = _rate(int(b["contacted"]), leads)
    b["reply_rate"] = _rate(int(b["replied"]), leads)
    b["win_rate"] = _rate(clients, leads)
    b["revenue"] = round(float(b["revenue"]), 0)
    return b


def get_conversion_funnel_roi(workspace_id: int = 1) -> Dict[str, Any]:
    """Compute multi-stage conversion funnel and collected FCFA ROI by source_type and tag."""
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        contacts = conn.execute(
            """
            SELECT id, source_type, tags, status, last_contacted_at
            FROM contacts
            WHERE COALESCE(workspace_id, 1) = ?
            """,
            (ws_id,),
        ).fetchall()

        pay_rows = conn.execute(
            """
            SELECT contact_id, COALESCE(SUM(amount_paid), 0) AS total
            FROM student_payments
            WHERE COALESCE(workspace_id, 1) = ? AND contact_id IS NOT NULL
            GROUP BY contact_id
            """,
            (ws_id,),
        ).fetchall()

        ev_rows = conn.execute(
            """
            SELECT er.contact_id, COALESCE(SUM(er.amount_paid), 0) AS total
            FROM event_registrations er
            JOIN vip_events ve ON ve.id = er.event_id
            WHERE COALESCE(ve.workspace_id, 1) = ?
              AND LOWER(COALESCE(er.payment_status, 'pending')) = 'paid'
              AND er.contact_id IS NOT NULL
            GROUP BY er.contact_id
            """,
            (ws_id,),
        ).fetchall()

        cat_rows = conn.execute(
            """
            SELECT contact_id, COALESCE(SUM(total_amount), 0) AS total
            FROM catalog_orders
            WHERE COALESCE(workspace_id, 1) = ?
              AND LOWER(COALESCE(payment_status, 'pending')) = 'paid'
              AND contact_id IS NOT NULL
            GROUP BY contact_id
            """,
            (ws_id,),
        ).fetchall()

        appt_rows = conn.execute(
            """
            SELECT DISTINCT contact_id
            FROM appointments
            WHERE COALESCE(workspace_id, 1) = ? AND contact_id IS NOT NULL
            """,
            (ws_id,),
        ).fetchall()

    revenue_by_cid: Dict[int, float] = defaultdict(float)
    for r in pay_rows:
        revenue_by_cid[int(r["contact_id"])] += float(r["total"] or 0)
    for r in ev_rows:
        revenue_by_cid[int(r["contact_id"])] += float(r["total"] or 0)
    for r in cat_rows:
        revenue_by_cid[int(r["contact_id"])] += float(r["total"] or 0)

    appt_cids = {int(r["contact_id"]) for r in appt_rows if r["contact_id"]}

    global_bucket = _empty_funnel_bucket("Global")
    source_buckets: Dict[str, Dict[str, Any]] = {}
    tag_buckets: Dict[str, Dict[str, Any]] = {}

    for c in contacts:
        cid = int(c["id"])
        st = (c["status"] or "new").strip().lower()
        rev = float(revenue_by_cid.get(cid, 0.0))
        is_client = (st == "client") or (rev > 0)
        is_replied = is_client or (st in ("replied", "followup"))
        is_contacted = is_replied or (st == "contacted") or bool((c["last_contacted_at"] or "").strip())
        is_appt = (cid in appt_cids) or (st == "followup")

        def _add_to(bucket: Dict[str, Any]) -> None:
            bucket["leads"] += 1
            if is_contacted:
                bucket["contacted"] += 1
            if is_replied:
                bucket["replied"] += 1
            if is_appt:
                bucket["appointments"] += 1
            if is_client:
                bucket["clients"] += 1
            bucket["revenue"] += rev

        _add_to(global_bucket)

        src = (c["source_type"] or "manual").strip() or "manual"
        if src not in source_buckets:
            source_buckets[src] = _empty_funnel_bucket(src)
        _add_to(source_buckets[src])

        raw_tags = [t.strip() for t in (c["tags"] or "").split(",") if t.strip()]
        seen_tags = set()
        for t in raw_tags:
            key = t.lower()
            if key in seen_tags:
                continue
            seen_tags.add(key)
            if t not in tag_buckets:
                # Merge case-variants on first seen label
                existing_key = next((k for k in tag_buckets if k.lower() == key), None)
                if existing_key:
                    _add_to(tag_buckets[existing_key])
                else:
                    tag_buckets[t] = _empty_funnel_bucket(t)
                    _add_to(tag_buckets[t])
            else:
                _add_to(tag_buckets[t])

    by_source = sorted(
        [_finalize_bucket(b) for b in source_buckets.values()],
        key=lambda x: (-x["revenue"], -x["clients"], -x["leads"]),
    )
    by_tag = sorted(
        [_finalize_bucket(b) for b in tag_buckets.values()],
        key=lambda x: (-x["revenue"], -x["clients"], -x["leads"]),
    )[:25]

    return {
        "funnel": _finalize_bucket(global_bucket),
        "by_source": by_source,
        "by_tag": by_tag,
    }


# ---------------------------------------------------------------------------
# 3. RADAR DE RÉACTIVATION ("ARGENT QUI DORT")
# ---------------------------------------------------------------------------

def get_reactivation_radar(workspace_id: int = 1, stale_days: int = 7) -> Dict[str, Any]:
    """Detect dormant revenue pockets: unpaid orders/registrations/quotes, stale hot leads, upsells, and expiring vouchers."""
    ws_id = int(workspace_id or 1)
    stale_days = max(1, min(int(stale_days or 7), 180))
    cutoff = (datetime.now() - timedelta(days=stale_days)).isoformat(timespec="seconds")

    unpaid_items: List[Dict[str, Any]] = []
    stale_hot_leads: List[Dict[str, Any]] = []
    upsell_candidates: List[Dict[str, Any]] = []
    expiring_vouchers: List[Dict[str, Any]] = []

    with db.get_conn() as conn:
        # 1a. Pending event registrations
        ev_pending = conn.execute(
            """
            SELECT er.id, er.ticket_code, er.contact_id, er.full_name, er.phone, er.email,
                   er.amount_paid, ve.title AS event_title, ve.price AS event_price, er.created_at
            FROM event_registrations er
            JOIN vip_events ve ON ve.id = er.event_id
            WHERE COALESCE(ve.workspace_id, 1) = ?
              AND LOWER(COALESCE(er.payment_status, 'pending')) != 'paid'
            ORDER BY er.id DESC
            LIMIT 25
            """,
            (ws_id,),
        ).fetchall()
        for r in ev_pending:
            amt = float(r["amount_paid"] or r["event_price"] or 10000)
            unpaid_items.append(
                {
                    "kind": "event_registration",
                    "item_id": int(r["id"]),
                    "contact_id": r["contact_id"],
                    "name": r["full_name"],
                    "phone": r["phone"] or "",
                    "email": r["email"] or "",
                    "label": f"Billet non payé : {r['event_title']} ({r['ticket_code']})",
                    "amount": amt,
                    "date": (r["created_at"] or "")[:10],
                    "suggested_wa_message": _build_default_wa_greeting(
                        r["full_name"],
                        f"Votre réservation pour « {r['event_title']} » ({r['ticket_code']}) est enregistrée mais reste en attente de règlement ({int(amt)} FCFA). Souhaitez-vous finaliser via TMoney/Flooz ?",
                    ),
                }
            )

        # 1b. Pending catalog orders
        ord_pending = conn.execute(
            """
            SELECT id, order_ref, contact_id, customer_name, customer_phone, customer_email,
                   item_title, total_amount, created_at
            FROM catalog_orders
            WHERE COALESCE(workspace_id, 1) = ?
              AND LOWER(COALESCE(payment_status, 'pending')) != 'paid'
            ORDER BY id DESC
            LIMIT 25
            """,
            (ws_id,),
        ).fetchall()
        for r in ord_pending:
            amt = float(r["total_amount"] or 0)
            unpaid_items.append(
                {
                    "kind": "catalog_order",
                    "item_id": int(r["id"]),
                    "contact_id": r["contact_id"],
                    "name": r["customer_name"],
                    "phone": r["customer_phone"] or "",
                    "email": r["customer_email"] or "",
                    "label": f"Commande en attente : {r['item_title']} ({r['order_ref']})",
                    "amount": amt,
                    "date": (r["created_at"] or "")[:10],
                    "suggested_wa_message": _build_default_wa_greeting(
                        r["customer_name"],
                        f"Nous avons bien reçu votre commande « {r['item_title']} » ({int(amt)} FCFA). Dites-moi dès que vous êtes prêt(e) pour la valider !",
                    ),
                }
            )

        # 1c. Unpaid / sent quotes
        q_open = conn.execute(
            """
            SELECT id, quote_num, contact_id, client_name, client_phone, client_email,
                   title, total_amount, valid_until, status
            FROM quotes
            WHERE COALESCE(workspace_id, 1) = ?
              AND LOWER(COALESCE(status, 'sent')) IN ('draft', 'sent')
            ORDER BY id DESC
            LIMIT 25
            """,
            (ws_id,),
        ).fetchall()
        for r in q_open:
            amt = float(r["total_amount"] or 0)
            unpaid_items.append(
                {
                    "kind": "quote",
                    "item_id": int(r["id"]),
                    "contact_id": r["contact_id"],
                    "name": r["client_name"],
                    "phone": r["client_phone"] or "",
                    "email": r["client_email"] or "",
                    "label": f"Devis {r['quote_num']} : {r['title']}",
                    "amount": amt,
                    "date": r["valid_until"] or "",
                    "suggested_wa_message": _build_default_wa_greeting(
                        r["client_name"],
                        f"Je reviens vers vous concernant le devis {r['quote_num']} (« {r['title']} », {int(amt)} FCFA). Avez-vous des questions pour qu'on lance la suite ?",
                    ),
                }
            )

        # 2. Stale hot leads
        hot_rows = conn.execute(
            """
            SELECT id, full_name, phone, email, company, status, lead_score,
                   COALESCE(NULLIF(deal_value, 0), 30000) AS est_value,
                   last_contacted_at, updated_at, created_at
            FROM contacts
            WHERE COALESCE(workspace_id, 1) = ?
              AND (COALESCE(lead_score, 0) >= 60 OR LOWER(COALESCE(status, '')) IN ('followup', 'replied'))
              AND LOWER(COALESCE(status, '')) NOT IN ('client', 'unsubscribed')
              AND COALESCE(NULLIF(last_contacted_at, ''), NULLIF(updated_at, ''), created_at) < ?
            ORDER BY COALESCE(lead_score, 0) DESC, id DESC
            LIMIT 30
            """,
            (ws_id, cutoff),
        ).fetchall()
        for r in hot_rows:
            stale_hot_leads.append(
                {
                    "contact_id": int(r["id"]),
                    "name": r["full_name"] or r["email"],
                    "phone": r["phone"] or "",
                    "email": r["email"] or "",
                    "company": r["company"] or "",
                    "lead_score": int(r["lead_score"] or 0),
                    "status": r["status"],
                    "amount": float(r["est_value"] or 30000),
                    "last_touch": (r["last_contacted_at"] or r["updated_at"] or r["created_at"] or "")[:10],
                    "suggested_wa_message": _build_default_wa_greeting(
                        r["full_name"],
                        "Cela fait quelques jours sans nouvelles suite à nos échanges. Souhaitez-vous que je vous réserve une place pour la rentrée Anglais Pratique ou le Bootcamp IA & Anglais du 12 Décembre ?",
                    ),
                }
            )

        # 3. Existing clients eligible for upsell (e.g. Bootcamp IA & Anglais)
        upsell_rows = conn.execute(
            """
            SELECT c.id, c.full_name, c.phone, c.email, c.company, c.tags
            FROM contacts c
            WHERE COALESCE(c.workspace_id, 1) = ?
              AND (LOWER(COALESCE(c.status, '')) = 'client'
                   OR EXISTS (SELECT 1 FROM student_payments sp WHERE sp.contact_id = c.id))
              AND NOT EXISTS (SELECT 1 FROM event_registrations er WHERE er.contact_id = c.id)
            ORDER BY c.id DESC
            LIMIT 30
            """,
            (ws_id,),
        ).fetchall()
        ws_name_up = (db.get_workspace(ws_id).get("name") or ("MSF GROUP" if ws_id == 1 else "notre équipe")).strip()
        for r in upsell_rows:
            upsell_msg = (
                "En tant que membre MSF GROUP, vous avez accès en priorité au Bootcamp IA & Anglais des samedis 12 & 19 Décembre (tarif lancement 10 000 F Étudiants / 25 000 F Pros). Je vous garde une place ?"
                if ws_id == 1
                else f"En tant que client privilégié de {ws_name_up}, vous bénéficiez d'un accès prioritaire à nos nouvelles offres. Souhaitez-vous que je vous envoie les détails ?"
            )
            upsell_candidates.append(
                {
                    "contact_id": int(r["id"]),
                    "name": r["full_name"] or r["email"],
                    "phone": r["phone"] or "",
                    "email": r["email"] or "",
                    "tags": r["tags"] or "",
                    "amount": 25000.0,
                    "suggested_wa_message": _build_default_wa_greeting(r["full_name"], upsell_msg),
                }
            )

        # 4. Active / expiring 15k privilege vouchers
        v_rows = conn.execute(
            """
            SELECT id, code, contact_id, holder_name, holder_phone, holder_email,
                   interest_pole, value_amount, status, expires_at
            FROM privilege_vouchers
            WHERE COALESCE(workspace_id, 1) = ?
              AND LOWER(COALESCE(status, 'issued')) IN ('issued', 'claimed')
            ORDER BY CASE WHEN COALESCE(expires_at, '') = '' THEN 1 ELSE 0 END ASC,
                     expires_at ASC, id DESC
            LIMIT 25
            """,
            (ws_id,),
        ).fetchall()
        for r in v_rows:
            val = float(r["value_amount"] or 15000)
            expiring_vouchers.append(
                {
                    "id": int(r["id"]),
                    "code": r["code"],
                    "contact_id": r["contact_id"],
                    "name": r["holder_name"] or r["code"],
                    "phone": r["holder_phone"] or "",
                    "email": r["holder_email"] or "",
                    "pole": r["interest_pole"] or "Pôle MSF",
                    "amount": val,
                    "expires_at": (r["expires_at"] or "")[:10],
                    "suggested_wa_message": _build_default_wa_greeting(
                        r["holder_name"],
                        f"Votre Bon Privilège MSF de {int(val)} FCFA (code {r['code']}) est toujours actif ! Passez ou écrivez-nous avant expiration pour en profiter sur votre inscription.",
                    ),
                }
            )

    potential_fcfa = (
        sum(i["amount"] for i in unpaid_items)
        + sum(i["amount"] for i in stale_hot_leads)
        + sum(i["amount"] for i in upsell_candidates)
        + sum(i["amount"] for i in expiring_vouchers)
    )
    total_items = len(unpaid_items) + len(stale_hot_leads) + len(upsell_candidates) + len(expiring_vouchers)

    return {
        "summary": {
            "total_items": total_items,
            "potential_fcfa": round(potential_fcfa, 0),
            "unpaid_count": len(unpaid_items),
            "stale_count": len(stale_hot_leads),
            "upsell_count": len(upsell_candidates),
            "vouchers_count": len(expiring_vouchers),
        },
        "unpaid_items": unpaid_items,
        "stale_hot_leads": stale_hot_leads,
        "upsell_candidates": upsell_candidates,
        "expiring_vouchers": expiring_vouchers,
    }


# ---------------------------------------------------------------------------
# 4. HUB PARRAINAGE & AMBASSADEURS
# ---------------------------------------------------------------------------

def _build_ambassador_kit(code: str, full_name: str, base_url: str = "", workspace_id: int = 1) -> Dict[str, str]:
    ws_id = max(1, int(workspace_id or 1))
    base = (base_url or "").strip().rstrip("/")
    first = (full_name or "").strip().split(" ")[0] or "ami(e)"
    if ws_id == 1:
        bootcamp_url = f"{base}/event/bootcamp-ia-anglais?ref={code}" if code else f"{base}/event/bootcamp-ia-anglais"
        anglais_url = f"{base}/f/msf-rentree-dec-2026?ref={code}" if code else f"{base}/f/msf-rentree-dec-2026"
        wa_text = (
            f"Bonjour {first} 🌟 Voici votre kit Ambassadeur MSF GROUP (Code : {code}) !\n"
            f"Partagez vos liens ci-dessous pour recommander nos formations et cumuler des récompenses sur chaque inscrit :\n"
            f"🚀 Bootcamp IA & Anglais (12 & 19 Déc.) : {bootcamp_url}\n"
            f"🎓 Formation Anglais Pratique (Rentrée 12 Déc.) : {anglais_url}"
        )
        return {
            "bootcamp_url": bootcamp_url,
            "anglais_url": anglais_url,
            "wa_kit_message": wa_text,
        }
    ws = db.get_workspace(ws_id)
    ws_name = (ws.get("name") or "Notre entreprise").strip()
    slug = (ws.get("slug") or "").strip()
    cat_path = f"/c/{slug}/catalogue" if slug else "/catalogue"
    cat_url = f"{base}{cat_path}?ref={code}" if code else f"{base}{cat_path}"
    wa_text = (
        f"Bonjour {first} 🌟 Voici votre kit Ambassadeur {ws_name} (Code : {code}) !\n"
        f"Partagez votre lien ci-dessous pour recommander nos offres et cumuler des récompenses :\n"
        f"🔗 Catalogue officiel : {cat_url}"
    )
    return {
        "bootcamp_url": cat_url,
        "anglais_url": cat_url,
        "wa_kit_message": wa_text,
    }


def activate_ambassador(contact_id: int, workspace_id: int = 1, public_base_url: str = "") -> Dict[str, Any]:
    """Generate/ensure a referral code for a contact and return their ready-to-share ambassador kit."""
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT id, full_name, phone, email FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(contact_id), ws_id),
        ).fetchone()
    if not row:
        return {"ok": False, "error": "Contact introuvable."}

    code = premium_hub.ensure_referral_code(int(contact_id))
    kit = _build_ambassador_kit(code, row["full_name"] or row["email"], public_base_url, workspace_id=ws_id)
    return {
        "ok": True,
        "contact_id": int(row["id"]),
        "full_name": row["full_name"] or row["email"],
        "phone": row["phone"] or "",
        "email": row["email"] or "",
        "referral_code": code,
        **kit,
    }


def grant_referral_reward(
    contact_id: int,
    reward_label: str,
    amount: float = 0.0,
    notes: str = "",
    workspace_id: int = 1,
) -> Dict[str, Any]:
    """Record a granted referral reward/commission for an ambassador contact."""
    ws_id = int(workspace_id or 1)
    label = (reward_label or "").strip()
    if not label:
        return {"ok": False, "error": "Libellé de récompense requis."}
    with db.get_conn() as conn:
        owner_row = conn.execute(
            "SELECT id FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(contact_id), ws_id),
        ).fetchone()
    if not owner_row:
        return {"ok": False, "error": "Ambassadeur introuvable dans cet espace."}
    code = premium_hub.ensure_referral_code(int(contact_id))
    if not code:
        return {"ok": False, "error": "Ambassadeur introuvable."}

    now = datetime.now().isoformat(timespec="seconds")
    amt = max(0.0, float(amount or 0.0))
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO referral_rewards
            (workspace_id, ambassador_contact_id, referral_code, reward_label, amount, status, notes, created_at, paid_at)
            VALUES (?, ?, ?, ?, ?, 'granted', ?, ?, ?)
            """,
            (ws_id, int(contact_id), code, label, amt, (notes or "").strip(), now, now),
        )
        rid = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
            (int(contact_id), f"🎁 Récompense parrainage accordée : {label} ({int(amt)} FCFA)", now),
        )
        created = dict(conn.execute("SELECT * FROM referral_rewards WHERE id = ?", (rid,)).fetchone())
    return {"ok": True, "reward": created}


def get_referral_hub(workspace_id: int = 1, public_base_url: str = "") -> Dict[str, Any]:
    """Return full ambassador leaderboard, share URLs, referral revenue, and reward history."""
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        amb_rows = conn.execute(
            """
            SELECT id, full_name, phone, email, referral_code, status
            FROM contacts
            WHERE COALESCE(workspace_id, 1) = ?
              AND COALESCE(referral_code, '') != ''
            ORDER BY id DESC
            """,
            (ws_id,),
        ).fetchall()

        ref_rows = conn.execute(
            """
            SELECT f.id, UPPER(f.referred_by) AS ref_code, f.status,
                   COALESCE((SELECT SUM(sp.amount_paid) FROM student_payments sp WHERE sp.contact_id = f.id), 0) AS sp_rev,
                   COALESCE((SELECT SUM(er.amount_paid) FROM event_registrations er WHERE er.contact_id = f.id AND LOWER(COALESCE(er.payment_status,'')) = 'paid'), 0) AS ev_rev
            FROM contacts f
            WHERE COALESCE(f.workspace_id, 1) = ?
              AND COALESCE(f.referred_by, '') != ''
            """,
            (ws_id,),
        ).fetchall()

        reward_rows = conn.execute(
            """
            SELECT rr.*, c.full_name AS ambassador_name
            FROM referral_rewards rr
            LEFT JOIN contacts c ON c.id = rr.ambassador_contact_id
            WHERE COALESCE(rr.workspace_id, 1) = ?
            ORDER BY rr.id DESC
            LIMIT 30
            """,
            (ws_id,),
        ).fetchall()

        reward_agg_rows = conn.execute(
            """
            SELECT ambassador_contact_id, COUNT(*) AS cnt, COALESCE(SUM(amount), 0) AS total_amt
            FROM referral_rewards
            WHERE COALESCE(workspace_id, 1) = ?
            GROUP BY ambassador_contact_id
            """,
            (ws_id,),
        ).fetchall()

    stats_by_code: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {"referrals_count": 0, "converted_count": 0, "revenue": 0.0}
    )
    for r in ref_rows:
        code = (r["ref_code"] or "").strip().upper()
        if not code:
            continue
        rev = float(r["sp_rev"] or 0) + float(r["ev_rev"] or 0)
        is_conv = ((r["status"] or "").lower() == "client") or (rev > 0)
        stats_by_code[code]["referrals_count"] += 1
        if is_conv:
            stats_by_code[code]["converted_count"] += 1
        stats_by_code[code]["revenue"] += rev

    rewards_by_cid: Dict[int, Dict[str, Any]] = defaultdict(lambda: {"count": 0, "amount": 0.0})
    for ra in reward_agg_rows:
        rewards_by_cid[int(ra["ambassador_contact_id"])] = {
            "count": int(ra["cnt"] or 0),
            "amount": float(ra["total_amt"] or 0),
        }

    ambassadors = []
    for a in amb_rows:
        code = (a["referral_code"] or "").strip().upper()
        st = stats_by_code.get(code, {"referrals_count": 0, "converted_count": 0, "revenue": 0.0})
        rw_st = rewards_by_cid.get(int(a["id"]), {"count": 0, "amount": 0.0})
        kit = _build_ambassador_kit(code, a["full_name"] or a["email"], public_base_url)
        ambassadors.append(
            {
                "contact_id": int(a["id"]),
                "full_name": a["full_name"] or a["email"],
                "phone": a["phone"] or "",
                "email": a["email"] or "",
                "referral_code": code,
                "referrals_count": int(st["referrals_count"]),
                "converted_count": int(st["converted_count"]),
                "revenue": round(float(st["revenue"]), 0),
                "rewards_count": int(rw_st["count"]),
                "rewards_amount": round(float(rw_st["amount"]), 0),
                **kit,
            }
        )

    ambassadors.sort(key=lambda x: (-x["converted_count"], -x["referrals_count"], -x["revenue"], x["contact_id"]))

    return {
        "summary": {
            "total_ambassadors": len(ambassadors),
            "total_referrals": sum(a["referrals_count"] for a in ambassadors),
            "converted_referrals": sum(a["converted_count"] for a in ambassadors),
            "referral_revenue": round(sum(a["revenue"] for a in ambassadors), 0),
            "rewards_granted": len(reward_rows),
        },
        "ambassadors": ambassadors,
        "recent_rewards": [dict(r) for r in reward_rows],
    }


# ---------------------------------------------------------------------------
# 5. PLAYBOOK CLOSING & OBJECTIONS + COMPARATEUR A/B
# ---------------------------------------------------------------------------

def list_playbooks(workspace_id: int = 1, category: str = "") -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    cat = (category or "").strip().lower()
    with db.get_conn() as conn:
        if cat:
            rows = conn.execute(
                """
                SELECT * FROM growth_playbooks
                WHERE COALESCE(workspace_id, 1) = ? AND LOWER(category) = ?
                ORDER BY id DESC
                """,
                (ws_id, cat),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM growth_playbooks
                WHERE COALESCE(workspace_id, 1) = ?
                ORDER BY id ASC
                """,
                (ws_id,),
            ).fetchall()
    return [_serialize_playbook(r) for r in rows]


def save_playbook(workspace_id: int, data: Dict[str, Any], pid: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    title = (data.get("title") or "").strip()
    script_a = (data.get("script_a") or "").strip()
    if not title or not script_a:
        return {"ok": False, "error": "Titre et Script A requis."}

    category = (data.get("category") or "objection").strip().lower()
    if category not in ("objection", "closing", "relance", "autre"):
        category = "objection"
    trigger = (data.get("objection_trigger") or "").strip()
    script_b = (data.get("script_b") or "").strip()
    now = datetime.now().isoformat(timespec="seconds")

    with db.get_conn() as conn:
        if pid:
            existing = conn.execute(
                "SELECT id FROM growth_playbooks WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(pid), ws_id),
            ).fetchone()
            if not existing:
                return {"ok": False, "error": "Playbook introuvable."}
            conn.execute(
                """
                UPDATE growth_playbooks
                SET category = ?, title = ?, objection_trigger = ?, script_a = ?, script_b = ?, updated_at = ?
                WHERE id = ?
                """,
                (category, title, trigger, script_a, script_b, now, int(pid)),
            )
            target_id = int(pid)
        else:
            cur = conn.execute(
                """
                INSERT INTO growth_playbooks
                (workspace_id, category, title, objection_trigger, script_a, script_b, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ws_id, category, title, trigger, script_a, script_b, now, now),
            )
            target_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM growth_playbooks WHERE id = ?", (target_id,)).fetchone()
    return {"ok": True, "item": _serialize_playbook(row)}


def delete_playbook(pid: int, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM growth_playbooks WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(pid), ws_id),
        )
    return {"ok": cur.rowcount > 0}


def record_playbook_event(pid: int, variant: str, metric: str, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    v = (variant or "A").strip().upper()
    m = (metric or "").strip().lower()
    col = _PLAYBOOK_TRACK_COLS.get((v, m))
    if not col:
        return {"ok": False, "error": "Variante (A/B) ou métrique (sent/reply/win) invalide."}

    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        existing = conn.execute(
            "SELECT * FROM growth_playbooks WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(pid), ws_id),
        ).fetchone()
        if not existing:
            return {"ok": False, "error": "Playbook introuvable."}
        conn.execute(
            f"UPDATE growth_playbooks SET {col} = COALESCE({col}, 0) + 1, updated_at = ? WHERE id = ?",
            (now, int(pid)),
        )
        # Keep logical hierarchy: a win or reply also counts as sent if sent was 0
        if m in ("reply", "win"):
            sent_col = "a_sent" if v == "A" else "b_sent"
            cur_sent = int(existing[sent_col] or 0)
            cur_val = int(existing[col] or 0) + 1
            if cur_sent < cur_val:
                conn.execute(
                    f"UPDATE growth_playbooks SET {sent_col} = ? WHERE id = ?",
                    (cur_val, int(pid)),
                )
        row = conn.execute("SELECT * FROM growth_playbooks WHERE id = ?", (int(pid),)).fetchone()
    return {"ok": True, "item": _serialize_playbook(row)}
