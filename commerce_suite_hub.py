"""MSF Commerce Suite — Offre Mini-Application de Gestion (Boutiques, Restaurants & Pressings)
& Outil Mobile de Recensement Terrain pour les Équipes Commerciales MSF GROUP.
"""

from __future__ import annotations

import json
import re
import secrets
import urllib.parse
from datetime import datetime
from typing import Any, Dict, List, Optional

import db
import quotes_hub
import wa_client

_SCHEMA_READY: set = set()

COMMERCE_VERTICALS: List[Dict[str, Any]] = [
    {
        "key": "boutique",
        "label": "Boutiques & Commerces",
        "short_label": "Boutique",
        "icon": "🛍️",
        "flyer_url": "/static/flyers/plaquette-commerce-boutique.jpg",
        "headline_light": "Votre Boutique",
        "headline_bold": "100 % Maîtrisée",
        "badge_top": "72H",
        "badge_sub": "Clé en main",
        "left_highlights": [
            {"icon": "🧾", "title": "CAISSE & STOCK AUTO", "desc": "Reçus WhatsApp, TMoney/Flooz et alertes rupture."},
            {"icon": "⭐", "title": "FIDÉLISATION CLIENTS", "desc": "Crédits, relances polies et promos WhatsApp."},
        ],
        "right_checks": [
            {"title": "PACK STARTER — 75 000 F", "desc": "Caisse, reçus WA, stock & rapport mensuel."},
            {"title": "PACK PRO ⭐ — 150 000 F", "desc": "Fidélisation WA, vitrine & rapports hebdo."},
            {"title": "MULTI-SITES — 250 000 F", "desc": "Plusieurs boutiques & dashboard PDG."},
        ],
        "tagline": "Pilotez vos ventes, stocks, crédits clients et bénéfices nets depuis votre téléphone.",
        "examples": "Prêt-à-porter, cosmétiques, téléphonie, quincaillerie, supérette, pharmacie / parapharmacie, librairie",
        "kpis_demo": [
            {"label": "Ventes du jour", "value": "184 500 F", "sub": "27 reçus WhatsApp envoyés"},
            {"label": "Alertes Stock", "value": "3 articles", "sub": "À réapprovisionner demain"},
            {"label": "Crédits Clients", "value": "42 000 F", "sub": "2 relances polies prêtes"},
            {"label": "Bénéfice Net (Mois)", "value": "+612 000 F", "sub": "Marge nette 29 %"},
        ],
        "modules": [
            {"icon": "🧾", "title": "Caisse Rapide & Reçus WhatsApp / PDF", "desc": "Encaissez en 3 secondes (Espèces, TMoney/Mixx, Flooz) avec reçu numérique numéroté envoyé sur le WhatsApp du client."},
            {"icon": "📦", "title": "Gestion de Stock Temps Réel & Alertes", "desc": "Sortie de stock automatique à chaque vente, alertes seuil critique avant rupture et suivi des dates de péremption."},
            {"icon": "📒", "title": "Carnet Digital des Crédits & Dettes", "desc": "Fini les cahiers perdus : suivez qui vous doit combien, vos dettes fournisseurs, et relancez poliment sur WhatsApp en 1 clic."},
            {"icon": "⭐", "title": "Fichier Clients & Fidélisation Auto", "desc": "Chaque acheteur est enregistré : points fidélité, remises VIP, messages d'anniversaire et diffusion des arrivages sur WhatsApp."},
            {"icon": "🛒", "title": "Catalogue Vitrine & Commande WhatsApp", "desc": "Un lien web propre à partager en statut WhatsApp / Instagram pour recevoir des commandes directes 24h/24."},
            {"icon": "🔐", "title": "Clôture de Caisse Anti-Écart", "desc": "Comptes par vendeur/caissier, historique horodaté des annulations/remises et rapport de fin de journée sans triche."},
            {"icon": "💰", "title": "Comptabilité Simplifiée & Marges", "desc": "Enregistrez vos dépenses (loyer, électricité, achats, salaires) et visualisez automatiquement votre vrai bénéfice net."},
            {"icon": "📊", "title": "Rapports Hebdo & Mensuels Automatiques", "desc": "Recevez chaque lundi matin et fin de mois la synthèse de vos ventes, produits stars et trésorerie sur WhatsApp & Email."},
        ],
        "field_script": (
            "Bonjour Patron(ne) ! Ici [Prénom] de MSF GROUP. On équipe les boutiques de Lomé d'une mini-application "
            "simple sur téléphone qui remplace le cahier : ventes rapides avec reçu WhatsApp, alertes de stock, "
            "suivi des crédits clients, fidélisation automatique et rapport de bénéfice chaque semaine même quand vous n'êtes pas là. "
            "Est-ce que je peux noter votre WhatsApp pour vous envoyer la démo gratuite ?"
        ),
    },
    {
        "key": "restaurant",
        "label": "Restaurants, Maquis & Fast-Foods",
        "short_label": "Restaurant",
        "icon": "🍽️",
        "flyer_url": "/static/flyers/plaquette-commerce-restaurant.jpg",
        "headline_light": "Votre Restaurant",
        "headline_bold": "Toujours Rentable",
        "badge_top": "24/7",
        "badge_sub": "Menu QR",
        "left_highlights": [
            {"icon": "🛎️", "title": "COMMANDES & MENU QR", "desc": "Salle, emporter, livraisons & suivi serveurs."},
            {"icon": "📣", "title": "STOCKS & FIDÉLISATION", "desc": "Alertes cuisine, menu du jour WhatsApp en 1 clic."},
        ],
        "right_checks": [
            {"title": "PACK STARTER — 75 000 F", "desc": "Caisse, reçus WA, stock & clôture."},
            {"title": "PACK PRO ⭐ — 150 000 F", "desc": "Menu QR, livraisons & rapports hebdo."},
            {"title": "MULTI-SITES — 250 000 F", "desc": "Chaînes restos & contrôle PDG."},
        ],
        "tagline": "Fluidifiez les commandes salle/cuisine/livraison, maîtrisez vos stocks et fidélisez vos habitués.",
        "examples": "Restaurants, maquis, fast-foods, cafés, pâtisseries, traiteurs, jus naturels & grills",
        "kpis_demo": [
            {"label": "Service du jour", "value": "342 000 F", "sub": "46 commandes · 14 livraisons"},
            {"label": "Plat Star du mois", "value": "Ayimolou VIP", "sub": "28 % du chiffre d'affaires"},
            {"label": "Menu du jour WA", "value": "318 clients", "sub": "Diffusé à 11h15 en 1 clic"},
            {"label": "Satisfaction QR", "value": "4,8 / 5 ★", "sub": "0 alerte non traitée"},
        ],
        "modules": [
            {"icon": "🛎️", "title": "Prise de Commande Salle / Emporter / Livraison", "desc": "Tickets clairs envoyés instantanément vers la cuisine avec suivi d'état : En préparation → Prêt → Servi."},
            {"icon": "📱", "title": "Menu Digital QR Code sur Table", "desc": "Vos clients scannent, découvrent vos plats avec photos et prix à jour, sans jamais réimprimer de cartes papier."},
            {"icon": "🥩", "title": "Stocks Cuisine & Contrôle Pertes", "desc": "Suivi des ingrédients clés (viandes, boissons, huiles, emballages), alertes rupture avant le rush et contrôle coulages."},
            {"icon": "💳", "title": "Caisse Multi-Modes & Contrôle Serveurs", "desc": "Encaissements séparés Cash, TMoney/Mixx et Flooz avec clôture par serveur et par service (midi / soir)."},
            {"icon": "📣", "title": "Diffusion du Menu du Jour sur WhatsApp", "desc": "Transformez chaque client de passage en habitué : envoyez votre menu du jour ou promo weekend à votre base en 1 clic."},
            {"icon": "🛵", "title": "Suivi Livraisons & Caisse Livreurs", "desc": "Affectation des courses par quartier, suivi des frais de livraison et réconciliation automatique des sommes encaissées."},
            {"icon": "⭐", "title": "Avis Clients QR & Alerte Gérant", "desc": "Note rapide sur table : les 4–5★ encouragent la recommandation, les 1–3★ alertent discrètement le gérant immédiatement."},
            {"icon": "📊", "title": "Rapports Hebdo & Mensuels Rentabilité", "desc": "Identifiez vos plats les plus rentables, vos heures de pointe et votre bénéfice net réel reçu automatiquement sur WhatsApp."},
        ],
        "field_script": (
            "Bonjour Chef / Gérant ! Ici [Prénom] de MSF GROUP. Nous proposons une mini-application sur-mesure pour restaurants et maquis : "
            "menu QR code, suivi rapide des commandes et livraisons, contrôle des stocks boissons/cuisine, diffusion du menu du jour "
            "sur WhatsApp à vos clients et rapport automatique chaque semaine sur votre téléphone. "
            "Puis-je vous montrer l'exemple en 1 minute ou vous l'envoyer sur WhatsApp ?"
        ),
    },
    {
        "key": "pressing",
        "label": "Lavages à Sec & Pressings",
        "short_label": "Pressing",
        "icon": "👔",
        "flyer_url": "/static/flyers/plaquette-commerce-pressing.jpg",
        "headline_light": "Votre Pressing",
        "headline_bold": "Zéro Litige & Pro",
        "badge_top": "AUTO",
        "badge_sub": "Linge Prêt",
        "left_highlights": [
            {"icon": "🎫", "title": "TICKET PHOTO & ATELIER", "desc": "Reçu WhatsApp, n° casier & zéro contestation."},
            {"icon": "🔔", "title": "ALERTE LINGE PRÊT", "desc": "Message WhatsApp auto, acomptes & VIP."},
        ],
        "right_checks": [
            {"title": "PACK STARTER — 75 000 F", "desc": "Tickets WA, avances/soldes & stock."},
            {"title": "PACK PRO ⭐ — 150 000 F", "desc": "Suivi atelier, alertes « Prêt » & hebdo."},
            {"title": "MULTI-SITES — 250 000 F", "desc": "Agences multiples & dashboard PDG."},
        ],
        "tagline": "Zéro vêtement perdu, zéro litige, des clients alertés automatiquement dès que leur linge est prêt.",
        "examples": "Pressings, lavages à sec, blanchisseries, repasseries, nettoyage de tapis/canapés",
        "kpis_demo": [
            {"label": "Tickets en atelier", "value": "58 lots", "sub": "14 prêts à retirer aujourd'hui"},
            {"label": "Alertes « Prêt ! »", "value": "14 envoyées", "sub": "Retrait 2× plus rapide"},
            {"label": "Restes à encaisser", "value": "91 500 F", "sub": "Soldés obligatoirement au retrait"},
            {"label": "Abonnés VIP", "value": "19 clients", "sub": "Revenu mensuel récurrent"},
        ],
        "modules": [
            {"icon": "🎫", "title": "Ticket de Dépôt Digital + Photo Anti-Litiges", "desc": "Reçu WhatsApp numéroté avec détail des pièces, état (tache, bouton manquant) et photo au dépôt pour zéro contestation."},
            {"icon": "🧺", "title": "Suivi d'Atelier & N° de Casier / Cintre", "desc": "Visualisez en un coup d'œil où est chaque vêtement : Reçu → Lavage → Repassage → Prêt → Livré (avec emplacement)."},
            {"icon": "🔔", "title": "Alerte WhatsApp Auto « Votre linge est prêt ! »", "desc": "Dès que vous cliquez sur « Prêt », le client reçoit son SMS/WhatsApp avec le montant restant et l'adresse, plus relances J+7/J+30."},
            {"icon": "📅", "title": "Abonnements Mensuels & Cartes Prépayées", "desc": "Créez des forfaits VIP mensuels (familles, cadres, hôtels, bureaux) avec décompte automatique des pièces restantes."},
            {"icon": "💵", "title": "Gestion Acomptes & Soldes au Retrait", "desc": "Suivez précisément ce qui a été payé en avance et ce qui reste dû (Espèces, TMoney/Mixx, Flooz) : aucune sortie non soldée."},
            {"icon": "🧴", "title": "Stock Consommables & Alertes Seuil Bas", "desc": "Anticipez les achats de lessive, détachants, cintres, housses plastique et gaz/électricité pour éviter les arrêts."},
            {"icon": "🚗", "title": "Collectes & Livraisons à Domicile", "desc": "Planifiez les ramassages et retours par quartier avec adresse, créneau horaire et suivi du livreur."},
            {"icon": "📊", "title": "Comptes & Rapports Hebdo / Mensuels", "desc": "CA encaissé vs en attente, charges mensuelles, rentabilité nette et taux d'occupation atelier reçus chaque semaine."},
        ],
        "field_script": (
            "Bonjour Directeur / Gérant ! Ici [Prénom] de MSF GROUP. Nous avons créé une mini-application pensée pour les pressings et lavages à sec : "
            "tickets digitaux WhatsApp avec photo anti-litiges, suivi lavage/repassage par casier, message automatique quand le linge est prêt, "
            "gestion des avances/soldes, abonnements VIP et rapport financier chaque semaine. "
            "Quel est votre WhatsApp pour que je vous envoie la fiche complète et une démo ?"
        ),
    },
]

