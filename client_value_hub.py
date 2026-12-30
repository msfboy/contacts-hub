"""MSF GROUP — 5 Leviers de Valeur Client :
1. Diagnostic Express B2B Gratuit (/audit-entreprise & mini-rapport A4/PDF)
2. Portail DRH / Entreprise B2B (/espace-entreprise/<token>)
3. Bulletin Mensuel Automatique Parents (/bulletin/<token> & Portail Formateur)
4. Certificats LinkedIn 1-clic + Collecte d'Avis & NPS (/avis)
5. Prospection B2B Sectorielle Zéro-Spam sur l'Annuaire GoAfricaOnline (+ Devis 1-clic)
"""

from __future__ import annotations

import json
import re
import secrets
import urllib.parse
from datetime import datetime
from typing import Any, Dict, List, Optional

import db
import goafrica_hub
import quotes_hub
import wa_client

_SCHEMA_READY: set = set()

_FRENCH_MONTHS = (
    "", "Janvier", "Février", "Mars", "Avril", "Mai", "Juin",
    "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre",
)

SECTOR_OFFER_CATALOG: Dict[str, Dict[str, Any]] = {
    "sante": {
        "vertical": "Santé & Cliniques",
        "offer_title": "Pack IA & Automatisation Santé 90 % Pratique",
        "offer_subtitle": "Cliniques, cabinets médicaux, pharmacies & laboratoires",
        "pain_point": "temps perdu sur la prise de rendez-vous, les relances patients et le reporting clinique",
        "package_price_fcfa": 350000.0,
        "unit_label": "Programme Équipe Santé (jusqu'à 12 agents) + Workflows IA",
        "deliverables": [
            "Automatisation des rappels patients & confirmations WhatsApp 24/7",
            "Atelier 90 % pratique IA appliquée au tri administratif & synthèses médicales",
            "Tableaux de bord qualité & accompagnement Anglais Médical / Accueil",
        ],
        "diagnostic_angle": "réduire de 35 % la charge administrative de l'accueil et fluidifier le suivi patient",
        "recommended_programs": ["Automatisation & IA Appliquées à la Santé", "IA Appliquée à la Recherche Scientifique"],
    },
    "finance_conseil": {
        "vertical": "Finance, Assurance & Conseil",
        "offer_title": "Programme Anglais des Affaires & IA Productivité Exécutive",
        "offer_subtitle": "Banques, assurances, microfinances, cabinets d'audit & conseil",
        "pain_point": "échanges internationaux en anglais hésitants et production lente des rapports d'analyse",
        "package_price_fcfa": 450000.0,
        "unit_label": "Cohorte Corporate Anglais Pro + Lab IA Bureautique (15 cadres)",
        "deliverables": [
            "Diagnostic initial & parcours Anglais des Affaires orienté réunions/négociations",
            "Lab IA Productivité (synthèses, présentations CODIR, mails clients bilingues)",
            "Portail DRH temps réel (présences, progression A1→C1, certificats vérifiables QR)",
        ],
        "diagnostic_angle": "élever le niveau d'anglais opérationnel et accélérer la rédaction de rapports clients par l'IA",
        "recommended_programs": ["Anglais Pro & Cadres B2B", "Bootcamp Express 2027"],
    },
    "education": {
        "vertical": "Éducation, Recherche & Formations",
        "offer_title": "Partenariat Écoles : IA Recherche & Parcours Anglais Kids/Étudiants",
        "offer_subtitle": "Écoles, universités, instituts & centres de formation",
        "pain_point": "besoin d'intégrer l'IA rigoureuse dans la pédagogie et de différencier l'offre linguistique",
        "package_price_fcfa": 300000.0,
        "unit_label": "Cycle Formateurs / Étudiants IA Recherche + Partenariat Anglais",
        "deliverables": [
            "Masterclass IA Appliquée à la Recherche Scientifique (éthique, Zotero, revues, rédaction)",
            "Déploiement d'ateliers Anglais Oral / Club Kids & Ados avec bulletins mensuels parents",
            "Certificats officiels vérifiables par QR code & compatibles LinkedIn",
        ],
        "diagnostic_angle": "former enseignants et étudiants à l'IA productive tout en valorisant les résultats auprès des parents",
        "recommended_programs": ["IA Appliquée à la Recherche Scientifique", "Home Tuition Kids & Ados (8 – 16 ans)"],
    },
    "tech_digital": {
        "vertical": "Tech, Télécoms & Digital",
        "offer_title": "Sprint IA & Automatisation Processus PME + English for Tech",
        "offer_subtitle": "ESN, agences digitales, télécoms, médias & communication",
        "pain_point": "délais de livraison clients et prospection internationale freinée par la barrière de l'anglais",
        "package_price_fcfa": 400000.0,
        "unit_label": "Bootcamp Équipe Automatisation IA & English Pitch B2B",
        "deliverables": [
            "Automatisation des flux CRM, devis, support client & veille concurrentielle",
            "English for Tech & Pitch Client International (réunions Zoom, propositions, docs)",
            "Certification individuelle vérifiable en ligne & portail manager",
        ],
        "diagnostic_angle": "multiplier la capacité de livraison sans recruter et capter des contrats anglophones",
        "recommended_programs": ["Bootcamp Express 2027", "Anglais Pro & Cadres B2B"],
    },
    "btp_industrie": {
        "vertical": "BTP, Industrie & Énergie",
        "offer_title": "Pack Performance Opérationnelle : IA Reporting & Anglais Chantier/Fournisseurs",
        "offer_subtitle": "BTP, immobilier, industries, sécurité & énergie",
        "pain_point": "échanges complexes avec fournisseurs internationaux et suivi chantier manuel chronophage",
        "package_price_fcfa": 420000.0,
        "unit_label": "Formation Managers Opérationnels (Anglais Fournisseurs + IA Suivi)",
        "deliverables": [
            "Automatisation des comptes rendus de chantier, devis & plannings hebdomadaires",
            "Anglais technique & négociation achats/importation avec fournisseurs étrangers",
            "Suivi DRH centralisé avec certificats & taux de présence garanti",
        ],
        "diagnostic_angle": "fiabiliser vos rapports d'exploitation et sécuriser vos achats/appels d'offres internationaux",
        "recommended_programs": ["Anglais Pro & Cadres B2B", "Bootcamp Express 2027"],
    },
    "hospitalite_logistique": {
        "vertical": "Hospitalité, Tourisme & Logistique",
        "offer_title": "Pack Accueil International : Anglais Service Client & Automatisation WhatsApp",
        "offer_subtitle": "Hôtels, agences de voyage, transitaires, transport & logistique",
        "pain_point": "demandes de réservations/devis WhatsApp sans réponse instantanée et barrière linguistique client",
        "package_price_fcfa": 320000.0,
        "unit_label": "Pack Anglais Accueil/Transit + Répondeur IA WhatsApp",
        "deliverables": [
            "Anglais pratique d'accueil, réception, douane & suivi client international",
            "Mise en place d'un workflow de réponse rapide WhatsApp pour réservations & cotations",
            "Portail de progression RH & attestations professionnelles QR",
        ],
        "diagnostic_angle": "ne plus perdre de clients internationaux faute de réponse rapide ou d'aisance en anglais",
        "recommended_programs": ["Anglais Pro & Cadres B2B", "Bootcamp Express 2027"],
    },
    "commerce_agro": {
        "vertical": "Commerce, Import-Export & Agroalimentaire",
        "offer_title": "Pack Croissance Commerciale : Prospection IA & Anglais Import-Export",
        "offer_subtitle": "Distributeurs, commerces, import-export & agroalimentaire",
        "pain_point": "relances clients irrégulières et dépendance aux intermédiaires pour les fournisseurs anglophones",
        "package_price_fcfa": 280000.0,
        "unit_label": "Bootcamp Équipe Vente IA + Anglais Négoce International",
        "deliverables": [
            "Structuration des relances WhatsApp & Email B2B sans spam pour augmenter le panier moyen",
            "Anglais des commandes, factures proforma, Incoterms & négociation fournisseurs",
            "Tableaux de bord de suivi commercial & certification équipe",
        ],
        "diagnostic_angle": "systématiser les relances commerciales et négocier en direct en anglais avec vos fournisseurs",
        "recommended_programs": ["Anglais Pro & Cadres B2B", "Workshop Prenez de l'Avance sur 2027 (Session #2)"],
    },
    "public_services": {
        "vertical": "Institutions, Associations & Services",
        "offer_title": "Pack Modernisation Services : IA Administrative, Recherche & Anglais Pro",
        "offer_subtitle": "Administrations, ONG, associations professionnelles & prestataires",
        "pain_point": "lourdeur documentaire, rédaction de projets/rapports bailleurs et anglais institutionnel",
        "package_price_fcfa": 360000.0,
        "unit_label": "Programme Institutionnel Cadres & Chargés de Projet",
        "deliverables": [
            "Rédaction assistée par IA (rapports d'impact, TDR, dossiers bailleurs & synthèses)",
            "Anglais professionnel pour réunions régionales, partenaires & conférences",
            "Portail de gouvernance & certificats officiels vérifiables en ligne",
        ],
        "diagnostic_angle": "gagner plusieurs heures par semaine sur les rapports et renforcer l'impact international",
        "recommended_programs": ["IA Appliquée à la Recherche Scientifique", "Anglais Pro & Cadres B2B"],
    },
}

