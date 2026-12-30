"""Pack Autonomie #2 — Gestion Académique MSF GROUP :
Cohortes / Classes (Avédji, Agoè, En ligne), Inscriptions, Séances & Pointage
Présences (Professeur + QR Mobile Apprenant), Évaluations & Certificats Officiels.
"""
from __future__ import annotations

import html
import os
import secrets
from datetime import datetime
from typing import Any, Dict, List, Optional

import db
import wa_client

DEFAULT_COHORTS = [
    {
        "code": "BC27-AVEDJI",
        "title": "Bootcamp Express 2027 — Cohorte Avédji",
        "course_name": "Bootcamp Express 2027",
        "center": "Avédji",
        "instructor_name": "Sylvestre",
        "schedule_label": "Mar · Jeu · Sam (09h–12h)",
        "capacity": 25,
        "tuition_fee": 45000.0,
        "status": "active",
    },
    {
        "code": "ANGPRO-ONLINE",
        "title": "Anglais Professionnel & Prise de Parole — En ligne",
        "course_name": "Anglais Pro & Cadres B2B",
        "center": "En ligne",
        "instructor_name": "Équipe Pédagogique MSF",
        "schedule_label": "Lun · Mer (19h–20h30)",
        "capacity": 40,
        "tuition_fee": 60000.0,
        "status": "active",
    },
    {
        "code": "IARS-2027",
        "title": "IA Appliquée à la Recherche Scientifique (90 % Pratique)",
        "course_name": "IA Appliquée à la Recherche Scientifique",
        "center": "Avédji",
        "instructor_name": "Pôle Recherche & IA MSF",
        "schedule_label": "Samedis (09h–13h) · 6 Ateliers Lab",
        "capacity": 35,
        "tuition_fee": 25000.0,
        "status": "active",
    },
    {
        "code": "CUPPE-2027",
        "title": "Certificat Universitaire Puériculture & Petite Enfance (90 % Pratique)",
        "course_name": "Certificat Universitaire en Puériculture & Petite Enfance",
        "center": "Avédji",
        "instructor_name": "Mawougna Marie-Claire (Bruxelles)",
        "schedule_label": "Ateliers Cliniques & Crèche (90 % Pratique)",
        "capacity": 30,
        "tuition_fee": 45000.0,
        "status": "active",
    },
    {
        "code": "AUTOSANTE-2027",
        "title": "Automatisation & IA Appliquées à la Santé (90 % Pratique)",
        "course_name": "Automatisation & IA Appliquées à la Santé",
        "center": "Avédji",
        "instructor_name": "Pôle Tech & Santé MSF",
        "schedule_label": "6 Labs Techniques · Cliniques & Pharmacies",
        "capacity": 35,
        "tuition_fee": 30000.0,
        "status": "active",
    },
    {
        "code": "HOMEKIDS-2027",
        "title": "Home Tuition Kids & Ados (8 – 16 ans · 2 séances/sem.)",
        "course_name": "Home Tuition Kids & Ados (8 – 16 ans)",
        "center": "À domicile (Lomé) & En ligne",
        "instructor_name": "Équipe Pédagogique Kids MSF",
        "schedule_label": "2 séances / semaine (8 séances/mois) · Horaires flexibles",
        "capacity": 40,
        "tuition_fee": 35000.0,
        "status": "active",
    },
    {
        "code": "CAP2027-S2",
        "title": "Prenez de l'Avance sur 2027 — Session #2 (26 & 27 Déc. 2026)",
        "course_name": "Workshop Prenez de l'Avance sur 2027 (Session #2)",
        "center": "Avédji Limousine & Visio Direct",
        "instructor_name": "Équipe Direction & IA MSF",
        "schedule_label": "Sam. 26 Déc. (08h30 & 14h30 Pro) • Dim. 27 Déc. (16h30 Visio)",
        "capacity": 80,
        "tuition_fee": 2000.0,
        "status": "active",
    },
]

