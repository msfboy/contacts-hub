"""Pack Autonomie #3 — Gouvernance, Manuel SOP, Seuils de Délégation, RH Autonome,
Portails Self-Service (Apprenants & Formateurs), Score d'Autonomie & CODIR Hebdomadaire.
"""
from __future__ import annotations

import html
import json
import os
import re
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import db
import wa_client

DEFAULT_SOPS = [
    {
        "code": "SOP-01",
        "title": "Seuil Caisse & Dépenses Assistante #1",
        "owner_role": "Assistante #1",
        "category": "Finance",
        "delegation_limit_fcfa": 10000.0,
        "rules_text": "Toute dépense courante ≤ 10 000 F (fournitures, crédit, transport urgent) est auto-approuvée avec reçu. Au-delà, soumettre une demande d'approbation au Fondateur avant décaissement.",
    },
    {
        "code": "SOP-02",
        "title": "Règle d'Or Encaissements 12B & Zéro Hors-CRM",
        "owner_role": "Toute l'équipe",
        "category": "Caisse",
        "delegation_limit_fcfa": 0.0,
        "rules_text": "Tout paiement client passe obligatoirement par Assistante #1 (reçu numéroté 12B) ou les comptes officiels TMoney/Flooz/Passerelle. Toute vente hors CRM n'ouvre droit à aucune commission.",
    },
    {
        "code": "SOP-03",
        "title": "Gestion RH, Retards, Absences & Recrutement",
        "owner_role": "Professionnel RH",
        "category": "RH",
        "delegation_limit_fcfa": 0.0,
        "rules_text": "Pointage obligatoire avant 08h30 sur /pointage-equipe. Le Pro RH gère les retards, les rappels de rapport 18h, les entretiens et les tests terrain des nouveaux commerciaux.",
    },
    {
        "code": "SOP-04",
        "title": "Protocole Urgence Déconnexion WhatsApp (< 3 min)",
        "owner_role": "Assistante #1",
        "category": "Opérations",
        "delegation_limit_fcfa": 0.0,
        "rules_text": "En cas d'alerte email du Watchdog WhatsApp, ouvrir immédiatement WhatsApp & Prospection sur le CRM et rescanner le QR code avec le téléphone officiel.",
    },
    {
        "code": "SOP-05",
        "title": "Rituel Clôture 18h & CODIR Lundi 08h00",
        "owner_role": "Direction & Pro RH",
        "category": "Direction",
        "delegation_limit_fcfa": 0.0,
        "rules_text": "Clôture caisse 18h00 avec souches 12B et captures TMoney/Flooz. Réunion CODIR unique chaque lundi à 08h00 sur les 4 chiffres : Bénéfice Net, Impayés, Stock Commerciaux et Classement Ventes.",
    },
]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _ws_key(ws_id: int, name: str) -> str:
    w = int(ws_id or 1)
    return name if w == 1 else f"{name}_ws_{w}"


def _get_setting(key: str, default: str = "") -> str:
    with db.get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row and row["value"] is not None else default


def _set_setting(key: str, val: str) -> None:
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(val)),
        )


# ==============================================================================
# 1. SETTINGS & SOP HANDBOOK
# ==============================================================================


