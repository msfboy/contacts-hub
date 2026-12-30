"""MSF GROUP — Campus Business Ambassadors (CBA 500) Network Engine."""

import hashlib
import hmac
import io
import json
import re
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

import campaigns
import db
import payments_hub
import wa_client


DEFAULT_CBA_SETTINGS: Dict[str, Any] = {
    "commission_courte": 1000.0,
    "commission_standard": 2000.0,
    "commission_ia": 3000.0,
    "commission_entreprise": 5000.0,
    "eval_pass_threshold": 70,
    "target_ambassadors": 500,
    "official_whatsapp": "+228 78 26 10 96",
    "official_email": "msfenglishlearningacademy@gmail.com",
    "official_address": "Avédji Limousine · Carrefour Adroukpapé (Face Monsieur Thé), Lomé",
}

CBA_ZONES = [
    "Avédji / Adidogomé",
    "Campus UL / Tokoin",
    "Agoè / Cacavéli",
    "Hédzranawoé / Aéroport",
    "Bè / Kodjoviakopé / Centre-ville",
    "Kégué / Baguida",
    "Zanguéra / Sagbado",
    "En ligne / International",
]

TRAINING_MODULES = [
    {"session": "Jour 1 — Matin", "title": "Présentation MSF GROUP, mission, 4 pôles & tarifs officiels"},
    {"session": "Jour 1 — Après-midi", "title": "Comprendre les besoins, communication, prospection & posture pro"},
    {"session": "Jour 2 — Matin", "title": "Présentation d'une offre, traitement des objections & vente éthique"},
    {"session": "Jour 2 — Après-midi", "title": "WhatsApp Business, saisie prospects (/cba/prospect) & confidentialité"},
]

