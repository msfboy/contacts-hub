"""MSF GROUP Official Catalog (3 Poles + Electronic & Physical Books) & Scorpion 90-Day Engine."""

import os
import re
import secrets
import time
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import quote as _url_quote

import campaigns
import db
import payments_hub
import wa_client


def _ebooks_dir() -> str:
    d = os.path.abspath(os.path.join(db.DATA_DIR, "ebooks"))
    os.makedirs(d, exist_ok=True)
    return d


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _slugify(text: str) -> str:
    ascii_txt = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z0-9]+", "-", ascii_txt).strip("-")
    return s[:64] or secrets.token_hex(4)


DEFAULT_CATALOG_ITEMS: List[Dict[str, Any]] = [
    # --- LIVRES ÉLECTRONIQUES (E-BOOKS PDF) ---
    {
        "slug": "ebook-anglais-pro-ia-pack",
        "category": "book_ebook",
        "pole_label": "📚 Livres Électroniques (E-Book PDF)",
        "title": "E-Book : 50 Phrases Anglais Pro & 30 Prompts IA Métier",
        "subtitle": "Version Électronique PDF — Livraison immédiate WhatsApp & Email",
        "description": "Guide pratique complet pour maîtriser l'anglais en entretien/entreprise et automatiser votre productivité quotidienne grâce à l'IA.",
        "item_format": "ebook",
        "price": 5000,
        "featured": 1,
    },
    {
        "slug": "ebook-toefl-ielts-reussite",
        "category": "book_ebook",
        "pole_label": "📚 Livres Électroniques (E-Book PDF)",
        "title": "E-Book : Méthode Score Élevé TOEFL & IELTS",
        "subtitle": "Version Électronique PDF + Fiches d'entraînement",
        "description": "Stratégies de rédaction, compréhension orale et vocabulaire académique pour décrocher votre certification internationale.",
        "item_format": "ebook",
        "price": 7500,
        "featured": 1,
    },
    # --- LIVRES PHYSIQUES (PAPIER) ---
    {
        "slug": "livre-zero-blocage-anglais-couramment",
        "category": "book_physical",
        "pole_label": "📖 Livres Physiques (Édition Imprimée)",
        "title": "ZÉRO BLOCAGE : La Méthode Ultime pour Parler Anglais Couramment",
        "subtitle": "36 Leçons Essentielles — Par MAWOUGNA Yao Ossentini · Édition MSF (ISBN 978-2-81234-567-8)",
        "description": "Système de déblocage rapide en 36 leçons progressives : penser directement en anglais sans traduire, maîtriser les 16 combinaisons clés de grammaire orale, corriger sa prononciation par shadowing + plan d'action 36 jours et journal de bord inclus.",
        "item_format": "physical_book",
        "price": 5000,
        "image_url": "/static/books/zero-blocage-3d.png",
        "stock": 100,
        "featured": 1,
    },
    {
        "slug": "livre-manuel-anglais-pratique-tome1",
        "category": "book_physical",
        "pole_label": "📖 Livres Physiques (Édition Imprimée)",
        "title": "Livre Imprimé : Manuel Complet Anglais Pratique & Immersion",
        "subtitle": "Version Physique reliée — Retrait Avédji Limousine ou livraison Lomé",
        "description": "Support officiel papier de l'académie : grammaire vivante, dialogues professionnels et exercices corrigés.",
        "item_format": "physical_book",
        "price": 10000,
        "stock": 50,
        "featured": 1,
    },
    {
        "slug": "livre-python-ia-etudiants-entrepreneurs",
        "category": "book_physical",
        "pole_label": "📖 Livres Physiques (Édition Imprimée)",
        "title": "Livre Imprimé : Python, IA & Création d'Outils Business",
        "subtitle": "Version Physique reliée — Édition Pédagogique MSF GROUP",
        "description": "Apprenez Python pas à pas et construisez vos propres automatisations et outils numériques pour PME.",
        "item_format": "physical_book",
        "price": 12000,
        "stock": 40,
        "featured": 1,
    },
    # --- PÔLE 1 : LANGUES & COMMUNICATION INTERNATIONALE ---
    {
        "slug": "pole1-formation-anglais-pratique-dec2026",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues & Communication Internationale",
        "title": "Formation Anglais Pratique — Rentrée 12 Déc. 2026",
        "subtitle": "MSF'S English Learning Academy · Sessions Matin, Midi & Soir · Inscription 5 000 FCFA",
        "description": "Une méthode communicative pour tous les niveaux pour améliorer votre anglais au quotidien, développer votre aisance à l'oral et à l'écrit. Lieu : Carrefour Adroukpapé, Avedji Limosine (Lomé).",
        "item_format": "service",
        "price": 30000,
        "delivery_url": "/f/msf-rentree-dec-2026",
        "image_url": "/static/flyers/formation-anglais-pratique-dec2026.jpg",
        "featured": 1,
    },
    {
        "slug": "pole1-anglais-allemand-pro",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues & Communication Internationale",
        "title": "Anglais & Allemand (Pro, Général, Certifications)",
        "subtitle": "Formation modulaire présentiel (Avédji) ou en ligne",
        "description": "Parcours accéléré du niveau A1 à C1 pour particuliers, cadres et étudiants.",
        "item_format": "service",
        "price": 35000,
        "featured": 1,
    },
    {
        "slug": "pole1-msf-kid-programm",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues & Communication Internationale",
        "title": "MSF Kid Program — Vacances Utiles (20 Juil. – 05 Sept.)",
        "subtitle": "25 Places Limitées · 1 Enfant : 25 000 F · 2 Enfants : 40 000 F · 3 Enfants+ : 55 000 F",
        "description": "Anglais Parlé Ludique, Initiation Informatique, Éveil IA & Robotique. Méthode 100 % pratique, accès bibliothèque inclus. Clôture avant le 15 Juillet. Lieu : Avédji Limousine, Carrefour Adroukpapé.",
        "item_format": "service",
        "price": 25000,
        "image_url": "/static/flyers/msf-kid-program.jpg",
        "featured": 1,
    },
    {
        "slug": "pole1-home-tuition-kids-8-16",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues & Communication Internationale",
        "title": "Home Tuition Kids & Ados (8 – 16 ans) — 2 Séances / Semaine",
        "subtitle": "35 000 FCFA / mois · À domicile (Lomé) & En ligne · Test de niveau gratuit · Pack Fratrie 60 000 F",
        "description": "Cours particuliers sur mesure à domicile ou en ligne pour enfants et adolescents de 8 à 16 ans : anglais vivant, aide aux devoirs, projets créatifs, initiation IA encadrée et suivi parents WhatsApp. 2 séances/semaine (8 séances/mois).",
        "item_format": "service",
        "price": 35000,
        "delivery_url": "/event/home-tuition-kids-8-16",
        "image_url": "/static/flyers/home-tuition-kids-8-16.jpg",
        "featured": 1,
    },
    {
        "slug": "pole1-programm-aspire",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues & Communication Internationale",
        "title": "Program Aspire — Parcours Combattant · Spécial Étudiants",
        "subtitle": "36 Soirs Consécutifs · Rentrée : 10 Janv. 2027 · 100 % Pratique & Coach IA · Attestation incluse",
        "description": "4 Phases Intensives : J1–J9 Déblocage Oral (100 phrases réflexes), J10–J18 Fluidité & IA (exposés 3× plus vite), J19–J27 CV & Entretiens (LinkedIn, stages & bourses), J28–J36 Sprint & Pitch (soutenance 100 % en anglais). Lieu : Avédji Limousine, Carrefour Adroukpapé.",
        "item_format": "service",
        "price": 30000,
        "image_url": "/static/flyers/program-aspire.jpg",
        "featured": 1,
    },
    {
        "slug": "pole1-traduction-interpretariat",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues & Communication Internationale",
        "title": "Traduction & Interprétariat Professionnel",
        "subtitle": "Services linguistiques officiels pour entreprises & ONG",
        "description": "Traduction de documents techniques, juridiques, commerciaux et interprétariat de réunions.",
        "item_format": "service",
        "price": 50000,
    },
    {
        "slug": "pole1-ateliers-immersions",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues & Communication Internationale",
        "title": "Ateliers & Immersions (Conversation & Pratique Orale)",
        "subtitle": "Sessions intensives de prise de parole en petit groupe",
        "description": "Brisez la barrière linguistique grâce aux débats dirigés et mises en situation réelles.",
        "item_format": "service",
        "price": 15000,
    },
    {
        "slug": "pole1-prep-certifications-toefl-ielts",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues & Communication Internationale",
        "title": "Préparation aux Certifications (TOEFL, IELTS, etc.)",
        "subtitle": "Coaching ciblé & examens blancs chronométrés",
        "description": "Maximisez votre score officiel pour vos études à l'étranger ou votre mobilité professionnelle.",
        "item_format": "service",
        "price": 45000,
    },
    {
        "slug": "pole1-anglais-affaires-pro",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues & Communication Internationale",
        "title": "Anglais des Affaires & Professionnel (Entreprises)",
        "subtitle": "Négociation, présentations, emails & appels clients",
        "description": "Formation intra-entreprise ou exécutive sur mesure pour dirigeants et commerciaux.",
        "item_format": "service",
        "price": 50000,
    },
    # --- PÔLE 2 : INFORMATIQUE & IA APPLIQUÉE ---
    {
        "slug": "pole2-bootcamp-ia-anglais-dec2026",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Bootcamp IA & Anglais — Samedis 12 & 19 Déc. (6h)",
        "subtitle": "Tarif Lancement : Étudiants 10 000 FCFA · Pros 25 000 FCFA · Avédji Limousine",
        "description": "2 samedis intensifs (12 & 19 Déc.) : ChatGPT/Gemini, Excel & présentations pro, prompts en anglais, Coach Oral IA + livrables (Assistant IA, CV anglais IA, Attestation MSF GROUP).",
        "item_format": "service",
        "price": 10000,
        "delivery_url": "/event/bootcamp-ia-anglais",
        "image_url": "/static/flyers/bootcamp-ia-anglais-dec2026.jpg",
        "featured": 1,
    },
    {
        "slug": "pole2-bootcamp-express-2027",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Bootcamp Express : Démarrer 2027 avec une Longueur d'Avance (Individuel)",
        "subtitle": "Sam. 19 & Dim. 20 Déc. 2026 (09h–15h) · 15 places · App MSF Offerte + Plan 2027 + CV FR/EN",
        "description": "2 jours 100 % pratiques : Module 1 Bilan 2026, Module 2 Plan d'Action 2027 avec ChatGPT & Gemini, Module 3 CV International FR/EN & LinkedIn Remote Work, Module 4 Anglais Pro & entretiens, Module 5 Installation de l'Application Exclusive MSF Group offerte + Attestation.",
        "item_format": "service",
        "price": 10000,
        "delivery_url": "/event/bootcamp-express-2027",
        "image_url": "/static/flyers/bootcamp-express-2027.jpg",
        "stock": 15,
        "featured": 1,
    },
    {
        "slug": "pole2-bootcamp-express-2027-duo",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Bootcamp Express 2027 — Offre Duo Spéciale Fêtes (2 Places, -50%)",
        "subtitle": "Sam. 19 & Dim. 20 Déc. 2026 · 15 000 FCFA pour 2 personnes (-50% sur la 2ème place !)",
        "description": "Venez à deux au Bootcamp Express 2027 (09h–15h, Avédji Limousine) : 2 places complètes incluant les 5 modules pratiques, l'Application Exclusive MSF Group, les Plans d'Action 2027, CV FR/EN + LinkedIn IA et 2 Attestations officielles.",
        "item_format": "service",
        "price": 15000,
        "delivery_url": "/event/bootcamp-express-2027",
        "image_url": "/static/flyers/bootcamp-express-2027.jpg",
        "stock": 15,
        "featured": 1,
    },
    {
        "slug": "pole2-workshop-avance-2027-etudiant",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Workshop « Prenez de l'Avance sur 2027 » — Étudiant (Solo)",
        "subtitle": "Sam. 19 Déc. 2026 (14h–18h) · Hybride (Avédji & En ligne) · Live Build App 30 min",
        "description": "4h 100 % pratiques : Bilan Vérité, Autopsie 6 freins, Plan KPI, IA & Live Build App « MSF Cap 2027 ».",
        "item_format": "service",
        "price": 3500,
        "delivery_url": "/event/workshop-avance-2027",
        "image_url": "/static/flyers/workshop-avance-2027.jpg",
        "stock": 60,
        "featured": 1,
    },
    {
        "slug": "pole2-workshop-avance-2027-etudiant-duo",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Workshop « Prenez de l'Avance sur 2027 » — Pack 2 Étudiants (Duo)",
        "subtitle": "Sam. 19 Déc. 2026 (14h–18h) · 5 000 FCFA pour 2 étudiants · Hybride (Avédji & En ligne)",
        "description": "Pack Duo Étudiants pour le Workshop Pratique & IA avec Fiche Bilan, Plan KPI et Plateforme MSF Cap 2027.",
        "item_format": "service",
        "price": 5000,
        "delivery_url": "/event/workshop-avance-2027",
        "image_url": "/static/flyers/workshop-avance-2027.jpg",
        "stock": 60,
        "featured": 1,
    },
    {
        "slug": "pole2-workshop-avance-2027-pro",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Workshop « Prenez de l'Avance sur 2027 » — Professionnel (Solo)",
        "subtitle": "Sam. 19 Déc. 2026 (14h–18h) · Hybride (Avédji & En ligne) · Plateforme MSF Cap 2027 incluse",
        "description": "Place Professionnel Solo au Workshop Avance 2027 : bilan vérité, plan chiffré automatisé par l'IA & Live Build App.",
        "item_format": "service",
        "price": 10000,
        "delivery_url": "/event/workshop-avance-2027",
        "image_url": "/static/flyers/workshop-avance-2027.jpg",
        "stock": 60,
        "featured": 1,
    },
    {
        "slug": "pole2-workshop-avance-2027-pro-duo",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Workshop « Prenez de l'Avance sur 2027 » — Pack 2 Professionnels (Duo)",
        "subtitle": "Sam. 19 Déc. 2026 (14h–18h) · 15 000 FCFA pour 2 pros · Hybride (Avédji & En ligne)",
        "description": "Pack Duo Professionnels pour le Workshop Avance 2027 avec tous les livrables et la plateforme MSF Cap 2027.",
        "item_format": "service",
        "price": 15000,
        "delivery_url": "/event/workshop-avance-2027",
        "image_url": "/static/flyers/workshop-avance-2027.jpg",
        "stock": 60,
        "featured": 1,
    },
    {
        "slug": "pole2-workshop-avance-2027-s2-matin",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Workshop « Prenez de l'Avance sur 2027 » — Session #2 Matin (Sam. 26 Déc.)",
        "subtitle": "Formation Gratuite · Inscription 2 000 FCFA (Reçu officiel 12B) · 08h30–11h30 · Avédji & En ligne",
        "description": "Dernière session de 2026 : 3h 100 % pratiques (Bilan Vérité, Roue de la Vie, Plan KPI 2027 & Live App Cap 2027). Clôture vendredi 25 déc. soir.",
        "item_format": "service",
        "price": 2000,
        "delivery_url": "/f/avance-2027-session2",
        "image_url": "/static/flyers/workshop-avance-2027-s2-matin.jpg",
        "stock": 80,
        "featured": 1,
    },
    {
        "slug": "pole2-workshop-avance-2027-s2-pro",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Workshop « Prenez de l'Avance sur 2027 » — Édition Pro + Networking (Sam. 26 Déc.)",
        "subtitle": "Formation Gratuite · Inscription 5 000 FCFA (Reçu officiel 12B) · 14h30–17h30 + 30 min Networking",
        "description": "Édition Cadres, Managers & Entrepreneurs PME : Plan 2027 chiffré, IA métier, Live App Cap 2027 et 30 min de Networking à Avédji Limousine.",
        "item_format": "service",
        "price": 5000,
        "delivery_url": "/f/avance-2027-session2",
        "image_url": "/static/flyers/workshop-avance-2027-s2-pro.jpg",
        "stock": 50,
        "featured": 1,
    },
    {
        "slug": "pole2-workshop-avance-2027-s2-visio",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Workshop « Prenez de l'Avance sur 2027 » — 100 % En Direct Visio (Dim. 27 Déc.)",
        "subtitle": "Formation Gratuite · Inscription 5 000 FCFA (Reçu officiel 12B) · 16h30–19h00 · Togo · Bénin · Diaspora",
        "description": "Accès direct visio PC ou mobile : Bilan vérité, Plan pragmatique KPI, Live Build IA « MSF Cap 2027 » et Kit PDF + Prompts IA offerts.",
        "item_format": "service",
        "price": 5000,
        "delivery_url": "/f/avance-2027-session2",
        "image_url": "/static/flyers/workshop-avance-2027-s2-visio.jpg",
        "stock": 100,
        "featured": 1,
    },
    {
        "slug": "pole2-ia-recherche-scientifique",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "IA Appliquée à la Recherche Scientifique (90 % Pratique)",
        "subtitle": "6 Ateliers Lab · Zotero + IA sans hallucination, Stats SPSS/R/Python & Rédaction IMRAD",
        "description": "90 % pratique sur votre vrai sujet de thèse, mémoire ou article scientifique. Repartez avec vos matrices Zotero, scripts stats et manuscrit structuré.",
        "item_format": "service",
        "price": 25000,
        "delivery_url": "/event/ia-recherche-scientifique",
        "image_url": "/static/flyers/ia-recherche-scientifique.jpg",
        "stock": 35,
        "featured": 1,
    },
    {
        "slug": "pole1-certificat-puericulture-petite-enfance",
        "category": "pole_1",
        "pole_label": "Pôle 1 · Langues, Éducation & Certificats Universitaires",
        "title": "Certificat Universitaire en Puériculture et Petite Enfance (90 % Pratique)",
        "subtitle": "Formatrice : Mawougna Marie-Claire (Bruxelles) · Soins nouveau-né, éveil Montessori & crèche",
        "description": "Formation certifiante 90 % manipulatoire dirigée par Mawougna Marie-Claire (Bruxelles) sur mannequins cliniques et cas réels de crèche. Certificat authentifié par QR Code.",
        "item_format": "service",
        "price": 45000,
        "delivery_url": "/event/certificat-puericulture-petite-enfance",
        "image_url": "/static/flyers/certificat-puericulture-petite-enfance.jpg",
        "stock": 30,
        "featured": 1,
    },
    {
        "slug": "pole3-automatisation-sante",
        "category": "pole_3",
        "pole_label": "Pôle 3 · Automatisation & Processus (Santé / PME)",
        "title": "Automatisation & IA Appliquées à la Santé (90 % Pratique)",
        "subtitle": "Cliniques, Pharmacies & Labos · Bot RDV WhatsApp 24/7, Dossier Patient & Facturation Auto",
        "description": "6 Labs pratiques pour déployer votre secrétariat WhatsApp patient, dictée médicale IA, alertes stock pharmacie et caisse automatisée.",
        "item_format": "service",
        "price": 30000,
        "delivery_url": "/event/automatisation-sante",
        "image_url": "/static/flyers/automatisation-sante.jpg",
        "stock": 35,
        "featured": 1,
    },
    {
        "slug": "pole2-bureautique-numerique",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Bureautique & Numérique (Outils essentiels & avancés)",
        "subtitle": "Word, Excel avancé, PowerPoint & outils cloud",
        "description": "Maîtrisez la bureautique moderne et les tableaux de bord professionnels.",
        "item_format": "service",
        "price": 30000,
    },
    {
        "slug": "pole2-ateliers-etudiants",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Ateliers Pratiques — Étudiants (Académique, recherche & méthodologie)",
        "subtitle": "Mémoires, veille documentaire IA & présentations",
        "description": "Gagnez en rigueur académique et accélérez vos recherches universitaires.",
        "item_format": "service",
        "price": 20000,
    },
    {
        "slug": "pole2-ateliers-professionnels",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Ateliers Pratiques — Professionnels (Productivité & efficacité)",
        "subtitle": "Gagner 2h par jour avec les outils numériques & IA",
        "description": "Appliquez immédiatement l'IA et l'automatisation bureautique dans votre poste.",
        "item_format": "service",
        "price": 35000,
    },
    {
        "slug": "pole2-ateliers-entrepreneurs",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "Ateliers Pratiques — Entrepreneurs (Stratégie & croissance assistée)",
        "subtitle": "Marketing, devis, prospection & pilotage assistés par IA",
        "description": "Développez votre chiffre d'affaires avec des systèmes digitaux accessibles.",
        "item_format": "service",
        "price": 45000,
    },
    {
        "slug": "pole2-ia-appliquee-quotidien",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "IA Appliquée au Quotidien (Rédaction, synthèse & outils métiers)",
        "subtitle": "Prompts avancés & assistants sur mesure",
        "description": "Transformez vos processus de rédaction, synthèse et service client.",
        "item_format": "service",
        "price": 30000,
        "featured": 1,
    },
    {
        "slug": "pole2-programme-python",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "PROGRAMME PYTHON (Développement & Scripts)",
        "subtitle": "De zéro jusqu'à vos premiers logiciels & scripts métiers",
        "description": "Apprentissage pratique orienté projets réels, données et automatisation.",
        "item_format": "service",
        "price": 50000,
    },
    {
        "slug": "pole2-creation-outils",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "CRÉATION D'OUTILS NUMÉRIQUES & APPLICATIONS",
        "subtitle": "Conception d'outils web, formulaires et mini-logiciels",
        "description": "Apprenez à concevoir et déployer des solutions concrètes pour le marché local.",
        "item_format": "service",
        "price": 60000,
    },
    {
        "slug": "pole2-robotic",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "ROBOTIC (Clubs & Ingénierie Robotique)",
        "subtitle": "Électronique, capteurs & projets jeunes / écoles",
        "description": "Initiez jeunes et étudiants à la logique d'ingénierie et aux systèmes embarqués.",
        "item_format": "service",
        "price": 40000,
    },
    {
        "slug": "pole2-creation-business",
        "category": "pole_2",
        "pole_label": "Pôle 2 · Informatique & IA Appliquée",
        "title": "CRÉATION DE BUSINESS DIGITAL & IA",
        "subtitle": "De l'idée au lancement commercial & premiers clients",
        "description": "Structurez votre offre, votre marketing et vos encaissements dès le premier mois.",
        "item_format": "service",
        "price": 65000,
    },
    # --- PÔLE 3 : AUTOMATISATION & PROCESSUS ---
    {
        "slug": "pole3-audit-cartographie",
        "category": "pole_3",
        "pole_label": "Pôle 3 · Automatisation & Processus (PME)",
        "title": "Audit & Cartographie des Processus Internes",
        "subtitle": "Diagnostic complet des flux PME & Microfinances",
        "description": "Identification des goulots d'étranglement et plan d'action chiffré.",
        "item_format": "service",
        "price": 75000,
    },
    {
        "slug": "pole3-automatisation-flux",
        "category": "pole_3",
        "pole_label": "Pôle 3 · Automatisation & Processus (PME)",
        "title": "Automatisation des Flux (Élimination des tâches répétitives)",
        "subtitle": "Synchronisation WhatsApp, Email, Devis, Facturation & CRM",
        "description": "Supprimez la saisie manuelle et fiabilisez vos opérations commerciales.",
        "item_format": "service",
        "price": 120000,
    },
    {
        "slug": "pole3-efficacite-operationnelle",
        "category": "pole_3",
        "pole_label": "Pôle 3 · Automatisation & Processus (PME)",
        "title": "Efficacité Opérationnelle & Optimisation des Méthodes",
        "subtitle": "Workflows d'équipe et gains de productivité mesurables",
        "description": "Standardisez vos procédures pour servir plus de clients sans alourdir la masse salariale.",
        "item_format": "service",
        "price": 95000,
    },
    {
        "slug": "pole3-structuration-reporting",
        "category": "pole_3",
        "pole_label": "Pôle 3 · Automatisation & Processus (PME)",
        "title": "Structuration & Reporting (Tableaux de bord de gestion)",
        "subtitle": "KPI Direction hebdomadaires en temps réel",
        "description": "Suivi des ventes, relances et rentabilité par canal sur tableau de bord unifié.",
        "item_format": "service",
        "price": 110000,
    },
    {
        "slug": "pole3-accompagnement-dedie",
        "category": "pole_3",
        "pole_label": "Pôle 3 · Automatisation & Processus (PME)",
        "title": "Accompagnement Dédié Startups & PME (Sur mesure)",
        "subtitle": "Déploiement complet & formation des équipes",
        "description": "Intégration clé en main dans votre entreprise avec suivi personnalisé.",
        "item_format": "service",
        "price": 150000,
        "featured": 1,
    },
    # --- PÔLE 3 : MSF COMMERCE SUITE (MINI-APPS BOUTIQUES, RESTAURANTS, PRESSINGS) ---
    {
        "slug": "pole3-miniapp-starter",
        "category": "pole_3",
        "pole_label": "Pôle 3 · Mini-Apps Gestion Commerces (PME)",
        "title": "Mini-App Gestion Commerce — Pack Starter (Boutique / Resto / Pressing)",
        "subtitle": "75 000 F mise en place + 15 000 F/mois · Caisse + Reçus WA, Stock, Dettes clients & Rapport mensuel",
        "description": "Application clé en main brandée au nom de votre structure : caisse rapide (Cash, TMoney/Mixx, Flooz), alertes stock, fichier clients, clôture journalière & rapport mensuel.",
        "item_format": "service",
        "price": 75000,
        "delivery_url": "/offre-gestion-commerce",
        "image_url": "/static/flyers/plaquette-commerce-boutique.jpg",
        "featured": 1,
    },
    {
        "slug": "pole3-miniapp-pro",
        "category": "pole_3",
        "pole_label": "Pôle 3 · Mini-Apps Gestion Commerces (PME)",
        "title": "Mini-App Gestion Commerce — Pack Pro Croissance (Recommandé)",
        "subtitle": "150 000 F mise en place + 25 000 F/mois · Fidélisation WA, Menu QR / Vitrine / Atelier Pressing & Rapports Hebdo",
        "description": "Solution complète multi-utilisateurs : tout Starter + campagnes fidélisation WhatsApp, notifications « Linge prêt ! », suivi livraisons, bénéfice net réel et rapports automatiques hebdo & mensuels.",
        "item_format": "service",
        "price": 150000,
        "delivery_url": "/offre-gestion-commerce",
        "image_url": "/static/flyers/plaquette-commerce-restaurant.jpg",
        "featured": 1,
    },
    {
        "slug": "pole3-miniapp-multi",
        "category": "pole_3",
        "pole_label": "Pôle 3 · Mini-Apps Gestion Commerces (PME)",
        "title": "Mini-App Gestion Commerce — Pack Multi-Sites & Sur-Mesure",
        "subtitle": "250 000 F mise en place + 45 000 F/mois · Multi-boutiques, Dashboard PDG, Fournisseurs & Support VIP",
        "description": "Pilotage consolidé multi-points de vente : transferts de stocks, suivi présence équipe, commissions/paie, développements sur-mesure et accompagnement VIP.",
        "item_format": "service",
        "price": 250000,
        "delivery_url": "/offre-gestion-commerce",
        "image_url": "/static/flyers/plaquette-commerce-pressing.jpg",
        "featured": 1,
    },
]


