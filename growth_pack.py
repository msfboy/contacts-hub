"""MSF GROUP Growth Suite: Packs A (Rep Portal & Payouts), B (Quiz & QR Certificates), C (B2B 10 Ecoles / 20 PME & Autopilot)."""

import hashlib
import hmac
import html as html_lib
import json
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import campaigns
import db
import wa_client


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ==================== PACK A: REP PORTAL & COMMISSION PAYOUTS ====================


def _rep_portal_secret() -> bytes:
    return db.get_or_create_local_secret("rep_portal_secret", env_var="CONTACTSHUB_PORTAL_SECRET").encode("utf-8")


def make_rep_portal_token(username: str, workspace_id: int = 1) -> str:
    """Create a deterministic signed token for a collaborator's mobile portal."""
    uname = (username or "").strip()
    payload = f"{int(workspace_id or 1)}:{uname}"
    sig = hmac.new(_rep_portal_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    return f"{int(workspace_id or 1)}.{uname}.{sig}"


def verify_rep_portal_token(token: str) -> Optional[Dict[str, Any]]:
    raw = (token or "").strip()
    parts = raw.split(".", 2)
    if len(parts) != 3:
        return None
    try:
        ws_id = int(parts[0])
    except ValueError:
        return None
    uname, given_sig = parts[1], parts[2]
    expected = make_rep_portal_token(uname, ws_id).split(".", 2)[2]
    if not hmac.compare_digest(given_sig, expected):
        return None
    return {"workspace_id": ws_id, "username": uname}


def get_commission_summary(workspace_id: int = 1) -> Dict[str, Any]:
    """Combine commercial rep earned commissions + Zémidjan ZED bonuses minus payouts."""
    import executive_brief

    ws_id = int(workspace_id or 1)
    lb = executive_brief.compute_sales_leaderboard(ws_id)
    currency = lb.get("currency") or "FCFA"

    with db.get_conn() as conn:
        payouts = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM commission_payouts WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 120",
                (ws_id,),
            ).fetchall()
        ]
        zed_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT UPPER(channel_tag) AS channel_tag,
                       SUM(CASE WHEN status IN ('checked_in', 'redeemed') THEN 1 ELSE 0 END) AS checked_in
                FROM privilege_vouchers
                WHERE COALESCE(workspace_id, 1) = ? AND UPPER(channel_tag) LIKE 'ZED%'
                GROUP BY UPPER(channel_tag)
                ORDER BY channel_tag ASC
                """,
                (ws_id,),
            ).fetchall()
        ]

    paid_by_key: Dict[str, float] = {}
    for p in payouts:
        k = f"{(p['payee_type'] or '').strip().lower()}:{(p['payee_key'] or '').strip().lower()}"
        paid_by_key[k] = paid_by_key.get(k, 0.0) + float(p.get("amount") or 0)

    balances: List[Dict[str, Any]] = []
    for rep in lb.get("leaderboard") or []:
        uname = rep["username"]
        if uname == "Non assigné":
            continue
        earned = float(rep.get("commission_earned") or 0)
        paid = round(paid_by_key.get(f"rep:{uname.lower()}", 0.0), 0)
        balances.append({
            "payee_type": "rep",
            "payee_key": uname,
            "payee_name": rep.get("display_name") or uname,
            "earned": round(earned, 0),
            "paid": paid,
            "due": round(max(0.0, earned - paid), 0),
            "detail": f"CA {int(round(rep.get('revenue_collected') or 0)):,} {currency} · {lb.get('commission_pct', 10)}%".replace(",", " "),
        })

    for z in zed_rows:
        tag = z["channel_tag"]
        chk = int(z.get("checked_in") or 0)
        earned = float(chk * 2500)
        paid = round(paid_by_key.get(f"zed:{tag.lower()}", 0.0), 0)
        balances.append({
            "payee_type": "zed",
            "payee_key": tag,
            "payee_name": f"Zémidjan Ambassadeur ({tag})",
            "earned": earned,
            "paid": paid,
            "due": round(max(0.0, earned - paid), 0),
            "detail": f"{chk} venu(s) × 2 500 {currency}",
        })

    return {
        "currency": currency,
        "commission_pct": lb.get("commission_pct", 10.0),
        "balances": balances,
        "payouts": payouts,
    }


def record_commission_payout(workspace_id: int, data: Dict[str, Any], created_by: str = "admin") -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    ptype = (data.get("payee_type") or "rep").strip().lower()
    if ptype not in ("rep", "zed"):
        ptype = "rep"
    pkey = (data.get("payee_key") or "").strip()[:60]
    pname = (data.get("payee_name") or pkey).strip()[:120]
    try:
        amount = float(data.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0.0
    if not pkey or amount <= 0:
        return {"ok": False, "error": "Bénéficiaire et montant positif requis."}
    method = (data.get("payment_method") or "TMoney").strip()[:60]
    ref = (data.get("payment_ref") or f"COM-{secrets.token_hex(3).upper()}").strip()[:80]
    notes = (data.get("notes") or "").strip()[:300]
    now = _now()
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO commission_payouts (
                workspace_id, payee_type, payee_key, payee_name, amount,
                payment_method, payment_ref, notes, paid_at, created_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ws_id, ptype, pkey, pname, amount, method, ref, notes, now, created_by),
        )
        row = conn.execute("SELECT * FROM commission_payouts WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"ok": True, "payout": dict(row)}


def get_rep_portal_data(username: str, workspace_id: int = 1, public_base_url: str = "") -> Optional[Dict[str, Any]]:
    import executive_brief

    ws_id = int(workspace_id or 1)
    lb = executive_brief.compute_sales_leaderboard(ws_id, public_base_url)
    rep = next((r for r in (lb.get("leaderboard") or []) if (r.get("username") or "").lower() == username.lower()), None)
    if not rep:
        return None
    comm = get_commission_summary(ws_id)
    bal = next((b for b in comm["balances"] if b["payee_type"] == "rep" and (b.get("payee_key") or "").lower() == username.lower()), None)

    with db.get_conn() as conn:
        leads = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, full_name, phone, email, status, lead_score, source_type, created_at
                FROM contacts
                WHERE COALESCE(workspace_id, 1) = ? AND LOWER(TRIM(assigned_to)) = LOWER(?)
                ORDER BY id DESC LIMIT 40
                """,
                (ws_id, username),
            ).fetchall()
        ]
        orders = [
            dict(r)
            for r in conn.execute(
                """
                SELECT order_ref, customer_name, item_title, total_amount, payment_status, created_at
                FROM catalog_orders
                WHERE COALESCE(workspace_id, 1) = ? AND LOWER(TRIM(rep_username)) = LOWER(?)
                ORDER BY id DESC LIMIT 25
                """,
                (ws_id, username),
            ).fetchall()
        ]
        payouts = [p for p in comm["payouts"] if p["payee_type"] == "rep" and (p.get("payee_key") or "").lower() == username.lower()]

    import catalog_hub

    pct = float(lb.get("commission_pct", 10.0) or 0.0)
    currency = lb.get("currency") or "FCFA"
    catalog_commissions: List[Dict[str, Any]] = []
    for it in catalog_hub.list_items(ws_id, active_only=True):
        price = float(it.get("price") or 0)
        catalog_commissions.append({
            "id": it["id"],
            "slug": it.get("slug") or "",
            "title": it.get("title") or "",
            "category": it.get("category") or "",
            "pole_label": it.get("pole_label") or "",
            "item_format": it.get("item_format") or "service",
            "price": price,
            "currency": it.get("currency") or currency,
            "commission_pct": pct,
            "commission_amount": round(price * (pct / 100.0), 0),
        })

    for o in orders:
        is_paid = (o.get("payment_status") or "").strip().lower() in ("paid", "delivered")
        o["commission_amount"] = round(float(o.get("total_amount") or 0) * (pct / 100.0), 0)
        o["is_paid"] = is_paid

    return {
        "rep": rep,
        "currency": currency,
        "commission_pct": lb.get("commission_pct", 10.0),
        "balance": bal or {"earned": rep.get("commission_earned", 0), "paid": 0, "due": rep.get("commission_earned", 0)},
        "catalog_commissions": catalog_commissions,
        "leads": leads,
        "orders": orders,
        "payouts": payouts,
    }


