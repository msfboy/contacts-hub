"""GoAfricaOnline Pan-African Premium B2B Directory Extractor, Enricher & CRM Sync Hub."""

from __future__ import annotations

import concurrent.futures
import hashlib
import html as html_lib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import db
import prospecting
import wa_client

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SEED_JSON_PATH = os.path.join(BASE_DIR, "static", "data", "goafrica_togo_directory.json")
GOAFRICA_ORIGIN = "https://www.goafricaonline.com"
GOAFRICA_BASE_URL = f"{GOAFRICA_ORIGIN}/tg/annuaire"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)

GOAFRICA_COUNTRIES: List[Dict[str, Any]] = [
    {"code": "tg", "label": "Togo", "flag": "🇹🇬", "dial": "228", "capital": "Lomé", "mobile_prefixes": ("9", "7"), "cities": ("Lomé", "Kara", "Sokodé", "Atakpamé", "Kpalimé", "Dapaong", "Tsévié", "Aného")},
    {"code": "bj", "label": "Bénin", "flag": "🇧🇯", "dial": "229", "capital": "Cotonou", "mobile_prefixes": ("01", "9", "6", "5", "4"), "cities": ("Cotonou", "Porto-Novo", "Parakou", "Abomey-Calavi", "Bohicon", "Ouidah")},
    {"code": "ci", "label": "Côte d'Ivoire", "flag": "🇨🇮", "dial": "225", "capital": "Abidjan", "mobile_prefixes": ("07", "05", "01"), "cities": ("Abidjan", "Yamoussoukro", "Bouaké", "San-Pédro", "Korhogo", "Daloa")},
    {"code": "sn", "label": "Sénégal", "flag": "🇸🇳", "dial": "221", "capital": "Dakar", "mobile_prefixes": ("7",), "cities": ("Dakar", "Thiès", "Saint-Louis", "Touba", "Kaolack", "Ziguinchor", "Mbour")},
    {"code": "cm", "label": "Cameroun", "flag": "🇨🇲", "dial": "237", "capital": "Douala", "mobile_prefixes": ("6",), "cities": ("Douala", "Yaoundé", "Bafoussam", "Garoua", "Bamenda", "Limbe", "Kribi")},
    {"code": "bf", "label": "Burkina Faso", "flag": "🇧🇫", "dial": "226", "capital": "Ouagadougou", "mobile_prefixes": ("7", "6", "5", "0"), "cities": ("Ouagadougou", "Bobo-Dioulasso", "Koudougou", "Banfora", "Ouahigouya")},
    {"code": "ga", "label": "Gabon", "flag": "🇬🇦", "dial": "241", "capital": "Libreville", "mobile_prefixes": ("06", "07", "6", "7"), "cities": ("Libreville", "Port-Gentil", "Franceville", "Oyem", "Moanda")},
    {"code": "ml", "label": "Mali", "flag": "🇲🇱", "dial": "223", "capital": "Bamako", "mobile_prefixes": ("6", "7", "8", "9"), "cities": ("Bamako", "Sikasso", "Mopti", "Ségou", "Kayes")},
    {"code": "gh", "label": "Ghana", "flag": "🇬🇭", "dial": "233", "capital": "Accra", "mobile_prefixes": ("2", "5"), "cities": ("Accra", "Kumasi", "Tamale", "Takoradi", "Tema")},
    {"code": "ne", "label": "Niger", "flag": "🇳🇪", "dial": "227", "capital": "Niamey", "mobile_prefixes": ("9", "8", "7"), "cities": ("Niamey", "Zinder", "Maradi", "Agadez", "Tahoua")},
    {"code": "gn", "label": "Guinée", "flag": "🇬🇳", "dial": "224", "capital": "Conakry", "mobile_prefixes": ("6",), "cities": ("Conakry", "Kankan", "Labé", "Kindia", "Nzérékoré")},
    {"code": "ma", "label": "Maroc", "flag": "🇲🇦", "dial": "212", "capital": "Casablanca", "mobile_prefixes": ("6", "7"), "cities": ("Casablanca", "Rabat", "Marrakech", "Tanger", "Fès", "Agadir")},
]

COUNTRY_BY_CODE: Dict[str, Dict[str, Any]] = {c["code"]: c for c in GOAFRICA_COUNTRIES}

GOAFRICA_SECTORS: List[Dict[str, Any]] = [
    {"slug": "entreprises-finances", "label": "Finances", "group": "Services B2B", "priority": 1},
    {"slug": "assurances", "label": "Assurances", "group": "Services B2B", "priority": 1},
    {"slug": "sante", "label": "Santé", "group": "Services & Public", "priority": 1},
    {"slug": "formations-education", "label": "Formations, éducation", "group": "Éducation", "priority": 1},
    {"slug": "informatique-internet", "label": "Informatique, internet", "group": "Tech & Digital", "priority": 1},
    {"slug": "telecommunications", "label": "Télécommunications", "group": "Tech & Digital", "priority": 1},
    {"slug": "communication-publicite", "label": "Communication, publicité", "group": "Marketing", "priority": 1},
    {"slug": "comptabilite-juridique-conseil", "label": "Comptabilité, juridique et conseil", "group": "Services B2B", "priority": 1},
    {"slug": "tourisme-et-loisirs", "label": "Tourisme et loisirs", "group": "Hospitalité", "priority": 1},
    {"slug": "transports", "label": "Transports", "group": "Logistique", "priority": 1},
    {"slug": "professionnels-immobilier", "label": "Immobilier", "group": "Construction", "priority": 1},
    {"slug": "entreprises-batiment-construction", "label": "Bâtiment et construction", "group": "Construction", "priority": 1},
    {"slug": "commerces", "label": "Commerces", "group": "Distribution", "priority": 1},
    {"slug": "industries", "label": "Industries", "group": "Industrie", "priority": 1},
    {"slug": "secteur-energie", "label": "Énergie", "group": "Industrie", "priority": 1},
    {"slug": "entreprises-agroalimentaires", "label": "Agroalimentaire", "group": "Industrie", "priority": 1},
    {"slug": "societes-securite", "label": "Sécurité", "group": "Services B2B", "priority": 2},
    {"slug": "societes-services", "label": "Services", "group": "Services B2B", "priority": 2},
    {"slug": "commerce-import-export", "label": "Import et export", "group": "Distribution", "priority": 2},
    {"slug": "administrations", "label": "Administrations", "group": "Services & Public", "priority": 2},
    {"slug": "associations-professionnelles", "label": "Associations professionnelles", "group": "Services & Public", "priority": 2},
    {"slug": "automobile-moto", "label": "Automobile / Moto", "group": "Distribution", "priority": 2},
    {"slug": "alimentation", "label": "Alimentation", "group": "Distribution", "priority": 2},
    {"slug": "emploi", "label": "Emploi", "group": "Services B2B", "priority": 2},
    {"slug": "bien-etre", "label": "Bien être", "group": "Services & Public", "priority": 2},
    {"slug": "maison-decoration", "label": "Maison et décoration", "group": "Distribution", "priority": 2},
    {"slug": "mode-vetements-textiles", "label": "Mode, vêtements et textiles", "group": "Distribution", "priority": 2},
    {"slug": "produits-hygiene", "label": "Hygiène", "group": "Distribution", "priority": 2},
    {"slug": "artisans", "label": "Artisans", "group": "Industrie", "priority": 3},
    {"slug": "sport", "label": "Sport", "group": "Hospitalité", "priority": 3},
    {"slug": "animaux", "label": "Animaux", "group": "Services & Public", "priority": 3},
    {"slug": "urgence", "label": "Urgence", "group": "Services & Public", "priority": 3},
]

