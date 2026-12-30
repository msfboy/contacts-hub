"""Attio x MSF Hub — Intelligence relationnelle, Vues sauvegardées, Fiche 360° & Recherche multi-objets."""

from __future__ import annotations

import json
import secrets
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import academy_hub
import db
import events_hub

DEFAULT_ATTIO_VIEWS = [
    {
        "slug": "hot-leads",
        "name": "Leads Chauds",
        "icon": "🔥",
        "color": "#ef4444",
        "description": "Contacts à fort potentiel (score >= 70) prêts pour le closing.",
        "filters": {"channel": "all", "min_score": 70},
        "sort_by": "score_desc",
    },
    {
        "slug": "cooling-relations",
        "name": "En Refroidissement",
        "icon": "🟠",
        "color": "#ea580c",
        "description": "Anciens échanges (> 14 jours ou score relationnel bas) à réactiver.",
        "filters": {"channel": "all", "strength": "cooling"},
        "sort_by": "updated_desc",
    },
    {
        "slug": "b2b-pro-emails",
        "name": "Décideurs B2B Pro",
        "icon": "💼",
        "color": "#2563eb",
        "description": "Adresses professionnelles d'entreprises & institutions.",
        "filters": {"channel": "email", "email_type": "pro"},
        "sort_by": "score_desc",
    },
    {
        "slug": "wa-actifs",
        "name": "WhatsApp Qualifiés",
        "icon": "💬",
        "color": "#16a34a",
        "description": "Contacts WhatsApp nominatifs prêts pour prospection ciblée.",
        "filters": {"channel": "whatsapp", "has_name": 1},
        "sort_by": "score_desc",
    },
    {
        "slug": "clients-vip",
        "name": "Clients & VIP MSF",
        "icon": "👑",
        "color": "#ca8a04",
        "description": "Apprenants, acheteurs & clients B2B actifs de MSF GROUP.",
        "filters": {"channel": "all", "status": "client"},
        "sort_by": "updated_desc",
    },
]

_ATTIO_READY_PATHS: set = set()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _parse_iso(ts: str) -> Optional[datetime]:
    s = (ts or "").strip()
    if not s:
        return None
    s_clean = s.replace("Z", "").split("+")[0]
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s_clean[:19] if "T" in fmt or " " in fmt else s_clean[:10], fmt)
        except Exception:
            continue
    try:
        return datetime.fromisoformat(s_clean)
    except Exception:
        return None


def _max_ts(*values: str) -> str:
    best_raw = ""
    best_dt: Optional[datetime] = None
    for v in values:
        s = (v or "").strip()
        if not s:
            continue
        dt = _parse_iso(s)
        if dt is not None:
            if best_dt is None or dt > best_dt:
                best_dt = dt
                best_raw = s
        elif not best_raw:
            best_raw = s
    return best_raw


def _norm_digits(phone: str) -> str:
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    return digits[-8:] if len(digits) >= 8 else digits


