"""Futuristic & Real AI Intelligence Engine for ContactsHub (MSF GROUP).

Four genuinely integrated modules backed by live SQLite telemetry, WhatsApp Baileys
webhooks, catalog/event pricing, and email tracking:
1. JARVIS MSF — Voice & Text Executive Command Engine
2. Radar d'Intention Live & Score Predictif de Closing
3. Agent WhatsApp Autonome 24/7 (Autopilot + Copilot Drafts + Human Handoff)
4. Centre Grands Comptes B2B (ABM) + Simulateur What-If 90 Jours
"""

import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import db
import enrichment

DEFAULT_WA_ESCALATION_WORDS = (
    "plainte,remboursement,problème,probleme,urgence,directeur,patron,"
    "dg,devis entreprise,partenariat b2b,réclamation,reclamation,arnac,arnaque"
)

_WA_AGENT_COOLDOWN: Dict[str, float] = {}


def _public_base(workspace_id: int = 1) -> str:
    ws = db.get_workspace(workspace_id)
    base = (ws.get("public_base_url") or "").strip().rstrip("/")
    if base.startswith(("http://", "https://")) and "127.0.0.1" not in base and "localhost" not in base:
        return base
    return "https://web-production-c827d2f7.up.railway.app"


def _rep_suffix(rep_username: str) -> str:
    rep = (rep_username or "").strip()
    return f"?rep={rep}" if rep else ""


# ==============================================================================
# 1. AGENT WHATSAPP AUTONOME 24/7 (AUTOPILOT / COPILOT / HANDOFF)
# ==============================================================================


def _wa_ag_key(workspace_id: int, key: str) -> str:
    ws_id = max(1, int(workspace_id or 1))
    return key if ws_id == 1 else f"ws_{ws_id}:{key}"


def get_wa_agent_config(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    base_keys = ("wa_autopilot_enabled", "wa_agent_mode", "wa_agent_rep", "wa_agent_hours", "wa_autopilot_escalation")
    mapped = {_wa_ag_key(ws_id, k): k for k in base_keys}
    with db.get_conn() as conn:
        raw_rows = {
            r["key"]: r["value"]
            for r in conn.execute(
                f"SELECT key, value FROM app_settings WHERE key IN ({','.join('?' for _ in mapped)})",
                tuple(mapped.keys()),
            ).fetchall()
        }
    rows = {mapped[k]: v for k, v in raw_rows.items() if k in mapped}
    mode = (rows.get("wa_agent_mode") or "copilot").strip().lower()
    if mode not in ("copilot", "autopilot"):
        mode = "copilot"
    hours = (rows.get("wa_agent_hours") or "24_7").strip().lower()
    if hours not in ("24_7", "after_hours"):
        hours = "24_7"
    return {
        "enabled": rows.get("wa_autopilot_enabled") == "1",
        "mode": mode,
        "rep_username": (rows.get("wa_agent_rep") or "").strip(),
        "hours": hours,
        "escalation_keywords": (rows.get("wa_autopilot_escalation") or DEFAULT_WA_ESCALATION_WORDS).strip(),
    }


def save_wa_agent_config(
    enabled: bool,
    mode: str = "copilot",
    rep_username: str = "",
    hours: str = "24_7",
    escalation_keywords: str = "",
    workspace_id: int = 1,
) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    m_clean = (mode or "copilot").strip().lower()
    if m_clean not in ("copilot", "autopilot"):
        m_clean = "copilot"
    h_clean = (hours or "24_7").strip().lower()
    if h_clean not in ("24_7", "after_hours"):
        h_clean = "24_7"
    kw_clean = (escalation_keywords or DEFAULT_WA_ESCALATION_WORDS).strip()[:500]
    pairs = [
        (_wa_ag_key(ws_id, "wa_autopilot_enabled"), "1" if enabled else "0"),
        (_wa_ag_key(ws_id, "wa_agent_mode"), m_clean),
        (_wa_ag_key(ws_id, "wa_agent_rep"), (rep_username or "").strip()[:60]),
        (_wa_ag_key(ws_id, "wa_agent_hours"), h_clean),
        (_wa_ag_key(ws_id, "wa_autopilot_escalation"), kw_clean),
    ]
    with db.get_conn() as conn:
        for k, v in pairs:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, v),
            )
    return get_wa_agent_config(workspace_id=ws_id)