VERTICAL_BY_KEY: Dict[str, Dict[str, Any]] = {v["key"]: v for v in COMMERCE_VERTICALS}

COMMERCE_PACKS: List[Dict[str, Any]] = [
    {
        "key": "starter",
        "catalog_slug": "pole3-miniapp-starter",
        "name": "Pack Starter — Essentiel",
        "badge": "Idéal pour démarrer",
        "setup_price": 75000.0,
        "setup_fmt": "75 000 FCFA",
        "monthly_price": 15000.0,
        "monthly_fmt": "15 000 FCFA / mois",
        "featured": False,
        "audience": "1 point de vente · 1 à 2 utilisateurs",
        "features": [
            "Mini-App brandée au nom & logo de votre structure",
            "Caisse rapide + Reçus numériques WhatsApp & PDF",
            "Gestion de stock + Alertes de rupture",
            "Base clients & suivi des crédits / avances",
            "Clôture de caisse journalière & Rapport mensuel",
            "Installation en 72h + Formation prise en main",
        ],
    },
    {
        "key": "pro",
        "catalog_slug": "pole3-miniapp-pro",
        "name": "Pack Pro — Croissance & Fidélisation",
        "badge": "⭐ Le Plus Choisi",
        "setup_price": 150000.0,
        "setup_fmt": "150 000 FCFA",
        "monthly_price": 25000.0,
        "monthly_fmt": "25 000 FCFA / mois",
        "featured": True,
        "audience": "Jusqu'à 5 utilisateurs · Équipe complète",
        "features": [
            "Tout le Pack Starter inclus",
            "Modules Métier complets (Vitrine / Menu QR / Atelier Pressing)",
            "Notifications WhatsApp auto (Linge prêt, Relances, Promos)",
            "Fidélisation VIP, points, campagnes & Avis QR gérant",
            "Comptabilité simplifiée (Dépenses, Marges & Bénéfice Net)",
            "Rapports Automatiques Hebdomadaires & Mensuels (WA + Email)",
            "Formation sur place de votre équipe + Support prioritaire 7j/7",
        ],
    },
    {
        "key": "multi",
        "catalog_slug": "pole3-miniapp-multi",
        "name": "Pack Multi-Sites & Sur-Mesure",
        "badge": "Chaînes & Groupes",
        "setup_price": 250000.0,
        "setup_fmt": "250 000 FCFA",
        "monthly_price": 45000.0,
        "monthly_fmt": "45 000 FCFA / mois",
        "featured": False,
        "audience": "Multi-boutiques / agences · Utilisateurs illimités",
        "features": [
            "Tout le Pack Pro inclus sur plusieurs points de vente",
            "Tableau de bord PDG consolidé multi-sites en temps réel",
            "Transferts de stocks entre boutiques & Gestion fournisseurs",
            "Suivi présence équipe, objectifs & calcul commissions/paie",
            "Fonctionnalités sur-mesure & intégrations API dédiées",
            "Accompagnement VIP & Audit trimestriel de rentabilité",
        ],
    },
]