SECTOR_BY_SLUG: Dict[str, Dict[str, Any]] = {s["slug"]: s for s in GOAFRICA_SECTORS}
_NOISE_EMAIL_TOKENS = (
    "sentry", "wixpress", "wordpress", "example.com", "domain.com", "email.com",
    "test.com", "yourdomain", "noreply", "no-reply", "donotreply", "cloudflare",
    "google.com", "facebook.com", "twitter.com", "schema.org", "w3.org", "github.com",
    "jquery", "bootstrap", "fontawesome", "placeholder", "privacy@", "abuse@",
    ".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".css", ".js",
)
_GENERIC_MAIL_DOMAINS = (
    "gmail.com", "yahoo.fr", "yahoo.com", "hotmail.com", "hotmail.fr",
    "outlook.com", "outlook.fr", "live.fr", "live.com", "icloud.com",
    "orange.fr", "laposte.net", "ymail.com", "togocel.tg", "moov.tg",
)
_SCHEMA_READY: set = set()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _clean_text(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    return html_lib.unescape(re.sub(r"\s+", " ", txt)).strip()


def _country_meta(country_code: str) -> Dict[str, Any]:
    cc = (country_code or "tg").strip().lower()
    return COUNTRY_BY_CODE.get(cc, COUNTRY_BY_CODE["tg"])


def _norm_company_name(name: str) -> str:
    s = (name or "").lower()
    s = re.sub(r"\b(sarl|sa|sas|ets|ste|societe|société|group|groupe|togo|benin|bénin|ci)\b", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)[:42]


def _make_company_key(company_name: str, sector_slug: str, profile_url: str = "", workspace_id: int = 1, country_code: str = "tg") -> str:
    cc = _country_meta(country_code)["code"]
    seed = (profile_url or "").strip().lower()
    if seed:
        m = re.search(r"/([a-z]{2})/(\d+)-", seed)
        if m:
            return f"ws{int(workspace_id or 1)}:gao:{m.group(1)}:{m.group(2)}"
    norm = _norm_company_name(company_name) or "co"
    digest = hashlib.sha1(f"{workspace_id}:{cc}:{sector_slug}:{norm}".encode("utf-8")).hexdigest()[:12]
    return f"ws{int(workspace_id or 1)}:{cc}:{norm[:20]}:{digest}"


def _detect_city(address: str, profile_url: str = "", country_code: str = "tg") -> str:
    cm = _country_meta(country_code)
    blob = f"{address or ''} {profile_url or ''}".lower()
    for city_name in cm["cities"]:
        cn_low = city_name.lower()
        cn_ascii = cn_low.replace("é", "e").replace("è", "e").replace("ô", "o").replace("ê", "e")
        if cn_low in blob or cn_ascii in blob:
            return city_name
    return cm["capital"]


def _format_country_phone(raw_phone: str, country_code: str = "tg") -> str:
    s = (raw_phone or "").strip()
    if not s:
        return ""
    cm = _country_meta(country_code)
    digits = re.sub(r"\D+", "", s)
    if not digits or len(digits) < 7:
        return ""
    if s.startswith("+") and len(digits) >= 10:
        return f"+{digits}"
    if digits.startswith("00") and len(digits) >= 12:
        return f"+{digits[2:]}"
    dial = cm["dial"]
    if digits.startswith(dial) and len(digits) >= len(dial) + 7:
        return f"+{digits}"
    if len(digits) in (8, 9, 10):
        return f"+{dial}{digits}"
    return wa_client.format_plus_phone(s)


def _is_country_mobile(phone: str, country_code: str = "tg") -> bool:
    cm = _country_meta(country_code)
    digits = re.sub(r"\D+", "", phone or "")
    dial = cm["dial"]
    local = digits[len(dial):] if digits.startswith(dial) and len(digits) > len(dial) + 6 else digits
    return any(local.startswith(p) for p in cm["mobile_prefixes"]) and len(local) >= 8


def _split_phones(raw_tels: List[str], country_code: str = "tg") -> Tuple[str, str]:
    clean_list: List[str] = []
    seen = set()
    for t in raw_tels:
        norm = _format_country_phone(t, country_code=country_code)
        if not norm:
            continue
        digits = re.sub(r"\D+", "", norm)
        if len(digits) < 8 or digits in seen:
            continue
        seen.add(digits)
        clean_list.append(norm)
    mobile = next((p for p in clean_list if _is_country_mobile(p, country_code=country_code)), "")
    primary = clean_list[0] if clean_list else ""
    return primary, mobile


def _extract_host(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    try:
        host = urllib.parse.urlparse(u).netloc.lower().split(":")[0].lstrip("www.")
        return host
    except Exception:
        return ""


def _pick_best_corporate_email(emails: List[str], website: str = "", company_name: str = "") -> str:
    """Strictly pick the cleanest corporate email belonging to the company, rejecting agency/noise emails."""
    clean_cands: List[str] = []
    for raw in emails or []:
        em = (raw or "").strip().lower().strip(".,;:")
        if not re.match(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,12}$", em):
            continue
        if any(tok in em for tok in _NOISE_EMAIL_TOKENS):
            continue
        if em not in clean_cands:
            clean_cands.append(em)
    if not clean_cands:
        return ""

    host = _extract_host(website)
    host_core = host.split(".")[0] if host else ""
    if host_core in ("www", "tg", "bj", "ci", "sn", "cm", "bf", "ga", "ml") and host.count(".") >= 2:
        host_core = host.split(".")[1]

    # 1. Exact/subdomain match with official website domain (GOLD STANDARD)
    if host and "." in host:
        for em in clean_cands:
            edom = em.split("@", 1)[1]
            if edom == host or edom.endswith("." + host) or (host_core and len(host_core) >= 4 and host_core in edom):
                return em

    # 2. Domain shares a meaningful token with company name
    comp_tokens = [w for w in re.findall(r"[a-z0-9]{4,}", (company_name or "").lower()) if w not in ("sarl", "togo", "benin", "groupe", "group", "societe", "cabinet", "agence", "centre", "entreprise", "services", "international", "afrique", "africa")]
    for em in clean_cands:
        local, edom = em.split("@", 1)
        if any(tok in edom for tok in comp_tokens):
            return em
        if edom in _GENERIC_MAIL_DOMAINS and any(tok in local for tok in comp_tokens):
            return em

    # 3. If no website domain mismatch (website empty), allow first clean non-noise email
    if not host:
        return clean_cands[0]

    # Website exists, email domain is unrelated -> likely web-agency footer credit (reject!)
    return ""


def compute_quality_score(entry: Dict[str, Any]) -> int:
    em = (entry.get("email") or "").strip().lower()
    has_real_email = bool(em and "@" in em and not em.endswith(".local"))
    score = 0
    if has_real_email:
        edom = em.split("@", 1)[1]
        score += 30 if edom in _GENERIC_MAIL_DOMAINS else 35
    if (entry.get("mobile_phone") or "").strip():
        score += 25
    if (entry.get("website") or "").strip():
        score += 20
    if (entry.get("phone") or "").strip():
        score += 10
    if (entry.get("address") or "").strip():
        score += 10
    return min(100, score)


def _quality_tier(score: int) -> Tuple[str, str]:
    s = int(score or 0)
    if s >= 70:
        return "premium", "💎 Premium"
    if s >= 40:
        return "qualified", "⭐ Qualifié"
    return "standard", "📋 Standard"


def ensure_goafrica_schema() -> None:
    if db.DB_PATH in _SCHEMA_READY:
        return
    with db.get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS b2b_directory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                company_key TEXT UNIQUE NOT NULL,
                company_name TEXT NOT NULL,
                sector_slug TEXT NOT NULL,
                sector_label TEXT NOT NULL,
                sub_sector TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                mobile_phone TEXT DEFAULT '',
                email TEXT DEFAULT '',
                website TEXT DEFAULT '',
                address TEXT DEFAULT '',
                city TEXT DEFAULT 'Lomé',
                country TEXT DEFAULT 'Togo',
                country_code TEXT DEFAULT 'tg',
                quality_score INTEGER DEFAULT 0,
                profile_url TEXT DEFAULT '',
                source TEXT DEFAULT 'goafricaonline',
                prospect_status TEXT DEFAULT 'new',
                contact_id INTEGER DEFAULT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        cols = {c[1] for c in conn.execute("PRAGMA table_info(b2b_directory)").fetchall()}
        if "country_code" not in cols:
            conn.execute("ALTER TABLE b2b_directory ADD COLUMN country_code TEXT DEFAULT 'tg'")
        if "quality_score" not in cols:
            conn.execute("ALTER TABLE b2b_directory ADD COLUMN quality_score INTEGER DEFAULT 0")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_b2b_dir_ws_sector ON b2b_directory (workspace_id, sector_slug)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_b2b_dir_ws_cc ON b2b_directory (workspace_id, country_code)")
    _SCHEMA_READY.add(db.DB_PATH)


def _upsert_entries(entries: List[Dict[str, Any]], workspace_id: int = 1) -> Tuple[int, int]:
    ensure_goafrica_schema()
    ws_id = int(workspace_id or 1)
    now = _now()
    inserted = 0
    updated = 0
    with db.get_conn() as conn:
        for e in entries:
            name = (e.get("company_name") or "").strip()[:160]
            if not name:
                continue
            cc = _country_meta(e.get("country_code") or "tg")["code"]
            country_label = (e.get("country") or _country_meta(cc)["label"]).strip()[:60]
            s_slug = (e.get("sector_slug") or "societes-services").strip()
            s_label = (e.get("sector_label") or SECTOR_BY_SLUG.get(s_slug, {}).get("label") or s_slug).strip()
            prof = (e.get("profile_url") or "").strip()[:300]
            key = _make_company_key(name, s_slug, prof, workspace_id=ws_id, country_code=cc)
            row = conn.execute(
                "SELECT id, phone, mobile_phone, email, website, address, sub_sector FROM b2b_directory WHERE company_key = ?",
                (key,),
            ).fetchone()
            phone = (e.get("phone") or "").strip()[:40]
            mobile = (e.get("mobile_phone") or "").strip()[:40]
            if not mobile and _is_country_mobile(phone, country_code=cc):
                mobile = phone
            email = (e.get("email") or "").strip().lower()[:140]
            website = (e.get("website") or "").strip()[:220]
            address = (e.get("address") or "").strip()[:240]
            city = (e.get("city") or _detect_city(address, prof, country_code=cc)).strip()[:60]
            sub_sec = (e.get("sub_sector") or "").strip()[:100]

            merged_for_score = {
                "email": email or (row["email"] if row else ""),
                "mobile_phone": mobile or (row["mobile_phone"] if row else ""),
                "website": website or (row["website"] if row else ""),
                "phone": phone or (row["phone"] if row else ""),
                "address": address or (row["address"] if row else ""),
            }
            q_score = compute_quality_score(merged_for_score)

            if row:
                conn.execute(
                    """
                    UPDATE b2b_directory SET
                        company_name = ?,
                        sector_slug = ?,
                        sector_label = ?,
                        sub_sector = COALESCE(NULLIF(?, ''), sub_sector),
                        phone = COALESCE(NULLIF(?, ''), phone),
                        mobile_phone = COALESCE(NULLIF(?, ''), mobile_phone),
                        email = COALESCE(NULLIF(?, ''), email),
                        website = COALESCE(NULLIF(?, ''), website),
                        address = COALESCE(NULLIF(?, ''), address),
                        city = ?,
                        country = ?,
                        country_code = ?,
                        quality_score = ?,
                        profile_url = COALESCE(NULLIF(?, ''), profile_url),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (name, s_slug, s_label, sub_sec, phone, mobile, email, website, address, city, country_label, cc, q_score, prof, now, row["id"]),
                )
                updated += 1
            else:
                conn.execute(
                    """
                    INSERT INTO b2b_directory (
                        workspace_id, company_key, company_name, sector_slug, sector_label, sub_sector,
                        phone, mobile_phone, email, website, address, city, country, country_code,
                        quality_score, profile_url, source, prospect_status, contact_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'goafricaonline', 'new', NULL, ?, ?)
                    """,
                    (ws_id, key, name, s_slug, s_label, sub_sec, phone, mobile, email, website, address, city, country_label, cc, q_score, prof, now, now),
                )
                inserted += 1
    return inserted, updated


_SEED_SYNCED_KEYS: set = set()


def ensure_goafrica_seeded(workspace_id: int = 1) -> int:
    """Idempotently load/upgrade pre-extracted real African B2B directory seed without wiping CRM links."""
    ensure_goafrica_schema()
    ws_id = int(workspace_id or 1)
    if not os.path.isfile(SEED_JSON_PATH):
        return 0
    try:
        mtime = int(os.path.getmtime(SEED_JSON_PATH))
    except Exception:
        mtime = 0
    skey = (db.DB_PATH, ws_id, mtime)
    if skey in _SEED_SYNCED_KEYS:
        return 0
    try:
        with open(SEED_JSON_PATH, encoding="utf-8") as f:
            payload = json.load(f)
        items = payload.get("items") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
        with db.get_conn() as conn:
            cur_cnt = int(conn.execute("SELECT COUNT(*) FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ?", (ws_id,)).fetchone()[0])
            cur_email_cnt = int(conn.execute("SELECT COUNT(*) FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ? AND TRIM(COALESCE(email,'')) != ''", (ws_id,)).fetchone()[0])
        seed_email_cnt = sum(1 for x in items if (x.get("email") or "").strip())
        if cur_cnt < len(items) or cur_email_cnt < seed_email_cnt:
            _upsert_entries(items, workspace_id=ws_id)
        _SEED_SYNCED_KEYS.add(skey)
        return len(items)
    except Exception:
        return 0


def parse_listing_html(html_text: str, sector_slug: str, sector_label: str = "", country_code: str = "tg") -> List[Dict[str, Any]]:
    """Pure HTML parser extracting company cards from a GoAfricaOnline listing page for any country."""
    cm = _country_meta(country_code)
    cc = cm["code"]
    lbl = sector_label or SECTOR_BY_SLUG.get(sector_slug, {}).get("label") or sector_slug
    articles = re.findall(r"<article[^>]*>(.*?)</article>", html_text or "", re.S | re.I)
    out: List[Dict[str, Any]] = []
    for art in articles:
        h2_m = re.search(r"<h2[^>]*>(.*?)</h2>", art, re.S | re.I)
        name = _clean_text(h2_m.group(1)) if h2_m else ""
        if not name:
            continue
        raw_tels = re.findall(r'href=["\']tel:([^"\']+)["\']', art, re.I)
        primary_phone, mobile_phone = _split_phones(raw_tels, country_code=cc)
        addr_m = re.search(r"<address[^>]*>(.*?)</address>", art, re.S | re.I)
        address = _clean_text(addr_m.group(1)) if addr_m else ""
        prof_m = re.search(r'href=["\'](https://www\.goafricaonline\.com/[a-z]{2}/\d+-[^"\']+|/[a-z]{2}/\d+-[^"\']+)["\']', art, re.I)
        prof_url = ""
        if prof_m:
            raw_u = prof_m.group(1)
            prof_url = raw_u if raw_u.startswith("http") else f"{GOAFRICA_ORIGIN}{raw_u}"
        sub_sec = ""
        sub_m = re.search(r'class=["\'][^"\']*text-13[^"\']*["\'][^>]*>(.*?)</div>', art, re.S | re.I)
        if sub_m:
            cand = _clean_text(sub_m.group(1))
            if cand and len(cand) <= 60 and "fermé" not in cand.lower() and "ouvert" not in cand.lower():
                sub_sec = cand
        city = _detect_city(address, prof_url, country_code=cc)
        entry = {
            "company_name": name,
            "sector_slug": sector_slug,
            "sector_label": lbl,
            "sub_sector": sub_sec,
            "phone": primary_phone,
            "mobile_phone": mobile_phone,
            "email": "",
            "website": "",
            "address": address,
            "city": city,
            "country": cm["label"],
            "country_code": cc,
            "profile_url": prof_url,
        }
        entry["quality_score"] = compute_quality_score(entry)
        out.append(entry)
    return out


def _http_get(url: str, timeout: float = 15.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "ignore")


def _parse_profile_contacts(profile_html: str, country_code: str = "tg", company_name: str = "") -> Dict[str, Any]:
    raw_tels = re.findall(r'href=["\']tel:([^"\']+)["\']', profile_html or "", re.I)
    primary, mobile = _split_phones(raw_tels, country_code=country_code)
    mailtos = [
        m.strip().lower()
        for m in re.findall(r'mailto:([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,})', profile_html or "", re.I)
    ]
    blocked_hosts = (
        "goafricaonline", "google.", "facebook.", "twitter.", "x.com", "instagram.",
        "linkedin.", "youtube.", "w3.org", "schema.org", "cloudflare", "whatsapp.com", "wa.me",
    )
    websites = []
    for u in re.findall(r'href=["\'](https?://[^"\']+)["\']', profile_html or "", re.I):
        ul = u.lower()
        if any(b in ul for b in blocked_hosts):
            continue
        if u not in websites:
            websites.append(u)
    best_web = websites[0] if websites else ""
    best_email = _pick_best_corporate_email(mailtos, website=best_web, company_name=company_name)
    return {
        "phone": primary,
        "mobile_phone": mobile,
        "email": best_email,
        "website": best_web,
    }


def extract_subsector_slugs(hub_html: str, parent_slug: str, country_code: str = "tg", limit: int = 8) -> List[Tuple[str, str]]:
    cc = _country_meta(country_code)["code"]
    pattern = rf'<a[^>]+href=["\'](https://www\.goafricaonline\.com/{cc}/annuaire/([a-z0-9\-]+)|/{cc}/annuaire/([a-z0-9\-]+))["\'][^>]*>(.*?)</a>'
    matches = re.findall(pattern, hub_html or "", re.S | re.I)
    out: List[Tuple[str, str]] = []
    seen = {parent_slug, "annuaire"}
    for _, s1, s2, raw_lbl in matches:
        slug = (s1 or s2 or "").strip().lower()
        if not slug or slug in seen:
            continue
        lbl = _clean_text(raw_lbl)
        if not lbl or len(lbl) > 65:
            continue
        seen.add(slug)
        out.append((slug, lbl))
        if len(out) >= limit:
            break
    return out


def enrich_item_dict(item: Dict[str, Any], crawl_site: bool = True) -> Dict[str, Any]:
    """Enrich a single directory item dict from GoAfrica profile page + official website."""
    cc = _country_meta(item.get("country_code") or "tg")["code"]
    name = item.get("company_name") or ""
    found_phone = item.get("phone") or ""
    found_mobile = item.get("mobile_phone") or ""
    found_email = item.get("email") or ""
    found_website = item.get("website") or ""

    if item.get("profile_url"):
        try:
            p_html = _http_get(item["profile_url"], timeout=10.0)
            info = _parse_profile_contacts(p_html, country_code=cc, company_name=name)
            if not found_phone and info.get("phone"):
                found_phone = info["phone"]
            if info.get("mobile_phone"):
                found_mobile = info["mobile_phone"]
            if not found_email and info.get("email"):
                found_email = info["email"]
            if not found_website and info.get("website"):
                found_website = info["website"]
        except Exception:
            pass

    if crawl_site and found_website and not found_email:
        try:
            site_res = prospecting._extract_from_single_site(found_website)
            if site_res:
                cands = [r.get("email") or "" for r in site_res]
                picked = _pick_best_corporate_email(cands, website=found_website, company_name=name)
                if picked:
                    found_email = picked
                if not found_mobile:
                    sp = site_res[0].get("phone") or ""
                    norm_sp = _format_country_phone(sp, country_code=cc)
                    if norm_sp and _is_country_mobile(norm_sp, country_code=cc):
                        found_mobile = norm_sp
        except Exception:
            pass

    updated = dict(item)
    updated["phone"] = found_phone
    updated["mobile_phone"] = found_mobile
    updated["email"] = found_email
    updated["website"] = found_website
    updated["quality_score"] = compute_quality_score(updated)
    return updated


def extract_sector(
    sector_slug: str,
    country_code: str = "tg",
    max_pages: int = 1,
    enrich_profiles: bool = False,
    save_to_db: bool = True,
    workspace_id: int = 1,
    sleep_sec: float = 0.25,
    max_subcats: int = 3,
) -> Dict[str, Any]:
    cm = _country_meta(country_code)
    cc = cm["code"]
    sec = SECTOR_BY_SLUG.get(sector_slug)
    slug = sec["slug"] if sec else (sector_slug or "").strip().lower()
    lbl = sec["label"] if sec else slug.replace("-", " ").capitalize()
    if not slug or not re.match(r"^[a-z0-9\-]+$", slug):
        return {"ok": False, "error": "Secteur invalide.", "items": []}

    base_url = f"{GOAFRICA_ORIGIN}/{cc}/annuaire"
    pages = max(1, min(3, int(max_pages or 1)))
    collected: List[Dict[str, Any]] = []
    seen_keys = set()
    errors: List[str] = []

    for p_idx in range(1, pages + 1):
        url = f"{base_url}/{slug}" + (f"?p={p_idx}" if p_idx > 1 else "")
        try:
            body = _http_get(url, timeout=16.0)
            parsed = parse_listing_html(body, slug, lbl, country_code=cc)
            if not parsed and p_idx == 1:
                subcats = extract_subsector_slugs(body, slug, country_code=cc, limit=max(1, min(6, int(max_subcats or 3))))
                for sub_slug, sub_lbl in subcats:
                    try:
                        sub_body = _http_get(f"{base_url}/{sub_slug}", timeout=16.0)
                        sub_parsed = parse_listing_html(sub_body, slug, lbl, country_code=cc)
                        for it in sub_parsed:
                            if not it.get("sub_sector"):
                                it["sub_sector"] = sub_lbl
                            k = _make_company_key(it["company_name"], slug, it.get("profile_url", ""), workspace_id=workspace_id, country_code=cc)
                            if k not in seen_keys:
                                seen_keys.add(k)
                                collected.append(it)
                        if sleep_sec > 0:
                            time.sleep(sleep_sec)
                    except Exception as sub_exc:
                        errors.append(f"Sub {sub_slug}: {sub_exc}")
                break
            if not parsed:
                break
            for item in parsed:
                k = _make_company_key(item["company_name"], slug, item.get("profile_url", ""), workspace_id=workspace_id, country_code=cc)
                if k not in seen_keys:
                    seen_keys.add(k)
                    collected.append(item)
            if sleep_sec > 0 and p_idx < pages:
                time.sleep(sleep_sec)
        except Exception as exc:
            errors.append(f"Page {p_idx}: {exc}")
            break

    if enrich_profiles and collected:
        target = collected[:15]
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            enriched_head = list(pool.map(lambda it: enrich_item_dict(it, crawl_site=True), target))
        collected = enriched_head + collected[15:]

    inserted = updated = 0
    if save_to_db and collected:
        inserted, updated = _upsert_entries(collected, workspace_id=workspace_id)

    return {
        "ok": True if collected or not errors else False,
        "country_code": cc,
        "country_label": cm["label"],
        "sector_slug": slug,
        "sector_label": lbl,
        "extracted_count": len(collected),
        "inserted": inserted,
        "updated": updated,
        "emails_found": sum(1 for x in collected if x.get("email")),
        "errors": errors,
        "items": collected,
    }


def enrich_directory_company(entry_id: int, workspace_id: int = 1) -> Dict[str, Any]:
    ensure_goafrica_schema()
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM b2b_directory WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(entry_id), ws_id),
        ).fetchone()
    if not row:
        return {"ok": False, "error": "Entreprise introuvable."}
    enriched = enrich_item_dict(dict(row), crawl_site=True)
    now = _now()
    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE b2b_directory
            SET phone = ?, mobile_phone = ?, email = ?, website = ?, quality_score = ?, updated_at = ?
            WHERE id = ?
            """,
            (enriched["phone"], enriched["mobile_phone"], enriched["email"], enriched["website"], enriched["quality_score"], now, int(entry_id)),
        )
        if enriched.get("contact_id"):
            c_updates = ["updated_at = ?", "lead_score = MAX(lead_score, ?)"]
            c_params: List[Any] = [now, max(68, enriched["quality_score"])]
            if enriched.get("website"):
                c_updates.append("website = ?")
                c_params.append(enriched["website"])
            if enriched.get("mobile_phone"):
                c_updates.append("phone = ?")
                c_params.append(enriched["mobile_phone"])
            if enriched.get("email") and db.is_real_email(enriched["email"]):
                c_updates.append("email = ?")
                c_params.append(enriched["email"])
            c_params.append(int(enriched["contact_id"]))
            try:
                conn.execute(f"UPDATE contacts SET {', '.join(c_updates)} WHERE id = ?", tuple(c_params))
            except Exception:
                pass
        updated_row = dict(conn.execute("SELECT * FROM b2b_directory WHERE id = ?", (int(entry_id),)).fetchone())
    t_key, t_lbl = _quality_tier(updated_row.get("quality_score") or 0)
    updated_row["quality_tier"] = t_key
    updated_row["quality_label"] = t_lbl
    return {"ok": True, "item": updated_row}


def enrich_batch(workspace_id: int = 1, country_code: str = "", sector_slug: str = "", limit: int = 20) -> Dict[str, Any]:
    ensure_goafrica_seeded(workspace_id)
    ws_id = int(workspace_id or 1)
    lim = max(1, min(40, int(limit or 20)))
    clauses = ["COALESCE(workspace_id, 1) = ?", "TRIM(COALESCE(email,'')) = ''", "TRIM(COALESCE(profile_url,'')) != ''"]
    params: List[Any] = [ws_id]
    if country_code:
        clauses.append("country_code = ?")
        params.append(country_code.strip().lower())
    if sector_slug:
        clauses.append("sector_slug = ?")
        params.append(sector_slug.strip())
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                f"SELECT id, company_name, profile_url, country_code, phone, mobile_phone, email, website, address, contact_id FROM b2b_directory WHERE {' AND '.join(clauses)} ORDER BY quality_score DESC, id ASC LIMIT ?",
                tuple(params + [lim]),
            ).fetchall()
        ]
    if not rows:
        return {"ok": True, "processed": 0, "emails_found": 0, "websites_found": 0, "mobiles_found": 0}

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        enriched_list = list(pool.map(lambda r: enrich_item_dict(r, crawl_site=True), rows))

    emails_found = websites_found = mobiles_found = 0
    now = _now()
    with db.get_conn() as conn:
        for orig, enr in zip(rows, enriched_list):
            if enr.get("email") and not orig.get("email"):
                emails_found += 1
            if enr.get("website") and not orig.get("website"):
                websites_found += 1
            if enr.get("mobile_phone") and not orig.get("mobile_phone"):
                mobiles_found += 1
            conn.execute(
                "UPDATE b2b_directory SET phone = ?, mobile_phone = ?, email = ?, website = ?, quality_score = ?, updated_at = ? WHERE id = ?",
                (enr["phone"], enr["mobile_phone"], enr["email"], enr["website"], enr["quality_score"], now, int(orig["id"])),
            )
    return {
        "ok": True,
        "processed": len(rows),
        "emails_found": emails_found,
        "websites_found": websites_found,
        "mobiles_found": mobiles_found,
    }


