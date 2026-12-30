"""Executive Daily Brief ('Presidential Brief') & strategic recommendations."""

from datetime import datetime
from typing import Any, Dict, List
from urllib.parse import quote as _url_quote

import db
import payments_hub


def get_commission_rate(workspace_id: int = 1) -> float:
    """Return configured commercial commission percentage (0-100, default 10%)."""
    raw = db.get_app_setting(f"team_commission_pct_ws_{int(workspace_id or 1)}", "10")
    try:
        return round(min(100.0, max(0.0, float(raw))), 2)
    except (TypeError, ValueError):
        return 10.0


def set_commission_rate(pct: float, workspace_id: int = 1) -> float:
    """Persist commercial commission percentage (0-100) for a workspace."""
    try:
        val = round(min(100.0, max(0.0, float(pct))), 2)
    except (TypeError, ValueError):
        val = 10.0
    db.set_app_setting(f"team_commission_pct_ws_{int(workspace_id or 1)}", str(val))
    return val


def get_workspace_tracking_slugs(workspace_id: int = 1) -> Dict[str, str]:
    """Fetch active VIP event slug and primary training/lead form slug for rep links."""
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        ev = conn.execute(
            "SELECT slug FROM vip_events WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 1",
            (ws_id,),
        ).fetchone()
        fm = conn.execute(
            "SELECT slug FROM lead_forms WHERE COALESCE(workspace_id, 1) = ? ORDER BY (CASE WHEN form_kind = 'training' THEN 0 ELSE 1 END), id DESC LIMIT 1",
            (ws_id,),
        ).fetchone()
    return {
        "event_slug": (ev["slug"] if ev and ev["slug"] else "lome-12-dec"),
        "form_slug": (fm["slug"] if fm and fm["slug"] else ""),
    }


def build_rep_links(
    username: str,
    base_url: str,
    event_slug: str = "",
    form_slug: str = "",
    workspace_id: int = 1,
) -> Dict[str, str]:
    """Build personalized ?rep= tracking links for Event, Form, Booking, Catalog, Voucher, Quiz & Rep Portal."""
    import growth_pack

    uname = (username or "").strip()
    base = (base_url or "").strip().rstrip("/")
    if not uname or uname == "Non assigné":
        return {}
    q = _url_quote(uname, safe="")
    prefix = base if base.startswith(("http://", "https://")) else ""
    tok = growth_pack.make_rep_portal_token(uname, workspace_id)
    return {
        "event": f"{prefix}/event/{event_slug}?rep={q}" if event_slug else "",
        "form": f"{prefix}/f/{form_slug}?rep={q}" if form_slug else "",
        "booking": f"{prefix}/rdv?rep={q}",
        "catalog": f"{prefix}/catalogue?rep={q}",
        "commerce_offer": f"{prefix}/offre-gestion-commerce?rep={q}",
        "commerce_plaquettes": f"{prefix}/plaquettes-commerce?rep={q}",
        "commerce_census": f"{prefix}/recensement-commerce?rep={q}",
        "voucher": f"{prefix}/bon/VIP15K?rep={q}",
        "quiz": f"{prefix}/test-niveau?rep={q}",
        "portal": f"{prefix}/mon-equipe/{tok}",
    }


def get_monthly_target(workspace_id: int = 1) -> float:
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            (f"monthly_revenue_target_ws_{workspace_id}",),
        ).fetchone()
    try:
        return max(0.0, float(row["value"])) if row and row["value"] else 1500000.0
    except (TypeError, ValueError):
        return 1500000.0


def set_monthly_target(amount: float, workspace_id: int = 1) -> float:
    val = max(0.0, float(amount or 0))
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (f"monthly_revenue_target_ws_{workspace_id}", str(val)),
        )
    return val