_COHORTS_SEEDED_WS: set = set()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def ensure_default_cohorts_seeded(workspace_id: int = 1) -> None:
    ws_id = int(workspace_id or 1)
    if ws_id != 1:
        return
    ckey = (db.DB_PATH, ws_id)
    if ckey in _COHORTS_SEEDED_WS:
        return
    with db.get_conn() as conn:
        now = _now()
        for c in DEFAULT_COHORTS:
            conn.execute(
                """
                INSERT OR IGNORE INTO academy_cohorts (
                    workspace_id, code, title, course_name, center, instructor_name,
                    schedule_label, start_date, end_date, capacity, tuition_fee, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?)
                """,
                (
                    ws_id, c["code"], c["title"], c["course_name"], c["center"],
                    c["instructor_name"], c["schedule_label"], _today(),
                    c["capacity"], c["tuition_fee"], c["status"], now,
                ),
            )
        conn.execute(
            """
            UPDATE academy_cohorts
            SET instructor_name = 'Mawougna Marie-Claire (Bruxelles)'
            WHERE COALESCE(workspace_id, 1) = ? AND code = 'CUPPE-2027' AND instructor_name NOT LIKE '%Mawougna%'
            """,
            (ws_id,),
        )
    _COHORTS_SEEDED_WS.add(ckey)


def list_cohorts(workspace_id: int = 1) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ensure_default_cohorts_seeded(ws_id)
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM academy_cohorts WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
        enr_counts = {
            r["cohort_id"]: dict(r)
            for r in conn.execute(
                """
                SELECT cohort_id,
                       COUNT(*) AS total,
                       SUM(CASE WHEN certificate_code != '' THEN 1 ELSE 0 END) AS certified
                FROM academy_enrollments
                WHERE COALESCE(workspace_id, 1) = ?
                GROUP BY cohort_id
                """,
                (ws_id,),
            ).fetchall()
        }
        sess_counts = {
            r["cohort_id"]: int(r["cnt"] or 0)
            for r in conn.execute(
                "SELECT cohort_id, COUNT(*) AS cnt FROM academy_sessions WHERE COALESCE(workspace_id, 1) = ? GROUP BY cohort_id",
                (ws_id,),
            ).fetchall()
        }
    for r in rows:
        ec = enr_counts.get(r["id"]) or {}
        r["enrolled_count"] = int(ec.get("total") or 0)
        r["certified_count"] = int(ec.get("certified") or 0)
        r["sessions_count"] = sess_counts.get(r["id"], 0)
    return rows