PACK_BY_KEY: Dict[str, Dict[str, Any]] = {p["key"]: p for p in COMMERCE_PACKS}

PAIN_POINTS_OPTIONS: List[Dict[str, str]] = [
    {"key": "caisse_ecarts", "label": "Caisse & écarts / contrôle personnel"},
    {"key": "stocks_ruptures", "label": "Stocks & alertes de rupture"},
    {"key": "credits_avances", "label": "Crédits clients / avances / soldes"},
    {"key": "fidelisation_wa", "label": "Fidélisation & relances WhatsApp"},
    {"key": "rapports_hebdo", "label": "Rapports hebdo / mensuels à distance"},
    {"key": "menu_vitrine_atelier", "label": "Menu QR / Vitrine / Suivi Pressing « Prêt »"},
    {"key": "livraisons", "label": "Gestion des livraisons & coursiers"},
    {"key": "compta_benefice", "label": "Connaître le vrai bénéfice net"},
]

STATUS_LABELS: Dict[str, str] = {
    "recense": "Recensé",
    "demo_planifiee": "Démo planifiée",
    "devis_envoye": "Devis envoyé",
    "client_signe": "Client signé ✅",
    "perdu": "Sans suite",
}

LOME_DISTRICTS: List[str] = [
    "Avédji", "Agoè", "Adidogomé", "Tokoin", "Hédzranawoé", "Baguida",
    "Bè", "Centre-Ville / Assivito", "Kégué", "Nyékonakpoè", "Djagblé",
    "Légbassito", "Sagbado", "Kodjoviakopé", "Djidjolé", "Totsi", "Kassena",
]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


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
            CREATE TABLE IF NOT EXISTS field_commerce_census (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                census_code TEXT UNIQUE NOT NULL,
                business_type TEXT NOT NULL,
                business_name TEXT NOT NULL,
                district TEXT DEFAULT '',
                city TEXT DEFAULT 'Lomé',
                owner_name TEXT DEFAULT '',
                owner_phone TEXT DEFAULT '',
                owner_email TEXT DEFAULT '',
                staff_count INTEGER DEFAULT 2,
                current_tool TEXT DEFAULT 'Cahier papier',
                pain_points_json TEXT DEFAULT '[]',
                interest_level TEXT DEFAULT 'tiede',
                recommended_pack TEXT DEFAULT 'pro',
                demo_date TEXT DEFAULT '',
                status TEXT DEFAULT 'recense',
                notes TEXT DEFAULT '',
                priority_score INTEGER DEFAULT 60,
                rep_username TEXT DEFAULT '',
                contact_id INTEGER,
                quote_id INTEGER,
                source TEXT DEFAULT 'field_census',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cs_census_ws ON field_commerce_census(workspace_id, business_type, status)"
        )
    _SCHEMA_READY.add(db.DB_PATH)