def get_governance_settings(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    return {
        "auto_approve_expense_limit": float(_get_setting(_ws_key(ws_id, "gov_auto_approve_expense_limit"), "10000") or 10000),
        "auto_approve_discount_pct": float(_get_setting(_ws_key(ws_id, "gov_auto_approve_discount_pct"), "5") or 5),
        "late_cutoff_time": _get_setting(_ws_key(ws_id, "gov_late_cutoff_time"), "08:30") or "08:30",
        "codir_weekly_enabled": _get_setting(_ws_key(ws_id, "gov_codir_weekly_enabled"), "1") == "1",
        "codir_weekly_hour": _get_setting(_ws_key(ws_id, "gov_codir_weekly_hour"), "08:00") or "08:00",
        "codir_last_sent_week": _get_setting(_ws_key(ws_id, "gov_codir_last_sent_week"), ""),
    }


def save_governance_settings(data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    if "auto_approve_expense_limit" in data:
        try:
            v = max(0.0, float(data["auto_approve_expense_limit"] or 0))
            _set_setting(_ws_key(ws_id, "gov_auto_approve_expense_limit"), str(int(round(v))))
        except (TypeError, ValueError):
            pass
    if "auto_approve_discount_pct" in data:
        try:
            v = max(0.0, min(50.0, float(data["auto_approve_discount_pct"] or 0)))
            _set_setting(_ws_key(ws_id, "gov_auto_approve_discount_pct"), str(v))
        except (TypeError, ValueError):
            pass
    if "late_cutoff_time" in data and re.fullmatch(r"\d{2}:\d{2}", str(data["late_cutoff_time"] or "").strip()):
        _set_setting(_ws_key(ws_id, "gov_late_cutoff_time"), str(data["late_cutoff_time"]).strip())
    if "codir_weekly_enabled" in data:
        _set_setting(_ws_key(ws_id, "gov_codir_weekly_enabled"), "1" if data.get("codir_weekly_enabled") else "0")
    if "codir_weekly_hour" in data and re.fullmatch(r"\d{2}:\d{2}", str(data["codir_weekly_hour"] or "").strip()):
        _set_setting(_ws_key(ws_id, "gov_codir_weekly_hour"), str(data["codir_weekly_hour"]).strip())
    return get_governance_settings(ws_id)


def ensure_default_sops_seeded(workspace_id: int = 1) -> None:
    ws_id = int(workspace_id or 1)
    if ws_id != 1:
        return
    with db.get_conn() as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM governance_sops WHERE COALESCE(workspace_id, 1) = ?",
            (ws_id,),
        ).fetchone()[0]
        if cnt > 0:
            return
        now = _now()
        for s in DEFAULT_SOPS:
            conn.execute(
                """
                INSERT OR IGNORE INTO governance_sops (
                    workspace_id, code, title, owner_role, category, delegation_limit_fcfa, rules_text, is_active, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (ws_id, s["code"], s["title"], s["owner_role"], s["category"], s["delegation_limit_fcfa"], s["rules_text"], now),
            )


def list_sops(workspace_id: int = 1) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ensure_default_sops_seeded(ws_id)
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM governance_sops WHERE COALESCE(workspace_id, 1) = ? AND is_active = 1 ORDER BY code ASC, id ASC",
            (ws_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def save_sop(workspace_id: int, data: Dict[str, Any], sop_id: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    title = (data.get("title") or "").strip()
    rules = (data.get("rules_text") or "").strip()
    if not title or not rules:
        return {"ok": False, "error": "Titre et règles de la procédure requis."}
    code = (data.get("code") or f"SOP-{secrets.token_hex(2).upper()}").strip().upper()[:24]
    owner = (data.get("owner_role") or "Équipe").strip()[:80]
    cat = (data.get("category") or "Opérations").strip()[:40]
    try:
        lim = max(0.0, float(data.get("delegation_limit_fcfa") or 0))
    except (TypeError, ValueError):
        lim = 0.0
    now = _now()

    with db.get_conn() as conn:
        if sop_id:
            cur = conn.execute(
                """
                UPDATE governance_sops SET code = ?, title = ?, owner_role = ?, category = ?,
                    delegation_limit_fcfa = ?, rules_text = ?, updated_at = ?
                WHERE id = ? AND COALESCE(workspace_id, 1) = ?
                """,
                (code, title[:140], owner, cat, lim, rules[:1500], now, int(sop_id), ws_id),
            )
            if cur.rowcount == 0:
                return {"ok": False, "error": "Procédure SOP introuvable."}
            sid = int(sop_id)
        else:
            cur = conn.execute(
                """
                INSERT INTO governance_sops (
                    workspace_id, code, title, owner_role, category, delegation_limit_fcfa, rules_text, is_active, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (ws_id, code, title[:140], owner, cat, lim, rules[:1500], now),
            )
            sid = cur.lastrowid
    return {"ok": True, "id": sid, "code": code}


def delete_sop(workspace_id: int, sop_id: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM governance_sops WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(sop_id), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


# ==============================================================================
# 2. DELEGATED APPROVAL WORKFLOW
# ==============================================================================


def list_approvals(workspace_id: int = 1, status_filter: str = "") -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    where = "WHERE COALESCE(workspace_id, 1) = ?"
    params: List[Any] = [ws_id]
    if status_filter:
        where += " AND status = ?"
        params.append(status_filter.strip().lower())
    with db.get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM governance_approvals {where} ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, id DESC LIMIT 60",
            tuple(params),
        ).fetchall()
    return [dict(r) for r in rows]


def create_approval_request(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    import autonomy_hub

    ws_id = int(workspace_id or 1)
    req_name = (data.get("requester_name") or "").strip() or "Collaborateur"
    req_role = (data.get("requester_role") or "").strip()
    kind = (data.get("kind") or "expense").strip().lower()
    if kind not in ("expense", "discount", "leave", "stock", "other"):
        kind = "other"
    title = (data.get("title") or "").strip()
    if not title:
        return {"ok": False, "error": "Objet de la demande requis."}
    try:
        amount = max(0.0, float(data.get("amount") or 0))
    except (TypeError, ValueError):
        amount = 0.0
    center = (data.get("center") or "Global").strip() or "Global"
    justif = (data.get("justification") or "").strip()[:600]

    cfg = get_governance_settings(ws_id)
    now = _now()
    status = "pending"
    decided_by = ""
    decided_at = ""
    decision_note = ""
    exp_id = None

    if kind == "expense" and 0 < amount <= cfg["auto_approve_expense_limit"]:
        status = "auto_approved"
        decided_by = "Règle SOP Automatique"
        decided_at = now
        decision_note = f"Auto-approuvé (≤ {int(cfg['auto_approve_expense_limit']):,} F)".replace(",", " ")
        er = autonomy_hub.add_expense(ws_id, {
            "expense_date": _today(),
            "category": "Autre",
            "center": center,
            "label": f"[SOP Auto] {title}",
            "amount": amount,
            "approved_by": decided_by,
            "notes": f"Demandé par {req_name}. {justif}".strip(),
        })
        if er.get("ok"):
            exp_id = er.get("id")
    elif kind == "discount" and 0 < amount <= cfg["auto_approve_discount_pct"]:
        status = "auto_approved"
        decided_by = "Règle SOP Automatique"
        decided_at = now
        decision_note = f"Remise ≤ {cfg['auto_approve_discount_pct']} % auto-validée"

    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO governance_approvals (
                workspace_id, requester_name, requester_role, kind, title, amount, center,
                justification, status, decided_by, decision_note, auto_logged_expense_id, created_at, decided_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ws_id, req_name[:100], req_role[:80], kind, title[:180], amount, center,
                justif, status, decided_by, decision_note, exp_id, now, decided_at,
            ),
        )
        aid = cur.lastrowid

    if status == "pending":
        try:
            with db.get_conn() as conn:
                dirs = conn.execute(
                    "SELECT phone FROM team_ops_members WHERE COALESCE(workspace_id, 1) = ? AND is_active = 1 AND is_director = 1 AND TRIM(phone) != ''",
                    (ws_id,),
                ).fetchall()
            amt_str = f"{int(round(amount)):,} F".replace(",", " ") if kind == "expense" else str(amount)
            alert = (
                f"⚖️ *DEMANDE D'APPROBATION #{aid}*\n"
                f"De : *{req_name}*\n"
                f"Type : {kind} · Centre : {center}\n"
                f"Objet : *{title}*\n"
                f"Montant / Valeur : *{amt_str}*\n\n"
                f"Validez en 1 clic dans Gouvernance & SOP."
            )
            for d in dirs:
                wa_client.send_message(phone=d["phone"], text=alert, workspace_id=ws_id)
        except Exception:
            pass

    return {"ok": True, "id": aid, "status": status, "auto_logged_expense_id": exp_id}


def decide_approval(workspace_id: int, approval_id: int, decision: str, decided_by: str = "Direction", note: str = "") -> Dict[str, Any]:
    import autonomy_hub

    ws_id = int(workspace_id or 1)
    dec = (decision or "").strip().lower()
    if dec not in ("approved", "rejected"):
        return {"ok": False, "error": "Décision invalide (approved ou rejected)."}
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM governance_approvals WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(approval_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Demande introuvable."}
        ap = dict(row)

    exp_id = ap.get("auto_logged_expense_id")
    if dec == "approved" and ap["kind"] == "expense" and float(ap.get("amount") or 0) > 0 and not exp_id:
        er = autonomy_hub.add_expense(ws_id, {
            "expense_date": _today(),
            "category": "Autre",
            "center": ap.get("center") or "Global",
            "label": f"[Approuvé #{ap['id']}] {ap['title']}",
            "amount": float(ap["amount"]),
            "approved_by": decided_by,
            "notes": f"Demandé par {ap['requester_name']}",
        })
        if er.get("ok"):
            exp_id = er.get("id")

    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE governance_approvals SET
                status = ?, decided_by = ?, decision_note = ?, auto_logged_expense_id = ?, decided_at = ?
            WHERE id = ? AND COALESCE(workspace_id, 1) = ?
            """,
            (dec, (decided_by or "Direction")[:80], (note or "").strip()[:300], exp_id, _now(), int(approval_id), ws_id),
        )
    return {"ok": True, "id": int(approval_id), "status": dec, "auto_logged_expense_id": exp_id}


# ==============================================================================
# 3. HR ATTENDANCE & RECRUITMENT PIPELINE
# ==============================================================================


def record_team_checkin(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    q = (data.get("query") or data.get("full_name") or "").strip()
    if not q:
        return {"ok": False, "error": "Votre nom complet ou numéro WhatsApp est requis."}
    action = (data.get("action") or "in").strip().lower()
    loc = (data.get("location") or "Siège").strip() or "Siège"
    wdate = (data.get("work_date") or _today()).strip()[:10]
    hhmm = (data.get("time_hhmm") or datetime.now().strftime("%H:%M")).strip()[:5]
    notes = (data.get("notes") or "").strip()[:200]

    # Match against team_ops_members if possible
    q_dig = wa_client.normalize_digits(q)
    q_low = q.lower()
    matched_id = None
    display_name = q
    with db.get_conn() as conn:
        members = conn.execute(
            "SELECT id, full_name, phone FROM team_ops_members WHERE COALESCE(workspace_id, 1) = ? AND is_active = 1",
            (ws_id,),
        ).fetchall()
        for m in members:
            mdig = wa_client.normalize_digits(m["phone"] or "")
            if q_dig and len(q_dig) >= 6 and mdig and mdig.endswith(q_dig[-8:]):
                matched_id = m["id"]
                display_name = m["full_name"]
                break
            if q_low in (m["full_name"] or "").lower():
                matched_id = m["id"]
                display_name = m["full_name"]
                break

        cfg = get_governance_settings(ws_id)
        cutoff = cfg.get("late_cutoff_time") or "08:30"
        if loc.lower().startswith("télé"):
            status = "remote"
        else:
            status = "late" if hhmm > cutoff else "present"

        ex = conn.execute(
            "SELECT * FROM hr_team_attendance WHERE COALESCE(workspace_id, 1) = ? AND full_name = ? AND work_date = ?",
            (ws_id, display_name, wdate),
        ).fetchone()
        if action == "out":
            if ex:
                conn.execute(
                    "UPDATE hr_team_attendance SET check_out_time = ?, notes = CASE WHEN ? != '' THEN ? ELSE notes END WHERE id = ?",
                    (hhmm, notes, notes, ex["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO hr_team_attendance (
                        workspace_id, member_id, full_name, work_date, check_in_time, check_out_time, location, status, notes, created_at
                    ) VALUES (?, ?, ?, ?, '', ?, ?, 'present', ?, ?)
                    """,
                    (ws_id, matched_id, display_name[:100], wdate, hhmm, loc, notes, _now()),
                )
            return {"ok": True, "full_name": display_name, "action": "out", "time": hhmm, "status": dict(ex)["status"] if ex else "present"}

        conn.execute(
            """
            INSERT INTO hr_team_attendance (
                workspace_id, member_id, full_name, work_date, check_in_time, check_out_time, location, status, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?)
            ON CONFLICT(workspace_id, full_name, work_date) DO UPDATE SET
                check_in_time = CASE WHEN check_in_time = '' THEN excluded.check_in_time ELSE check_in_time END,
                location = excluded.location,
                status = excluded.status,
                notes = excluded.notes
            """,
            (ws_id, matched_id, display_name[:100], wdate, hhmm, loc, status, notes, _now()),
        )
    return {"ok": True, "full_name": display_name, "action": "in", "time": hhmm, "status": status, "cutoff": cutoff}


def list_team_attendance(workspace_id: int = 1, work_date: Optional[str] = None) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    wdate = (work_date or _today()).strip()[:10]
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM hr_team_attendance
            WHERE COALESCE(workspace_id, 1) = ? AND work_date = ?
            ORDER BY check_in_time ASC, id DESC
            """,
            (ws_id, wdate),
        ).fetchall()
    return [dict(r) for r in rows]


def list_candidates(workspace_id: int = 1) -> List[Dict[str, Any]]:
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM hr_candidates WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 100",
            (int(workspace_id or 1),),
        ).fetchall()
    return [dict(r) for r in rows]


def create_candidate(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    name = (data.get("full_name") or "").strip()
    phone = wa_client.format_plus_phone(data.get("phone") or "") if data.get("phone") else ""
    if not name or not phone:
        return {"ok": False, "error": "Nom complet et numéro WhatsApp requis."}
    email = (data.get("email") or "").strip().lower()
    role = (data.get("target_role") or "Commercial Terrain").strip()[:80]
    zone = (data.get("zone") or "Lomé").strip()[:60]
    exp = (data.get("experience_summary") or "").strip()[:800]
    now = _now()
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO hr_candidates (
                workspace_id, full_name, phone, email, target_role, zone, experience_summary, stage, score, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'new', 0, '', ?, ?)
            """,
            (ws_id, name[:120], phone, email[:120], role, zone, exp, now, now),
        )
        cid = cur.lastrowid
    return {"ok": True, "id": cid}


def update_candidate(workspace_id: int, cand_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM hr_candidates WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(cand_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Candidat introuvable."}
        cur_c = dict(row)
        stage = (data.get("stage") or cur_c["stage"] or "new").strip().lower()
        if stage not in ("new", "interview", "field_test", "hired", "rejected"):
            stage = "new"
        try:
            score = max(0, min(100, int(data["score"]) if "score" in data else int(cur_c.get("score") or 0)))
        except (TypeError, ValueError):
            score = int(cur_c.get("score") or 0)
        notes = (data.get("notes") if "notes" in data else cur_c.get("notes") or "")[:400]
        conn.execute(
            "UPDATE hr_candidates SET stage = ?, score = ?, notes = ?, updated_at = ? WHERE id = ?",
            (stage, score, notes, _now(), int(cand_id)),
        )
    return {"ok": True, "id": int(cand_id), "stage": stage}


def hire_candidate_to_team(workspace_id: int, cand_id: int) -> Dict[str, Any]:
    import team_ops_hub

    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM hr_candidates WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(cand_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Candidat introuvable."}
        cand = dict(row)

    res = team_ops_hub.save_member(ws_id, {
        "full_name": cand["full_name"],
        "role_key": "commercial_recrute",
        "role_title": f"{cand['target_role']} ({cand['zone']})",
        "mission": "Prospection, génération de RDV/tests de niveau et ventes accompagnées.",
        "territory": cand["zone"],
        "priority_offers": "Test de niveau gratuit, Bootcamp, Livre Zéro Blocage",
        "email": cand.get("email") or "",
        "phone": cand.get("phone") or "",
        "channels": "both",
        "daily_tasks": [
            {"id": "rec_1", "time": "08:30", "label": "Publier 3 statuts WhatsApp MSF + pointage équipe", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "rec_2", "time": "09:30", "label": "40 contacts qualifiés sur zone assignée", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "rec_3", "time": "18:00", "label": "Soumettre le rapport du soir sur /rapport-equipe", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
        ],
        "kpi_targets": "40 contacts/jour · 2 à 4 RDV/jour · Règle caisse 12B stricte",
        "commission_rule": "10 % sur encaissements attribués (règle CRM 12B)",
    })
    if res.get("ok"):
        update_candidate(ws_id, cand_id, {"stage": "hired", "notes": f"Intégré dans l'équipe (ID membre #{res.get('id')})"})
    return res


# ==============================================================================
# 4. SELF-SERVICE PORTALS (STUDENT & INSTRUCTOR)
# ==============================================================================


def lookup_student_portal(workspace_id: int, query: str) -> Dict[str, Any]:
    import academy_hub
    import payments_hub

    ws_id = int(workspace_id or 1)
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "Saisissez votre numéro WhatsApp ou votre email."}
    q_low = q.lower()
    q_dig = wa_client.normalize_digits(q)
    tail = q_dig[-8:] if len(q_dig) >= 6 else ""

    def _matches(phone: str, email: str) -> bool:
        if "@" in q_low and (email or "").strip().lower() == q_low:
            return True
        if tail:
            pd = wa_client.normalize_digits(phone or "")
            if pd and pd.endswith(tail):
                return True
        return False

    enrolls = [e for e in academy_hub.list_enrollments(ws_id) if _matches(e.get("student_phone") or "", e.get("student_email") or "")]
    pay_data = payments_hub.list_payments(search="", workspace_id=ws_id)
    payments = [p for p in (pay_data.get("items") or []) if _matches(p.get("student_phone") or "", p.get("student_email") or "")]

    with db.get_conn() as conn:
        ord_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM catalog_orders WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 150",
                (ws_id,),
            ).fetchall()
        ]
    orders = [o for o in ord_rows if _matches(o.get("customer_phone") or "", o.get("customer_email") or "")]

    if not enrolls and not payments and not orders:
        return {"ok": False, "error": "Aucun dossier trouvé pour ce numéro ou cet email."}

    sname = (enrolls[0]["student_name"] if enrolls else (payments[0]["student_name"] if payments else orders[0]["customer_name"]))
    total_paid = sum(float(p.get("amount_paid") or 0) for p in payments)
    seen_courses = set()
    remaining_total = 0.0
    for p in payments:
        key = (p.get("course_name") or "").strip().lower()
        if key not in seen_courses:
            seen_courses.add(key)
            remaining_total += float(p.get("remaining_balance") or 0)

    return {
        "ok": True,
        "student_name": sname,
        "enrollments": enrolls,
        "payments": payments[:30],
        "orders": orders[:20],
        "totals": {"total_paid": total_paid, "remaining_balance": remaining_total},
        "checkout_enabled": bool(payments_hub.get_gateway_config(ws_id).get("enabled")),
    }


def get_instructor_portal(cohort_code: str) -> Optional[Dict[str, Any]]:
    import academy_hub

    code = (cohort_code or "").strip().upper()
    if not code:
        return None
    academy_hub.ensure_default_cohorts_seeded(1)
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM academy_cohorts WHERE UPPER(code) = ? LIMIT 1", (code,)).fetchone()
    if not row:
        return None
    coh = dict(row)
    ws_id = int(coh.get("workspace_id") or 1)
    return {
        "cohort": coh,
        "workspace": db.get_workspace(ws_id),
        "enrollments": academy_hub.list_enrollments(ws_id, cohort_id=coh["id"]),
        "sessions": academy_hub.list_sessions(ws_id, cohort_id=coh["id"]),
    }


# ==============================================================================
# 5. AUTONOMY READINESS SCORE & AUTOMATED WEEKLY CODIR DIGEST
# ==============================================================================


def compute_autonomy_score(workspace_id: int = 1) -> Dict[str, Any]:
    import autonomy_hub
    import payments_hub
    import team_ops_hub

    ws_id = int(workspace_id or 1)
    t_cfg = team_ops_hub.get_schedule_config(ws_id)
    members = team_ops_hub.list_members(ws_id, active_only=True)
    a_cfg = autonomy_hub.get_autonomy_config(ws_id)
    gw_cfg = payments_hub.get_gateway_config(ws_id)
    sops = list_sops(ws_id)
    inv = autonomy_hub.list_inventory(ws_id)

    configured_members = sum(1 for m in members if (m.get("email") or "").strip() or (m.get("phone") or "").strip())
    cutoff_7d = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    has_recent_bk = bool(a_cfg.get("last_backup_date") and a_cfg["last_backup_date"] >= cutoff_7d)
    has_stock = any((int(it.get("stock_avedji") or 0) + int(it.get("stock_agoe") or 0)) > 0 for it in (inv.get("items") or []))

    checks = [
        {"key": "team_coords", "label": "Équipe renseignée (≥ 3 contacts WhatsApp/Email)", "done": configured_members >= 3, "tip": "Onglet Routines & Rapports Équipe"},
        {"key": "team_auto", "label": "Routines Matin + Rapports 18h activés", "done": bool(t_cfg.get("enabled")), "tip": "Activer l'interrupteur Automatisation quotidienne"},
        {"key": "backup_7d", "label": "Sauvegarde DB récente (< 7 jours)", "done": has_recent_bk, "tip": "Cliquer Backup Maintenant dans Autonomie"},
        {"key": "wa_watchdog", "label": "Watchdog Déconnexion WhatsApp actif", "done": bool(a_cfg.get("wa_watchdog_enabled")), "tip": "Sous-onglet Backups & Watchdog"},
        {"key": "gateway", "label": "Passerelle Mobile Money 24/7 active", "done": bool(gw_cfg.get("enabled")), "tip": "Sous-onglet Passerelle Mobile Money"},
        {"key": "unpaid_auto", "label": "Relance Auto Écolages Impayés active", "done": bool(a_cfg.get("unpaid_enabled")), "tip": "Sous-onglet Backups, Watchdog & Impayés"},
        {"key": "sops", "label": "Manuel SOP & Seuils de délégation actifs", "done": len(sops) >= 3, "tip": "Onglet Gouvernance, RH & SOP"},
        {"key": "stock_init", "label": "Stock physique initialisé (Avédji / Agoè)", "done": has_stock, "tip": "Sous-onglet Stock Livres & Dotations"},
    ]
    passed = sum(1 for c in checks if c["done"])
    score_pct = int(round((passed / len(checks)) * 100)) if checks else 0
    return {"score_pct": score_pct, "passed": passed, "total": len(checks), "checks": checks}


def build_weekly_codir_digest(workspace_id: int = 1) -> Dict[str, Any]:
    import academy_hub
    import autonomy_hub
    import payments_hub

    ws_id = int(workspace_id or 1)
    ws = db.get_workspace(ws_id)
    ws_name = ws.get("name") or "MSF GROUP"
    since_7d = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")

    with db.get_conn() as conn:
        rev_row = conn.execute(
            "SELECT COALESCE(SUM(amount_paid), 0) AS s, COUNT(*) AS cnt FROM student_payments WHERE COALESCE(workspace_id, 1) = ? AND paid_at >= ?",
            (ws_id, since_7d),
        ).fetchone()
        exp_row = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS s FROM finance_expenses WHERE COALESCE(workspace_id, 1) = ? AND expense_date >= ?",
            (ws_id, since_7d),
        ).fetchone()
        rep_cnt = conn.execute(
            "SELECT COUNT(*) FROM team_ops_reports WHERE COALESCE(workspace_id, 1) = ? AND report_date >= ?",
            (ws_id, since_7d),
        ).fetchone()[0]
        pend_ap = conn.execute(
            "SELECT COUNT(*) FROM governance_approvals WHERE COALESCE(workspace_id, 1) = ? AND status = 'pending'",
            (ws_id,),
        ).fetchone()[0]

    rev_7d = float(rev_row["s"] or 0.0)
    exp_7d = float(exp_row["s"] or 0.0)
    net_7d = rev_7d - exp_7d
    unpaid = payments_hub.list_unpaid_balances(ws_id)
    unpaid_tot = sum(float(u.get("remaining_balance") or 0) for u in unpaid)
    inv = autonomy_hub.list_inventory(ws_id)
    rep_cash = float((inv.get("totals") or {}).get("total_rep_cash_due") or 0.0)
    acad = academy_hub.get_academy_dashboard(ws_id)
    score = compute_autonomy_score(ws_id)

    def _f(v: float) -> str:
        return f"{int(round(v)):,} F".replace(",", " ")

    wa_text = (
        f"🏛️ *CODIR HEBDO AUTOMATIQUE — {ws_name}*\n"
        f"📅 Semaine du {_today()} (7 derniers jours)\n"
        f"──────────────────\n"
        f"🤖 Score Autonomie : *{score['score_pct']} %* ({score['passed']}/{score['total']})\n"
        f"💰 CA 7j : *{_f(rev_7d)}* ({int(rev_row['cnt'] or 0)} reçus)\n"
        f"📉 Dépenses 7j : *{_f(exp_7d)}*\n"
        f"💎 Net 7j : *{_f(net_7d)}*\n"
        f"🎓 Impayés actifs : *{_f(unpaid_tot)}* ({len(unpaid)} dossiers)\n"
        f"📦 Stock commerciaux : *{_f(rep_cash)}* à justifier 12B\n"
        f"📋 Rapports 18h reçus (7j) : *{rep_cnt}*\n"
        f"⚖️ Approbations en attente : *{pend_ap}*\n"
        f"🏫 Académie : *{acad['kpis']['total_students']}* apprenants · *{acad['kpis']['certificates_issued']}* certifiés"
    )
    html_body = f"""
    <div style="font-family:'Segoe UI',Arial,sans-serif;max-width:640px;margin:0 auto;border:1px solid #cbd5e1;border-radius:14px;overflow:hidden;background:#fff;">
      <div style="background:linear-gradient(135deg,#0f172a,#006e89);color:#fff;padding:22px 26px;">
        <div style="font-size:11px;letter-spacing:1.4px;color:#93c5fd;text-transform:uppercase;font-weight:700;">{html.escape(ws_name)} · RAPPORT EXÉCUTIF CODIR</div>
        <h1 style="margin:6px 0 0;font-size:20px;">Synthèse Hebdomadaire (7 derniers jours)</h1>
      </div>
      <div style="padding:22px 26px;color:#0f172a;font-size:14px;">
        <p style="margin-top:0;">Score d'autonomie de l'entreprise : <strong style="color:#006e89;font-size:16px;">{score['score_pct']} %</strong> ({score['passed']}/{score['total']} piliers actifs).</p>
        <table width="100%" cellspacing="0" cellpadding="8" style="border-collapse:collapse;border:1px solid #e2e8f0;margin-bottom:16px;">
          <tr style="background:#f8fafc;"><td><strong>CA Encaissé (7j)</strong></td><td align="right"><strong>{_f(rev_7d)}</strong> ({int(rev_row['cnt'] or 0)} reçus)</td></tr>
          <tr><td><strong>Dépenses (7j)</strong></td><td align="right" style="color:#b91c1c;">-{_f(exp_7d)}</td></tr>
          <tr style="background:#ecfdf5;"><td><strong>Résultat Net (7j)</strong></td><td align="right" style="color:#065f46;"><strong>{_f(net_7d)}</strong></td></tr>
          <tr><td><strong>Écolages Impayés</strong></td><td align="right">{_f(unpaid_tot)} ({len(unpaid)} dossiers)</td></tr>
          <tr style="background:#f8fafc;"><td><strong>Stock en Main Commerciaux (12B)</strong></td><td align="right">{_f(rep_cash)}</td></tr>
          <tr><td><strong>Rapports 18h soumis (7j)</strong></td><td align="right">{rep_cnt}</td></tr>
          <tr style="background:#f8fafc;"><td><strong>Décisions en attente Direction</strong></td><td align="right"><strong>{pend_ap}</strong></td></tr>
        </table>
        <p style="font-size:12.5px;color:#64748b;margin-bottom:0;">Généré automatiquement par votre plateforme de pilotage autonome {html.escape(ws_name)}.</p>
      </div>
    </div>
    """
    return {"subject": f"[{ws_name}] Synthèse Hebdo CODIR — Autonomie {score['score_pct']}% · Net {_f(net_7d)}", "html": html_body, "whatsapp": wa_text}


def dispatch_weekly_codir_digest(workspace_id: int = 1, force: bool = False) -> Dict[str, Any]:
    import autonomy_hub
    import campaigns

    ws_id = int(workspace_id or 1)
    week_key = datetime.now().strftime("%Y-W%W")
    cfg = get_governance_settings(ws_id)
    if not force and cfg.get("codir_last_sent_week") == week_key:
        return {"ok": True, "skipped": True, "reason": "already_sent_this_week"}

    msg = build_weekly_codir_digest(ws_id)
    with db.get_conn() as conn:
        directors = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM team_ops_members WHERE COALESCE(workspace_id, 1) = ? AND is_active = 1 AND is_director = 1",
                (ws_id,),
            ).fetchall()
        ]
    wa_sent = 0
    em_sent = 0
    for d in directors:
        if (d.get("phone") or "").strip():
            wr = wa_client.send_message(phone=d["phone"], text=msg["whatsapp"], workspace_id=ws_id)
            if wr.get("ok"):
                wa_sent += 1
        if (d.get("email") or "").strip():
            er = campaigns.send_direct_email(
                to_email=d["email"],
                subject=msg["subject"],
                body=msg["html"],
                to_name=d["full_name"],
                workspace_id=ws_id,
            )
            if er.get("ok"):
                em_sent += 1

    if wa_sent or em_sent:
        _set_setting(_ws_key(ws_id, "gov_codir_last_sent_week"), week_key)
        autonomy_hub.log_event(ws_id, "codir", "success", f"Synthèse CODIR hebdo envoyée ({wa_sent} WA, {em_sent} Email)", week_key)
    return {"ok": True, "wa_sent": wa_sent, "email_sent": em_sent, "directors": len(directors)}


def run_scheduled_governance_tick(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    cfg = get_governance_settings(ws_id)
    if not cfg.get("codir_weekly_enabled"):
        return {"ran": False, "reason": "disabled"}
    now = datetime.now()
    if now.weekday() != 0:
        return {"ran": False, "reason": "not_monday"}
    if now.strftime("%H:%M") < (cfg.get("codir_weekly_hour") or "08:00"):
        return {"ran": False, "reason": "before_hour"}
    return dispatch_weekly_codir_digest(ws_id, force=False)


def get_governance_dashboard(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    score = compute_autonomy_score(ws_id)
    settings = get_governance_settings(ws_id)
    sops = list_sops(ws_id)
    approvals = list_approvals(ws_id)
    attendance = list_team_attendance(ws_id)
    candidates = list_candidates(ws_id)
    codir_preview = build_weekly_codir_digest(ws_id)
    return {
        "ok": True,
        "score": score,
        "settings": settings,
        "sops": sops,
        "approvals": approvals,
        "pending_approvals_count": sum(1 for a in approvals if a.get("status") == "pending"),
        "attendance": attendance,
        "candidates": candidates,
        "codir_preview": codir_preview,
    }