_SECTOR_SLUG_TO_VERTICAL: Dict[str, str] = {
    "sante": "sante",
    "bien-etre": "sante",
    "produits-hygiene": "sante",
    "urgence": "sante",
    "entreprises-finances": "finance_conseil",
    "assurances": "finance_conseil",
    "comptabilite-juridique-conseil": "finance_conseil",
    "emploi": "finance_conseil",
    "formations-education": "education",
    "informatique-internet": "tech_digital",
    "telecommunications": "tech_digital",
    "communication-publicite": "tech_digital",
    "professionnels-immobilier": "btp_industrie",
    "entreprises-batiment-construction": "btp_industrie",
    "industries": "btp_industrie",
    "secteur-energie": "btp_industrie",
    "societes-securite": "btp_industrie",
    "artisans": "btp_industrie",
    "tourisme-et-loisirs": "hospitalite_logistique",
    "transports": "hospitalite_logistique",
    "sport": "hospitalite_logistique",
    "commerces": "commerce_agro",
    "entreprises-agroalimentaires": "commerce_agro",
    "commerce-import-export": "commerce_agro",
    "automobile-moto": "commerce_agro",
    "alimentation": "commerce_agro",
    "maison-decoration": "commerce_agro",
    "mode-vetements-textiles": "commerce_agro",
    "animaux": "commerce_agro",
    "administrations": "public_services",
    "associations-professionnelles": "public_services",
    "societes-services": "public_services",
}