def generate_executive_brief(workspace_id: int = 1) -> Dict[str, Any]:
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    month_prefix = now.strftime("%Y-%m")
    ws = db.get_workspace(workspace_id)
    currency = ws.get("currency") or "FCFA"
    monthly_target = get_monthly_target(workspace_id)

    with db.get_conn() as conn:
        total_contacts = conn.execute(
            "SELECT COUNT(*) FROM contacts WHERE COALESCE(workspace_id, 1) = ?",
            (workspace_id,),
        ).fetchone()[0]
        contacted_or_more = conn.execute(
            "SELECT COUNT(*) FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND status IN ('contacted', 'followup', 'client')",
            (workspace_id,),
        ).fetchone()[0]
        clients_count = conn.execute(
            "SELECT COUNT(*) FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND status = 'client'",
            (workspace_id,),
        ).fetchone()[0]
        hot_leads = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, full_name, email, phone, company, lead_score, status, deal_value
                FROM contacts
                WHERE COALESCE(workspace_id, 1) = ? AND status NOT IN ('client', 'unsubscribed')
                ORDER BY lead_score DESC, updated_at DESC
                LIMIT 5
                """,
                (workspace_id,),
            ).fetchall()
        ]
        month_revenue = float(
            conn.execute(
                "SELECT COALESCE(SUM(amount_paid), 0) FROM student_payments WHERE COALESCE(workspace_id, 1) = ? AND paid_at LIKE ?",
                (workspace_id, f"{month_prefix}%"),
            ).fetchone()[0]
            or 0
        )
        total_revenue = float(
            conn.execute(
                "SELECT COALESCE(SUM(amount_paid), 0) FROM student_payments WHERE COALESCE(workspace_id, 1) = ?",
                (workspace_id,),
            ).fetchone()[0]
            or 0
        )
        today_appointments = [
            dict(r)
            for r in conn.execute(
                "SELECT booking_ref, full_name, phone, topic, mode, appointment_time FROM appointments WHERE appointment_date = ? AND status = 'confirmed' ORDER BY appointment_time ASC",
                (today_str,),
            ).fetchall()
        ]
        overdue_tasks = [
            dict(r)
            for r in conn.execute(
                """
                SELECT t.id, t.title, t.due_date, c.full_name, c.phone
                FROM contact_tasks t
                LEFT JOIN contacts c ON c.id = t.contact_id
                WHERE t.done = 0 AND t.due_date != '' AND t.due_date <= ?
                ORDER BY t.due_date ASC
                LIMIT 8
                """,
                (today_str,),
            ).fetchall()
        ]
        total_registrations = conn.execute("SELECT COUNT(*) FROM form_submissions").fetchone()[0]

    unpaid = payments_hub.list_unpaid_balances(workspace_id=workspace_id)
    unpaid_total = sum(u["remaining_balance"] for u in unpaid)
    pct_target = round((month_revenue / monthly_target) * 100, 1) if monthly_target > 0 else 0.0
    conv_rate = round((clients_count / total_contacts) * 100, 1) if total_contacts > 0 else 0.0

    # Strategic AI-style executive recommendations
    recommendations: List[str] = []
    if unpaid:
        recommendations.append(
            f"💰 Recouvrement prioritaire : {len(unpaid)} apprenant(s) cumulent {int(round(unpaid_total)):,} {currency} de soldes restants. Lancez les relances WhatsApp 1-clic dans Paiements.".replace(",", " ")
        )
    if hot_leads:
        top = hot_leads[0]
        recommendations.append(
            f"🔥 Closing immédiat : {len(hot_leads)} prospect(s) chauds prêts à convertir (n°1 : {top['full_name'] or top['email']}, score {top['lead_score']}/100). Appelez-les aujourd'hui."
        )
    if overdue_tasks:
        recommendations.append(
            f"⏰ Discipline commerciale : {len(overdue_tasks)} tâche(s)/relance(s) arrivent à échéance aujourd'hui ou sont en retard."
        )
    if today_appointments:
        recommendations.append(
            f"📅 Agenda du jour : {len(today_appointments)} rendez-vous confirmé(s) aujourd'hui — vérifiez que WhatsApp est connecté pour les rappels H-2."
        )
    if monthly_target > 0 and month_revenue < monthly_target:
        gap = monthly_target - month_revenue
        recommendations.append(
            f"🎯 Cap sur l'objectif mensuel : il manque {int(round(gap)):,} {currency} pour atteindre 100 % de l'objectif ({pct_target} % réalisés).".replace(",", " ")
        )
    if not recommendations:
        recommendations.append("✅ Tous les indicateurs sont au vert ! Continuez la prospection et les séquences automatisées.")

    return {
        "generated_at": now.strftime("%d/%m/%Y à %H:%M"),
        "month": month_prefix,
        "workspace": ws,
        "currency": currency,
        "kpis": {
            "total_contacts": total_contacts,
            "contacted_or_more": contacted_or_more,
            "total_registrations": total_registrations,
            "clients_count": clients_count,
            "conversion_rate": conv_rate,
            "month_revenue": month_revenue,
            "total_revenue": total_revenue,
            "monthly_target": monthly_target,
            "target_pct": pct_target,
            "unpaid_count": len(unpaid),
            "unpaid_total": unpaid_total,
        },
        "hot_leads": hot_leads,
        "unpaid_top": unpaid[:6],
        "today_appointments": today_appointments,
        "overdue_tasks": overdue_tasks,
        "recommendations": recommendations,
    }


def _build_rep_alias_map(users: List[Dict[str, Any]]) -> Dict[str, str]:
    """Build case-insensitive lookup mapping username, display_name, and unique first names -> canonical username."""
    alias_map: Dict[str, str] = {}
    first_buckets: Dict[str, List[str]] = {}
    for u in users:
        uname = (u.get("username") or "").strip()
        if not uname:
            continue
        alias_map[uname.lower()] = uname
        dn = (u.get("display_name") or "").strip()
        if dn:
            alias_map.setdefault(dn.lower(), uname)
            first = dn.lower().split()[0]
            if first:
                first_buckets.setdefault(first, [])
                if uname not in first_buckets[first]:
                    first_buckets[first].append(uname)
    for first, unames in first_buckets.items():
        if len(unames) == 1:
            alias_map.setdefault(first, unames[0])
    return alias_map


def compute_sales_leaderboard(workspace_id: int = 1, public_base_url: str = "") -> Dict[str, Any]:
    """#6 Sales Team Leaderboard & Commercial KPIs per team member + ?rep= links & commissions."""
    ws_id = int(workspace_id or 1)
    ws = db.get_workspace(ws_id)
    currency = ws.get("currency") or "FCFA"
    commission_pct = get_commission_rate(ws_id)
    base_url = (public_base_url or ws.get("public_base_url") or "").strip().rstrip("/")
    slugs = get_workspace_tracking_slugs(ws_id)

    def _empty_rep(uname: str, display_name: str, role: str, phone: str = "", email: str = "") -> Dict[str, Any]:
        return {
            "username": uname,
            "display_name": display_name,
            "role": role,
            "phone": phone,
            "email": email,
            "leads_assigned": 0,
            "clients_closed": 0,
            "vip_tickets_total": 0,
            "vip_tickets_paid": 0,
            "orders_total": 0,
            "orders_paid": 0,
            "orders_revenue": 0.0,
            "pipeline_value": 0.0,
            "revenue_collected": 0.0,
            "commission_earned": 0.0,
            "conversion_rate": 0.0,
            "links": {},
        }

    with db.get_conn() as conn:
        users = [
            dict(r)
            for r in conn.execute(
                "SELECT id, username, display_name, role, COALESCE(phone, '') AS phone, COALESCE(email, '') AS email FROM users WHERE COALESCE(workspace_id, 1) = ? ORDER BY id ASC",
                (ws_id,),
            ).fetchall()
        ]
        alias_map = _build_rep_alias_map(users)
        reps: Dict[str, Dict[str, Any]] = {}
        lower_to_rep_key: Dict[str, str] = {}
        for u in users:
            uname = (u.get("username") or "").strip()
            if not uname:
                continue
            reps[uname] = _empty_rep(
                uname,
                (u.get("display_name") or uname).strip(),
                u.get("role") or "commercial",
                phone=(u.get("phone") or "").strip(),
                email=(u.get("email") or "").strip(),
            )
            lower_to_rep_key[uname.lower()] = uname

        def _ensure_rep(raw_key: str) -> Dict[str, Any]:
            cleaned = (raw_key or "").strip()
            if not cleaned or cleaned.lower() in ("non assigné", "non assigne"):
                canon = "Non assigné"
            else:
                low = cleaned.lower()
                if low in alias_map:
                    canon = alias_map[low]
                elif low in lower_to_rep_key:
                    canon = lower_to_rep_key[low]
                else:
                    canon = cleaned
                    lower_to_rep_key[low] = canon
            if canon not in reps:
                role = "pool" if canon == "Non assigné" else "équipe"
                reps[canon] = _empty_rep(canon, canon, role)
            return reps[canon]

        c_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(TRIM(assigned_to), ''), '') AS rep,
                   COUNT(*) AS total_leads,
                   SUM(CASE WHEN status = 'client' THEN 1 ELSE 0 END) AS clients,
                   SUM(CASE WHEN status != 'client' AND status != 'unsubscribed' THEN COALESCE(deal_value, 0) ELSE 0 END) AS pipeline
            FROM contacts
            WHERE COALESCE(workspace_id, 1) = ?
            GROUP BY rep
            """,
            (ws_id,),
        ).fetchall()

        for r in c_rows:
            entry = _ensure_rep(r["rep"] or "Non assigné")
            entry["leads_assigned"] += int(r["total_leads"] or 0)
            entry["clients_closed"] += int(r["clients"] or 0)
            entry["pipeline_value"] += float(r["pipeline"] or 0.0)

        p_rows = conn.execute(
            """
            SELECT COALESCE(
                       NULLIF(TRIM(sp.rep_username), ''),
                       NULLIF(TRIM(co.rep_username), ''),
                       NULLIF(TRIM(er.rep_username), ''),
                       NULLIF(TRIM(c.assigned_to), ''),
                       'Non assigné'
                   ) AS rep,
                   SUM(sp.amount_paid) AS rev
            FROM student_payments sp
            LEFT JOIN contacts c ON c.id = sp.contact_id
            LEFT JOIN catalog_orders co ON COALESCE(sp.order_ref, '') != '' AND co.order_ref = sp.order_ref
            LEFT JOIN event_registrations er ON COALESCE(sp.order_ref, '') != '' AND er.ticket_code = sp.order_ref
            WHERE COALESCE(sp.workspace_id, 1) = ?
            GROUP BY rep
            """,
            (ws_id,),
        ).fetchall()
        for r in p_rows:
            entry = _ensure_rep(r["rep"] or "Non assigné")
            entry["revenue_collected"] += float(r["rev"] or 0.0)

        t_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(TRIM(er.rep_username), ''), NULLIF(TRIM(c.assigned_to), ''), 'Non assigné') AS rep,
                   COUNT(*) AS tickets_total,
                   SUM(CASE WHEN LOWER(COALESCE(er.payment_status, '')) = 'paid' THEN 1 ELSE 0 END) AS tickets_paid
            FROM event_registrations er
            JOIN vip_events ve ON ve.id = er.event_id
            LEFT JOIN contacts c ON c.id = er.contact_id
            WHERE COALESCE(ve.workspace_id, 1) = ?
            GROUP BY rep
            """,
            (ws_id,),
        ).fetchall()
        for r in t_rows:
            entry = _ensure_rep(r["rep"] or "Non assigné")
            entry["vip_tickets_total"] += int(r["tickets_total"] or 0)
            entry["vip_tickets_paid"] += int(r["tickets_paid"] or 0)

        o_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(TRIM(co.rep_username), ''), NULLIF(TRIM(c.assigned_to), ''), 'Non assigné') AS rep,
                   COUNT(*) AS orders_total,
                   SUM(CASE WHEN LOWER(COALESCE(co.payment_status, '')) IN ('paid', 'delivered') THEN 1 ELSE 0 END) AS orders_paid,
                   SUM(CASE WHEN LOWER(COALESCE(co.payment_status, '')) IN ('paid', 'delivered') THEN COALESCE(co.total_amount, 0) ELSE 0 END) AS orders_revenue
            FROM catalog_orders co
            LEFT JOIN contacts c ON c.id = co.contact_id
            WHERE COALESCE(co.workspace_id, 1) = ?
            GROUP BY rep
            """,
            (ws_id,),
        ).fetchall()
        for r in o_rows:
            entry = _ensure_rep(r["rep"] or "Non assigné")
            entry["orders_total"] += int(r["orders_total"] or 0)
            entry["orders_paid"] += int(r["orders_paid"] or 0)
            entry["orders_revenue"] += float(r["orders_revenue"] or 0.0)

    ranked = []
    for rep in reps.values():
        leads = rep["leads_assigned"]
        clients = rep["clients_closed"]
        rep["conversion_rate"] = round((clients / leads) * 100, 1) if leads > 0 else 0.0
        if rep["username"] != "Non assigné":
            rep["commission_earned"] = round(rep["revenue_collected"] * (commission_pct / 100.0), 0)
            rep["links"] = build_rep_links(
                rep["username"],
                base_url,
                event_slug=slugs["event_slug"],
                form_slug=slugs["form_slug"],
                workspace_id=ws_id,
            )
        rep["score"] = round(
            rep["revenue_collected"] / 1000.0
            + clients * 25.0
            + (rep["vip_tickets_paid"] + rep["orders_paid"]) * 10.0
            + rep["pipeline_value"] / 5000.0,
            1,
        )
        ranked.append(rep)

    # Sort named reps first by revenue/orders/tickets/leads, keeping "Non assigné" at the bottom
    ranked.sort(
        key=lambda x: (
            x["username"] == "Non assigné",
            -x["revenue_collected"],
            -x["orders_paid"],
            -x["vip_tickets_paid"],
            -x["clients_closed"],
            -x["leads_assigned"],
        )
    )
    return {
        "currency": currency,
        "commission_pct": commission_pct,
        "base_url": base_url,
        "event_slug": slugs["event_slug"],
        "form_slug": slugs["form_slug"],
        "leaderboard": ranked,
        "team_members": [{"username": u["username"], "display_name": u.get("display_name") or u["username"]} for u in users],
    }


def _resolve_target_rep_canon(conn, username: str, ws_id: int) -> str:
    users = [
        dict(r)
        for r in conn.execute(
            "SELECT username, display_name FROM users WHERE COALESCE(workspace_id, 1) = ?",
            (ws_id,),
        ).fetchall()
    ]
    alias_map = _build_rep_alias_map(users)
    raw = (username or "").strip()
    if not raw or raw.lower() in ("non assigné", "non assigne"):
        return "Non assigné"
    return alias_map.get(raw.lower(), raw)


def get_rep_sales_audit(username: str, workspace_id: int = 1) -> Dict[str, Any]:
    """Return full sales breakdown (orders, payments, VIP tickets, payouts) attributed to a rep or pool."""
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        users = [
            dict(r)
            for r in conn.execute(
                "SELECT id, username, display_name, role FROM users WHERE COALESCE(workspace_id, 1) = ?",
                (ws_id,),
            ).fetchall()
        ]
        alias_map = _build_rep_alias_map(users)
        target_canon = _resolve_target_rep_canon(conn, username, ws_id)
        is_pool = target_canon == "Non assigné"

        def _matches(raw_val: str) -> bool:
            cleaned = (raw_val or "").strip()
            if not cleaned or cleaned.lower() in ("non assigné", "non assigne"):
                return is_pool
            if is_pool:
                return False
            resolved = alias_map.get(cleaned.lower(), cleaned)
            return resolved.lower() == target_canon.lower()

        all_orders = conn.execute(
            """
            SELECT co.*, COALESCE(c.assigned_to, '') AS contact_assigned_to
            FROM catalog_orders co
            LEFT JOIN contacts c ON c.id = co.contact_id
            WHERE COALESCE(co.workspace_id, 1) = ?
            ORDER BY co.id DESC
            """,
            (ws_id,),
        ).fetchall()
        orders = []
        for r in all_orders:
            d = dict(r)
            eff = (d.get("rep_username") or "").strip() or (d.get("contact_assigned_to") or "").strip()
            if _matches(eff):
                d["effective_rep"] = alias_map.get(eff.lower(), eff) if eff else "Non assigné"
                d["attribution_source"] = "commande" if (d.get("rep_username") or "").strip() else ("contact" if (d.get("contact_assigned_to") or "").strip() else "aucun")
                orders.append(d)

        all_payments = conn.execute(
            """
            SELECT sp.*,
                   COALESCE(c.assigned_to, '') AS contact_assigned_to,
                   COALESCE(co.rep_username, '') AS order_rep,
                   COALESCE(er.rep_username, '') AS ticket_rep
            FROM student_payments sp
            LEFT JOIN contacts c ON c.id = sp.contact_id
            LEFT JOIN catalog_orders co ON COALESCE(sp.order_ref, '') != '' AND co.order_ref = sp.order_ref
            LEFT JOIN event_registrations er ON COALESCE(sp.order_ref, '') != '' AND er.ticket_code = sp.order_ref
            WHERE COALESCE(sp.workspace_id, 1) = ?
            ORDER BY sp.paid_at DESC, sp.id DESC
            """,
            (ws_id,),
        ).fetchall()
        payments = []
        for r in all_payments:
            d = dict(r)
            if (d.get("rep_username") or "").strip():
                eff, src = d["rep_username"].strip(), "paiement"
            elif (d.get("order_rep") or "").strip():
                eff, src = d["order_rep"].strip(), "commande"
            elif (d.get("ticket_rep") or "").strip():
                eff, src = d["ticket_rep"].strip(), "billet"
            elif (d.get("contact_assigned_to") or "").strip():
                eff, src = d["contact_assigned_to"].strip(), "contact"
            else:
                eff, src = "", "aucun"
            if _matches(eff):
                d["effective_rep"] = alias_map.get(eff.lower(), eff) if eff else "Non assigné"
                d["attribution_source"] = src
                payments.append(d)

        all_tickets = conn.execute(
            """
            SELECT er.*, ve.title AS event_title, COALESCE(c.assigned_to, '') AS contact_assigned_to
            FROM event_registrations er
            JOIN vip_events ve ON ve.id = er.event_id
            LEFT JOIN contacts c ON c.id = er.contact_id
            WHERE COALESCE(ve.workspace_id, 1) = ?
            ORDER BY er.id DESC
            """,
            (ws_id,),
        ).fetchall()
        tickets = []
        for r in all_tickets:
            d = dict(r)
            eff = (d.get("rep_username") or "").strip() or (d.get("contact_assigned_to") or "").strip()
            if _matches(eff):
                d["effective_rep"] = alias_map.get(eff.lower(), eff) if eff else "Non assigné"
                tickets.append(d)

        payouts = []
        if not is_pool:
            all_payouts = conn.execute(
                "SELECT * FROM commission_payouts WHERE COALESCE(workspace_id, 1) = ? AND payee_type = 'rep' ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
            for r in all_payouts:
                d = dict(r)
                if _matches(d.get("payee_key") or ""):
                    payouts.append(d)

    return {
        "ok": True,
        "rep": target_canon,
        "is_pool": is_pool,
        "orders": orders,
        "payments": payments,
        "tickets": tickets,
        "payouts": payouts,
        "team_members": [{"username": u["username"], "display_name": u.get("display_name") or u["username"]} for u in users],
    }


def reset_rep_sales(
    username: str,
    workspace_id: int = 1,
    mode: str = "detach",
    unassign_contacts: bool = True,
) -> Dict[str, Any]:
    """Initialize/reset a rep's dashboard stats ('detach' keeps treasury payments; 'purge_test' removes test rows)."""
    ws_id = int(workspace_id or 1)
    mode_clean = (mode or "detach").strip().lower()
    if mode_clean not in ("detach", "purge_test"):
        mode_clean = "detach"

    audit = get_rep_sales_audit(username, ws_id)
    if audit.get("is_pool"):
        return {"ok": False, "error": "Impossible de réinitialiser le pool « Non assigné »."}
    target_canon = audit["rep"]

    order_ids = [int(o["id"]) for o in audit["orders"]]
    payment_ids = [int(p["id"]) for p in audit["payments"]]
    ticket_ids = [int(t["id"]) for t in audit["tickets"]]
    payout_ids = [int(p["id"]) for p in audit["payouts"]]

    with db.get_conn() as conn:
        users = [
            dict(r)
            for r in conn.execute(
                "SELECT username, display_name FROM users WHERE COALESCE(workspace_id, 1) = ?",
                (ws_id,),
            ).fetchall()
        ]
        alias_map = _build_rep_alias_map(users)
        target_aliases = {target_canon.lower()}
        for k, v in alias_map.items():
            if v.lower() == target_canon.lower():
                target_aliases.add(k)

        contacts_unassigned = 0
        contact_rows = conn.execute(
            "SELECT id, assigned_to, status FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND TRIM(COALESCE(assigned_to, '')) != ''",
            (ws_id,),
        ).fetchall()
        matching_contact_ids = [
            int(c["id"])
            for c in contact_rows
            if (c["assigned_to"] or "").strip().lower() in target_aliases
        ]

        if mode_clean == "purge_test":
            for pid in payment_ids:
                conn.execute("DELETE FROM student_payments WHERE id = ?", (pid,))
            for oid in order_ids:
                conn.execute("DELETE FROM catalog_orders WHERE id = ?", (oid,))
            for tid in ticket_ids:
                conn.execute("DELETE FROM event_registrations WHERE id = ?", (tid,))
            for pyid in payout_ids:
                conn.execute("DELETE FROM commission_payouts WHERE id = ?", (pyid,))
            if unassign_contacts and matching_contact_ids:
                for cid in matching_contact_ids:
                    rem_pay = conn.execute("SELECT COUNT(*) FROM student_payments WHERE contact_id = ?", (cid,)).fetchone()[0]
                    rem_ord = conn.execute(
                        "SELECT COUNT(*) FROM catalog_orders WHERE contact_id = ? AND LOWER(payment_status) IN ('paid', 'delivered')",
                        (cid,),
                    ).fetchone()[0]
                    if rem_pay == 0 and rem_ord == 0:
                        conn.execute(
                            "UPDATE contacts SET assigned_to = '', status = CASE WHEN status = 'client' THEN 'new' ELSE status END, deal_value = 0 WHERE id = ?",
                            (cid,),
                        )
                    else:
                        conn.execute("UPDATE contacts SET assigned_to = '' WHERE id = ?", (cid,))
                    contacts_unassigned += 1
        else:
            for oid in order_ids:
                conn.execute("UPDATE catalog_orders SET rep_username = '' WHERE id = ?", (oid,))
            for pid in payment_ids:
                conn.execute("UPDATE student_payments SET rep_username = '' WHERE id = ?", (pid,))
            for tid in ticket_ids:
                conn.execute("UPDATE event_registrations SET rep_username = '' WHERE id = ?", (tid,))
            for pyid in payout_ids:
                conn.execute("DELETE FROM commission_payouts WHERE id = ?", (pyid,))
            if unassign_contacts and matching_contact_ids:
                for cid in matching_contact_ids:
                    conn.execute("UPDATE contacts SET assigned_to = '' WHERE id = ?", (cid,))
                    contacts_unassigned += 1

    return {
        "ok": True,
        "rep": target_canon,
        "mode": mode_clean,
        "orders_affected": len(order_ids),
        "payments_affected": len(payment_ids),
        "tickets_affected": len(ticket_ids),
        "payouts_removed": len(payout_ids),
        "contacts_unassigned": contacts_unassigned,
    }