_CATALOG_SEEDED_WS: set = set()


def ensure_default_catalog(workspace_id: int = 1) -> None:
    ws_id = int(workspace_id or 1)
    if ws_id != 1:
        return
    cache_key = (db.DB_PATH, ws_id)
    if cache_key in _CATALOG_SEEDED_WS:
        return
    with db.get_conn() as conn:
        existing = conn.execute(
            "SELECT COUNT(*) FROM catalog_items WHERE COALESCE(workspace_id, 1) = ?",
            (ws_id,),
        ).fetchone()[0]
    ws = db.get_workspace(ws_id)
    currency = ws.get("currency") or "FCFA"
    now = _now()
    promo_slugs = {
        "pole1-formation-anglais-pratique-dec2026",
        "pole2-bootcamp-ia-anglais-dec2026",
        "pole2-bootcamp-express-2027",
        "pole2-bootcamp-express-2027-duo",
        "pole2-workshop-avance-2027-etudiant",
        "pole2-workshop-avance-2027-etudiant-duo",
        "pole2-workshop-avance-2027-pro",
        "pole2-workshop-avance-2027-pro-duo",
        "pole2-workshop-avance-2027-s2-matin",
        "pole2-workshop-avance-2027-s2-pro",
        "pole2-workshop-avance-2027-s2-visio",
        "pole2-ia-recherche-scientifique",
        "pole1-certificat-puericulture-petite-enfance",
        "pole3-automatisation-sante",
        "pole3-miniapp-starter",
        "pole3-miniapp-pro",
        "pole3-miniapp-multi",
        "pole1-home-tuition-kids-8-16",
        "livre-zero-blocage-anglais-couramment",
        "pole1-msf-kid-programm",
        "pole1-programm-aspire",
    }
    items_to_ensure = DEFAULT_CATALOG_ITEMS if not (existing and int(existing) > 0) else [
        it for it in DEFAULT_CATALOG_ITEMS if it["slug"] in promo_slugs
    ]
    with db.get_conn() as conn:
        for item in items_to_ensure:
            slug = item["slug"] if ws_id == 1 else f"{item['slug']}-ws{ws_id}"
            conn.execute(
                """
                INSERT OR IGNORE INTO catalog_items (
                    slug, workspace_id, category, pole_label, title, subtitle, description,
                    item_format, price, currency, delivery_url, image_url, stock, is_active, featured, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    slug,
                    ws_id,
                    item["category"],
                    item["pole_label"],
                    item["title"],
                    item["subtitle"],
                    item["description"],
                    item["item_format"],
                    float(item["price"]),
                    currency,
                    item.get("delivery_url", ""),
                    item.get("image_url", ""),
                    int(item.get("stock", -1)),
                    int(item.get("featured", 0)),
                    now,
                ),
            )
            if item["slug"] == "pole1-certificat-puericulture-petite-enfance":
                conn.execute(
                    """
                    UPDATE catalog_items
                    SET subtitle = ?, description = ?, image_url = ?, featured = 1
                    WHERE slug = ? AND subtitle NOT LIKE '%Mawougna%'
                    """,
                    (item["subtitle"], item["description"], item["image_url"], slug),
                )
            if item["slug"] in ("pole1-msf-kid-programm", "pole1-programm-aspire", "pole3-miniapp-starter", "pole3-miniapp-pro", "pole3-miniapp-multi") and item.get("image_url"):
                conn.execute(
                    """
                    UPDATE catalog_items
                    SET title = ?, subtitle = ?, description = ?, image_url = ?, featured = 1
                    WHERE slug = ? AND COALESCE(TRIM(image_url), '') = ''
                    """,
                    (item["title"], item["subtitle"], item["description"], item["image_url"], slug),
                )
    _CATALOG_SEEDED_WS.add(cache_key)


def list_items(workspace_id: int = 1, category: str = "", active_only: bool = False) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ensure_default_catalog(ws_id)
    clauses = ["COALESCE(workspace_id, 1) = ?"]
    params: List[Any] = [ws_id]
    if category:
        clauses.append("category = ?")
        params.append(category.strip())
    if active_only:
        clauses.append("is_active = 1")
    where = " AND ".join(clauses)
    with db.get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM catalog_items WHERE {where} ORDER BY featured DESC, category ASC, id ASC",
            tuple(params),
        ).fetchall()
    return [dict(r) for r in rows]


POLE_LABEL_MAP = {
    "book_ebook": "📚 Livres Électroniques (E-Book PDF)",
    "book_physical": "📖 Livres Physiques (Édition Imprimée)",
    "pole_1": "Pôle 1 · Langues & Communication Internationale",
    "pole_2": "Pôle 2 · Informatique & IA Appliquée",
    "pole_3": "Pôle 3 · Automatisation & Processus (PME)",
}


def _category_to_format(category: str) -> str:
    if category == "book_ebook":
        return "ebook"
    if category == "book_physical":
        return "physical_book"
    return "service"


def create_item(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    title = (data.get("title") or "").strip()[:160]
    if not title:
        return {"ok": False, "error": "Titre du produit/service requis."}
    category = (data.get("category") or "pole_1").strip()
    pole_label = (data.get("pole_label") or POLE_LABEL_MAP.get(category) or "Catalogue MSF GROUP").strip()
    fmt = (data.get("item_format") or "").strip()
    if fmt not in ("ebook", "physical_book", "service"):
        fmt = _category_to_format(category)
    price = max(0.0, float(data.get("price") or 0))
    stock = int(data.get("stock") if data.get("stock") not in ("", None) else (-1 if fmt != "physical_book" else 50))
    slug_base = _slugify(data.get("slug") or title)
    slug = f"{slug_base}-{secrets.token_hex(2)}"
    ws = db.get_workspace(ws_id)
    now = _now()
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO catalog_items (
                slug, workspace_id, category, pole_label, title, subtitle, description,
                item_format, price, currency, delivery_url, image_url, stock, is_active, featured, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                slug,
                ws_id,
                category,
                pole_label,
                title,
                (data.get("subtitle") or "").strip()[:200],
                (data.get("description") or "").strip()[:1000],
                fmt,
                price,
                (data.get("currency") or ws.get("currency") or "FCFA").strip()[:16],
                (data.get("delivery_url") or "").strip()[:500],
                (data.get("image_url") or "").strip()[:500],
                stock,
                1 if data.get("featured") else 0,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM catalog_items WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"ok": True, "item": dict(row)}


def update_item(item_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "Article introuvable."}
        cur = dict(row)
        new_cat = (data.get("category") or cur["category"]).strip()
        if "pole_label" in data and data.get("pole_label"):
            new_pole_label = str(data.get("pole_label")).strip()
        elif new_cat != cur["category"]:
            new_pole_label = POLE_LABEL_MAP.get(new_cat) or cur["pole_label"]
        else:
            new_pole_label = cur["pole_label"]
        if "item_format" in data and data.get("item_format") in ("ebook", "physical_book", "service"):
            new_fmt = str(data.get("item_format")).strip()
        elif new_cat != cur["category"]:
            new_fmt = _category_to_format(new_cat)
        else:
            new_fmt = cur["item_format"]

        conn.execute(
            """
            UPDATE catalog_items SET
                title = ?, subtitle = ?, description = ?, price = ?,
                delivery_url = ?, image_url = ?, stock = ?, is_active = ?, featured = ?,
                category = ?, pole_label = ?, item_format = ?
            WHERE id = ?
            """,
            (
                (data.get("title") or cur["title"]).strip()[:160],
                (data.get("subtitle") if "subtitle" in data else cur["subtitle"]).strip()[:200],
                (data.get("description") if "description" in data else cur["description"]).strip()[:1000],
                max(0.0, float(data.get("price") if "price" in data else cur["price"])),
                (data.get("delivery_url") if "delivery_url" in data else cur["delivery_url"]).strip()[:500],
                (data.get("image_url") if "image_url" in data else (cur.get("image_url") or "")).strip()[:500],
                int(data.get("stock") if "stock" in data else cur["stock"]),
                1 if int(data.get("is_active") if "is_active" in data else cur["is_active"]) else 0,
                1 if int(data.get("featured") if "featured" in data else (cur.get("featured") or 0)) else 0,
                new_cat,
                new_pole_label,
                new_fmt,
                item_id,
            ),
        )
        updated = conn.execute("SELECT * FROM catalog_items WHERE id = ?", (item_id,)).fetchone()
    return {"ok": True, "item": dict(updated)}


def delete_item(item_id: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        conn.execute("DELETE FROM catalog_items WHERE id = ?", (item_id,))
    return {"ok": True}


def save_item_ebook_file(item_id: int, filename: str, raw_bytes: bytes) -> Dict[str, Any]:
    """Attach an uploaded PDF/EPUB/ZIP file safely to a catalog item."""
    if not raw_bytes:
        return {"ok": False, "error": "Fichier vide."}
    if len(raw_bytes) > 25 * 1024 * 1024:
        return {"ok": False, "error": "Fichier trop volumineux (max 25 Mo)."}
    ext = os.path.splitext(os.path.basename(filename or ""))[1].lower()
    if ext not in (".pdf", ".epub", ".zip"):
        return {"ok": False, "error": "Format non autorisé. Utilisez PDF, EPUB ou ZIP."}
    with db.get_conn() as conn:
        row = conn.execute("SELECT id FROM catalog_items WHERE id = ?", (int(item_id),)).fetchone()
        if not row:
            return {"ok": False, "error": "Article introuvable."}
    safe_name = f"ebook_{int(item_id)}_{secrets.token_hex(4)}{ext}"
    dest = os.path.join(_ebooks_dir(), safe_name)
    with open(dest, "wb") as f:
        f.write(raw_bytes)
    delivery_ref = f"local:{safe_name}"
    with db.get_conn() as conn:
        conn.execute("UPDATE catalog_items SET delivery_url = ? WHERE id = ?", (delivery_ref, int(item_id)))
    return {"ok": True, "filename": safe_name, "delivery_url": delivery_ref}


def save_item_image_file(item_id: int, filename: str, raw_bytes: bytes) -> Dict[str, Any]:
    """Attach an uploaded flyer/cover image safely to a catalog item."""
    if not raw_bytes:
        return {"ok": False, "error": "Fichier image vide."}
    if len(raw_bytes) > 8 * 1024 * 1024:
        return {"ok": False, "error": "Image trop volumineuse (max 8 Mo)."}
    ext = os.path.splitext(os.path.basename(filename or ""))[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        return {"ok": False, "error": "Format non autorisé. Utilisez JPG, PNG ou WEBP."}
    with db.get_conn() as conn:
        row = conn.execute("SELECT id FROM catalog_items WHERE id = ?", (int(item_id),)).fetchone()
        if not row:
            return {"ok": False, "error": "Article introuvable."}
    uploads_dir = os.path.abspath(os.path.join(db.DATA_DIR, "uploads"))
    os.makedirs(uploads_dir, exist_ok=True)
    safe_name = f"cat_item_{int(item_id)}_{int(time.time())}{ext}"
    dest = os.path.join(uploads_dir, safe_name)
    with open(dest, "wb") as f:
        f.write(raw_bytes)
    image_url = f"/uploads/{safe_name}"
    with db.get_conn() as conn:
        conn.execute("UPDATE catalog_items SET image_url = ? WHERE id = ?", (image_url, int(item_id)))
        updated = conn.execute("SELECT * FROM catalog_items WHERE id = ?", (int(item_id),)).fetchone()
    return {"ok": True, "filename": safe_name, "image_url": image_url, "item": dict(updated)}


def resolve_local_ebook_path(delivery_url: str) -> Optional[str]:
    """Resolve a safe path inside EBOOKS_DIR for local:<filename> delivery URLs."""
    val = (delivery_url or "").strip()
    if not val.startswith("local:"):
        return None
    fname = os.path.basename(val[len("local:"):].strip())
    if not fname:
        return None
    base_dir = _ebooks_dir()
    full_path = os.path.abspath(os.path.join(base_dir, fname))
    if os.path.commonpath([base_dir, full_path]) != base_dir or not os.path.isfile(full_path):
        return None
    return full_path


def validate_voucher_code(code: str, workspace_id: int = 1) -> Dict[str, Any]:
    """Validate whether a 15 000 FCFA privilege voucher can be applied to a catalog order."""
    clean = re.sub(r"[^A-Z0-9_-]", "", (code or "").strip().upper())[:32]
    if not clean:
        return {"ok": False, "error": "Code bon privilège vide."}
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM privilege_vouchers WHERE UPPER(code) = ? AND COALESCE(workspace_id, 1) = ?",
            (clean, int(workspace_id or 1)),
        ).fetchone()
    if not row:
        return {"ok": False, "error": f"Bon « {clean} » introuvable."}
    v = dict(row)
    if v.get("status") == "redeemed":
        return {"ok": False, "error": f"Le bon {clean} a déjà été utilisé."}
    exp = (v.get("expires_at") or "").strip()
    today = datetime.now().strftime("%Y-%m-%d")
    if exp and exp < today:
        return {"ok": False, "error": f"Le bon {clean} a expiré le {exp}."}
    return {
        "ok": True,
        "id": v["id"],
        "code": v["code"],
        "value_amount": float(v.get("value_amount") or 15000),
        "channel_tag": v.get("channel_tag") or "",
        "rep_username": v.get("rep_username") or "",
    }


def create_order(data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    import json as _json

    ws_id = int(workspace_id or 1)
    ensure_default_catalog(ws_id)
    name = (data.get("customer_name") or "").strip()[:120]
    phone = wa_client.format_plus_phone(data.get("customer_phone") or "")
    email = (data.get("customer_email") or "").strip().lower()[:160]
    addr = (data.get("delivery_address") or "").strip()[:240]
    pay_method = (data.get("payment_method") or "TMoney").strip()[:60]
    pay_ref = (data.get("payment_ref") or "").strip()[:80]
    raw_rep = (data.get("rep") or data.get("rep_username") or "").strip()[:60]
    raw_voucher = (data.get("voucher_code") or "").strip().upper()[:32]

    raw_items = data.get("items")
    cart_reqs: List[Dict[str, int]] = []
    if isinstance(raw_items, list) and raw_items:
        for entry in raw_items[:20]:
            try:
                iid = int(entry.get("item_id") or 0)
                q = max(1, min(100, int(entry.get("quantity") or 1)))
            except (TypeError, ValueError, AttributeError):
                continue
            if iid > 0:
                cart_reqs.append({"item_id": iid, "quantity": q})
    elif data.get("item_id"):
        cart_reqs.append({"item_id": int(data.get("item_id") or 0), "quantity": max(1, min(100, int(data.get("quantity") or 1)))})

    if not cart_reqs or not name or not phone:
        return {"ok": False, "error": "Article(s), nom complet et WhatsApp requis."}

    resolved_lines: List[Dict[str, Any]] = []
    with db.get_conn() as conn:
        for req in cart_reqs:
            it = conn.execute("SELECT * FROM catalog_items WHERE id = ?", (req["item_id"],)).fetchone()
            if not it:
                return {"ok": False, "error": f"Produit introuvable (#{req['item_id']})."}
            it_d = dict(it)
            if it_d["stock"] is not None and int(it_d["stock"]) >= 0 and int(it_d["stock"]) < req["quantity"]:
                return {"ok": False, "error": f"Stock insuffisant pour {it_d['title']} ({it_d['stock']} restant(s))."}
            resolved_lines.append({"item": it_d, "quantity": req["quantity"]})

    # Prefer an ebook item as primary item if cart contains one (unlocks download link automatically)
    primary = next((ln["item"] for ln in resolved_lines if ln["item"]["item_format"] == "ebook"), resolved_lines[0]["item"])
    ws_id = int(primary.get("workspace_id") or ws_id)

    voucher_used = ""
    discount_amount = 0.0
    voucher_rep = ""
    if raw_voucher:
        v_chk = validate_voucher_code(raw_voucher, ws_id)
        if not v_chk.get("ok"):
            return v_chk
        voucher_used = v_chk["code"]
        discount_amount = float(v_chk["value_amount"])
        voucher_rep = v_chk.get("rep_username") or ""

    subtotal = sum(float(ln["item"].get("price") or 0) * ln["quantity"] for ln in resolved_lines)
    applied_discount = round(min(subtotal, discount_amount), 2) if voucher_used else 0.0
    total_amount = round(max(0.0, subtotal - applied_discount), 2)

    total_qty = sum(ln["quantity"] for ln in resolved_lines)
    if len(resolved_lines) == 1:
        item_title = primary["title"]
        unit_price = float(primary.get("price") or 0)
    else:
        item_title = " + ".join(f"{ln['item']['title']} (×{ln['quantity']})" for ln in resolved_lines)[:240]
        unit_price = subtotal

    rep_username = db.resolve_rep_username(raw_rep or voucher_rep, ws_id) if (raw_rep or voucher_rep) else ""
    order_ref = f"CMD-{datetime.now().strftime('%m%d')}-{secrets.token_hex(3).upper()}"
    synth_email = email if (email and "@" in email) else f"cmd.{secrets.token_hex(4)}@catalog.local"

    fmt_label = {"ebook": "E-Book PDF", "physical_book": "Livre Physique", "service": "Formation/Service"}.get(
        primary["item_format"], primary["item_format"]
    )
    items_summary_json = _json.dumps(
        [
            {
                "item_id": ln["item"]["id"],
                "title": ln["item"]["title"],
                "format": ln["item"]["item_format"],
                "qty": ln["quantity"],
                "price": float(ln["item"].get("price") or 0),
            }
            for ln in resolved_lines
        ],
        ensure_ascii=False,
    )

    db.upsert_contacts(
        records=[{
            "email": synth_email,
            "full_name": name,
            "phone": phone,
            "company": addr,
            "status": "followup",
            "deal_value": total_amount,
            "notes": f"Commande {order_ref} : {item_title}" + (f" (Bon {voucher_used}: -{int(applied_discount)} F)" if voucher_used else ""),
        }],
        source_type="catalog",
        source_name=f"Catalogue · {fmt_label}",
        source_ref=order_ref,
        extra_tag=f"Catalogue MSF, {fmt_label}",
        workspace_id=ws_id,
    )

    now = _now()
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

        if cid:
            if rep_username:
                conn.execute(
                    "UPDATE contacts SET lead_score = MAX(COALESCE(lead_score, 0), 90), assigned_to = COALESCE(NULLIF(TRIM(assigned_to), ''), ?), updated_at = ? WHERE id = ?",
                    (rep_username, now, cid),
                )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                (
                    cid,
                    f"🛍️ Commande {order_ref} ({fmt_label}) : {item_title} = {int(total_amount)} {primary['currency']}"
                    + (f" · Bon {voucher_used} (-{int(applied_discount)} F)" if voucher_used else "")
                    + (f" · Rep: {rep_username}" if rep_username else ""),
                    now,
                ),
            )

        if voucher_used:
            conn.execute("UPDATE privilege_vouchers SET status = 'redeemed' WHERE UPPER(code) = ?", (voucher_used,))

        cur = conn.execute(
            """
            INSERT INTO catalog_orders (
                order_ref, workspace_id, item_id, item_title, item_format, quantity,
                unit_price, total_amount, customer_name, customer_phone, customer_email,
                delivery_address, payment_method, payment_ref, payment_status,
                rep_username, contact_id, download_token, voucher_code, discount_amount,
                items_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, '', ?, ?, ?, ?)
            """,
            (
                order_ref, ws_id, primary["id"], item_title, primary["item_format"], total_qty,
                unit_price, total_amount, name, phone, email, addr, pay_method, pay_ref,
                rep_username, cid, voucher_used, applied_discount, items_summary_json, now,
            ),
        )
        oid = cur.lastrowid

    checkout_url = ""
    try:
        gw_cfg = payments_hub.get_gateway_config(ws_id, include_secrets=False)
        if gw_cfg.get("enabled") and total_amount > 0:
            gw = payments_hub.create_gateway_checkout(
                workspace_id=ws_id,
                amount=total_amount,
                ref=order_ref,
                customer_name=name,
                customer_email=email,
                customer_phone=phone,
                description=f"{item_title} ({order_ref})",
            )
            if gw.get("ok"):
                checkout_url = gw.get("checkout_url") or ""
    except Exception:
        checkout_url = ""

    try:
        if wa_client.is_bridge_alive(ws_id):
            st = wa_client.bridge_get("/status", timeout=2.0, workspace_id=ws_id)
            if st.get("state") == "connected":
                pay_line = f"\n💳 Lien de paiement instantané : {checkout_url}\n" if checkout_url else "\n"
                msg = (
                    f"🛍️ *COMMANDE ENREGISTRÉE — {order_ref}*\n"
                    f"Bonjour {name.split(' ')[0]} 👋\n"
                    f"• Article(s) : *{item_title}*\n"
                    + (f"• Réduction Bon {voucher_used} : *-{int(applied_discount):,} {primary['currency']}*\n" if voucher_used else "")
                    + f"• Total à régler : *{int(total_amount):,} {primary['currency']}*\n"
                    f"• Mode : {pay_method}\n"
                    + pay_line
                    + "Dès confirmation du règlement, votre livraison / accès est débloqué automatiquement !"
                ).replace(",", " ")
                wa_client.bridge_post("/send", {"phone": phone, "text": msg}, timeout=10.0, workspace_id=ws_id)
    except Exception:
        pass

    return {
        "ok": True,
        "id": oid,
        "order_ref": order_ref,
        "subtotal": subtotal,
        "discount_amount": applied_discount,
        "total_amount": total_amount,
        "voucher_code": voucher_used,
        "contact_id": cid,
        "checkout_url": checkout_url,
    }


def list_orders(workspace_id: int = 1) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM catalog_orders WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 200",
            (ws_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def confirm_order_payment(order_id: int, payment_ref: str = "", base_url: str = "") -> Dict[str, Any]:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM catalog_orders WHERE id = ?", (order_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "Commande introuvable."}
        order = dict(row)
        it_row = conn.execute("SELECT * FROM catalog_items WHERE id = ?", (order["item_id"],)).fetchone()
        item = dict(it_row) if it_row else {}

    ws_id = int(order.get("workspace_id") or 1)
    ws = db.get_workspace(ws_id)
    pub_base = (base_url or ws.get("public_base_url") or "").strip().rstrip("/")
    ref_final = (payment_ref or order.get("payment_ref") or order["order_ref"]).strip()
    dl_token = order.get("download_token") or ""
    if order["item_format"] == "ebook" and not dl_token:
        dl_token = secrets.token_urlsafe(12)

    cur_status = (order.get("payment_status") or "").strip().lower()
    was_pending = cur_status not in ("paid", "delivered")
    rep_username = db.resolve_rep_username(order.get("rep_username") or "", ws_id) if order.get("rep_username") else ""
    amt = float(order.get("total_amount") or 0)

    if amt > 0:
        with db.get_conn() as conn:
            has_pay = conn.execute(
                """
                SELECT id FROM student_payments
                WHERE COALESCE(workspace_id, 1) = ?
                  AND (order_ref = ? OR course_name LIKE ? OR payment_ref = ? OR payment_ref LIKE ?)
                LIMIT 1
                """,
                (ws_id, order["order_ref"], f"%({order['order_ref']})%", order["order_ref"], f"%({order['order_ref']})%"),
            ).fetchone()
        if not has_pay:
            pay_payload = {
                "contact_id": order.get("contact_id"),
                "student_name": order["customer_name"],
                "student_phone": order["customer_phone"],
                "student_email": order.get("customer_email") or "",
                "course_name": f"{order['item_title']} ({order['order_ref']})",
                "total_fee": amt,
                "amount_paid": amt,
                "payment_method": order.get("payment_method") or "TMoney",
                "payment_ref": ref_final,
                "notes": f"Catalogue MSF ({order['item_format']}) x{order['quantity']}",
                "rep_username": rep_username,
                "order_ref": order["order_ref"],
                "workspace_id": ws_id,
            }
            pay_res = payments_hub.create_payment(pay_payload)
            if not pay_res.get("ok") and pay_res.get("duplicate"):
                pay_payload["payment_ref"] = f"{ref_final} ({order['order_ref']})" if ref_final != order["order_ref"] else f"CAT-{order['order_ref']}"
                pay_res = payments_hub.create_payment(pay_payload)
            if not pay_res.get("ok") and pay_res.get("duplicate"):
                pay_payload["payment_ref"] = order["order_ref"]
                pay_res = payments_hub.create_payment(pay_payload)
            if not pay_res.get("ok"):
                return {"ok": False, "error": pay_res.get("error") or "Impossible d'enregistrer le paiement."}

    if was_pending and item and item.get("stock") is not None and int(item["stock"]) > 0:
        new_stock = max(0, int(item["stock"]) - int(order.get("quantity") or 1))
        with db.get_conn() as conn:
            conn.execute("UPDATE catalog_items SET stock = ? WHERE id = ?", (new_stock, item["id"]))

    next_status = "delivered" if cur_status == "delivered" else "paid"
    now = _now()
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE catalog_orders SET payment_status = ?, payment_ref = ?, download_token = ?, rep_username = ? WHERE id = ?",
            (next_status, ref_final, dl_token, rep_username, order_id),
        )
        if order.get("contact_id"):
            if rep_username:
                conn.execute(
                    "UPDATE contacts SET status = 'client', assigned_to = COALESCE(NULLIF(TRIM(assigned_to), ''), ?), updated_at = ? WHERE id = ?",
                    (rep_username, now, order["contact_id"]),
                )
            else:
                conn.execute(
                    "UPDATE contacts SET status = 'client', updated_at = ? WHERE id = ?",
                    (now, order["contact_id"]),
                )

    dl_url = ""
    if dl_token:
        raw_dl = (item.get("delivery_url") or "").strip()
        if raw_dl.startswith(("http://", "https://")):
            dl_url = raw_dl
        else:
            dl_url = f"{pub_base}/catalogue/download/{dl_token}" if pub_base.startswith("http") else f"/catalogue/download/{dl_token}"

    # Best-effort internal WhatsApp + Direct Email delivery
    ord_ws = max(1, int(order.get("workspace_id") or 1))
    ord_ws_obj = db.get_workspace(ord_ws)
    ord_brand = (ord_ws_obj.get("name") or "MSF GROUP").strip()
    if order.get("customer_phone"):
        try:
            if wa_client.is_bridge_alive(ord_ws):
                pickup_lbl = "Avédji Limousine" if ord_ws == 1 else ord_brand
                extra = f"\n📥 *Téléchargez votre E-Book ici :*\n{dl_url}" if dl_url else (
                    f"\n📦 *Livraison / Retrait :* {pickup_lbl} (ou adresse : {order.get('delivery_address') or 'Lomé'})"
                    if order["item_format"] == "physical_book"
                    else "\n🎓 Notre équipe vous accueille au centre ou en ligne pour démarrer !"
                )
                msg = (
                    f"✅ *PAIEMENT CONFIRMÉ — {order['order_ref']}*\n"
                    f"Merci {order['customer_name']} !\n"
                    f"• Article : *{order['item_title']}*\n"
                    f"• Montant réglé : *{int(order['total_amount']):,} FCFA*{extra}"
                ).replace(",", " ")
                wa_client.bridge_post("/send", {"phone": order["customer_phone"], "text": msg}, timeout=10.0, workspace_id=ord_ws)
        except Exception:
            pass

    if order.get("customer_email") and "@" in order["customer_email"]:
        try:
            extra_mail = f"<p>📥 <strong>Téléchargez votre E-Book :</strong> <a href=\"{dl_url}\">{dl_url}</a></p>" if dl_url else ""
            foot_lbl = "MSF GROUP (Avédji Limousine, Lomé)" if ord_ws == 1 else ord_brand
            campaigns.send_direct_email(
                to_email=order["customer_email"],
                subject=f"Confirmation & Livraison — {order['item_title']} ({order['order_ref']})",
                body=(
                    f"<p>Bonjour <strong>{order['customer_name']}</strong>,</p>"
                    f"<p>Votre paiement pour <strong>{order['item_title']}</strong> (Réf. {order['order_ref']}) est bien confirmé ✅.</p>"
                    f"{extra_mail}"
                    f"<p>Merci pour votre confiance — {foot_lbl}.</p>"
                ),
                to_name=order["customer_name"],
                workspace_id=ord_ws,
                contact_id=order.get("contact_id"),
            )
        except Exception:
            pass

    return {"ok": True, "order_ref": order["order_ref"], "download_token": dl_token, "download_url": dl_url}


def mark_order_delivered(order_id: int, base_url: str = "") -> Dict[str, Any]:
    """Confirm payment if still pending/missing, then mark the catalog order as delivered/picked up."""
    now = _now()
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM catalog_orders WHERE id = ?", (int(order_id),)).fetchone()
        if not row:
            return {"ok": False, "error": "Commande introuvable."}
        order = dict(row)

    # Always ensure payment & CA receipt exist before transitioning to delivered
    pay_chk = confirm_order_payment(int(order_id), payment_ref=order.get("payment_ref") or "", base_url=base_url)
    if not pay_chk.get("ok"):
        return pay_chk

    with db.get_conn() as conn:
        conn.execute(
            "UPDATE catalog_orders SET payment_status = 'delivered' WHERE id = ?",
            (int(order_id),),
        )
        if order.get("contact_id"):
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                (order["contact_id"], f"📦 Livraison/Retrait effectué — {order['order_ref']} ({order['item_title']})", now),
            )
    if order.get("customer_phone"):
        ord_ws_d = max(1, int(order.get("workspace_id") or 1))
        ord_brand_d = (db.get_workspace(ord_ws_d).get("name") or "MSF GROUP").strip()
        try:
            if wa_client.is_bridge_alive(ord_ws_d):
                msg = (
                    f"📦 *COMMANDE LIVRÉE — {order['order_ref']}*\n"
                    f"Merci {order['customer_name']} ! Votre commande *{order['item_title']}* a bien été remise.\n"
                    f"Excellente continuation avec {ord_brand_d} ! 🚀"
                )
                wa_client.bridge_post("/send", {"phone": order["customer_phone"], "text": msg}, timeout=10.0, workspace_id=ord_ws_d)
        except Exception:
            pass
    return {"ok": True, "order_ref": order["order_ref"], "status": "delivered"}


def assign_order_rep(order_id: int, raw_rep: str, workspace_id: int = 1) -> Dict[str, Any]:
    """Assign or change the sales rep for a catalog order and its linked payment row."""
    ws_id = int(workspace_id or 1)
    rep_username = db.resolve_rep_username(raw_rep, ws_id) if (raw_rep or "").strip() else ""
    now = _now()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM catalog_orders WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(order_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Commande introuvable."}
        order = dict(row)
        old_rep = (order.get("rep_username") or "").strip().lower()
        oref = order["order_ref"]
        conn.execute("UPDATE catalog_orders SET rep_username = ? WHERE id = ?", (rep_username, int(order_id)))
        conn.execute(
            """
            UPDATE student_payments
            SET rep_username = ?, order_ref = COALESCE(NULLIF(TRIM(order_ref), ''), ?)
            WHERE COALESCE(workspace_id, 1) = ?
              AND (order_ref = ? OR course_name LIKE ? OR payment_ref = ? OR payment_ref LIKE ?)
            """,
            (rep_username, oref, ws_id, oref, f"%({oref})%", oref, f"%({oref})%"),
        )
        if order.get("contact_id"):
            c_row = conn.execute("SELECT assigned_to FROM contacts WHERE id = ?", (order["contact_id"],)).fetchone()
            cur_ass = (c_row["assigned_to"] or "").strip().lower() if c_row else ""
            if not cur_ass or (old_rep and cur_ass == old_rep):
                conn.execute(
                    "UPDATE contacts SET assigned_to = ?, updated_at = ? WHERE id = ?",
                    (rep_username, now, order["contact_id"]),
                )
    return {"ok": True, "id": int(order_id), "order_ref": order["order_ref"], "rep_username": rep_username}


def delete_order(order_id: int, workspace_id: int = 1) -> Dict[str, Any]:
    """Delete a catalog order (e.g. test order) together with any linked student_payments row."""
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM catalog_orders WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(order_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Commande introuvable."}
        order = dict(row)
        oref = order["order_ref"]
        del_pay = conn.execute(
            """
            DELETE FROM student_payments
            WHERE COALESCE(workspace_id, 1) = ?
              AND (order_ref = ? OR course_name LIKE ? OR payment_ref = ? OR payment_ref LIKE ?)
            """,
            (ws_id, oref, f"%({oref})%", oref, f"%({oref})%"),
        ).rowcount
        conn.execute("DELETE FROM catalog_orders WHERE id = ?", (int(order_id),))
    return {"ok": True, "order_ref": oref, "deleted_payments": int(del_pay or 0)}


def get_order_by_download_token(token: str) -> Optional[Dict[str, Any]]:
    tok = (token or "").strip()
    if not tok:
        return None
    with db.get_conn() as conn:
        row = conn.execute(
            """
            SELECT o.*, i.delivery_url, i.subtitle, i.description
            FROM catalog_orders o
            LEFT JOIN catalog_items i ON i.id = o.item_id
            WHERE o.download_token = ? AND o.payment_status IN ('paid', 'delivered')
            """,
            (tok,),
        ).fetchone()
    return dict(row) if row else None


# ---------------- SCORPION 90-DAY COMMERCIAL PLAN (VOUCHERS 15 000 FCFA & 1-3-7) ----------------


def generate_voucher_batch(
    workspace_id: int = 1,
    channel_tag: str = "VIP15K",
    count: int = 1,
    rep_username: str = "",
    value_amount: float = 15000.0,
    expiry_days: int = 14,
) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    ch = re.sub(r"[^A-Z0-9_-]", "", (channel_tag or "VIP15K").strip().upper())[:24] or "VIP15K"
    qty = max(1, min(50, int(count or 1)))
    rep = db.resolve_rep_username(rep_username, ws_id) if rep_username else ""
    now = _now()
    exp = (datetime.now() + timedelta(days=max(1, int(expiry_days or 14)))).strftime("%Y-%m-%d")
    created: List[Dict[str, Any]] = []
    with db.get_conn() as conn:
        for _ in range(qty):
            code = f"{ch}-{secrets.token_hex(2).upper()}"
            cur = conn.execute(
                """
                INSERT INTO privilege_vouchers (
                    code, workspace_id, channel_tag, rep_username, value_amount,
                    status, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, 'issued', ?, ?)
                """,
                (code, ws_id, ch, rep, float(value_amount or 15000), exp, now),
            )
            created.append({"id": cur.lastrowid, "code": code, "channel_tag": ch, "rep_username": rep, "expires_at": exp})
    return {"ok": True, "created": created, "count": len(created)}


def claim_voucher(code_or_channel: str, data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    raw_code = re.sub(r"[^A-Z0-9_-]", "", (code_or_channel or "VIP15K").strip().upper())[:32] or "VIP15K"
    name = (data.get("holder_name") or data.get("full_name") or "").strip()[:120]
    phone = wa_client.format_plus_phone(data.get("holder_phone") or data.get("phone") or "")
    email = (data.get("holder_email") or data.get("email") or "").strip().lower()[:160]
    pole = (data.get("interest_pole") or "Pôle 1 · Langues").strip()[:120]
    raw_rep = (data.get("rep") or data.get("rep_username") or "").strip()[:60]
    if not name or not phone:
        return {"ok": False, "error": "Votre nom complet et numéro WhatsApp sont requis."}

    now = _now()
    exp = (datetime.now() + timedelta(days=14)).strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        existing = conn.execute("SELECT * FROM privilege_vouchers WHERE UPPER(code) = ?", (raw_code,)).fetchone()
        if existing:
            v = dict(existing)
            ws_id = int(v.get("workspace_id") or ws_id)
            ch_tag = v["channel_tag"]
            rep = db.resolve_rep_username(raw_rep, ws_id) if raw_rep else (v.get("rep_username") or "")
        else:
            ch_tag = raw_code
            rep = db.resolve_rep_username(raw_rep, ws_id) if raw_rep else ""
            raw_code = f"{ch_tag}-{secrets.token_hex(2).upper()}"
            conn.execute(
                """
                INSERT INTO privilege_vouchers (
                    code, workspace_id, channel_tag, rep_username, value_amount,
                    status, expires_at, created_at
                ) VALUES (?, ?, ?, ?, 15000, 'issued', ?, ?)
                """,
                (raw_code, ws_id, ch_tag, rep, exp, now),
            )
            v = dict(conn.execute("SELECT * FROM privilege_vouchers WHERE code = ?", (raw_code,)).fetchone())

    synth_email = email if (email and "@" in email) else f"bon.{secrets.token_hex(4)}@scorpion.local"
    db.upsert_contacts(
        records=[{
            "email": synth_email,
            "full_name": name,
            "phone": phone,
            "status": "followup",
            "deal_value": 15000.0,
            "notes": f"Bon Privilège 15 000 FCFA ({raw_code}) · Canal {ch_tag} · Intérêt: {pole}",
        }],
        source_type="scorpion_qr",
        source_name=f"Bon 15k · {ch_tag}",
        source_ref=raw_code,
        extra_tag=f"Ticket 15000F, Canal {ch_tag}",
        workspace_id=ws_id,
    )

    with db.get_conn() as conn:
        c_row = conn.execute(
            "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
            (ws_id, synth_email),
        ).fetchone()
        cid = int(c_row["id"]) if c_row else wa_client.find_contact_id_by_phone(conn, phone, workspace_id=ws_id)
        if cid:
            if rep:
                conn.execute(
                    "UPDATE contacts SET lead_score = MAX(COALESCE(lead_score, 0), 92), assigned_to = COALESCE(NULLIF(TRIM(assigned_to), ''), ?), updated_at = ? WHERE id = ?",
                    (rep, now, cid),
                )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                (cid, f"🎫 Bon Privilège 15 000 F activé ({raw_code} · Canal {ch_tag}) — Intérêt : {pole}", now),
            )
        conn.execute(
            """
            UPDATE privilege_vouchers SET
                holder_name = ?, holder_phone = ?, holder_email = ?, interest_pole = ?,
                rep_username = COALESCE(NULLIF(TRIM(rep_username), ''), ?),
                status = CASE WHEN status = 'issued' THEN 'claimed' ELSE status END,
                contact_id = ?, expires_at = COALESCE(NULLIF(expires_at, ''), ?)
            WHERE id = ?
            """,
            (name, phone, email, pole, rep, cid, exp, v["id"]),
        )
        updated = dict(conn.execute("SELECT * FROM privilege_vouchers WHERE id = ?", (v["id"],)).fetchone())

    # Step 1 Anti-Fraude Happy Quinn: zero data money transferred remotely — only free Mini-Guide & center invitation
    try:
        if wa_client.is_bridge_alive(ws_id):
            st = wa_client.bridge_get("/status", timeout=2.0, workspace_id=ws_id)
            if st.get("state") == "connected":
                msg = (
                    f"👑 *BON PRIVILÈGE 15 000 FCFA ACTIVÉ — {raw_code}*\n"
                    f"Bienvenue {name.split(' ')[0]} !\n\n"
                    f"🎁 *Votre Mini-Guide Gratuit :* 10 phrases d'anglais pro + 5 prompts IA prêts à l'emploi.\n"
                    f"📍 *Finalisez votre inscription sur place* à Avédji Limousine (Carrefour Adroukpapé, en face de Monsieur Thé) "
                    f"en vue des sessions du *11 Janvier 2027* ou lors de votre bilan gratuit !\n"
                    f"⏳ Valable jusqu'au *{updated['expires_at']}*."
                )
                wa_client.bridge_post("/send", {"phone": phone, "text": msg}, timeout=10.0, workspace_id=ws_id)
    except Exception:
        pass

    return {"ok": True, "voucher": updated}


def checkin_voucher(voucher_id: int, send_bonus_data: bool = True) -> Dict[str, Any]:
    now = _now()
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM privilege_vouchers WHERE id = ?", (voucher_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "Bon privilège introuvable."}
        v = dict(row)
        conn.execute(
            "UPDATE privilege_vouchers SET status = 'checked_in', bonus_data_sent = ?, checked_in_at = ? WHERE id = ?",
            (1 if send_bonus_data else v.get("bonus_data_sent", 0), now, voucher_id),
        )
        if v.get("contact_id"):
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'meeting', ?, ?)",
                (v["contact_id"], f"✅ Check-in physique Bon {v['code']} au centre + Pass Wi-Fi/Data débloqué", now),
            )
        updated = dict(conn.execute("SELECT * FROM privilege_vouchers WHERE id = ?", (voucher_id,)).fetchone())
    return {"ok": True, "voucher": updated}


SCORPION_SCRIPTS = {
    "j1": (
        "Bonjour {prenom}, c'est {rep} de MSF GROUP (Avédji Limousine, Carrefour Adroukpapé). Ravi de notre échange ! "
        "Votre bon privilège de 15 000 FCFA est réservé. Nous lançons le Bootcamp IA & Anglais (Samedis 12 & 19 Déc., 6h pratiques). "
        "Je vous bloque une place ?"
    ),
    "j3": (
        "Bonjour {prenom}, nos sessions pratiques IA & Anglais aident déjà les participants à automatiser emails, rapports Excel et oral professionnel. "
        "Le Bootcamp IA & Anglais démarre les samedis 12 & 19 Déc. (Étudiants 10 000 F / Pros 25 000 F). On vous réserve un créneau ?"
    ),
    "j7": (
        "Bonjour {prenom}, petit rappel : votre bon privilège de 15 000 FCFA expire dans 48h. "
        "Préférez-vous passer 15 min cette semaine pour votre bilan gratuit, ou je libère le bon pour quelqu'un d'autre ?"
    ),
}


def get_scorpion_dashboard(workspace_id: int = 1, public_base_url: str = "") -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    ws = db.get_workspace(ws_id)
    base = (public_base_url or ws.get("public_base_url") or "").strip().rstrip("/")
    week_ago = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")

    with db.get_conn() as conn:
        leads_week = conn.execute(
            "SELECT COUNT(*) AS n FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND created_at >= ?",
            (ws_id, week_ago),
        ).fetchone()["n"]
        relances_week = conn.execute(
            """
            SELECT COUNT(*) AS n FROM contact_activities ca
            JOIN contacts c ON c.id = ca.contact_id
            WHERE COALESCE(c.workspace_id, 1) = ? AND ca.created_at >= ? AND ca.kind LIKE 'scorpion_%'
            """,
            (ws_id, week_ago),
        ).fetchone()["n"]
        vouchers_checked = conn.execute(
            "SELECT COUNT(*) AS n FROM privilege_vouchers WHERE COALESCE(workspace_id, 1) = ? AND status = 'checked_in'",
            (ws_id,),
        ).fetchone()["n"]
        clients_week = conn.execute(
            "SELECT COUNT(*) AS n FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND status = 'client' AND updated_at >= ?",
            (ws_id, week_ago),
        ).fetchone()["n"]
        rdv_week = conn.execute(
            "SELECT COUNT(*) AS n FROM appointments WHERE COALESCE(workspace_id, 1) = ? AND created_at >= ?",
            (ws_id, week_ago),
        ).fetchone()["n"]

        channel_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT channel_tag,
                       COUNT(*) AS total,
                       SUM(CASE WHEN status = 'claimed' THEN 1 ELSE 0 END) AS claimed,
                       SUM(CASE WHEN status = 'checked_in' THEN 1 ELSE 0 END) AS checked_in
                FROM privilege_vouchers
                WHERE COALESCE(workspace_id, 1) = ?
                GROUP BY channel_tag
                ORDER BY checked_in DESC, claimed DESC, total DESC
                """,
                (ws_id,),
            ).fetchall()
        ]
        vouchers = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM privilege_vouchers WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 100",
                (ws_id,),
            ).fetchall()
        ]
        candidates = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, full_name, first_name, phone, email, status, assigned_to, created_at
                FROM contacts
                WHERE COALESCE(workspace_id, 1) = ? AND status IN ('new', 'contacted', 'followup')
                ORDER BY id DESC LIMIT 40
                """,
                (ws_id,),
            ).fetchall()
        ]
        done_stages: Dict[int, set] = {}
        if candidates:
            cids = [str(int(c["id"])) for c in candidates]
            arows = conn.execute(
                f"SELECT contact_id, kind FROM contact_activities WHERE contact_id IN ({','.join(cids)}) AND kind IN ('scorpion_j1','scorpion_j3','scorpion_j7')"
            ).fetchall()
            for ar in arows:
                done_stages.setdefault(int(ar["contact_id"]), set()).add(ar["kind"])

    now_dt = datetime.now()
    followup_queue: List[Dict[str, Any]] = []
    for c in candidates:
        cid = int(c["id"])
        sent = done_stages.get(cid, set())
        try:
            age_days = max(0, (now_dt - datetime.fromisoformat(str(c["created_at"])[:19])).days)
        except Exception:
            age_days = 0
        if "scorpion_j1" not in sent:
            stage = "j1"
            stage_label = "J+1 · Chaleur & Bootcamp 12/19 Déc."
        elif "scorpion_j3" not in sent:
            stage = "j3"
            stage_label = "J+3 · Preuve Sociale Atelier"
        elif "scorpion_j7" not in sent:
            stage = "j7"
            stage_label = "J+7 · Expiration Bon 15 000 F"
        else:
            continue
        first = (c.get("first_name") or (c.get("full_name") or "").split(" ")[0] or "bonjour").strip()
        rep_name = (c.get("assigned_to") or "L'équipe").strip()
        preview = SCORPION_SCRIPTS[stage].format(prenom=first, rep=rep_name)
        followup_queue.append({
            "contact_id": cid,
            "full_name": c.get("full_name") or c.get("email") or "Prospect",
            "phone": c.get("phone") or "",
            "email": c.get("email") or "",
            "assigned_to": c.get("assigned_to") or "",
            "age_days": age_days,
            "stage": stage,
            "stage_label": stage_label,
            "suggested_message": preview,
        })

    for v in vouchers:
        v["public_url"] = f"{base}/bon/{v['code']}" if base.startswith("http") else f"/bon/{v['code']}"

    return {
        "kpis": {
            "leads_week": int(leads_week),
            "leads_target": "80–120 / sem.",
            "relances_week": int(relances_week),
            "relances_target": "Protocole 1-3-7",
            "vouchers_checked": int(vouchers_checked),
            "vouchers_target": "20–35 / Samedi",
            "clients_week": int(clients_week),
            "clients_target": "5–12 inscrits/sem.",
            "rdv_week": int(rdv_week),
            "rdv_target": "3–5 RDV B2B/sem.",
        },
        "channels": channel_rows,
        "vouchers": vouchers,
        "followup_queue": followup_queue[:25],
    }


def send_scorpion_followup(
    contact_id: int,
    stage: str = "j1",
    channel: str = "whatsapp",
    workspace_id: int = 1,
    custom_message: str = "",
) -> Dict[str, Any]:
    st = stage if stage in SCORPION_SCRIPTS else "j1"
    ch = channel if channel in ("whatsapp", "email") else "whatsapp"
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM contacts WHERE id = ?", (int(contact_id),)).fetchone()
        if not row:
            return {"ok": False, "error": "Contact introuvable."}
        c = dict(row)

    first = (c.get("first_name") or (c.get("full_name") or "").split(" ")[0] or "").strip() or "Client"
    rep_name = (c.get("assigned_to") or "L'équipe").strip()
    msg = (custom_message or "").strip() or SCORPION_SCRIPTS[st].format(prenom=first, rep=rep_name)

    if ch == "whatsapp":
        phone = (c.get("phone") or "").strip()
        if not phone:
            return {"ok": False, "error": "Ce contact n'a pas de numéro WhatsApp."}
        res = wa_client.bridge_post("/send", {"phone": phone, "text": msg}, timeout=12.0, workspace_id=max(1, int(workspace_id or 1)))
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error") or "WhatsApp interne non connecté."}
    else:
        email_addr = (c.get("email") or "").strip()
        if not email_addr or "@" not in email_addr or email_addr.endswith(".local"):
            return {"ok": False, "error": "Ce contact n'a pas d'email réel valide."}
        subj_map = {
            "j1": "Votre Bon Privilège 15 000 FCFA + Bootcamp IA & Anglais (12 & 19 Déc.) — MSF GROUP",
            "j3": "Bootcamp IA & Anglais (Samedis 12 & 19 Déc.) : Boostez travail & études — MSF GROUP",
            "j7": "Dernier rappel (48h) : Votre Bon Privilège 15 000 FCFA — MSF GROUP",
        }
        er = campaigns.send_direct_email(
            to_email=email_addr,
            subject=subj_map[st],
            body=msg,
            to_name=c.get("full_name") or first,
            workspace_id=workspace_id,
            contact_id=int(contact_id),
        )
        if not er.get("ok"):
            return er

    now = _now()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, ?, ?, ?)",
            (int(contact_id), f"scorpion_{st}", f"🦂 Relance Scorpion {st.upper()} ({ch}) envoyée : {msg[:110]}", now),
        )
        conn.execute("UPDATE contacts SET last_contacted_at = ?, updated_at = ? WHERE id = ?", (now, now, int(contact_id)))
    return {"ok": True, "stage": st, "channel": ch, "contact_id": int(contact_id)}


def checkin_voucher_by_code(code: str, workspace_id: int = 1, send_bonus_data: bool = True) -> Dict[str, Any]:
    clean_code = re.sub(r"[^A-Z0-9_-]", "", (code or "").strip().upper())[:32]
    if not clean_code:
        return {"ok": False, "error": "Code bon privilège requis."}
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM privilege_vouchers WHERE UPPER(code) = ? AND COALESCE(workspace_id, 1) = ?",
            (clean_code, int(workspace_id or 1)),
        ).fetchone()
    if not row:
        return {"ok": False, "error": f"Bon « {clean_code} » introuvable."}
    return checkin_voucher(int(row["id"]), send_bonus_data=send_bonus_data)


def list_vouchers_for_print(
    workspace_id: int = 1,
    channel_tag: str = "",
    limit: int = 18,
    public_base_url: str = "",
) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ws = db.get_workspace(ws_id)
    base = (public_base_url or ws.get("public_base_url") or "").strip().rstrip("/")
    clauses = ["COALESCE(workspace_id, 1) = ?"]
    params: List[Any] = [ws_id]
    if channel_tag:
        clauses.append("UPPER(channel_tag) = ?")
        params.append(channel_tag.strip().upper())
    where = " AND ".join(clauses)
    with db.get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM privilege_vouchers WHERE {where} ORDER BY id DESC LIMIT ?",
            tuple(params + [max(1, min(60, int(limit or 18)))]),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        v = dict(r)
        rep = (v.get("rep_username") or "").strip()
        qs = f"?rep={_url_quote(rep, safe='')}" if rep else ""
        v["public_url"] = f"{base}/bon/{v['code']}{qs}" if base.startswith("http") else f"/bon/{v['code']}{qs}"
        out.append(v)
    return out


def send_scorpion_followup_batch(
    workspace_id: int = 1,
    channel: str = "whatsapp",
    max_count: int = 10,
) -> Dict[str, Any]:
    ch = channel if channel in ("whatsapp", "email") else "whatsapp"
    dash = get_scorpion_dashboard(workspace_id=workspace_id)
    queue = dash.get("followup_queue") or []
    cap = max(1, min(30, int(max_count or 10)))
    sent = 0
    failed = 0
    skipped = 0
    errors: List[str] = []
    for item in queue:
        if sent >= cap:
            break
        has_target = bool(item.get("phone")) if ch == "whatsapp" else bool(
            item.get("email") and "@" in item["email"] and not item["email"].endswith(".local")
        )
        if not has_target:
            skipped += 1
            continue
        res = send_scorpion_followup(
            contact_id=int(item["contact_id"]),
            stage=item["stage"],
            channel=ch,
            workspace_id=workspace_id,
        )
        if res.get("ok"):
            sent += 1
        else:
            failed += 1
            if res.get("error"):
                errors.append(res["error"])
    return {"ok": True, "sent": sent, "failed": failed, "skipped": skipped, "errors": errors[:5]}