def ensure_attio_schema(workspace_id: int = 1) -> None:
    ws_id = int(workspace_id or 1)
    ckey = (db.DB_PATH, ws_id)
    if ckey in _ATTIO_READY_PATHS:
        return
    with db.get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS attio_saved_views (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                slug TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                icon TEXT DEFAULT '📑',
                color TEXT DEFAULT '#2563eb',
                description TEXT DEFAULT '',
                filters_json TEXT DEFAULT '{}',
                sort_by TEXT DEFAULT 'score_desc',
                is_pinned INTEGER DEFAULT 1,
                is_system INTEGER DEFAULT 0,
                created_by TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        now = _now()
        for v in DEFAULT_ATTIO_VIEWS:
            slug = v["slug"] if ws_id == 1 else f"{v['slug']}-ws{ws_id}"
            conn.execute(
                """
                INSERT OR IGNORE INTO attio_saved_views (
                    workspace_id, slug, name, icon, color, description,
                    filters_json, sort_by, is_pinned, is_system, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 'system', ?)
                """,
                (
                    ws_id,
                    slug,
                    v["name"],
                    v["icon"],
                    v["color"],
                    v["description"],
                    json.dumps(v["filters"], ensure_ascii=False),
                    v["sort_by"],
                    now,
                ),
            )
    _ATTIO_READY_PATHS.add(ckey)


# ==============================================================================
# 1. FORCE DE RELATION AUTOMATIQUE (CONNECTION STRENGTH)
# ==============================================================================


def _collect_contact_signals(conn, cids: List[int]) -> Dict[int, Dict[str, Any]]:
    stats: Dict[int, Dict[str, Any]] = {
        cid: {
            "wa_count": 0,
            "wa_inbound": 0,
            "wa_last": "",
            "em_count": 0,
            "em_opened": 0,
            "em_last": "",
            "act_count": 0,
            "act_last": "",
            "pay_count": 0,
            "pay_sum": 0.0,
            "pay_last": "",
            "ord_count": 0,
            "ord_sum": 0.0,
            "ord_last": "",
            "ord_rep": "",
            "evt_count": 0,
            "evt_last": "",
            "evt_rep": "",
            "appt_count": 0,
            "appt_last": "",
        }
        for cid in cids
    }
    if not cids:
        return stats
    ph = ",".join("?" for _ in cids)
    queries = [
        (
            f"SELECT contact_id, COUNT(*) AS cnt, SUM(CASE WHEN COALESCE(from_me, 0)=0 THEN 1 ELSE 0 END) AS inb, "
            f"MAX(COALESCE(NULLIF(sent_at,''), created_at)) AS last_at FROM whatsapp_messages "
            f"WHERE contact_id IN ({ph}) GROUP BY contact_id",
            "wa",
        ),
        (
            f"SELECT contact_id, COUNT(*) AS cnt, SUM(CASE WHEN COALESCE(opened_count, 0) > 0 THEN 1 ELSE 0 END) AS op, "
            f"MAX(sent_at) AS last_at FROM email_logs WHERE contact_id IN ({ph}) GROUP BY contact_id",
            "em",
        ),
        (
            f"SELECT contact_id, COUNT(*) AS cnt, MAX(created_at) AS last_at "
            f"FROM contact_activities WHERE contact_id IN ({ph}) GROUP BY contact_id",
            "act",
        ),
        (
            f"SELECT contact_id, COUNT(*) AS cnt, SUM(COALESCE(amount_paid, 0)) AS amt, "
            f"MAX(COALESCE(NULLIF(paid_at,''), created_at)) AS last_at FROM student_payments "
            f"WHERE contact_id IN ({ph}) GROUP BY contact_id",
            "pay",
        ),
        (
            f"SELECT contact_id, COUNT(*) AS cnt, SUM(COALESCE(total_amount, 0)) AS amt, "
            f"MAX(created_at) AS last_at, MAX(rep_username) AS rep FROM catalog_orders "
            f"WHERE contact_id IN ({ph}) GROUP BY contact_id",
            "ord",
        ),
        (
            f"SELECT contact_id, COUNT(*) AS cnt, MAX(created_at) AS last_at, MAX(rep_username) AS rep "
            f"FROM event_registrations WHERE contact_id IN ({ph}) GROUP BY contact_id",
            "evt",
        ),
        (
            f"SELECT contact_id, COUNT(*) AS cnt, MAX(created_at) AS last_at "
            f"FROM appointments WHERE contact_id IN ({ph}) GROUP BY contact_id",
            "appt",
        ),
    ]
    for sql, kind in queries:
        try:
            for r in conn.execute(sql, tuple(cids)).fetchall():
                cid = int(r["contact_id"])
                st = stats.get(cid)
                if not st:
                    continue
                if kind == "wa":
                    st["wa_count"] = int(r["cnt"] or 0)
                    st["wa_inbound"] = int(r["inb"] or 0)
                    st["wa_last"] = r["last_at"] or ""
                elif kind == "em":
                    st["em_count"] = int(r["cnt"] or 0)
                    st["em_opened"] = int(r["op"] or 0)
                    st["em_last"] = r["last_at"] or ""
                elif kind == "act":
                    st["act_count"] = int(r["cnt"] or 0)
                    st["act_last"] = r["last_at"] or ""
                elif kind == "pay":
                    st["pay_count"] = int(r["cnt"] or 0)
                    st["pay_sum"] = float(r["amt"] or 0.0)
                    st["pay_last"] = r["last_at"] or ""
                elif kind == "ord":
                    st["ord_count"] = int(r["cnt"] or 0)
                    st["ord_sum"] = float(r["amt"] or 0.0)
                    st["ord_last"] = r["last_at"] or ""
                    st["ord_rep"] = (r["rep"] or "").strip()
                elif kind == "evt":
                    st["evt_count"] = int(r["cnt"] or 0)
                    st["evt_last"] = r["last_at"] or ""
                    st["evt_rep"] = (r["rep"] or "").strip()
                elif kind == "appt":
                    st["appt_count"] = int(r["cnt"] or 0)
                    st["appt_last"] = r["last_at"] or ""
        except Exception:
            continue
    return stats


def _compute_strength_dict(c: Dict[str, Any], st: Dict[str, Any], now_dt: datetime) -> Dict[str, Any]:
    wa_cnt = int(st.get("wa_count") or 0)
    wa_inb = int(st.get("wa_inbound") or 0)
    em_cnt = int(st.get("em_count") or 0)
    em_op = int(st.get("em_opened") or 0)
    act_cnt = int(st.get("act_count") or 0)
    pay_cnt = int(st.get("pay_count") or 0)
    ord_cnt = int(st.get("ord_count") or 0)
    evt_cnt = int(st.get("evt_count") or 0)
    appt_cnt = int(st.get("appt_count") or 0)

    touchpoints = wa_cnt + em_cnt + act_cnt + pay_cnt + ord_cnt + evt_cnt + appt_cnt
    total_spent = float(st.get("pay_sum") or 0.0) + float(st.get("ord_sum") or 0.0)
    last_at = _max_ts(
        st.get("wa_last", ""),
        st.get("em_last", ""),
        st.get("act_last", ""),
        st.get("pay_last", ""),
        st.get("ord_last", ""),
        st.get("evt_last", ""),
        st.get("appt_last", ""),
        str(c.get("last_contacted_at") or ""),
    )

    days_since: Optional[int] = None
    dt_last = _parse_iso(last_at)
    if dt_last is not None:
        days_since = max(0, int((now_dt - dt_last).total_seconds() // 86400))

    raw = (
        min(30, wa_cnt * 6 + wa_inb * 6)
        + min(20, em_cnt * 4 + em_op * 8)
        + min(20, act_cnt * 7 + appt_cnt * 10)
        + min(42, (pay_cnt + ord_cnt + evt_cnt) * 20 + (18 if total_spent > 0 else 0))
        + (12 if (c.get("status") or "").lower() == "client" else 0)
        + min(12, int(float(c.get("lead_score") or 0) * 0.12))
    )
    if days_since is not None and days_since > 14:
        raw -= min(35, int((days_since - 14) * 1.5))

    score = max(0, min(100, int(round(raw))))

    if score >= 70:
        tier, label, color, icon = "very_strong", "Très forte", "#059669", "🟢"
    elif score >= 40:
        tier, label, color, icon = "strong", "Forte", "#2563eb", "🔵"
    elif touchpoints >= 1 and (score < 40 or (days_since is not None and days_since >= 14)):
        tier, label, color, icon = "cooling", "En refroidissement", "#ea580c", "🟠"
    else:
        tier, label, color, icon = "weak", "Faible", "#64748b", "⚪"

    strongest_rep = (
        (c.get("assigned_to") or "").strip()
        or (st.get("ord_rep") or "").strip()
        or (st.get("evt_rep") or "").strip()
    )
    return {
        "score": score,
        "tier": tier,
        "label": label,
        "color": color,
        "icon": icon,
        "strongest_rep": strongest_rep,
        "last_interaction_at": last_at,
        "days_since_last": days_since,
        "touchpoints": touchpoints,
        "total_spent": round(total_spent, 0),
    }


def enrich_contacts_with_strength(items: List[Dict[str, Any]], workspace_id: int = 1) -> List[Dict[str, Any]]:
    """Batch-enrich contact dicts with Attio connection_strength without N+1 queries."""
    if not items:
        return items
    cids = [int(c["id"]) for c in items if c.get("id") is not None]
    now_dt = datetime.now()
    with db.get_conn() as conn:
        sigs = _collect_contact_signals(conn, cids)
    for c in items:
        cid = int(c.get("id") or 0)
        st = sigs.get(cid, {})
        c["connection_strength"] = _compute_strength_dict(c, st, now_dt)
    return items


def list_contacts_by_strength(
    strength_tier: str,
    filter_args: Dict[str, Any],
    workspace_id: int = 1,
    sort_by: str = "score_desc",
    page: int = 1,
    per_page: int = 50,
) -> Tuple[List[Dict[str, Any]], int]:
    """Filter contacts by computed Attio strength tier cleanly."""
    all_items, _ = db.query_contacts(
        **filter_args,
        workspace_id=workspace_id,
        sort_by=sort_by,
        page=1,
        per_page=400,
        all_rows=False,
    )
    enrich_contacts_with_strength(all_items, workspace_id=workspace_id)
    matched = [c for c in all_items if (c.get("connection_strength") or {}).get("tier") == strength_tier]
    total = len(matched)
    start = max(0, (max(1, page) - 1) * max(1, per_page))
    return matched[start : start + per_page], total


def list_cooling_contacts(workspace_id: int = 1, limit: int = 50) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM contacts
                WHERE COALESCE(workspace_id, 1) = ? AND status != 'unsubscribed'
                ORDER BY updated_at DESC LIMIT 400
                """,
                (ws_id,),
            ).fetchall()
        ]
    enrich_contacts_with_strength(rows, workspace_id=ws_id)
    cooling = [c for c in rows if (c.get("connection_strength") or {}).get("tier") == "cooling"]
    return cooling[: max(1, int(limit or 50))]


# ==============================================================================
# 2. VUES SAUVEGARDÉES & ÉDITION RAPIDE
# ==============================================================================


def _slugify(val: str) -> str:
    clean = "".join(ch.lower() if ch.isalnum() else "-" for ch in (val or "").strip())
    parts = [p for p in clean.split("-") if p]
    return "-".join(parts)[:48] or "vue"


def list_saved_views(workspace_id: int = 1) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ensure_attio_schema(ws_id)
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM attio_saved_views WHERE COALESCE(workspace_id, 1) = ? ORDER BY is_system DESC, id ASC",
                (ws_id,),
            ).fetchall()
        ]
    cooling_cache: Optional[int] = None
    out: List[Dict[str, Any]] = []
    for r in rows:
        try:
            flt = json.loads(r.get("filters_json") or "{}")
        except Exception:
            flt = {}
        r["filters"] = flt
        strength_f = (flt.get("strength") or "").strip().lower()
        if strength_f:
            if strength_f == "cooling" and cooling_cache is not None:
                cnt = cooling_cache
            else:
                _, cnt = list_contacts_by_strength(
                    strength_f,
                    {"channel": flt.get("channel") or "all"},
                    workspace_id=ws_id,
                    page=1,
                    per_page=1,
                )
                if strength_f == "cooling":
                    cooling_cache = cnt
        else:
            q_kwargs: Dict[str, Any] = {
                "channel": flt.get("channel") or "all",
                "status": flt.get("status") or "",
                "email_type": flt.get("email_type") or "",
                "tag": flt.get("tag") or "",
                "country": flt.get("country") or "",
                "min_score": int(flt.get("min_score") or 0),
                "has_name": bool(flt.get("has_name")),
                "has_phone": bool(flt.get("has_phone")),
                "q": flt.get("q") or "",
            }
            _, cnt = db.query_contacts(**q_kwargs, workspace_id=ws_id, page=1, per_page=1)
        r["count"] = int(cnt or 0)
        out.append(r)
    return out


def create_saved_view(workspace_id: int, data: Dict[str, Any], created_by: str = "") -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    ensure_attio_schema(ws_id)
    name = (data.get("name") or "").strip()[:80]
    if not name:
        return {"ok": False, "error": "Nom de vue requis."}
    icon = (data.get("icon") or "📑").strip()[:8] or "📑"
    color = (data.get("color") or "#2563eb").strip()[:16] or "#2563eb"
    desc = (data.get("description") or "").strip()[:200]
    filters = data.get("filters") if isinstance(data.get("filters"), dict) else {}
    sort_by = (data.get("sort_by") or "score_desc").strip() or "score_desc"
    slug = f"{_slugify(name)}-{secrets.token_hex(2)}"
    now = _now()
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO attio_saved_views (
                workspace_id, slug, name, icon, color, description,
                filters_json, sort_by, is_pinned, is_system, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?)
            """,
            (ws_id, slug, name, icon, color, desc, json.dumps(filters, ensure_ascii=False), sort_by, created_by, now),
        )
        vid = cur.lastrowid
        row = conn.execute("SELECT * FROM attio_saved_views WHERE id = ?", (vid,)).fetchone()
    res_view = dict(row)
    res_view["filters"] = filters
    res_view["count"] = 0
    return {"ok": True, "view": res_view}


def delete_saved_view(workspace_id: int, view_id: int) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    ensure_attio_schema(ws_id)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM attio_saved_views WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(view_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Vue introuvable."}
        if int(row["is_system"] or 0) == 1:
            return {"ok": False, "error": "Les vues système ne peuvent pas être supprimées."}
        conn.execute("DELETE FROM attio_saved_views WHERE id = ?", (int(view_id),))
    return {"ok": True}


def quick_update_contact(cid: int, data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    now = _now()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(cid), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Contact introuvable."}
        cur_c = dict(row)
        updates: List[str] = ["updated_at = ?"]
        params: List[Any] = [now]
        activity_notes: List[str] = []

        if "status" in data and data["status"] in db.VALID_STATUSES:
            new_st = str(data["status"])
            if new_st != cur_c.get("status"):
                updates.append("status = ?")
                params.append(new_st)
                activity_notes.append(f"Statut mis à jour : {cur_c.get('status') or 'new'} -> {new_st}")

        if "deal_value" in data and data["deal_value"] is not None:
            try:
                dv = max(0.0, float(data["deal_value"]))
                updates.append("deal_value = ?")
                params.append(dv)
            except (ValueError, TypeError):
                pass

        if "assigned_to" in data and data["assigned_to"] is not None:
            rep = str(data["assigned_to"]).strip()[:60]
            updates.append("assigned_to = ?")
            params.append(rep)
            if rep and rep != (cur_c.get("assigned_to") or ""):
                activity_notes.append(f"Assigné à : {rep}")

        if "add_tag" in data and str(data["add_tag"] or "").strip():
            merged = db.merge_tags(cur_c.get("tags") or "", str(data["add_tag"]).strip())
            updates.append("tags = ?")
            params.append(merged)

        params.append(int(cid))
        conn.execute(f"UPDATE contacts SET {', '.join(updates)} WHERE id = ?", tuple(params))

        for note in activity_notes:
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'status_change', ?, ?)",
                (int(cid), note, now),
            )
        updated_row = dict(conn.execute("SELECT * FROM contacts WHERE id = ?", (int(cid),)).fetchone())

    enrich_contacts_with_strength([updated_row], workspace_id=ws_id)
    return {"ok": True, "contact": updated_row}


# ==============================================================================
# 3. FICHE 360° UNIFIÉE & RÉSUMÉ IA 1-CLIC
# ==============================================================================


def get_contact_360_enrichment(cid: int, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM contacts WHERE id = ?", (int(cid),)).fetchone()
        if not row:
            return {"connection_strength": {}, "unified_timeline": [], "metrics": {}}
        c = dict(row)
        enrich_contacts_with_strength([c], workspace_id=ws_id)
        phone_tail = _norm_digits(c.get("phone") or "")

        timeline: List[Dict[str, Any]] = []
        wa_cnt = em_cnt = ord_cnt = evt_cnt = appt_cnt = 0
        total_spent = float((c.get("connection_strength") or {}).get("total_spent") or 0.0)

        # WhatsApp messages (contact_id OR matching phone digits)
        try:
            if phone_tail:
                wa_rows = conn.execute(
                    """
                    SELECT from_me, body, COALESCE(NULLIF(sent_at,''), created_at) AS at
                    FROM whatsapp_messages
                    WHERE contact_id = ? OR REPLACE(REPLACE(phone, ' ', ''), '+', '') LIKE ?
                    ORDER BY id DESC LIMIT 20
                    """,
                    (int(cid), f"%{phone_tail}"),
                ).fetchall()
            else:
                wa_rows = conn.execute(
                    """
                    SELECT from_me, body, COALESCE(NULLIF(sent_at,''), created_at) AS at
                    FROM whatsapp_messages WHERE contact_id = ? ORDER BY id DESC LIMIT 20
                    """,
                    (int(cid),),
                ).fetchall()
            wa_cnt = len(wa_rows)
            for r in wa_rows:
                direction = "Envoyé (MSF)" if int(r["from_me"] or 0) else "Reçu (Client)"
                timeline.append({
                    "kind": "whatsapp",
                    "channel": "whatsapp",
                    "icon": "💬",
                    "title": f"WhatsApp · {direction}",
                    "detail": (r["body"] or "").strip()[:140] or "[Média]",
                    "at": r["at"] or "",
                })
        except Exception:
            pass

        # Emails
        try:
            em_rows = conn.execute(
                "SELECT subject, status, opened_count, sent_at FROM email_logs WHERE contact_id = ? ORDER BY id DESC LIMIT 15",
                (int(cid),),
            ).fetchall()
            em_cnt = len(em_rows)
            for r in em_rows:
                op = int(r["opened_count"] or 0)
                timeline.append({
                    "kind": "email",
                    "channel": "emails",
                    "icon": "✉️",
                    "title": f"Email : {r['subject'] or '(Sans objet)'}",
                    "detail": f"Statut : {r['status'] or 'sent'}" + (f" · Ouvert {op}×" if op > 0 else ""),
                    "at": r["sent_at"] or "",
                })
        except Exception:
            pass

        # Student Payments
        try:
            pay_rows = conn.execute(
                "SELECT course_name, amount_paid, payment_method, COALESCE(NULLIF(paid_at,''), created_at) AS at FROM student_payments WHERE contact_id = ? ORDER BY id DESC LIMIT 15",
                (int(cid),),
            ).fetchall()
            for r in pay_rows:
                amt = float(r["amount_paid"] or 0.0)
                timeline.append({
                    "kind": "payment",
                    "channel": "finances",
                    "icon": "💰",
                    "title": f"Paiement Académie : {r['course_name'] or 'Formation'}",
                    "detail": f"{int(amt):,} FCFA ({r['payment_method'] or 'Cash'})".replace(",", " "),
                    "at": r["at"] or "",
                })
        except Exception:
            pass

        # Catalog Orders
        try:
            ord_rows = conn.execute(
                "SELECT order_ref, item_title, total_amount, payment_status, created_at FROM catalog_orders WHERE contact_id = ? ORDER BY id DESC LIMIT 15",
                (int(cid),),
            ).fetchall()
            ord_cnt = len(ord_rows)
            for r in ord_rows:
                amt = float(r["total_amount"] or 0.0)
                timeline.append({
                    "kind": "order",
                    "channel": "finances",
                    "icon": "🛒",
                    "title": f"Commande {r['order_ref']} : {r['item_title']}",
                    "detail": f"{int(amt):,} FCFA · {r['payment_status'] or 'pending'}".replace(",", " "),
                    "at": r["created_at"] or "",
                })
        except Exception:
            pass

        # Event Registrations
        try:
            evt_rows = conn.execute(
                """
                SELECT r.ticket_code, r.ticket_tier, r.ticket_price, r.created_at, e.title AS event_title
                FROM event_registrations r
                LEFT JOIN vip_events e ON e.id = r.event_id
                WHERE r.contact_id = ? ORDER BY r.id DESC LIMIT 10
                """,
                (int(cid),),
            ).fetchall()
            evt_cnt = len(evt_rows)
            for r in evt_rows:
                amt = float(r["ticket_price"] or 0.0)
                timeline.append({
                    "kind": "event",
                    "channel": "finances",
                    "icon": "🎟️",
                    "title": f"Inscription : {r['event_title'] or 'Événement MSF'}",
                    "detail": f"Ticket {r['ticket_code']} · Formule {r['ticket_tier']} ({int(amt):,} FCFA)".replace(",", " "),
                    "at": r["created_at"] or "",
                })
        except Exception:
            pass

        # Quotes
        try:
            q_rows = conn.execute(
                "SELECT quote_num, title, total_amount, currency, status, created_at FROM quotes WHERE contact_id = ? ORDER BY id DESC LIMIT 10",
                (int(cid),),
            ).fetchall()
            for r in q_rows:
                amt = float(r["total_amount"] or 0.0)
                timeline.append({
                    "kind": "quote",
                    "channel": "finances",
                    "icon": "📄",
                    "title": f"Devis {r['quote_num']} : {r['title']}",
                    "detail": f"{int(amt):,} {r['currency'] or 'FCFA'} · {r['status']}".replace(",", " "),
                    "at": r["created_at"] or "",
                })
        except Exception:
            pass

        # Appointments
        try:
            ap_rows = conn.execute(
                "SELECT topic, mode, appointment_date, appointment_time, status, created_at FROM appointments WHERE contact_id = ? ORDER BY id DESC LIMIT 10",
                (int(cid),),
            ).fetchall()
            appt_cnt = len(ap_rows)
            for r in ap_rows:
                timeline.append({
                    "kind": "appointment",
                    "channel": "notes",
                    "icon": "📅",
                    "title": f"RDV : {r['topic'] or 'Entretien'} ({r['mode'] or 'Présentiel'})",
                    "detail": f"{r['appointment_date']} {r['appointment_time']} · {r['status']}",
                    "at": r["created_at"] or "",
                })
        except Exception:
            pass

        # Academy Enrollments
        try:
            enr_rows = conn.execute(
                """
                SELECT e.cohort_id, e.status, e.enrolled_at, c.title AS cohort_title, c.code AS cohort_code
                FROM academy_enrollments e
                LEFT JOIN academy_cohorts c ON c.id = e.cohort_id
                WHERE e.contact_id = ? ORDER BY e.id DESC LIMIT 10
                """,
                (int(cid),),
            ).fetchall()
            for r in enr_rows:
                timeline.append({
                    "kind": "academy",
                    "channel": "finances",
                    "icon": "🎓",
                    "title": f"Cohorte {r['cohort_code'] or ''} : {r['cohort_title'] or 'Académie MSF'}",
                    "detail": f"Statut : {r['status'] or 'enrolled'}",
                    "at": r["enrolled_at"] or "",
                })
        except Exception:
            pass

        # Notes / Calls / Tasks
        try:
            act_rows = conn.execute(
                "SELECT kind, content, created_at FROM contact_activities WHERE contact_id = ? ORDER BY id DESC LIMIT 20",
                (int(cid),),
            ).fetchall()
            for r in act_rows:
                k = r["kind"] or "note"
                ic = "📞" if k == "call" else ("🤝" if k == "meeting" else ("📌" if k == "status_change" else "📝"))
                timeline.append({
                    "kind": k,
                    "channel": "notes",
                    "icon": ic,
                    "title": f"Activité ({k})",
                    "detail": r["content"] or "",
                    "at": r["created_at"] or "",
                })
            task_rows = conn.execute(
                "SELECT title, due_date, done, created_at FROM contact_tasks WHERE contact_id = ? ORDER BY id DESC LIMIT 10",
                (int(cid),),
            ).fetchall()
            for r in task_rows:
                timeline.append({
                    "kind": "task",
                    "channel": "notes",
                    "icon": "⏰",
                    "title": f"Rappel ({r['due_date']})" + (" ✅" if int(r["done"] or 0) else ""),
                    "detail": r["title"] or "",
                    "at": r["created_at"] or "",
                })
        except Exception:
            pass

    timeline.sort(key=lambda x: str(x.get("at") or ""), reverse=True)
    return {
        "connection_strength": c.get("connection_strength") or {},
        "unified_timeline": timeline[:60],
        "metrics": {
            "total_spent": total_spent,
            "wa_count": wa_cnt,
            "email_count": em_cnt,
            "orders_count": ord_cnt,
            "events_count": evt_cnt,
            "appts_count": appt_cnt,
        },
    }


def generate_ai_contact_brief(cid: int, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM contacts WHERE id = ?", (int(cid),)).fetchone()
    if not row:
        return {"ok": False, "error": "Contact introuvable."}
    c = dict(row)
    enr = get_contact_360_enrichment(int(cid), workspace_id=ws_id)
    cs = enr["connection_strength"]
    metrics = enr["metrics"]
    tl = enr["unified_timeline"]

    name = (c.get("full_name") or "").strip() or c.get("email") or c.get("phone") or "Contact"
    first_name = name.split(" ")[0] if name and not name.startswith("+") and "@" not in name else "Bonjour"
    tier = cs.get("tier") or "weak"
    score = int(cs.get("score") or 0)
    spent = int(float(metrics.get("total_spent") or 0))
    status = (c.get("status") or "new").lower()
    has_phone = bool((c.get("phone") or "").strip())
    has_email = db.is_real_email(c.get("email") or "")
    best_ch = "whatsapp" if has_phone else ("email" if has_email else "phone")

    headline = (
        f"{name} · Relation {cs.get('label', 'Faible')} ({score}/100) · "
        f"{int(cs.get('touchpoints') or 0)} interaction(s)"
        + (f" · {spent:,} FCFA engagés".replace(",", " ") if spent > 0 else "")
    )

    highlights: List[str] = []
    if c.get("company"):
        highlights.append(f"Entreprise / Structure : {c['company']}" + (f" ({c['industry']})" if c.get("industry") else ""))
    if cs.get("strongest_rep"):
        highlights.append(f"Commercial référent le plus proche : {cs['strongest_rep']}")
    if metrics.get("wa_count") or metrics.get("email_count"):
        highlights.append(f"Échanges enregistrés : {metrics.get('wa_count', 0)} message(s) WhatsApp, {metrics.get('email_count', 0)} email(s).")
    if metrics.get("events_count") or metrics.get("orders_count"):
        highlights.append(f"Historique offres : {metrics.get('events_count', 0)} inscription(s) événement, {metrics.get('orders_count', 0)} commande(s) catalogue.")
    if tl:
        latest = tl[0]
        highlights.append(f"Dernier point de contact ({str(latest.get('at') or '')[:10]}) : {latest.get('title')} — {str(latest.get('detail') or '')[:90]}")
    if not highlights:
        highlights.append(f"Score de qualification initial : {int(c.get('lead_score') or 0)}/100 · Canal prioritaire : {best_ch.upper()}.")

    ws_id_c = max(1, int(c.get("workspace_id") or 1))
    ws_name_c = (db.get_workspace(ws_id_c).get("name") or ("MSF GROUP" if ws_id_c == 1 else "notre équipe")).strip()
    if tier == "cooling":
        nba_title = "Réactiver la relation (En refroidissement)"
        nba_reason = "Des échanges existent déjà mais aucun contact récent n'a maintenu la dynamique."
        if ws_id_c == 1:
            draft = (
                f"Bonjour {first_name} 👋, ici l'équipe MSF GROUP. Nous revenions prendre de vos nouvelles suite à nos derniers échanges "
                "et vous partager nos nouvelles sessions pratiques (Home Tuition Kids, IA Recherche, Puériculture & Anglais). "
                "Quel créneau vous conviendrait pour un point rapide de 5 minutes ?"
            )
        else:
            draft = (
                f"Bonjour {first_name} 👋, ici l'équipe {ws_name_c}. Nous revenions prendre de vos nouvelles suite à nos derniers échanges. "
                "Quel créneau vous conviendrait pour un point rapide de 5 minutes ?"
            )
    elif status == "client" or spent > 0:
        nba_title = "Fidélisation & Vente Additionnelle (Client Actif)"
        nba_reason = "Relation solide avec historique d'achat : idéal pour proposer une offre complémentaire."
        if ws_id_c == 1:
            draft = (
                f"Bonjour {first_name} 🌟, merci pour votre confiance envers MSF GROUP ! "
                "En tant que client privilégié, vous bénéficiez d'un tarif préférentiel sur nos prochaines formations certifiantes et du programme Ambassadeur CBA. "
                "Souhaitez-vous que je vous envoie le programme ?"
            )
        else:
            draft = (
                f"Bonjour {first_name} 🌟, merci pour votre confiance envers {ws_name_c} ! "
                "En tant que client privilégié, souhaitez-vous découvrir nos prochaines offres et avantages réservés ?"
            )
    elif int(c.get("lead_score") or 0) >= 65 or tier == "very_strong":
        nba_title = "Closing Prioritaire (Lead Chaud)"
        nba_reason = "Score élevé et signaux d'engagement favorables : proposer une réservation ferme aujourd'hui."
        draft = (
            f"Bonjour {first_name} 🚀, pour faire suite à votre intérêt, il reste quelques disponibilités chez {ws_name_c}. "
            "Souhaitez-vous réserver dès maintenant ou planifier un appel de 10 min ?"
        )
    else:
        nba_title = "Premier Contact de Qualification"
        nba_reason = "Peu ou pas d'historique direct : engager la conversation avec une offre découverte."
        draft = (
            f"Bonjour {first_name} 👋, ici {ws_name_c}. "
            "Souhaitez-vous recevoir notre catalogue officiel ou planifier un échange rapide de 15 minutes ?"
        )

    return {
        "ok": True,
        "contact_id": int(cid),
        "headline": headline,
        "highlights": highlights[:5],
        "connection_strength": cs,
        "next_best_action": {
            "title": nba_title,
            "channel": best_ch,
            "reason": nba_reason,
            "draft_message": draft,
        },
    }


# ==============================================================================
# 4. RECHERCHE UNIVERSELLE MULTI-OBJETS (CTRL+K STYLE ATTIO)
# ==============================================================================


def universal_search(q: str, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    ensure_attio_schema(ws_id)
    try:
        events_hub.ensure_default_event(ws_id)
    except Exception:
        pass
    try:
        academy_hub.ensure_default_cohorts_seeded(ws_id)
    except Exception:
        pass

    ql = (q or "").strip().lower()
    if len(ql) < 1:
        return {"ok": True, "contacts": [], "companies": [], "events": [], "cohorts": [], "views": list_saved_views(ws_id)[:5]}

    like = f"%{ql}%"
    contacts_out: List[Dict[str, Any]] = []
    companies_out: List[Dict[str, Any]] = []
    events_out: List[Dict[str, Any]] = []
    cohorts_out: List[Dict[str, Any]] = []
    views_out: List[Dict[str, Any]] = []

    with db.get_conn() as conn:
        c_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, full_name, email, phone, company, status, lead_score, assigned_to, last_contacted_at
                FROM contacts
                WHERE COALESCE(workspace_id, 1) = ?
                  AND (LOWER(COALESCE(full_name,'')) LIKE ? OR LOWER(COALESCE(email,'')) LIKE ? OR LOWER(COALESCE(phone,'')) LIKE ? OR LOWER(COALESCE(company,'')) LIKE ? OR LOWER(COALESCE(tags,'')) LIKE ?)
                ORDER BY lead_score DESC, id DESC LIMIT 6
                """,
                (ws_id, like, like, like, like, like),
            ).fetchall()
        ]
        enrich_contacts_with_strength(c_rows, workspace_id=ws_id)
        contacts_out = c_rows

        comp_rows = conn.execute(
            """
            SELECT company, COUNT(*) AS cnt, MAX(industry) AS industry, MAX(lead_score) AS top_score
            FROM contacts
            WHERE COALESCE(workspace_id, 1) = ? AND TRIM(COALESCE(company,'')) != ''
              AND LOWER(company) LIKE ?
            GROUP BY LOWER(TRIM(company))
            ORDER BY cnt DESC, top_score DESC LIMIT 4
            """,
            (ws_id, like),
        ).fetchall()
        companies_out = [dict(r) for r in comp_rows]

        try:
            ev_rows = conn.execute(
                """
                SELECT id, slug, title, event_date, price
                FROM vip_events
                WHERE COALESCE(workspace_id, 1) = ? AND (LOWER(title) LIKE ? OR LOWER(slug) LIKE ? OR LOWER(COALESCE(subtitle,'')) LIKE ?)
                ORDER BY id DESC LIMIT 4
                """,
                (ws_id, like, like, like),
            ).fetchall()
            events_out = [dict(r) for r in ev_rows]
        except Exception:
            pass

        try:
            coh_rows = conn.execute(
                """
                SELECT id, code, title, center, tuition_fee
                FROM academy_cohorts
                WHERE COALESCE(workspace_id, 1) = ? AND (LOWER(code) LIKE ? OR LOWER(title) LIKE ? OR LOWER(course_name) LIKE ?)
                ORDER BY id DESC LIMIT 4
                """,
                (ws_id, like, like, like),
            ).fetchall()
            cohorts_out = [dict(r) for r in coh_rows]
        except Exception:
            pass

        vw_rows = conn.execute(
            """
            SELECT id, slug, name, icon, filters_json, sort_by
            FROM attio_saved_views
            WHERE COALESCE(workspace_id, 1) = ? AND (LOWER(name) LIKE ? OR LOWER(description) LIKE ?)
            ORDER BY id ASC LIMIT 4
            """,
            (ws_id, like, like),
        ).fetchall()
        for r in vw_rows:
            d = dict(r)
            try:
                d["filters"] = json.loads(d.get("filters_json") or "{}")
            except Exception:
                d["filters"] = {}
            views_out.append(d)

    return {
        "ok": True,
        "contacts": contacts_out,
        "companies": companies_out,
        "events": events_out,
        "cohorts": cohorts_out,
        "views": views_out,
    }