def get_director_wa_phone(workspace_id: int = 1) -> str:
    return db.get_app_setting(f"director_wa_ws_{int(workspace_id or 1)}", "")


def set_director_wa_phone(phone: str, workspace_id: int = 1) -> str:
    import wa_client
    formatted = wa_client.format_plus_phone(phone) if phone else ""
    db.set_app_setting(f"director_wa_ws_{int(workspace_id or 1)}", formatted)
    return formatted


def send_daily_brief_whatsapp(workspace_id: int = 1, phone_override: str = "") -> Dict[str, Any]:
    """Send the Presidential Daily Brief directly to the Director's WhatsApp."""
    import wa_client
    phone = wa_client.format_plus_phone(phone_override) if phone_override else get_director_wa_phone(workspace_id)
    if not phone:
        return {"ok": False, "error": "Numéro WhatsApp du Directeur non configuré."}
    if phone_override:
        set_director_wa_phone(phone, workspace_id)

    b = generate_executive_brief(workspace_id)
    k = b["kpis"]
    cur = b["currency"]
    ws_name = b["workspace"].get("name") or "ContactsHub"
    fmt_m = lambda v: f"{int(round(float(v or 0))):,}".replace(",", " ") + f" {cur}"

    lines = [
        f"👑 *BRIEFING EXÉCUTIF DU JOUR — {ws_name}*",
        f"📅 {b['generated_at']}",
        "",
        f"💰 *CA du mois :* {fmt_m(k['month_revenue'])} ({k['target_pct']}% de l'objectif {fmt_m(k['monthly_target'])})",
        f"👥 *Base :* {k['total_contacts']} contacts · {k['clients_count']} clients ({k['conversion_rate']}% conv.)",
        f"⚠️ *Impayés à recouvrer :* {fmt_m(k['unpaid_total'])} ({k['unpaid_count']} dossier(s))",
        f"📅 *RDV aujourd'hui :* {len(b.get('today_appointments') or [])}",
        "",
        "*🎯 Actions prioritaires :*",
    ]
    for rec in (b.get("recommendations") or [])[:4]:
        lines.append(f"• {rec}")

    res = wa_client.bridge_post("/send", {"phone": phone, "text": "\n".join(lines)}, timeout=15.0, workspace_id=workspace_id)
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "WhatsApp non connecté."}
    return {"ok": True, "phone": phone}