_TEAM_HEADCOUNT = {
    "1-10": 6,
    "11-30": 20,
    "31-100": 55,
    "100+": 120,
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _default_month_label() -> str:
    now = datetime.now()
    return f"{_FRENCH_MONTHS[now.month]} {now.year}"


def _clean_base_url(base_url: str) -> str:
    return (base_url or "").strip().rstrip("/")


def _fmt_fcfa(amount: float) -> str:
    return f"{int(round(float(amount or 0))):,}".replace(",", " ") + " FCFA"


def ensure_schema() -> None:
    if db.DB_PATH in _SCHEMA_READY:
        return
    with db.get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS b2b_audits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                audit_code TEXT UNIQUE NOT NULL,
                company_name TEXT NOT NULL,
                contact_name TEXT DEFAULT '',
                contact_role TEXT DEFAULT '',
                contact_phone TEXT DEFAULT '',
                contact_email TEXT DEFAULT '',
                country TEXT DEFAULT 'Togo',
                sector_slug TEXT DEFAULT '',
                sector_label TEXT DEFAULT '',
                team_size TEXT DEFAULT '11-30',
                english_level INTEGER DEFAULT 2,
                ai_level INTEGER DEFAULT 2,
                auto_level INTEGER DEFAULT 2,
                top_priority TEXT DEFAULT '',
                score_english INTEGER DEFAULT 40,
                score_ai INTEGER DEFAULT 40,
                score_automation INTEGER DEFAULT 40,
                overall_score INTEGER DEFAULT 40,
                maturity_tier TEXT DEFAULT 'En transition',
                hours_saved_month INTEGER DEFAULT 0,
                fcfa_saved_month INTEGER DEFAULT 0,
                recommendations_json TEXT DEFAULT '[]',
                rep_username TEXT DEFAULT '',
                contact_id INTEGER,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS corporate_portals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                token TEXT UNIQUE NOT NULL,
                company_name TEXT NOT NULL,
                contact_name TEXT DEFAULT '',
                contact_email TEXT DEFAULT '',
                contact_phone TEXT DEFAULT '',
                program_focus TEXT DEFAULT '',
                cohort_code TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                is_active INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS parent_bulletins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                token TEXT UNIQUE NOT NULL,
                cohort_code TEXT DEFAULT '',
                enrollment_id INTEGER,
                student_name TEXT NOT NULL,
                parent_name TEXT DEFAULT '',
                parent_phone TEXT DEFAULT '',
                parent_email TEXT DEFAULT '',
                month_label TEXT NOT NULL,
                sessions_attended INTEGER DEFAULT 8,
                sessions_total INTEGER DEFAULT 8,
                oral_score REAL DEFAULT 15,
                participation_score REAL DEFAULT 16,
                level_label TEXT DEFAULT '',
                strengths TEXT DEFAULT '',
                focus_area TEXT DEFAULT '',
                next_goal TEXT DEFAULT '',
                instructor_name TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS client_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                contact_id INTEGER,
                reviewer_name TEXT NOT NULL,
                reviewer_phone TEXT DEFAULT '',
                reviewer_email TEXT DEFAULT '',
                program_name TEXT DEFAULT '',
                ref_code TEXT DEFAULT '',
                rating_stars INTEGER NOT NULL,
                nps_score INTEGER DEFAULT 8,
                comment TEXT DEFAULT '',
                consent_public INTEGER DEFAULT 0,
                is_public_ready INTEGER DEFAULT 0,
                needs_attention INTEGER DEFAULT 0,
                resolved_at TEXT DEFAULT '',
                resolved_note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
    _SCHEMA_READY.add(db.DB_PATH)


def match_sector_offer(sector_slug_or_label: str) -> Dict[str, Any]:
    raw = (sector_slug_or_label or "").strip().lower()
    if raw in _SECTOR_SLUG_TO_VERTICAL:
        return dict(SECTOR_OFFER_CATALOG[_SECTOR_SLUG_TO_VERTICAL[raw]])
    # Try fuzzy matching against GoAfrica sectors or keywords
    for sec in goafrica_hub.GOAFRICA_SECTORS:
        if raw and (raw == sec["label"].lower() or raw in sec["label"].lower() or sec["slug"] in raw):
            v = _SECTOR_SLUG_TO_VERTICAL.get(sec["slug"], "public_services")
            return dict(SECTOR_OFFER_CATALOG[v])
    if any(k in raw for k in ("sant", "clin", "pharm", "méd", "med", "hôp", "hop")):
        return dict(SECTOR_OFFER_CATALOG["sante"])
    if any(k in raw for k in ("banq", "finan", "assur", "audit", "conseil", "compta", "jurid")):
        return dict(SECTOR_OFFER_CATALOG["finance_conseil"])
    if any(k in raw for k in ("écol", "ecol", "educ", "form", "univ", "rech")):
        return dict(SECTOR_OFFER_CATALOG["education"])
    if any(k in raw for k in ("info", "tech", "digit", "tel", "web", "com", "pub", "it")):
        return dict(SECTOR_OFFER_CATALOG["tech_digital"])
    if any(k in raw for k in ("btp", "const", "immob", "indus", "energ", "énerg", "séc", "sec")):
        return dict(SECTOR_OFFER_CATALOG["btp_industrie"])
    if any(k in raw for k in ("hôt", "hot", "tour", "transp", "logis", "transit", "voyag")):
        return dict(SECTOR_OFFER_CATALOG["hospitalite_logistique"])
    if any(k in raw for k in ("comm", "agro", "import", "export", "auto", "alim", "dist")):
        return dict(SECTOR_OFFER_CATALOG["commerce_agro"])
    return dict(SECTOR_OFFER_CATALOG["public_services"])


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(round(float(val)))
    except Exception:
        n = default
    return max(lo, min(hi, n))


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        n = float(val)
    except Exception:
        n = default
    return round(max(lo, min(hi, n)), 1)


def _merge_tags(existing: str, additions: List[str]) -> str:
    seen = set()
    out: List[str] = []
    for raw in (existing or "").split(","):
        t = raw.strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    for t in additions:
        tc = (t or "").strip()
        if tc and tc.lower() not in seen:
            seen.add(tc.lower())
            out.append(tc)
    return ", ".join(out)


def _find_or_create_b2b_contact(
    conn: Any,
    workspace_id: int,
    company_name: str,
    contact_name: str,
    contact_role: str,
    phone: str,
    email: str,
    country: str,
    sector_label: str,
    rep_username: str,
    note_text: str,
) -> Optional[int]:
    now = _now()
    norm_email = (email or "").strip().lower()
    if norm_email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", norm_email):
        norm_email = ""
    norm_phone = wa_client.format_plus_phone(phone) if phone else ""
    cid = None
    if norm_email:
        r = conn.execute(
            "SELECT id, tags FROM contacts WHERE LOWER(email) = ? AND COALESCE(workspace_id, 1) = ?",
            (norm_email, workspace_id),
        ).fetchone()
        if r:
            cid = int(r["id"])
    if cid is None and norm_phone:
        cid = wa_client.find_contact_id_by_phone(conn, norm_phone, workspace_id=workspace_id)

    new_tags = ["Audit B2B Gratuit", "B2B Premium"]
    if sector_label:
        new_tags.append(f"Secteur: {sector_label}")
    if country:
        new_tags.append(f"Pays: {country}")

    if cid is not None:
        cur = conn.execute("SELECT tags, lead_score FROM contacts WHERE id = ?", (cid,)).fetchone()
        merged_tags = _merge_tags(cur["tags"] if cur else "", new_tags)
        next_score = max(int(cur["lead_score"] or 0) if cur else 0, 88)
        conn.execute(
            """
            UPDATE contacts
            SET company = COALESCE(NULLIF(TRIM(company), ''), ?),
                role = COALESCE(NULLIF(TRIM(role), ''), ?),
                phone = COALESCE(NULLIF(TRIM(phone), ''), ?),
                country = COALESCE(NULLIF(TRIM(country), ''), ?),
                industry = COALESCE(NULLIF(TRIM(industry), ''), ?),
                tags = ?,
                lead_score = ?,
                status = CASE WHEN status IN ('', 'new', 'contacted') THEN 'qualified' ELSE status END,
                assigned_to = CASE WHEN COALESCE(TRIM(assigned_to), '') = '' THEN ? ELSE assigned_to END,
                updated_at = ?
            WHERE id = ?
            """,
            (company_name, contact_role, norm_phone, country, sector_label, merged_tags, next_score, rep_username, now, cid),
        )
    else:
        synth_email = norm_email or f"audit.{secrets.token_hex(4)}@b2b-audit.local"
        display_name = contact_name or f"Direction {company_name}"
        parts = display_name.split(None, 1)
        fn = parts[0] if parts else display_name
        ln = parts[1] if len(parts) > 1 else ""
        cur = conn.execute(
            """
            INSERT INTO contacts (
                email, first_name, last_name, full_name, phone, company, role,
                tags, source_type, source_detail, status, email_type, lead_score,
                country, industry, assigned_to, workspace_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'b2b_audit', 'Diagnostic Express B2B', 'qualified', ?, 88, ?, ?, ?, ?, ?, ?)
            """,
            (
                synth_email, fn, ln, display_name, norm_phone, company_name, contact_role,
                ", ".join(new_tags), "pro" if norm_email else "whatsapp",
                country or "Togo", sector_label, rep_username, workspace_id, now, now,
            ),
        )
        cid = int(cur.lastrowid)

    conn.execute(
        "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
        (cid, note_text, now),
    )
    return cid


# ==============================================================================
# LEVIER 1 — DIAGNOSTIC EXPRESS B2B GRATUIT & MINI-RAPPORT PDF
# ==============================================================================


def submit_b2b_audit(workspace_id: int, payload: Dict[str, Any], public_base_url: str = "") -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    company_name = (payload.get("company_name") or "").strip()[:140]
    contact_name = (payload.get("contact_name") or "").strip()[:120]
    contact_role = (payload.get("contact_role") or "").strip()[:100]
    contact_phone_raw = (payload.get("contact_phone") or "").strip()
    contact_email = (payload.get("contact_email") or "").strip().lower()[:140]
    country = (payload.get("country") or "Togo").strip()[:60] or "Togo"
    sector_slug = (payload.get("sector_slug") or "").strip()[:80]
    sector_label = (payload.get("sector_label") or "").strip()[:100]
    team_size = (payload.get("team_size") or "11-30").strip()
    if team_size not in _TEAM_HEADCOUNT:
        team_size = "11-30"
    top_priority = (payload.get("top_priority") or "").strip()[:220]
    rep_username = (payload.get("rep") or payload.get("rep_username") or "").strip()[:60]

    if not company_name:
        return {"ok": False, "error": "Le nom de votre entreprise est requis."}
    contact_phone = wa_client.format_plus_phone(contact_phone_raw) if contact_phone_raw else ""
    if not contact_phone and not contact_email:
        return {"ok": False, "error": "Indiquez au moins un numéro WhatsApp ou une adresse email professionnelle."}

    if sector_slug and not sector_label:
        sec_meta = goafrica_hub.SECTOR_BY_SLUG.get(sector_slug)
        sector_label = sec_meta["label"] if sec_meta else sector_slug
    if not sector_label:
        sector_label = "Services B2B"

    eng_lvl = _clamp_int(payload.get("english_level"), 1, 5, 2)
    ai_lvl = _clamp_int(payload.get("ai_level"), 1, 5, 2)
    auto_lvl = _clamp_int(payload.get("auto_level"), 1, 5, 2)

    score_english = max(12, min(100, eng_lvl * 20))
    score_ai = max(12, min(100, ai_lvl * 20))
    score_automation = max(12, min(100, auto_lvl * 20))
    overall_score = int(round(score_english * 0.35 + score_ai * 0.35 + score_automation * 0.30))

    if overall_score < 45:
        maturity_tier = "Critique — Fort potentiel de gains rapides"
    elif overall_score < 65:
        maturity_tier = "En transition — Fondations à structurer"
    elif overall_score < 82:
        maturity_tier = "Structuré — Prêt pour l'accélération"
    else:
        maturity_tier = "Leader — Optimisation avancée"

    headcount = _TEAM_HEADCOUNT[team_size]
    gap_ratio = max(0.18, (100 - overall_score) / 100.0)
    hours_saved_month = int(round(headcount * 14 * gap_ratio))
    fcfa_saved_month = int(round(hours_saved_month * 3500 / 5000.0) * 5000)

    offer = match_sector_offer(sector_slug or sector_label)
    recs: List[Dict[str, str]] = [
        {
            "pillar": f"Offre Sectorielle — {offer['vertical']}",
            "title": offer["offer_title"],
            "impact": f"Cible : {offer['diagnostic_angle']}.",
            "action": offer["deliverables"][0],
        }
    ]
    axis_recs = [
        (
            score_english,
            {
                "pillar": "Anglais Professionnel",
                "title": "Cohorte Anglais des Affaires orientée terrain",
                "impact": f"Score actuel {score_english}/100 — fluidifier réunions, emails et négociations internationales.",
                "action": "Évaluation rapide des équipes + 2 sessions pratiques/semaine suivies via Portail DRH.",
            },
        ),
        (
            score_ai,
            {
                "pillar": "IA & Productivité Équipe",
                "title": "Atelier 90 % Pratique IA Bureautique & Reporting",
                "impact": f"Score actuel {score_ai}/100 — réduire de 40 % le temps passé sur comptes rendus et synthèses.",
                "action": "Mise en place d'une bibliothèque de prompts métier sécurisés pour chaque service.",
            },
        ),
        (
            score_automation,
            {
                "pillar": "Automatisation Processus",
                "title": "Workflows WhatsApp, Devis & Relances Zéro Oubli",
                "impact": f"Score actuel {score_automation}/100 — sécuriser chaque lead et accélérer l'encaissement.",
                "action": "Audit des 3 tâches manuelles les plus répétitives et automatisation clé en main.",
            },
        ),
    ]
    axis_recs.sort(key=lambda pair: pair[0])
    recs.extend([axis_recs[0][1], axis_recs[1][1]])

    audit_code = f"AUD-{datetime.now().strftime('%Y%m')}-{secrets.token_hex(3).upper()}"
    base = _clean_base_url(public_base_url)
    report_url = f"{base}/audit-entreprise/rapport/{audit_code}" if base else f"/audit-entreprise/rapport/{audit_code}"
    now = _now()

    with db.get_conn() as conn:
        note = (
            f"Diagnostic Express B2B complété ({audit_code}) — {company_name} ({sector_label}, {country}). "
            f"Score : {overall_score}/100 (Anglais {score_english} · IA {score_ai} · Auto {score_automation}). "
            f"Gain estimé : ~{hours_saved_month} h/mois ({_fmt_fcfa(fcfa_saved_month)}). Rapport : {report_url}"
        )
        cid = _find_or_create_b2b_contact(
            conn=conn,
            workspace_id=ws_id,
            company_name=company_name,
            contact_name=contact_name,
            contact_role=contact_role,
            phone=contact_phone,
            email=contact_email,
            country=country,
            sector_label=sector_label,
            rep_username=rep_username,
            note_text=note,
        )
        conn.execute(
            """
            INSERT INTO b2b_audits (
                workspace_id, audit_code, company_name, contact_name, contact_role,
                contact_phone, contact_email, country, sector_slug, sector_label,
                team_size, english_level, ai_level, auto_level, top_priority,
                score_english, score_ai, score_automation, overall_score,
                maturity_tier, hours_saved_month, fcfa_saved_month,
                recommendations_json, rep_username, contact_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ws_id, audit_code, company_name, contact_name, contact_role,
                contact_phone, contact_email, country, sector_slug, sector_label,
                team_size, eng_lvl, ai_lvl, auto_lvl, top_priority,
                score_english, score_ai, score_automation, overall_score,
                maturity_tier, hours_saved_month, fcfa_saved_month,
                json.dumps(recs, ensure_ascii=False), rep_username, cid, now,
            ),
        )

    audit = get_b2b_audit(audit_code, public_base_url=public_base_url)
    return {"ok": True, "audit": audit, "report_url": report_url}


def _hydrate_audit_row(row: Any, public_base_url: str = "") -> Dict[str, Any]:
    d = dict(row)
    try:
        d["recommendations"] = json.loads(d.get("recommendations_json") or "[]")
    except Exception:
        d["recommendations"] = []
    base = _clean_base_url(public_base_url)
    d["report_url"] = f"{base}/audit-entreprise/rapport/{d['audit_code']}" if base else f"/audit-entreprise/rapport/{d['audit_code']}"
    d["fcfa_saved_fmt"] = _fmt_fcfa(d.get("fcfa_saved_month") or 0)
    d["offer"] = match_sector_offer(d.get("sector_slug") or d.get("sector_label") or "")
    return d


def get_b2b_audit(audit_code: str, public_base_url: str = "") -> Optional[Dict[str, Any]]:
    ensure_schema()
    code = (audit_code or "").strip().upper()
    if not code:
        return None
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM b2b_audits WHERE UPPER(audit_code) = ?", (code,)).fetchone()
    if not row:
        return None
    return _hydrate_audit_row(row, public_base_url=public_base_url)


def list_b2b_audits(workspace_id: int = 1, limit: int = 50, public_base_url: str = "") -> List[Dict[str, Any]]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM b2b_audits WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT ?",
            (ws_id, max(1, min(int(limit or 50), 200))),
        ).fetchall()
    return [_hydrate_audit_row(r, public_base_url=public_base_url) for r in rows]


# ==============================================================================
# LEVIER 2 — PORTAIL DRH / ENTREPRISE B2B (/espace-entreprise/<token>)
# ==============================================================================


def create_corporate_portal(workspace_id: int, payload: Dict[str, Any], public_base_url: str = "") -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    company_name = (payload.get("company_name") or "").strip()[:140]
    if not company_name:
        return {"ok": False, "error": "Le nom de l'entreprise cliente est requis."}
    contact_name = (payload.get("contact_name") or "").strip()[:120]
    contact_email = (payload.get("contact_email") or "").strip().lower()[:140]
    contact_phone = wa_client.format_plus_phone(payload.get("contact_phone") or "") if payload.get("contact_phone") else ""
    ws_name = (db.get_workspace(ws_id).get("name") or ("MSF GROUP" if ws_id == 1 else "l'entreprise")).strip()
    program_focus = (payload.get("program_focus") or f"Formation Corporate {ws_name}").strip()[:160]
    cohort_code = (payload.get("cohort_code") or "").strip().upper()[:40]
    notes = (payload.get("notes") or "").strip()[:500]
    token = secrets.token_urlsafe(10).replace("-", "").replace("_", "")[:16].upper()
    now = _now()

    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO corporate_portals (
                workspace_id, token, company_name, contact_name, contact_email,
                contact_phone, program_focus, cohort_code, notes, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (ws_id, token, company_name, contact_name, contact_email, contact_phone, program_focus, cohort_code, notes, now),
        )
        pid = int(cur.lastrowid)

    base = _clean_base_url(public_base_url)
    url = f"{base}/espace-entreprise/{token}" if base else f"/espace-entreprise/{token}"
    portal = {
        "id": pid,
        "workspace_id": ws_id,
        "token": token,
        "company_name": company_name,
        "contact_name": contact_name,
        "contact_email": contact_email,
        "contact_phone": contact_phone,
        "program_focus": program_focus,
        "cohort_code": cohort_code,
        "notes": notes,
        "portal_url": url,
        "created_at": now,
    }
    return {"ok": True, "portal": portal, "portal_url": url}


def list_corporate_portals(workspace_id: int = 1, public_base_url: str = "") -> List[Dict[str, Any]]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    base = _clean_base_url(public_base_url)
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM corporate_portals WHERE COALESCE(workspace_id, 1) = ? AND is_active = 1 ORDER BY id DESC",
            (ws_id,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["portal_url"] = f"{base}/espace-entreprise/{d['token']}" if base else f"/espace-entreprise/{d['token']}"
        out.append(d)
    return out


def delete_corporate_portal(workspace_id: int, portal_id: int) -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        conn.execute(
            "DELETE FROM corporate_portals WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(portal_id), ws_id),
        )
    return {"ok": True}


def get_corporate_portal_data(token: str, public_base_url: str = "") -> Optional[Dict[str, Any]]:
    ensure_schema()
    tok = (token or "").strip()
    if not tok:
        return None
    base = _clean_base_url(public_base_url)
    with db.get_conn() as conn:
        p_row = conn.execute(
            "SELECT * FROM corporate_portals WHERE UPPER(token) = UPPER(?) AND is_active = 1",
            (tok,),
        ).fetchone()
        if not p_row:
            return None
        portal = dict(p_row)
        ws_id = int(portal.get("workspace_id") or 1)
        ws = db.get_workspace(ws_id)
        comp_like = f"%{portal['company_name'].strip()}%"
        coh_code = (portal.get("cohort_code") or "").strip().upper()

        # Matching contacts belonging to the company
        c_rows = conn.execute(
            "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND LOWER(company) LIKE LOWER(?)",
            (ws_id, comp_like),
        ).fetchall()
        comp_contact_ids = {int(r["id"]) for r in c_rows}

        # Matching enrollments (by cohort_code OR contact_id in company)
        params: List[Any] = [ws_id]
        clauses = []
        if coh_code:
            clauses.append("UPPER(c.code) = ?")
            params.append(coh_code)
        if comp_contact_ids:
            ph = ",".join("?" for _ in comp_contact_ids)
            clauses.append(f"e.contact_id IN ({ph})")
            params.extend(sorted(comp_contact_ids))

        employees: List[Dict[str, Any]] = []
        if clauses:
            e_rows = conn.execute(
                f"""
                SELECT e.*, c.code AS cohort_code, c.title AS cohort_title, c.course_name, c.center
                FROM academy_enrollments e
                JOIN academy_cohorts c ON c.id = e.cohort_id
                WHERE COALESCE(e.workspace_id, 1) = ? AND ({' OR '.join(clauses)})
                ORDER BY e.id DESC
                """,
                params,
            ).fetchall()
            for r in e_rows:
                ed = dict(r)
                # Attendance stats for this enrollment
                tot_sess = conn.execute(
                    "SELECT COUNT(*) FROM academy_sessions WHERE cohort_id = ?",
                    (int(ed["cohort_id"]),),
                ).fetchone()[0]
                pres_cnt = conn.execute(
                    "SELECT COUNT(*) FROM academy_attendance WHERE enrollment_id = ? AND status IN ('present', 'late')",
                    (int(ed["id"]),),
                ).fetchone()[0]
                ed["sessions_total"] = int(tot_sess or 0)
                ed["sessions_attended"] = int(pres_cnt or 0)
                ed["attendance_pct"] = int(round((pres_cnt / tot_sess) * 100)) if tot_sess else 100
                ed["progress_pts"] = round(float(ed.get("score_end") or 0) - float(ed.get("score_start") or 0), 1)
                cert_code = (ed.get("certificate_code") or "").strip()
                ed["cert_url"] = f"{base}/certificat/{cert_code}" if (cert_code and base) else (f"/certificat/{cert_code}" if cert_code else "")
                employees.append(ed)

        # Quotes belonging to the company
        q_rows = conn.execute(
            """
            SELECT id, quote_num, doc_type, title, total_amount, currency, status, valid_until, created_at
            FROM quotes
            WHERE COALESCE(workspace_id, 1) = ?
              AND (LOWER(client_company) LIKE LOWER(?) OR LOWER(client_name) LIKE LOWER(?))
            ORDER BY id DESC LIMIT 20
            """,
            (ws_id, comp_like, comp_like),
        ).fetchall()
        quotes_list = []
        for qr in q_rows:
            qd = dict(qr)
            qd["quote_url"] = f"{base}/quote/{qd['id']}" if base else f"/quote/{qd['id']}"
            quotes_list.append(qd)

        # Student payments / receipts
        pay_clauses = ["LOWER(student_name) LIKE LOWER(?)", "LOWER(notes) LIKE LOWER(?)"]
        pay_params: List[Any] = [ws_id, comp_like, comp_like]
        if comp_contact_ids:
            ph = ",".join("?" for _ in comp_contact_ids)
            pay_clauses.append(f"contact_id IN ({ph})")
            pay_params.extend(sorted(comp_contact_ids))
        p_rows = conn.execute(
            f"""
            SELECT id, receipt_num, student_name, course_name, total_fee, amount_paid, payment_method, paid_at
            FROM student_payments
            WHERE COALESCE(workspace_id, 1) = ? AND ({' OR '.join(pay_clauses)})
            ORDER BY id DESC LIMIT 30
            """,
            pay_params,
        ).fetchall()
        receipts_list = []
        for pr in p_rows:
            pd = dict(pr)
            pd["receipt_url"] = f"{base}/receipt/{pd['id']}" if base else f"/receipt/{pd['id']}"
            receipts_list.append(pd)

    emp_cnt = len(employees)
    avg_att = int(round(sum(e["attendance_pct"] for e in employees) / emp_cnt)) if emp_cnt else 0
    avg_prog = round(sum(e["progress_pts"] for e in employees) / emp_cnt, 1) if emp_cnt else 0.0
    certs_cnt = sum(1 for e in employees if e.get("cert_url"))
    total_quoted = round(sum(float(q.get("total_amount") or 0) for q in quotes_list), 0)
    total_paid = round(sum(float(r.get("amount_paid") or 0) for r in receipts_list), 0)

    return {
        "portal": portal,
        "workspace": ws,
        "employees": employees,
        "quotes": quotes_list,
        "receipts": receipts_list,
        "kpis": {
            "employees_count": emp_cnt,
            "avg_attendance_pct": avg_att,
            "avg_progress_pts": avg_prog,
            "certificates_count": certs_cnt,
            "total_quoted": total_quoted,
            "total_quoted_fmt": _fmt_fcfa(total_quoted),
            "total_paid": total_paid,
            "total_paid_fmt": _fmt_fcfa(total_paid),
        },
        "portal_url": f"{base}/espace-entreprise/{portal['token']}" if base else f"/espace-entreprise/{portal['token']}",
    }


# ==============================================================================
# LEVIER 3 — BULLETIN MENSUEL AUTOMATIQUE PARENTS (/bulletin/<token>)
# ==============================================================================


def _build_bulletin_wa_url(b: Dict[str, Any], public_base_url: str = "") -> Dict[str, str]:
    base = _clean_base_url(public_base_url)
    b_url = f"{base}/bulletin/{b['token']}" if base else f"/bulletin/{b['token']}"
    parent_greet = f"Bonjour {b['parent_name']}" if b.get("parent_name") else "Bonjour chers parents"
    ws_id_b = max(1, int(b.get("workspace_id") or 1))
    ws_name_b = (db.get_workspace(ws_id_b).get("name") or ("MSF GROUP" if ws_id_b == 1 else "l'établissement")).strip()
    msg = (
        f"{parent_greet} 👋,\n\n"
        f"Voici le *Bulletin Mensuel {ws_name_b}* de *{b['student_name']}* "
        f"pour le mois de *{b['month_label']}* :\n"
        f"• Séances suivies : *{b['sessions_attended']}/{b['sessions_total']}*\n"
        f"• Anglais Oral : *{b['oral_score']}/20*\n"
        f"• Participation & Devoirs : *{b['participation_score']}/20*\n"
        f"• Point fort : {b.get('strengths') or 'Bonne progression'}\n\n"
        f"📄 Consulter / télécharger le bulletin PDF :\n{b_url}\n\n"
        f"Merci pour votre confiance — Équipe Pédagogique {ws_name_b}."
    )
    digits = wa_client.normalize_digits(b.get("parent_phone") or "")
    wa_url = f"https://wa.me/{digits}?text={urllib.parse.quote(msg)}" if digits else f"https://wa.me/?text={urllib.parse.quote(msg)}"
    return {"bulletin_url": b_url, "wa_message": msg, "wa_share_url": wa_url}


def create_parent_bulletin(workspace_id: int, payload: Dict[str, Any], public_base_url: str = "") -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    cohort_code = (payload.get("cohort_code") or "").strip().upper()[:40]
    enrollment_id = payload.get("enrollment_id")
    try:
        eid = int(enrollment_id) if enrollment_id else None
    except Exception:
        eid = None

    student_name = (payload.get("student_name") or "").strip()[:120]
    parent_phone = (payload.get("parent_phone") or "").strip()
    parent_email = (payload.get("parent_email") or "").strip().lower()[:140]
    level_label = (payload.get("level_label") or "").strip()[:40]
    instructor_name = (payload.get("instructor_name") or "").strip()[:100]

    with db.get_conn() as conn:
        if eid:
            er = conn.execute(
                """
                SELECT e.*, c.code AS cohort_code, c.instructor_name AS c_inst
                FROM academy_enrollments e
                JOIN academy_cohorts c ON c.id = e.cohort_id
                WHERE e.id = ?
                """,
                (eid,),
            ).fetchone()
            if er:
                student_name = student_name or er["student_name"]
                parent_phone = parent_phone or er["student_phone"]
                parent_email = parent_email or er["student_email"]
                cohort_code = cohort_code or er["cohort_code"]
                level_label = level_label or (er["level_end"] or er["level_start"] or "En cours")
                instructor_name = instructor_name or er["c_inst"] or ""

        if not student_name:
            return {"ok": False, "error": "Sélectionnez ou saisissez le nom de l'apprenant."}

        parent_phone_norm = wa_client.format_plus_phone(parent_phone) if parent_phone else ""
        parent_name = (payload.get("parent_name") or "").strip()[:120]
        month_label = (payload.get("month_label") or _default_month_label()).strip()[:60]
        sessions_total = _clamp_int(payload.get("sessions_total"), 1, 31, 8)
        sessions_attended = _clamp_int(payload.get("sessions_attended"), 0, sessions_total, sessions_total)
        oral_score = _clamp_float(payload.get("oral_score"), 0, 20, 15.0)
        participation_score = _clamp_float(payload.get("participation_score"), 0, 20, 16.0)
        strengths = (payload.get("strengths") or "Bonne participation orale et curiosité pendant les ateliers.").strip()[:450]
        focus_area = (payload.get("focus_area") or "Consolider la fluidité des phrases complètes et le vocabulaire quotidien.").strip()[:450]
        next_goal = (payload.get("next_goal") or "Réussir une mini-présentation orale autonome de 2 minutes.").strip()[:450]
        token = f"BUL-{secrets.token_hex(4).upper()}"
        now = _now()

        cur = conn.execute(
            """
            INSERT INTO parent_bulletins (
                workspace_id, token, cohort_code, enrollment_id, student_name,
                parent_name, parent_phone, parent_email, month_label,
                sessions_attended, sessions_total, oral_score, participation_score,
                level_label, strengths, focus_area, next_goal, instructor_name, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ws_id, token, cohort_code, eid, student_name,
                parent_name, parent_phone_norm, parent_email, month_label,
                sessions_attended, sessions_total, oral_score, participation_score,
                level_label or "En progression", strengths, focus_area, next_goal,
                instructor_name or "Équipe Pédagogique MSF", now,
            ),
        )
        bid = int(cur.lastrowid)

    b = get_parent_bulletin(token, public_base_url=public_base_url)
    return {
        "ok": True,
        "id": bid,
        "bulletin": b,
        "bulletin_url": b["bulletin_url"] if b else f"/bulletin/{token}",
        "wa_share_url": b["wa_share_url"] if b else "",
    }


def get_parent_bulletin(token: str, public_base_url: str = "") -> Optional[Dict[str, Any]]:
    ensure_schema()
    tok = (token or "").strip().upper()
    if not tok:
        return None
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM parent_bulletins WHERE UPPER(token) = ?", (tok,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["attendance_pct"] = int(round((d["sessions_attended"] / max(1, d["sessions_total"])) * 100))
    d["avg_score_20"] = round((float(d["oral_score"]) + float(d["participation_score"])) / 2.0, 1)
    d.update(_build_bulletin_wa_url(d, public_base_url=public_base_url))
    return d


def list_parent_bulletins(workspace_id: int = 1, cohort_code: str = "", limit: int = 60, public_base_url: str = "") -> List[Dict[str, Any]]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    coh = (cohort_code or "").strip().upper()
    with db.get_conn() as conn:
        if coh:
            rows = conn.execute(
                "SELECT * FROM parent_bulletins WHERE COALESCE(workspace_id, 1) = ? AND UPPER(cohort_code) = ? ORDER BY id DESC LIMIT ?",
                (ws_id, coh, max(1, min(int(limit or 60), 200))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM parent_bulletins WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT ?",
                (ws_id, max(1, min(int(limit or 60), 200))),
            ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["attendance_pct"] = int(round((d["sessions_attended"] / max(1, d["sessions_total"])) * 100))
        d["avg_score_20"] = round((float(d["oral_score"]) + float(d["participation_score"])) / 2.0, 1)
        d.update(_build_bulletin_wa_url(d, public_base_url=public_base_url))
        out.append(d)
    return out


# ==============================================================================
# LEVIER 4 — PARTAGE LINKEDIN CERTIFICATS + COLLECTE D'AVIS & NPS (/avis)
# ==============================================================================


def build_linkedin_cert_url(
    program_title: str,
    cert_code: str,
    verify_url: str,
    issued_date: str = "",
    org_name: str = "MSF GROUP",
) -> str:
    params: Dict[str, str] = {
        "startTask": "CERTIFICATION_NAME",
        "name": (program_title or "Certificat MSF GROUP").strip()[:120],
        "organizationName": (org_name or "MSF GROUP").strip()[:80],
        "certId": (cert_code or "").strip()[:60],
    }
    if verify_url and verify_url.startswith("http"):
        params["certUrl"] = verify_url
    m = re.match(r"^(\d{4})-(\d{2})", (issued_date or "").strip())
    if m:
        params["issueYear"] = m.group(1)
        params["issueMonth"] = str(int(m.group(2)))
    else:
        now = datetime.now()
        params["issueYear"] = str(now.year)
        params["issueMonth"] = str(now.month)
    return "https://www.linkedin.com/profile/add?" + urllib.parse.urlencode(params)


def submit_client_review(workspace_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    reviewer_name = (payload.get("reviewer_name") or "").strip()[:120]
    if not reviewer_name:
        return {"ok": False, "error": "Veuillez indiquer votre nom."}
    rating_stars = _clamp_int(payload.get("rating_stars"), 1, 5, 0)
    if rating_stars < 1 or rating_stars > 5:
        return {"ok": False, "error": "Veuillez choisir une note entre 1 et 5 étoiles."}
    nps_score = _clamp_int(payload.get("nps_score"), 0, 10, rating_stars * 2)
    reviewer_phone = wa_client.format_plus_phone(payload.get("reviewer_phone") or "") if payload.get("reviewer_phone") else ""
    reviewer_email = (payload.get("reviewer_email") or "").strip().lower()[:140]
    program_name = (payload.get("program_name") or "").strip()[:140]
    ref_code = (payload.get("ref_code") or "").strip()[:60]
    comment = (payload.get("comment") or "").strip()[:1200]
    consent_public = 1 if payload.get("consent_public") in (True, 1, "1", "true", "on", "yes") else 0

    is_public_ready = 1 if (rating_stars >= 4 and consent_public) else 0
    needs_attention = 1 if rating_stars <= 3 else 0
    routing = "promoter" if rating_stars >= 4 else "alert"
    now = _now()

    with db.get_conn() as conn:
        cid = None
        if reviewer_email:
            r = conn.execute(
                "SELECT id FROM contacts WHERE LOWER(email) = ? AND COALESCE(workspace_id, 1) = ?",
                (reviewer_email, ws_id),
            ).fetchone()
            if r:
                cid = int(r["id"])
        if cid is None and reviewer_phone:
            cid = wa_client.find_contact_id_by_phone(conn, reviewer_phone, workspace_id=ws_id)

        cur = conn.execute(
            """
            INSERT INTO client_reviews (
                workspace_id, contact_id, reviewer_name, reviewer_phone, reviewer_email,
                program_name, ref_code, rating_stars, nps_score, comment,
                consent_public, is_public_ready, needs_attention, resolved_at, resolved_note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?)
            """,
            (
                ws_id, cid, reviewer_name, reviewer_phone, reviewer_email,
                program_name, ref_code, rating_stars, nps_score, comment,
                consent_public, is_public_ready, needs_attention, now,
            ),
        )
        rid = int(cur.lastrowid)

        if cid:
            kind = "alert" if needs_attention else "review"
            prefix = "⚠️ ALERTE AVIS CLIENT" if needs_attention else "⭐ Avis Client Positif"
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, ?, ?, ?)",
                (cid, kind, f"{prefix} ({rating_stars}/5 · NPS {nps_score}/10) — {program_name} : {comment[:240]}", now),
            )

    return {
        "ok": True,
        "routing": routing,
        "review": {
            "id": rid,
            "reviewer_name": reviewer_name,
            "rating_stars": rating_stars,
            "nps_score": nps_score,
            "program_name": program_name,
            "comment": comment,
            "is_public_ready": is_public_ready,
            "needs_attention": needs_attention,
            "created_at": now,
        },
    }


def list_client_reviews(workspace_id: int = 1, limit: int = 60) -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM client_reviews WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT ?",
            (ws_id, max(1, min(int(limit or 60), 200))),
        ).fetchall()
    items = [dict(r) for r in rows]
    total = len(items)
    avg_stars = round(sum(int(i["rating_stars"]) for i in items) / total, 1) if total else 0.0
    promoters = sum(1 for i in items if int(i["nps_score"]) >= 9)
    detractors = sum(1 for i in items if int(i["nps_score"]) <= 6)
    nps = int(round(((promoters - detractors) / total) * 100)) if total else 0
    open_alerts = sum(1 for i in items if int(i["needs_attention"]) == 1 and not (i.get("resolved_at") or "").strip())
    return {
        "items": items,
        "summary": {
            "total": total,
            "avg_stars": avg_stars,
            "nps_score": nps,
            "promoters_count": promoters,
            "open_alerts_count": open_alerts,
            "public_testimonials": sum(1 for i in items if int(i["is_public_ready"]) == 1),
        },
    }


def resolve_review_alert(workspace_id: int, review_id: int, note: str = "") -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE client_reviews SET resolved_at = ?, resolved_note = ? WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (_now(), (note or "Traité par la Direction").strip()[:300], int(review_id), ws_id),
        )
    return {"ok": True}


