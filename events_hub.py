import json
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import db
import licensing
import payments_hub
import premium_hub
import wa_client

DEFAULT_EVENT_SLUG = "lome-digital-ai-summit"
BOOTCAMP_EVENT_SLUG = "bootcamp-ia-anglais"
BOOTCAMP_FLYER_URL = "/static/flyers/bootcamp-ia-anglais-dec2026.jpg"
BOOTCAMP_2027_SLUG = "bootcamp-express-2027"
BOOTCAMP_2027_FLYER_URL = "/static/flyers/bootcamp-express-2027.jpg"
WORKSHOP_AVANCE_2027_SLUG = "workshop-avance-2027"
WORKSHOP_AVANCE_2027_FLYER_URL = "/static/flyers/workshop-avance-2027.jpg"
IA_RECHERCHE_SLUG = "ia-recherche-scientifique"
IA_RECHERCHE_FLYER_URL = "/static/flyers/ia-recherche-scientifique.jpg"
PUERICULTURE_SLUG = "certificat-puericulture-petite-enfance"
PUERICULTURE_FLYER_URL = "/static/flyers/certificat-puericulture-petite-enfance.jpg"
AUTO_SANTE_SLUG = "automatisation-sante"
AUTO_SANTE_FLYER_URL = "/static/flyers/automatisation-sante.jpg"
HOME_TUITION_KIDS_SLUG = "home-tuition-kids-8-16"
HOME_TUITION_KIDS_FLYER_URL = "/static/flyers/home-tuition-kids-8-16.jpg"
WORKSHOP_AVANCE_S2_SLUG = "workshop-avance-2027-s2"
WORKSHOP_AVANCE_S2_FLYER_MATIN = "/static/flyers/workshop-avance-2027-s2-matin.jpg"
WORKSHOP_AVANCE_S2_FLYER_PRO = "/static/flyers/workshop-avance-2027-s2-pro.jpg"
WORKSHOP_AVANCE_S2_FLYER_VISIO = "/static/flyers/workshop-avance-2027-s2-visio.jpg"
BOOTCAMP_PHONES = "+228 78 26 10 96 / +228 71 80 12 64"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _bootcamp_defaults() -> Dict[str, Any]:
    return {
        "title": "Bootcamp IA & Anglais — Boostez votre travail et vos études !",
        "subtitle": "2 samedis intensifs (12 & 19 Déc.) pour maîtriser l'IA au quotidien et l'anglais professionnel.",
        "event_date": "2026-12-12",
        "event_time": "Samedis 12 & 19 Décembre • 6h pratiques (2×3h)",
        "location": "Avédji Limousine • Carrefour Adroukpapé (En face de Monsieur Thé), Lomé",
        "price": 10000.0,
        "pro_price": 25000.0,
        "flyer_url": BOOTCAMP_FLYER_URL,
        "contact_phones": BOOTCAMP_PHONES,
        "speakers": [
            {
                "name": "Sam. 12 Déc. (3h)",
                "role": "IA & Productivité Quotidienne",
                "topic": "ChatGPT / Gemini (emails, rapports & mémoires 2× plus vite)",
            },
            {
                "name": "Outils Pro",
                "role": "Bureautique & Data IA",
                "topic": "Présentations pro & analyse de données Excel avec l'IA",
            },
            {
                "name": "Sam. 19 Déc. (3h)",
                "role": "Prompting Professionnel",
                "topic": "Rédiger des prompts efficaces en anglais",
            },
            {
                "name": "Coach Oral IA",
                "role": "Anglais Oral en Temps Réel",
                "topic": "Pratiquer l'anglais oral & corriger ses fautes en temps réel",
            },
        ],
        "perks": [
            "🤖 Assistant IA configuré pour votre métier / études",
            "📄 CV professionnel en anglais optimisé par l'IA",
            "🎓 Attestation de participation MSF GROUP",
            "⚡ Méthode 100 % pratique dès la 1ère heure",
        ],
    }


def _bootcamp_2027_defaults() -> Dict[str, Any]:
    return {
        "title": "Bootcamp Express : Démarrer 2027 avec une Longueur d'Avance",
        "subtitle": "Bilan 2026 • Objectifs & Plan d'Action 2027 • IA Appliquée • Anglais Pro & Remote Work",
        "event_date": "2026-12-19",
        "event_time": "Samedi 19 & Dimanche 20 Décembre 2026 • 09h00 – 15h00 (100% Pratique)",
        "location": "MSF GROUP — Avédji Limousine, Carrefour Adroukpapé (En face de Monsieur Thé), Lomé",
        "price": 10000.0,
        "pro_price": 15000.0,
        "capacity": 15,
        "flyer_url": BOOTCAMP_2027_FLYER_URL,
        "contact_phones": BOOTCAMP_PHONES,
        "speakers": [
            {
                "name": "Jour 1 (Sam. 19 Déc.) · 09h00 – 10h30",
                "role": "Module 1 : Bilan de l'année 2026",
                "topic": "Diagnostic guidé de vos performances, identification de vos forces et axes d'amélioration.",
            },
            {
                "name": "Jour 1 (Sam. 19 Déc.) · 10h30 – 12h30",
                "role": "Module 2 : Objectifs & Plan d'Action 2027",
                "topic": "Définition des objectifs 2027 et génération d'un plan d'action trimestriel pragmatique avec ChatGPT & Gemini.",
            },
            {
                "name": "Jour 1 (Sam. 19 Déc.) · 13h00 – 15h00",
                "role": "Module 3 : Fondations Pro & Remote Work",
                "topic": "Atelier pratique : création de votre CV international (Français & Anglais) et optimisation de votre profil LinkedIn.",
            },
            {
                "name": "Jour 2 (Dim. 20 Déc.) · 09h00 – 13h00",
                "role": "Module 4 : Anglais Pro & Simulations",
                "topic": "Vocabulaire professionnel, rédaction d'e-mails, pitch de présentation et simulations d'entretiens en anglais.",
            },
            {
                "name": "Jour 2 (Dim. 20 Déc.) · 13h30 – 15h00",
                "role": "Module 5 : Application MSF & Clôture",
                "topic": "Installation de l'application conçue par MSF Group, paramétrage de vos objectifs 2027 et remise des livrables.",
            },
        ],
        "perks": [
            "📱 Application Exclusive MSF Group (OFFERTE) : installée sur votre appareil pour suivre, piloter et mesurer vos objectifs 2027 au quotidien",
            "📋 Plan d'Action 2027 complet : structuré, chiffré et prêt à être exécuté dès le 1er janvier",
            "💼 Pack Carrière International : CV moderne Français & Anglais + Profil LinkedIn optimisé par l'IA",
            "🎓 Attestation de Participation MSF Group : valorisant vos compétences pratiques en IA appliquée et communication professionnelle",
            "💻 Limité à 15 participants (suivi personnalisé) · Venez avec votre smartphone (et ordinateur portable si possible)",
        ],
    }