def get_offer_catalog_payload() -> Dict[str, Any]:
    return {
        "verticals": COMMERCE_VERTICALS,
        "packs": COMMERCE_PACKS,
        "pain_points": PAIN_POINTS_OPTIONS,
        "districts": LOME_DISTRICTS,
        "statuses": STATUS_LABELS,
    }


def _vertical_meta(btype: str) -> Dict[str, Any]:
    bt = (btype or "boutique").strip().lower()
    if bt in VERTICAL_BY_KEY:
        return VERTICAL_BY_KEY[bt]
    return {
        "key": "autre",
        "label": "Autre Commerce / Service",
        "short_label": "Autre",
        "icon": "🏪",
        "tagline": "Mini-application de gestion sur-mesure adaptée à votre activité.",
        "field_script": COMMERCE_VERTICALS[0]["field_script"],
    }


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


def _compute_priority_and_pack(
    interest_level: str,
    pain_points: List[str],
    staff_count: int,
    demo_date: str,
    requested_pack: str = "",
) -> tuple[int, str]:
    il = (interest_level or "tiede").strip().lower()
    base = 82 if il == "chaud" else (62 if il == "tiede" else 42)
    score = base + min(12, len(pain_points) * 3) + (6 if demo_date else 0) + (4 if staff_count >= 5 else 0)
    score = max(35, min(98, score))

    rp = (requested_pack or "").strip().lower()
    if rp in PACK_BY_KEY:
        pack_key = rp
    elif staff_count >= 8:
        pack_key = "multi"
    elif len(pain_points) >= 2 or staff_count >= 3 or il == "chaud":
        pack_key = "pro"
    else:
        pack_key = "starter"
    return score, pack_key