def save_cohort(workspace_id: int, data: Dict[str, Any], cohort_id: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    title = (data.get("title") or "").strip()
    code = (data.get("code") or "").strip().upper()[:32]
    if not title:
        return {"ok": False, "error": "Le nom de la cohorte est requis."}
    if not code:
        code = f"COH-{secrets.token_hex(3).upper()}"
    course_name = (data.get("course_name") or title).strip()
    center = (data.get("center") or ("Avédji" if ws_id == 1 else "Principal")).strip() or ("Avédji" if ws_id == 1 else "Principal")
    inst = (data.get("instructor_name") or "").strip()
    sched = (data.get("schedule_label") or "").strip()
    start_d = (data.get("start_date") or _today()).strip()[:10]
    end_d = (data.get("end_date") or "").strip()[:10]
    try:
        cap = max(1, int(data.get("capacity") or 30))
        fee = max(0.0, float(data.get("tuition_fee") or 0))
    except (TypeError, ValueError):
        cap, fee = 30, 0.0
    status = (data.get("status") or "active").strip().lower()
    if status not in ("planned", "active", "completed"):
        status = "active"

    with db.get_conn() as conn:
        if cohort_id:
            cur = conn.execute(
                """
                UPDATE academy_cohorts SET
                    code = ?, title = ?, course_name = ?, center = ?, instructor_name = ?,
                    schedule_label = ?, start_date = ?, end_date = ?, capacity = ?, tuition_fee = ?, status = ?
                WHERE id = ? AND COALESCE(workspace_id, 1) = ?
                """,
                (code, title[:120], course_name[:120], center, inst[:80], sched[:80], start_d, end_d, cap, fee, status, int(cohort_id), ws_id),
            )
            if cur.rowcount == 0:
                return {"ok": False, "error": "Cohorte introuvable."}
            cid = int(cohort_id)
        else:
            cur = conn.execute(
                """
                INSERT INTO academy_cohorts (
                    workspace_id, code, title, course_name, center, instructor_name,
                    schedule_label, start_date, end_date, capacity, tuition_fee, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ws_id, code, title[:120], course_name[:120], center, inst[:80], sched[:80], start_d, end_d, cap, fee, status, _now()),
            )
            cid = cur.lastrowid
    return {"ok": True, "id": cid, "code": code}


def delete_cohort(workspace_id: int, cohort_id: int) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        conn.execute(
            "DELETE FROM academy_attendance WHERE session_id IN (SELECT id FROM academy_sessions WHERE cohort_id = ? AND COALESCE(workspace_id, 1) = ?)",
            (int(cohort_id), ws_id),
        )
        conn.execute("DELETE FROM academy_sessions WHERE cohort_id = ? AND COALESCE(workspace_id, 1) = ?", (int(cohort_id), ws_id))
        conn.execute("DELETE FROM academy_enrollments WHERE cohort_id = ? AND COALESCE(workspace_id, 1) = ?", (int(cohort_id), ws_id))
        cur = conn.execute("DELETE FROM academy_cohorts WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (int(cohort_id), ws_id))
    return {"ok": cur.rowcount > 0}


def list_enrollments(workspace_id: int = 1, cohort_id: Optional[int] = None) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    where = "WHERE COALESCE(e.workspace_id, 1) = ?"
    params: List[Any] = [ws_id]
    if cohort_id:
        where += " AND e.cohort_id = ?"
        params.append(int(cohort_id))

    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT e.*, c.code AS cohort_code, c.title AS cohort_title,
                       c.course_name, c.center, c.instructor_name
                FROM academy_enrollments e
                LEFT JOIN academy_cohorts c ON c.id = e.cohort_id
                {where}
                ORDER BY e.id DESC
                """,
                tuple(params),
            ).fetchall()
        ]
        sess_totals = {
            r["cohort_id"]: int(r["cnt"] or 0)
            for r in conn.execute(
                "SELECT cohort_id, COUNT(*) AS cnt FROM academy_sessions WHERE COALESCE(workspace_id, 1) = ? GROUP BY cohort_id",
                (ws_id,),
            ).fetchall()
        }
        att_counts = {
            r["enrollment_id"]: int(r["cnt"] or 0)
            for r in conn.execute(
                """
                SELECT enrollment_id, COUNT(*) AS cnt
                FROM academy_attendance
                WHERE COALESCE(workspace_id, 1) = ? AND status IN ('present', 'late')
                GROUP BY enrollment_id
                """,
                (ws_id,),
            ).fetchall()
        }

    for r in rows:
        tot_s = sess_totals.get(r["cohort_id"], 0)
        att_s = att_counts.get(r["id"], 0)
        r["sessions_total"] = tot_s
        r["sessions_attended"] = att_s
        r["attendance_pct"] = round((att_s / tot_s) * 100.0, 1) if tot_s > 0 else 100.0
        r["progression_delta"] = round(float(r.get("score_end") or 0) - float(r.get("score_start") or 0), 1)
    return rows