# ==================== PACK B: 5-MIN PLACEMENT QUIZ & QR CERTIFICATES ====================

PLACEMENT_QUESTIONS: List[Dict[str, Any]] = [
    {"id": "q1", "domain": "en", "q": "1. Hello! How _____ you today?", "options": ["am", "is", "are", "be"], "ans": 2},
    {"id": "q2", "domain": "en", "q": "2. She _____ to our Lomé office every morning.", "options": ["go", "goes", "going", "gone"], "ans": 1},
    {"id": "q3", "domain": "en", "q": "3. Yesterday, we _____ an important client meeting.", "options": ["have", "has", "had", "having"], "ans": 2},
    {"id": "q4", "domain": "en", "q": "4. Please find attached the invoice _____ your review.", "options": ["for", "at", "since", "into"], "ans": 0},
    {"id": "q5", "domain": "en", "q": "5. If I _____ fluent in English, I would apply for the international job.", "options": ["am", "was", "were", "be"], "ans": 2},
    {"id": "q6", "domain": "en", "q": "6. By next December, our team _____ the automation project.", "options": ["will complete", "will have completed", "completes", "completed"], "ans": 1},
    {"id": "q7", "domain": "ai", "q": "7. Quel outil utilisez-vous le plus pour gagner du temps ?", "options": ["Aucun pour l'instant", "Word / Excel basique", "WhatsApp Business & Tableaux", "ChatGPT / Prompts & Automatisations"], "ans": 3},
    {"id": "q8", "domain": "ai", "q": "8. Pour obtenir une réponse précise d'une IA (ChatGPT/Claude), que faut-il définir ?", "options": ["Un mot seul", "Un rôle, un contexte et le format attendu", "La copier sans la relire", "Uniquement la langue"], "ans": 1},
    {"id": "q9", "domain": "ai", "q": "9. Dans Excel / Google Sheets, à quoi sert un Tableau Croisé Dynamique ?", "options": ["Dessiner des icônes", "Synthétiser et analyser des centaines de lignes en 3 clics", "Envoyer un SMS", "Éteindre le PC"], "ans": 1},
    {"id": "q10", "domain": "ai", "q": "10. Quel est votre objectif prioritaire sur 90 jours ?", "options": ["Parler anglais avec aisance", "Maîtriser Bureautique, IA ou Python", "Automatiser ma PME / entreprise", "Certifications TOEFL / IELTS ou Enfant"], "ans": 0},
]