def _build_census_wa_payload(entry: Dict[str, Any], public_base_url: str = "") -> Dict[str, str]:
    base = _clean_base_url(public_base_url) or "https://web-production-c827d2f7.up.railway.app"
    rep = (entry.get("rep_username") or "").strip()
    btype = entry.get("business_type") or "boutique"
    params = {"type": btype if btype in VERTICAL_BY_KEY else "boutique"}
    if rep:
        params["rep"] = rep
    offer_url = f"{base}/offre-gestion-commerce?{urllib.parse.urlencode(params)}"
    vmeta = _vertical_meta(btype)
    pack = PACK_BY_KEY.get(entry.get("recommended_pack") or "pro", COMMERCE_PACKS[1])
    ws_id_e = max(1, int(entry.get("workspace_id") or 1))
    ws_name_e = (db.get_workspace(ws_id_e).get("name") or ("MSF GROUP" if ws_id_e == 1 else "Notre équipe")).strip()
    suite_label = "MSF Commerce Suite" if ws_id_e == 1 else f"{ws_name_e} — Suite de Gestion"
    greet = f"Bonjour {entry['owner_name']}" if entry.get("owner_name") else f"Bonjour la Direction de {entry['business_name']}"
    msg = (
        f"{greet} 👋,\n\n"
        f"Suite à notre échange pour *{entry['business_name']}* ({vmeta['short_label']}), "
        f"voici la présentation complète de notre *Mini-Application de Gestion Clé en Main {suite_label}* :\n"
        f"• Caisse rapide + reçus WhatsApp\n"
        f"• Gestion de stock & alertes rupture\n"
        f"• Fidélisation clients & relances WhatsApp\n"
        f"• Comptes simplifiés & rapports hebdo/mensuels automatiques\n\n"
        f"👉 Formule recommandée : *{pack['name']}* ({pack['setup_fmt']} mise en place)\n"
        f"📄 Découvrir l'offre & demander votre démo gratuite :\n{offer_url}\n\n"
        f"— Équipe {ws_name_e}"
    )
    digits = wa_client.normalize_digits(entry.get("owner_phone") or "")
    wa_url = f"https://wa.me/{digits}?text={urllib.parse.quote(msg)}" if digits else f"https://wa.me/?text={urllib.parse.quote(msg)}"
    return {"offer_url": offer_url, "wa_message": msg, "wa_share_url": wa_url}