def enroll_student(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    try:
        cohort_id = int(data.get("cohort_id") or 0)
    except (TypeError, ValueError):
        cohort_id = 0
    name = (data.get("student_name") or "").strip()
    if cohort_id <= 0 or not name:
        return {"ok": False, "error": "Cohorte et nom de l'apprenant requis."}

    phone = wa_client.format_plus_phone(data.get("student_phone") or "") if data.get("student_phone") else ""
    email = (data.get("student_email") or "").strip().lower()
    lvl_start = (data.get("level_start") or "A1").strip()[:20]
    try:
        score_start = float(data.get("score_start") or 0)
    except (TypeError, ValueError):
        score_start = 0.0

    with db.get_conn() as conn:
        coh = conn.execute(
            "SELECT id FROM academy_cohorts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (cohort_id, ws_id),
        ).fetchone()
        if not coh:
            return {"ok": False, "error": "Cohorte introuvable."}

        cid = data.get("contact_id")
        if not cid and email:
            r = conn.execute(
                "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
                (ws_id, email),
            ).fetchone()
            if r:
                cid = int(r["id"])
        if not cid and phone:
            cid = wa_client.find_contact_id_by_phone(conn, phone, workspace_id=ws_id)

        now = _now()
        try:
            cur = conn.execute(
                """
                INSERT INTO academy_enrollments (
                    workspace_id, cohort_id, contact_id, student_name, student_phone,
                    student_email, level_start, score_start, level_end, score_end,
                    status, notes, enrolled_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (
                    ws_id, cohort_id, cid, name[:120], phone, email,
                    lvl_start, score_start, lvl_start, score_start,
                    (data.get("notes") or "").strip()[:300], now,
                ),
            )
            eid = cur.lastrowid
        except Exception:
            return {"ok": False, "error": "Cet apprenant est déjà inscrit dans cette cohorte."}
    return {"ok": True, "id": eid}


def update_enrollment_eval(workspace_id: int, enroll_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM academy_enrollments WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(enroll_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Inscription introuvable."}
        cur_e = dict(row)

        def _f(k: str) -> float:
            try:
                return float(data[k]) if k in data else float(cur_e.get(k) or 0)
            except (TypeError, ValueError):
                return float(cur_e.get(k) or 0)

        lvl_s = (data.get("level_start") if "level_start" in data else cur_e.get("level_start") or "A1").strip()[:20]
        lvl_e = (data.get("level_end") if "level_end" in data else cur_e.get("level_end") or lvl_s).strip()[:20]
        status = (data.get("status") if "status" in data else cur_e.get("status") or "active").strip().lower()
        if status not in ("active", "graduated", "dropped"):
            status = "active"
        notes = (data.get("notes") if "notes" in data else cur_e.get("notes") or "").strip()[:300]

        conn.execute(
            """
            UPDATE academy_enrollments SET
                level_start = ?, score_start = ?, level_end = ?, score_end = ?, status = ?, notes = ?
            WHERE id = ? AND COALESCE(workspace_id, 1) = ?
            """,
            (lvl_s, _f("score_start"), lvl_e, _f("score_end"), status, notes, int(enroll_id), ws_id),
        )
    return {"ok": True, "id": int(enroll_id)}


def create_session(workspace_id: int, cohort_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    topic = (data.get("topic") or "").strip() or "Séance de formation"
    sdate = (data.get("session_date") or _today()).strip()[:10]
    tok = secrets.token_urlsafe(12)
    with db.get_conn() as conn:
        coh = conn.execute(
            "SELECT instructor_name FROM academy_cohorts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(cohort_id), ws_id),
        ).fetchone()
        if not coh:
            return {"ok": False, "error": "Cohorte introuvable."}
        inst = (data.get("instructor_name") or coh["instructor_name"] or "").strip()
        cur = conn.execute(
            """
            INSERT INTO academy_sessions (workspace_id, cohort_id, session_date, topic, instructor_name, checkin_token, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (ws_id, int(cohort_id), sdate, topic[:160], inst[:80], tok, _now()),
        )
        sid = cur.lastrowid
    return {"ok": True, "id": sid, "checkin_token": tok}


def list_sessions(workspace_id: int = 1, cohort_id: Optional[int] = None) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    where = "WHERE COALESCE(s.workspace_id, 1) = ?"
    params: List[Any] = [ws_id]
    if cohort_id:
        where += " AND s.cohort_id = ?"
        params.append(int(cohort_id))
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT s.*, c.title AS cohort_title, c.center
                FROM academy_sessions s
                LEFT JOIN academy_cohorts c ON c.id = s.cohort_id
                {where}
                ORDER BY s.session_date DESC, s.id DESC
                LIMIT 60
                """,
                tuple(params),
            ).fetchall()
        ]
        att_rows = conn.execute(
            """
            SELECT session_id, status, COUNT(*) AS cnt
            FROM academy_attendance
            WHERE COALESCE(workspace_id, 1) = ?
            GROUP BY session_id, status
            """,
            (ws_id,),
        ).fetchall()
    att_map: Dict[int, Dict[str, int]] = {}
    for ar in att_rows:
        d = att_map.setdefault(int(ar["session_id"]), {"present": 0, "late": 0, "absent": 0})
        if ar["status"] in d:
            d[ar["status"]] = int(ar["cnt"] or 0)
    for r in rows:
        stats = att_map.get(r["id"]) or {"present": 0, "late": 0, "absent": 0}
        r["present_count"] = stats["present"] + stats["late"]
        r["absent_count"] = stats["absent"]
    return rows


def get_session_by_token(token: str) -> Optional[Dict[str, Any]]:
    tok = (token or "").strip()
    if not tok:
        return None
    with db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT s.*, c.title AS cohort_title, c.course_name, c.center
            FROM academy_sessions s
            LEFT JOIN academy_cohorts c ON c.id = s.cohort_id
            WHERE s.checkin_token = ?
            """,
            (tok,),
        ).fetchone()
    return dict(row) if row else None


def mark_attendance_batch(workspace_id: int, session_id: int, records: List[Dict[str, Any]]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    now = _now()
    saved = 0
    with db.get_conn() as conn:
        srow = conn.execute(
            "SELECT id FROM academy_sessions WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(session_id), ws_id),
        ).fetchone()
        if not srow:
            return {"ok": False, "error": "Séance introuvable."}
        for rec in records:
            try:
                eid = int(rec.get("enrollment_id") or 0)
            except (TypeError, ValueError):
                continue
            if eid <= 0:
                continue
            st = (rec.get("status") or "present").strip().lower()
            if st not in ("present", "late", "absent", "excused"):
                st = "present"
            conn.execute(
                """
                INSERT INTO academy_attendance (workspace_id, session_id, enrollment_id, status, checked_in_at, notes)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, enrollment_id) DO UPDATE SET
                    status = excluded.status,
                    checked_in_at = excluded.checked_in_at,
                    notes = excluded.notes
                """,
                (ws_id, int(session_id), eid, st, now, (rec.get("notes") or "").strip()[:200]),
            )
            saved += 1
    return {"ok": True, "saved": saved}


def student_self_checkin(token: str, student_query: str) -> Dict[str, Any]:
    sess = get_session_by_token(token)
    if not sess:
        return {"ok": False, "error": "Lien de pointage invalide ou expiré."}
    q = (student_query or "").strip()
    if not q:
        return {"ok": False, "error": "Veuillez saisir votre numéro WhatsApp ou votre nom complet."}

    q_digits = wa_client.normalize_digits(q)
    q_low = q.lower()
    with db.get_conn() as conn:
        enrolls = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM academy_enrollments WHERE cohort_id = ?",
                (sess["cohort_id"],),
            ).fetchall()
        ]
    matched = None
    for e in enrolls:
        if q_digits and len(q_digits) >= 6:
            edig = wa_client.normalize_digits(e.get("student_phone") or "")
            if edig and edig.endswith(q_digits[-8:]):
                matched = e
                break
        if q_low in (e.get("student_name") or "").lower():
            matched = e
            break
    if not matched:
        return {"ok": False, "error": "Aucun apprenant inscrit trouvé dans cette cohorte avec ce nom/numéro."}

    mark_attendance_batch(int(sess.get("workspace_id") or 1), int(sess["id"]), [{"enrollment_id": matched["id"], "status": "present", "notes": "Auto-pointage QR"}])
    return {"ok": True, "student_name": matched["student_name"], "session_topic": sess["topic"], "cohort_title": sess["cohort_title"]}


