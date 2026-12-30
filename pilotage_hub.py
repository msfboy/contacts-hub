import io
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

import campaigns
import codir_hub
import db
import executive_brief
import growth_hub
import wa_client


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


def _program_bucket(label: str) -> str:
    txt = (label or "").lower()
    if "bootcamp" in txt or "ia" in txt or "summit" in txt:
        return "Bootcamp IA & Anglais"
    if "anglais" in txt or "english" in txt or "formation" in txt:
        return "Formation Anglais Pratique"
    return "Boutique & Autres"


# ---------------------------------------------------------------------------
# 1. TRÉSORERIE, BUDGET & RENTABILITÉ (P&L)
# ---------------------------------------------------------------------------

def get_finance_pnl(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    rev_by_month: Dict[str, float] = defaultdict(float)
    exp_by_month: Dict[str, float] = defaultdict(float)
    rev_by_prog: Dict[str, float] = defaultdict(float)
    exp_by_prog: Dict[str, float] = defaultdict(float)
    exp_by_cat: Dict[str, float] = defaultdict(float)

    with db.get_conn() as conn:
        sp_rows = conn.execute(
            """
            SELECT course_name, amount_paid, COALESCE(NULLIF(paid_at, ''), created_at) AS dt
            FROM student_payments
            WHERE COALESCE(workspace_id, 1) = ?
            """,
            (ws_id,),
        ).fetchall()
        for r in sp_rows:
            amt = float(r["amount_paid"] or 0.0)
            m = (r["dt"] or "")[:7] or datetime.now().strftime("%Y-%m")
            prog = _program_bucket(r["course_name"] or "")
            rev_by_month[m] += amt
            rev_by_prog[prog] += amt

        ev_rows = conn.execute(
            """
            SELECT ve.title AS title, er.amount_paid AS amt, er.created_at AS dt
            FROM event_registrations er
            JOIN vip_events ve ON ve.id = er.event_id
            WHERE COALESCE(ve.workspace_id, 1) = ?
              AND LOWER(COALESCE(er.payment_status, 'pending')) = 'paid'
              AND NOT EXISTS (
                  SELECT 1 FROM student_payments sp
                  WHERE COALESCE(sp.workspace_id, 1) = COALESCE(ve.workspace_id, 1)
                    AND (sp.order_ref = er.ticket_code OR sp.notes LIKE '%' || er.ticket_code || '%' OR sp.payment_ref = er.ticket_code)
              )
            """,
            (ws_id,),
        ).fetchall()
        for r in ev_rows:
            amt = float(r["amt"] or 0.0)
            m = (r["dt"] or "")[:7] or datetime.now().strftime("%Y-%m")
            prog = _program_bucket(r["title"] or "Bootcamp")
            rev_by_month[m] += amt
            rev_by_prog[prog] += amt

        cat_rows = conn.execute(
            """
            SELECT co.item_title, co.total_amount, co.created_at
            FROM catalog_orders co
            WHERE COALESCE(co.workspace_id, 1) = ?
              AND LOWER(COALESCE(co.payment_status, 'pending')) IN ('paid', 'delivered')
              AND NOT EXISTS (
                  SELECT 1 FROM student_payments sp
                  WHERE COALESCE(sp.workspace_id, 1) = COALESCE(co.workspace_id, 1)
                    AND (sp.order_ref = co.order_ref OR sp.course_name LIKE '%(' || co.order_ref || ')%' OR sp.payment_ref = co.order_ref)
              )
            """,
            (ws_id,),
        ).fetchall()
        for r in cat_rows:
            amt = float(r["total_amount"] or 0.0)
            m = (r["created_at"] or "")[:7] or datetime.now().strftime("%Y-%m")
            prog = _program_bucket(r["item_title"] or "")
            rev_by_month[m] += amt
            rev_by_prog[prog] += amt

        exp_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM exec_expenses
                WHERE COALESCE(workspace_id, 1) = ?
                ORDER BY expense_date DESC, id DESC
                """,
                (ws_id,),
            ).fetchall()
        ]

    recurring_monthly = 0.0
    for e in exp_rows:
        amt = float(e.get("amount") or 0.0)
        m = (e.get("expense_date") or "")[:7] or datetime.now().strftime("%Y-%m")
        cat = (e.get("category") or "Autres").strip()
        prog = (e.get("program_tag") or "Général").strip()
        exp_by_month[m] += amt
        exp_by_cat[cat] += amt
        exp_by_prog[prog] += amt
        if e.get("is_recurring"):
            recurring_monthly += amt

    total_rev = round(sum(rev_by_month.values()), 0)
    total_exp = round(sum(exp_by_month.values()), 0)
    net_profit = round(total_rev - total_exp, 0)
    margin_pct = round((net_profit / total_rev) * 100.0, 1) if total_rev > 0 else 0.0

    all_months = sorted(set(list(rev_by_month.keys()) + list(exp_by_month.keys())))[-6:]
    if not all_months:
        all_months = [datetime.now().strftime("%Y-%m")]
    by_month = []
    for m in all_months:
        rv = round(rev_by_month.get(m, 0.0), 0)
        ex = round(exp_by_month.get(m, 0.0), 0)
        nt = round(rv - ex, 0)
        mg = round((nt / rv) * 100.0, 1) if rv > 0 else 0.0
        by_month.append({"month": m, "revenue": rv, "expenses": ex, "net": nt, "margin_pct": mg})

    all_progs = sorted(set(list(rev_by_prog.keys()) + list(exp_by_prog.keys())))
    by_program = []
    for p in all_progs:
        rv = round(rev_by_prog.get(p, 0.0), 0)
        ex = round(exp_by_prog.get(p, 0.0), 0)
        nt = round(rv - ex, 0)
        mg = round((nt / rv) * 100.0, 1) if rv > 0 else 0.0
        by_program.append({"program": p, "revenue": rv, "expenses": ex, "net": nt, "margin_pct": mg})
    by_program.sort(key=lambda x: (-x["revenue"], -x["net"]))

    by_category = sorted(
        [
            {
                "category": k,
                "amount": round(v, 0),
                "share_pct": round((v / total_exp) * 100.0, 1) if total_exp > 0 else 0.0,
            }
            for k, v in exp_by_cat.items()
        ],
        key=lambda x: -x["amount"],
    )

    radar = growth_hub.get_reactivation_radar(ws_id, stale_days=7)
    pending_unpaid = sum(float(i.get("amount") or 0.0) for i in radar.get("unpaid_items", []))
    monthly_runrate_rev = max(total_rev / max(1, len(rev_by_month) or 1), pending_unpaid * 0.65)
    monthly_runrate_exp = max(recurring_monthly, total_exp / max(1, len(exp_by_month) or 1))
    forecast = []
    cum = net_profit
    for days, mult in ((30, 1.0), (60, 2.0), (90, 3.0)):
        proj_in = round(monthly_runrate_rev * mult + (pending_unpaid * 0.6 if days == 30 else 0.0), 0)
        proj_out = round(monthly_runrate_exp * mult, 0)
        forecast.append(
            {
                "horizon_days": days,
                "projected_inflow": proj_in,
                "projected_outflow": proj_out,
                "projected_net": round(cum + proj_in - proj_out, 0),
            }
        )

    return {
        "summary": {
            "total_revenue": total_rev,
            "total_expenses": total_exp,
            "net_profit": net_profit,
            "margin_pct": margin_pct,
            "recurring_monthly": round(recurring_monthly, 0),
            "pending_collectible": round(pending_unpaid, 0),
        },
        "by_month": by_month,
        "by_category": by_category,
        "by_program": by_program,
        "cashflow_forecast": forecast,
        "expenses": exp_rows[:100],
    }


def save_expense(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    label = (data.get("label") or "").strip()
    if not label:
        return {"ok": False, "error": "Libellé de la dépense requis."}
    try:
        amount = float(data.get("amount") or 0.0)
    except (TypeError, ValueError):
        amount = 0.0
    if amount <= 0:
        return {"ok": False, "error": "Montant positif requis."}
    exp_date = (data.get("expense_date") or datetime.now().strftime("%Y-%m-%d")).strip()[:10]
    cat = (data.get("category") or "Autres").strip()
    ptag = (data.get("program_tag") or "Général").strip()
    pm = (data.get("payment_method") or "Espèces").strip()
    rec = 1 if data.get("is_recurring") else 0
    notes = (data.get("notes") or "").strip()
    now = datetime.now().isoformat(timespec="seconds")

    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO exec_expenses
            (workspace_id, expense_date, category, program_tag, label, amount, payment_method, is_recurring, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ws_id, exp_date, cat, ptag, label, amount, pm, rec, notes, now),
        )
        eid = int(cur.lastrowid)
        row = dict(conn.execute("SELECT * FROM exec_expenses WHERE id = ?", (eid,)).fetchone())
    return {"ok": True, "item": row}


def delete_expense(workspace_id: int, eid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM exec_expenses WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(eid), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


def export_pnl_xlsx(workspace_id: int = 1) -> io.BytesIO:
    pnl = get_finance_pnl(workspace_id)
    wb = openpyxl.Workbook()
    header_fill = PatternFill("solid", fgColor="02283D")
    header_font = Font(bold=True, color="FFFFFF", size=11)

    ws1 = wb.active
    ws1.title = "Synthèse P&L"
    s = pnl["summary"]
    ws1.append(["Indicateur Financier", "Montant / Valeur"])
    ws1.append(["Chiffre d'Affaires Encaissé", f"{int(s['total_revenue'])} FCFA"])
    ws1.append(["Total Dépenses & Charges", f"{int(s['total_expenses'])} FCFA"])
    ws1.append(["Bénéfice Net", f"{int(s['net_profit'])} FCFA"])
    ws1.append(["Marge Nette (%)", f"{s['margin_pct']}%"])
    ws1.append([])
    ws1.append(["Programme", "CA Encaissé", "Dépenses", "Net", "Marge %"])
    hdr_row = ws1.max_row
    for col in range(1, 6):
        c = ws1.cell(row=hdr_row, column=col)
        c.fill = header_fill
        c.font = header_font
    for p in pnl["by_program"]:
        ws1.append([p["program"], p["revenue"], p["expenses"], p["net"], f"{p['margin_pct']}%"])

    ws2 = wb.create_sheet("Journal Dépenses")
    headers = ["Date", "Catégorie", "Programme", "Libellé", "Montant (FCFA)", "Mode", "Récurrent"]
    ws2.append(headers)
    for col in range(1, len(headers) + 1):
        c = ws2.cell(row=1, column=col)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center")
    for e in pnl["expenses"]:
        ws2.append(
            [
                e["expense_date"],
                e["category"],
                e["program_tag"],
                e["label"],
                e["amount"],
                e["payment_method"],
                "Oui" if e["is_recurring"] else "Non",
            ]
        )

    for sh in (ws1, ws2):
        for cols in sh.columns:
            ml = max(len(str(c.value or "")) for c in cols)
            sh.column_dimensions[cols[0].column_letter].width = min(max(ml + 4, 14), 48)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# ---------------------------------------------------------------------------
# 2. OBJECTIFS & PRIMES ÉQUIPE (OKRs INDIVIDUELS)
# ---------------------------------------------------------------------------

def _bonus_tier(pct: float, max_bonus: float) -> Dict[str, Any]:
    if pct >= 120.0:
        return {"tier_label": "Palier Excellence (120%)", "multiplier": 1.2, "earned_bonus": round(max_bonus * 1.2, 0)}
    if pct >= 100.0:
        return {"tier_label": "Objectif Atteint (100%)", "multiplier": 1.0, "earned_bonus": round(max_bonus, 0)}
    if pct >= 80.0:
        return {"tier_label": "Palier Encouragement (50%)", "multiplier": 0.5, "earned_bonus": round(max_bonus * 0.5, 0)}
    return {"tier_label": "Sous le seuil (<80%)", "multiplier": 0.0, "earned_bonus": 0.0}


def list_team_okrs(workspace_id: int = 1, period_month: str = "") -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    lb = executive_brief.compute_sales_leaderboard(ws_id, "")
    reps = {r["username"].lower(): r for r in (lb.get("leaderboard") or lb.get("reps") or []) if r.get("username")}

    with db.get_conn() as conn:
        if period_month:
            rows = conn.execute(
                "SELECT * FROM exec_team_okrs WHERE COALESCE(workspace_id, 1) = ? AND period_month = ? ORDER BY id DESC",
                (ws_id, period_month.strip()),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM exec_team_okrs WHERE COALESCE(workspace_id, 1) = ? ORDER BY period_month DESC, id DESC",
                (ws_id,),
            ).fetchall()

    items = []
    for r in rows:
        d = dict(r)
        lu = (d.get("linked_username") or "").strip().lower()
        mt = (d.get("metric_type") or "manual").strip().lower()
        cur = float(d.get("current_value") or 0.0)
        if lu and lu in reps and mt in ("revenue", "clients", "leads"):
            rep = reps[lu]
            if mt == "revenue":
                cur = float(rep.get("revenue_collected") or 0.0)
            elif mt == "clients":
                cur = float(rep.get("clients_closed") or 0.0)
            elif mt == "leads":
                cur = float(rep.get("leads_assigned") or 0.0)
        tgt = max(0.01, float(d.get("target_value") or 100.0))
        pct = min(150.0, round((cur / tgt) * 100.0, 1))
        tier = _bonus_tier(pct, float(d.get("bonus_amount") or 0.0))
        d["current_value"] = cur
        d["pct"] = pct
        d["rag"] = "green" if pct >= 80.0 else ("amber" if pct >= 45.0 else "red")
        d.update(tier)
        items.append(d)

    avg_pct = round(sum(i["pct"] for i in items) / len(items), 1) if items else 0.0
    total_bonus = round(sum(i["earned_bonus"] for i in items), 0)
    return {
        "summary": {"count": len(items), "avg_pct": avg_pct, "total_earned_bonus": total_bonus},
        "items": items,
    }


def save_team_okr(workspace_id: int, data: Dict[str, Any], oid: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    member = (data.get("member_name") or "").strip()
    obj = (data.get("objective_title") or "").strip()
    if not member or not obj:
        return {"ok": False, "error": "Membre et objectif requis."}
    pm = (data.get("period_month") or datetime.now().strftime("%Y-%m")).strip()[:7]
    lu = (data.get("linked_username") or "").strip()
    mt = (data.get("metric_type") or "manual").strip().lower()
    if mt not in ("manual", "revenue", "clients", "leads"):
        mt = "manual"
    cur_v = _safe_float(data.get("current_value"), 0.0)
    tgt_v = max(0.01, _safe_float(data.get("target_value"), 100.0))
    unit = (data.get("unit") or "FCFA").strip()[:24]
    bonus = max(0.0, _safe_float(data.get("bonus_amount"), 0.0))
    now = datetime.now().isoformat(timespec="seconds")

    with db.get_conn() as conn:
        if oid:
            ex = conn.execute(
                "SELECT id FROM exec_team_okrs WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(oid), ws_id),
            ).fetchone()
            if not ex:
                return {"ok": False, "error": "OKR introuvable."}
            conn.execute(
                """
                UPDATE exec_team_okrs
                SET period_month = ?, member_name = ?, linked_username = ?, objective_title = ?,
                    metric_type = ?, current_value = ?, target_value = ?, unit = ?, bonus_amount = ?, updated_at = ?
                WHERE id = ?
                """,
                (pm, member, lu, obj, mt, cur_v, tgt_v, unit, bonus, now, int(oid)),
            )
            tid = int(oid)
        else:
            cur = conn.execute(
                """
                INSERT INTO exec_team_okrs
                (workspace_id, period_month, member_name, linked_username, objective_title, metric_type, current_value, target_value, unit, bonus_amount, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (ws_id, pm, member, lu, obj, mt, cur_v, tgt_v, unit, bonus, now, now),
            )
            tid = int(cur.lastrowid)
        row = dict(conn.execute("SELECT * FROM exec_team_okrs WHERE id = ?", (tid,)).fetchone())
    return {"ok": True, "item": row}


def delete_team_okr(workspace_id: int, oid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM exec_team_okrs WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(oid), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


# ---------------------------------------------------------------------------
# 3. PV DE RÉUNION CODIR & DIFFUSION AUTOMATIQUE
# ---------------------------------------------------------------------------

def list_codir_minutes(workspace_id: int = 1) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM codir_minutes WHERE COALESCE(workspace_id, 1) = ? ORDER BY meeting_date DESC, id DESC",
            (ws_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_codir_minute(workspace_id: int, mid: int) -> Optional[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM codir_minutes WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(mid), ws_id),
        ).fetchone()
    return dict(row) if row else None


def save_codir_minute(workspace_id: int, data: Dict[str, Any], mid: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    title = (data.get("title") or "").strip()
    if not title:
        return {"ok": False, "error": "Titre du PV requis."}
    mdate = (data.get("meeting_date") or datetime.now().strftime("%Y-%m-%d")).strip()[:10]
    now = datetime.now().isoformat(timespec="seconds")

    with db.get_conn() as conn:
        if mid:
            ex = conn.execute(
                "SELECT id FROM codir_minutes WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(mid), ws_id),
            ).fetchone()
            if not ex:
                return {"ok": False, "error": "PV introuvable."}
            conn.execute(
                """
                UPDATE codir_minutes
                SET meeting_date = ?, title = ?, attendees = ?, absentees = ?, summary = ?,
                    decisions = ?, blockers = ?, next_meeting_date = ?
                WHERE id = ?
                """,
                (
                    mdate,
                    title,
                    (data.get("attendees") or "").strip(),
                    (data.get("absentees") or "").strip(),
                    (data.get("summary") or "").strip(),
                    (data.get("decisions") or "").strip(),
                    (data.get("blockers") or "").strip(),
                    (data.get("next_meeting_date") or "").strip()[:10],
                    int(mid),
                ),
            )
            tid = int(mid)
        else:
            cur = conn.execute(
                """
                INSERT INTO codir_minutes
                (workspace_id, meeting_date, title, attendees, absentees, summary, decisions, blockers, next_meeting_date, dispatched_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    ws_id,
                    mdate,
                    title,
                    (data.get("attendees") or "").strip(),
                    (data.get("absentees") or "").strip(),
                    (data.get("summary") or "").strip(),
                    (data.get("decisions") or "").strip(),
                    (data.get("blockers") or "").strip(),
                    (data.get("next_meeting_date") or "").strip()[:10],
                    now,
                ),
            )
            tid = int(cur.lastrowid)
        row = dict(conn.execute("SELECT * FROM codir_minutes WHERE id = ?", (tid,)).fetchone())
    return {"ok": True, "item": row}


def delete_codir_minute(workspace_id: int, mid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM codir_minutes WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(mid), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


def dispatch_codir_minute(workspace_id: int, mid: int, channel: str = "both") -> Dict[str, Any]:
    """Generate and optionally send personalized CODIR briefs (PV decisions + member's own actions)."""
    ws_id = int(workspace_id or 1)
    pv = get_codir_minute(ws_id, mid)
    if not pv:
        return {"ok": False, "error": "PV introuvable."}

    codir_st = codir_hub.get_codir_state(ws_id, "")
    ch = (channel or "both").strip().lower()
    wa_alive = wa_client.is_bridge_alive(ws_id) if ch in ("whatsapp", "both") else False
    sent_wa = 0
    sent_email = 0
    briefs = []

    for seat in codir_st.get("seats", []):
        acts = seat.get("assigned_actions") or []
        act_lines = "\n".join(
            f"• [{a['pillar_code']}] {a['title']} (Échéance: {a.get('due_date') or '—'} · {a.get('progress', 0)}%)"
            for a in acts
        ) or "• Aucune action spécifique assignée (appui général équipe)."

        msg = (
            f"🏛️ *COMPTE-RENDU CODIR — {pv['title']}* ({pv['meeting_date']})\n"
            f"Bonjour {seat['display_name']},\n\n"
            f"📌 *Décisions actées :*\n{pv.get('decisions') or 'Voir dossier complet.'}\n\n"
            f"✅ *Vos actions prioritaires ({len(acts)}) :*\n{act_lines}"
        )
        if pv.get("next_meeting_date"):
            msg += f"\n\n📅 Prochain CODIR : {pv['next_meeting_date']}"

        crm_info = seat.get("crm_stats") or {}
        phone = (crm_info.get("phone") or "").strip()
        email = (crm_info.get("email") or "").strip()
        wa_ok = False
        em_ok = False

        if wa_alive and phone and ch in ("whatsapp", "both"):
            try:
                res = wa_client.bridge_post("/send", {"phone": wa_client.format_plus_phone(phone), "text": msg}, timeout=12.0, workspace_id=ws_id)
                if res.get("ok"):
                    sent_wa += 1
                    wa_ok = True
            except Exception:
                pass

        if email and "@" in email and ch in ("email", "both"):
            try:
                em_res = campaigns.send_direct_email(
                    to_email=email,
                    subject=f"PV CODIR ({pv['meeting_date']}) : {pv['title']}",
                    body=msg,
                    to_name=seat["display_name"],
                    workspace_id=ws_id,
                )
                if isinstance(em_res, dict) and em_res.get("ok"):
                    sent_email += 1
                    em_ok = True
            except Exception:
                pass

        briefs.append(
            {
                "member": seat["display_name"],
                "job_title": seat["job_title"],
                "actions_count": len(acts),
                "phone": phone,
                "email": email,
                "wa_sent": wa_ok,
                "email_sent": em_ok,
                "message": msg,
            }
        )

    total_sent = sent_wa + sent_email
    if total_sent > 0:
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE codir_minutes SET dispatched_count = COALESCE(dispatched_count, 0) + ? WHERE id = ?",
                (total_sent, int(mid)),
            )

    return {
        "ok": True,
        "wa_bridge_alive": wa_alive,
        "sent_wa": sent_wa,
        "sent_email": sent_email,
        "briefs": briefs,
    }


# ---------------------------------------------------------------------------
# 4. MÉTÉO ENTREPRISE & RADAR DES RISQUES (SCORE /100)
# ---------------------------------------------------------------------------

def get_health_radar(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    codir_st = codir_hub.get_codir_state(ws_id, "")
    pnl = get_finance_pnl(ws_id)
    radar = growth_hub.get_reactivation_radar(ws_id, stale_days=7)

    c_sum = codir_st["summary"]
    p_sum = pnl["summary"]
    r_sum = radar["summary"]

    # 5 weighted axes (20 points max each => total /100)
    margin_pct = float(p_sum.get("margin_pct") or 0.0)
    s_finance = 20.0 if (p_sum["net_profit"] >= 0 and margin_pct >= 30) else (14.0 if p_sum["net_profit"] >= 0 else 6.0)

    rev_pct = float(c_sum.get("revenue_pct") or 0.0)
    s_revenue = round(min(20.0, max(4.0, (rev_pct / 100.0) * 20.0)), 1)

    act_pct = float(c_sum.get("actions_pct") or 0.0)
    s_exec = round(min(20.0, max(5.0, (act_pct / 100.0) * 20.0)), 1)

    unpaid_cnt = int(r_sum.get("unpaid_count") or 0)
    stale_cnt = int(r_sum.get("stale_count") or 0)
    penalty = min(14.0, unpaid_cnt * 1.5 + stale_cnt * 1.0)
    s_pipeline = round(max(4.0, 20.0 - penalty), 1)

    conv_rate = float(c_sum.get("conversion_rate") or 0.0)
    s_conv = round(min(20.0, max(4.0, (conv_rate / 15.0) * 20.0)), 1)

    total_score = int(round(min(100.0, max(0.0, s_finance + s_revenue + s_exec + s_pipeline + s_conv))))
    if total_score >= 75:
        weather = {"icon": "☀️", "label": "Beau fixe — Croissance saine", "color": "#16a34a"}
    elif total_score >= 50:
        weather = {"icon": "⛅", "label": "Vigilance — Points d'attention actifs", "color": "#d97706"}
    else:
        weather = {"icon": "⛈️", "label": "Alerte Direction — Actions correctives requises", "color": "#dc2626"}

    axes = [
        {"name": "Trésorerie & Marge", "score": round(s_finance, 1), "max": 20, "detail": f"Net: {int(p_sum['net_profit'])} FCFA ({margin_pct}%)"},
        {"name": "Objectif Chiffre d'Affaires", "score": s_revenue, "max": 20, "detail": f"{rev_pct}% de la cible CODIR"},
        {"name": "Exécution Plan CODIR", "score": s_exec, "max": 20, "detail": f"{c_sum['actions_done']}/{c_sum['actions_total']} actions soldées"},
        {"name": "Hygiène Pipeline & Impayés", "score": s_pipeline, "max": 20, "detail": f"{unpaid_cnt} impayés/devis · {stale_cnt} chauds dormants"},
        {"name": "Conversion Commerciale", "score": s_conv, "max": 20, "detail": f"Taux conversion : {conv_rate}%"},
    ]

    alerts: List[Dict[str, str]] = []
    if p_sum["net_profit"] < 0:
        alerts.append({"severity": "critical", "title": "Trésorerie nette négative", "detail": f"Déficit actuel de {int(abs(p_sum['net_profit']))} FCFA sur la période.", "target_tab": "pilotage-exec"})
    if unpaid_cnt > 0:
        alerts.append({"severity": "warning", "title": f"{unpaid_cnt} dossier(s) en attente de règlement", "detail": f"{int(r_sum['potential_fcfa'])} FCFA d'opportunités à encaisser dans le Radar.", "target_tab": "growth"})
    if stale_cnt > 0:
        alerts.append({"severity": "warning", "title": f"{stale_cnt} lead(s) chaud(s) sans relance > 7 jours", "detail": "Lancez une file de relance rapide Power Dialer.", "target_tab": "growth"})
    if c_sum["actions_done"] < c_sum["actions_total"]:
        alerts.append({"severity": "info", "title": f"{c_sum['actions_total'] - c_sum['actions_done']} action(s) CODIR en cours", "detail": "Faites le point sur les échéances en Salle CODIR 3D.", "target_tab": "codir"})
    if not alerts:
        alerts.append({"severity": "info", "title": "Tous les voyants sont au vert", "detail": "Aucune alerte critique détectée.", "target_tab": "codir"})

    return {
        "score": total_score,
        "weather": weather,
        "axes": axes,
        "alerts": alerts,
    }


# ---------------------------------------------------------------------------
# 5. COPILOTE DIRECTION & SIMULATEUR "WHAT-IF"
# ---------------------------------------------------------------------------

def simulate_what_if(workspace_id: int, params: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    codir_st = codir_hub.get_codir_state(ws_id, "")
    target_rev = float(codir_st["strategy"].get("revenue_target") or 3000000)

    ang_qty = max(0, _safe_int(params.get("anglais_students"), 35))
    ang_price = max(0.0, _safe_float(params.get("anglais_price"), 30000.0))
    boot_stu = max(0, _safe_int(params.get("bootcamp_students"), 30))
    boot_stu_p = max(0.0, _safe_float(params.get("bootcamp_student_price"), 10000.0))
    boot_pro = max(0, _safe_int(params.get("bootcamp_pros"), 20))
    boot_pro_p = max(0.0, _safe_float(params.get("bootcamp_pro_price"), 25000.0))
    b2b_cnt = max(0, _safe_int(params.get("b2b_contracts"), 2))
    b2b_val = max(0.0, _safe_float(params.get("b2b_avg_value"), 350000.0))
    ad_budget = max(0.0, _safe_float(params.get("ad_budget"), 100000.0))
    fixed_costs = max(0.0, _safe_float(params.get("fixed_costs"), 250000.0))
    comm_pct = max(0.0, min(50.0, _safe_float(params.get("commission_pct"), 10.0)))

    rev_anglais = ang_qty * ang_price
    rev_bootcamp = boot_stu * boot_stu_p + boot_pro * boot_pro_p
    rev_b2b = b2b_cnt * b2b_val
    projected_rev = round(rev_anglais + rev_bootcamp + rev_b2b, 0)
    comm_cost = round(projected_rev * (comm_pct / 100.0), 0)
    total_costs = round(ad_budget + fixed_costs + comm_cost, 0)
    net_profit = round(projected_rev - total_costs, 0)
    margin_pct = round((net_profit / projected_rev) * 100.0, 1) if projected_rev > 0 else 0.0
    roi_x = round(projected_rev / total_costs, 2) if total_costs > 0 else 0.0
    target_gap = round(projected_rev - target_rev, 0)
    break_even_anglais = int(((ad_budget + fixed_costs) / max(1.0, ang_price * (1.0 - comm_pct / 100.0))) + 0.99)

    return {
        "projected_revenue": projected_rev,
        "breakdown": {
            "anglais": round(rev_anglais, 0),
            "bootcamp": round(rev_bootcamp, 0),
            "b2b": round(rev_b2b, 0),
        },
        "commission_cost": comm_cost,
        "total_costs": total_costs,
        "projected_net_profit": net_profit,
        "projected_margin_pct": margin_pct,
        "roi_x": roi_x,
        "codir_target": round(target_rev, 0),
        "target_gap": target_gap,
        "break_even_anglais": break_even_anglais,
    }


def ask_executive_copilot(workspace_id: int, question: str) -> Dict[str, Any]:
    """Answer strategic executive questions directly from live CRM, Finance, Funnel & CODIR tables."""
    ws_id = int(workspace_id or 1)
    q = (question or "").strip()
    q_low = q.lower()

    codir_st = codir_hub.get_codir_state(ws_id, "")
    pnl = get_finance_pnl(ws_id)
    funnel = growth_hub.get_conversion_funnel_roi(ws_id)
    radar = growth_hub.get_reactivation_radar(ws_id, stale_days=7)
    health = get_health_radar(ws_id)

    c_sum = codir_st["summary"]
    p_sum = pnl["summary"]
    r_sum = radar["summary"]
    gap = max(0, int(c_sum["revenue_target"] - c_sum["revenue_collected"]))
    top_source = (funnel.get("by_source") or [{"label": "Aucune", "revenue": 0, "win_rate": 0}])[0]
    top_tag = (funnel.get("by_tag") or [{"label": "Aucun", "revenue": 0, "win_rate": 0}])[0]
    top_prog = (pnl.get("by_program") or [{"program": "Formation Anglais Pratique", "net": 0}])[0]
    open_actions = [a for a in codir_st["actions"] if a.get("status") != "done"][:3]

    sections = []
    if any(k in q_low for k in ("risque", "alerte", "santé", "météo", "retard")):
        sections.append(f"🚨 **Météo Entreprise : {health['score']}/100** ({health['weather']['label']})")
        for al in health["alerts"]:
            sections.append(f"• **{al['title']}** — {al['detail']}")
    elif any(k in q_low for k in ("source", "tag", "roi", "canal", "acquisition")):
        sections.append(f"📊 **Meilleure Source :** `{top_source['label']}` ({int(top_source['revenue']):,} FCFA · {top_source['win_rate']}% conv.)".replace(",", " "))
        sections.append(f"🏷️ **Meilleur Tag :** `{top_tag['label']}` ({int(top_tag['revenue']):,} FCFA · {top_tag['win_rate']}% conv.)".replace(",", " "))
        sections.append(f"🧲 **Argent qui dort :** {int(r_sum['potential_fcfa']):,} FCFA activables sur {r_sum['total_items']} opportunités.".replace(",", " "))
    elif any(k in q_low for k in ("rentab", "marge", "bénéf", "dépense", "coût", "trésorerie")):
        sections.append(
            f"💸 **Situation P&L :** CA Encaissé `{int(p_sum['total_revenue']):,} FCFA` · Dépenses `{int(p_sum['total_expenses']):,} FCFA` · Bénéfice Net `{int(p_sum['net_profit']):,} FCFA` (Marge `{p_sum['margin_pct']}%`).".replace(",", " ")
        )
        sections.append(f"🏆 **Offre n°1 :** {top_prog['program']} (Net : {int(top_prog['net']):,} FCFA).".replace(",", " "))
    else:
        anglais_needed = max(0, (gap + 29999) // 30000)
        boot_pro_needed = max(0, (gap + 24999) // 25000)
        sections.append(
            f"🎯 **Écart à l'objectif CODIR :** il reste **{gap:,} FCFA** à encaisser pour atteindre {int(c_sum['revenue_target']):,} FCFA (Actuel : {c_sum['revenue_pct']}%).".replace(",", " ")
        )
        sections.append(
            f"🔢 **Équivalent concret :** soit **{anglais_needed} inscrits Anglais Pratique** (30 000 F) OU **{boot_pro_needed} Pros Bootcamp IA** (25 000 F)."
        )
        sections.append(
            f"⚡ **Levier immédiat n°1 :** {int(r_sum['potential_fcfa']):,} FCFA dormants ({r_sum['unpaid_count']} impayés/devis + {r_sum['stale_count']} leads chauds).".replace(",", " ")
        )

    if open_actions:
        sections.append("\n✅ **3 Actions prioritaires CODIR à pousser cette semaine :**")
        for a in open_actions:
            sections.append(f"- [{a['pillar_code']}] {a['title']} *(Pilote : {a.get('owner_name') or 'Direction'} · {a.get('progress', 0)}%)*")

    return {
        "ok": True,
        "question": q or "Synthèse stratégique Direction",
        "answer": "\n".join(sections),
        "metrics_snapshot": {
            "health_score": health["score"],
            "revenue_collected": p_sum["total_revenue"],
            "net_profit": p_sum["net_profit"],
            "gap_to_target": gap,
            "reactivation_potential": r_sum["potential_fcfa"],
        },
    }