# ==============================================================================
# LEVIER 5 — PROSPECTION B2B SECTORIELLE ZÉRO-SPAM (GOAFRICAONLINE)
# ==============================================================================


def build_sectoral_b2b_pitch(workspace_id: int, entry_id: int, public_base_url: str = "") -> Dict[str, Any]:
    ensure_schema()
    goafrica_hub.ensure_goafrica_schema()
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM b2b_directory WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(entry_id), ws_id),
        ).fetchone()
    if not row:
        return {"ok": False, "error": "Entreprise introuvable dans l'annuaire GoAfricaOnline."}
    entry = dict(row)
    offer = match_sector_offer(entry.get("sector_slug") or entry.get("sector_label") or "")
    base = _clean_base_url(public_base_url) or "https://web-production-c827d2f7.up.railway.app"
    q_params = urllib.parse.urlencode({
        "company": entry["company_name"],
        "sector": entry.get("sector_slug") or "",
        "country": entry.get("country") or "Togo",
    })
    audit_url = f"{base}/audit-entreprise?{q_params}"
    best_phone = entry.get("mobile_phone") or entry.get("phone") or ""
    city = entry.get("city") or ""
    country = entry.get("country") or "Togo"
    loc = f"{city}, {country}".strip(", ")

    ws_id_e = max(1, int(entry.get("workspace_id") or 1))
    ws_name_e = (db.get_workspace(ws_id_e).get("name") or ("MSF GROUP" if ws_id_e == 1 else "Notre équipe")).strip()
    addr_line = "\nAvédji Limousine, Lomé · Togo" if ws_id_e == 1 else ""
    whatsapp_pitch = (
        f"Bonjour la Direction de {entry['company_name']} 👋,\n\n"
        f"Nous accompagnons les acteurs du secteur *{entry['sector_label']}* ({loc}) "
        f"à {offer['diagnostic_angle']}.\n\n"
        f"Plutôt qu'une plaquette générique, nous mettons à votre disposition un "
        f"*Diagnostic Express gratuit (2 min)* qui génère immédiatement votre mini-rapport PDF "
        f"(score /100 + estimation des heures & FCFA économisés) :\n"
        f"👉 {audit_url}\n\n"
        f"Souhaitez-vous que je vous partage aussi notre *{offer['offer_title']}* ?\n"
        f"— {ws_name_e}"
    )

    email_subject = f"Diagnostic gratuit Anglais Pro & IA — {entry['company_name']} ({entry['sector_label']})"
    bullets = "\n".join(f"• {d}" for d in offer["deliverables"])
    email_body = (
        f"Bonjour l'équipe dirigeante de {entry['company_name']},\n\n"
        f"Au sein du secteur {entry['sector_label']} ({loc}), beaucoup d'entreprises souhaitent "
        f"résoudre le même défi : {offer['pain_point']}.\n\n"
        f"Chez {ws_name_e}, nous avons conçu une approche pragmatique dédiée à votre métier — "
        f"« {offer['offer_title']} » :\n{bullets}\n\n"
        f"Avant tout échange, vous pouvez réaliser gratuitement votre Diagnostic Express (2 minutes) "
        f"pour obtenir instantanément un mini-rapport PDF personnalisé (score de maturité /100 et estimation ROI) :\n"
        f"{audit_url}\n\n"
        f"Restant à votre écoute pour une restitution de 15 minutes à votre convenance.\n\n"
        f"Cordialement,\n"
        f"La Direction B2B — {ws_name_e}{addr_line}"
    )

    pkg_price = float(offer["package_price_fcfa"])
    audit_diag_price = 50000.0
    suggested_quote = {
        "title": f"{offer['offer_title']} — {entry['company_name']}",
        "items": [
            {"label": f"Diagnostic & Cadrage Métier ({offer['vertical']})", "qty": 1, "unit_price": audit_diag_price},
            {"label": offer["unit_label"], "qty": 1, "unit_price": pkg_price},
        ],
        "total_amount": audit_diag_price + pkg_price,
        "total_fmt": _fmt_fcfa(audit_diag_price + pkg_price),
    }

    digits = wa_client.normalize_digits(best_phone)
    wa_url = f"https://wa.me/{digits}?text={urllib.parse.quote(whatsapp_pitch)}" if digits else ""

    return {
        "ok": True,
        "entry": entry,
        "offer": offer,
        "audit_url": audit_url,
        "whatsapp_pitch": whatsapp_pitch,
        "wa_share_url": wa_url,
        "email_subject": email_subject,
        "email_body": email_body,
        "suggested_quote": suggested_quote,
    }