def submit_placement_test(data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    name = (data.get("full_name") or "").strip()[:120]
    phone = wa_client.format_plus_phone(data.get("phone") or "")
    email = (data.get("email") or "").strip().lower()[:160]
    raw_rep = (data.get("rep") or data.get("rep_username") or "").strip()[:60]
    answers = data.get("answers") or {}
    if not name or not phone:
        return {"ok": False, "error": "Nom complet et numéro WhatsApp requis pour recevoir votre bilan."}

    en_score = 0
    ai_score = 0
    for q in PLACEMENT_QUESTIONS:
        given = answers.get(q["id"])
        try:
            g_int = int(given)
        except (TypeError, ValueError):
            g_int = -1
        if q["domain"] == "en":
            if g_int == q["ans"]:
                en_score += 1
        else:
            if q["id"] != "q10" and g_int == q["ans"]:
                ai_score += 1
            elif q["id"] in ("q7", "q8") and g_int >= 2:
                ai_score += 1

    if en_score <= 1:
        en_level = "A1 · Débutant"
    elif en_score == 2:
        en_level = "A2 · Élémentaire"
    elif en_score <= 4:
        en_level = "B1/B2 · Intermédiaire"
    else:
        en_level = "C1 · Avancé"

    ai_profile = "Avancé IA/Tech" if ai_score >= 4 else ("Intermédiaire Numérique" if ai_score >= 2 else "Initiation Bureautique & IA")
    goal_idx = answers.get("q10")
    try:
        g10 = int(goal_idx)
    except (TypeError, ValueError):
        g10 = 0
    prog_map = {
        0: f"Pôle 1 · Anglais Pratique & Immersion ({en_level})",
        1: f"Pôle 2 · IA Appliquée & Programme Python ({ai_profile})",
        2: "Pôle 3 · Audit & Automatisation Processus PME",
        3: "Pôle 1 · Préparation TOEFL/IELTS ou MSF Kid Program",
    }
    recommended = prog_map.get(g10, prog_map[0])

    rep_username = db.resolve_rep_username(raw_rep, ws_id) if raw_rep else ""
    synth_email = email if (email and "@" in email) else f"quiz.{secrets.token_hex(4)}@test.local"
    db.upsert_contacts(
        records=[{
            "email": synth_email,
            "full_name": name,
            "phone": phone,
            "status": "followup",
            "deal_value": 35000.0,
            "notes": f"Test 5 min : Anglais {en_score}/6 ({en_level}) · IA {ai_profile} → {recommended}",
        }],
        source_type="placement_quiz",
        source_name="Test Niveau Anglais & IA",
        extra_tag=f"Test Niveau, {en_level}",
        workspace_id=ws_id,
    )

    now = _now()
    cid = None
    with db.get_conn() as conn:
        c_row = conn.execute(
            "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
            (ws_id, synth_email),
        ).fetchone()
        cid = int(c_row["id"]) if c_row else wa_client.find_contact_id_by_phone(conn, phone, workspace_id=ws_id)
        if cid:
            if rep_username:
                conn.execute(
                    "UPDATE contacts SET lead_score = MAX(COALESCE(lead_score, 0), 94), assigned_to = COALESCE(NULLIF(TRIM(assigned_to), ''), ?), updated_at = ? WHERE id = ?",
                    (rep_username, now, cid),
                )
            else:
                conn.execute("UPDATE contacts SET lead_score = MAX(COALESCE(lead_score, 0), 94), updated_at = ? WHERE id = ?", (now, cid))
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                (cid, f"🧠 Test de Niveau complété : Anglais {en_level} ({en_score}/6) · {recommended}", now),
            )
        cur = conn.execute(
            """
            INSERT INTO placement_tests (
                workspace_id, full_name, phone, email, english_score, english_level,
                ai_score, ai_profile, recommended_program, rep_username, contact_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ws_id, name, phone, email, en_score, en_level, ai_score, ai_profile, recommended, rep_username, cid, now),
        )
        tid = cur.lastrowid

    try:
        if wa_client.is_bridge_alive(ws_id):
            st = wa_client.bridge_get("/status", timeout=2.0, workspace_id=ws_id)
            if st.get("state") == "connected":
                ws_name_gp = (db.get_workspace(ws_id).get("name") or ("MSF GROUP" if ws_id == 1 else "Notre équipe")).strip()
                foot_gp = "\n\n📍 Passez à notre Masterclass Samedi 8h30 à Avédji Limousine (Wi-Fi offert) pour démarrer !" if ws_id == 1 else f"\n\nMerci pour votre participation — {ws_name_gp}"
                msg = (
                    f"🧠 *VOTRE BILAN DE NIVEAU — {ws_name_gp}*\n"
                    f"Bravo {name.split(' ')[0]} !\n"
                    f"• Niveau d'Anglais : *{en_level}* ({en_score}/6)\n"
                    f"• Profil IA & Numérique : *{ai_profile}*\n"
                    f"• Parcours recommandé : *{recommended}*{foot_gp}"
                )
                wa_client.bridge_post("/send", {"phone": phone, "text": msg}, timeout=10.0, workspace_id=ws_id)
    except Exception:
        pass

    return {
        "ok": True,
        "id": tid,
        "english_score": en_score,
        "english_level": en_level,
        "ai_score": ai_score,
        "ai_profile": ai_profile,
        "recommended_program": recommended,
        "contact_id": cid,
    }


def list_placement_tests(workspace_id: int = 1) -> List[Dict[str, Any]]:
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM placement_tests WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 100",
            (int(workspace_id or 1),),
        ).fetchall()
    return [dict(r) for r in rows]


def issue_certificate(workspace_id: int, data: Dict[str, Any], public_base_url: str = "") -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    student_name = (data.get("student_name") or "").strip()[:120]
    phone = wa_client.format_plus_phone(data.get("student_phone") or "") if (data.get("student_phone") or "").strip() else ""
    email = (data.get("student_email") or "").strip().lower()[:160]
    program = (data.get("program_title") or "").strip()[:180]
    ws_name_cert = (db.get_workspace(ws_id).get("name") or ("MSF GROUP" if ws_id == 1 else "Programme Certifiant")).strip()
    pole = (data.get("pole_label") or ("MSF GROUP · Langues, IA & Automatisation" if ws_id == 1 else f"{ws_name_cert} · Programme Certifiant")).strip()[:120]
    grade = (data.get("grade") or "Validé avec Mention").strip()[:80]
    issued_date = (data.get("issued_date") or datetime.now().strftime("%d/%m/%Y")).strip()[:20]
    if not student_name or not program:
        return {"ok": False, "error": "Nom de l'apprenant et intitulé du programme requis."}

    cert_code = f"MSF-CERT-{datetime.now().strftime('%y%m')}-{secrets.token_hex(3).upper()}"
    now = _now()
    with db.get_conn() as conn:
        cid = None
        if phone:
            cid = wa_client.find_contact_id_by_phone(conn, phone, workspace_id=ws_id)
        if not cid and email:
            c = conn.execute(
                "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
                (ws_id, email),
            ).fetchone()
            cid = int(c["id"]) if c else None
        conn.execute(
            """
            INSERT INTO certificates (
                cert_code, workspace_id, student_name, student_phone, student_email,
                program_title, pole_label, grade, issued_date, contact_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (cert_code, ws_id, student_name, phone, email, program, pole, grade, issued_date, cid, now),
        )
        if cid:
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                (cid, f"🎓 Certificat officiel délivré ({cert_code}) : {program} ({grade})", now),
            )
        row = dict(conn.execute("SELECT * FROM certificates WHERE cert_code = ?", (cert_code,)).fetchone())

    ws = db.get_workspace(ws_id)
    base = (public_base_url or ws.get("public_base_url") or "").strip().rstrip("/")
    cert_url = f"{base}/certificat/{cert_code}" if base.startswith("http") else f"/certificat/{cert_code}"
    verify_url = f"{base}/verifier/{cert_code}" if base.startswith("http") else f"/verifier/{cert_code}"
    row["cert_url"] = cert_url
    row["verify_url"] = verify_url

    if phone:
        try:
            if wa_client.is_bridge_alive(ws_id):
                st = wa_client.bridge_get("/status", timeout=2.0, workspace_id=ws_id)
                if st.get("state") == "connected":
                    wa_client.bridge_post(
                        "/send",
                        {
                            "phone": phone,
                            "text": (
                                f"🎓 *FÉLICITATIONS {student_name.upper()} !*\n"
                                f"Votre Attestation Officielle *{ws.get('name') or 'MSF GROUP'}* est disponible :\n"
                                f"• Programme : *{program}*\n"
                                f"• N° Certificat : *{cert_code}*\n"
                                f"• Télécharger / Imprimer : {cert_url}\n"
                                f"• Vérification publique QR : {verify_url}"
                            ),
                        },
                        timeout=10.0,
                        workspace_id=ws_id,
                    )
        except Exception:
            pass

    if email and "@" in email:
        try:
            campaigns.send_direct_email(
                to_email=email,
                subject=f"Votre Certificat Officiel ({cert_code}) — {program}",
                body=(
                    f"<p>Félicitations <strong>{html_lib.escape(student_name)}</strong> !</p>"
                    f"<p>Votre attestation officielle pour <strong>{html_lib.escape(program)}</strong> ({html_lib.escape(grade)}) est prête.</p>"
                    f"<p>📥 <a href=\"{cert_url}\">Afficher &amp; Imprimer votre Certificat PDF</a><br/>"
                    f"🔐 Vérification authentique : <a href=\"{verify_url}\">{verify_url}</a></p>"
                ),
                to_name=student_name,
                workspace_id=ws_id,
                contact_id=cid,
            )
        except Exception:
            pass

    return {"ok": True, "certificate": row}


