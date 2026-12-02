import io
from datetime import datetime
from typing import Any, Dict, List, Optional

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

import db
import executive_brief


_DEFAULT_SUITS = ["#02283d", "#006e89", "#0e89ab", "#312e81", "#78350f", "#065f46", "#334155"]
_DEFAULT_SKINS = ["#8d5524", "#6f4122", "#a5694f", "#c68642", "#7b4b2a"]


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or val == "":
            return default
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _rag_status(pct: float) -> str:
    if pct >= 75.0:
        return "green"
    if pct >= 40.0:
        return "amber"
    return "red"


def _compute_live_metrics(workspace_id: int) -> Dict[str, float]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        sp_rev = float(
            conn.execute(
                "SELECT COALESCE(SUM(amount_paid), 0) FROM student_payments WHERE COALESCE(workspace_id, 1) = ?",
                (ws_id,),
            ).fetchone()[0]
            or 0.0
        )
        ev_rev = float(
            conn.execute(
                """
                SELECT COALESCE(SUM(er.amount_paid), 0)
                FROM event_registrations er
                JOIN vip_events ve ON ve.id = er.event_id
                WHERE COALESCE(ve.workspace_id, 1) = ?
                  AND LOWER(COALESCE(er.payment_status, 'pending')) = 'paid'
                """,
                (ws_id,),
            ).fetchone()[0]
            or 0.0
        )
        cat_rev = float(
            conn.execute(
                """
                SELECT COALESCE(SUM(total_amount), 0)
                FROM catalog_orders
                WHERE COALESCE(workspace_id, 1) = ?
                  AND LOWER(COALESCE(payment_status, 'pending')) = 'paid'
                """,
                (ws_id,),
            ).fetchone()[0]
            or 0.0
        )
        total_leads = int(
            conn.execute(
                "SELECT COUNT(*) FROM contacts WHERE COALESCE(workspace_id, 1) = ?",
                (ws_id,),
            ).fetchone()[0]
            or 0
        )
        clients_count = int(
            conn.execute(
                """
                SELECT COUNT(DISTINCT id) FROM contacts
                WHERE COALESCE(workspace_id, 1) = ?
                  AND (LOWER(COALESCE(status, '')) = 'client'
                       OR EXISTS (SELECT 1 FROM student_payments sp WHERE sp.contact_id = contacts.id))
                """,
                (ws_id,),
            ).fetchone()[0]
            or 0
        )
        bootcamp_paid = int(
            conn.execute(
                """
                SELECT COUNT(*)
                FROM event_registrations er
                JOIN vip_events ve ON ve.id = er.event_id
                WHERE COALESCE(ve.workspace_id, 1) = ?
                  AND LOWER(COALESCE(er.payment_status, 'pending')) = 'paid'
                """,
                (ws_id,),
            ).fetchone()[0]
            or 0
        )
        open_tasks = int(
            conn.execute(
                """
                SELECT COUNT(*)
                FROM contact_tasks ct
                JOIN contacts c ON c.id = ct.contact_id
                WHERE COALESCE(c.workspace_id, 1) = ? AND COALESCE(ct.done, 0) = 0
                """,
                (ws_id,),
            ).fetchone()[0]
            or 0
        )

    revenue = round(sp_rev + ev_rev + cat_rev, 0)
    conv_rate = round((clients_count / total_leads) * 100.0, 1) if total_leads > 0 else 0.0
    return {
        "revenue_collected": revenue,
        "clients_count": float(clients_count),
        "total_leads": float(total_leads),
        "conversion_rate": conv_rate,
        "bootcamp_paid": float(bootcamp_paid),
        "open_tasks": float(open_tasks),
    }