def list_countries_with_counts(workspace_id: int = 1) -> List[Dict[str, Any]]:
    ensure_goafrica_seeded(workspace_id)
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        counts = {
            r["country_code"]: {"count": int(r["cnt"] or 0), "emails": int(r["em_cnt"] or 0)}
            for r in conn.execute(
                """
                SELECT COALESCE(NULLIF(country_code,''), 'tg') AS country_code,
                       COUNT(*) AS cnt,
                       SUM(CASE WHEN TRIM(COALESCE(email,'')) != '' THEN 1 ELSE 0 END) AS em_cnt
                FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ?
                GROUP BY country_code
                """,
                (ws_id,),
            ).fetchall()
        }
    out = []
    for c in GOAFRICA_COUNTRIES:
        d = dict(c)
        stat = counts.get(c["code"], {})
        d["count"] = int(stat.get("count", 0))
        d["emails_count"] = int(stat.get("emails", 0))
        out.append(d)
    return out


def list_sectors_with_counts(workspace_id: int = 1, country_code: str = "") -> List[Dict[str, Any]]:
    ensure_goafrica_seeded(workspace_id)
    ws_id = int(workspace_id or 1)
    clauses = ["COALESCE(workspace_id, 1) = ?"]
    params: List[Any] = [ws_id]
    if country_code:
        clauses.append("COALESCE(NULLIF(country_code,''), 'tg') = ?")
        params.append(country_code.strip().lower())
    with db.get_conn() as conn:
        counts = {
            r["sector_slug"]: int(r["cnt"] or 0)
            for r in conn.execute(
                f"SELECT sector_slug, COUNT(*) AS cnt FROM b2b_directory WHERE {' AND '.join(clauses)} GROUP BY sector_slug",
                tuple(params),
            ).fetchall()
        }
    out = []
    for s in GOAFRICA_SECTORS:
        d = dict(s)
        d["count"] = counts.get(s["slug"], 0)
        out.append(d)
    return out