def list_certificates(workspace_id: int = 1, public_base_url: str = "") -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ws = db.get_workspace(ws_id)
    base = (public_base_url or ws.get("public_base_url") or "").strip().rstrip("/")
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM certificates WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 120",
            (ws_id,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["cert_url"] = f"{base}/certificat/{d['cert_code']}" if base.startswith("http") else f"/certificat/{d['cert_code']}"
        d["verify_url"] = f"{base}/verifier/{d['cert_code']}" if base.startswith("http") else f"/verifier/{d['cert_code']}"
        out.append(d)
    return out


def get_certificate_by_code(cert_code: str) -> Optional[Dict[str, Any]]:
    code = (cert_code or "").strip().upper()
    if not code:
        return None
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM certificates WHERE UPPER(cert_code) = ?", (code,)).fetchone()
    return dict(row) if row else None


# ==================== PACK C: B2B (10 ECOLES / 20 PME / ASSOS) & AUTOPILOT ====================


def list_partners(workspace_id: int = 1, partner_type: str = "") -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    clauses = ["COALESCE(workspace_id, 1) = ?"]
    params: List[Any] = [ws_id]
    if partner_type:
        clauses.append("partner_type = ?")
        params.append(partner_type.strip())
    where = " AND ".join(clauses)
    with db.get_conn() as conn:
        items = [
            dict(r)
            for r in conn.execute(f"SELECT * FROM b2b_partners WHERE {where} ORDER BY id DESC LIMIT 200", tuple(params)).fetchall()
        ]
        all_rows = [
            dict(r)
            for r in conn.execute("SELECT partner_type, stage, leads_collected FROM b2b_partners WHERE COALESCE(workspace_id, 1) = ?", (ws_id,)).fetchall()
        ]
    ecoles = sum(1 for r in all_rows if r["partner_type"] == "ecole")
    pme = sum(1 for r in all_rows if r["partner_type"] in ("pme", "microfinance"))
    assos = sum(1 for r in all_rows if r["partner_type"] == "association")
    signed = sum(1 for r in all_rows if r["stage"] in ("signe", "actif"))
    total_leads = sum(int(r.get("leads_collected") or 0) for r in all_rows)
    return {
        "items": items,
        "summary": {
            "ecoles": ecoles,
            "ecoles_target": 10,
            "pme": pme,
            "pme_target": 20,
            "assos": assos,
            "assos_target": 15,
            "signed": signed,
            "leads_collected": total_leads,
        },
    }


def create_partner(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    org_name = (data.get("org_name") or "").strip()[:160]
    if not org_name:
        return {"ok": False, "error": "Nom de l'école, PME ou association requis."}
    ptype = (data.get("partner_type") or "ecole").strip().lower()
    if ptype not in ("ecole", "pme", "microfinance", "association"):
        ptype = "ecole"
    stage = (data.get("stage") or "prospect").strip().lower()
    if stage not in ("prospect", "rdv_fixe", "atelier_audit", "signe", "actif"):
        stage = "prospect"
    phone = wa_client.format_plus_phone(data.get("phone") or "") if (data.get("phone") or "").strip() else ""
    now = _now()
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO b2b_partners (
                workspace_id, partner_type, org_name, contact_name, phone, email, city,
                stage, next_action_date, leads_collected, estimated_value, assigned_to,
                notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ws_id, ptype, org_name, (data.get("contact_name") or "").strip()[:120],
                phone, (data.get("email") or "").strip().lower()[:160],
                (data.get("city") or "Lomé").strip()[:80], stage,
                (data.get("next_action_date") or "").strip()[:20],
                int(data.get("leads_collected") or 0),
                float(data.get("estimated_value") or 0),
                (data.get("assigned_to") or "").strip()[:60],
                (data.get("notes") or "").strip()[:500], now, now,
            ),
        )
        row = dict(conn.execute("SELECT * FROM b2b_partners WHERE id = ?", (cur.lastrowid,)).fetchone())
    return {"ok": True, "item": row}


def update_partner(pid: int, data: Dict[str, Any]) -> Dict[str, Any]:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM b2b_partners WHERE id = ?", (int(pid),)).fetchone()
        if not row:
            return {"ok": False, "error": "Partenaire introuvable."}
        cur = dict(row)
        conn.execute(
            """
            UPDATE b2b_partners SET
                stage = ?, leads_collected = ?, estimated_value = ?,
                next_action_date = ?, notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                (data.get("stage") or cur["stage"]).strip(),
                int(data.get("leads_collected") if "leads_collected" in data else cur["leads_collected"]),
                float(data.get("estimated_value") if "estimated_value" in data else cur["estimated_value"]),
                (data.get("next_action_date") if "next_action_date" in data else cur["next_action_date"]).strip(),
                (data.get("notes") if "notes" in data else cur["notes"]).strip(),
                _now(),
                int(pid),
            ),
        )
        updated = dict(conn.execute("SELECT * FROM b2b_partners WHERE id = ?", (int(pid),)).fetchone())
    return {"ok": True, "item": updated}


def delete_partner(pid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        conn.execute("DELETE FROM b2b_partners WHERE id = ?", (int(pid),))
    return {"ok": True}


def get_autopilot_settings(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    raw = db.get_app_setting(f"scorpion_autopilot_ws_{ws_id}", "{}")
    try:
        cfg = json.loads(raw) if raw else {}
    except Exception:
        cfg = {}
    import executive_brief
    return {
        "auto_137": bool(cfg.get("auto_137", False)),
        "auto_sat_remind": bool(cfg.get("auto_sat_remind", False)),
        "auto_weekly_brief": bool(cfg.get("auto_weekly_brief", False)),
        "director_email": (cfg.get("director_email") or "").strip(),
        "director_wa": executive_brief.get_director_wa_phone(ws_id),
        "last_137_date": cfg.get("last_137_date") or "",
        "last_sat_remind_date": cfg.get("last_sat_remind_date") or "",
        "last_weekly_brief_week": cfg.get("last_weekly_brief_week") or "",
    }


def save_autopilot_settings(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    cur = get_autopilot_settings(ws_id)
    new_cfg = {
        "auto_137": bool(data.get("auto_137", cur["auto_137"])),
        "auto_sat_remind": bool(data.get("auto_sat_remind", cur["auto_sat_remind"])),
        "auto_weekly_brief": bool(data.get("auto_weekly_brief", cur["auto_weekly_brief"])),
        "director_email": (data.get("director_email") if "director_email" in data else cur["director_email"]).strip().lower(),
        "last_137_date": cur["last_137_date"],
        "last_sat_remind_date": cur["last_sat_remind_date"],
        "last_weekly_brief_week": cur["last_weekly_brief_week"],
    }
    db.set_app_setting(f"scorpion_autopilot_ws_{ws_id}", json.dumps(new_cfg))
    return get_autopilot_settings(ws_id)


def send_weekly_director_brief(workspace_id: int = 1) -> Dict[str, Any]:
    import catalog_hub
    import executive_brief

    ws_id = int(workspace_id or 1)
    ws = db.get_workspace(ws_id)
    cfg = get_autopilot_settings(ws_id)
    sc = catalog_hub.get_scorpion_dashboard(ws_id)
    k = sc.get("kpis") or {}
    lb = executive_brief.compute_sales_leaderboard(ws_id)
    b2b = list_partners(ws_id)["summary"]
    cur = ws.get("currency") or "FCFA"
    week_ago = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")

    with db.get_conn() as conn:
        week_rev = float(
            conn.execute(
                "SELECT COALESCE(SUM(amount_paid), 0) FROM student_payments WHERE COALESCE(workspace_id, 1) = ? AND paid_at >= ?",
                (ws_id, week_ago),
            ).fetchone()[0] or 0
        )

    top_reps = [r for r in (lb.get("leaderboard") or []) if r["username"] != "Non assigné"][:3]
    top_lines = "\n".join(
        f"  {i + 1}. {r['display_name']} : {int(round(r.get('revenue_collected') or 0)):,} {cur} ({r.get('leads_assigned', 0)} leads)".replace(",", " ")
        for i, r in enumerate(top_reps)
    ) or "  Aucune attribution cette semaine"

    msg = (
        f"🦁 *BRIEFING HEBDO LUNDI — {ws.get('name') or 'MSF GROUP'}*\n\n"
        f"💰 *CA Encaissé (7j) :* {int(round(week_rev)):,} {cur}\n".replace(",", " ")
        + f"👥 *Leads (7j) :* {k.get('leads_week', 0)} (Cible : 80–120)\n"
        f"⚡ *Relances 1-3-7 (7j) :* {k.get('relances_week', 0)}\n"
        f"🎫 *Bons Check-In Centre :* {k.get('vouchers_checked', 0)}\n"
        f"🏢 *B2B Actifs/Signés :* {b2b['signed']} ({b2b['ecoles']}/10 Écoles · {b2b['pme']}/20 PME)\n\n"
        f"🏆 *Top 3 Équipe :*\n{top_lines}"
    )

    wa_ok = False
    email_ok = False
    wa_phone = cfg.get("director_wa") or ""
    if wa_phone:
        res_wa = wa_client.bridge_post("/send", {"phone": wa_phone, "text": msg}, timeout=12.0, workspace_id=ws_id)
        wa_ok = bool(res_wa.get("ok"))

    dir_email = cfg.get("director_email") or ""
    if dir_email and "@" in dir_email:
        html_body = "<pre style='font-family:Inter,sans-serif;white-space:pre-wrap;font-size:14px;'>" + html_lib.escape(msg) + "</pre>"
        res_em = campaigns.send_direct_email(
            to_email=dir_email,
            subject=f"Briefing Hebdomadaire Scorpion — {ws.get('name') or 'MSF GROUP'}",
            body=html_body,
            to_name=f"Direction {ws.get('name') or 'Direction'}",
            workspace_id=ws_id,
        )
        email_ok = bool(res_em.get("ok"))

    if not wa_ok and not email_ok:
        return {"ok": False, "error": "Configurez le WhatsApp du Directeur ou son Email (et un SMTP actif) pour envoyer le briefing."}
    return {"ok": True, "whatsapp_sent": wa_ok, "email_sent": email_ok}


def run_scheduled_autopilot_tick(workspace_id: int = 1) -> None:
    """Safe idempotent scheduler hook for daily 1-3-7, Friday Masterclass reminder & Monday 8am brief."""
    import catalog_hub

    ws_id = int(workspace_id or 1)
    cfg = get_autopilot_settings(ws_id)
    if not (cfg["auto_137"] or cfg["auto_sat_remind"] or cfg["auto_weekly_brief"]):
        return
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    week_key = now.strftime("%Y-W%W")
    raw = db.get_app_setting(f"scorpion_autopilot_ws_{ws_id}", "{}")
    try:
        stored = json.loads(raw) if raw else {}
    except Exception:
        stored = {}

    changed = False
    if cfg["auto_137"] and stored.get("last_137_date") != today and now.hour >= 9:
        try:
            catalog_hub.send_scorpion_followup_batch(workspace_id=ws_id, channel="whatsapp", max_count=10)
            stored["last_137_date"] = today
            changed = True
        except Exception:
            pass

    # Friday afternoon reminder for Saturday 8h30 Masterclass
    if cfg["auto_sat_remind"] and now.weekday() == 4 and now.hour >= 16 and stored.get("last_sat_remind_date") != today:
        try:
            with db.get_conn() as conn:
                rows = conn.execute(
                    "SELECT id, full_name, phone FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND status IN ('followup', 'contacted') AND phone != '' ORDER BY lead_score DESC LIMIT 15",
                    (ws_id,),
                ).fetchall()
            ws_name_tick = (db.get_workspace(ws_id).get("name") or ("MSF GROUP" if ws_id == 1 else "Notre équipe")).strip()
            for r in rows:
                first = (r["full_name"] or "").split(" ")[0] or "bonjour"
                rem_txt = (
                    f"Bonjour {first} 👋 Rappel : la *Masterclass Anglais & IA* de MSF GROUP démarre demain *Samedi à 8h30* à Avédji Limousine (100m Léo 2000, Wi-Fi + Pass Data offerts sur place). À demain !"
                    if ws_id == 1
                    else f"Bonjour {first} 👋 Rappel amical de *{ws_name_tick}* concernant votre rendez-vous / session de demain. À très bientôt !"
                )
                wa_client.bridge_post(
                    "/send",
                    {"phone": r["phone"], "text": rem_txt},
                    timeout=8.0,
                    workspace_id=ws_id,
                )
            stored["last_sat_remind_date"] = today
            changed = True
        except Exception:
            pass

    if cfg["auto_weekly_brief"] and now.weekday() == 0 and now.hour >= 8 and stored.get("last_weekly_brief_week") != week_key:
        try:
            res = send_weekly_director_brief(ws_id)
            if res.get("ok"):
                stored["last_weekly_brief_week"] = week_key
                changed = True
        except Exception:
            pass

    if changed:
        db.set_app_setting(f"scorpion_autopilot_ws_{ws_id}", json.dumps(stored))