def _hydrate_entry(row: Any, public_base_url: str = "") -> Dict[str, Any]:
    d = dict(row)
    try:
        d["pain_points"] = json.loads(d.get("pain_points_json") or "[]")
    except Exception:
        d["pain_points"] = []
    vmeta = _vertical_meta(d.get("business_type") or "boutique")
    d["business_type_label"] = vmeta["label"]
    d["business_type_short"] = vmeta["short_label"]
    d["business_icon"] = vmeta["icon"]
    pack = PACK_BY_KEY.get(d.get("recommended_pack") or "pro", COMMERCE_PACKS[1])
    d["pack_name"] = pack["name"]
    d["pack_setup_price"] = pack["setup_price"]
    d["pack_setup_fmt"] = pack["setup_fmt"]
    d["status_label"] = STATUS_LABELS.get(d.get("status") or "recense", d.get("status") or "Recensé")
    base = _clean_base_url(public_base_url)
    d["quote_url"] = (f"{base}/quote/{d['quote_id']}" if base else f"/quote/{d['quote_id']}") if d.get("quote_id") else ""
    d.update(_build_census_wa_payload(d, public_base_url=public_base_url))
    return d


def submit_census_entry(workspace_id: int, payload: Dict[str, Any], public_base_url: str = "") -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    business_name = (payload.get("business_name") or "").strip()[:140]
    if not business_name:
        return {"ok": False, "error": "Le nom de l'établissement (boutique, restaurant, pressing) est requis."}

    owner_phone_raw = (payload.get("owner_phone") or "").strip()
    owner_email = (payload.get("owner_email") or "").strip().lower()[:140]
    owner_phone = wa_client.format_plus_phone(owner_phone_raw) if owner_phone_raw else ""
    if not owner_phone and not owner_email:
        return {"ok": False, "error": "Indiquez au moins le numéro WhatsApp du gérant ou son email."}

    btype = (payload.get("business_type") or "boutique").strip().lower()
    if btype not in ("boutique", "restaurant", "pressing", "autre"):
        btype = "autre"
    vmeta = _vertical_meta(btype)

    district = (payload.get("district") or "").strip()[:80]
    city = (payload.get("city") or "Lomé").strip()[:60] or "Lomé"
    owner_name = (payload.get("owner_name") or "").strip()[:120]
    current_tool = (payload.get("current_tool") or "Cahier papier").strip()[:80]
    try:
        staff_count = max(1, min(500, int(payload.get("staff_count") or 2)))
    except Exception:
        staff_count = 2

    raw_pains = payload.get("pain_points") or []
    if isinstance(raw_pains, str):
        raw_pains = [x.strip() for x in raw_pains.split(",") if x.strip()]
    pain_points = [str(p).strip()[:80] for p in raw_pains if str(p).strip()][:12]

    interest_level = (payload.get("interest_level") or "tiede").strip().lower()
    if interest_level not in ("chaud", "tiede", "froid"):
        interest_level = "tiede"
    demo_date = (payload.get("demo_date") or "").strip()[:32]
    notes = (payload.get("notes") or "").strip()[:800]
    rep_username = (payload.get("rep") or payload.get("rep_username") or "").strip()[:60]
    source = (payload.get("source") or "field_census").strip()[:40]
    if source not in ("field_census", "offer_page"):
        source = "field_census"

    priority_score, recommended_pack = _compute_priority_and_pack(
        interest_level=interest_level,
        pain_points=pain_points,
        staff_count=staff_count,
        demo_date=demo_date,
        requested_pack=(payload.get("recommended_pack") or "").strip(),
    )
    status = "demo_planifiee" if demo_date else "recense"
    census_code = f"CS-{datetime.now().strftime('%y%m%d')}-{secrets.token_hex(2).upper()}"
    now = _now()

    with db.get_conn() as conn:
        cid = None
        if owner_email and re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", owner_email):
            r = conn.execute(
                "SELECT id FROM contacts WHERE LOWER(email) = ? AND COALESCE(workspace_id, 1) = ?",
                (owner_email, ws_id),
            ).fetchone()
            if r:
                cid = int(r["id"])
        if cid is None and owner_phone:
            cid = wa_client.find_contact_id_by_phone(conn, owner_phone, workspace_id=ws_id)

        new_tags = [
            "Mini-App Commerce",
            "Recensement Terrain" if source == "field_census" else "Demande Démo Mini-App",
            f"Métier: {vmeta['short_label']}",
            f"Intérêt: {interest_level.capitalize()}",
        ]
        if district:
            new_tags.append(f"Quartier: {district}")

        if cid is not None:
            cur = conn.execute("SELECT tags, lead_score, assigned_to FROM contacts WHERE id = ?", (cid,)).fetchone()
            merged = _merge_tags(cur["tags"] if cur else "", new_tags)
            next_score = max(int(cur["lead_score"] or 0) if cur else 0, priority_score)
            conn.execute(
                """
                UPDATE contacts
                SET company = COALESCE(NULLIF(TRIM(company), ''), ?),
                    phone = COALESCE(NULLIF(TRIM(phone), ''), ?),
                    industry = COALESCE(NULLIF(TRIM(industry), ''), ?),
                    tags = ?,
                    lead_score = ?,
                    assigned_to = CASE WHEN COALESCE(TRIM(assigned_to), '') = '' THEN ? ELSE assigned_to END,
                    updated_at = ?
                WHERE id = ?
                """,
                (business_name, owner_phone, vmeta["label"], merged, next_score, rep_username, now, cid),
            )
        else:
            synth_email = (
                owner_email
                if (owner_email and re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", owner_email))
                else f"census.{secrets.token_hex(4)}@commerce.local"
            )
            display_name = owner_name or f"Gérant {business_name}"
            parts = display_name.split(None, 1)
            fn = parts[0] if parts else display_name
            ln = parts[1] if len(parts) > 1 else ""
            c_cur = conn.execute(
                """
                INSERT INTO contacts (
                    email, first_name, last_name, full_name, phone, company, role,
                    tags, source_type, source_detail, status, email_type, lead_score,
                    country, industry, assigned_to, notes, workspace_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'Gérant / Propriétaire', ?, 'field_census', ?, ?, ?, ?, 'Togo', ?, ?, ?, ?, ?, ?)
                """,
                (
                    synth_email, fn, ln, display_name, owner_phone, business_name,
                    ", ".join(new_tags),
                    f"Recensement Terrain {vmeta['short_label']}" + (f" ({district})" if district else ""),
                    "qualified" if interest_level == "chaud" else "new",
                    "pro" if owner_email else "whatsapp",
                    priority_score,
                    vmeta["label"],
                    rep_username,
                    notes,
                    ws_id, now, now,
                ),
            )
            cid = int(c_cur.lastrowid)

        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
            (
                cid,
                f"📍 Recensement Mini-App ({census_code}) — {vmeta['short_label']} · {business_name}"
                + (f" ({district}, {city})" if district else f" ({city})")
                + f" · Intérêt: {interest_level.upper()} · Pack: {recommended_pack.upper()}."
                + (f" Démo: {demo_date}." if demo_date else ""),
                now,
            ),
        )

        cur_e = conn.execute(
            """
            INSERT INTO field_commerce_census (
                workspace_id, census_code, business_type, business_name, district, city,
                owner_name, owner_phone, owner_email, staff_count, current_tool,
                pain_points_json, interest_level, recommended_pack, demo_date,
                status, notes, priority_score, rep_username, contact_id, quote_id,
                source, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
            """,
            (
                ws_id, census_code, btype, business_name, district, city,
                owner_name, owner_phone, owner_email, staff_count, current_tool,
                json.dumps(pain_points, ensure_ascii=False), interest_level,
                recommended_pack, demo_date, status, notes, priority_score,
                rep_username, cid, source, now, now,
            ),
        )
        eid = int(cur_e.lastrowid)
        row = conn.execute("SELECT * FROM field_commerce_census WHERE id = ?", (eid,)).fetchone()

    entry = _hydrate_entry(row, public_base_url=public_base_url)
    return {
        "ok": True,
        "id": eid,
        "entry": entry,
        "offer_url": entry["offer_url"],
        "wa_share_url": entry["wa_share_url"],
    }