def list_directory(
    workspace_id: int = 1,
    country_code: str = "",
    sector_slug: str = "",
    q: str = "",
    has_phone: bool = False,
    has_mobile: bool = False,
    has_email: bool = False,
    min_quality: int = 0,
    only_unimported: bool = False,
    page: int = 1,
    per_page: int = 50,
) -> Dict[str, Any]:
    ensure_goafrica_seeded(workspace_id)
    ws_id = int(workspace_id or 1)
    clauses = ["COALESCE(workspace_id, 1) = ?"]
    params: List[Any] = [ws_id]

    cc = (country_code or "").strip().lower()
    if cc:
        clauses.append("COALESCE(NULLIF(country_code,''), 'tg') = ?")
        params.append(cc)
    if sector_slug:
        clauses.append("sector_slug = ?")
        params.append(sector_slug.strip())
    if q:
        like = f"%{q.strip().lower()}%"
        clauses.append(
            "(LOWER(company_name) LIKE ? OR LOWER(sector_label) LIKE ? OR LOWER(COALESCE(sub_sector,'')) LIKE ? OR LOWER(COALESCE(address,'')) LIKE ? OR LOWER(COALESCE(country,'')) LIKE ? OR COALESCE(phone,'') LIKE ? OR COALESCE(mobile_phone,'') LIKE ? OR LOWER(COALESCE(email,'')) LIKE ?)"
        )
        params.extend([like] * 8)
    if has_phone:
        clauses.append("(TRIM(COALESCE(phone,'')) != '' OR TRIM(COALESCE(mobile_phone,'')) != '')")
    if has_mobile:
        clauses.append("TRIM(COALESCE(mobile_phone,'')) != ''")
    if has_email:
        clauses.append("TRIM(COALESCE(email,'')) != ''")
    if int(min_quality or 0) > 0:
        clauses.append("COALESCE(quality_score, 0) >= ?")
        params.append(int(min_quality))
    if only_unimported:
        clauses.append("contact_id IS NULL")

    where = " AND ".join(clauses)
    pg = max(1, int(page or 1))
    pp = max(10, min(200, int(per_page or 50)))
    offset = (pg - 1) * pp

    with db.get_conn() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM b2b_directory WHERE {where}", tuple(params)).fetchone()[0])
        rows = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM b2b_directory WHERE {where} ORDER BY COALESCE(quality_score, 0) DESC, (email != '') DESC, (mobile_phone != '') DESC, company_name ASC LIMIT ? OFFSET ?",
                tuple(params + [pp, offset]),
            ).fetchall()
        ]
        summary_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_companies,
                COUNT(DISTINCT COALESCE(NULLIF(country_code,''), 'tg')) AS countries_covered,
                COUNT(DISTINCT sector_slug) AS sectors_covered,
                SUM(CASE WHEN TRIM(COALESCE(email,'')) != '' THEN 1 ELSE 0 END) AS with_email_count,
                SUM(CASE WHEN TRIM(COALESCE(website,'')) != '' THEN 1 ELSE 0 END) AS with_website_count,
                SUM(CASE WHEN TRIM(COALESCE(phone,'')) != '' OR TRIM(COALESCE(mobile_phone,'')) != '' THEN 1 ELSE 0 END) AS with_phone_count,
                SUM(CASE WHEN TRIM(COALESCE(mobile_phone,'')) != '' THEN 1 ELSE 0 END) AS with_mobile_count,
                SUM(CASE WHEN COALESCE(quality_score, 0) >= 70 THEN 1 ELSE 0 END) AS premium_count,
                SUM(CASE WHEN contact_id IS NOT NULL THEN 1 ELSE 0 END) AS in_crm_count
            FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ?
            """,
            (ws_id,),
        ).fetchone()
        countries_brk = [
            dict(r)
            for r in conn.execute(
                """
                SELECT COALESCE(NULLIF(country_code,''), 'tg') AS country_code,
                       country,
                       COUNT(*) AS count,
                       SUM(CASE WHEN TRIM(COALESCE(email,'')) != '' THEN 1 ELSE 0 END) AS emails_count
                FROM b2b_directory
                WHERE COALESCE(workspace_id, 1) = ?
                GROUP BY country_code, country
                ORDER BY count DESC, country ASC
                """,
                (ws_id,),
            ).fetchall()
        ]
        sec_clauses = ["COALESCE(workspace_id, 1) = ?"]
        sec_params: List[Any] = [ws_id]
        if cc:
            sec_clauses.append("COALESCE(NULLIF(country_code,''), 'tg') = ?")
            sec_params.append(cc)
        sectors_brk = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT sector_slug, sector_label, COUNT(*) AS count
                FROM b2b_directory
                WHERE {' AND '.join(sec_clauses)}
                GROUP BY sector_slug, sector_label
                ORDER BY count DESC, sector_label ASC
                """,
                tuple(sec_params),
            ).fetchall()
        ]

    for r in rows:
        t_key, t_lbl = _quality_tier(r.get("quality_score") or 0)
        r["quality_tier"] = t_key
        r["quality_label"] = t_lbl
        r["country_flag"] = _country_meta(r.get("country_code") or "tg")["flag"]

    for cb in countries_brk:
        cb["flag"] = _country_meta(cb["country_code"])["flag"]

    return {
        "ok": True,
        "items": rows,
        "total": total,
        "page": pg,
        "per_page": pp,
        "pages": max(1, (total + pp - 1) // pp),
        "summary": {
            "total_companies": int(summary_row["total_companies"] or 0),
            "countries_covered": int(summary_row["countries_covered"] or 0),
            "sectors_covered": int(summary_row["sectors_covered"] or 0),
            "with_email_count": int(summary_row["with_email_count"] or 0),
            "with_website_count": int(summary_row["with_website_count"] or 0),
            "with_phone_count": int(summary_row["with_phone_count"] or 0),
            "with_mobile_count": int(summary_row["with_mobile_count"] or 0),
            "premium_count": int(summary_row["premium_count"] or 0),
            "in_crm_count": int(summary_row["in_crm_count"] or 0),
        },
        "countries_breakdown": countries_brk,
        "sectors_breakdown": sectors_brk,
    }


def sync_directory_to_crm(
    workspace_id: int = 1,
    entry_ids: Optional[List[int]] = None,
    country_code: str = "",
    sector_slug: str = "",
    only_with_email: bool = False,
    only_premium: bool = False,
    limit: int = 300,
) -> Dict[str, Any]:
    ensure_goafrica_seeded(workspace_id)
    ws_id = int(workspace_id or 1)
    lim = max(1, min(600, int(limit or 300)))

    with db.get_conn() as conn:
        if entry_ids:
            clean_ids = [int(x) for x in entry_ids if str(x).isdigit()]
            if not clean_ids:
                return {"ok": False, "error": "Aucune entreprise sélectionnée."}
            ph = ",".join("?" for _ in clean_ids)
            rows = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ? AND id IN ({ph}) LIMIT ?",
                    tuple([ws_id] + clean_ids + [lim]),
                ).fetchall()
            ]
        else:
            clauses = ["COALESCE(workspace_id, 1) = ?"]
            params: List[Any] = [ws_id]
            if country_code:
                clauses.append("COALESCE(NULLIF(country_code,''), 'tg') = ?")
                params.append(country_code.strip().lower())
            if sector_slug:
                clauses.append("sector_slug = ?")
                params.append(sector_slug.strip())
            if only_with_email:
                clauses.append("TRIM(COALESCE(email,'')) != ''")
            if only_premium:
                clauses.append("COALESCE(quality_score, 0) >= 70")
            rows = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM b2b_directory WHERE {' AND '.join(clauses)} ORDER BY COALESCE(quality_score,0) DESC LIMIT ?",
                    tuple(params + [lim]),
                ).fetchall()
            ]

    if not rows:
        return {"ok": False, "error": "Aucune entreprise trouvée à importer avec ces critères."}

    now = _now()
    total_inserted = total_updated = 0
    for r in rows:
        name = (r.get("company_name") or "").strip()
        cc = _country_meta(r.get("country_code") or "tg")["code"]
        c_label = (r.get("country") or _country_meta(cc)["label"]).strip()
        phone = (r.get("mobile_phone") or r.get("phone") or "").strip()
        email = (r.get("email") or "").strip().lower()
        if not email or "@" not in email:
            digits = re.sub(r"\D+", "", phone)
            slug_n = re.sub(r"[^a-z0-9]+", ".", name.lower()).strip(".")[:28] or "biz"
            email = f"{slug_n}.{cc}.{digits[-4:] if digits else r['id']}@radar.local"
        sec_lbl = r.get("sector_label") or r.get("sector_slug") or "B2B"
        q_score = int(r.get("quality_score") or compute_quality_score(r))
        tags = [f"Annuaire GoAfrica", f"Pays: {c_label}", f"Secteur: {sec_lbl}"]
        if q_score >= 70:
            tags.append("B2B Premium")
        tag_str = ", ".join(tags)
        res = db.upsert_contacts(
            records=[{
                "email": email,
                "full_name": name,
                "company": name,
                "phone": phone,
                "website": r.get("website") or "",
                "country": c_label,
                "industry": sec_lbl,
                "notes": f"Pays : {c_label} | Secteur : {sec_lbl} | Qualité : {q_score}/100 | Adresse : {r.get('address') or r.get('city') or ''}",
                "status": "new",
            }],
            source_type="goafrica",
            source_name=f"Annuaire GoAfrica ({c_label} · {sec_lbl})",
            source_ref=f"{cc}:{r.get('sector_slug') or 'goafrica'}",
            extra_tag=tag_str,
            workspace_id=ws_id,
        )
        total_inserted += int(res.get("inserted", 0))
        total_updated += int(res.get("updated", 0))
        with db.get_conn() as conn:
            c_row = conn.execute(
                "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
                (ws_id, email),
            ).fetchone()
            if c_row:
                cid = int(c_row["id"])
                conn.execute(
                    "UPDATE contacts SET lead_score = MAX(lead_score, ?), country = COALESCE(NULLIF(TRIM(country), ''), ?), industry = COALESCE(NULLIF(TRIM(industry), ''), ?), workspace_id = ?, updated_at = ? WHERE id = ?",
                    (max(68, q_score), c_label, sec_lbl, ws_id, now, cid),
                )
                conn.execute(
                    "UPDATE b2b_directory SET contact_id = ?, prospect_status = 'in_crm', updated_at = ? WHERE id = ?",
                    (cid, now, int(r["id"])),
                )

    return {
        "ok": True,
        "processed": len(rows),
        "inserted": total_inserted,
        "updated": total_updated,
    }