def _ensure_workspace_strategy(conn: Any, ws_id: int) -> None:
    if conn.execute("SELECT COUNT(*) FROM codir_strategy WHERE workspace_id = ?", (ws_id,)).fetchone()[0] == 0:
        now = datetime.now().isoformat(timespec="seconds")
        ws = db.get_workspace(ws_id)
        conn.execute(
            """
            INSERT INTO codir_strategy
            (workspace_id, title, period_label, vision, global_objective, revenue_target, clients_target, meeting_agenda, decisions_notes, updated_at)
            VALUES (?, ?, 'Décembre 2026 – Mars 2027', ?, ?, 3000000, 120, '', '', ?)
            """,
            (
                ws_id,
                f"Plan Stratégique — {ws.get('name') or 'MSF GROUP'}",
                "Excellence opérationnelle, croissance commerciale & accompagnement client.",
                "Atteindre 3 000 000 FCFA de chiffre d'affaires et convertir 120 clients actifs.",
                now,
            ),
        )


def get_codir_state(workspace_id: int = 1, public_base_url: str = "") -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    live = _compute_live_metrics(ws_id)
    ws = db.get_workspace(ws_id)
    leaderboard = executive_brief.compute_sales_leaderboard(ws_id, public_base_url)
    reps_by_user = {r["username"].lower(): r for r in leaderboard.get("reps", []) if r.get("username") and r["username"] != "Non assigné"}

    with db.get_conn() as conn:
        _ensure_workspace_strategy(conn, ws_id)
        strat = dict(conn.execute("SELECT * FROM codir_strategy WHERE workspace_id = ?", (ws_id,)).fetchone())
        pillars = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM codir_pillars WHERE COALESCE(workspace_id, 1) = ? ORDER BY sort_order ASC, id ASC",
                (ws_id,),
            ).fetchall()
        ]
        kpis_raw = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM codir_kpis WHERE COALESCE(workspace_id, 1) = ? ORDER BY id ASC",
                (ws_id,),
            ).fetchall()
        ]
        actions = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM codir_actions WHERE COALESCE(workspace_id, 1) = ? ORDER BY CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, id ASC",
                (ws_id,),
            ).fetchall()
        ]
        seats_raw = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM codir_seats WHERE COALESCE(workspace_id, 1) = ? ORDER BY is_chair DESC, seat_order ASC, id ASC",
                (ws_id,),
            ).fetchall()
        ]

    # Hydrate KPIs with live metrics where configured
    kpis: List[Dict[str, Any]] = []
    for k in kpis_raw:
        auto_key = (k.get("auto_metric") or "").strip()
        cur = float(live[auto_key]) if auto_key in live else float(k.get("current_value") or 0.0)
        tgt = max(0.0001, float(k.get("target_value") or 100.0))
        pct = min(100.0, round((cur / tgt) * 100.0, 1)) if tgt > 0 else 0.0
        k["current_value"] = cur
        k["target_value"] = float(k.get("target_value") or 0.0)
        k["pct"] = pct
        k["rag"] = _rag_status(pct)
        kpis.append(k)

    # Merge configured seats with real system users
    seats: List[Dict[str, Any]] = []
    linked_seen = set()
    for s in seats_raw:
        lu = (s.get("linked_username") or "").strip().lower()
        if lu:
            linked_seen.add(lu)
        rep = reps_by_user.get(lu) if lu else None
        s["crm_stats"] = rep or None
        s["is_auto_user"] = False
        seats.append(s)

    # Automatically add real team users who do not yet have an explicit CODIR seat
    idx_extra = len(seats)
    for uname_lower, rep in reps_by_user.items():
        if uname_lower in linked_seen:
            continue
        idx_extra += 1
        seats.append(
            {
                "id": -idx_extra,
                "workspace_id": ws_id,
                "linked_username": rep["username"],
                "display_name": rep.get("display_name") or rep["username"],
                "job_title": (rep.get("role") or "Commercial").capitalize(),
                "department": "Équipe CRM",
                "seat_order": idx_extra,
                "suit_color": _DEFAULT_SUITS[(idx_extra - 1) % len(_DEFAULT_SUITS)],
                "skin_tone": _DEFAULT_SKINS[(idx_extra - 1) % len(_DEFAULT_SKINS)],
                "hair_color": "#111827",
                "is_chair": 0,
                "status_label": "Connecté CRM",
                "crm_stats": rep,
                "is_auto_user": True,
            }
        )

    # Attach assigned strategic actions to each seat
    for s in seats:
        dn_l = (s.get("display_name") or "").strip().lower()
        jt_l = (s.get("job_title") or "").strip().lower()
        lu_l = (s.get("linked_username") or "").strip().lower()
        matched = []
        for a in actions:
            ow = (a.get("owner_name") or "").strip().lower()
            if not ow:
                continue
            if ow == dn_l or ow == jt_l or (lu_l and ow == lu_l) or (dn_l and dn_l in ow) or (ow in dn_l):
                matched.append(a)
        s["assigned_actions"] = matched
        s["actions_count"] = len(matched)

    actions_total = len(actions)
    actions_done = sum(1 for a in actions if (a.get("status") or "").lower() == "done")
    actions_pct = round((actions_done / actions_total) * 100.0, 1) if actions_total > 0 else 0.0
    rev_tgt = max(1.0, float(strat.get("revenue_target") or 3000000))
    cli_tgt = max(1.0, float(strat.get("clients_target") or 120))

    summary = {
        "revenue_collected": live["revenue_collected"],
        "revenue_target": rev_tgt,
        "revenue_pct": min(100.0, round((live["revenue_collected"] / rev_tgt) * 100.0, 1)),
        "clients_count": int(live["clients_count"]),
        "clients_target": int(cli_tgt),
        "clients_pct": min(100.0, round((live["clients_count"] / cli_tgt) * 100.0, 1)),
        "total_leads": int(live["total_leads"]),
        "conversion_rate": live["conversion_rate"],
        "bootcamp_paid": int(live["bootcamp_paid"]),
        "actions_total": actions_total,
        "actions_done": actions_done,
        "actions_pct": actions_pct,
        "seats_count": len(seats),
        "generated_at": datetime.now().strftime("%d/%m/%Y à %H:%M"),
    }

    return {
        "workspace": ws,
        "strategy": strat,
        "pillars": pillars,
        "kpis": kpis,
        "actions": actions,
        "seats": seats,
        "summary": summary,
    }