def list_census_entries(
    workspace_id: int = 1,
    business_type: str = "",
    interest_level: str = "",
    status: str = "",
    q: str = "",
    rep: str = "",
    limit: int = 150,
    public_base_url: str = "",
) -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    where = ["COALESCE(workspace_id, 1) = ?"]
    params: List[Any] = [ws_id]
    if business_type:
        where.append("business_type = ?")
        params.append(business_type.strip().lower())
    if interest_level:
        where.append("interest_level = ?")
        params.append(interest_level.strip().lower())
    if status:
        where.append("status = ?")
        params.append(status.strip().lower())
    if rep:
        where.append("LOWER(TRIM(rep_username)) = LOWER(?)")
        params.append(rep.strip())
    if q:
        like = f"%{q.strip()}%"
        where.append("(business_name LIKE ? OR district LIKE ? OR owner_name LIKE ? OR owner_phone LIKE ? OR census_code LIKE ?)")
        params.extend([like, like, like, like, like])

    with db.get_conn() as conn:
        all_rows = conn.execute(
            "SELECT * FROM field_commerce_census WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
            (ws_id,),
        ).fetchall()
        rows = conn.execute(
            f"SELECT * FROM field_commerce_census WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
            [*params, max(1, min(int(limit or 150), 500))],
        ).fetchall()

    items = [_hydrate_entry(r, public_base_url=public_base_url) for r in rows]

    # Global summary across workspace
    total = len(all_rows)
    boutiques = sum(1 for r in all_rows if r["business_type"] == "boutique")
    restaurants = sum(1 for r in all_rows if r["business_type"] == "restaurant")
    pressings = sum(1 for r in all_rows if r["business_type"] == "pressing")
    hot_count = sum(1 for r in all_rows if r["interest_level"] == "chaud")
    demos_count = sum(1 for r in all_rows if r["status"] in ("demo_planifiee", "devis_envoye"))
    signed_count = sum(1 for r in all_rows if r["status"] == "client_signe")
    pipeline_fcfa = 0.0
    by_rep: Dict[str, int] = {}
    for r in all_rows:
        if r["status"] != "perdu":
            pk = PACK_BY_KEY.get(r["recommended_pack"] or "pro", COMMERCE_PACKS[1])
            pipeline_fcfa += float(pk["setup_price"])
        rn = (r["rep_username"] or "Non attribué").strip() or "Non attribué"
        by_rep[rn] = by_rep.get(rn, 0) + 1

    return {
        "items": items,
        "summary": {
            "total": total,
            "boutiques": boutiques,
            "restaurants": restaurants,
            "pressings": pressings,
            "hot_count": hot_count,
            "demos_count": demos_count,
            "signed_count": signed_count,
            "pipeline_fcfa": pipeline_fcfa,
            "pipeline_fmt": _fmt_fcfa(pipeline_fcfa),
            "by_rep": [{"rep": k, "count": v} for k, v in sorted(by_rep.items(), key=lambda x: -x[1])],
        },
    }