def _live_offer_context(workspace_id: int = 1, rep_username: str = "") -> Dict[str, Any]:
    base = _public_base(workspace_id)
    sfx = _rep_suffix(rep_username)
    book_price = 5000
    bootcamp_price = 10000
    bootcamp_duo = 15000
    with db.get_conn() as conn:
        try:
            row = conn.execute(
                "SELECT price FROM catalog_items WHERE slug LIKE '%zero-blocage%' AND COALESCE(workspace_id, 1) = ? ORDER BY price ASC LIMIT 1",
                (workspace_id,),
            ).fetchone()
            if row and float(row["price"] or 0) > 0:
                book_price = int(float(row["price"]))
        except Exception:
            pass
        try:
            ev = conn.execute(
                "SELECT ticket_price FROM vip_events WHERE slug LIKE '%bootcamp%' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if ev and float(ev["ticket_price"] or 0) > 0:
                bootcamp_price = int(float(ev["ticket_price"]))
        except Exception:
            pass
    return {
        "base": base,
        "sfx": sfx,
        "catalog_url": f"{base}/catalogue{sfx}",
        "bootcamp_url": f"{base}/event/bootcamp-express-2027{sfx}",
        "workshop_avance_url": f"{base}/event/workshop-avance-2027{sfx}",
        "workshop_avance_s2_url": f"{base}/event/workshop-avance-2027-s2{sfx}",
        "workshop_avance_s2_form_url": f"{base}/f/avance-2027-session2{sfx}",
        "ia_recherche_url": f"{base}/event/ia-recherche-scientifique{sfx}",
        "puericulture_url": f"{base}/event/certificat-puericulture-petite-enfance{sfx}",
        "auto_sante_url": f"{base}/event/automatisation-sante{sfx}",
        "home_tuition_url": f"{base}/event/home-tuition-kids-8-16{sfx}",
        "commerce_suite_url": f"{base}/offre-gestion-commerce{sfx}",
        "rdv_url": f"{base}/rdv{sfx}",
        "cba_url": f"{base}/cba{sfx}",
        "form_url": f"{base}/f/inscription{sfx}",
        "book_price": f"{book_price:,}".replace(",", " "),
        "bootcamp_price": f"{bootcamp_price:,}".replace(",", " "),
        "bootcamp_duo": f"{bootcamp_duo:,}".replace(",", " "),
    }


def analyze_and_draft_wa_reply(
    incoming_text: str,
    push_name: str = "",
    workspace_id: int = 1,
    rep_username: str = "",
    escalation_keywords: str = "",
) -> Dict[str, Any]:
    """Classify an incoming WhatsApp message using live MSF offers and draft a crisp reply."""
    text = (incoming_text or "").strip()
    low = text.lower()
    cfg = get_wa_agent_config()
    rep = rep_username or cfg.get("rep_username", "")
    esc_raw = escalation_keywords or cfg.get("escalation_keywords") or DEFAULT_WA_ESCALATION_WORDS
    esc_words = [w.strip().lower() for w in esc_raw.split(",") if w.strip()]

    first_name = (push_name or "").strip().split(" ")[0]
    if not first_name or first_name.startswith("+") or first_name.isdigit():
        greet = "Bonjour 👋"
    else:
        greet = f"Bonjour {first_name} 👋"

    ws_id = int(workspace_id or 1)
    if ws_id > 1:
        ws = db.get_workspace(ws_id)
        biz_name = (ws.get("name") or "notre équipe").strip()
        if any(w in low for w in esc_words):
            return {
                "intent": "escalade_humain",
                "confidence": 96,
                "needs_handoff": True,
                "reply": (
                    f"{greet}\n"
                    f"Merci pour votre message. Je viens de transmettre votre demande en priorité à un conseiller de **{biz_name}** "
                    "qui vous répondra personnellement très rapidement."
                ),
            }
        ctx_c = _live_offer_context(workspace_id=ws_id, rep_username=rep)
        if any(k in low for k in ("prix", "tarif", "combien", "catalogue", "offre", "service", "acheter", "commander")):
            return {
                "intent": "catalogue_client",
                "confidence": 85,
                "needs_handoff": False,
                "reply": (
                    f"{greet}\n"
                    f"Merci pour votre intérêt pour **{biz_name}** ! Découvrez nos offres et tarifs ici : {ctx_c.get('catalog_url') or ''}\n"
                    "Précisez-nous votre besoin pour qu'un conseiller vous oriente rapidement."
                ),
            }
        return {
            "intent": "accueil_general",
            "confidence": 75,
            "needs_handoff": False,
            "reply": (
                f"{greet}\n"
                f"Merci d'avoir contacté **{biz_name}** ! Comment pouvons-nous vous aider aujourd'hui ?"
            ),
        }

    ctx = _live_offer_context(workspace_id=workspace_id, rep_username=rep)

    # 1. Human escalation check first
    if any(w in low for w in esc_words):
        reply = (
            f"{greet}\n"
            "Merci pour votre message. Je viens de transmettre votre demande en priorité à un conseiller MSF GROUP "
            "qui vous répond/appelle personnellement dans les plus brefs délais.\n"
            "📞 Urgence directe : +228 98 06 89 85 (Lomé — Avédji Limousine)."
        )
        return {
            "intent": "escalade_humain",
            "confidence": 96,
            "needs_handoff": True,
            "reply": reply,
        }

    # 2a. Workshop "Prenez de l'Avance sur 2027" (Session #2 — 26 & 27 Déc. 2026)
    if any(k in low for k in ("avance", "cap 2027", "bilan vérité", "bilan verite", "live build", "workshop", "3500", "3 500", "26 décembre", "26 decembre", "27 décembre", "27 decembre", "session 2", "session #2", "networking")):
        reply = (
            f"{greet}\n"
            "🚀 **Workshop « Prenez de l'Avance sur 2027 » — Session #2 (Dernière de 2026)** · *Formation Gratuite* :\n"
            "• 🌅 **Sam. 26 Déc. Matin (08h30–11h30, Avédji & En ligne)** — Inscription : **2 000 FCFA**\n"
            "• 💼 **Sam. 26 Déc. Édition Pro (14h30–17h30 + 30 min Networking)** — Inscription : **5 000 FCFA**\n"
            "• 🌐 **Dim. 27 Déc. 100 % En Direct Visio (16h30–19h00)** — Inscription : **5 000 FCFA**\n"
            "• Inclus : Bilan Vérité, Plan KPI 2027, Live App IA « MSF Cap 2027 », Prompts IA & Reçu officiel 12B.\n\n"
            f"📝 Formulaire officiel d'inscription : {ctx['workshop_avance_s2_form_url']}\n"
            f"🎟️ Page événement & 3 affiches : {ctx['workshop_avance_s2_url']}\n"
            "Quelle édition préférez-vous (Sam. Matin, Sam. Pro ou Dim. Visio) ?"
        )
        return {"intent": "workshop_avance_2027", "confidence": 96, "needs_handoff": False, "reply": reply}

    # 2b. 3 Formations Phares 90 % Pratique (prioritaires sur le mot générique "ia")
    if any(k in low for k in ("recherche scientifique", "thèse", "these", "mémoire", "memoire", "zotero", "imrad", "publication")):
        reply = (
            f"{greet}\n"
            "🔬 **Formation IA Appliquée à la Recherche Scientifique (90 % Pratique)** :\n"
            "• Revue de littérature Zotero+IA (0 hallucination), Stats SPSS/R/Python & rédaction IMRAD.\n"
            "• Tarifs : Étudiant **25 000 F** | Pro **50 000 F** | Pack Labo (3) **120 000 F**.\n\n"
            f"👉 Programme complet & inscription : {ctx['ia_recherche_url']}"
        )
        return {"intent": "ia_recherche", "confidence": 95, "needs_handoff": False, "reply": reply}

    if any(k in low for k in ("puériculture", "puericulture", "petite enfance", "crèche", "creche", "nourrisson", "bébé", "bebe")):
        reply = (
            f"{greet}\n"
            "🍼 **Certificat Universitaire en Puériculture & Petite Enfance (90 % Pratique)** :\n"
            "• Animée par **Mawougna Marie-Claire — Formatrice (Bruxelles)** : soins du nouveau-né, nutrition, urgences pédiatriques, éveil Montessori & gestion de crèche.\n"
            "• Tarifs : Étudiant **45 000 F** | Pro **75 000 F** | Pack Crèche (3) **180 000 F**.\n\n"
            f"👉 Dossier & inscription : {ctx['puericulture_url']}"
        )
        return {"intent": "puericulture", "confidence": 95, "needs_handoff": False, "reply": reply}

    if any(k in low for k in ("santé", "sante", "clinique", "pharmacie", "hôpital", "hopital", "laboratoire", "médical", "medical")):
        reply = (
            f"{greet}\n"
            "🏥 **Formation Automatisation & IA Appliquées à la Santé (90 % Pratique)** :\n"
            "• Bot RDV WhatsApp 24/7, comptes-rendus vocaux IA, suivi pharmacie/labo & facturation auto.\n"
            "• Tarifs : Étudiant **30 000 F** | Pro **65 000 F** | Pack Clinique (3) **160 000 F**.\n\n"
            f"👉 Voir les 6 Labs & réserver : {ctx['auto_sante_url']}"
        )
        return {"intent": "automatisation_sante", "confidence": 95, "needs_handoff": False, "reply": reply}

    if any(k in low for k in ("home tuition", "à domicile", "a domicile", "domicile", "enfant", "enfants", "kid", "kids", "8 à 16", "8-16", "cours particuliers", "soutien scolaire", "fratrie")):
        reply = (
            f"{greet}\n"
            "🏡 **Home Tuition Kids & Ados (8 – 16 ans)** — Cours particuliers à domicile (Lomé) & en ligne :\n"
            "• Rythme : **2 séances / semaine (8 séances / mois)** · Anglais oral, aide aux devoirs, éveil IA encadré & suivi parents WhatsApp.\n"
            "• Tarifs : Mensuel 1 Enfant **35 000 FCFA / mois** | Pack Fratrie (2 enfants) **60 000 F** | Trimestre (3 mois) **95 000 F**.\n"
            "• Test de niveau initial offert.\n\n"
            f"👉 Inscrire votre enfant : {ctx['home_tuition_url']}"
        )
        return {"intent": "home_tuition_kids", "confidence": 95, "needs_handoff": False, "reply": reply}

    if any(k in low for k in ("boutique", "magasin", "restaurant", "maquis", "fast-food", "pressing", "lavage à sec", "lavage a sec", "blanchisserie", "gestion de stock", "logiciel de caisse", "mini-app", "mini app")):
        reply = (
            f"{greet}\n"
            "🏪 **MSF Commerce Suite — Mini-Application de Gestion Clé en Main** (Boutiques, Restaurants & Lavages à Sec / Pressings) :\n"
            "• Caisse rapide (Cash, TMoney/Mixx, Flooz) + Reçus WhatsApp, gestion des stocks & alertes rupture.\n"
            "• Fidélisation clients auto, suivi pressing « Linge prêt ! » / menu QR code, crédits & dettes.\n"
            "• Comptabilité simplifiée & **rapports hebdomadaires / mensuels automatiques**.\n"
            "• Packs : **Starter 75 000 F** (+15k/m) | **Pro 150 000 F** (+25k/m) | **Multi-Sites 250 000 F** (+45k/m).\n\n"
            f"👉 Découvrir la plaquette & demander une démo gratuite : {ctx['commerce_suite_url']}"
        )
        return {"intent": "commerce_mini_app", "confidence": 96, "needs_handoff": False, "reply": reply}

    # 2. Bootcamp Express 2027
    if any(k in low for k in ("bootcamp", "2027", "ia", "intelligence artificielle", "express", "décembre", "decembre", "duo")):
        reply = (
            f"{greet}\n"
            "🚀 Voici les infos pour notre **Bootcamp Express : Démarrer 2027 avec une Longueur d'Avance** (Sam. 19 & Dim. 20 Déc., 15 places max) :\n"
            f"• Tarif Individuel : **{ctx['bootcamp_price']} FCFA**\n"
            f"• Offre Duo (2 personnes) : **{ctx['bootcamp_duo']} FCFA** (soit 7 500 F/pers.)\n"
            "• Paiement accepté : TMoney, Flooz ou sur place au centre.\n\n"
            f"👉 Réservez votre place en 1 min ici : {ctx['bootcamp_url']}\n"
            "Souhaitez-vous que je vous bloque une place ?"
        )
        return {"intent": "bootcamp_2027", "confidence": 95, "needs_handoff": False, "reply": reply}

    # 3. Book "Zéro Blocage" & Catalogue
    if any(k in low for k in ("livre", "ebook", "e-book", "pdf", "zéro blocage", "zero blocage", "catalogue", "acheter", "commander")):
        reply = (
            f"{greet}\n"
            f"📘 Notre best-seller **« Zéro Blocage en Anglais »** (E-book instantané ou Livre physique livré à Lomé) est disponible à partir de **{ctx['book_price']} FCFA**.\n"
            f"👉 Commander ou voir tout le catalogue MSF : {ctx['catalog_url']}\n"
            "Préférez-vous la version E-book PDF immédiate ou le Livre imprimé ?"
        )
        return {"intent": "catalogue_livre", "confidence": 94, "needs_handoff": False, "reply": reply}

    # 4. English Training / Prices / Registration
    if any(k in low for k in ("tarif", "prix", "combien", "coût", "cout", "coute", "formation", "anglais", "inscri", "cours", "payer", "tranche")):
        reply = (
            f"{greet}\n"
            "🎓 Chez **MSF'S English Learning Academy** (Lomé & en ligne), nos parcours d'anglais pratique (Débutant à B2B) s'adaptent à votre emploi du temps :\n"
            "• Sessions : Matin (08h-11h), Midi (12h30-14h), Soir (18h-20h) & Samedi.\n"
            "• Tarif indicatif : **30 000 FCFA** + 5 000 F inscription (payable en tranches via TMoney/Flooz).\n\n"
            f"👉 Démarrer votre test de niveau gratuit ou inscription : {ctx['form_url']}\n"
            "Quel créneau vous arrange le mieux (Matin, Soir ou Samedi) ?"
        )
        return {"intent": "formation_anglais", "confidence": 92, "needs_handoff": False, "reply": reply}

    # 5. Free level test / Booking / Appointment
    if any(k in low for k in ("rdv", "rendez-vous", "rendez vous", "test", "niveau", "disponib", "heure", "passer")):
        reply = (
            f"{greet}\n"
            "📅 Avec plaisir ! Vous pouvez réserver gratuitement votre **Test de niveau & Entretien d'orientation (20 min)** au centre ou en ligne :\n"
            f"👉 Choisissez votre créneau ici : {ctx['rdv_url']}\n"
            "Préférez-vous venir au centre (Avédji Limousine) ou en appel vidéo ?"
        )
        return {"intent": "rdv_test", "confidence": 91, "needs_handoff": False, "reply": reply}

    # 6. Address / Location
    if any(k in low for k in ("adresse", "où", "ou ", "situé", "situe", "localisation", "quartier", "avedji", "lomé", "lome", "centre")):
        reply = (
            f"{greet}\n"
            "📍 **MSF GROUP** vous accueille à **Lomé — Carrefour Adroukpapé, Avédji Limousine** (et à distance partout dans le monde).\n"
            f"👉 Prendre RDV pour une visite ou un test gratuit : {ctx['rdv_url']}"
        )
        return {"intent": "localisation", "confidence": 93, "needs_handoff": False, "reply": reply}

    # 7. CBA Partner / Ambassador network
    if any(k in low for k in ("cba", "ambassadeur", "commission", "affili", "partenaire", "gagner")):
        reply = (
            f"{greet}\n"
            "🤝 Notre **Réseau Business Ambassadeur (CBA)** permet de percevoir des commissions sur chaque formation, Bootcamp et livre recommandé.\n"
            f"👉 Découvrir le programme et rejoindre gratuitement : {ctx['cba_url']}"
        )
        return {"intent": "cba_partenaire", "confidence": 90, "needs_handoff": False, "reply": reply}

    # 8. Greeting / General inquiry
    reply = (
        f"{greet}\n"
        "Merci d'avoir contacté **MSF GROUP** ! Comment puis-je vous aider aujourd'hui ?\n"
        "1️⃣ Formations d'Anglais & Test de niveau gratuit\n"
        f"2️⃣ Bootcamp Express 2027 ({ctx['bootcamp_price']} F)\n"
        f"3️⃣ Livre « Zéro Blocage » & Catalogue ({ctx['book_price']} F)\n"
        f"👉 Accès rapide : {ctx['catalog_url']}"
    )
    return {"intent": "salutation", "confidence": 82, "needs_handoff": False, "reply": reply}


def handle_incoming_wa_message(
    phone: str,
    jid: str,
    cid: Optional[int],
    push_name: str,
    body: str,
    workspace_id: int = 1,
) -> Dict[str, Any]:
    """Process an inbound real-time WhatsApp message for Agent 24/7."""
    cfg = get_wa_agent_config()
    if not cfg.get("enabled"):
        return {"skipped": True, "reason": "disabled"}

    if not jid or jid.endswith("@g.us") or jid.endswith("@lid"):
        return {"skipped": True, "reason": "group_or_lid"}

    # Check after-hours constraint if configured (business hours 08h-19h Togo GMT)
    if cfg.get("hours") == "after_hours":
        hr = datetime.now().hour
        if 8 <= hr < 19:
            return {"skipped": True, "reason": "within_business_hours"}

    now_ts = time.time()
    if len(_WA_AGENT_COOLDOWN) > 300:
        cutoff = now_ts - 3600.0
        for k_old in [k for k, ts_old in _WA_AGENT_COOLDOWN.items() if ts_old < cutoff]:
            _WA_AGENT_COOLDOWN.pop(k_old, None)
    if now_ts - _WA_AGENT_COOLDOWN.get(phone, 0.0) < 90.0:
        return {"skipped": True, "reason": "cooldown"}

    body_low = (body or "").strip().lower()
    if body_low in ("stop", "arreter", "arrêter", "desinscrire", "désinscrire"):
        if cid:
            with db.get_conn() as conn:
                conn.execute(
                    "UPDATE contacts SET status = 'unsubscribed', updated_at = ? WHERE id = ?",
                    (datetime.now().isoformat(timespec="seconds"), cid),
                )
        return {"skipped": True, "reason": "unsubscribed"}

    _WA_AGENT_COOLDOWN[phone] = now_ts
    analysis = analyze_and_draft_wa_reply(
        incoming_text=body,
        push_name=push_name,
        workspace_id=workspace_id,
        rep_username=cfg.get("rep_username", ""),
        escalation_keywords=cfg.get("escalation_keywords", ""),
    )

    now_iso = datetime.now().isoformat(timespec="seconds")
    today_str = datetime.now().strftime("%Y-%m-%d")
    mode = cfg.get("mode", "copilot")
    needs_handoff = bool(analysis.get("needs_handoff"))
    status = "handoff" if needs_handoff else ("sent" if mode == "autopilot" else "draft")

    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO wa_agent_logs (
                workspace_id, contact_id, phone, jid, push_name, incoming_text,
                detected_intent, confidence, reply_text, mode, status, created_at, handled_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(workspace_id),
                cid,
                phone,
                jid,
                push_name or "",
                body[:1200],
                analysis["intent"],
                int(analysis["confidence"]),
                analysis["reply"],
                mode,
                status,
                now_iso,
                now_iso if status == "sent" else "",
            ),
        )
        log_id = int(cur.lastrowid or 0)

        if needs_handoff and cid:
            conn.execute(
                "UPDATE contacts SET status = 'followup', lead_score = MAX(COALESCE(lead_score, 0), 95), updated_at = ? WHERE id = ?",
                (now_iso, cid),
            )
            conn.execute(
                "INSERT INTO contact_tasks (contact_id, title, due_date, done, created_at) VALUES (?, ?, ?, 0, ?)",
                (cid, f"🚨 Escalade Agent WA 24/7 ({push_name or phone}) : {body[:90]}", today_str, now_iso),
            )

    if status == "sent" and analysis.get("reply"):
        def _bg_send():
            try:
                import wa_client
                wa_client.send_message(
                    phone=phone,
                    text=analysis["reply"],
                    jid=jid,
                    contact_id=cid,
                    log_activity=True,
                    workspace_id=int(workspace_id or 1),
                )
            except Exception:
                pass

        threading.Thread(target=_bg_send, daemon=True).start()

    return {"ok": True, "log_id": log_id, "status": status, **analysis}