def create_sectoral_quote_from_goafrica(workspace_id: int, entry_id: int, public_base_url: str = "") -> Dict[str, Any]:
    pitch = build_sectoral_b2b_pitch(workspace_id, entry_id, public_base_url=public_base_url)
    if not pitch.get("ok"):
        return pitch
    entry = pitch["entry"]
    sq = pitch["suggested_quote"]
    offer = pitch["offer"]
    res = quotes_hub.create_quote(
        {
            "workspace_id": int(workspace_id or 1),
            "doc_type": "proforma",
            "contact_id": entry.get("contact_id"),
            "client_name": f"Direction {entry['company_name']}",
            "client_company": entry["company_name"],
            "client_phone": entry.get("mobile_phone") or entry.get("phone") or "",
            "client_email": entry.get("email") or "",
            "title": sq["title"],
            "items": sq["items"],
            "notes": (
                f"Offre sectorielle {offer['vertical']} — Livrables inclus : "
                + " | ".join(offer["deliverables"])
                + f". Diagnostic Express offert : {pitch['audit_url']}"
            ),
        }
    )
    if not res.get("ok"):
        return res
    q = res.get("quote") or {
        "id": res.get("id"),
        "quote_num": res.get("quote_num"),
        "total_amount": res.get("total_amount"),
    }
    base = _clean_base_url(public_base_url)
    q_url = f"{base}/quote/{q['id']}" if base else f"/quote/{q['id']}"
    return {"ok": True, "quote": q, "quote_url": q_url}


def get_value_hub_dashboard(workspace_id: int = 1, public_base_url: str = "") -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    audits = list_b2b_audits(ws_id, limit=25, public_base_url=public_base_url)
    portals = list_corporate_portals(ws_id, public_base_url=public_base_url)
    bulletins = list_parent_bulletins(ws_id, limit=25, public_base_url=public_base_url)
    rev_pack = list_client_reviews(ws_id, limit=30)
    return {
        "audits": audits,
        "portals": portals,
        "bulletins": bulletins,
        "reviews": rev_pack["items"],
        "reviews_summary": rev_pack["summary"],
        "summary": {
            "audits_count": len(audits),
            "portals_count": len(portals),
            "bulletins_count": len(bulletins),
            "avg_audit_score": int(round(sum(int(a["overall_score"]) for a in audits) / len(audits))) if audits else 0,
            "avg_stars": rev_pack["summary"]["avg_stars"],
            "nps_score": rev_pack["summary"]["nps_score"],
            "open_alerts": rev_pack["summary"]["open_alerts_count"],
        },
    }