def update_census_entry(workspace_id: int, entry_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    sets: List[str] = []
    params: List[Any] = []
    for fld in ("status", "interest_level", "recommended_pack", "demo_date", "notes", "district", "owner_name"):
        if fld in payload:
            val = str(payload.get(fld) or "").strip()
            if fld == "status" and val not in STATUS_LABELS:
                continue
            if fld == "interest_level" and val not in ("chaud", "tiede", "froid"):
                continue
            if fld == "recommended_pack" and val not in PACK_BY_KEY:
                continue
            sets.append(f"{fld} = ?")
            params.append(val[:600])
    if not sets:
        return {"ok": False, "error": "Aucune modification valide."}
    sets.append("updated_at = ?")
    params.append(_now())
    params.extend([int(entry_id), ws_id])
    with db.get_conn() as conn:
        cur = conn.execute(
            f"UPDATE field_commerce_census SET {', '.join(sets)} WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            params,
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": "Fiche introuvable."}
        row = conn.execute("SELECT * FROM field_commerce_census WHERE id = ?", (int(entry_id),)).fetchone()
    return {"ok": True, "entry": _hydrate_entry(row)}


def create_quote_from_census(workspace_id: int, entry_id: int, public_base_url: str = "") -> Dict[str, Any]:
    ensure_schema()
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM field_commerce_census WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(entry_id), ws_id),
        ).fetchone()
    if not row:
        return {"ok": False, "error": "Fiche de recensement introuvable."}

    entry = _hydrate_entry(row, public_base_url=public_base_url)
    pack = PACK_BY_KEY.get(entry.get("recommended_pack") or "pro", COMMERCE_PACKS[1])
    vmeta = _vertical_meta(entry.get("business_type") or "boutique")

    items = [
        {
            "label": f"Mise en place Mini-App MSF Commerce Suite — {pack['name']} ({vmeta['short_label']})",
            "qty": 1,
            "unit_price": float(pack["setup_price"]),
        },
        {
            "label": "1er mois hébergement cloud sécurisé, support WhatsApp & rapports automatiques",
            "qty": 1,
            "unit_price": float(pack["monthly_price"]),
        },
    ]
    res = quotes_hub.create_quote(
        {
            "workspace_id": ws_id,
            "doc_type": "proforma",
            "contact_id": entry.get("contact_id"),
            "client_name": entry.get("owner_name") or f"Direction {entry['business_name']}",
            "client_company": entry["business_name"],
            "client_phone": entry.get("owner_phone") or "",
            "client_email": entry.get("owner_email") or "",
            "title": f"Mini-App Gestion {vmeta['short_label']} — {entry['business_name']} ({pack['name']})",
            "items": items,
            "notes": (
                f"Offre MSF Commerce Suite ({pack['name']}) pour {entry['business_name']} ({entry.get('district') or entry.get('city')}). "
                f"Inclut : " + " | ".join(pack["features"][:5])
                + f". Présentation complète : {entry['offer_url']}"
            ),
        }
    )
    if not res.get("ok"):
        return res

    qid = int(res["id"])
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE field_commerce_census SET quote_id = ?, status = 'devis_envoye', updated_at = ? WHERE id = ?",
            (qid, _now(), int(entry_id)),
        )
    base = _clean_base_url(public_base_url)
    q_url = f"{base}/quote/{qid}" if base else f"/quote/{qid}"
    return {
        "ok": True,
        "quote": {
            "id": qid,
            "quote_num": res["quote_num"],
            "total_amount": res["total_amount"],
        },
        "quote_url": q_url,
    }
