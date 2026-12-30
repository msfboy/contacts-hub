"""Automated Daily Morning Briefings & Evening Activity Reports (MSF GROUP).

Implements:
- Pre-seeded 9-member MSF GROUP Operational Plan (Lomé, Togo) from the official manual
- Customizable schedule (morning briefing, evening 18h report call, director recap)
- Weekday-aware task resolution + live CRM due contact_tasks integration
- Corporate inline-HTML Email + WhatsApp message builders with individual report links
- Public /rapport-equipe/<token> daily report submission + Assistante #1 12B cashbox verification
- Idempotent per-day dispatch engine hooked into the background scheduler
"""

import html as html_lib
import json
import secrets
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import db

_WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_WEEKDAY_FR = {
    0: "Lundi",
    1: "Mardi",
    2: "Mercredi",
    3: "Jeudi",
    4: "Vendredi",
    5: "Samedi",
    6: "Dimanche",
}
_MONTHS_FR = [
    "", "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]

MSF_DEFAULT_TEAM_BLUEPRINT: List[Dict[str, Any]] = [
    {
        "sort_order": 1,
        "role_key": "fondateur",
        "full_name": "Sylvestre (Fondateur)",
        "role_title": "1. Fondateur — Direction Stratégique & Closing VIP",
        "mission": "Autorité, Closing Grands Comptes (Executive 149 000 F & PME) et Contrôle financier.",
        "territory": "Direction Générale · Validation devis > 100 000 F & Grands Comptes",
        "priority_offers": "Executive Business English (149 000 F), Contrats PME (75–150 000 F), Closings VIP",
        "daily_tasks": [
            {"id": "f1", "time": "18:00", "label": "Vérifier le message « Clôture 18h » d'Assistante #1 + souches 12B & captures TMoney/Flooz", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "f2", "time": "18:30", "label": "Mener 1 à 2 tests oraux / appels closings chauds Grands Comptes", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "f3", "time": "19:00", "label": "Tourner 2 vidéos courtes (45s) face caméra (Mardi & Jeudi soir)", "days": ["tue", "thu"]},
            {"id": "f4", "time": "09:00", "label": "Animer la revue hebdomadaire (45 min) avec les 8 collaborateurs + RDV B2B stratégiques", "days": ["sat"]},
        ],
        "kpi_targets": "100 % contrôle caisse · 4–6 closings VIP/mois · 2 vidéos/semaine",
        "commission_rule": "Direction & Contrôle financier (Validation devis > 100 000 F)",
        "is_director": 1,
        "user_username": "admin",
    },
    {
        "sort_order": 2,
        "role_key": "pro_rh",
        "full_name": "Professionnel RH",
        "role_title": "2. Professionnel RH — Bras Droit Opérationnel & Réseau B2B",
        "mission": "Activer son réseau DRH/entreprises + Manager les 5 commerciaux sur le terrain.",
        "territory": "Réseau DRH & Directions d'entreprises · Supervision des 5 commerciaux",
        "priority_offers": "Executive 149 000 F, Intra-entreprise 50 000 F, Audit PME 75–150 000 F",
        "daily_tasks": [
            {"id": "rh1", "time": "08:30", "label": "Animer le briefing de 08h30 avec les 5 commerciaux (objectifs chiffrés du jour)", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "rh2", "time": "09:30", "label": "Contacter 5 DRH / dirigeants de son réseau (Executive 149k, Intra 50k, Audit PME)", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "rh3", "time": "14:00", "label": "Accompagner 1 commercial sur ses gros rendez-vous B2B/DRH", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "rh4", "time": "17:45", "label": "Faire le point terrain 17h45 avec les 5 commerciaux avant clôture", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "rh5", "time": "09:00", "label": "Participer à la revue hebdomadaire Direction (Samedi 09h00)", "days": ["sat"]},
        ],
        "kpi_targets": "25 décideurs RH/sem. · 6 RDV B2B/sem. · 1–2 contrats B2B/mois · Suivi 5 commerciaux",
        "commission_rule": "12 % sur ventes de son réseau propre + 2 % bonus sur CA des 5 commerciaux (rapport hebdo tenu)",
        "is_director": 1,
    },
    {
        "sort_order": 3,
        "role_key": "assistante_1",
        "full_name": "Assistante #1",
        "role_title": "3. Assistante #1 — Accueil Avédji, Closing WhatsApp & Caisse 12B",
        "mission": "Convertir tous les messages entrants et gérer accueil + caisse Avédji.",
        "territory": "Centre Avédji Limousine · WhatsApp Officiel & Caisse 12B",
        "priority_offers": "Tests de niveau gratuits, Bootcamp, Formations, Encaissements officiels (reçu 12B)",
        "daily_tasks": [
            {"id": "a1_1", "time": "08:30", "label": "Publier 4 statuts WhatsApp (preuve sociale, offre du jour, conseil, coulisses)", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "a1_2", "time": "09:00", "label": "Répondre à tous les messages WhatsApp entrants en moins de 15 minutes (continu)", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "a1_3", "time": "10:00", "label": "Session matin 10h : effectuer 15 relances CRM (J+1 / J+3 / J+7) + 5 appels tièdes", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "a1_4", "time": "15:00", "label": "Session après-midi 15h : compléter les relances CRM + 5 appels de confirmation RDV", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "a1_5", "time": "18:00", "label": "Clôture 18h00 : Journal de caisse, photo souches 12B + captures TMoney/Flooz au Fondateur", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
        ],
        "kpi_targets": "Réponse < 15 min · 25 relances/jour · 4 à 6 RDV/tests/jour · Caisse 100 % juste",
        "commission_rule": "Prime collective de palier (+15 000 F dès 1M CA, +30 000 F dès 2M CA) si réponse < 15 min & caisse exacte",
    },
    {
        "sort_order": 4,
        "role_key": "assistante_2",
        "full_name": "Assistante #2",
        "role_title": "4. Assistante #2 — Digital, Contenu, Logistique & Réseau CBA",
        "mission": "Générer le flux de clics en ligne + gérer salles, devis & réseau ambassadeurs CBA.",
        "territory": "Réseaux Sociaux (FB, LinkedIn, TikTok, Shorts), Salles & Groupe CBA 500",
        "priority_offers": "Contenu viral 3D Zéro Blocage / Reels 30F/30G, Devis 12C, Recrutement CBA",
        "daily_tasks": [
            {"id": "a2_1", "time": "08:30", "label": "Poster 1 contenu/j (FB, LinkedIn, TikTok, Shorts : affiches, Reels, 3D Zéro Blocage)", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "a2_2", "time": "10:00", "label": "Publier l'offre du jour dans 5 à 10 groupes locaux ciblés (30 groupes/sem.)", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "a2_3", "time": "11:30", "label": "Préparer les devis/factures 12C, planning des tests gratuits & disponibilité des salles", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "a2_4", "time": "16:00", "label": "Animer le groupe Ambassadeurs CBA (scripts, supports, classement ventes)", "days": ["mon", "wed", "sat"]},
        ],
        "kpi_targets": "1 post/j + 30 groupes/sem. · 50–80 leads WhatsApp/sem. · 20+ CBA actifs",
        "commission_rule": "Prime collective de palier (+15 000 F dès 1M CA, +30 000 F dès 2M CA) si posts tenus",
    },
    {
        "sort_order": 5,
        "role_key": "commercial_1",
        "full_name": "Commercial #1 (Proximité Centre)",
        "role_title": "5. Commercial #1 — Territoire Proximité Centre",
        "mission": "Prospection terrain intensive commerces & actifs autour du siège (zéro chevauchement).",
        "territory": "Avédji Limousine, Carrefour Adroukpapé, Totsi, Casablanca",
        "priority_offers": "Bootcamp (10–25k), Bureautique (30k), Zéro Blocage (5k), Kid Program, Services Pôle 2",
        "daily_tasks": [
            {"id": "c1_1", "time": "08:30", "label": "Briefing matin 08h30 avec le Pro RH & récupération des plaquettes 10", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "c1_2", "time": "09:00", "label": "Effectuer 15 visites commerces & actifs sur Avédji Limousine / Adroukpapé / Totsi / Casablanca", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "c1_3", "time": "15:30", "label": "Enregistrer les prospects dans le CRM + relancer avec le lien ?rep= personnel", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "c1_4", "time": "17:45", "label": "Point terrain 17h45 avec le Pro RH & envoi du rapport du soir", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
        ],
        "kpi_targets": "60 contacts qualifiés/sem. · 8 RDV/sem. · 150 000+ F CA/mois",
        "commission_rule": "10 % du montant encaissé sur compte MSF GROUP (12 % au-delà de 300 000 F/mois) — Reçu 12B obligatoire",
    },
    {
        "sort_order": 6,
        "role_key": "commercial_2",
        "full_name": "Commercial #2 (Nord — Agoè)",
        "role_title": "6. Commercial #2 — Territoire Nord (Grand Agoè)",
        "mission": "Développement PME, catalogues et établissements scolaires privés de la zone Nord.",
        "territory": "Agoè-Nyivé, Sogbossito, Adidogomé, Légbassito",
        "priority_offers": "Écoles privées (Robotic 40k, Kid), PME (Catalogues, IA Quotidien 30k), Anglais (35k)",
        "daily_tasks": [
            {"id": "c2_1", "time": "08:30", "label": "Briefing matin 08h30 avec le Pro RH", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "c2_2", "time": "09:00", "label": "15 visites PME & commerces sur Agoè-Nyivé / Sogbossito / Adidogomé / Légbassito", "days": ["mon", "wed", "fri"]},
            {"id": "c2_3", "time": "09:00", "label": "Journée Écoles (Mardi/Jeudi) : 15 visites d'écoles privées (Robotic 40k & Kid Program)", "days": ["tue", "thu"]},
            {"id": "c2_4", "time": "16:30", "label": "Relances prospects + point terrain 17h45 avec le Pro RH", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
        ],
        "kpi_targets": "60 contacts qualifiés/sem. · 8 RDV/sem. · 150 000+ F CA/mois",
        "commission_rule": "10 % du montant encaissé sur compte MSF GROUP (12 % au-delà de 300 000 F/mois) — Reçu 12B obligatoire",
    },
    {
        "sort_order": 7,
        "role_key": "commercial_3",
        "full_name": "Commercial #3 (B2B & Cadres)",
        "role_title": "7. Commercial #3 — Territoire B2B, Banques & Quartier Administratif",
        "mission": "Dépôt de dossiers Direction & prise de rendez-vous Grands Comptes en binôme avec le Pro RH.",
        "territory": "Centre-ville, Tokoin, Bd du 13 Janvier, Quartier Administratif",
        "priority_offers": "Executive Business English (149 000 F), Anglais Entreprises (50k), Pôle 3 PME (75–150k)",
        "daily_tasks": [
            {"id": "c3_1", "time": "08:30", "label": "Briefing 08h30 & coordination binôme avec le Pro RH", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "c3_2", "time": "09:30", "label": "10 dépôts de plaquettes / courriers Direction (Centre-ville, Tokoin, Bd 13 Janvier, Admin.)", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "c3_3", "time": "14:30", "label": "Relances téléphoniques/WhatsApp des décideurs B2B + confirmation RDV pour Pro RH/Fondateur", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "c3_4", "time": "17:45", "label": "Point 17h45 avec le Pro RH & soumission du rapport du soir", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
        ],
        "kpi_targets": "40 décideurs/sem. · 5 RDV B2B/sem. · 300 000+ F CA/mois",
        "commission_rule": "10 % du montant encaissé sur compte MSF GROUP (12 % au-delà de 300 000 F/mois) — Reçu 12B obligatoire",
    },
    {
        "sort_order": 8,
        "role_key": "commercial_4",
        "full_name": "Commercial #4 (Campus & Jeunes)",
        "role_title": "8. Commercial #4 — Territoire Campus Universitaires & Jeunes",
        "mission": "Acquisition massive étudiants, vente directe Zéro Blocage / Bootcamp & recrutement CBA campus.",
        "territory": "UL, ESGIS, IAI, Formatec, IUT & résidences étudiantes",
        "priority_offers": "Program Aspire (30k), Ateliers Étudiants (20k), Bootcamp (10k), Zéro Blocage (5k) + Recrutement CBA",
        "daily_tasks": [
            {"id": "c4_1", "time": "08:30", "label": "Briefing 08h30 + récupération flyers Bootcamp & livres Zéro Blocage", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "c4_2", "time": "09:30", "label": "Présence campus aux pauses (UL, ESGIS, IAI, Formatec, IUT) + capture de 25 leads/jour", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "c4_3", "time": "13:00", "label": "Présentation aux bureaux d'étudiants & recrutement d'ambassadeurs CBA campus", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "c4_4", "time": "17:45", "label": "Relance WhatsApp inscrits/CBA + point terrain 17h45 avec le Pro RH", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
        ],
        "kpi_targets": "25 leads/jour · 12 inscrits ou ventes livres/sem. · 180 000+ F CA/mois",
        "commission_rule": "10 % du montant encaissé sur compte MSF GROUP (12 % au-delà de 300 000 F/mois) — Reçu 12B obligatoire",
    },
    {
        "sort_order": 9,
        "role_key": "commercial_5",
        "full_name": "Commercial #5 (Digital & Groupes)",
        "role_title": "9. Commercial #5 — Territoire Digital, Associations & Diaspora",
        "mission": "Prospection ciblée LinkedIn / Facebook & interventions dans les associations, coopératives et ONG.",
        "territory": "LinkedIn, Facebook (hors Avédji), Associations, Coopératives, Églises, ONG",
        "priority_offers": "Executive Business English (149k), Prépa TOEFL/IELTS (45k), Traduction (50k), Packs CV/LinkedIn",
        "daily_tasks": [
            {"id": "c5_1", "time": "08:30", "label": "Briefing 08h30 & préparation des séquences personnalisées", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
            {"id": "c5_2", "time": "09:30", "label": "Envoyer 25 messages personnalisés LinkedIn / WhatsApp ciblés (cadres, ONG, certifications)", "days": ["mon", "tue", "wed", "thu", "fri"]},
            {"id": "c5_3", "time": "14:30", "label": "Préparer ou réaliser 3 interventions associations / coopératives / églises de la semaine", "days": ["mon", "wed", "fri", "sat"]},
            {"id": "c5_4", "time": "17:45", "label": "Relances prospects digital + point 17h45 avec le Pro RH", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]},
        ],
        "kpi_targets": "100 contacts/sem. · 6 tests gratuits/sem. · 250 000+ F CA/mois",
        "commission_rule": "10 % du montant encaissé sur compte MSF GROUP (12 % au-delà de 300 000 F/mois) — Reçu 12B obligatoire",
    },
]


def _public_base(workspace_id: int = 1) -> str:
    ws = db.get_workspace(workspace_id)
    base = (ws.get("public_base_url") or "").strip().rstrip("/")
    if base.startswith(("http://", "https://")) and "127.0.0.1" not in base and "localhost" not in base:
        return base
    return "https://web-production-c827d2f7.up.railway.app"


def _local_now(workspace_id: int = 1) -> datetime:
    cfg = get_schedule_config(workspace_id)
    tz_h = int(cfg.get("tz_offset", 0) or 0)
    return datetime.utcnow() + timedelta(hours=tz_h)


def _format_date_fr(date_str: str) -> str:
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        return f"{_WEEKDAY_FR[dt.weekday()]} {dt.day} {_MONTHS_FR[dt.month]} {dt.year}"
    except Exception:
        return date_str


def _to_skey(workspace_id: int, key: str) -> str:
    ws_id = max(1, int(workspace_id or 1))
    return key if ws_id == 1 else f"ws_{ws_id}:{key}"


def get_schedule_config(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    base_keys = (
        "team_ops_enabled", "team_ops_morning_time", "team_ops_evening_time",
        "team_ops_recap_time", "team_ops_active_days", "team_ops_tz_offset",
    )
    mapped = {_to_skey(ws_id, k): k for k in base_keys}
    with db.get_conn() as conn:
        raw_rows = {
            r["key"]: r["value"]
            for r in conn.execute(
                f"SELECT key, value FROM app_settings WHERE key IN ({','.join('?' for _ in mapped)})",
                tuple(mapped.keys()),
            ).fetchall()
        }
    rows = {mapped[k]: v for k, v in raw_rows.items() if k in mapped}
    return {
        "enabled": rows.get("team_ops_enabled") == "1",
        "morning_time": rows.get("team_ops_morning_time") or "07:45",
        "evening_time": rows.get("team_ops_evening_time") or "17:45",
        "recap_time": rows.get("team_ops_recap_time") or "18:30",
        "active_days": rows.get("team_ops_active_days") or "mon,tue,wed,thu,fri,sat",
        "tz_offset": int(rows.get("team_ops_tz_offset") or 0),
    }


def save_schedule_config(data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    def _clean_hhmm(v: str, default: str) -> str:
        s = (v or "").strip()
        if len(s) == 5 and s[2] == ":" and s[:2].isdigit() and s[3:].isdigit():
            h, m = int(s[:2]), int(s[3:])
            if 0 <= h <= 23 and 0 <= m <= 59:
                return f"{h:02d}:{m:02d}"
        return default

    days_raw = [d.strip().lower() for d in str(data.get("active_days") or "mon,tue,wed,thu,fri,sat").split(",") if d.strip().lower() in _WEEKDAY_KEYS]
    if not days_raw:
        days_raw = ["mon", "tue", "wed", "thu", "fri", "sat"]
    try:
        tz_off = max(-12, min(14, int(data.get("tz_offset", 0) or 0)))
    except (TypeError, ValueError):
        tz_off = 0

    pairs = [
        (_to_skey(ws_id, "team_ops_enabled"), "1" if data.get("enabled") else "0"),
        (_to_skey(ws_id, "team_ops_morning_time"), _clean_hhmm(data.get("morning_time"), "07:45")),
        (_to_skey(ws_id, "team_ops_evening_time"), _clean_hhmm(data.get("evening_time"), "17:45")),
        (_to_skey(ws_id, "team_ops_recap_time"), _clean_hhmm(data.get("recap_time"), "18:30")),
        (_to_skey(ws_id, "team_ops_active_days"), ",".join(days_raw)),
        (_to_skey(ws_id, "team_ops_tz_offset"), str(tz_off)),
    ]
    with db.get_conn() as conn:
        for k, v in pairs:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, v),
            )
    return get_schedule_config(ws_id)


def _parse_tasks_json(raw: str) -> List[Dict[str, Any]]:
    try:
        arr = json.loads(raw or "[]")
        if isinstance(arr, list):
            return arr
    except Exception:
        pass
    return []


def _enrich_member_dict(row: Any) -> Dict[str, Any]:
    d = dict(row)
    d["daily_tasks"] = _parse_tasks_json(d.get("daily_tasks_json") or "[]")
    return d


def ensure_default_team_seeded(workspace_id: int = 1, reset: bool = False) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    if ws_id != 1:
        return {"seeded": 0, "updated": 0, "total": 0}
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        existing_cnt = conn.execute(
            "SELECT COUNT(*) FROM team_ops_members WHERE COALESCE(workspace_id, 1) = ?",
            (ws_id,),
        ).fetchone()[0]
        if existing_cnt > 0 and not reset:
            return {"seeded": 0, "total": existing_cnt}

        existing_by_role = {
            r["role_key"]: dict(r)
            for r in conn.execute(
                "SELECT * FROM team_ops_members WHERE COALESCE(workspace_id, 1) = ?",
                (ws_id,),
            ).fetchall()
        }
        users = [
            dict(u)
            for u in conn.execute(
                "SELECT username, display_name, email, phone, role FROM users WHERE COALESCE(workspace_id, 1) = ?",
                (ws_id,),
            ).fetchall()
        ]
        admin_user = next((u for u in users if (u.get("role") or "") == "admin"), None)

        inserted = 0
        updated = 0
        for item in MSF_DEFAULT_TEAM_BLUEPRINT:
            rk = item["role_key"]
            ex = existing_by_role.get(rk)
            uname = item.get("user_username") or ""
            matched_u = None
            if uname:
                matched_u = next((u for u in users if u["username"].lower() == uname.lower()), None)
            if not matched_u and rk == "fondateur":
                matched_u = admin_user
                if matched_u:
                    uname = matched_u["username"]

            tasks_json = json.dumps(item["daily_tasks"], ensure_ascii=False)
            if ex:
                conn.execute(
                    """
                    UPDATE team_ops_members SET
                        full_name = CASE WHEN full_name = '' THEN ? ELSE full_name END,
                        role_title = ?, mission = ?, territory = ?, priority_offers = ?,
                        daily_tasks_json = ?, kpi_targets = ?, commission_rule = ?,
                        is_director = ?, sort_order = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        item["full_name"], item["role_title"], item["mission"],
                        item["territory"], item["priority_offers"], tasks_json,
                        item["kpi_targets"], item["commission_rule"],
                        int(item.get("is_director", 0)), int(item["sort_order"]),
                        now, ex["id"],
                    ),
                )
                updated += 1
            else:
                token = secrets.token_urlsafe(18)
                em = (matched_u.get("email") or "").strip().lower() if matched_u else ""
                ph = db.sanitize_phone(matched_u.get("phone") or "") if matched_u else ""
                conn.execute(
                    """
                    INSERT INTO team_ops_members (
                        workspace_id, user_username, full_name, role_key, role_title,
                        mission, territory, priority_offers, daily_tasks_json,
                        kpi_targets, commission_rule, email, phone, channels,
                        report_token, is_director, is_active, sort_order, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'both', ?, ?, 1, ?, ?, ?)
                    """,
                    (
                        ws_id, uname, item["full_name"], rk, item["role_title"],
                        item["mission"], item["territory"], item["priority_offers"], tasks_json,
                        item["kpi_targets"], item["commission_rule"], em, ph,
                        token, int(item.get("is_director", 0)), int(item["sort_order"]),
                        now, now,
                    ),
                )
                inserted += 1

    return {"seeded": inserted, "updated": updated, "total": len(MSF_DEFAULT_TEAM_BLUEPRINT)}


def list_members(workspace_id: int = 1, active_only: bool = False) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ensure_default_team_seeded(ws_id, reset=False)
    where = "WHERE COALESCE(workspace_id, 1) = ?"
    if active_only:
        where += " AND is_active = 1"
    with db.get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM team_ops_members {where} ORDER BY sort_order ASC, id ASC",
            (ws_id,),
        ).fetchall()
    return [_enrich_member_dict(r) for r in rows]


def get_member(member_id: int, workspace_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    with db.get_conn() as conn:
        if workspace_id is not None:
            row = conn.execute(
                "SELECT * FROM team_ops_members WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(member_id), int(workspace_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM team_ops_members WHERE id = ?", (int(member_id),)).fetchone()
    return _enrich_member_dict(row) if row else None


def get_member_by_token(token: str) -> Optional[Dict[str, Any]]:
    tok = (token or "").strip()
    if not tok:
        return None
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM team_ops_members WHERE report_token = ?", (tok,)).fetchone()
    return _enrich_member_dict(row) if row else None


def save_member(workspace_id: int, data: Dict[str, Any], member_id: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    existing = get_member(int(member_id), ws_id) if member_id else None
    if member_id and not existing:
        return {"ok": False, "error": "Membre introuvable."}

    merged = dict(existing or {})
    merged.update(data or {})
    full_name = (merged.get("full_name") or "").strip()
    if not full_name:
        return {"ok": False, "error": "Le nom du membre est requis."}

    role_title = (merged.get("role_title") or "Collaborateur MSF GROUP").strip()
    role_key = (merged.get("role_key") or "custom").strip() or "custom"
    email = (merged.get("email") or "").strip().lower()
    phone = db.sanitize_phone(merged.get("phone") or "")
    channels = (merged.get("channels") or "both").strip().lower()
    if channels not in ("both", "whatsapp", "email", "none"):
        channels = "both"

    raw_tasks = merged.get("daily_tasks") if "daily_tasks" in merged else (existing.get("daily_tasks") if existing else [])
    if isinstance(raw_tasks, str):
        lines = [ln.strip() for ln in raw_tasks.splitlines() if ln.strip()]
        clean_tasks = []
        for idx, ln in enumerate(lines, start=1):
            t_time = "09:00"
            lbl = ln
            if len(ln) >= 6 and ln[:2].isdigit() and ln[2] == ":" and ln[3:5].isdigit():
                t_time = ln[:5]
                lbl = ln[5:].lstrip(" -–·:")
            clean_tasks.append({"id": f"t_{idx}", "time": t_time, "label": lbl or ln, "days": ["mon", "tue", "wed", "thu", "fri", "sat"]})
    elif isinstance(raw_tasks, list):
        clean_tasks = raw_tasks
    else:
        clean_tasks = []

    now = datetime.now().isoformat(timespec="seconds")
    tasks_json = json.dumps(clean_tasks, ensure_ascii=False)

    with db.get_conn() as conn:
        if member_id:
            cur = conn.execute(
                """
                UPDATE team_ops_members SET
                    user_username = ?, full_name = ?, role_key = ?, role_title = ?,
                    mission = ?, territory = ?, priority_offers = ?, daily_tasks_json = ?,
                    kpi_targets = ?, commission_rule = ?, email = ?, phone = ?, channels = ?,
                    is_director = ?, is_active = ?, sort_order = ?, updated_at = ?
                WHERE id = ? AND COALESCE(workspace_id, 1) = ?
                """,
                (
                    (merged.get("user_username") or "").strip(),
                    full_name, role_key, role_title,
                    (merged.get("mission") or "").strip(),
                    (merged.get("territory") or "").strip(),
                    (merged.get("priority_offers") or "").strip(),
                    tasks_json,
                    (merged.get("kpi_targets") or "").strip(),
                    (merged.get("commission_rule") or "").strip(),
                    email, phone, channels,
                    1 if merged.get("is_director") else 0,
                    1 if merged.get("is_active", True) else 0,
                    int(merged.get("sort_order") or 50),
                    now, int(member_id), ws_id,
                ),
            )
            if cur.rowcount == 0:
                return {"ok": False, "error": "Membre introuvable."}
            mid = int(member_id)
        else:
            tok = secrets.token_urlsafe(18)
            cur = conn.execute(
                """
                INSERT INTO team_ops_members (
                    workspace_id, user_username, full_name, role_key, role_title,
                    mission, territory, priority_offers, daily_tasks_json,
                    kpi_targets, commission_rule, email, phone, channels,
                    report_token, is_director, is_active, sort_order, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ws_id, (data.get("user_username") or "").strip(), full_name, role_key, role_title,
                    (data.get("mission") or "").strip(),
                    (data.get("territory") or "").strip(),
                    (data.get("priority_offers") or "").strip(),
                    tasks_json,
                    (data.get("kpi_targets") or "").strip(),
                    (data.get("commission_rule") or "").strip(),
                    email, phone, channels, tok,
                    1 if data.get("is_director") else 0,
                    1 if data.get("is_active", True) else 0,
                    int(data.get("sort_order") or 50),
                    now, now,
                ),
            )
            mid = int(cur.lastrowid or 0)
    return {"ok": True, "member": get_member(mid, ws_id)}


def delete_member(workspace_id: int, member_id: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM team_ops_members WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(member_id), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


def get_tasks_for_member_on_date(member: Dict[str, Any], target_date: str) -> List[Dict[str, Any]]:
    try:
        dt = datetime.strptime(target_date, "%Y-%m-%d")
        day_key = _WEEKDAY_KEYS[dt.weekday()]
    except Exception:
        day_key = "mon"

    tasks: List[Dict[str, Any]] = []
    for idx, t in enumerate(member.get("daily_tasks") or [], start=1):
        days = [str(d).lower() for d in (t.get("days") or _WEEKDAY_KEYS[:6])]
        if day_key in days:
            tasks.append({
                "id": str(t.get("id") or f"task_{idx}"),
                "time": str(t.get("time") or "09:00"),
                "label": str(t.get("label") or "").strip(),
                "source": "plan",
            })

    # Add open CRM contact_tasks due today/overdue for contacts assigned to this rep
    uname = (member.get("user_username") or "").strip()
    if uname:
        with db.get_conn() as conn:
            rows = conn.execute(
                """
                SELECT ct.id, ct.title, ct.due_date, c.full_name AS cname, c.phone AS cphone
                FROM contact_tasks ct
                JOIN contacts c ON c.id = ct.contact_id
                WHERE ct.done = 0 AND LOWER(COALESCE(c.assigned_to, '')) = LOWER(?)
                  AND ct.due_date <= ?
                ORDER BY ct.due_date ASC LIMIT 5
                """,
                (uname, target_date),
            ).fetchall()
        for r in rows:
            who = (r["cname"] or r["cphone"] or "Prospect").strip()
            tasks.append({
                "id": f"crm_{r['id']}",
                "time": "CRM",
                "label": f"[CRM · {who}] {r['title']}",
                "source": "crm",
            })
    return tasks


# ==============================================================================
# CORPORATE HTML EMAIL & WHATSAPP BRIEFING BUILDERS
# ==============================================================================


def _corporate_email_shell(title: str, subtitle: str, body_inner: str, ws: Dict[str, Any], footer_note: str = "") -> str:
    ws_name = html_lib.escape(ws.get("name") or "MSF GROUP")
    return f"""<div style="margin:0;padding:24px 12px;background:#f1f5f9;font-family:'Segoe UI',Arial,Helvetica,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:660px;margin:0 auto;background:#ffffff;border-radius:14px;overflow:hidden;border:1px solid #cbd5e1;box-shadow:0 8px 24px rgba(15,23,42,0.08);">
    <tr>
      <td style="background:linear-gradient(135deg,#0f172a 0%,#006e89 100%);padding:24px 28px;color:#ffffff;">
        <div style="font-size:11px;letter-spacing:1.6px;text-transform:uppercase;color:#93c5fd;font-weight:700;">{ws_name} · PLAN D'ACTION OFFICIEL</div>
        <h1 style="margin:6px 0 4px;font-size:21px;line-height:1.3;color:#ffffff;font-weight:800;">{html_lib.escape(title)}</h1>
        <div style="font-size:13px;color:#e0f2fe;">{html_lib.escape(subtitle)}</div>
      </td>
    </tr>
    <tr>
      <td style="padding:24px 28px;">
        {body_inner}
      </td>
    </tr>
    <tr>
      <td style="background:#f8fafc;padding:14px 28px;border-top:1px solid #e2e8f0;font-size:11.5px;color:#64748b;line-height:1.5;">
        {footer_note or "🛡️ Règle Caisse MSF GROUP : Tout encaissement passe obligatoirement par Assistante #1 (reçu numéroté 12B) ou les comptes officiels TMoney / Flooz / Banque."}
      </td>
    </tr>
  </table>
</div>"""


def build_morning_briefing(member: Dict[str, Any], target_date: str, base_url: Optional[str] = None) -> Dict[str, str]:
    ws_id = int(member.get("workspace_id") or 1)
    ws = db.get_workspace(ws_id)
    pub = (base_url or _public_base(ws_id)).rstrip("/")
    report_url = f"{pub}/rapport-equipe/{member['report_token']}"
    date_fr = _format_date_fr(target_date)
    tasks = get_tasks_for_member_on_date(member, target_date)

    first_name = (member.get("full_name") or "").split(" ")[0]
    subject = f"[{ws.get('name') or 'MSF GROUP'}] Feuille de Route du Jour — {date_fr} · {member['full_name']}"

    tasks_rows = "".join(
        f"""<tr>
          <td style="padding:9px 10px;border-bottom:1px solid #e2e8f0;width:64px;font-weight:700;color:#006e89;font-size:12.5px;vertical-align:top;">{html_lib.escape(t['time'])}</td>
          <td style="padding:9px 10px;border-bottom:1px solid #e2e8f0;font-size:13.5px;color:#1e293b;line-height:1.45;">
            <strong>{idx}.</strong> {html_lib.escape(t['label'])}
          </td>
        </tr>"""
        for idx, t in enumerate(tasks, start=1)
    ) or '<tr><td colspan="2" style="padding:12px;color:#64748b;">Aucune tâche spécifique planifiée ce jour (suivi CRM continu).</td></tr>'

    body_inner = f"""
      <p style="margin:0 0 14px;font-size:14.5px;line-height:1.5;">Bonjour <strong>{html_lib.escape(first_name)}</strong>,<br/>Voici votre feuille de route officielle pour aujourd'hui <strong>{html_lib.escape(date_fr)}</strong>.</p>
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;margin-bottom:18px;">
        <tr><td style="padding:12px 14px;font-size:12.5px;line-height:1.6;">
          <div><strong>Poste :</strong> {html_lib.escape(member.get('role_title') or '')}</div>
          {f"<div><strong>Mission :</strong> {html_lib.escape(member['mission'])}</div>" if member.get('mission') else ""}
          {f"<div><strong>Territoire / Périmètre :</strong> {html_lib.escape(member['territory'])}</div>" if member.get('territory') else ""}
          {f"<div><strong>Offres prioritaires :</strong> <span style='color:#006e89;font-weight:600;'>{html_lib.escape(member['priority_offers'])}</span></div>" if member.get('priority_offers') else ""}
        </td></tr>
      </table>

      <h3 style="margin:0 0 8px;font-size:14px;text-transform:uppercase;letter-spacing:0.6px;color:#0f172a;">✅ Actions &amp; Routines du Jour ({len(tasks)})</h3>
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border:1px solid #e2e8f0;border-radius:10px;border-collapse:collapse;margin-bottom:18px;">
        {tasks_rows}
      </table>

      {f'<div style="background:#ecfdf5;border:1px solid #a7f3d0;border-radius:10px;padding:12px 14px;margin-bottom:18px;font-size:13px;color:#065f46;"><strong>🎯 Objectifs &amp; KPI Cibles :</strong><br/>{html_lib.escape(member["kpi_targets"])}</div>' if member.get('kpi_targets') else ''}

      {f'<div style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:10px;padding:11px 14px;margin-bottom:20px;font-size:12.5px;color:#1e3a8a;"><strong>💰 Règle Rémunération :</strong> {html_lib.escape(member["commission_rule"])}</div>' if member.get('commission_rule') else ''}

      <div style="text-align:center;margin:22px 0 8px;">
        <a href="{html_lib.escape(report_url)}" style="display:inline-block;padding:13px 26px;background:linear-gradient(135deg,#0f172a,#006e89);color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;border-radius:10px;">
          📋 Ouvrir &amp; Soumettre mon Rapport ce soir (18h)
        </a>
      </div>
    """

    html_email = _corporate_email_shell(
        title=f"Briefing Matin — {member['full_name']}",
        subtitle=f"{date_fr} · {member.get('role_title') or 'Équipe MSF GROUP'}",
        body_inner=body_inner,
        ws=ws,
    )

    wa_lines = [
        f"☀️ *MSF GROUP — FEUILLE DE ROUTE DU JOUR*",
        f"📅 *{date_fr}*",
        f"👤 *{member['full_name']}* — {member.get('role_title') or ''}",
    ]
    if member.get("territory"):
        wa_lines.append(f"📍 *Périmètre :* {member['territory']}")
    if member.get("priority_offers"):
        wa_lines.append(f"🎯 *Offres :* {member['priority_offers']}")
    wa_lines.append("")
    wa_lines.append(f"✅ *VOS ACTIONS AUJOURD'HUI ({len(tasks)}) :*")
    for idx, t in enumerate(tasks, start=1):
        wa_lines.append(f"{idx}. [{t['time']}] {t['label']}")
    if member.get("kpi_targets"):
        wa_lines.append("")
        wa_lines.append(f"📊 *KPI Cibles :* {member['kpi_targets']}")
    wa_lines.append("")
    wa_lines.append(f"🌆 *Lien Rapport du Soir (Clôture 18h) :*\n{report_url}")
    wa_lines.append("🛡️ _Rappel 12B : Tout encaissement passe par Assistante #1 ou compte officiel MSF._")

    return {"subject": subject, "html": html_email, "whatsapp": "\n".join(wa_lines), "report_url": report_url}


def build_evening_prompt(member: Dict[str, Any], target_date: str, base_url: Optional[str] = None) -> Dict[str, str]:
    ws_id = int(member.get("workspace_id") or 1)
    ws = db.get_workspace(ws_id)
    pub = (base_url or _public_base(ws_id)).rstrip("/")
    report_url = f"{pub}/rapport-equipe/{member['report_token']}"
    date_fr = _format_date_fr(target_date)
    first_name = (member.get("full_name") or "").split(" ")[0]
    is_cash = member.get("role_key") == "assistante_1"

    subject = f"[{ws.get('name') or 'MSF GROUP'}] Clôture 18h — Votre Rapport d'Activité ({date_fr})"
    extra_caisse = (
        '<div style="background:#fef3c7;border:1px solid #f59e0b;border-radius:10px;padding:12px 14px;margin-bottom:16px;font-size:13px;color:#92400e;">'
        '<strong>🏦 Clôture Caisse Obligatoire (Assistante #1) :</strong> Renseignez le nombre de reçus 12B émis, '
        'le montant espèces en caisse, le total TMoney / Flooz et préparez les captures pour le Fondateur.'
        '</div>'
        if is_cash else ""
    )

    body_inner = f"""
      <p style="margin:0 0 14px;font-size:14.5px;line-height:1.5;">Bonsoir <strong>{html_lib.escape(first_name)}</strong>,<br/>
      La journée du <strong>{html_lib.escape(date_fr)}</strong> arrive à clôture (18h00). Merci de soumettre en 1 minute votre bilan d'activité du jour.</p>
      {extra_caisse}
      <ul style="margin:0 0 20px;padding-left:20px;font-size:13.5px;color:#334155;line-height:1.7;">
        <li>Cochez vos tâches accomplies aujourd'hui</li>
        <li>Indiquez vos chiffres : contacts qualifiés, RDV obtenus, ventes conclues</li>
        <li>Signalez tout blocage ou besoin d'appui pour demain</li>
      </ul>
      <div style="text-align:center;margin:18px 0 8px;">
        <a href="{html_lib.escape(report_url)}" style="display:inline-block;padding:14px 28px;background:linear-gradient(135deg,#059669,#006e89);color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;border-radius:10px;">
          📊 Remplir mon Rapport du Soir maintenant
        </a>
      </div>
    """

    html_email = _corporate_email_shell(
        title=f"Demande de Rapport — Clôture 18h00",
        subtitle=f"{date_fr} · {member['full_name']}",
        body_inner=body_inner,
        ws=ws,
    )

    wa_text = (
        f"🌆 *MSF GROUP — CLÔTURE 18h00*\n"
        f"Bonsoir *{first_name}*,\n"
        f"Merci de valider votre bilan du jour (*{date_fr}*) en 1 minute :\n"
        + ("• Caisse du jour, reçus 12B & totaux TMoney/Flooz\n" if is_cash else "")
        + "• Tâches cochées + Nb contacts, RDV et ventes\n"
        + "• Points réussis & blocages éventuels\n\n"
        + f"👉 *Soumettre ici :*\n{report_url}"
    )
    return {"subject": subject, "html": html_email, "whatsapp": wa_text, "report_url": report_url}


# ==============================================================================
# REPORTS, DIRECTOR RECAP & DISPATCH ENGINE
# ==============================================================================


def submit_daily_report(member_id: int, data: Dict[str, Any], report_date: Optional[str] = None) -> Dict[str, Any]:
    m = get_member(member_id)
    if not m:
        return {"ok": False, "error": "Profil collaborateur introuvable."}
    ws_id = int(m.get("workspace_id") or 1)
    rdate = (report_date or _local_now(ws_id).strftime("%Y-%m-%d")).strip()
    tasks_today = get_tasks_for_member_on_date(m, rdate)

    completed_raw = data.get("completed_tasks") or []
    if isinstance(completed_raw, str):
        try:
            completed_raw = json.loads(completed_raw)
        except Exception:
            completed_raw = []
    completed_ids = [str(x) for x in completed_raw if str(x).strip()]

    def _int_val(k: str) -> int:
        try:
            return max(0, int(data.get(k) or 0))
        except (TypeError, ValueError):
            return 0

    def _float_val(k: str) -> float:
        try:
            return max(0.0, float(data.get(k) or 0))
        except (TypeError, ValueError):
            return 0.0

    now_iso = datetime.now().isoformat(timespec="seconds")
    payload = (
        ws_id,
        int(m["id"]),
        rdate,
        json.dumps(completed_ids, ensure_ascii=False),
        len(tasks_today),
        len(completed_ids),
        _int_val("contacts_made"),
        _int_val("rdv_booked"),
        _int_val("sales_closed"),
        _float_val("revenue_declared"),
        _int_val("cash_receipts_12b"),
        _float_val("cash_amount"),
        _float_val("mobile_money_amount"),
        (data.get("highlights") or "").strip()[:1000],
        (data.get("blockers") or "").strip()[:1000],
        (data.get("tomorrow_priority") or "").strip()[:500],
        now_iso,
    )
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO team_ops_reports (
                workspace_id, member_id, report_date, completed_tasks_json,
                total_tasks_count, completed_tasks_count, contacts_made, rdv_booked,
                sales_closed, revenue_declared, cash_receipts_12b, cash_amount,
                mobile_money_amount, highlights, blockers, tomorrow_priority, submitted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(member_id, report_date) DO UPDATE SET
                completed_tasks_json = excluded.completed_tasks_json,
                total_tasks_count = excluded.total_tasks_count,
                completed_tasks_count = excluded.completed_tasks_count,
                contacts_made = excluded.contacts_made,
                rdv_booked = excluded.rdv_booked,
                sales_closed = excluded.sales_closed,
                revenue_declared = excluded.revenue_declared,
                cash_receipts_12b = excluded.cash_receipts_12b,
                cash_amount = excluded.cash_amount,
                mobile_money_amount = excluded.mobile_money_amount,
                highlights = excluded.highlights,
                blockers = excluded.blockers,
                tomorrow_priority = excluded.tomorrow_priority,
                submitted_at = excluded.submitted_at
            """,
            payload,
        )

    # Instant Clôture 18h WhatsApp alert to Directors when Assistante #1 closes the cashbox
    if m.get("role_key") == "assistante_1":
        def _bg_notify_directors():
            try:
                import wa_client
                directors = [d for d in list_members(ws_id, active_only=True) if d.get("is_director") and d.get("phone")]
                total_caisse = _float_val("cash_amount") + _float_val("mobile_money_amount")
                alert = (
                    f"🔔 *CLÔTURE CAISSE 18h — {m['full_name']}*\n"
                    f"📅 {rdate}\n"
                    f"🧾 Reçus 12B : *{_int_val('cash_receipts_12b')}*\n"
                    f"💵 Espèces : *{_float_val('cash_amount'):,.0f} F*\n"
                    f"📱 TMoney/Flooz : *{_float_val('mobile_money_amount'):,.0f} F*\n"
                    f"🏦 Total encaissé déclaré : *{total_caisse:,.0f} F*"
                ).replace(",", " ")
                for dir_m in directors:
                    wa_client.send_message(phone=dir_m["phone"], text=alert, log_activity=False, workspace_id=ws_id)
            except Exception:
                pass

        threading.Thread(target=_bg_notify_directors, daemon=True).start()

    return {"ok": True, "report_date": rdate, "member_id": m["id"]}


def get_daily_reports_summary(workspace_id: int = 1, report_date: Optional[str] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    rdate = (report_date or _local_now(ws_id).strftime("%Y-%m-%d")).strip()
    members = list_members(ws_id, active_only=True)

    with db.get_conn() as conn:
        rep_rows = {
            int(r["member_id"]): dict(r)
            for r in conn.execute(
                "SELECT * FROM team_ops_reports WHERE COALESCE(workspace_id, 1) = ? AND report_date = ?",
                (ws_id, rdate),
            ).fetchall()
        }
        crm_today = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(amount_paid), 0) AS total FROM student_payments WHERE paid_at LIKE ?",
            (f"{rdate}%",),
        ).fetchone()

    items: List[Dict[str, Any]] = []
    submitted_count = 0
    total_contacts = 0
    total_rdv = 0
    total_sales = 0
    total_rev = 0.0
    total_cash = 0.0
    total_momo = 0.0
    total_12b = 0
    late_names: List[str] = []

    for m in members:
        rep = rep_rows.get(m["id"])
        is_sub = rep is not None
        if is_sub:
            submitted_count += 1
            total_contacts += int(rep.get("contacts_made") or 0)
            total_rdv += int(rep.get("rdv_booked") or 0)
            total_sales += int(rep.get("sales_closed") or 0)
            total_rev += float(rep.get("revenue_declared") or 0)
            total_cash += float(rep.get("cash_amount") or 0)
            total_momo += float(rep.get("mobile_money_amount") or 0)
            total_12b += int(rep.get("cash_receipts_12b") or 0)
        elif not m.get("is_director"):
            late_names.append(m["full_name"])

        items.append({
            "member": m,
            "submitted": is_sub,
            "report": rep,
            "tasks_today": get_tasks_for_member_on_date(m, rdate),
        })

    return {
        "date": rdate,
        "date_fr": _format_date_fr(rdate),
        "members_count": len(members),
        "submitted_count": submitted_count,
        "late_names": late_names,
        "totals": {
            "contacts_made": total_contacts,
            "rdv_booked": total_rdv,
            "sales_closed": total_sales,
            "revenue_declared": total_rev,
            "cash_receipts_12b": total_12b,
            "cash_amount": total_cash,
            "mobile_money_amount": total_momo,
            "crm_payments_count": int(crm_today["cnt"] or 0) if crm_today else 0,
            "crm_payments_amount": float(crm_today["total"] or 0) if crm_today else 0.0,
        },
        "items": items,
    }


def build_director_recap(workspace_id: int = 1, report_date: Optional[str] = None) -> Dict[str, str]:
    ws_id = int(workspace_id or 1)
    ws = db.get_workspace(ws_id)
    summary = get_daily_reports_summary(ws_id, report_date)
    t = summary["totals"]
    rdate = summary["date"]
    date_fr = summary["date_fr"]

    rows_html = []
    wa_lines = [
        f"👑 *MSF GROUP — SYNTHÈSE CLÔTURE 18h*",
        f"📅 *{date_fr}*",
        f"📊 Rapports reçus : *{summary['submitted_count']}/{summary['members_count']}*",
        f"👥 Contacts : *{t['contacts_made']}* · 📅 RDV : *{t['rdv_booked']}* · 💼 Ventes : *{t['sales_closed']}*",
        f"💰 Déclaré équipe : *{t['revenue_declared']:,.0f} F* · CRM Caisse : *{t['crm_payments_amount']:,.0f} F* ({t['crm_payments_count']} reçu(s))".replace(",", " "),
        f"🧾 Caisse 12B : *{t['cash_receipts_12b']} reçu(s)* · Espèces *{t['cash_amount']:,.0f} F* · Mobile Money *{t['mobile_money_amount']:,.0f} F*".replace(",", " "),
        "",
    ]

    for entry in summary["items"]:
        m = entry["member"]
        rep = entry["report"]
        if rep:
            st_badge = '<span style="background:#dcfce7;color:#15803d;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;">✅ Soumis</span>'
            stats_txt = f"{rep['completed_tasks_count']}/{rep['total_tasks_count']} tâches · {rep['contacts_made']} contacts · {rep['rdv_booked']} RDV · {rep['sales_closed']} vente(s) · {rep['revenue_declared']:,.0f} F".replace(",", " ")
            block_txt = f"<div style='color:#dc2626;font-size:11.5px;'>🚨 Blocage : {html_lib.escape(rep['blockers'])}</div>" if rep.get("blockers") else ""
            wa_lines.append(f"✅ *{m['full_name']}* : {stats_txt}")
            if rep.get("blockers"):
                wa_lines.append(f"   ⚠️ Blocage : {rep['blockers'][:120]}")
        else:
            st_badge = '<span style="background:#fee2e2;color:#dc2626;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;">⏳ Manquant</span>'
            stats_txt = "Rapport non soumis"
            block_txt = ""
            if not m.get("is_director"):
                wa_lines.append(f"⏳ *{m['full_name']}* : non soumis")

        rows_html.append(
            f"""<tr>
              <td style="padding:9px 10px;border-bottom:1px solid #e2e8f0;font-size:13px;"><strong>{html_lib.escape(m['full_name'])}</strong><div style="font-size:11px;color:#64748b;">{html_lib.escape(m.get('role_title') or '')}</div></td>
              <td style="padding:9px 10px;border-bottom:1px solid #e2e8f0;">{st_badge}</td>
              <td style="padding:9px 10px;border-bottom:1px solid #e2e8f0;font-size:12.5px;">{html_lib.escape(stats_txt)}{block_txt}</td>
            </tr>"""
        )

    if summary["late_names"]:
        wa_lines.append("")
        wa_lines.append(f"⚠️ *Retardataires :* {', '.join(summary['late_names'])}")

    body_inner = f"""
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:16px;">
        <tr>
          <td style="padding:10px;background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;text-align:center;">
            <div style="font-size:11px;color:#1e40af;">RAPPORTS REÇUS</div>
            <div style="font-size:20px;font-weight:800;color:#0f172a;">{summary['submitted_count']} / {summary['members_count']}</div>
          </td>
          <td width="10"></td>
          <td style="padding:10px;background:#ecfdf5;border:1px solid #a7f3d0;border-radius:8px;text-align:center;">
            <div style="font-size:11px;color:#065f46;">CONTACTS / RDV / VENTES</div>
            <div style="font-size:18px;font-weight:800;color:#059669;">{t['contacts_made']} · {t['rdv_booked']} · {t['sales_closed']}</div>
          </td>
          <td width="10"></td>
          <td style="padding:10px;background:#fef3c7;border:1px solid #fde68a;border-radius:8px;text-align:center;">
            <div style="font-size:11px;color:#92400e;">CAISSE 12B + MOMO</div>
            <div style="font-size:18px;font-weight:800;color:#b45309;">{(t['cash_amount'] + t['mobile_money_amount']):,.0f} F</div>
          </td>
        </tr>
      </table>
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border:1px solid #e2e8f0;border-collapse:collapse;">
        <thead><tr style="background:#f8fafc;">
          <th align="left" style="padding:8px 10px;border-bottom:1px solid #cbd5e1;font-size:12px;">Collaborateur</th>
          <th align="left" style="padding:8px 10px;border-bottom:1px solid #cbd5e1;font-size:12px;">Statut</th>
          <th align="left" style="padding:8px 10px;border-bottom:1px solid #cbd5e1;font-size:12px;">Chiffres &amp; Blocages</th>
        </tr></thead>
        <tbody>{''.join(rows_html)}</tbody>
      </table>
    """.replace(",", " ")

    subject = f"[{ws.get('name') or 'MSF GROUP'}] Synthèse Clôture 18h — {date_fr} ({summary['submitted_count']}/{summary['members_count']} rapports)"
    return {
        "subject": subject,
        "html": _corporate_email_shell(
            title="Synthèse Exécutive de Clôture 18h",
            subtitle=f"{date_fr} · Pilotage Autonome MSF GROUP",
            body_inner=body_inner,
            ws=ws,
        ),
        "whatsapp": "\n".join(wa_lines),
    }


def _already_dispatched(workspace_id: int, member_id: int, dispatch_date: str, kind: str) -> bool:
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM team_ops_dispatch_log WHERE COALESCE(workspace_id, 1) = ? AND member_id = ? AND dispatch_date = ? AND kind = ?",
            (int(workspace_id), int(member_id), dispatch_date, kind),
        ).fetchone()
    return row is not None


def _record_dispatch(
    workspace_id: int,
    member_id: int,
    dispatch_date: str,
    kind: str,
    wa_status: str,
    email_status: str,
    error_detail: str = "",
) -> None:
    now_iso = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO team_ops_dispatch_log (
                workspace_id, member_id, dispatch_date, kind, wa_status, email_status, error_detail, sent_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(workspace_id, member_id, dispatch_date, kind) DO UPDATE SET
                wa_status = excluded.wa_status,
                email_status = excluded.email_status,
                error_detail = excluded.error_detail,
                sent_at = excluded.sent_at
            """,
            (int(workspace_id), int(member_id), dispatch_date, kind, wa_status, email_status, error_detail[:400], now_iso),
        )


def dispatch_member_message(
    member: Dict[str, Any],
    kind: str,
    target_date: Optional[str] = None,
    base_url: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    import campaigns
    import wa_client

    ws_id = int(member.get("workspace_id") or 1)
    rdate = (target_date or _local_now(ws_id).strftime("%Y-%m-%d")).strip()

    if not force and _already_dispatched(ws_id, member["id"], rdate, kind):
        return {"skipped": True, "reason": "already_sent"}

    if kind == "evening":
        # Do not nag a member who already submitted today's report unless forced
        if not force:
            with db.get_conn() as conn:
                sub = conn.execute(
                    "SELECT id FROM team_ops_reports WHERE member_id = ? AND report_date = ?",
                    (member["id"], rdate),
                ).fetchone()
            if sub:
                return {"skipped": True, "reason": "already_submitted"}
        msg = build_evening_prompt(member, rdate, base_url=base_url)
    elif kind == "director_recap":
        msg = build_director_recap(ws_id, rdate)
    else:
        msg = build_morning_briefing(member, rdate, base_url=base_url)

    ch = (member.get("channels") or "both").lower()
    want_wa = ch in ("both", "whatsapp") and bool((member.get("phone") or "").strip())
    want_em = ch in ("both", "email") and bool((member.get("email") or "").strip())

    wa_status = "skipped"
    em_status = "skipped"
    errors: List[str] = []

    if want_wa:
        try:
            wr = wa_client.send_message(phone=member["phone"], text=msg["whatsapp"], log_activity=False, workspace_id=ws_id)
            wa_status = "sent" if wr.get("ok") else "failed"
            if not wr.get("ok"):
                errors.append(f"WA: {wr.get('error') or 'erreur'}")
        except Exception as exc:
            wa_status = "failed"
            errors.append(f"WA: {exc}")

    if want_em:
        try:
            er = campaigns.send_direct_email(
                to_email=member["email"],
                subject=msg["subject"],
                body=msg["html"],
                to_name=member["full_name"],
                workspace_id=ws_id,
            )
            em_status = "sent" if er.get("ok") else "failed"
            if not er.get("ok"):
                errors.append(f"Email: {er.get('error') or 'erreur'}")
        except Exception as exc:
            em_status = "failed"
            errors.append(f"Email: {exc}")

    _record_dispatch(ws_id, member["id"], rdate, kind, wa_status, em_status, " | ".join(errors))
    return {"ok": True, "member_id": member["id"], "full_name": member["full_name"], "wa_status": wa_status, "email_status": em_status, "errors": errors}


def dispatch_team_wave(
    workspace_id: int = 1,
    kind: str = "morning",
    target_date: Optional[str] = None,
    base_url: Optional[str] = None,
    force: bool = False,
    member_id: Optional[int] = None,
) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    rdate = (target_date or _local_now(ws_id).strftime("%Y-%m-%d")).strip()

    if member_id is not None:
        m = get_member(int(member_id), ws_id)
        if not m:
            return {"ok": False, "error": "Membre introuvable."}
        targets = [m]
    elif kind == "director_recap":
        targets = [m for m in list_members(ws_id, active_only=True) if m.get("is_director")]
    else:
        targets = list_members(ws_id, active_only=True)

    wa_sent = 0
    em_sent = 0
    skipped = 0
    failed = 0
    details: List[Dict[str, Any]] = []

    for m in targets:
        if not (m.get("phone") or "").strip() and not (m.get("email") or "").strip():
            skipped += 1
            details.append({"member_id": m["id"], "full_name": m["full_name"], "skipped": True, "reason": "no_contact_info"})
            continue
        res = dispatch_member_message(m, kind=kind, target_date=rdate, base_url=base_url, force=force)
        if res.get("skipped"):
            skipped += 1
        else:
            if res.get("wa_status") == "sent":
                wa_sent += 1
            if res.get("email_status") == "sent":
                em_sent += 1
            if res.get("wa_status") == "failed" or res.get("email_status") == "failed":
                failed += 1
        details.append(res)

    return {
        "ok": True,
        "kind": kind,
        "date": rdate,
        "targeted": len(targets),
        "wa_sent": wa_sent,
        "email_sent": em_sent,
        "skipped": skipped,
        "failed": failed,
        "details": details,
    }


def list_dispatch_logs(workspace_id: int = 1, limit: int = 60) -> List[Dict[str, Any]]:
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT d.*, m.full_name, m.role_title
            FROM team_ops_dispatch_log d
            LEFT JOIN team_ops_members m ON m.id = d.member_id
            WHERE COALESCE(d.workspace_id, 1) = ?
            ORDER BY d.sent_at DESC, d.id DESC
            LIMIT ?
            """,
            (int(workspace_id or 1), int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def _hhmm_to_minutes(hhmm: str) -> int:
    try:
        h, m = str(hhmm).split(":", 1)
        return int(h) * 60 + int(m)
    except Exception:
        return 0


def run_scheduled_team_ops_tick(workspace_id: int = 1) -> Dict[str, Any]:
    """Check automated morning/evening/director schedules safely & idempotently."""
    ws_id = int(workspace_id or 1)
    cfg = get_schedule_config(ws_id)
    if not cfg.get("enabled"):
        return {"ran": False, "reason": "disabled"}

    now_local = _local_now(ws_id)
    day_key = _WEEKDAY_KEYS[now_local.weekday()]
    active_days = {d.strip().lower() for d in (cfg.get("active_days") or "").split(",") if d.strip()}
    if day_key not in active_days:
        return {"ran": False, "reason": f"inactive_day:{day_key}"}

    cur_min = now_local.hour * 60 + now_local.minute
    today_str = now_local.strftime("%Y-%m-%d")
    triggered: List[str] = []

    for kind, time_key in (
        ("morning", "morning_time"),
        ("evening", "evening_time"),
        ("director_recap", "recap_time"),
    ):
        sched_min = _hhmm_to_minutes(cfg.get(time_key) or "")
        # Trigger once local time reaches scheduled time within a 120-min window
        if sched_min <= cur_min <= sched_min + 120:
            res = dispatch_team_wave(workspace_id=ws_id, kind=kind, target_date=today_str, force=False)
            if res.get("wa_sent", 0) > 0 or res.get("email_sent", 0) > 0:
                triggered.append(kind)

    return {"ran": True, "date": today_str, "triggered": triggered}