def update_strategy(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    now = datetime.now().isoformat(timespec="seconds")
    title = (data.get("title") or "Plan Stratégique CODIR").strip()
    global_obj = (data.get("global_objective") or "").strip()
    if not global_obj:
        return {"ok": False, "error": "L'objectif global est requis."}
    try:
        rev_tgt = max(0.0, float(data.get("revenue_target") or 0))
    except (TypeError, ValueError):
        rev_tgt = 3000000.0
    try:
        cli_tgt = max(1, int(data.get("clients_target") or 120))
    except (TypeError, ValueError):
        cli_tgt = 120

    with db.get_conn() as conn:
        _ensure_workspace_strategy(conn, ws_id)
        conn.execute(
            """
            UPDATE codir_strategy
            SET title = ?, period_label = ?, vision = ?, global_objective = ?,
                revenue_target = ?, clients_target = ?, meeting_agenda = ?, decisions_notes = ?, updated_at = ?
            WHERE workspace_id = ?
            """,
            (
                title,
                (data.get("period_label") or "").strip(),
                (data.get("vision") or "").strip(),
                global_obj,
                rev_tgt,
                cli_tgt,
                (data.get("meeting_agenda") or "").strip(),
                (data.get("decisions_notes") or "").strip(),
                now,
                ws_id,
            ),
        )
        row = dict(conn.execute("SELECT * FROM codir_strategy WHERE workspace_id = ?", (ws_id,)).fetchone())
    return {"ok": True, "strategy": row}


def save_pillar(workspace_id: int, data: Dict[str, Any], pid: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    title = (data.get("title") or "").strip()
    if not title:
        return {"ok": False, "error": "Titre du pilier requis."}
    code = (data.get("code") or "S1").strip().upper()[:12]
    desc = (data.get("description") or "").strip()
    owner = (data.get("owner_name") or "").strip()
    target_m = (data.get("target_metric") or "").strip()
    status = (data.get("status") or "on_track").strip().lower()
    if status not in ("on_track", "at_risk", "done", "paused"):
        status = "on_track"
    prog = max(0, min(100, _safe_int(data.get("progress"), 0)))
    sort_order = _safe_int(data.get("sort_order"), 0)
    now = datetime.now().isoformat(timespec="seconds")

    with db.get_conn() as conn:
        if pid:
            ex = conn.execute(
                "SELECT id FROM codir_pillars WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(pid), ws_id),
            ).fetchone()
            if not ex:
                return {"ok": False, "error": "Pilier introuvable."}
            conn.execute(
                """
                UPDATE codir_pillars
                SET code = ?, title = ?, description = ?, owner_name = ?, target_metric = ?, progress = ?, status = ?, sort_order = ?
                WHERE id = ?
                """,
                (code, title, desc, owner, target_m, prog, status, sort_order, int(pid)),
            )
            tid = int(pid)
        else:
            cur = conn.execute(
                """
                INSERT INTO codir_pillars
                (workspace_id, code, title, description, owner_name, target_metric, progress, status, sort_order, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ws_id, code, title, desc, owner, target_m, prog, status, sort_order, now),
            )
            tid = int(cur.lastrowid)
        row = dict(conn.execute("SELECT * FROM codir_pillars WHERE id = ?", (tid,)).fetchone())
    return {"ok": True, "item": row}


def delete_pillar(workspace_id: int, pid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM codir_pillars WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(pid), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


def save_kpi(workspace_id: int, data: Dict[str, Any], kid: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    name = (data.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "Nom du KPI requis."}
    pcode = (data.get("pillar_code") or "GLOBAL").strip().upper()[:12]
    unit = (data.get("unit") or "").strip()[:24]
    auto_m = (data.get("auto_metric") or "").strip()
    if auto_m not in ("", "revenue_collected", "clients_count", "total_leads", "conversion_rate", "bootcamp_paid", "open_tasks"):
        auto_m = ""
    cur_val = _safe_float(data.get("current_value"), 0.0)
    tgt_val = max(0.01, _safe_float(data.get("target_value"), 100.0))
    owner = (data.get("owner_name") or "").strip()
    now = datetime.now().isoformat(timespec="seconds")

    with db.get_conn() as conn:
        if kid:
            ex = conn.execute(
                "SELECT id FROM codir_kpis WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(kid), ws_id),
            ).fetchone()
            if not ex:
                return {"ok": False, "error": "KPI introuvable."}
            conn.execute(
                """
                UPDATE codir_kpis
                SET pillar_code = ?, name = ?, unit = ?, current_value = ?, target_value = ?, auto_metric = ?, owner_name = ?, updated_at = ?
                WHERE id = ?
                """,
                (pcode, name, unit, cur_val, tgt_val, auto_m, owner, now, int(kid)),
            )
            tid = int(kid)
        else:
            cur = conn.execute(
                """
                INSERT INTO codir_kpis
                (workspace_id, pillar_code, name, unit, current_value, target_value, auto_metric, owner_name, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ws_id, pcode, name, unit, cur_val, tgt_val, auto_m, owner, now),
            )
            tid = int(cur.lastrowid)
        row = dict(conn.execute("SELECT * FROM codir_kpis WHERE id = ?", (tid,)).fetchone())
    return {"ok": True, "item": row}


def delete_kpi(workspace_id: int, kid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM codir_kpis WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(kid), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


def save_action(workspace_id: int, data: Dict[str, Any], aid: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    title = (data.get("title") or "").strip()
    if not title:
        return {"ok": False, "error": "Titre de l'action requis."}
    pcode = (data.get("pillar_code") or "S1").strip().upper()[:12]
    owner = (data.get("owner_name") or "").strip()
    prio = (data.get("priority") or "high").strip().lower()
    if prio not in ("critical", "high", "medium", "low"):
        prio = "high"
    due = (data.get("due_date") or "").strip()[:20]
    status = (data.get("status") or "todo").strip().lower()
    if status not in ("todo", "in_progress", "done", "blocked"):
        status = "todo"
    default_prog = 100 if status == "done" else 0
    prog = max(0, min(100, _safe_int(data.get("progress"), default_prog)))
    if status == "done":
        prog = 100
    notes = (data.get("notes") or "").strip()
    now = datetime.now().isoformat(timespec="seconds")

    with db.get_conn() as conn:
        if aid:
            ex = conn.execute(
                "SELECT id FROM codir_actions WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(aid), ws_id),
            ).fetchone()
            if not ex:
                return {"ok": False, "error": "Action introuvable."}
            conn.execute(
                """
                UPDATE codir_actions
                SET pillar_code = ?, title = ?, owner_name = ?, priority = ?, due_date = ?, status = ?, progress = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (pcode, title, owner, prio, due, status, prog, notes, now, int(aid)),
            )
            tid = int(aid)
        else:
            cur = conn.execute(
                """
                INSERT INTO codir_actions
                (workspace_id, pillar_code, title, owner_name, priority, due_date, status, progress, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ws_id, pcode, title, owner, prio, due, status, prog, notes, now, now),
            )
            tid = int(cur.lastrowid)
        row = dict(conn.execute("SELECT * FROM codir_actions WHERE id = ?", (tid,)).fetchone())
    return {"ok": True, "item": row}


def delete_action(workspace_id: int, aid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM codir_actions WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(aid), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


def save_seat(workspace_id: int, data: Dict[str, Any], sid: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    dname = (data.get("display_name") or "").strip()
    jtitle = (data.get("job_title") or "").strip()
    if not dname or not jtitle:
        return {"ok": False, "error": "Nom et fonction requis."}
    dept = (data.get("department") or "Direction").strip()
    linked = (data.get("linked_username") or "").strip()
    suit = (data.get("suit_color") or "#02283d").strip()[:16]
    skin = (data.get("skin_tone") or "#8d5524").strip()[:16]
    hair = (data.get("hair_color") or "#111827").strip()[:16]
    is_chair = 1 if data.get("is_chair") else 0
    order = _safe_int(data.get("seat_order"), 0)
    status_lbl = (data.get("status_label") or "En séance").strip()[:40]
    now = datetime.now().isoformat(timespec="seconds")

    with db.get_conn() as conn:
        if sid and int(sid) > 0:
            ex = conn.execute(
                "SELECT id FROM codir_seats WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(sid), ws_id),
            ).fetchone()
            if not ex:
                return {"ok": False, "error": "Membre CODIR introuvable."}
            conn.execute(
                """
                UPDATE codir_seats
                SET linked_username = ?, display_name = ?, job_title = ?, department = ?,
                    seat_order = ?, suit_color = ?, skin_tone = ?, hair_color = ?, is_chair = ?, status_label = ?
                WHERE id = ?
                """,
                (linked, dname, jtitle, dept, order, suit, skin, hair, is_chair, status_lbl, int(sid)),
            )
            tid = int(sid)
        else:
            cur = conn.execute(
                """
                INSERT INTO codir_seats
                (workspace_id, linked_username, display_name, job_title, department, seat_order, suit_color, skin_tone, hair_color, is_chair, status_label, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ws_id, linked, dname, jtitle, dept, order, suit, skin, hair, is_chair, status_lbl, now),
            )
            tid = int(cur.lastrowid)
        row = dict(conn.execute("SELECT * FROM codir_seats WHERE id = ?", (tid,)).fetchone())
    return {"ok": True, "item": row}


def delete_seat(workspace_id: int, sid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM codir_seats WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(sid), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


def export_codir_plan_xlsx(workspace_id: int = 1, public_base_url: str = "") -> io.BytesIO:
    """Export complete Strategic Action Plan (Global Objective, Strategies, KPIs, Actions) as Excel (.xlsx)."""
    state = get_codir_state(workspace_id, public_base_url)
    strat = state["strategy"]
    summary = state["summary"]

    wb = openpyxl.Workbook()
    header_fill = PatternFill("solid", fgColor="02283D")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    title_font = Font(bold=True, color="02283D", size=14)

    # Sheet 1: Objectif & KPIs
    ws1 = wb.active
    ws1.title = "Objectif & KPIs"
    ws1.append([strat.get("title") or "Plan Stratégique CODIR", strat.get("period_label") or ""])
    ws1["A1"].font = title_font
    ws1.append(["Objectif Global", strat.get("global_objective") or ""])
    ws1.append(["Vision", strat.get("vision") or ""])
    ws1.append(["CA Encaissé / Cible", f"{int(summary['revenue_collected'])} / {int(summary['revenue_target'])} FCFA ({summary['revenue_pct']}%)"])
    ws1.append(["Clients / Cible", f"{summary['clients_count']} / {summary['clients_target']} ({summary['clients_pct']}%)"])
    ws1.append([])

    kpi_headers = ["Pilier", "Indicateur (KPI)", "Valeur Actuelle", "Cible", "Unité", "Atteinte (%)", "Statut", "Responsable"]
    ws1.append(kpi_headers)
    h_row = ws1.max_row
    for col in range(1, len(kpi_headers) + 1):
        cell = ws1.cell(row=h_row, column=col)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for k in state["kpis"]:
        ws1.append(
            [
                k.get("pillar_code", "GLOBAL"),
                k.get("name", ""),
                round(float(k.get("current_value") or 0), 1),
                round(float(k.get("target_value") or 0), 1),
                k.get("unit", ""),
                f"{k.get('pct', 0)}%",
                k.get("rag", "amber").upper(),
                k.get("owner_name", ""),
            ]
        )

    # Sheet 2: Stratégies
    ws2 = wb.create_sheet("Stratégies")
    p_headers = ["Code", "Axe Stratégique", "Description", "Responsable", "Métrique Cible", "Avancement (%)", "Statut"]
    ws2.append(p_headers)
    for col in range(1, len(p_headers) + 1):
        cell = ws2.cell(row=1, column=col)
        cell.fill = header_fill
        cell.font = header_font
    for p in state["pillars"]:
        ws2.append(
            [
                p.get("code", ""),
                p.get("title", ""),
                p.get("description", ""),
                p.get("owner_name", ""),
                p.get("target_metric", ""),
                f"{p.get('progress', 0)}%",
                p.get("status", "on_track"),
            ]
        )

    # Sheet 3: Plan d'Action
    ws3 = wb.create_sheet("Plan d'Action")
    a_headers = ["Pilier", "Action à mener", "Responsable", "Priorité", "Échéance", "Statut", "Avancement (%)", "Notes"]
    ws3.append(a_headers)
    for col in range(1, len(a_headers) + 1):
        cell = ws3.cell(row=1, column=col)
        cell.fill = header_fill
        cell.font = header_font
    for a in state["actions"]:
        ws3.append(
            [
                a.get("pillar_code", ""),
                a.get("title", ""),
                a.get("owner_name", ""),
                a.get("priority", ""),
                a.get("due_date", ""),
                a.get("status", ""),
                f"{a.get('progress', 0)}%",
                a.get("notes", ""),
            ]
        )

    for sheet in (ws1, ws2, ws3):
        for col_cells in sheet.columns:
            max_len = max(len(str(c.value or "")) for c in col_cells)
            sheet.column_dimensions[col_cells[0].column_letter].width = min(max(max_len + 4, 14), 52)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