SCRIPTS_BANK = {
    "etudiants": (
        "Bonjour ! Connais-tu MSF GROUP ? C'est un centre de formation nouvelle génération qui accompagne "
        "les étudiants, professionnels et entrepreneurs dans le développement de compétences utiles "
        "(Anglais Pratique, Informatique, IA Appliquée, Automatisation) en présentiel à Avédji Limousine et en ligne. "
        "Quel domaine aimerais-tu développer en priorité ? Je peux t'envoyer le programme officiel si tu le souhaites."
    ),
    "entreprises": (
        "Bonjour Madame/Monsieur, je représente le programme Campus Business Ambassadors de MSF GROUP. "
        "Nous proposons des formations en anglais professionnel, informatique, intelligence artificielle et automatisation "
        "pour PME/PMI. Accepteriez-vous de recevoir notre catalogue et un diagnostic gratuit pour vos équipes ?"
    ),
    "obj_prix": (
        "Je comprends votre préoccupation. Nous proposons plusieurs programmes et tarifs (dès 10 000 F / 25 000 F "
        "pour les Bootcamps et 30 000 F pour l'Anglais Pratique avec inscription à 5 000 F). "
        "Le service des inscriptions pourra vous présenter l'option la plus adaptée à votre budget."
    ),
    "obj_reflexion": (
        "Bien sûr, prenez le temps nécessaire. Si vous le souhaitez, je peux vous transmettre le programme détaillé "
        "ou notre lien d'inscription officiel pour que vous puissiez l'examiner tranquillement."
    ),
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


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


def _norm_phone(phone: str) -> str:
    digits = re.sub(r"\D+", "", str(phone or ""))
    if not digits:
        return ""
    if len(digits) == 8:
        return "228" + digits
    return digits[-11:]


def get_cba_settings(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    raw = db.get_app_setting(f"cba_settings_ws_{ws_id}", "")
    if ws_id == 1:
        cfg = dict(DEFAULT_CBA_SETTINGS)
        cfg["flyer_url"] = "/static/flyers/cba-ambassadors.jpg"
        cfg["is_owner_ws"] = True
    else:
        ws = db.get_workspace(ws_id)
        cfg = {
            "commission_courte": 1000.0,
            "commission_standard": 2000.0,
            "commission_ia": 3000.0,
            "commission_entreprise": 5000.0,
            "eval_pass_threshold": 70,
            "target_ambassadors": 100,
            "official_whatsapp": "",
            "official_email": "",
            "official_address": ws.get("name") or "",
            "flyer_url": ws.get("logo_url") or "",
            "is_owner_ws": False,
        }
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                for k, v in loaded.items():
                    if k in cfg and v is not None:
                        cfg[k] = v
        except Exception:
            pass
    return cfg


def save_cba_settings(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    cur = get_cba_settings(ws_id)
    for num_key in ("commission_courte", "commission_standard", "commission_ia", "commission_entreprise"):
        if num_key in data:
            cur[num_key] = max(0.0, _safe_float(data.get(num_key), cur[num_key]))
    if "eval_pass_threshold" in data:
        cur["eval_pass_threshold"] = max(1, min(100, _safe_int(data.get("eval_pass_threshold"), 70)))
    if "target_ambassadors" in data:
        cur["target_ambassadors"] = max(10, _safe_int(data.get("target_ambassadors"), 500))
    for txt_key in ("official_whatsapp", "official_email", "official_address"):
        if txt_key in data and data.get(txt_key) is not None:
            cur[txt_key] = str(data.get(txt_key)).strip()
    db.set_app_setting(f"cba_settings_ws_{ws_id}", json.dumps(cur, ensure_ascii=False))
    return cur


def make_cba_token(cba_code: str, workspace_id: int = 1) -> str:
    secret = db.get_or_create_local_secret("cba_portal_secret")
    code = (cba_code or "").strip().upper()
    msg = f"{int(workspace_id or 1)}:{code}"
    sig = hmac.new(secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()[:18]
    return f"{int(workspace_id or 1)}-{code}-{sig}"


def verify_cba_token(token: str) -> Optional[Tuple[int, str]]:
    parts = (token or "").strip().split("-")
    # Expected format: "<ws>-CBA-<num>-<sig>" (4 parts) or "<ws>-<code_no_dash>-<sig>"
    if len(parts) < 3:
        return None
    try:
        ws_id = int(parts[0])
    except ValueError:
        return None
    sig = parts[-1]
    code = "-".join(parts[1:-1]).strip().upper()
    expected = make_cba_token(code, ws_id).split("-")[-1]
    if not hmac.compare_digest(sig, expected):
        return None
    return ws_id, code


def build_cba_links(cba_code: str, base_url: str = "", token: str = "", workspace_id: int = 1) -> Dict[str, str]:
    base = (base_url or "").strip().rstrip("/")
    tok = token or make_cba_token(cba_code, workspace_id)
    code = (cba_code or "").strip().upper()
    return {
        "portal": f"{base}/cba/espace/{tok}",
        "charter": f"{base}/cba/charte/{tok}",
        "prospect_form": f"{base}/cba/prospect?code={code}",
        "catalog": f"{base}/catalogue?rep={code}",
        "bootcamp": f"{base}/event/bootcamp-ia-anglais?rep={code}",
        "anglais": f"{base}/f/msf-rentree-dec-2026?rep={code}",
        "booking": f"{base}/rdv?rep={code}",
    }


def _next_code(conn: Any, table: str, col: str, prefix: str) -> str:
    rows = conn.execute(f"SELECT {col} FROM {table} ORDER BY id DESC LIMIT 50").fetchall()
    max_num = 0
    for r in rows:
        m = re.search(r"(\d+)$", str(r[col] or ""))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"{prefix}{max_num + 1:04d}"


def _auto_score_application(data: Dict[str, Any]) -> int:
    score = 40
    if (data.get("email") or "").strip():
        score += 10
    if len((data.get("motivation") or "").strip()) >= 25:
        score += 20
    elif (data.get("motivation") or "").strip():
        score += 10
    if (data.get("sales_experience") or "").strip():
        score += 15
    if (data.get("skills") or "").strip():
        score += 10
    if (data.get("availability") or "").strip():
        score += 5
    return min(100, score)


def _auto_assign_leader(conn: Any, ws_id: int, zone: str) -> Tuple[str, str]:
    """Find least-loaded active chef_equipe in matching zone, plus zone coordinator."""
    z_low = (zone or "").strip().lower()
    coord_row = conn.execute(
        """
        SELECT cba_code FROM cba_ambassadors
        WHERE COALESCE(workspace_id, 1) = ? AND role = 'coordinateur' AND account_status = 'actif'
        ORDER BY (CASE WHEN LOWER(zone) = ? THEN 0 ELSE 1 END), id ASC LIMIT 1
        """,
        (ws_id, z_low),
    ).fetchone()
    coord_code = coord_row["cba_code"] if coord_row else "DIRECTION"

    leader_row = conn.execute(
        """
        SELECT l.cba_code, COUNT(m.id) AS team_size
        FROM cba_ambassadors l
        LEFT JOIN cba_ambassadors m ON m.team_leader_code = l.cba_code AND COALESCE(m.workspace_id, 1) = ?
        WHERE COALESCE(l.workspace_id, 1) = ? AND l.role = 'chef_equipe' AND l.account_status = 'actif'
        GROUP BY l.cba_code
        ORDER BY (CASE WHEN LOWER(l.zone) = ? THEN 0 ELSE 1 END), team_size ASC, l.id ASC
        LIMIT 1
        """,
        (ws_id, ws_id, z_low),
    ).fetchone()
    leader_code = leader_row["cba_code"] if leader_row else coord_code
    return leader_code, coord_code


def _sync_ambassador_to_crm(
    conn: Any,
    ws_id: int,
    full_name: str,
    phone: str,
    email: str,
    zone: str,
    school_or_job: str,
    cba_code: str,
) -> Optional[int]:
    now = _now()
    clean_em = (email or "").strip().lower()
    p_norm = _norm_phone(phone)
    if not clean_em:
        clean_em = f"cba.{cba_code.lower()}@cba.msf.local"

    existing = conn.execute(
        "SELECT id, tags FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND (LOWER(email) = ? OR (phone != '' AND REPLACE(REPLACE(phone, ' ', ''), '+', '') LIKE ?)) LIMIT 1",
        (ws_id, clean_em, f"%{p_norm[-8:]}" if len(p_norm) >= 8 else p_norm or "__NONE__"),
    ).fetchone()

    parts = full_name.strip().split(" ", 1)
    first = parts[0]
    last = parts[1] if len(parts) > 1 else ""
    new_tags = f"CBA, Ambassadeur, {zone}".strip(", ")

    if existing:
        cid = int(existing["id"])
        old_tags = existing["tags"] or ""
        merged_tags = ", ".join(dict.fromkeys([t.strip() for t in (old_tags + "," + new_tags).split(",") if t.strip()]))
        conn.execute(
            """
            UPDATE contacts
            SET tags = ?, referral_code = COALESCE(NULLIF(referral_code, ''), ?),
                company = COALESCE(NULLIF(company, ''), ?), status = 'contacted', updated_at = ?
            WHERE id = ?
            """,
            (merged_tags, cba_code, school_or_job, now, cid),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO contacts
            (email, first_name, last_name, full_name, phone, company, country, tags, source_type, status, lead_score, referral_code, workspace_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'Togo', ?, 'cba', 'contacted', 75, ?, ?, ?, ?)
            """,
            (clean_em, first, last, full_name, phone, school_or_job, new_tags, cba_code, ws_id, now, now),
        )
        cid = int(cur.lastrowid)

    conn.execute(
        "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
        (cid, f"🌐 Adhésion Programme CBA 500 enregistrée ({cba_code} · Zone {zone}).", now),
    )
    return cid


def apply_ambassador(data: Dict[str, Any], workspace_id: int = 1, public_base_url: str = "") -> Dict[str, Any]:
    """Register a new Campus Business Ambassador automatically: code, team assignment, CRM sync, links, welcome kit."""
    ws_id = int(workspace_id or 1)
    full_name = (data.get("full_name") or "").strip()
    phone = (data.get("phone") or "").strip()
    email = (data.get("email") or "").strip()
    zone = (data.get("zone") or "").strip() or "Avédji / Adidogomé"
    school_or_job = (data.get("school_or_job") or "").strip()
    charter_ok = bool(data.get("charter_accepted"))

    if not full_name or not phone or not school_or_job:
        return {"ok": False, "error": "Nom complet, WhatsApp et établissement/activité sont obligatoires."}
    p_norm = _norm_phone(phone)
    if len(p_norm) < 8:
        return {"ok": False, "error": "Numéro WhatsApp invalide."}
    if not charter_ok:
        return {"ok": False, "error": "Vous devez accepter la Charte d'Engagement CBA avant de valider."}

    is_adult = 1 if data.get("is_adult", True) in (True, 1, "1", "true", "yes", "on") else 0
    parental_consent = 1 if data.get("parental_consent") in (True, 1, "1", "true", "yes", "on") else 0
    account_status = "attente_autorisation" if (is_adult == 0 and parental_consent == 0) else "actif"

    now = _now()
    signature = (data.get("charter_signature") or full_name).strip()

    with db.get_conn() as conn:
        dup = conn.execute(
            "SELECT * FROM cba_ambassadors WHERE COALESCE(workspace_id, 1) = ? AND phone_norm = ? LIMIT 1",
            (ws_id, p_norm),
        ).fetchone()
        if dup:
            amb = dict(dup)
            tok = make_cba_token(amb["cba_code"], ws_id)
            links = build_cba_links(amb["cba_code"], public_base_url, tok, ws_id)
            return {
                "ok": True,
                "already_registered": True,
                "ambassador": amb,
                "token": tok,
                "links": links,
                "welcome_wa_sent": False,
                "welcome_email_sent": False,
                "message": f"Vous êtes déjà inscrit(e) au réseau CBA avec le code {amb['cba_code']}.",
            }

        cba_code = _next_code(conn, "cba_ambassadors", "cba_code", "CBA-")
        leader_code, coord_code = _auto_assign_leader(conn, ws_id, zone)
        app_score = _auto_score_application(data)
        cid = _sync_ambassador_to_crm(conn, ws_id, full_name, phone, email, zone, school_or_job, cba_code)

        cur = conn.execute(
            """
            INSERT INTO cba_ambassadors (
                workspace_id, cba_code, full_name, phone, phone_norm, email, zone,
                school_or_job, education_level, sales_experience, skills, availability, motivation,
                is_adult, parental_consent, charter_accepted, charter_signature, charter_signed_at,
                role, team_leader_code, coordinator_code, application_score,
                training_status, account_status, contact_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 'ambassadeur', ?, ?, ?, 'a_former', ?, ?, ?, ?)
            """,
            (
                ws_id,
                cba_code,
                full_name,
                phone,
                p_norm,
                email,
                zone,
                school_or_job,
                (data.get("education_level") or "").strip(),
                (data.get("sales_experience") or "").strip(),
                (data.get("skills") or "").strip(),
                (data.get("availability") or "").strip(),
                (data.get("motivation") or "").strip(),
                is_adult,
                parental_consent,
                signature,
                now,
                leader_code,
                coord_code,
                app_score,
                account_status,
                cid,
                now,
                now,
            ),
        )
        aid = int(cur.lastrowid)
        amb = dict(conn.execute("SELECT * FROM cba_ambassadors WHERE id = ?", (aid,)).fetchone())

    tok = make_cba_token(cba_code, ws_id)
    links = build_cba_links(cba_code, public_base_url, tok, ws_id)

    ws_name = (db.get_workspace(ws_id).get("name") or ("MSF GROUP" if ws_id == 1 else "Notre réseau")).strip()
    welcome_msg = (
        f"🎉 *Bienvenue dans le réseau {ws_name} — Ambassadeurs (CBA) !*\n\n"
        f"Bonjour *{full_name}*,\n"
        f"Votre candidature est enregistrée automatiquement :\n"
        f"🪪 *Votre Code Officiel :* `{cba_code}`\n"
        f"📍 *Zone :* {zone} (Équipe : {leader_code})\n"
        f"📊 *Statut :* {'En attente autorisation parentale' if account_status == 'attente_autorisation' else 'Actif — Formation initiale 2 jours à valider'}\n\n"
        f"🔗 *Votre Espace Personnel Ambassadeur :* {links['portal']}\n"
        f"📝 *Déclarer un prospect :* {links['prospect_form']}\n"
        f"📜 *Votre Charte signée :* {links['charter']}\n\n"
        f"💡 Ne encaissez jamais les frais sur votre compte personnel : utilisez toujours vos liens officiels !"
    )

    wa_sent = False
    if wa_client.is_bridge_alive(ws_id):
        try:
            r_wa = wa_client.bridge_post("/send", {"phone": wa_client.format_plus_phone(phone), "text": welcome_msg}, workspace_id=ws_id)
            wa_sent = bool(r_wa.get("ok"))
        except Exception:
            pass

    em_sent = False
    if email and "@" in email:
        try:
            r_em = campaigns.send_direct_email(
                to_email=email,
                subject=f"Bienvenue CBA {ws_name} — Votre code officiel {cba_code}",
                body=welcome_msg,
                to_name=full_name,
                workspace_id=ws_id,
                contact_id=cid,
            )
            em_sent = bool(isinstance(r_em, dict) and r_em.get("ok"))
        except Exception:
            pass

    return {
        "ok": True,
        "already_registered": False,
        "ambassador": amb,
        "token": tok,
        "links": links,
        "welcome_wa_sent": wa_sent,
        "welcome_email_sent": em_sent,
    }


def register_cba_prospect(data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    """Register a prospect under an ambassador code with duplicate attribution conflict protection (Rule 9.2)."""
    ws_id = int(workspace_id or 1)
    amb_code = (data.get("ambassador_code") or "").strip().upper()
    full_name = (data.get("full_name") or "").strip()
    phone = (data.get("phone") or "").strip()
    email = (data.get("email") or "").strip()
    program = (data.get("desired_program") or "MSF English Academy").strip()
    tier = (data.get("program_tier") or "standard").strip().lower()
    if tier not in ("courte", "standard", "ia", "entreprise"):
        tier = "standard"
    consent = bool(data.get("consent_given", True))

    if not amb_code:
        return {"ok": False, "error": "Code ambassadeur requis."}
    if not full_name or not phone:
        return {"ok": False, "error": "Nom et téléphone du prospect requis."}
    p_norm = _norm_phone(phone)
    if len(p_norm) < 8:
        return {"ok": False, "error": "Téléphone prospect invalide."}
    if not consent:
        return {"ok": False, "error": "L'accord explicite du prospect est obligatoire (Charte CBA)."}

    now = _now()
    with db.get_conn() as conn:
        amb = conn.execute(
            "SELECT * FROM cba_ambassadors WHERE UPPER(cba_code) = ? AND COALESCE(workspace_id, 1) = ?",
            (amb_code, ws_id),
        ).fetchone()
        if not amb:
            return {"ok": False, "error": f"Code ambassadeur « {amb_code} » introuvable."}
        if amb["account_status"] != "actif":
            return {"ok": False, "error": f"Compte ambassadeur {amb_code} non actif ({amb['account_status']})."}

        existing_p = conn.execute(
            "SELECT * FROM cba_prospects WHERE COALESCE(workspace_id, 1) = ? AND phone_norm = ? ORDER BY id ASC LIMIT 1",
            (ws_id, p_norm),
        ).fetchone()
        if existing_p:
            if existing_p["ambassador_code"].upper() == amb_code:
                return {
                    "ok": True,
                    "already_exists": True,
                    "item": dict(existing_p),
                    "message": f"Prospect déjà suivi par vous sous le numéro {existing_p['prospect_code']}.",
                }
            # Rule 9.2 conflict: notify commercial direction on the existing record
            note_add = f"Doublon tenté par {amb_code} le {now[:10]}."
            conn.execute(
                "UPDATE cba_prospects SET conflict_flag = 1, conflict_note = ?, updated_at = ? WHERE id = ?",
                (note_add, now, existing_p["id"]),
            )
            return {
                "ok": False,
                "conflict": True,
                "error": f"Règle d'attribution : ce prospect ({existing_p['prospect_code']}) est déjà suivi par {existing_p['ambassador_code']}. Conflit signalé à la Direction Commerciale.",
            }

        p_code = _next_code(conn, "cba_prospects", "prospect_code", "P")
        clean_em = email.lower() if email else f"prospect.{p_code.lower()}@cba.msf.local"
        ex_c = conn.execute(
            "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND (LOWER(email) = ? OR (phone != '' AND REPLACE(REPLACE(phone,' ',''),'+','') LIKE ?)) LIMIT 1",
            (ws_id, clean_em, f"%{p_norm[-8:]}"),
        ).fetchone()
        if ex_c:
            cid = int(ex_c["id"])
        else:
            parts = full_name.split(" ", 1)
            cur_c = conn.execute(
                """
                INSERT INTO contacts
                (email, first_name, last_name, full_name, phone, tags, source_type, assigned_to, referred_by, status, lead_score, workspace_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'cba', ?, ?, 'new', 65, ?, ?, ?)
                """,
                (
                    clean_em,
                    parts[0],
                    parts[1] if len(parts) > 1 else "",
                    full_name,
                    phone,
                    f"CBA-Prospect, {program}",
                    amb_code,
                    amb_code,
                    ws_id,
                    now,
                    now,
                ),
            )
            cid = int(cur_c.lastrowid)

        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
            (cid, f"🌐 Prospect transmis par ambassadeur {amb_code} ({program}) [{p_code}]", now),
        )

        cur_p = conn.execute(
            """
            INSERT INTO cba_prospects (
                workspace_id, prospect_code, ambassador_code, full_name, phone, phone_norm, email,
                desired_program, program_tier, consent_given, status, next_action, contact_id, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'nouveau', ?, ?, ?, ?, ?)
            """,
            (
                ws_id,
                p_code,
                amb_code,
                full_name,
                phone,
                p_norm,
                email,
                program,
                tier,
                (data.get("next_action") or "Appeler pour qualification").strip(),
                cid,
                (data.get("notes") or "").strip(),
                now,
                now,
            ),
        )
        pid = int(cur_p.lastrowid)
        item = dict(conn.execute("SELECT * FROM cba_prospects WHERE id = ?", (pid,)).fetchone())
    return {"ok": True, "item": item}


def get_portal_data(token: str, public_base_url: str = "") -> Optional[Dict[str, Any]]:
    verified = verify_cba_token(token)
    if not verified:
        return None
    ws_id, cba_code = verified
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM cba_ambassadors WHERE UPPER(cba_code) = ? AND COALESCE(workspace_id, 1) = ?",
            (cba_code, ws_id),
        ).fetchone()
        if not row:
            return None
        amb = dict(row)
        prospects = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM cba_prospects WHERE UPPER(ambassador_code) = ? AND COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (cba_code, ws_id),
            ).fetchall()
        ]
        team_members = []
        if amb["role"] in ("chef_equipe", "coordinateur"):
            team_members = [
                dict(r)
                for r in conn.execute(
                    "SELECT cba_code, full_name, zone, training_status, account_status FROM cba_ambassadors WHERE team_leader_code = ? OR coordinator_code = ? ORDER BY id DESC LIMIT 50",
                    (cba_code, cba_code),
                ).fetchall()
            ]

    paid_cnt = sum(1 for p in prospects if p["payment_status"] == "confirme")
    rev_total = sum(float(p.get("sale_amount") or 0) for p in prospects if p["payment_status"] == "confirme")
    comm_due = sum(float(p.get("commission_amount") or 0) for p in prospects if p["commission_status"] == "due")
    comm_paid = sum(float(p.get("commission_amount") or 0) for p in prospects if p["commission_status"] == "payee")

    ws = db.get_workspace(ws_id)
    settings = get_cba_settings(ws_id)
    return {
        "workspace": ws,
        "currency": ws.get("currency") or "FCFA",
        "ambassador": amb,
        "token": token,
        "links": build_cba_links(cba_code, public_base_url, token, ws_id),
        "settings": settings,
        "catalog_commissions": build_catalog_commissions(ws_id, settings),
        "prospects": prospects,
        "team_members": team_members,
        "training_modules": TRAINING_MODULES,
        "scripts": SCRIPTS_BANK,
        "kpis": {
            "prospects_total": len(prospects),
            "paid_sales": paid_cnt,
            "revenue_attributed": round(rev_total, 0),
            "commissions_due": round(comm_due, 0),
            "commissions_paid": round(comm_paid, 0),
        },
    }


def classify_catalog_item_tier(item: Dict[str, Any]) -> Tuple[str, str]:
    """Map a catalog item to its CBA commission tier ('courte', 'standard', 'ia', 'entreprise')."""
    cat = (item.get("category") or "").strip().lower()
    title = (item.get("title") or "").strip().lower()
    price = float(item.get("price") or 0)
    if cat == "pole_3" or any(k in title for k in ("entreprise", "b2b", "startups", "pme")) or price >= 75000:
        return "entreprise", "Entreprise / PME B2B"
    if (cat == "pole_2" and not any(k in title for k in ("bureautique", "académique", "academique"))) or any(
        k in title for k in ("bootcamp ia", "python", "robotic", "business digital", "applications", "ia appliqu")
    ):
        return "ia", "Programme IA & Tech"
    if cat in ("book_ebook", "book_physical") or price <= 20000:
        return "courte", "Livre / Formation courte"
    return "standard", "Formation Standard"


def build_catalog_commissions(workspace_id: int = 1, settings: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Compute exact CBA commission payout for every active catalog item."""
    import catalog_hub

    ws_id = int(workspace_id or 1)
    cfg = settings or get_cba_settings(ws_id)
    ws = db.get_workspace(ws_id)
    currency = ws.get("currency") or "FCFA"
    items = catalog_hub.list_items(ws_id, active_only=True)
    out: List[Dict[str, Any]] = []
    for it in items:
        tier, tier_label = classify_catalog_item_tier(it)
        price = float(it.get("price") or 0)
        comm = round(float(cfg.get(f"commission_{tier}") or cfg.get("commission_standard") or 2000), 0)
        eff_pct = round((comm / price) * 100.0, 1) if price > 0 else 0.0
        out.append({
            "id": it["id"],
            "slug": it.get("slug") or "",
            "title": it.get("title") or "",
            "subtitle": it.get("subtitle") or "",
            "category": it.get("category") or "",
            "pole_label": it.get("pole_label") or "",
            "item_format": it.get("item_format") or "service",
            "price": price,
            "currency": it.get("currency") or currency,
            "tier": tier,
            "tier_label": tier_label,
            "commission_amount": comm,
            "effective_pct": eff_pct,
        })
    return out


def evaluate_ambassador(workspace_id: int, aid: int, scores: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    cfg = get_cba_settings(ws_id)
    thresh = int(cfg.get("eval_pass_threshold") or 70)

    k = max(0, min(25, _safe_int(scores.get("eval_knowledge"), 0)))
    c = max(0, min(25, _safe_int(scores.get("eval_communication"), 0)))
    s = max(0, min(25, _safe_int(scores.get("eval_simulation"), 0)))
    e = max(0, min(25, _safe_int(scores.get("eval_ethics"), 0)))
    total = k + c + s + e
    t_status = "valide" if total >= thresh else "rattrapage"
    now = _now()

    with db.get_conn() as conn:
        ex = conn.execute(
            "SELECT id FROM cba_ambassadors WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(aid), ws_id),
        ).fetchone()
        if not ex:
            return {"ok": False, "error": "Ambassadeur introuvable."}
        conn.execute(
            """
            UPDATE cba_ambassadors
            SET eval_knowledge = ?, eval_communication = ?, eval_simulation = ?, eval_ethics = ?,
                eval_total = ?, training_status = ?, updated_at = ?
            WHERE id = ?
            """,
            (k, c, s, e, total, t_status, now, int(aid)),
        )
        row = dict(conn.execute("SELECT * FROM cba_ambassadors WHERE id = ?", (int(aid),)).fetchone())
    return {"ok": True, "item": row, "threshold": thresh}


def update_ambassador(workspace_id: int, aid: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    now = _now()
    with db.get_conn() as conn:
        ex = conn.execute(
            "SELECT * FROM cba_ambassadors WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(aid), ws_id),
        ).fetchone()
        if not ex:
            return {"ok": False, "error": "Ambassadeur introuvable."}
        role = (data.get("role") or ex["role"]).strip().lower()
        if role not in ("ambassadeur", "chef_equipe", "coordinateur", "direction"):
            role = ex["role"]
        acc_st = (data.get("account_status") or ex["account_status"]).strip().lower()
        if acc_st not in ("actif", "attente_autorisation", "suspendu", "sorti"):
            acc_st = ex["account_status"]
        trn_st = (data.get("training_status") or ex["training_status"]).strip().lower()
        if trn_st not in ("a_former", "forme", "valide", "rattrapage"):
            trn_st = ex["training_status"]
        zone = (data.get("zone") or ex["zone"]).strip()
        leader = (data.get("team_leader_code") if data.get("team_leader_code") is not None else ex["team_leader_code"]).strip().upper()
        coord = (data.get("coordinator_code") if data.get("coordinator_code") is not None else ex["coordinator_code"]).strip().upper()
        notes = (data.get("notes") if data.get("notes") is not None else (ex["notes"] or "")).strip()

        conn.execute(
            """
            UPDATE cba_ambassadors
            SET role = ?, account_status = ?, training_status = ?, zone = ?, team_leader_code = ?, coordinator_code = ?, notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (role, acc_st, trn_st, zone, leader, coord, notes, now, int(aid)),
        )
        row = dict(conn.execute("SELECT * FROM cba_ambassadors WHERE id = ?", (int(aid),)).fetchone())
    return {"ok": True, "item": row}


def delete_ambassador(workspace_id: int, aid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM cba_ambassadors WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(aid), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


def validate_prospect_payment(workspace_id: int, pid: int, data: Dict[str, Any]) -> Dict[str, Any]:
    """Validate prospect enrollment payment, generate receipt in student_payments, and unlock commission (Rule 8.1)."""
    ws_id = int(workspace_id or 1)
    cfg = get_cba_settings(ws_id)
    now = _now()

    with db.get_conn() as conn:
        pr = conn.execute(
            "SELECT * FROM cba_prospects WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(pid), ws_id),
        ).fetchone()
        if not pr:
            return {"ok": False, "error": "Prospect introuvable."}

        tier = (data.get("program_tier") or pr["program_tier"] or "standard").strip().lower()
        if tier not in ("courte", "standard", "ia", "entreprise"):
            tier = "standard"
        sale_amt = max(0.0, _safe_float(data.get("sale_amount"), float(pr["sale_amount"] or 30000)))
        default_comm = float(cfg.get(f"commission_{tier}") or cfg.get("commission_standard") or 2000)
        comm_amt = max(0.0, _safe_float(data.get("commission_amount"), default_comm)) if data.get("commission_amount") is not None else default_comm

        conn.execute(
            """
            UPDATE cba_prospects
            SET program_tier = ?, sale_amount = ?, payment_status = 'confirme', status = 'paye',
                commission_amount = ?, commission_status = 'due', updated_at = ?
            WHERE id = ?
            """,
            (tier, sale_amt, comm_amt, now, int(pid)),
        )

        if pr["contact_id"]:
            conn.execute(
                "UPDATE contacts SET status = 'client', lead_score = 100, updated_at = ? WHERE id = ?",
                (now, pr["contact_id"]),
            )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'payment', ?, ?)",
                (pr["contact_id"], f"💰 Inscription CBA validée ({pr['desired_program']} · {int(sale_amt)} FCFA · Ambassadeur {pr['ambassador_code']})", now),
            )

        receipt_num = f"REC-CBA-{pr['prospect_code']}-{int(pid)}"
        conn.execute(
            """
            INSERT OR IGNORE INTO student_payments
            (receipt_num, contact_id, student_name, student_phone, student_email, course_name, total_fee, amount_paid, payment_method, notes, workspace_id, paid_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                receipt_num,
                pr["contact_id"],
                pr["full_name"],
                pr["phone"],
                pr["email"] or "",
                pr["desired_program"],
                sale_amt,
                sale_amt,
                (data.get("payment_method") or "TMoney").strip(),
                f"Apporteur CBA : {pr['ambassador_code']}",
                ws_id,
                now[:10],
                now,
            ),
        )
        updated = dict(conn.execute("SELECT * FROM cba_prospects WHERE id = ?", (int(pid),)).fetchone())
        amb_row = conn.execute(
            "SELECT phone, full_name FROM cba_ambassadors WHERE UPPER(cba_code) = ? AND COALESCE(workspace_id, 1) = ?",
            (pr["ambassador_code"].upper(), ws_id),
        ).fetchone()

    if amb_row and amb_row["phone"] and wa_client.is_bridge_alive(ws_id):
        try:
            wa_client.bridge_post(
                "/send",
                {
                    "phone": wa_client.format_plus_phone(amb_row["phone"]),
                    "text": (
                        f"🏆 Bravo {amb_row['full_name']} ({pr['ambassador_code']}) !\n"
                        f"L'inscription de votre prospect *{pr['full_name']}* ({pr['prospect_code']}) vient d'être confirmée ({int(sale_amt)} FCFA).\n"
                        f"💰 Commission validée : *{int(comm_amt)} FCFA* !"
                    ),
                },
                workspace_id=ws_id,
            )
        except Exception:
            pass

    return {"ok": True, "item": updated}


def mark_commission_paid(workspace_id: int, pid: int) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    now = _now()
    with db.get_conn() as conn:
        ex = conn.execute(
            "SELECT * FROM cba_prospects WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(pid), ws_id),
        ).fetchone()
        if not ex:
            return {"ok": False, "error": "Prospect introuvable."}
        if ex["payment_status"] != "confirme":
            return {"ok": False, "error": "Validez d'abord le paiement client avant de payer la commission."}
        conn.execute(
            "UPDATE cba_prospects SET commission_status = 'payee', status = 'cloture', updated_at = ? WHERE id = ?",
            (now, int(pid)),
        )
        row = dict(conn.execute("SELECT * FROM cba_prospects WHERE id = ?", (int(pid),)).fetchone())
    return {"ok": True, "item": row}


def update_prospect(workspace_id: int, pid: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    now = _now()
    with db.get_conn() as conn:
        ex = conn.execute(
            "SELECT * FROM cba_prospects WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(pid), ws_id),
        ).fetchone()
        if not ex:
            return {"ok": False, "error": "Prospect introuvable."}
        st = (data.get("status") or ex["status"]).strip().lower()
        if st not in ("nouveau", "contacte", "interesse", "inscription_en_cours", "paye", "cloture", "desabonne"):
            st = ex["status"]
        clear_conflict = bool(data.get("resolve_conflict"))
        conn.execute(
            """
            UPDATE cba_prospects
            SET status = ?, conflict_flag = ?, conflict_note = ?, next_action = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                st,
                0 if clear_conflict else ex["conflict_flag"],
                "" if clear_conflict else ex["conflict_note"],
                (data.get("next_action") if data.get("next_action") is not None else ex["next_action"]).strip(),
                now,
                int(pid),
            ),
        )
        row = dict(conn.execute("SELECT * FROM cba_prospects WHERE id = ?", (int(pid),)).fetchone())
    return {"ok": True, "item": row}


def get_cba_admin_overview(workspace_id: int = 1, public_base_url: str = "") -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    cfg = get_cba_settings(ws_id)
    base = (public_base_url or "").strip().rstrip("/")

    with db.get_conn() as conn:
        ambs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM cba_ambassadors WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
        prospects = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM cba_prospects WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]

    by_amb: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"prospects": 0, "paid": 0, "revenue": 0.0, "comm_due": 0.0, "comm_paid": 0.0})
    for p in prospects:
        ac = (p.get("ambassador_code") or "").upper()
        by_amb[ac]["prospects"] += 1
        if p.get("payment_status") == "confirme":
            by_amb[ac]["paid"] += 1
            by_amb[ac]["revenue"] += float(p.get("sale_amount") or 0)
        if p.get("commission_status") == "due":
            by_amb[ac]["comm_due"] += float(p.get("commission_amount") or 0)
        elif p.get("commission_status") == "payee":
            by_amb[ac]["comm_paid"] += float(p.get("commission_amount") or 0)

    enriched_ambs = []
    zone_agg: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"zone": "", "ambassadors": 0, "validated": 0, "prospects": 0, "paid_sales": 0, "revenue": 0.0, "commissions": 0.0})
    for a in ambs:
        ac = (a["cba_code"] or "").upper()
        st = by_amb[ac]
        tok = make_cba_token(ac, ws_id)
        a["links"] = build_cba_links(ac, base, tok, ws_id)
        a["prospects_count"] = st["prospects"]
        a["paid_sales"] = st["paid"]
        a["revenue_attributed"] = round(st["revenue"], 0)
        a["commissions_due"] = round(st["comm_due"], 0)
        a["commissions_paid"] = round(st["comm_paid"], 0)
        enriched_ambs.append(a)

        z = a.get("zone") or "Lomé"
        zone_agg[z]["zone"] = z
        zone_agg[z]["ambassadors"] += 1
        if a.get("training_status") == "valide":
            zone_agg[z]["validated"] += 1
        zone_agg[z]["prospects"] += st["prospects"]
        zone_agg[z]["paid_sales"] += st["paid"]
        zone_agg[z]["revenue"] += st["revenue"]
        zone_agg[z]["commissions"] += st["comm_due"] + st["comm_paid"]

    zones = sorted(zone_agg.values(), key=lambda x: (-x["ambassadors"], -x["revenue"]))
    target_n = int(cfg.get("target_ambassadors") or 500)
    recruited_n = len(ambs)
    milestones = [
        {"period": "Jours 1–15", "label": "Pilote", "target": 30},
        {"period": "Jours 16–30", "label": "Stabilisation", "target": 100},
        {"period": "Jours 31–45", "label": "Croissance 1", "target": 150},
        {"period": "Jours 46–60", "label": "Extension", "target": 250},
        {"period": "Jours 61–75", "label": "Structuration", "target": 350},
        {"period": "Jours 76–90", "label": "Plein régime", "target": target_n},
    ]
    for m in milestones:
        m["reached"] = recruited_n >= m["target"]
        m["pct"] = min(100.0, round((recruited_n / max(1, m["target"])) * 100.0, 1))

    ws_name_dash = (db.get_workspace(ws_id).get("name") or ("MSF GROUP" if ws_id == 1 else "Notre réseau")).strip()
    join_url = f"{base}/cba/rejoindre" if ws_id == 1 else f"{base}/c/{db.get_workspace(ws_id).get('slug') or ws_id}/cba/rejoindre"
    flyer_path = "/static/flyers/cba-ambassadors.jpg" if ws_id == 1 else ""
    flyer_url = f"{base}{flyer_path}" if flyer_path else ""
    if ws_id == 1:
        recruitment_pitch = (
            f"🚀 *JOB ÉTUDIANT — 500 CAMPUS BUSINESS AMBASSADORS (MSF GROUP)*\n"
            f"Développez vos compétences business et générez des revenus avec *MSF GROUP* à Lomé !\n\n"
            f"🎯 *Mission :* Faire connaître les formations MSF GROUP (Anglais, Informatique, IA & Automatisation), identifier les besoins et orienter les prospects vers le centre.\n"
            f"👤 *Profil :* Étudiants, jeunes diplômés ou jeunes pros motivés et à l'aise à l'oral.\n\n"
            f"🎁 *Vos Avantages :*\n"
            f"• ✅ Formation commerciale offerte (2 jours)\n"
            f"• 💰 Commissions : *1 000 à 5 000 FCFA / vente validée*\n"
            f"• 🏆 Coaching, code ambassadeur unique (CBA), réseau & primes mensuelles\n"
            f"• 🆓 Candidature *100 % gratuite*, sans frais d'entrée ni obligation d'achat (compatible études)\n\n"
            f"📝 *Postulez en 1 minute et recevez immédiatement votre Code CBA :*\n{join_url}\n"
            f"📞 *Infos / WhatsApp :* {cfg.get('official_whatsapp')} · 📍 *Lieu :* {cfg.get('official_address')}"
        )
    else:
        recruitment_pitch = (
            f"🚀 *PROGRAMME AMBASSADEURS — {ws_name_dash}*\n"
            f"Développez vos compétences commerciales et générez des commissions avec *{ws_name_dash}* !\n\n"
            f"🎯 *Mission :* Recommander nos offres, identifier les besoins et orienter les prospects.\n"
            f"📝 *Postulez en 1 minute et recevez votre code ambassadeur :*\n{join_url}"
            + (f"\n📞 *Infos / WhatsApp :* {cfg.get('official_whatsapp')}" if cfg.get("official_whatsapp") else "")
        )

    return {
        "kpis": {
            "recruited": recruited_n,
            "target": target_n,
            "progress_pct": min(100.0, round((recruited_n / max(1, target_n)) * 100.0, 1)),
            "active_count": sum(1 for a in ambs if a["account_status"] == "actif"),
            "trained_validated": sum(1 for a in ambs if a["training_status"] == "valide"),
            "chefs_count": sum(1 for a in ambs if a["role"] in ("chef_equipe", "coordinateur")),
            "prospects_total": len(prospects),
            "paid_sales": sum(1 for p in prospects if p["payment_status"] == "confirme"),
            "revenue_attributed": round(sum(float(p.get("sale_amount") or 0) for p in prospects if p["payment_status"] == "confirme"), 0),
            "commissions_due": round(sum(float(p.get("commission_amount") or 0) for p in prospects if p["commission_status"] == "due"), 0),
            "commissions_paid": round(sum(float(p.get("commission_amount") or 0) for p in prospects if p["commission_status"] == "payee"), 0),
            "conflicts_count": sum(1 for p in prospects if int(p.get("conflict_flag") or 0) > 0),
        },
        "join_url": join_url,
        "flyer_path": flyer_path,
        "flyer_url": flyer_url,
        "prospect_url": f"{base}/cba/prospect",
        "recruitment_pitch": recruitment_pitch,
        "milestones": milestones,
        "zones": zones,
        "ambassadors": enriched_ambs,
        "prospects": prospects,
        "settings": cfg,
    }


def export_cba_xlsx(workspace_id: int = 1, public_base_url: str = "") -> io.BytesIO:
    ov = get_cba_admin_overview(workspace_id, public_base_url)
    wb = openpyxl.Workbook()
    header_fill = PatternFill("solid", fgColor="02283D")
    header_font = Font(bold=True, color="FFFFFF", size=11)

    # Sheet 1: Ambassadeurs CBA
    ws1 = wb.active
    ws1.title = "Ambassadeurs CBA"
    h1 = ["Code CBA", "Nom Complet", "Téléphone", "Email", "Zone", "Établissement/Activité", "Rôle", "Chef Équipe", "Note Éval", "Statut Formation", "Statut Compte", "Prospects", "Ventes Payées", "CA Attribué", "Comm. Dues"]
    ws1.append(h1)
    for c in range(1, len(h1) + 1):
        cell = ws1.cell(row=1, column=c)
        cell.fill = header_fill
        cell.font = header_font
    for a in ov["ambassadors"]:
        ws1.append([
            a["cba_code"], a["full_name"], a["phone"], a["email"], a["zone"], a["school_or_job"],
            a["role"], a["team_leader_code"], a["eval_total"], a["training_status"], a["account_status"],
            a["prospects_count"], a["paid_sales"], a["revenue_attributed"], a["commissions_due"],
        ])

    # Sheet 2: Prospects & Commissions
    ws2 = wb.create_sheet("Prospects & Commissions")
    h2 = ["ID Prospect", "Code CBA", "Nom Prospect", "Téléphone", "Programme", "Catégorie", "Statut", "Paiement", "Montant Vente", "Commission", "Statut Comm."]
    ws2.append(h2)
    for c in range(1, len(h2) + 1):
        cell = ws2.cell(row=1, column=c)
        cell.fill = header_fill
        cell.font = header_font
    for p in ov["prospects"]:
        ws2.append([
            p["prospect_code"], p["ambassador_code"], p["full_name"], p["phone"], p["desired_program"],
            p["program_tier"], p["status"], p["payment_status"], p["sale_amount"], p["commission_amount"], p["commission_status"],
        ])

    # Sheet 3: Rapport Zones
    ws3 = wb.create_sheet("Rapport Hebdo Zones")
    h3 = ["Zone", "Ambassadeurs", "Validés Formation", "Prospects", "Ventes Payées", "CA Attribué", "Commissions Totales"]
    ws3.append(h3)
    for c in range(1, len(h3) + 1):
        cell = ws3.cell(row=1, column=c)
        cell.fill = header_fill
        cell.font = header_font
    for z in ov["zones"]:
        ws3.append([z["zone"], z["ambassadors"], z["validated"], z["prospects"], z["paid_sales"], z["revenue"], z["commissions"]])

    for sh in (ws1, ws2, ws3):
        for col in sh.columns:
            ml = max(len(str(cell.value or "")) for cell in col)
            sh.column_dimensions[col[0].column_letter].width = min(max(ml + 4, 13), 46)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