def get_wa_agent_dashboard(workspace_id: int = 1, limit: int = 40) -> Dict[str, Any]:
    cfg = get_wa_agent_config()
    with db.get_conn() as conn:
        logs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT l.*, c.full_name AS crm_name, c.company AS crm_company, c.lead_score AS crm_score
                FROM wa_agent_logs l
                LEFT JOIN contacts c ON c.id = l.contact_id
                WHERE COALESCE(l.workspace_id, 1) = ?
                ORDER BY
                    CASE WHEN l.status IN ('handoff', 'draft') THEN 0 ELSE 1 END ASC,
                    l.id DESC
                LIMIT ?
                """,
                (int(workspace_id), int(limit)),
            ).fetchall()
        ]
        counts = {
            r["status"]: r["cnt"]
            for r in conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM wa_agent_logs WHERE COALESCE(workspace_id, 1) = ? GROUP BY status",
                (int(workspace_id),),
            ).fetchall()
        }
    return {
        "config": cfg,
        "counts": {
            "draft": int(counts.get("draft", 0)),
            "handoff": int(counts.get("handoff", 0)),
            "sent": int(counts.get("sent", 0)),
            "dismissed": int(counts.get("dismissed", 0)),
        },
        "logs": logs,
    }


def approve_wa_agent_draft(log_id: int, edited_reply: Optional[str] = None) -> Dict[str, Any]:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM wa_agent_logs WHERE id = ?", (int(log_id),)).fetchone()
    if not row:
        return {"ok": False, "error": "Brouillon introuvable."}
    r = dict(row)
    text = (edited_reply if edited_reply is not None else r["reply_text"] or "").strip()
    if not text:
        return {"ok": False, "error": "Le message de réponse ne peut pas être vide."}

    import wa_client
    send_res = wa_client.send_message(
        phone=r["phone"],
        text=text,
        jid=r.get("jid") or "",
        contact_id=r.get("contact_id"),
        log_activity=True,
        workspace_id=int(r.get("workspace_id") or 1),
    )
    if not send_res.get("ok"):
        return {"ok": False, "error": send_res.get("error") or "Échec d'envoi WhatsApp."}

    now_iso = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE wa_agent_logs SET reply_text = ?, status = 'sent', handled_at = ? WHERE id = ?",
            (text, now_iso, int(log_id)),
        )
    return {"ok": True, "log_id": int(log_id), "status": "sent"}


def dismiss_wa_agent_draft(log_id: int) -> Dict[str, Any]:
    now_iso = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        cur = conn.execute(
            "UPDATE wa_agent_logs SET status = 'dismissed', handled_at = ? WHERE id = ?",
            (now_iso, int(log_id)),
        )
    return {"ok": cur.rowcount > 0, "log_id": int(log_id), "status": "dismissed"}


# ==============================================================================
# 2. RADAR D'INTENTION LIVE & SCORE PRÉDICTIF DE CLOSING
# ==============================================================================


def _window_from_hours(hours: List[int]) -> str:
    if not hours:
        return "09h–12h"
    avg_h = sum(hours) / len(hours)
    if avg_h < 12:
        return "08h–12h (Matin)"
    if avg_h < 16.5:
        return "13h–17h (Après-midi)"
    return "17h30–20h30 (Soirée)"


def _extract_hour(ts_str: str) -> Optional[int]:
    m = re.search(r"T(\d{2}):", str(ts_str or ""))
    if not m:
        m = re.search(r"\s(\d{2}):", str(ts_str or ""))
    if m:
        h = int(m.group(1))
        if 0 <= h <= 23:
            return h
    return None


def get_intent_radar(workspace_id: int = 1, limit: int = 40) -> Dict[str, Any]:
    """Build real-time closing intent & behavioral pulse radar from live DB tables."""
    ws_id = int(workspace_id)
    now_dt = datetime.now()
    since_7d = (now_dt - timedelta(days=7)).isoformat(timespec="seconds")
    since_30d = (now_dt - timedelta(days=30)).isoformat(timespec="seconds")

    signals: Dict[int, Dict[str, Any]] = {}
    pulse: List[Dict[str, Any]] = []
    hourly_buckets = {h: 0 for h in range(8, 23)}

    def _touch(cid: Optional[int], ts: str, points: int, kind: str, desc: str) -> None:
        h = _extract_hour(ts)
        if h is not None and 8 <= h <= 22:
            hourly_buckets[h] += 1
        if not cid:
            return
        entry = signals.setdefault(
            int(cid),
            {
                "score_boost": 0,
                "signals_count": 0,
                "wa_replies": 0,
                "email_opens": 0,
                "clicks": 0,
                "forms_orders": 0,
                "hours": [],
                "best_ts": "",
                "best_signal": "",
                "best_points": -1,
            },
        )
        entry["score_boost"] += points
        entry["signals_count"] += 1
        if h is not None:
            entry["hours"].append(h)
        if kind == "wa_in":
            entry["wa_replies"] += 1
        elif kind == "email_open":
            entry["email_opens"] += 1
        elif kind == "click":
            entry["clicks"] += 1
        elif kind in ("form", "order", "event", "quote"):
            entry["forms_orders"] += 1
        if ts >= entry["best_ts"] or points > entry["best_points"]:
            entry["best_ts"] = max(ts, entry["best_ts"])
            if points >= entry["best_points"]:
                entry["best_points"] = points
                entry["best_signal"] = desc

    with db.get_conn() as conn:
        # 1. Email opens (last 30d)
        for r in conn.execute(
            """
            SELECT l.contact_id, l.email, l.subject, l.opened_count, l.opened_at, c.full_name
            FROM email_logs l
            LEFT JOIN contacts c ON c.id = l.contact_id
            WHERE l.opened_count > 0 AND l.opened_at != ''
            ORDER BY l.opened_at DESC LIMIT 120
            """
        ).fetchall():
            pts = min(28, 12 + int(r["opened_count"] or 1) * 5)
            lbl = f"✉️ Email ouvert ({r['opened_count']}x) : {(r['subject'] or '')[:38]}"
            _touch(r["contact_id"], r["opened_at"], pts, "email_open", lbl)
            pulse.append({
                "kind": "email_open",
                "icon": "👁️",
                "contact_id": r["contact_id"],
                "who": r["full_name"] or r["email"],
                "detail": f"A ouvert « {(r['subject'] or 'Email MSF')[:45]} » ({r['opened_count']}x)",
                "at": r["opened_at"],
            })

        # 2. Tracked link clicks
        for r in conn.execute(
            """
            SELECT ce.contact_id, ce.clicked_at, tl.title, c.full_name, c.email
            FROM click_events ce
            LEFT JOIN tracked_links tl ON tl.id = ce.link_id
            LEFT JOIN contacts c ON c.id = ce.contact_id
            ORDER BY ce.clicked_at DESC LIMIT 100
            """
        ).fetchall():
            lbl = f"🔗 Lien cliqué : {(r['title'] or 'Offre MSF')[:36]}"
            _touch(r["contact_id"], r["clicked_at"], 25, "click", lbl)
            pulse.append({
                "kind": "click",
                "icon": "🔗",
                "contact_id": r["contact_id"],
                "who": r["full_name"] or r["email"] or "Visiteur",
                "detail": lbl,
                "at": r["clicked_at"],
            })

        # 3. Inbound WhatsApp replies
        for r in conn.execute(
            """
            SELECT m.contact_id, m.phone, m.push_name, m.body, m.sent_at, c.full_name
            FROM whatsapp_messages m
            LEFT JOIN contacts c ON c.id = m.contact_id
            WHERE m.from_me = 0 AND m.sent_at >= ?
            ORDER BY m.sent_at DESC LIMIT 160
            """,
            (since_30d,),
        ).fetchall():
            lbl = f"💬 Réponse WhatsApp : « {(r['body'] or '')[:42]} »"
            _touch(r["contact_id"], r["sent_at"], 30, "wa_in", lbl)
            pulse.append({
                "kind": "wa_in",
                "icon": "💬",
                "contact_id": r["contact_id"],
                "who": r["full_name"] or r["push_name"] or r["phone"],
                "detail": f"Message reçu : « {(r['body'] or '')[:48]} »",
                "at": r["sent_at"],
            })

        # 4. Forms, Event registrations, Catalog orders, Quotes (high commercial intent)
        for tbl_sql, kind, icon, pts, prefix in [
            (
                "SELECT contact_id, full_name AS who, dossier_num AS ref, submitted_at AS at FROM form_submissions ORDER BY id DESC LIMIT 40",
                "form", "📝", 35, "Dossier formation soumis",
            ),
            (
                "SELECT contact_id, full_name AS who, ticket_code AS ref, created_at AS at FROM event_registrations ORDER BY id DESC LIMIT 40",
                "event", "🎟️", 38, "Inscription Événement / Bootcamp",
            ),
            (
                "SELECT contact_id, customer_name AS who, item_title AS ref, created_at AS at FROM catalog_orders ORDER BY id DESC LIMIT 40",
                "order", "🛒", 40, "Commande Catalogue",
            ),
            (
                "SELECT contact_id, client_name AS who, title AS ref, created_at AS at FROM quotes ORDER BY id DESC LIMIT 40",
                "quote", "📄", 36, "Devis B2B / Formation",
            ),
        ]:
            try:
                for r in conn.execute(tbl_sql).fetchall():
                    lbl = f"{icon} {prefix} ({(r['ref'] or '')[:32]})"
                    _touch(r["contact_id"], r["at"], pts, kind, lbl)
                    pulse.append({
                        "kind": kind,
                        "icon": icon,
                        "contact_id": r["contact_id"],
                        "who": r["who"] or "Client",
                        "detail": lbl,
                        "at": r["at"],
                    })
            except Exception:
                pass

        # Fetch candidate contacts: active signals + top scored workspace contacts
        active_cids = list(signals.keys())[:250]
        base_rows: Dict[int, Dict[str, Any]] = {}
        if active_cids:
            ph = ",".join("?" for _ in active_cids)
            for r in conn.execute(
                f"SELECT * FROM contacts WHERE id IN ({ph}) AND COALESCE(workspace_id, 1) = ? AND status != 'unsubscribed'",
                [*active_cids, ws_id],
            ).fetchall():
                base_rows[int(r["id"])] = dict(r)
        for r in conn.execute(
            """
            SELECT * FROM contacts
            WHERE COALESCE(workspace_id, 1) = ? AND status != 'unsubscribed' AND lead_score >= 45
            ORDER BY lead_score DESC, updated_at DESC LIMIT 80
            """,
            (ws_id,),
        ).fetchall():
            base_rows.setdefault(int(r["id"]), dict(r))

    prospects: List[Dict[str, Any]] = []
    for cid, c in base_rows.items():
        sig = signals.get(cid, {})
        base_score = int(c.get("lead_score") or 0)
        st = (c.get("status") or "new").lower()
        st_bonus = {"client": 18, "followup": 15, "replied": 14, "contacted": 6}.get(st, 0)
        raw_prob = int(base_score * 0.55 + min(42, sig.get("score_boost", 0)) + st_bonus)
        closing_prob = max(8, min(98, raw_prob))
        temp = "hot" if closing_prob >= 70 else ("warm" if closing_prob >= 45 else "mild")

        has_real_em = db.is_real_email(c.get("email") or "")
        has_phone = bool((c.get("phone") or "").strip())
        if has_phone and (sig.get("wa_replies", 0) > 0 or not has_real_em):
            best_channel = "whatsapp"
        elif has_phone and closing_prob >= 70:
            best_channel = "whatsapp"
        elif has_real_em:
            best_channel = "email"
        else:
            best_channel = "whatsapp"

        trigger = sig.get("best_signal") or (
            f"Lead qualifié {c.get('company') or 'B2B'} (score {base_score})"
            if has_real_em
            else f"Contact WhatsApp actif ({c.get('country') or 'Togo'})"
        )
        if sig.get("forms_orders", 0) > 0:
            nba = {"code": "close_payment", "label": "Finaliser règlement / Confirmation VIP", "channel": best_channel}
        elif sig.get("wa_replies", 0) > 0:
            nba = {"code": "reply_wa", "label": "Répondre maintenant sur WhatsApp", "channel": "whatsapp"}
        elif has_phone and closing_prob >= 65:
            nba = {"code": "call_or_wa", "label": "Appeler ou relancer via WhatsApp", "channel": "whatsapp"}
        else:
            nba = {"code": "send_email", "label": "Envoyer proposition personnalisée", "channel": best_channel}

        prospects.append({
            "id": cid,
            "full_name": (c.get("full_name") or "").strip() or (c.get("email") if has_real_em else c.get("phone") or "Prospect"),
            "email": c.get("email") if has_real_em else "",
            "phone": c.get("phone") or "",
            "company": c.get("company") or "",
            "country": c.get("country") or "",
            "lead_score": base_score,
            "status": st,
            "closing_prob": closing_prob,
            "temperature": temp,
            "best_channel": best_channel,
            "best_window": _window_from_hours(sig.get("hours") or []),
            "trigger_signal": trigger,
            "signals_count": int(sig.get("signals_count", 0)),
            "next_best_action": nba,
        })

    prospects.sort(key=lambda x: (x["closing_prob"], x["signals_count"], x["lead_score"]), reverse=True)
    top_prospects = prospects[: max(1, min(100, int(limit)))]

    pulse.sort(key=lambda x: str(x.get("at") or ""), reverse=True)
    recent_7d_signals = sum(1 for p in pulse if str(p.get("at") or "") >= since_7d)
    peak_h = max(hourly_buckets.items(), key=lambda kv: kv[1])[0] if any(hourly_buckets.values()) else 10
    avg_prob = int(round(sum(p["closing_prob"] for p in top_prospects) / len(top_prospects))) if top_prospects else 0

    return {
        "ok": True,
        "summary": {
            "hot_count": sum(1 for p in prospects if p["temperature"] == "hot"),
            "warm_count": sum(1 for p in prospects if p["temperature"] == "warm"),
            "total_signals_7d": recent_7d_signals,
            "avg_closing_prob": avg_prob,
            "peak_hour": f"{peak_h:02d}h00",
        },
        "prospects": top_prospects,
        "live_pulse": pulse[:20],
        "hourly_heatmap": [{"hour": f"{h:02d}h", "count": hourly_buckets[h]} for h in range(8, 23)],
    }


# ==============================================================================
# 3. CENTRE GRANDS COMPTES B2B (ABM)
# ==============================================================================


def _domain_to_company(domain: str) -> str:
    labels = (domain or "").lower().split(".")
    core = labels[-2] if len(labels) >= 2 else labels[0]
    if core in ("co", "com", "org", "net", "gouv", "gov") and len(labels) >= 3:
        core = labels[-3]
    return " ".join(w.capitalize() for w in re.split(r"[-_]+", core) if w) or domain


def get_abm_accounts(
    workspace_id: int = 1,
    min_contacts: int = 2,
    q: str = "",
    limit: int = 50,
) -> Dict[str, Any]:
    """Cluster corporate B2B pro domains into target Enterprise ABM accounts."""
    ws_id = int(workspace_id)
    q_low = (q or "").strip().lower()
    with db.get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT id, email, full_name, role, company, country, industry, phone, mx_status, lead_score, status, tags
            FROM contacts
            WHERE COALESCE(workspace_id, 1) = ? AND {db.REAL_EMAIL_SQL} AND email_type = 'pro'
            """,
            (ws_id,),
        ).fetchall()

    grouped: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        em = (r["email"] or "").strip().lower()
        if "@" not in em:
            continue
        dom = em.split("@", 1)[1]
        if dom in db.PERSONAL_DOMAINS or dom.endswith(".local"):
            continue
        g = grouped.setdefault(
            dom,
            {
                "domain": dom,
                "website": f"https://{dom}",
                "company_names": {},
                "countries": {},
                "industries": {},
                "contacts_count": 0,
                "decision_makers": 0,
                "with_phone": 0,
                "mx_valid": 0,
                "clients": 0,
                "score_sum": 0,
                "abm_tagged": False,
            },
        )
        g["contacts_count"] += 1
        g["score_sum"] += int(r["lead_score"] or 0)
        comp = (r["company"] or "").strip()
        if comp and comp.lower() not in db.FAKE_COMPANY_NAMES:
            g["company_names"][comp] = g["company_names"].get(comp, 0) + 1
        ctry = (r["country"] or "").strip()
        if ctry:
            g["countries"][ctry] = g["countries"].get(ctry, 0) + 1
        ind = (r["industry"] or "").strip()
        if ind:
            g["industries"][ind] = g["industries"].get(ind, 0) + 1
        role_low = (r["role"] or "").lower()
        if role_low and any(w in role_low for w in enrichment.DECISION_MAKER_WORDS):
            g["decision_makers"] += 1
        if (r["phone"] or "").strip():
            g["with_phone"] += 1
        if r["mx_status"] == "valid":
            g["mx_valid"] += 1
        if (r["status"] or "") == "client":
            g["clients"] += 1
        if "abm:" in (r["tags"] or "").lower():
            g["abm_tagged"] = True

    accounts: List[Dict[str, Any]] = []
    for dom, g in grouped.items():
        cnt = g["contacts_count"]
        if cnt < max(1, int(min_contacts)):
            continue
        company_name = (
            max(g["company_names"].items(), key=lambda x: x[1])[0]
            if g["company_names"]
            else _domain_to_company(dom)
        )
        if q_low and q_low not in dom and q_low not in company_name.lower():
            continue
        top_country = max(g["countries"].items(), key=lambda x: x[1])[0] if g["countries"] else ""
        top_industry = max(g["industries"].items(), key=lambda x: x[1])[0] if g["industries"] else "Entreprise B2B"
        avg_score = int(round(g["score_sum"] / cnt))
        est_value = max(250000, cnt * 35000)
        power = min(100, int(cnt * 2 + g["decision_makers"] * 12 + g["with_phone"] * 6 + avg_score * 0.4))
        accounts.append({
            "domain": dom,
            "company_name": company_name,
            "website": g["website"],
            "country": top_country,
            "industry": top_industry,
            "contacts_count": cnt,
            "decision_makers_count": g["decision_makers"],
            "with_phone_count": g["with_phone"],
            "mx_valid_count": g["mx_valid"],
            "clients_count": g["clients"],
            "avg_score": avg_score,
            "estimated_b2b_value": est_value,
            "access_power": power,
            "abm_tagged": g["abm_tagged"],
        })

    accounts.sort(key=lambda a: (a["contacts_count"], a["decision_makers_count"], a["with_phone_count"]), reverse=True)
    top = accounts[: max(1, min(100, int(limit)))]
    return {
        "ok": True,
        "total_accounts": len(accounts),
        "total_pro_contacts_in_accounts": sum(a["contacts_count"] for a in accounts),
        "total_estimated_b2b_pipeline": sum(a["estimated_b2b_value"] for a in top),
        "accounts": top,
    }