def ensure_bootcamp_2027_event(workspace_id: int = 1) -> Dict[str, Any]:
    """Ensure the Bootcamp Express 2027 event exists for the workspace."""
    ws_id = int(workspace_id or 1)
    slug = BOOTCAMP_2027_SLUG if ws_id == 1 else f"{BOOTCAMP_2027_SLUG}-ws{ws_id}"
    bc = _bootcamp_2027_defaults()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM vip_events WHERE slug = ?",
            (slug,),
        ).fetchone()
        if row:
            return _hydrate_event(dict(row))
        now = _now()
        conn.execute(
            """
            INSERT OR IGNORE INTO vip_events (
                slug, title, subtitle, event_date, event_time, location,
                price, pro_price, currency, capacity, flyer_url, contact_phones,
                speakers_json, perks_json, trial_days, workspace_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                slug,
                bc["title"],
                bc["subtitle"],
                bc["event_date"],
                bc["event_time"],
                bc["location"],
                bc["price"],
                bc["pro_price"],
                "FCFA",
                bc["capacity"],
                bc["flyer_url"],
                bc["contact_phones"],
                json.dumps(bc["speakers"], ensure_ascii=False),
                json.dumps(bc["perks"], ensure_ascii=False),
                7,
                ws_id,
                now,
            ),
        )
        row2 = conn.execute("SELECT * FROM vip_events WHERE slug = ?", (slug,)).fetchone()
        return _hydrate_event(dict(row2)) if row2 else {}


def _workshop_avance_2027_defaults() -> Dict[str, Any]:
    return {
        "title": "Prenez de l'Avance sur 2027 — Workshop Pratique & IA",
        "subtitle": "Du bilan vérité sans filtre au plan pragmatique automatisé par l'IA, avec Live Build App (30 min). Format hybride : En salle (Avédji) & En ligne.",
        "event_date": "2026-12-19",
        "event_time": "Samedi 19 Déc. 2026 • 14h00 – 18h00 (Hybride : Avédji & En ligne)",
        "location": "Avédji Limousine (Face M. Thé), Lomé & En ligne",
        "price": 3500.0,
        "pro_price": 10000.0,
        "capacity": 60,
        "flyer_url": WORKSHOP_AVANCE_2027_FLYER_URL,
        "contact_phones": "+228 78 26 10 96 / 71 80 12 64",
        "speakers": [
            {"name": "Étape 1", "role": "1. Bilan Vérité Sans Filtre", "topic": "Prenez conscience de votre réalité actuelle avant de fixer vos objectifs 2027."},
            {"name": "Étape 2", "role": "2. Autopsie des Facteurs d'Échec", "topic": "Identifiez les 6 freins réels qui bloquaient vos résultats après janvier."},
            {"name": "Étape 3", "role": "3. Objectifs & Plan Pragmatique", "topic": "Définissez étapes, stratégies, KPI mesurables, actions, tâches et ressources."},
            {"name": "Étape 4", "role": "4. IA & Live Build App (30 min)", "topic": "Automatisez vos objectifs avec l'IA et créez en direct votre plateforme dédiée."},
            {"name": "Étape 5", "role": "5. Confiance, Discipline & Rigueur", "topic": "Installez un système de revues simples pour tenir vos engagements toute l'année."},
        ],
        "perks": [
            "📋 Fiche Bilan Vérité & Vision 2027",
            "📊 Plan Pragmatique (KPI, Tâches, Ressources)",
            "💻 Plateforme « MSF Cap 2027 » (Live 30 min)",
            "🛡️ Méthode Constance, Discipline & Rigueur",
            "🌐 Format hybride : En salle (Avédji) & En ligne · 0 % théorie creuse · Passage à l'action immédiat",
        ],
    }


def ensure_workshop_avance_2027_event(workspace_id: int = 1) -> Dict[str, Any]:
    """Ensure the Workshop 'Prenez de l'Avance sur 2027' event exists for the workspace."""
    ws_id = int(workspace_id or 1)
    slug = WORKSHOP_AVANCE_2027_SLUG if ws_id == 1 else f"{WORKSHOP_AVANCE_2027_SLUG}-ws{ws_id}"
    ws_ev = _workshop_avance_2027_defaults()
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM vip_events WHERE slug = ?", (slug,)).fetchone()
        if row:
            return _hydrate_event(dict(row))
        now = _now()
        conn.execute(
            """
            INSERT OR IGNORE INTO vip_events (
                slug, title, subtitle, event_date, event_time, location,
                price, pro_price, currency, capacity, flyer_url, contact_phones,
                speakers_json, perks_json, trial_days, workspace_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                slug, ws_ev["title"], ws_ev["subtitle"], ws_ev["event_date"], ws_ev["event_time"],
                ws_ev["location"], ws_ev["price"], ws_ev["pro_price"], "FCFA", ws_ev["capacity"],
                ws_ev["flyer_url"], ws_ev["contact_phones"],
                json.dumps(ws_ev["speakers"], ensure_ascii=False),
                json.dumps(ws_ev["perks"], ensure_ascii=False),
                7, ws_id, now,
            ),
        )
        row2 = conn.execute("SELECT * FROM vip_events WHERE slug = ?", (slug,)).fetchone()
        return _hydrate_event(dict(row2)) if row2 else {}


def _ia_recherche_defaults() -> Dict[str, Any]:
    return {
        "title": "IA Appliquée à la Recherche Scientifique — 90 % Pratique",
        "subtitle": "Maîtrisez la revue de littérature sans hallucination, Zotero + IA, l'analyse statistique SPSS/R/Python et la rédaction IMRAD prête pour publication.",
        "event_date": "2027-01-16",
        "event_time": "6 Ateliers Pratiques (Sam. 16, 23 & 30 Jan. · 09h–13h · Hybride)",
        "location": "Avédji Limousine (Face M. Thé), Lomé & En ligne",
        "price": 25000.0,
        "pro_price": 50000.0,
        "capacity": 35,
        "flyer_url": IA_RECHERCHE_FLYER_URL,
        "contact_phones": "+228 78 26 10 96 / 71 80 12 64",
        "speakers": [
            {"name": "Atelier 1 (90% Lab)", "role": "Cadrage PICO/SPIDER & Recherche Bibliographique IA", "topic": "Requêtes PubMed, OpenAlex, Consensus & Semantic Scholar en 30 min avec 0 référence inventée."},
            {"name": "Atelier 2 (90% Lab)", "role": "Pipeline Zotero + Extraction Critique de PDF", "topic": "Importer 30+ articles, générer une matrice comparative automatisée et vérifier chaque citation."},
            {"name": "Atelier 3 (90% Lab)", "role": "Design Méthodologique & Collecte Digitale", "topic": "Protocole, calcul de taille d'échantillon, questionnaire KoboToolbox / Google Forms auto-validé."},
            {"name": "Atelier 4 (90% Lab)", "role": "Analyse Statistique Assistée par l'IA (SPSS / R / Python)", "topic": "Nettoyage de base, tests d'hypothèses, régressions & graphiques haute résolution prêts à publier."},
            {"name": "Atelier 5 (90% Lab)", "role": "Rédaction Scientifique IMRAD & Anti-Plagiat Éthique", "topic": "Structurer Introduction, Méthodes, Résultats et Discussion tout en gardant un style académique humain."},
            {"name": "Atelier 6 (90% Lab)", "role": "Soumission Revue Indexée & Soutenance", "topic": "Choix de revue Scopus/PubMed, lettre à l'éditeur, réponse aux reviewers & diaporama de soutenance."},
        ],
        "perks": [
            "📚 Kit de 40+ prompts scientifiques vérifiés (0 % hallucination)",
            "🗂️ Bibliothèque Zotero configurée + Matrice de revue systématique prête à l'emploi",
            "📊 Scripts & modèles d'analyse statistique + graphiques HD pour thèse/article",
            "🎓 Certificat Pratique MSF GROUP (cohorte IARS-2027) · Accès replays + coaching",
        ],
    }


def _puericulture_defaults() -> Dict[str, Any]:
    return {
        "title": "Certificat Universitaire en Puériculture et Petite Enfance — 90 % Pratique",
        "subtitle": "Formation certifiante 90 % pratique animée par Formatrice Mawougna Marie-Claire (Bruxelles) : soins du nouveau-né, nutrition, urgences pédiatriques, éveil Montessori et gestion de crèche.",
        "event_date": "2027-01-18",
        "event_time": "Parcours Certifiant 90 % Pratique · Formatrice Mawougna Marie-Claire (Bruxelles) · Hybride",
        "location": "Centre MSF Avédji Limousine, Lomé & En ligne (Bruxelles – Lomé)",
        "price": 45000.0,
        "pro_price": 75000.0,
        "capacity": 30,
        "flyer_url": PUERICULTURE_FLYER_URL,
        "contact_phones": "+228 78 26 10 96 / 71 80 12 64",
        "speakers": [
            {"name": "Module 1 (90% Pratique)", "role": "Accueil du Nouveau-Né & Soins Quotidiens", "topic": "Manipulation sécurisée sur poupon clinique : bain, soin du cordon, change, température & sommeil sûr."},
            {"name": "Module 2 (90% Pratique)", "role": "Allaitement & Diversification Alimentaire Locale", "topic": "Positions d'allaitement, préparation concrète de bouillies enrichies et courbes de croissance OMS."},
            {"name": "Module 3 (90% Pratique)", "role": "Gestes d'Urgence Pédiatrique & Hygiène", "topic": "Dégagement des voies aériennes (manœuvre nourrisson), conduite devant fièvre/convulsion, stérilisation."},
            {"name": "Module 4 (90% Pratique)", "role": "Éveil Psychomoteur, Jeu & Pédagogie Montessori", "topic": "Atelier fabrication de matériel sensoriel, motricité 0–3 ans & détection précoce des troubles."},
            {"name": "Module 5 (90% Pratique)", "role": "Psychologie Infantile & Communication Parents", "topic": "Gestion des pleurs, séparation douce, transmissions du soir & posture professionnelle empathique."},
            {"name": "Module 6 (90% Pratique)", "role": "Montage & Gestion d'une Crèche / Garderie Rentable", "topic": "Normes d'hygiène, fiches de suivi journalier, budget prévisionnel, contrat parents & examen pratique final."},
        ],
        "perks": [
            "👩‍🏫 Formatrice Principale : Mawougna Marie-Claire — Experte Puériculture & Petite Enfance (Bruxelles)",
            "🩺 Ateliers 100 % manipulatoires sur mannequins pédiatriques & cas réels de crèche",
            "📒 Classeur complet des fiches de soins, menus 0–5 ans & protocoles d'urgence",
            "🎓 Certificat Universitaire Authentifié par QR Code (cohorte CUPPE-2027)",
        ],
    }


def _auto_sante_defaults() -> Dict[str, Any]:
    return {
        "title": "Automatisation & IA Appliquées à la Santé — 90 % Pratique",
        "subtitle": "Déployez un secrétariat clinique automatisé sur WhatsApp, la gestion des RDV sans absence, les dossiers & ordonnances numériques et le suivi pharmacie/labo.",
        "event_date": "2027-01-23",
        "event_time": "6 Labs Techniques Santé (Sam. 23 & 30 Jan. · 09h–14h · Hybride)",
        "location": "Avédji Limousine (Face M. Thé), Lomé & En ligne",
        "price": 30000.0,
        "pro_price": 65000.0,
        "capacity": 35,
        "flyer_url": AUTO_SANTE_FLYER_URL,
        "contact_phones": "+228 78 26 10 96 / 71 80 12 64",
        "speakers": [
            {"name": "Lab 1 (90% Build)", "role": "Cartographie des Goulots Clinique / Pharmacie", "topic": "Audit express de vos pertes de temps (accueil, attente, ruptures de stock, impayés & dossiers perdus)."},
            {"name": "Lab 2 (90% Build)", "role": "Bot WhatsApp Prise de RDV & Triage Patient 24/7", "topic": "Construisez en direct un assistant WhatsApp d'accueil, orientation spécialité & rappels H-24 / H-2."},
            {"name": "Lab 3 (90% Build)", "role": "Dossier Patient Numérique & Comptes-Rendus Vocaux IA", "topic": "Dictée médicale vocale -> fiche consultation structurée, ordonnance PDF & historique patient en 30 sec."},
            {"name": "Lab 4 (90% Build)", "role": "Suivi Observance, Résultats Labo & Pharmacie Auto", "topic": "Envoi sécurisé des résultats d'analyses, alertes de péremption/seuil stock et rappels de renouvellement."},
            {"name": "Lab 5 (90% Build)", "role": "Facturation Mobile Money, Caisse & Tableau Direction", "topic": "Encaissement TMoney/Flooz automatisé, journal de caisse quotidien & tableau de bord médical temps réel."},
            {"name": "Lab 6 (90% Build)", "role": "Confidentialité Éthique & Déploiement Live", "topic": "Protection des données patients, anonymisation avant IA, droits d'accès équipe & mise en production."},
        ],
        "perks": [
            "🤖 Templates complets de Bot WhatsApp Santé & Rappels Patients prêts à cloner",
            "🏥 Kit Tableau de Bord Clinique / Pharmacie / Labo (RDV, Stocks, Caisse, Observance)",
            "🔒 Guide pratique de conformité & confidentialité des données médicales avec l'IA",
            "🎓 Attestation Technique MSF Tech & Santé (cohorte AUTOSANTE-2027) + support déploiement",
        ],
    }


def _home_tuition_kids_defaults() -> Dict[str, Any]:
    return {
        "title": "Home Tuition Kids & Ados (8 – 16 ans) — Cours à Domicile & En Ligne",
        "subtitle": "Accompagnement personnalisé 2 séances par semaine (35 000 FCFA / mois) : anglais vivant, aide aux devoirs, méthodes d'apprentissage, éveil IA encadré et bilan parents chaque mois.",
        "event_date": "2027-01-12",
        "event_time": "2 séances / semaine (8 séances/mois) · Horaires flexibles · À domicile (Lomé) & En ligne",
        "location": "À domicile (Lomé) · En ligne · Centre MSF Avédji Limousine",
        "price": 35000.0,
        "pro_price": 60000.0,
        "capacity": 40,
        "flyer_url": HOME_TUITION_KIDS_FLYER_URL,
        "contact_phones": "+228 78 26 10 96 / 71 80 12 64",
        "speakers": [
            {"name": "Module 1 (Pratique)", "role": "Évaluation & Plan Sur Mesure (8–16 ans)", "topic": "Test de niveau gratuit, profil d'apprentissage de l'enfant et objectifs mensuels partagés avec les parents."},
            {"name": "Module 2 (2×/Sem.)", "role": "Anglais Oral Vivant & Prononciation", "topic": "Jeux de rôle, lecture active, vocabulaire utile et prise de parole sans timidité dès la première semaine."},
            {"name": "Module 3 (2×/Sem.)", "role": "Soutien Scolaire & Aide aux Devoirs", "topic": "Méthodologie de révision, organisation des devoirs, préparation aux compositions et renforcement des matières clés."},
            {"name": "Module 4 (Projets)", "role": "Créativité, Culture Numérique & Initiation IA Encadrée", "topic": "Mini-projets ludiques, recherche encadrée, exposés structurés et bon usage pédagogique du numérique."},
            {"name": "Module 5 (Parents)", "role": "Suivi Mensuel & Progression Mesurable", "topic": "Compte-rendu WhatsApp aux parents après les séances clés, évaluation mensuelle et attestation de niveau MSF."},
        ],
        "perks": [
            "🏡 Professeur qualifié MSF à votre domicile (Lomé) ou en visio interactive en direct",
            "📅 Rythme régulier et flexible : 2 séances par semaine (8 séances / mois) — Soir, Mercredi ou Samedi",
            "🎯 Test de niveau initial offert + suivi personnalisé par groupe d'âge (8–11 ans & 12–16 ans)",
            "📲 Compte-rendu régulier aux parents sur WhatsApp + certificat de progression (cohorte HOMEKIDS-2027)",
        ],
    }


def _workshop_avance_s2_defaults() -> Dict[str, Any]:
    return {
        "title": "Prenez de l'Avance sur 2027 — Session #2 (Dernière de 2026)",
        "subtitle": "Après le succès de la 1re session, ne manquez pas la dernière de l'année : Formation Gratuite (frais d'inscription 2 000 F Matin / 5 000 F Pro & Visio · Reçu officiel 12B). Bilan Vérité, Plan 2027 chiffré & Live App IA.",
        "event_date": "2026-12-26",
        "event_time": "Sam. 26 Déc. (08h30–11h30 & 14h30–17h30 Pro) • Dim. 27 Déc. (16h30–19h00 Visio)",
        "location": "Avédji Limousine (Face M. Thé), Lomé & 100 % En Direct Visio (Togo · Bénin · Diaspora)",
        "price": 2000.0,
        "pro_price": 5000.0,
        "capacity": 80,
        "flyer_url": WORKSHOP_AVANCE_S2_FLYER_MATIN,
        "contact_phones": "+228 71 80 12 64 / +228 78 26 10 96",
        "speakers": [
            {"name": "Étape 1", "role": "1. Causerie & Biais Psychologiques", "topic": "Comprenez pourquoi tant d'objectifs échouent et identifiez vos freins."},
            {"name": "Étape 2", "role": "2. Les 5 Dimensions de la Réussite", "topic": "Unissez Engagement, Action disciplinée et Prière pour passer au réel."},
            {"name": "Étape 3", "role": "3. Atelier Bilan Vérité & Vision", "topic": "Tracez votre Roue de la Vie et stoppez vos 3 distractions majeures."},
            {"name": "Étape 4", "role": "4. Plan d'Action & 3 Objectifs Clés", "topic": "Stratégies, KPI chiffrés, tâches dès lundi, budget et temps réel."},
            {"name": "Étape 5", "role": "5. Atelier IA & Live App Cap 2027", "topic": "Créez votre outil de suivi IA en direct et repartez avec votre accès (+ 30 min Networking pour l'édition Professionnels)."},
        ],
        "perks": [
            "📋 Fiche Bilan Vérité & Roue de la Vie",
            "📊 Plan Pragmatique (KPI & Tâches dès lundi)",
            "💻 Plateforme « MSF Cap 2027 » créée en direct (Live Build IA)",
            "📚 Cahier de Prompts IA, Fiches Pro & Pacte 2027 offerts",
            "🤝 30 min Networking Cadres & PME (Édition Pro) · Accès direct Visio PC/Mobile (Dim. 27) · Reçu officiel 12B",
        ],
    }


def ensure_flagship_formations_events(workspace_id: int = 1) -> None:
    """Idempotently ensure flagship practical formations exist in vip_events."""
    ws_id = int(workspace_id or 1)
    defs = [
        (IA_RECHERCHE_SLUG, _ia_recherche_defaults()),
        (PUERICULTURE_SLUG, _puericulture_defaults()),
        (AUTO_SANTE_SLUG, _auto_sante_defaults()),
        (HOME_TUITION_KIDS_SLUG, _home_tuition_kids_defaults()),
        (WORKSHOP_AVANCE_S2_SLUG, _workshop_avance_s2_defaults()),
    ]
    now = _now()
    with db.get_conn() as conn:
        for base_slug, ev_d in defs:
            slug = base_slug if ws_id == 1 else f"{base_slug}-ws{ws_id}"
            row = conn.execute("SELECT id, subtitle FROM vip_events WHERE slug = ?", (slug,)).fetchone()
            if row:
                if base_slug == PUERICULTURE_SLUG and "Mawougna" not in (row["subtitle"] or ""):
                    conn.execute(
                        """
                        UPDATE vip_events SET subtitle = ?, event_time = ?, location = ?, flyer_url = ?, perks_json = ?
                        WHERE id = ?
                        """,
                        (ev_d["subtitle"], ev_d["event_time"], ev_d["location"], ev_d["flyer_url"], json.dumps(ev_d["perks"], ensure_ascii=False), row["id"]),
                    )
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO vip_events (
                    slug, title, subtitle, event_date, event_time, location,
                    price, pro_price, currency, capacity, flyer_url, contact_phones,
                    speakers_json, perks_json, trial_days, workspace_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    slug, ev_d["title"], ev_d["subtitle"], ev_d["event_date"], ev_d["event_time"],
                    ev_d["location"], ev_d["price"], ev_d["pro_price"], "FCFA", ev_d["capacity"],
                    ev_d["flyer_url"], ev_d["contact_phones"],
                    json.dumps(ev_d["speakers"], ensure_ascii=False),
                    json.dumps(ev_d["perks"], ensure_ascii=False),
                    7, ws_id, now,
                ),
            )


def ensure_default_event(workspace_id: int = 1) -> Optional[Dict[str, Any]]:
    """Seed or migrate the default MSF GROUP Bootcamp events (owner WS #1 only)."""
    ws_id = int(workspace_id or 1)
    if ws_id != 1:
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM vip_events WHERE COALESCE(workspace_id, 1) = ? ORDER BY id ASC LIMIT 1",
                (ws_id,),
            ).fetchone()
            return _hydrate_event(dict(row)) if row else None
    bc = _bootcamp_defaults()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM vip_events WHERE COALESCE(workspace_id, 1) = ? ORDER BY id ASC LIMIT 1",
            (ws_id,),
        ).fetchone()
        if row:
            cur_ev = dict(row)
            cur_title = cur_ev.get("title") or ""
            if "Lomé Digital" in cur_title or "Summit" in cur_title or not (cur_ev.get("flyer_url") or "").strip():
                conn.execute(
                    """
                    UPDATE vip_events SET
                        title = ?,
                        subtitle = ?,
                        event_date = ?,
                        event_time = ?,
                        location = ?,
                        price = ?,
                        pro_price = ?,
                        flyer_url = ?,
                        contact_phones = ?,
                        speakers_json = ?,
                        perks_json = ?
                    WHERE id = ?
                    """,
                    (
                        bc["title"],
                        bc["subtitle"],
                        bc["event_date"],
                        bc["event_time"],
                        bc["location"],
                        bc["price"],
                        bc["pro_price"],
                        bc["flyer_url"],
                        bc["contact_phones"],
                        json.dumps(bc["speakers"], ensure_ascii=False),
                        json.dumps(bc["perks"], ensure_ascii=False),
                        cur_ev["id"],
                    ),
                )
                row = conn.execute("SELECT * FROM vip_events WHERE id = ?", (cur_ev["id"],)).fetchone()
            ev_main = _hydrate_event(dict(row))
        else:
            now = _now()
            conn.execute(
                """
                INSERT OR IGNORE INTO vip_events (
                    slug, title, subtitle, event_date, event_time, location,
                    price, pro_price, currency, capacity, flyer_url, contact_phones,
                    speakers_json, perks_json, trial_days, workspace_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    BOOTCAMP_EVENT_SLUG,
                    bc["title"],
                    bc["subtitle"],
                    bc["event_date"],
                    bc["event_time"],
                    bc["location"],
                    bc["price"],
                    bc["pro_price"],
                    "FCFA",
                    100,
                    bc["flyer_url"],
                    bc["contact_phones"],
                    json.dumps(bc["speakers"], ensure_ascii=False),
                    json.dumps(bc["perks"], ensure_ascii=False),
                    7,
                    workspace_id,
                    now,
                ),
            )
            row2 = conn.execute("SELECT * FROM vip_events WHERE slug = ?", (BOOTCAMP_EVENT_SLUG,)).fetchone()
            if not row2:
                row2 = conn.execute("SELECT * FROM vip_events ORDER BY id ASC LIMIT 1").fetchone()
            ev_main = _hydrate_event(dict(row2)) if row2 else None
    ensure_bootcamp_2027_event(workspace_id)
    ensure_workshop_avance_2027_event(workspace_id)
    ensure_flagship_formations_events(workspace_id)
    return ev_main


def list_events(workspace_id: int = 1) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ensure_default_event(ws_id)
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM vip_events WHERE COALESCE(workspace_id, 1) = ? ORDER BY id ASC",
            (ws_id,),
        ).fetchall()
    return [_hydrate_event(dict(r)) for r in rows]


def get_event_by_id(event_id: int) -> Optional[Dict[str, Any]]:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM vip_events WHERE id = ?", (int(event_id),)).fetchone()
    return _hydrate_event(dict(row)) if row else None


def _hydrate_event(ev: Dict[str, Any]) -> Dict[str, Any]:
    try:
        ev["speakers"] = json.loads(ev.get("speakers_json") or "[]")
    except Exception:
        ev["speakers"] = []
    try:
        ev["perks"] = json.loads(ev.get("perks_json") or "[]")
    except Exception:
        ev["perks"] = []
    ev["pro_price"] = float(ev.get("pro_price") or 25000.0)
    ev["flyer_url"] = (ev.get("flyer_url") or "").strip() or BOOTCAMP_FLYER_URL
    ev["contact_phones"] = (ev.get("contact_phones") or "").strip() or BOOTCAMP_PHONES
    is_2027 = BOOTCAMP_2027_SLUG in (ev.get("slug") or "").lower()
    slug_low = (ev.get("slug") or "").lower()
    is_avance_s2 = WORKSHOP_AVANCE_S2_SLUG in slug_low
    is_avance = (WORKSHOP_AVANCE_2027_SLUG in slug_low) and not is_avance_s2
    is_ia_rech = IA_RECHERCHE_SLUG in slug_low
    is_puer = PUERICULTURE_SLUG in slug_low
    is_sante = AUTO_SANTE_SLUG in slug_low
    is_home_kids = HOME_TUITION_KIDS_SLUG in slug_low
    if is_avance_s2:
        ev["is_hybrid"] = True
        ev["attendance_modes"] = [
            {"value": "En salle — Sam. 26 Matin (Avédji)", "label": "🏫 En salle Avédji — Sam. 26 Déc. (08h30–11h30)"},
            {"value": "En salle — Sam. 26 Pro & Networking (Avédji)", "label": "💼 En salle Avédji — Sam. 26 Déc. (14h30–17h30 Pro + Networking)"},
            {"value": "100 % En Direct Visio — Dim. 27 Déc.", "label": "🌐 100 % En Direct Visio — Dim. 27 Déc. (16h30–19h00)"},
        ]
        ev["gallery_flyers"] = [
            {"label": "🌅 Sam. 26 Matin (2 000 F)", "url": WORKSHOP_AVANCE_S2_FLYER_MATIN},
            {"label": "💼 Sam. 26 Pro + Networking (5 000 F)", "url": WORKSHOP_AVANCE_S2_FLYER_PRO},
            {"label": "🌐 Dim. 27 Visio Direct (5 000 F)", "url": WORKSHOP_AVANCE_S2_FLYER_VISIO},
        ]
        ev["tier1_short"] = "Sam. 26 Matin"
        ev["tier1_icon"] = "🌅"
        ev["tier1_label"] = "🌅 Session #2 Matin (08h30–11h30)"
        ev["tier2_short"] = "Pro / Visio"
        ev["tier2_icon"] = "💼"
        ev["tier2_label"] = "💼 Édition Pro / Dim. 27 Visio"
        ev["program_heading"] = "📋 Au Programme (3h Pratiques • Dernière Session 2026)"
        ev["tiers"] = [
            {"key": "s2_matin", "short": "Sam. 26 Matin (08h30–11h30)", "icon": "🌅", "label": "🌅 Session #2 Matin — Sam. 26 Déc. (Avédji & En ligne · Inscription)", "price": 2000.0},
            {"key": "s2_pro", "short": "Sam. 26 Pro & Networking (14h30)", "icon": "💼", "label": "💼 Édition Professionnels — Sam. 26 Déc. 14h30 + 30 min Networking", "price": 5000.0},
            {"key": "s2_visio", "short": "Dim. 27 Visio 100 % Direct (16h30)", "icon": "🌐", "label": "🌐 100 % En Direct Visio — Dim. 27 Déc. 16h30 (Togo · Bénin · Diaspora)", "price": 5000.0},
        ]
    elif is_home_kids:
        ev["is_hybrid"] = True
        ev["attendance_modes"] = [
            {"value": "À domicile (Lomé)", "label": "🏡 À domicile (Lomé) — Professeur MSF chez vous"},
            {"value": "En ligne", "label": "💻 En ligne — Visio interactive en direct"},
            {"value": "Au centre MSF (Avédji)", "label": "🏫 Au centre MSF — Avédji Limousine, Lomé"},
        ]
        ev["tier1_short"] = "Mensuel 1 Enfant (2×/sem.)"
        ev["tier1_icon"] = "🎒"
        ev["tier1_label"] = "🎒 Mensuel 1 Enfant (2 séances / semaine)"
        ev["tier2_short"] = "Pack Fratrie (2 enfants)"
        ev["tier2_icon"] = "👨‍👧‍👦"
        ev["tier2_label"] = "👨‍👧‍👦 Pack Fratrie 2 Enfants (même domicile)"
        ev["program_heading"] = "📋 Programme Home Tuition Kids & Ados (8 – 16 ans · 2 séances / semaine)"
        ev["tiers"] = [
            {"key": "mensuel_1", "short": "Mensuel 1 Enfant (2×/sem.)", "icon": "🎒", "label": "🎒 Mensuel 1 Enfant — 2 séances/sem. (8 séances/mois)", "price": 35000.0},
            {"key": "fratrie_2", "short": "Pack Fratrie (2 enfants)", "icon": "👨‍👧‍👦", "label": "👨‍👧‍👦 Pack Fratrie 2 Enfants (même domicile)", "price": 60000.0},
            {"key": "trimestre", "short": "Pack Trimestre (3 mois)", "icon": "🏆", "label": "🏆 Pack Trimestre 1 Enfant (3 mois · 24 séances)", "price": 95000.0},
        ]
    elif is_ia_rech:
        ev["is_hybrid"] = True
        ev["tier1_short"] = "Étudiant / Chercheur"
        ev["tier1_icon"] = "🎓"
        ev["tier1_label"] = "🎓 Étudiant / Master / Doctorant"
        ev["tier2_short"] = "Professionnel / Enseignant"
        ev["tier2_icon"] = "🔬"
        ev["tier2_label"] = "🔬 Professionnel / Enseignant-Chercheur"
        ev["program_heading"] = "📋 Programme 90 % Pratique (6 Ateliers Lab · IA Recherche Scientifique)"
        ev["tiers"] = [
            {"key": "etudiant", "short": "Étudiant / Chercheur", "icon": "🎓", "label": "🎓 Étudiant / Master / Doctorant", "price": 25000.0},
            {"key": "pro", "short": "Professionnel / Enseignant", "icon": "🔬", "label": "🔬 Professionnel / Enseignant-Chercheur", "price": 50000.0},
            {"key": "institution", "short": "Pack Labo (3 places)", "icon": "🏛️", "label": "🏛️ Pack Laboratoire / Équipe (3 places)", "price": 120000.0},
        ]
    elif is_puer:
        ev["is_hybrid"] = True
        ev["tier1_short"] = "Étudiant / Jeune Diplômé"
        ev["tier1_icon"] = "🍼"
        ev["tier1_label"] = "🍼 Étudiant / Auxiliaire en formation"
        ev["tier2_short"] = "Professionnel Santé / Crèche"
        ev["tier2_icon"] = "🩺"
        ev["tier2_label"] = "🩺 Professionnel / Éducateur / Crèche"
        ev["program_heading"] = "📋 Cursus Certifiant 90 % Pratique (6 Modules Cliniques & Éveil)"
        ev["tiers"] = [
            {"key": "etudiant", "short": "Étudiant / Jeune Diplômé", "icon": "🍼", "label": "🍼 Étudiant / Auxiliaire en formation", "price": 45000.0},
            {"key": "pro", "short": "Professionnel Santé / Crèche", "icon": "🩺", "label": "🩺 Professionnel / Éducateur / Crèche", "price": 75000.0},
            {"key": "institution", "short": "Pack Crèche (3 agents)", "icon": "🏫", "label": "🏫 Pack Structure / Crèche (3 agents)", "price": 180000.0},
        ]
    elif is_sante:
        ev["is_hybrid"] = True
        ev["tier1_short"] = "Étudiant Santé / Tech"
        ev["tier1_icon"] = "🏥"
        ev["tier1_label"] = "🏥 Étudiant Médecine / Pharma / Tech"
        ev["tier2_short"] = "Praticien / Gérant Clinique"
        ev["tier2_icon"] = "⚡"
        ev["tier2_label"] = "⚡ Médecin / Pharmacien / Gérant"
        ev["program_heading"] = "📋 Programme 90 % Build Live (6 Labs Automatisation & IA Santé)"
        ev["tiers"] = [
            {"key": "etudiant", "short": "Étudiant Santé / Tech", "icon": "🏥", "label": "🏥 Étudiant Médecine / Pharma / Tech", "price": 30000.0},
            {"key": "pro", "short": "Praticien / Gérant", "icon": "⚡", "label": "⚡ Médecin / Pharmacien / Gérant", "price": 65000.0},
            {"key": "institution", "short": "Pack Clinique / Labo (3 pers.)", "icon": "🏢", "label": "🏢 Pack Clinique / Pharmacie (3 pers.)", "price": 160000.0},
        ]
    elif is_avance:
        ev["is_hybrid"] = True
        ev["tier1_short"] = "Étudiant (Solo)"
        ev["tier1_icon"] = "🎓"
        ev["tier1_label"] = "🎓 Étudiant (Solo)"
        ev["tier2_short"] = "Professionnel (Solo)"
        ev["tier2_icon"] = "💼"
        ev["tier2_label"] = "💼 Professionnel (Solo)"
        ev["program_heading"] = "📋 Les 5 Étapes Pratiques (Sam. 19 Déc. · 14h00 – 18h00)"
        ev["tiers"] = [
            {"key": "etudiant_solo", "short": "Étudiant (Solo)", "icon": "🎓", "label": "🎓 Étudiant (Solo)", "price": 3500.0},
            {"key": "etudiant_duo", "short": "Pack 2 Étudiants (Duo)", "icon": "🎓", "label": "🎓 Pack 2 Étudiants (Duo)", "price": 5000.0},
            {"key": "pro_solo", "short": "Professionnel (Solo)", "icon": "💼", "label": "💼 Professionnel (Solo)", "price": 10000.0},
            {"key": "pro_duo", "short": "Pack 2 Professionnels (Duo)", "icon": "🚀", "label": "🚀 Pack 2 Professionnels (Duo)", "price": 15000.0},
        ]
    elif is_2027:
        ev["is_hybrid"] = False
        ev["tier1_short"] = "Individuel"
        ev["tier1_icon"] = "👤"
        ev["tier1_label"] = "👤 Tarif Individuel (1 place)"
        ev["tier2_short"] = "Offre Duo (2 pers.)"
        ev["tier2_icon"] = "🎁"
        ev["tier2_label"] = "🎁 Offre Duo Spéciale Fêtes (2 places, -50%)"
        ev["program_heading"] = "📋 Programme Détaillé (2 Jours • 09h00 – 15h00 • 100 % Pratique)"
        ev["tiers"] = [
            {"key": "etudiant", "short": ev["tier1_short"], "icon": ev["tier1_icon"], "label": ev["tier1_label"], "price": float(ev.get("price") or 10000.0)},
            {"key": "pro", "short": ev["tier2_short"], "icon": ev["tier2_icon"], "label": ev["tier2_label"], "price": float(ev.get("pro_price") or 15000.0)},
        ]
    else:
        ev["is_hybrid"] = False
        ev["tier1_short"] = "Étudiant"
        ev["tier1_icon"] = "🎓"
        ev["tier1_label"] = "🎓 Étudiant"
        ev["tier2_short"] = "Pro"
        ev["tier2_icon"] = "💼"
        ev["tier2_label"] = "💼 Professionnel / Pro"
        ev["program_heading"] = "📋 Programme (2 Samedis • 6h Pratiques)"
        ev["tiers"] = [
            {"key": "etudiant", "short": ev["tier1_short"], "icon": ev["tier1_icon"], "label": ev["tier1_label"], "price": float(ev.get("price") or 10000.0)},
            {"key": "pro", "short": ev["tier2_short"], "icon": ev["tier2_icon"], "label": ev["tier2_label"], "price": float(ev.get("pro_price") or 25000.0)},
        ]
    with db.get_conn() as conn:
        cnt_row = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN payment_status = 'paid' THEN 1 ELSE 0 END) AS paid_count,
                   SUM(CASE WHEN checked_in = 1 THEN 1 ELSE 0 END) AS checked_in_count,
                   COALESCE(SUM(CASE WHEN payment_status = 'paid' THEN amount_paid ELSE 0 END), 0) AS revenue
            FROM event_registrations
            WHERE event_id = ?
            """,
            (ev["id"],),
        ).fetchone()
        size_rows = conn.execute(
            "SELECT tshirt_size, COUNT(*) AS c FROM event_registrations WHERE event_id = ? GROUP BY tshirt_size",
            (ev["id"],),
        ).fetchall()
        tier_rows = conn.execute(
            "SELECT COALESCE(NULLIF(LOWER(ticket_tier), ''), 'etudiant') AS tier, COUNT(*) AS c "
            "FROM event_registrations WHERE event_id = ? GROUP BY tier",
            (ev["id"],),
        ).fetchall()
    ev["registered_count"] = int(cnt_row["total"] or 0)
    ev["paid_count"] = int(cnt_row["paid_count"] or 0)
    ev["checked_in_count"] = int(cnt_row["checked_in_count"] or 0)
    ev["revenue"] = float(cnt_row["revenue"] or 0.0)
    ev["seats_left"] = max(0, int(ev.get("capacity") or 100) - ev["registered_count"])
    ev["tshirt_counts"] = {r["tshirt_size"]: int(r["c"]) for r in size_rows}
    ev["tier_counts"] = {r["tier"]: int(r["c"]) for r in tier_rows}
    return ev


def get_event_by_slug(slug: str) -> Optional[Dict[str, Any]]:
    try:
        default_ev = ensure_default_event(1)
    except Exception:
        default_ev = None
    clean_slug = slug.strip()
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM vip_events WHERE slug = ?", (clean_slug,)).fetchone()
    if row:
        return _hydrate_event(dict(row))
    if clean_slug in (BOOTCAMP_EVENT_SLUG, DEFAULT_EVENT_SLUG):
        return default_ev
    return None


def update_event(event_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    fields = []
    params: List[Any] = []
    for col in ("title", "subtitle", "event_date", "event_time", "location", "currency", "flyer_url", "contact_phones"):
        if col in data and data[col] is not None:
            fields.append(f"{col} = ?")
            params.append(str(data[col]).strip())
    for col in ("capacity", "trial_days"):
        if col in data and data[col] is not None:
            fields.append(f"{col} = ?")
            params.append(max(1, int(data[col])))
    for col in ("price", "pro_price"):
        if col in data and data[col] is not None:
            fields.append(f"{col} = ?")
            params.append(max(0.0, float(data[col])))
    if fields:
        params.append(event_id)
        with db.get_conn() as conn:
            conn.execute(f"UPDATE vip_events SET {', '.join(fields)} WHERE id = ?", params)
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM vip_events WHERE id = ?", (event_id,)).fetchone()
    return _hydrate_event(dict(row)) if row else {}


def _tier_label(tier: str, ev: Optional[Dict[str, Any]] = None) -> str:
    tkey = (tier or "").strip().lower()
    if ev and ev.get("tiers"):
        for t in ev["tiers"]:
            if t["key"] == tkey:
                return t["short"]
    is_t2 = tkey in ("pro", "duo", "offre_duo", "professionnel", "entreprise")
    if ev:
        return ev.get("tier2_short") or "Pro" if is_t2 else ev.get("tier1_short") or "Étudiant"
    return "Pro" if is_t2 else "Étudiant"


def _reg_price(reg: Dict[str, Any], ev: Dict[str, Any]) -> float:
    if reg.get("ticket_price") is not None and float(reg.get("ticket_price") or 0) > 0:
        return float(reg["ticket_price"])
    tkey = (reg.get("ticket_tier") or "").strip().lower()
    for t in ev.get("tiers") or []:
        if t["key"] == tkey:
            return float(t["price"])
    if tkey in ("pro", "duo", "offre_duo", "professionnel", "entreprise"):
        return float(ev.get("pro_price") or 25000.0)
    return float(ev.get("price") or 10000.0)


def register_attendee(slug: str, data: Dict[str, Any]) -> Dict[str, Any]:
    ev = get_event_by_slug(slug)
    if not ev:
        return {"ok": False, "error": "Événement introuvable."}
    if ev["seats_left"] <= 0:
        return {"ok": False, "error": "Désolé, toutes les places sont réservées !"}

    full_name = (data.get("full_name") or "").strip()
    phone = wa_client.format_plus_phone(data.get("phone") or "") if data.get("phone") else ""
    email = (data.get("email") or "").strip().lower()
    company = (data.get("company") or "").strip()
    raw_tier = (data.get("ticket_tier") or "etudiant").strip().lower()
    matched_tier = next((t for t in (ev.get("tiers") or []) if t["key"] == raw_tier), None)
    if matched_tier:
        ticket_tier = matched_tier["key"]
        ticket_price = float(matched_tier["price"])
    else:
        ticket_tier = "pro" if raw_tier in ("pro", "professionnel", "entreprise", "duo", "offre_duo") else "etudiant"
        ticket_price = float(ev.get("pro_price") or 25000.0) if ticket_tier == "pro" else float(ev.get("price") or 10000.0)
    att_mode = (data.get("attendance_mode") or "").strip()[:40]
    tshirt = (data.get("tshirt_size") or "—").strip().upper()[:8] or "—"
    pay_method = (data.get("payment_method") or "TMoney").strip()
    pay_ref = (data.get("payment_ref") or "").strip()
    ref_code = (data.get("ref") or data.get("referred_by") or "").strip().upper()
    raw_rep = (data.get("rep") or data.get("rep_username") or "").strip()[:60]

    if not full_name or not phone:
        return {"ok": False, "error": "Nom complet et numéro WhatsApp requis."}

    ws_id = int(ev.get("workspace_id") or 1)
    rep_username = db.resolve_rep_username(raw_rep, ws_id)
    tier_lbl = _tier_label(ticket_tier, ev)
    ev_slug_low = (ev.get("slug") or "").lower()
    if HOME_TUITION_KIDS_SLUG in ev_slug_low:
        ev_tag_base = "Home Tuition Kids 8-16"
    elif IA_RECHERCHE_SLUG in ev_slug_low:
        ev_tag_base = "IA Recherche Scientifique"
    elif PUERICULTURE_SLUG in ev_slug_low:
        ev_tag_base = "Certificat Puériculture"
    elif AUTO_SANTE_SLUG in ev_slug_low:
        ev_tag_base = "Automatisation Santé"
    elif WORKSHOP_AVANCE_S2_SLUG in ev_slug_low:
        ev_tag_base = "Workshop Avance 2027 S2"
    elif WORKSHOP_AVANCE_2027_SLUG in ev_slug_low:
        ev_tag_base = "Workshop Avance 2027"
    elif BOOTCAMP_2027_SLUG in ev_slug_low:
        ev_tag_base = "Bootcamp Express 2027"
    else:
        ev_tag_base = "Bootcamp IA & Anglais"

    synth_email = email if (email and "@" in email) else f"evt.{secrets.token_hex(4)}@event.local"
    mode_note = f" · Mode: {att_mode}" if att_mode else ""
    db.upsert_contacts(
        records=[{
            "email": synth_email,
            "full_name": full_name,
            "phone": phone,
            "company": company,
            "status": "contacted",
            "deal_value": ticket_price,
            "notes": f"Inscrit {ev['title']} (Tarif {tier_lbl} : {int(ticket_price):,} FCFA{mode_note})".replace(",", " "),
        }],
        source_type="event",
        source_name=ev["title"],
        extra_tag=f"{ev_tag_base}, Tarif {tier_lbl}" + (f", {att_mode}" if att_mode else ""),
        workspace_id=ws_id,
    )

    now = _now()
    ticket_code = f"BC-{datetime.now().strftime('%m%d')}-{secrets.token_hex(3).upper()}"
    cid = None
    with db.get_conn() as conn:
        c_row = conn.execute(
            "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
            (ws_id, synth_email),
        ).fetchone()
        if not c_row and phone:
            cid = wa_client.find_contact_id_by_phone(conn, phone, workspace_id=ws_id)
        elif c_row:
            cid = int(c_row["id"])

        if cid and rep_username:
            conn.execute(
                "UPDATE contacts SET assigned_to = COALESCE(NULLIF(TRIM(assigned_to), ''), ?), updated_at = ? WHERE id = ?",
                (rep_username, now, cid),
            )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                (cid, f"🏷️ Inscription Bootcamp ({ticket_code} · Tarif {tier_lbl}) attribuée à : {rep_username}", now),
            )

        cur = conn.execute(
            """
            INSERT INTO event_registrations (
                event_id, ticket_code, contact_id, full_name, phone, email,
                company, tshirt_size, ticket_tier, ticket_price, payment_method, payment_ref, payment_status,
                amount_paid, checked_in, checked_in_at, trial_license_key, referred_by, rep_username, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, 0, '', '', ?, ?, ?)
            """,
            (
                ev["id"], ticket_code, cid, full_name, phone, email,
                company, tshirt, ticket_tier, ticket_price, pay_method, pay_ref, ref_code, rep_username, now,
            ),
        )
        reg_id = cur.lastrowid

    if cid and ref_code:
        try:
            premium_hub.attribute_referral(cid, ref_code)
        except Exception:
            pass

    return {
        "ok": True,
        "id": reg_id,
        "ticket_code": ticket_code,
        "contact_id": cid,
        "ticket_tier": ticket_tier,
        "ticket_price": ticket_price,
    }


def confirm_registration_payment(reg_id: int, payment_ref: str = "") -> Dict[str, Any]:
    """Mark a Bootcamp registration as PAID, record payment receipt & generate 7-day trial key."""
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM event_registrations WHERE id = ?", (reg_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "Inscription introuvable."}
        reg = dict(row)
        ev_row = conn.execute("SELECT * FROM vip_events WHERE id = ?", (reg["event_id"],)).fetchone()
        ev = _hydrate_event(dict(ev_row)) if ev_row else {"slug": BOOTCAMP_EVENT_SLUG, "title": "Bootcamp IA & Anglais", "price": 10000, "pro_price": 25000, "trial_days": 7, "workspace_id": 1}

    price = _reg_price(reg, ev)
    tier_lbl = _tier_label(reg.get("ticket_tier") or "etudiant", ev)
    trial_days = int(ev.get("trial_days") or 7)
    trial_key = reg.get("trial_license_key") or ""
    if not trial_key:
        exp = (datetime.now() + timedelta(days=trial_days)).strftime("%Y-%m-%d")
        lic = licensing.generate_license_key(
            client_name=reg["full_name"],
            plan="pro",
            expires_on=exp,
            max_contacts=5000,
        )
        trial_key = lic.get("license_key") or ""

    ref_final = (payment_ref or reg.get("payment_ref") or reg["ticket_code"]).strip()
    ws_id = int(ev.get("workspace_id") or 1)
    rep_username = db.resolve_rep_username(reg.get("rep_username") or "", ws_id) if reg.get("rep_username") else ""
    if reg.get("payment_status") != "paid" and price > 0:
        pay_payload = {
            "contact_id": reg.get("contact_id"),
            "student_name": reg["full_name"],
            "student_phone": reg["phone"],
            "student_email": reg.get("email") or "",
            "course_name": f"{ev['title']} ({tier_lbl})",
            "total_fee": price,
            "amount_paid": price,
            "payment_method": reg.get("payment_method") or "TMoney",
            "payment_ref": ref_final,
            "notes": f"Pass {reg['ticket_code']} · Tarif {tier_lbl} · {ev.get('event_time') or ''}",
            "rep_username": rep_username,
            "order_ref": reg["ticket_code"],
            "workspace_id": ws_id,
        }
        pay_res = payments_hub.create_payment(pay_payload)
        if not pay_res.get("ok") and pay_res.get("duplicate"):
            pay_payload["payment_ref"] = f"{ref_final} ({reg['ticket_code']})" if ref_final != reg["ticket_code"] else f"EVT-{reg['ticket_code']}"
            pay_res = payments_hub.create_payment(pay_payload)
        if not pay_res.get("ok"):
            return {"ok": False, "error": pay_res.get("error") or "Impossible d'enregistrer le paiement du billet."}

    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE event_registrations SET
                payment_status = 'paid',
                amount_paid = ?,
                payment_ref = ?,
                trial_license_key = ?
            WHERE id = ?
            """,
            (price, ref_final, trial_key, reg_id),
        )

    if reg.get("phone"):
        is_2027 = BOOTCAMP_2027_SLUG in (ev.get("slug") or "").lower()
        perks_line = (
            "Application Exclusive MSF Group OFFERTE, Plan d'Action 2027, Pack Carrière FR/EN + Attestation MSF GROUP."
            if is_2027
            else "Assistant IA configuré, CV pro en anglais optimisé IA & Attestation MSF GROUP."
        )
        msg = (
            f"🎟️ *INSCRIPTION CONFIRMÉE — {ev['title']}*\n"
            f"Félicitations {reg['full_name']} !\n"
            f"• N° Pass : *{reg['ticket_code']}*\n"
            f"• Tarif : *{tier_lbl} — PAYÉ ({int(price):,} FCFA)* ✅\n"
            f"• Dates : *{ev.get('event_time') or 'Bootcamp MSF GROUP'}*\n"
            f"• Lieu : {ev.get('location') or 'Avédji Limousine • Carrefour Adroukpapé, Lomé'}\n\n"
            f"🎁 *Inclus :* {perks_line}\n"
            f"🔑 *Bonus Clé SaaS ({trial_days} jours) :* `{trial_key}`\n\n"
            f"Présentez votre QR Code à l'entrée. À très vite ! 🚀"
        ).replace(",", " ")
        try:
            wa_client.bridge_post("/send", {"phone": reg["phone"], "text": msg}, timeout=10.0, workspace_id=max(1, int(ev.get("workspace_id") or 1)))
        except Exception:
            pass

    return {"ok": True, "ticket_code": reg["ticket_code"], "trial_license_key": trial_key}


def checkin_ticket(ticket_code: str, auto_confirm_payment: bool = False) -> Dict[str, Any]:
    code = (ticket_code or "").strip().upper()
    if not code:
        return {"ok": False, "error": "Code billet vide."}
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM event_registrations WHERE UPPER(ticket_code) = ?", (code,)).fetchone()
        if not row:
            return {"ok": False, "error": f"Billet '{code}' introuvable."}
        reg = dict(row)

    if auto_confirm_payment and reg.get("payment_status") != "paid":
        confirm_registration_payment(reg["id"])
        with db.get_conn() as conn:
            reg = dict(conn.execute("SELECT * FROM event_registrations WHERE id = ?", (reg["id"],)).fetchone())

    already = bool(reg.get("checked_in"))
    now = _now()
    if not already:
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE event_registrations SET checked_in = 1, checked_in_at = ? WHERE id = ?",
                (now, reg["id"]),
            )
            reg["checked_in"] = 1
            reg["checked_in_at"] = now
    return {
        "ok": True,
        "already_checked_in": already,
        "registration": reg,
    }


def get_ticket_data(ticket_code: str) -> Optional[Dict[str, Any]]:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM event_registrations WHERE UPPER(ticket_code) = ?", (ticket_code.strip().upper(),)).fetchone()
        if not row:
            return None
        reg = dict(row)
        ev_row = conn.execute("SELECT * FROM vip_events WHERE id = ?", (reg["event_id"],)).fetchone()
        if not ev_row:
            return None
        ev = _hydrate_event(dict(ev_row))
    ws_id = int(ev.get("workspace_id") or 1)
    ws = db.get_workspace(ws_id)
    ref_code = premium_hub.ensure_referral_code(int(reg["contact_id"])) if reg.get("contact_id") else ""
    reg_price = _reg_price(reg, ev)
    pay_url = payments_hub.build_payment_link(
        amount=reg_price,
        ref=reg["ticket_code"],
        customer_name=reg["full_name"],
        workspace_id=ws_id,
    )
    return {
        "registration": reg,
        "event": ev,
        "workspace": ws,
        "referral_code": ref_code,
        "online_pay_url": pay_url,
    }


def list_registrations(event_id: int) -> List[Dict[str, Any]]:
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM event_registrations WHERE event_id = ? ORDER BY id DESC",
            (event_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def remind_pending_registrations(event_id: int, public_base_url: str = "") -> Dict[str, Any]:
    """Send automated WhatsApp payment reminders to all pending (unpaid) Bootcamp reservations."""
    with db.get_conn() as conn:
        ev_row = conn.execute("SELECT * FROM vip_events WHERE id = ?", (event_id,)).fetchone()
        if not ev_row:
            return {"ok": False, "error": "Événement introuvable."}
        ev = _hydrate_event(dict(ev_row))
        pending = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM event_registrations WHERE event_id = ? AND payment_status != 'paid' AND phone != ''",
                (event_id,),
            ).fetchall()
        ]
    if not pending:
        return {"ok": True, "sent": 0, "failed": 0, "message": "Aucune réservation en attente de paiement."}

    sent = 0
    failed = 0
    is_2027 = BOOTCAMP_2027_SLUG in (ev.get("slug") or "").lower()
    perks_summary = (
        "Application Exclusive MSF Group OFFERTE, Plan d'Action 2027, CV FR/EN & Attestation"
        if is_2027
        else "Assistant IA configuré, CV anglais IA & Attestation MSF GROUP"
    )
    for r in pending:
        first = (r["full_name"] or "").split(" ")[0] or "Bonjour"
        ticket_url = f"{public_base_url.rstrip('/')}/event/ticket/{r['ticket_code']}" if public_base_url else ""
        tier_lbl = _tier_label(r.get("ticket_tier") or "etudiant", ev)
        price_str = f"{int(round(_reg_price(r, ev))):,}".replace(",", " ")
        msg = (
            f"Bonjour {first} 👋\n"
            f"Votre place pour *{ev['title']}* ({ev.get('event_time')}) est pré-réservée !\n\n"
            f"• Pass N° : *{r['ticket_code']}*\n"
            f"• Tarif {tier_lbl} : *{price_str} {ev.get('currency') or 'FCFA'}*\n"
            f"• Livrables : {perks_summary}\n"
            + (f"• Votre pass QR Code : {ticket_url}\n\n" if ticket_url else "\n")
            + f"Validez votre règlement dès maintenant pour confirmer définitivement votre place ({ev.get('event_time')}) ! 🚀"
        )
        res = wa_client.bridge_post("/send", {"phone": r["phone"], "text": msg}, timeout=10.0, workspace_id=max(1, int(ev.get("workspace_id") or 1)))
        if res.get("ok"):
            sent += 1
        else:
            failed += 1
    return {"ok": True, "sent": sent, "failed": failed, "total_pending": len(pending)}


def remind_confirmed_j1(event_id: int, public_base_url: str = "") -> Dict[str, Any]:
    """Send J-1 WhatsApp reminder with QR Code link & exact venue to all paid participants."""
    with db.get_conn() as conn:
        ev_row = conn.execute("SELECT * FROM vip_events WHERE id = ?", (event_id,)).fetchone()
        if not ev_row:
            return {"ok": False, "error": "Événement introuvable."}
        ev = _hydrate_event(dict(ev_row))
        confirmed = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM event_registrations WHERE event_id = ? AND payment_status = 'paid' AND phone != ''",
                (event_id,),
            ).fetchall()
        ]
    if not confirmed:
        return {"ok": True, "sent": 0, "failed": 0, "message": "Aucun participant confirmé avec téléphone."}

    sent = 0
    failed = 0
    for r in confirmed:
        first = (r["full_name"] or "").split(" ")[0] or "Bonjour"
        ticket_url = f"{public_base_url.rstrip('/')}/event/ticket/{r['ticket_code']}" if public_base_url else ""
        tier_lbl = _tier_label(r.get("ticket_tier") or "etudiant", ev)
        msg = (
            f"📣 *RAPPEL J-1 — {ev['title']}*\n"
            f"Bonjour {first} 👋 Nous avons hâte de vous accueillir !\n\n"
            f"• 📅 Session : *{ev.get('event_time')}*\n"
            f"• 📍 Lieu : *{ev.get('location')}*\n"
            f"• 🎓 Tarif : *{tier_lbl}*\n"
            f"• 🎟️ Pass N° : *{r['ticket_code']}*\n"
            + (f"\n🔗 Affichez votre QR Code d'entrée ici :\n{ticket_url}\n" if ticket_url else "")
            + "\nPensez à venir avec votre ordinateur/smartphone si possible. À demain ! 🚀"
        )
        res = wa_client.bridge_post("/send", {"phone": r["phone"], "text": msg}, timeout=10.0, workspace_id=max(1, int(ev.get("workspace_id") or 1)))
        if res.get("ok"):
            sent += 1
        else:
            failed += 1
    return {"ok": True, "sent": sent, "failed": failed, "total_confirmed": len(confirmed)}


def export_event_xlsx(event_id: int) -> Optional[bytes]:
    """Export alphabetical attendance checklist + pricing tier breakdown as XLSX."""
    import io
    import openpyxl

    with db.get_conn() as conn:
        ev_row = conn.execute("SELECT * FROM vip_events WHERE id = ?", (event_id,)).fetchone()
        if not ev_row:
            return None
        ev = _hydrate_event(dict(ev_row))
        regs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM event_registrations WHERE event_id = ? ORDER BY LOWER(full_name) ASC, id ASC",
                (event_id,),
            ).fetchall()
        ]

    wb = openpyxl.Workbook()
    s1 = wb.active
    s1.title = "Liste d'Émargement"
    s1.append([
        "N° Pass", "Nom & Prénom", "Téléphone", "Email", "Organisation",
        "Tarif", "Paiement", f"Montant ({ev.get('currency') or 'FCFA'})",
        "Référence", "Check-In", "Signature Accueil",
    ])
    tiers = ["etudiant", "pro"]
    counts_all = {t: 0 for t in tiers}
    counts_paid = {t: 0 for t in tiers}

    for r in regs:
        tkey = "pro" if (r.get("ticket_tier") or "").strip().lower() == "pro" else "etudiant"
        counts_all[tkey] += 1
        is_paid = r.get("payment_status") == "paid"
        if is_paid:
            counts_paid[tkey] += 1
        s1.append([
            r.get("ticket_code") or "",
            r.get("full_name") or "",
            r.get("phone") or "",
            r.get("email") or "",
            r.get("company") or "",
            _tier_label(tkey, ev),
            "PAYÉ" if is_paid else "EN ATTENTE",
            float(r.get("amount_paid") or 0),
            r.get("payment_ref") or "",
            "Présent" if r.get("checked_in") else "",
            "",
        ])

    s2 = wb.create_sheet("Répartition Tarifs")
    s2.append(["Événement", ev.get("title") or ""])
    s2.append(["Date & Lieu", f"{ev.get('event_time') or ''} · {ev.get('location') or ''}"])
    s2.append([])
    s2.append(["Tarif", "Total Inscrits", "Inscrits Payés Confirmés", "Tarif Unitaire (FCFA)"])
    s2.append([ev.get("tier1_short") or "Étudiants", counts_all["etudiant"], counts_paid["etudiant"], float(ev.get("price") or 10000)])
    s2.append([ev.get("tier2_short") or "Pros", counts_all["pro"], counts_paid["pro"], float(ev.get("pro_price") or 25000)])
    s2.append([
        "TOTAL GÉNÉRAL",
        sum(counts_all.values()),
        sum(counts_paid.values()),
        "",
    ])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