def issue_certificate(
    workspace_id: int,
    enrollment_id: int,
    base_url: str = "",
    send_notifications: bool = False,
) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT e.*, c.title AS cohort_title, c.course_name, c.center
            FROM academy_enrollments e
            LEFT JOIN academy_cohorts c ON c.id = e.cohort_id
            WHERE e.id = ? AND COALESCE(e.workspace_id, 1) = ?
            """,
            (int(enrollment_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Inscription introuvable."}
        enr = dict(row)
        code = (enr.get("certificate_code") or "").strip()
        if not code:
            code = f"CERT-MSF-{datetime.now().strftime('%Y')}-{secrets.token_hex(3).upper()}"
        issued_at = (enr.get("certificate_issued_at") or "").strip() or _today()
        conn.execute(
            """
            UPDATE academy_enrollments SET
                status = 'graduated', certificate_code = ?, certificate_issued_at = ?
            WHERE id = ?
            """,
            (code, issued_at, int(enrollment_id)),
        )

    ws = db.get_workspace(ws_id)
    pub = (base_url or ws.get("public_base_url") or os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or "https://web-production-c827d2f7.up.railway.app"
    cert_url = f"{pub}/certificat/{code}"

    wa_sent = False
    email_sent = False
    if send_notifications:
        if enr.get("student_phone"):
            ws_name_wa = ws.get("name") or "MSF GROUP"
            msg = (
                f"🎓 *FÉLICITATIONS {enr['student_name'].split(' ')[0]} !*\n\n"
                f"Votre *Certificat Officiel {ws_name_wa}* pour la formation *{enr.get('course_name') or enr.get('cohort_title')}* est prêt !\n"
                f"• N° Authentification : *{code}*\n"
                f"• Télécharger / Imprimer en PDF :\n{cert_url}\n\n"
                f"Bravo pour votre parcours !"
            )
            wr = wa_client.send_message(phone=enr["student_phone"], text=msg, workspace_id=ws_id)
            wa_sent = bool(wr.get("ok"))
        if enr.get("student_email") and "@" in enr["student_email"]:
            import campaigns
            ws_name = ws.get("name") or "MSF GROUP"
            body_html = (
                f"<div style='font-family:Arial,sans-serif;max-width:600px;margin:0 auto;border:1px solid #d4af37;border-radius:12px;overflow:hidden;'>"
                f"<div style='background:#0f172a;color:#fff;padding:22px 24px;'>"
                f"<div style='font-size:11px;color:#fcd34d;letter-spacing:1.4px;text-transform:uppercase;'>{html.escape(ws_name)}</div>"
                f"<h2 style='margin:6px 0 0;'>🎓 Votre Certificat Officiel est prêt !</h2></div>"
                f"<div style='padding:22px 24px;color:#0f172a;font-size:14px;line-height:1.55;'>"
                f"<p>Félicitations <strong>{html.escape(enr['student_name'])}</strong>,</p>"
                f"<p>Votre certificat officiel de réussite pour <strong>{html.escape(enr.get('course_name') or enr.get('cohort_title') or '')}</strong> a été délivré sous le numéro <strong>{html.escape(code)}</strong>.</p>"
                f"<p style='margin:20px 0;text-align:center;'><a href='{html.escape(cert_url)}' style='display:inline-block;padding:12px 24px;background:#0f172a;color:#fcd34d;text-decoration:none;border-radius:8px;font-weight:700;'>🏆 Ouvrir &amp; Télécharger mon Certificat PDF</a></p>"
                f"</div></div>"
            )
            er = campaigns.send_direct_email(
                to_email=enr["student_email"],
                subject=f"🎓 [{ws_name}] Votre Certificat Officiel — {code}",
                body=body_html,
                to_name=enr["student_name"],
                workspace_id=ws_id,
            )
            email_sent = bool(er.get("ok"))

    return {"ok": True, "certificate_code": code, "cert_url": cert_url, "wa_sent": wa_sent, "email_sent": email_sent}


def get_certificate_by_code(code: str) -> Optional[Dict[str, Any]]:
    c = (code or "").strip().upper()
    if not c:
        return None
    with db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT e.*, c.code AS cohort_code, c.title AS cohort_title,
                   c.course_name, c.center, c.instructor_name, c.start_date, c.end_date
            FROM academy_enrollments e
            LEFT JOIN academy_cohorts c ON c.id = e.cohort_id
            WHERE UPPER(e.certificate_code) = ?
            """,
            (c,),
        ).fetchone()
        if not row:
            return None
        enr = dict(row)
        ws_id = int(enr.get("workspace_id") or 1)
        tot_s = conn.execute("SELECT COUNT(*) FROM academy_sessions WHERE cohort_id = ?", (enr["cohort_id"],)).fetchone()[0]
        att_s = conn.execute(
            "SELECT COUNT(*) FROM academy_attendance WHERE enrollment_id = ? AND status IN ('present', 'late')",
            (enr["id"],),
        ).fetchone()[0]
    ws = db.get_workspace(ws_id)
    enr["attendance_pct"] = round((att_s / tot_s) * 100.0, 1) if tot_s > 0 else 100.0
    enr["progression_delta"] = round(float(enr.get("score_end") or 0) - float(enr.get("score_start") or 0), 1)
    return {"certificate": enr, "workspace": ws}


def get_academy_dashboard(workspace_id: int = 1, cohort_id: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    cohorts = list_cohorts(ws_id)
    enrollments = list_enrollments(ws_id, cohort_id=cohort_id)
    sessions = list_sessions(ws_id, cohort_id=cohort_id)
    certs = [e for e in enrollments if (e.get("certificate_code") or "").strip()]
    avg_att = round(sum(float(e.get("attendance_pct") or 0) for e in enrollments) / len(enrollments), 1) if enrollments else 100.0
    return {
        "ok": True,
        "kpis": {
            "active_cohorts": sum(1 for c in cohorts if c.get("status") == "active"),
            "total_cohorts": len(cohorts),
            "total_students": len(enrollments),
            "avg_attendance_pct": avg_att,
            "certificates_issued": len(certs),
        },
        "cohorts": cohorts,
        "enrollments": enrollments,
        "sessions": sessions,
        "certificates": certs,
    }