def get_abm_account_detail(domain: str, workspace_id: int = 1) -> Dict[str, Any]:
    dom = (domain or "").strip().lower()
    if not dom or "@" in dom:
        return {"ok": False, "error": "Domaine invalide."}
    ws_id = int(workspace_id)
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT id, email, full_name, first_name, last_name, phone, role, company, country, industry,
                       lead_score, status, mx_status, tags
                FROM contacts
                WHERE COALESCE(workspace_id, 1) = ? AND LOWER(email) LIKE ? AND {db.REAL_EMAIL_SQL}
                ORDER BY
                    CASE WHEN TRIM(COALESCE(role, '')) != '' THEN 0 ELSE 1 END ASC,
                    lead_score DESC, id ASC
                """,
                (ws_id, f"%@{dom}"),
            ).fetchall()
        ]
    if not rows:
        return {"ok": False, "error": f"Aucun contact trouvé pour @{dom}."}
    comp = next((r["company"] for r in rows if (r.get("company") or "").strip()), _domain_to_company(dom))
    return {
        "ok": True,
        "domain": dom,
        "company_name": comp,
        "website": f"https://{dom}",
        "contacts_count": len(rows),
        "contacts": rows,
    }


def tag_abm_account(domain: str, workspace_id: int = 1) -> Dict[str, Any]:
    detail = get_abm_account_detail(domain, workspace_id=workspace_id)
    if not detail.get("ok"):
        return detail
    abm_tag = f"ABM: {detail['company_name']}"
    now_iso = datetime.now().isoformat(timespec="seconds")
    updated = 0
    with db.get_conn() as conn:
        for c in detail["contacts"]:
            new_tags = db.clean_contact_tags(db.merge_tags(c.get("tags") or "", abm_tag))
            if new_tags != (c.get("tags") or ""):
                conn.execute("UPDATE contacts SET tags = ?, updated_at = ? WHERE id = ?", (new_tags, now_iso, c["id"]))
                updated += 1
        # Save/update dynamic Smart Segment for 1-click campaign targeting
        import json
        flt_json = json.dumps({"channel": "email", "domain": detail["domain"]})
        existing_seg = conn.execute("SELECT id FROM smart_segments WHERE name = ?", (abm_tag,)).fetchone()
        if not existing_seg:
            conn.execute(
                "INSERT INTO smart_segments (name, filters_json, created_at) VALUES (?, ?, ?)",
                (abm_tag, flt_json, now_iso),
            )
    return {
        "ok": True,
        "domain": detail["domain"],
        "company_name": detail["company_name"],
        "tag": abm_tag,
        "contacts_tagged": len(detail["contacts"]),
        "updated": updated,
    }


def generate_abm_pitch(domain: str, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    detail = get_abm_account_detail(domain, workspace_id=ws_id)
    if not detail.get("ok"):
        return detail
    comp = detail["company_name"]
    cnt = detail["contacts_count"]
    contacts = detail["contacts"]
    lead_contact = contacts[0]
    first_n = (lead_contact.get("first_name") or lead_contact.get("full_name") or "").split(" ")[0]
    salut = f"Bonjour {first_n}," if first_n else f"Bonjour l'équipe {comp},"
    ws_name = (db.get_workspace(ws_id).get("name") or ("MSF GROUP" if ws_id == 1 else "Notre équipe")).strip()
    if ws_id == 1:
        subject = f"[{comp} × MSF GROUP] Proposition Programme Anglais Pro & IA Appliquée (Intra-Entreprise)"
        email_body = (
            f"{salut}\n\n"
            f"Nous accompagnons déjà plusieurs équipes et cadres ({cnt} profil(s) identifiés au sein de {comp} sur votre domaine @{detail['domain']}) "
            "dans la montée en compétences opérationnelle sur deux leviers stratégiques :\n\n"
            "1. **Anglais Professionnel & Affaires (Pôle 1 & 3)** : prise de parole en réunion, négociation, emails exécutifs et préparation certifications — 100 % orienté métier.\n"
            "2. **Productivité & Intelligence Artificielle Appliquée** : automatisation des rapports, présentations de direction et outils digitaux pour gagner 5 à 8 heures par semaine par collaborateur.\n\n"
            f"Je vous propose un **Mini-Audit & Test de Niveau gratuit** pour un groupe pilote de 5 à 15 collaborateurs de {comp} (en présentiel dans vos locaux / à notre centre d'Avédji ou en visio).\n\n"
            "Êtes-vous disponible cette semaine pour un échange de 15 minutes ?\n\n"
            "Cordialement,\nMSF GROUP — Direction Partenariats B2B\nLomé · +228 98 06 89 85"
        )
        wa_body = (
            f"{salut} 👋\n"
            f"C'est MSF GROUP. Nous proposons pour les équipes de *{comp}* un programme pilote **Anglais Pro + Productivité IA** "
            "(avec audit & test de niveau offerts).\n"
            "Puis-je vous envoyer la plaquette synthétique B2B en 1 page ?"
        )
    else:
        subject = f"[{comp} × {ws_name}] Proposition de partenariat & accompagnement B2B"
        email_body = (
            f"{salut}\n\n"
            f"Nous accompagnons les équipes professionnelles ({cnt} contact(s) identifié(s) au sein de {comp} sur @{detail['domain']}) "
            f"avec les solutions de {ws_name}.\n\n"
            "Êtes-vous disponible cette semaine pour un échange rapide de 15 minutes afin d'étudier vos priorités ?\n\n"
            f"Cordialement,\n{ws_name} — Direction Partenariats B2B"
        )
        wa_body = (
            f"{salut} 👋\n"
            f"C'est {ws_name}. Nous serions ravis de vous présenter nos solutions dédiées aux équipes de *{comp}*.\n"
            "Puis-je vous envoyer notre présentation synthétique en 1 page ?"
        )
    return {
        "ok": True,
        "domain": detail["domain"],
        "company_name": comp,
        "contacts_count": cnt,
        "primary_contact": lead_contact,
        "subject": subject,
        "email_body": email_body,
        "whatsapp_body": wa_body,
    }


# ==============================================================================
# 4. SIMULATEUR FINANCIER « WHAT-IF » 90 JOURS
# ==============================================================================

_WHATIF_OFFER_PRESETS = {
    "bootcamp": {"label": "Bootcamp Express 2027 (Individuel)", "price": 10000, "comm_rate": 0.10},
    "bootcamp_duo": {"label": "Bootcamp Express 2027 (Duo)", "price": 15000, "comm_rate": 0.10},
    "workshop_avance_pro": {"label": "Workshop Avance 2027 (Pro Solo)", "price": 10000, "comm_rate": 0.10},
    "workshop_avance_duo": {"label": "Workshop Avance 2027 (Pro Duo)", "price": 15000, "comm_rate": 0.10},
    "ia_recherche": {"label": "IA Recherche Scientifique (90% Pratique)", "price": 25000, "comm_rate": 0.12},
    "puericulture": {"label": "Certificat Puériculture (90% Pratique)", "price": 45000, "comm_rate": 0.12},
    "auto_sante": {"label": "Automatisation Santé (90% Pratique)", "price": 30000, "comm_rate": 0.12},
    "home_tuition_kids": {"label": "Home Tuition Kids 8-16 ans (Mensuel)", "price": 35000, "comm_rate": 0.12},
    "miniapp_commerce_pro": {"label": "Mini-App Commerce Pack Pro", "price": 150000, "comm_rate": 0.10},
    "formation": {"label": "Formation Anglais Intensive", "price": 35000, "comm_rate": 0.15},
    "ebook": {"label": "Livre « Zéro Blocage »", "price": 5000, "comm_rate": 0.15},
    "b2b": {"label": "Contrat Intra-Entreprise B2B", "price": 350000, "comm_rate": 0.10},
}


def run_whatif_simulation(params: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    """Compute a grounded 30/60/90-day financial & pipeline projection from real DB ceilings."""
    stats = db.get_stats(workspace_id=workspace_id)
    email_cap = max(1, int(stats.get("email_contacts_total", 0)))
    wa_cap = max(1, int(stats.get("whatsapp_contacts_total", 0)))

    offer_key = (params.get("offer_key") or "bootcamp").strip().lower()
    preset = _WHATIF_OFFER_PRESETS.get(offer_key, _WHATIF_OFFER_PRESETS["bootcamp"])
    unit_price = max(500.0, float(params.get("unit_price") or preset["price"]))
    comm_rate = float(params.get("commission_rate") if params.get("commission_rate") is not None else preset["comm_rate"])
    if comm_rate > 1:
        comm_rate = comm_rate / 100.0

    wa_contacts_per_week = min(wa_cap, max(0, int(params.get("wa_per_week", 250))))
    email_contacts_per_week = min(email_cap, max(0, int(params.get("email_per_week", 600))))
    wa_conv_pct = max(0.2, min(35.0, float(params.get("wa_conv_pct", 3.5))))
    email_conv_pct = max(0.1, min(20.0, float(params.get("email_conv_pct", 1.2))))

    # 13 weeks = 90 days; M1=4.3w, M2=4.3w, M3=4.4w
    total_wa_90 = min(wa_cap * 2, int(round(wa_contacts_per_week * 13)))
    total_em_90 = min(email_cap * 2, int(round(email_contacts_per_week * 13)))

    wa_sales_90 = int(round(total_wa_90 * (wa_conv_pct / 100.0)))
    em_sales_90 = int(round(total_em_90 * (email_conv_pct / 100.0)))
    total_sales_90 = wa_sales_90 + em_sales_90

    wa_rev_90 = round(wa_sales_90 * unit_price)
    em_rev_90 = round(em_sales_90 * unit_price)
    total_rev_90 = wa_rev_90 + em_rev_90
    comm_90 = round(total_rev_90 * comm_rate)
    net_90 = total_rev_90 - comm_90

    # Ramp-up curve (Month 1 = 26%, Month 2 = 34%, Month 3 = 40% due to 1-3-7 follow-ups)
    m1_rev = round(total_rev_90 * 0.26)
    m2_rev = round(total_rev_90 * 0.34)
    m3_rev = total_rev_90 - m1_rev - m2_rev

    return {
        "ok": True,
        "ceilings": {
            "email_contacts_total": int(stats.get("email_contacts_total", 0)),
            "email_pro_count": int(stats.get("email_pro_count", 0)),
            "whatsapp_contacts_total": int(stats.get("whatsapp_contacts_total", 0)),
            "multichannel_count": int(stats.get("multichannel_count", 0)),
        },
        "inputs": {
            "offer_key": offer_key,
            "offer_label": preset["label"],
            "unit_price": unit_price,
            "commission_rate": round(comm_rate * 100, 1),
            "wa_per_week": wa_contacts_per_week,
            "email_per_week": email_contacts_per_week,
            "wa_conv_pct": wa_conv_pct,
            "email_conv_pct": email_conv_pct,
        },
        "projection_90d": {
            "total_sales": total_sales_90,
            "wa_sales": wa_sales_90,
            "email_sales": em_sales_90,
            "total_revenue": total_rev_90,
            "wa_revenue": wa_rev_90,
            "email_revenue": em_rev_90,
            "team_commissions": comm_90,
            "net_margin": net_90,
            "monthly_curve": [
                {"label": "Jours 1–30 (M1)", "revenue": m1_rev, "cumulative": m1_rev},
                {"label": "Jours 31–60 (M2)", "revenue": m2_rev, "cumulative": m1_rev + m2_rev},
                {"label": "Jours 61–90 (M3)", "revenue": m3_rev, "cumulative": total_rev_90},
            ],
        },
    }


def commit_whatif_plan(params: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    """Turn a What-If simulation into concrete CRM tasks so execution starts immediately."""
    sim = run_whatif_simulation(params, workspace_id=workspace_id)
    inp = sim["inputs"]
    proj = sim["projection_90d"]
    now_dt = datetime.now()
    now_iso = now_dt.isoformat(timespec="seconds")

    with db.get_conn() as conn:
        top_c = conn.execute(
            "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? ORDER BY lead_score DESC, id ASC LIMIT 1",
            (int(workspace_id),),
        ).fetchone()
        anchor_cid = int(top_c["id"]) if top_c else 1
        tasks_to_create = [
            (
                anchor_cid,
                f"🚀 Plan 90j [{inp['offer_label']}] : Campagne WhatsApp ({inp['wa_per_week']}/sem.)",
                (now_dt + timedelta(days=1)).strftime("%Y-%m-%d"),
                now_iso,
            ),
            (
                anchor_cid,
                f"✉️ Plan 90j [{inp['offer_label']}] : Séquence Email Pro ({inp['email_per_week']}/sem.)",
                (now_dt + timedelta(days=2)).strftime("%Y-%m-%d"),
                now_iso,
            ),
            (
                anchor_cid,
                f"📊 Revue Objectif M1 Plan 90j — Cible {proj['total_sales']} ventes ({proj['total_revenue']:,} F)".replace(",", " "),
                (now_dt + timedelta(days=30)).strftime("%Y-%m-%d"),
                now_iso,
            ),
        ]
        conn.executemany(
            "INSERT INTO contact_tasks (contact_id, title, due_date, done, created_at) VALUES (?, ?, ?, 0, ?)",
            tasks_to_create,
        )
    return {
        "ok": True,
        "tasks_created": len(tasks_to_create),
        "simulation": sim,
    }


# ==============================================================================
# 5. JARVIS MSF — VOICE & TEXT EXECUTIVE COPILOT
# ==============================================================================


def execute_jarvis_command(
    prompt: str,
    workspace_id: int = 1,
    username: str = "",
) -> Dict[str, Any]:
    """Understand French voice/text executive commands and act on the live database."""
    raw = (prompt or "").strip()
    low = raw.lower()
    ws_id = int(workspace_id or 1)

    if not raw:
        return {
            "ok": True,
            "intent": "help",
            "title": "JARVIS MSF — Prêt à vous assister",
            "spoken_text": "Bonjour Directeur. Je suis JARVIS MSF. Demandez-moi le bilan du jour, un contact, un grand compte B2B, ou la création d'un rappel.",
            "kpis": [],
            "contacts": [],
            "suggestions": [
                "Bilan du jour et santé de la base",
                "Qui sont les prospects chauds à closer maintenant ?",
                "Montre les grands comptes B2B (Ecobank, Banque Atlantique)",
                "Cherche les contacts WhatsApp au Togo",
            ],
        }

    # 1. Create reminder / task ("rappelle", "tâche", "relancer ... demain")
    if any(k in low for k in ("rappel", "rappelle", "tâche", "tache", "note à faire")):
        days_offset = 1 if "demain" in low else (7 if "semaine" in low else 0)
        due_dt = (datetime.now() + timedelta(days=days_offset)).strftime("%Y-%m-%d")
        now_iso = datetime.now().isoformat(timespec="seconds")
        with db.get_conn() as conn:
            # Try matching a contact name inside prompt
            words = [w for w in re.findall(r"[a-zA-ZÀ-ÿ]{3,}", raw) if w.lower() not in ("rappel", "rappelle", "demain", "moi", "tâche", "tache", "pour", "avec", "relancer", "appeler")]
            hit = None
            for w in words[:4]:
                hit = conn.execute(
                    "SELECT id, full_name, email, phone FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND LOWER(full_name) LIKE ? ORDER BY lead_score DESC LIMIT 1",
                    (ws_id, f"%{w.lower()}%"),
                ).fetchone()
                if hit:
                    break
            if not hit:
                hit = conn.execute(
                    "SELECT id, full_name, email, phone FROM contacts WHERE COALESCE(workspace_id, 1) = ? ORDER BY lead_score DESC LIMIT 1",
                    (ws_id,),
                ).fetchone()
            cid = int(hit["id"]) if hit else 1
            cname = (hit["full_name"] or hit["email"] or hit["phone"]) if hit else "Général"
            conn.execute(
                "INSERT INTO contact_tasks (contact_id, title, due_date, done, created_at) VALUES (?, ?, ?, 0, ?)",
                (cid, f"🎙️ JARVIS : {raw[:120]}", due_dt, now_iso),
            )
        return {
            "ok": True,
            "intent": "create_task",
            "title": "✅ Rappel créé dans votre CRM",
            "spoken_text": f"C'est noté. J'ai créé le rappel pour {cname} à la date du {due_dt}.",
            "action_taken": f"Tâche ajoutée pour {cname} (échéance : {due_dt})",
            "kpis": [{"label": "Contact lié", "value": cname}, {"label": "Échéance", "value": due_dt}],
            "contacts": [dict(hit)] if hit else [],
        }

    # 2. Activate / check WhatsApp Agent
    if "agent" in low and ("whatsapp" in low or "wa" in low or "autopilot" in low):
        if any(k in low for k in ("active", "activer", "démarre", "demarre", "allume")):
            mode = "autopilot" if "autonome" in low else "copilot"
            cfg = save_wa_agent_config(enabled=True, mode=mode)
            return {
                "ok": True,
                "intent": "wa_agent_toggle",
                "title": f"🤖 Agent WhatsApp activé ({cfg['mode'].upper()})",
                "spoken_text": f"L'Agent WhatsApp 24 heures sur 24 est maintenant activé en mode {cfg['mode']}.",
                "ui_action": {"type": "open_future_subtab", "subtab": "agent"},
                "kpis": [{"label": "Statut Agent", "value": "ACTIF"}, {"label": "Mode", "value": cfg["mode"].upper()}],
            }
        if any(k in low for k in ("désactive", "desactive", "stop", "coupe", "éteins", "eteins")):
            cfg = save_wa_agent_config(enabled=False)
            return {
                "ok": True,
                "intent": "wa_agent_toggle",
                "title": "🤖 Agent WhatsApp mis en pause",
                "spoken_text": "L'Agent WhatsApp 24 heures sur 24 est maintenant désactivé.",
                "ui_action": {"type": "open_future_subtab", "subtab": "agent"},
                "kpis": [{"label": "Statut Agent", "value": "PAUSE"}],
            }

    # 3. Navigate UI directly
    nav_targets = [
        ("codir", ("codir", "salle 3d", "boardroom")),
        ("future-lab", ("futur", "jarvis", "radar", "abm", "simulateur")),
        ("contacts", ("onglet contacts", "ouvre contacts", "liste contacts")),
        ("conversion", ("prospection whatsapp", "ouvre whatsapp", "boîte whatsapp")),
        ("emailing", ("emailing", "campagne email")),
        ("payments", ("finances", "paiements", "devis")),
        ("training-forms", ("bootcamp", "événement", "evenement", "formulaires")),
    ]
    if any(v in low for v in ("ouvre", "va sur", "affiche l'onglet", "montre l'onglet", "aller sur")):
        for tab_id, kws in nav_targets:
            if any(k in low for k in kws):
                return {
                    "ok": True,
                    "intent": "navigate",
                    "title": f"🧭 Navigation vers {tab_id}",
                    "spoken_text": f"J'ouvre la section demandée immédiatement.",
                    "ui_action": {"type": "switch_tab", "tab": tab_id},
                    "kpis": [],
                    "contacts": [],
                }

    # 4. Hot prospects / Intent Radar
    if any(k in low for k in ("chaud", "radar", "intention", "closer", "prêt", "pret", "prioritaire")):
        radar = get_intent_radar(workspace_id=ws_id, limit=6)
        top = radar["prospects"][:5]
        s = radar["summary"]
        first_who = top[0]["full_name"] if top else "aucun prospect détecté"
        return {
            "ok": True,
            "intent": "intent_radar",
            "title": "🧬 Top Prospects à Closer Maintenant",
            "spoken_text": (
                f"Vous avez {s['hot_count']} prospects brûlants et {s['total_signals_7d']} signaux cette semaine. "
                f"Votre priorité numéro 1 est {first_who} avec une probabilité de closing de {top[0]['closing_prob'] if top else 0} pour cent."
            ),
            "ui_action": {"type": "open_future_subtab", "subtab": "radar"},
            "kpis": [
                {"label": "Brûlants (≥70%)", "value": str(s["hot_count"])},
                {"label": "Signaux 7j", "value": str(s["total_signals_7d"])},
                {"label": "Heure Pic", "value": s["peak_hour"]},
            ],
            "contacts": top,
        }

    # 5. Enterprise ABM Accounts
    if any(k in low for k in ("grand compte", "grands comptes", "abm", "entreprise", "ecobank", "banque", "société", "societe")):
        abm = get_abm_accounts(workspace_id=ws_id, min_contacts=2, limit=6)
        top_acc = abm["accounts"][:4]
        names = ", ".join(f"{a['company_name']} ({a['contacts_count']})" for a in top_acc[:3])
        return {
            "ok": True,
            "intent": "abm_accounts",
            "title": f"🏢 {abm['total_accounts']} Grands Comptes B2B détectés",
            "spoken_text": (
                f"Votre base contient {abm['total_accounts']} entreprises avec plusieurs décideurs, notamment {names}."
            ),
            "ui_action": {"type": "open_future_subtab", "subtab": "abm"},
            "kpis": [
                {"label": "Entreprises cibles", "value": str(abm["total_accounts"])},
                {"label": "Contacts B2B groupés", "value": f"{abm['total_pro_contacts_in_accounts']:,}".replace(",", " ")},
                {"label": "Top 1", "value": f"{top_acc[0]['company_name']} ({top_acc[0]['contacts_count']})" if top_acc else "—"},
            ],
            "abm_accounts": top_acc,
        }

    # 6. Search Contacts directly ("cherche", "trouve", "liste", "qui est")
    if any(k in low for k in ("cherche", "trouve", "recherch", "togo", "bénin", "benin", "ivoire", "gmail", "whatsapp")):
        channel = "whatsapp" if "whatsapp" in low else ("email" if "email" in low else "")
        country = ""
        for cname in ("Togo", "Bénin", "Côte d'Ivoire", "Sénégal", "Mali", "France", "Canada"):
            if cname.lower().replace("é", "e").replace("ô", "o") in low.replace("é", "e").replace("ô", "o"):
                country = cname
                break
        # Clean keyword query
        q_clean = re.sub(
            r"\b(cherche|trouve|recherche|montre|affiche|les|des|contacts?|whatsapp|emails?|au|en|du|de|à|a|togo|bénin|benin|france|côte d'ivoire)\b",
            " ",
            low,
        ).strip()
        q_clean = re.sub(r"\s+", " ", q_clean)
        items, total = db.query_contacts(
            q=q_clean if len(q_clean) >= 2 else "",
            channel=channel,
            country=country,
            workspace_id=ws_id,
            sort_by="score_desc",
            page=1,
            per_page=6,
        )
        return {
            "ok": True,
            "intent": "search_contacts",
            "title": f"🔍 {total:,} contact(s) trouvé(s)".replace(",", " "),
            "spoken_text": f"J'ai trouvé {total} contacts correspondants. Voici les {len(items)} profils les mieux scorés.",
            "kpis": [{"label": "Total trouvés", "value": f"{total:,}".replace(",", " ")}, {"label": "Canal", "value": channel or "Tous"}],
            "contacts": items,
        }

    # 7. Default / KPIs & Executive Briefing ("bilan", "ca", "combien", "stat", "santé", "base")
    stats = db.get_stats(workspace_id=ws_id)
    with db.get_conn() as conn:
        collected = float(
            conn.execute("SELECT COALESCE(SUM(amount_paid), 0) FROM student_payments").fetchone()[0] or 0
        )
        pending_tasks = conn.execute("SELECT COUNT(*) FROM contact_tasks WHERE done = 0").fetchone()[0]
    em_tot = stats["email_contacts_total"]
    wa_tot = stats["whatsapp_contacts_total"]
    pro_tot = stats["email_pro_count"]
    return {
        "ok": True,
        "intent": "executive_brief",
        "title": "📊 Bilan Exécutif MSF GROUP",
        "spoken_text": (
            f"Voici votre point en direct : {collected:,.0f} francs CFA encaissés, "
            f"{em_tot} emails propres dont {pro_tot} professionnels, "
            f"{wa_tot} contacts WhatsApp, et {pending_tasks} tâches en attente."
        ).replace(",", " "),
        "kpis": [
            {"label": "Encaissé réel", "value": f"{collected:,.0f} F".replace(",", " ")},
            {"label": "Base Emails", "value": f"{em_tot:,}".replace(",", " ")},
            {"label": "Base WhatsApp", "value": f"{wa_tot:,}".replace(",", " ")},
            {"label": "Emails Pro B2B", "value": f"{pro_tot:,}".replace(",", " ")},
        ],
        "suggestions": [
            "Qui sont les prospects chauds à closer ?",
            "Montre les grands comptes B2B",
            "Rappelle-moi demain de relancer les inscriptions",
            "Ouvre le Simulateur What-If",
        ],
    }
