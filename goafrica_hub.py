"""GoAfricaOnline Togo B2B Directory Extractor, Store & CRM Sync Hub."""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import os
import re
import time
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import db
import prospecting
import wa_client

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SEED_JSON_PATH = os.path.join(BASE_DIR, "static", "data", "goafrica_togo_directory.json")
GOAFRICA_BASE_URL = "https://www.goafricaonline.com/tg/annuaire"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)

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
_SCHEMA_READY: set = set()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _clean_text(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    return html_lib.unescape(re.sub(r"\s+", " ", txt)).strip()


def _make_company_key(company_name: str, sector_slug: str, profile_url: str = "", workspace_id: int = 1) -> str:
    seed = (profile_url or "").strip().lower()
    if seed:
        m = re.search(r"/tg/(\d+)-", seed)
        if m:
            return f"ws{int(workspace_id or 1)}:gao:{m.group(1)}"
    norm = re.sub(r"[^a-z0-9]+", "", (company_name or "").lower())[:48]
    digest = hashlib.sha1(f"{workspace_id}:{sector_slug}:{norm}".encode("utf-8")).hexdigest()[:12]
    return f"ws{int(workspace_id or 1)}:{norm[:24] or 'co'}:{digest}"


def _detect_city(address: str, profile_url: str = "") -> str:
    blob = f"{address or ''} {profile_url or ''}".lower()
    for city_name, kws in [
        ("Kara", ("kara",)),
        ("Sokodé", ("sokode", "sokodé")),
        ("Atakpamé", ("atakpame", "atakpamé")),
        ("Kpalimé", ("kpalime", "kpalimé")),
        ("Dapaong", ("dapaong",)),
        ("Tsévié", ("tsevie", "tsévié")),
        ("Aného", ("aneho", "aného")),
        ("Lomé", ("lome", "lomé")),
    ]:
        if any(k in blob for k in kws):
            return city_name
    return "Lomé"


def _is_togo_mobile(phone: str) -> bool:
    digits = re.sub(r"\D+", "", phone or "")
    if digits.startswith("228") and len(digits) >= 11:
        local = digits[3:]
    else:
        local = digits
    return len(local) == 8 and local[0] in ("9", "7")


def _split_phones(raw_tels: List[str]) -> Tuple[str, str]:
    clean_list: List[str] = []
    seen = set()
    for t in raw_tels:
        norm = wa_client.format_plus_phone(t) if t else ""
        if not norm:
            continue
        digits = re.sub(r"\D+", "", norm)
        if len(digits) < 8 or digits in seen:
            continue
        seen.add(digits)
        clean_list.append(norm)
    mobile = next((p for p in clean_list if _is_togo_mobile(p)), "")
    primary = clean_list[0] if clean_list else ""
    return primary, mobile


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
                profile_url TEXT DEFAULT '',
                source TEXT DEFAULT 'goafricaonline',
                prospect_status TEXT DEFAULT 'new',
                contact_id INTEGER DEFAULT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_b2b_dir_ws_sector ON b2b_directory (workspace_id, sector_slug)")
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
            s_slug = (e.get("sector_slug") or "societes-services").strip()
            s_label = (e.get("sector_label") or SECTOR_BY_SLUG.get(s_slug, {}).get("label") or s_slug).strip()
            prof = (e.get("profile_url") or "").strip()[:300]
            key = _make_company_key(name, s_slug, prof, workspace_id=ws_id)
            row = conn.execute("SELECT id, phone, mobile_phone, email, website, address, sub_sector FROM b2b_directory WHERE company_key = ?", (key,)).fetchone()
            phone = (e.get("phone") or "").strip()[:40]
            mobile = (e.get("mobile_phone") or "").strip()[:40]
            if not mobile and _is_togo_mobile(phone):
                mobile = phone
            email = (e.get("email") or "").strip().lower()[:140]
            website = (e.get("website") or "").strip()[:220]
            address = (e.get("address") or "").strip()[:240]
            city = (e.get("city") or _detect_city(address, prof)).strip()[:60]
            sub_sec = (e.get("sub_sector") or "").strip()[:100]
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
                        profile_url = COALESCE(NULLIF(?, ''), profile_url),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (name, s_slug, s_label, sub_sec, phone, mobile, email, website, address, city, prof, now, row["id"]),
                )
                updated += 1
            else:
                conn.execute(
                    """
                    INSERT INTO b2b_directory (
                        workspace_id, company_key, company_name, sector_slug, sector_label, sub_sector,
                        phone, mobile_phone, email, website, address, city, country, profile_url,
                        source, prospect_status, contact_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Togo', ?, 'goafricaonline', 'new', NULL, ?, ?)
                    """,
                    (ws_id, key, name, s_slug, s_label, sub_sec, phone, mobile, email, website, address, city, prof, now, now),
                )
                inserted += 1
    return inserted, updated


def ensure_goafrica_seeded(workspace_id: int = 1) -> int:
    """Idempotently load pre-extracted real Togo directory companies when workspace table is empty."""
    ensure_goafrica_schema()
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ?",
            (ws_id,),
        ).fetchone()[0]
    if int(cnt or 0) > 0:
        return int(cnt)
    if not os.path.isfile(SEED_JSON_PATH):
        return 0
    try:
        with open(SEED_JSON_PATH, encoding="utf-8") as f:
            payload = json.load(f)
        items = payload.get("items") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
        ins, _ = _upsert_entries(items, workspace_id=ws_id)
        return ins
    except Exception:
        return 0


def parse_listing_html(html_text: str, sector_slug: str, sector_label: str = "") -> List[Dict[str, Any]]:
    """Pure HTML parser extracting company cards from a GoAfricaOnline listing page."""
    lbl = sector_label or SECTOR_BY_SLUG.get(sector_slug, {}).get("label") or sector_slug
    articles = re.findall(r"<article[^>]*>(.*?)</article>", html_text or "", re.S | re.I)
    out: List[Dict[str, Any]] = []
    for art in articles:
        h2_m = re.search(r"<h2[^>]*>(.*?)</h2>", art, re.S | re.I)
        name = _clean_text(h2_m.group(1)) if h2_m else ""
        if not name:
            continue
        raw_tels = re.findall(r'href=["\']tel:([^"\']+)["\']', art, re.I)
        primary_phone, mobile_phone = _split_phones(raw_tels)
        addr_m = re.search(r"<address[^>]*>(.*?)</address>", art, re.S | re.I)
        address = _clean_text(addr_m.group(1)) if addr_m else ""
        prof_m = re.search(r'href=["\'](https://www\.goafricaonline\.com/tg/\d+-[^"\']+|/tg/\d+-[^"\']+)["\']', art, re.I)
        prof_url = ""
        if prof_m:
            raw_u = prof_m.group(1)
            prof_url = raw_u if raw_u.startswith("http") else f"https://www.goafricaonline.com{raw_u}"
        # Try to extract sub-sector label if present (short text line right after h2/premium badge)
        sub_sec = ""
        sub_m = re.search(r'class=["\'][^"\']*text-13[^"\']*["\'][^>]*>(.*?)</div>', art, re.S | re.I)
        if sub_m:
            cand = _clean_text(sub_m.group(1))
            if cand and len(cand) <= 60 and "fermé" not in cand.lower() and "ouvert" not in cand.lower():
                sub_sec = cand
        city = _detect_city(address, prof_url)
        out.append(
            {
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
                "country": "Togo",
                "profile_url": prof_url,
            }
        )
    return out


def _http_get(url: str, timeout: float = 15.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "ignore")


def _parse_profile_contacts(profile_html: str) -> Dict[str, Any]:
    raw_tels = re.findall(r'href=["\']tel:([^"\']+)["\']', profile_html or "", re.I)
    primary, mobile = _split_phones(raw_tels)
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
    return {
        "phone": primary,
        "mobile_phone": mobile,
        "email": mailtos[0] if mailtos else "",
        "website": websites[0] if websites else "",
    }


def extract_subsector_slugs(hub_html: str, parent_slug: str, limit: int = 8) -> List[Tuple[str, str]]:
    """Extract sub-category (slug, label) links from a parent GoAfricaOnline hub page."""
    matches = re.findall(
        r'<a[^>]+href=["\'](https://www\.goafricaonline\.com/tg/annuaire/([a-z0-9\-]+)|/tg/annuaire/([a-z0-9\-]+))["\'][^>]*>(.*?)</a>',
        hub_html or "",
        re.S | re.I,
    )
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


def extract_sector(
    sector_slug: str,
    max_pages: int = 1,
    enrich_profiles: bool = False,
    save_to_db: bool = True,
    workspace_id: int = 1,
    sleep_sec: float = 0.25,
    max_subcats: int = 3,
) -> Dict[str, Any]:
    sec = SECTOR_BY_SLUG.get(sector_slug)
    slug = sec["slug"] if sec else (sector_slug or "").strip().lower()
    lbl = sec["label"] if sec else slug.replace("-", " ").capitalize()
    if not slug or not re.match(r"^[a-z0-9\-]+$", slug):
        return {"ok": False, "error": "Secteur invalide.", "items": []}

    pages = max(1, min(3, int(max_pages or 1)))
    collected: List[Dict[str, Any]] = []
    seen_keys = set()
    errors: List[str] = []

    for p_idx in range(1, pages + 1):
        url = f"{GOAFRICA_BASE_URL}/{slug}" + (f"?p={p_idx}" if p_idx > 1 else "")
        try:
            body = _http_get(url, timeout=16.0)
            parsed = parse_listing_html(body, slug, lbl)
            if not parsed and p_idx == 1:
                # Parent hub page: automatically follow top leaf sub-categories
                subcats = extract_subsector_slugs(body, slug, limit=max(1, min(6, int(max_subcats or 3))))
                for sub_slug, sub_lbl in subcats:
                    try:
                        sub_body = _http_get(f"{GOAFRICA_BASE_URL}/{sub_slug}", timeout=16.0)
                        sub_parsed = parse_listing_html(sub_body, slug, lbl)
                        for it in sub_parsed:
                            if not it.get("sub_sector"):
                                it["sub_sector"] = sub_lbl
                            k = _make_company_key(it["company_name"], slug, it.get("profile_url", ""), workspace_id=workspace_id)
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
                k = _make_company_key(item["company_name"], slug, item.get("profile_url", ""), workspace_id=workspace_id)
                if k not in seen_keys:
                    seen_keys.add(k)
                    collected.append(item)
            if sleep_sec > 0 and p_idx < pages:
                time.sleep(sleep_sec)
        except Exception as exc:
            errors.append(f"Page {p_idx}: {exc}")
            break

    if enrich_profiles and collected:
        for item in collected[:10]:
            if item.get("profile_url"):
                try:
                    p_html = _http_get(item["profile_url"], timeout=10.0)
                    info = _parse_profile_contacts(p_html)
                    if info.get("mobile_phone"):
                        item["mobile_phone"] = info["mobile_phone"]
                    if not item.get("phone") and info.get("phone"):
                        item["phone"] = info["phone"]
                    if info.get("email"):
                        item["email"] = info["email"]
                    if info.get("website"):
                        item["website"] = info["website"]
                    time.sleep(0.15)
                except Exception:
                    pass

    inserted = updated = 0
    if save_to_db and collected:
        inserted, updated = _upsert_entries(collected, workspace_id=workspace_id)

    return {
        "ok": True if collected or not errors else False,
        "sector_slug": slug,
        "sector_label": lbl,
        "extracted_count": len(collected),
        "inserted": inserted,
        "updated": updated,
        "errors": errors,
        "items": collected,
    }


def enrich_directory_company(entry_id: int, workspace_id: int = 1) -> Dict[str, Any]:
    """Visit GoAfricaOnline profile page + official website to capture mobile WA & email."""
    ensure_goafrica_schema()
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM b2b_directory WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(entry_id), ws_id),
        ).fetchone()
    if not row:
        return {"ok": False, "error": "Entreprise introuvable."}
    item = dict(row)
    found_phone = item.get("phone") or ""
    found_mobile = item.get("mobile_phone") or ""
    found_email = item.get("email") or ""
    found_website = item.get("website") or ""

    if item.get("profile_url"):
        try:
            p_html = _http_get(item["profile_url"], timeout=12.0)
            info = _parse_profile_contacts(p_html)
            if not found_phone and info.get("phone"):
                found_phone = info["phone"]
            if info.get("mobile_phone"):
                found_mobile = info["mobile_phone"]
            if info.get("email"):
                found_email = info["email"]
            if info.get("website"):
                found_website = info["website"]
        except Exception:
            pass

    if found_website and not found_email:
        try:
            site_res = prospecting._extract_from_single_site(found_website)
            if site_res:
                found_email = (site_res[0].get("email") or "").strip().lower()
                if not found_mobile and _is_togo_mobile(site_res[0].get("phone") or ""):
                    found_mobile = wa_client.format_plus_phone(site_res[0]["phone"])
        except Exception:
            pass

    now = _now()
    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE b2b_directory
            SET phone = ?, mobile_phone = ?, email = ?, website = ?, updated_at = ?
            WHERE id = ?
            """,
            (found_phone, found_mobile, found_email, found_website, now, int(entry_id)),
        )
        if item.get("contact_id"):
            c_updates = ["updated_at = ?"]
            c_params: List[Any] = [now]
            if found_website:
                c_updates.append("website = ?")
                c_params.append(found_website)
            if found_mobile:
                c_updates.append("phone = ?")
                c_params.append(found_mobile)
            if found_email and db.is_real_email(found_email):
                c_updates.append("email = ?")
                c_params.append(found_email)
            c_params.append(int(item["contact_id"]))
            try:
                conn.execute(f"UPDATE contacts SET {', '.join(c_updates)} WHERE id = ?", tuple(c_params))
            except Exception:
                pass
        updated_row = dict(conn.execute("SELECT * FROM b2b_directory WHERE id = ?", (int(entry_id),)).fetchone())

    return {"ok": True, "item": updated_row}


def list_sectors_with_counts(workspace_id: int = 1) -> List[Dict[str, Any]]:
    ensure_goafrica_seeded(workspace_id)
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        counts = {
            r["sector_slug"]: int(r["cnt"] or 0)
            for r in conn.execute(
                "SELECT sector_slug, COUNT(*) AS cnt FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ? GROUP BY sector_slug",
                (ws_id,),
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
    sector_slug: str = "",
    q: str = "",
    has_phone: bool = False,
    has_mobile: bool = False,
    only_unimported: bool = False,
    page: int = 1,
    per_page: int = 50,
) -> Dict[str, Any]:
    ensure_goafrica_seeded(workspace_id)
    ws_id = int(workspace_id or 1)
    clauses = ["COALESCE(workspace_id, 1) = ?"]
    params: List[Any] = [ws_id]

    if sector_slug:
        clauses.append("sector_slug = ?")
        params.append(sector_slug.strip())
    if q:
        like = f"%{q.strip().lower()}%"
        clauses.append(
            "(LOWER(company_name) LIKE ? OR LOWER(sector_label) LIKE ? OR LOWER(COALESCE(sub_sector,'')) LIKE ? OR LOWER(COALESCE(address,'')) LIKE ? OR COALESCE(phone,'') LIKE ? OR COALESCE(mobile_phone,'') LIKE ? OR LOWER(COALESCE(email,'')) LIKE ?)"
        )
        params.extend([like, like, like, like, like, like, like])
    if has_phone:
        clauses.append("(TRIM(COALESCE(phone,'')) != '' OR TRIM(COALESCE(mobile_phone,'')) != '')")
    if has_mobile:
        clauses.append("TRIM(COALESCE(mobile_phone,'')) != ''")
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
                f"SELECT * FROM b2b_directory WHERE {where} ORDER BY (mobile_phone != '') DESC, (email != '') DESC, (phone != '') DESC, company_name ASC LIMIT ? OFFSET ?",
                tuple(params + [pp, offset]),
            ).fetchall()
        ]
        summary_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_companies,
                COUNT(DISTINCT sector_slug) AS sectors_covered,
                SUM(CASE WHEN TRIM(COALESCE(phone,'')) != '' OR TRIM(COALESCE(mobile_phone,'')) != '' THEN 1 ELSE 0 END) AS with_phone_count,
                SUM(CASE WHEN TRIM(COALESCE(mobile_phone,'')) != '' THEN 1 ELSE 0 END) AS with_mobile_count,
                SUM(CASE WHEN contact_id IS NOT NULL THEN 1 ELSE 0 END) AS in_crm_count
            FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ?
            """,
            (ws_id,),
        ).fetchone()
        breakdown = [
            dict(r)
            for r in conn.execute(
                """
                SELECT sector_slug, sector_label, COUNT(*) AS count
                FROM b2b_directory
                WHERE COALESCE(workspace_id, 1) = ?
                GROUP BY sector_slug, sector_label
                ORDER BY count DESC, sector_label ASC
                """,
                (ws_id,),
            ).fetchall()
        ]

    return {
        "ok": True,
        "items": rows,
        "total": total,
        "page": pg,
        "per_page": pp,
        "pages": max(1, (total + pp - 1) // pp),
        "summary": {
            "total_companies": int(summary_row["total_companies"] or 0),
            "sectors_covered": int(summary_row["sectors_covered"] or 0),
            "with_phone_count": int(summary_row["with_phone_count"] or 0),
            "with_mobile_count": int(summary_row["with_mobile_count"] or 0),
            "in_crm_count": int(summary_row["in_crm_count"] or 0),
        },
        "sectors_breakdown": breakdown,
    }


def sync_directory_to_crm(
    workspace_id: int = 1,
    entry_ids: Optional[List[int]] = None,
    sector_slug: str = "",
    limit: int = 200,
) -> Dict[str, Any]:
    ensure_goafrica_seeded(workspace_id)
    ws_id = int(workspace_id or 1)
    lim = max(1, min(500, int(limit or 200)))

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
        elif sector_slug:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ? AND sector_slug = ? LIMIT ?",
                    (ws_id, sector_slug.strip(), lim),
                ).fetchall()
            ]
        else:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM b2b_directory WHERE COALESCE(workspace_id, 1) = ? LIMIT ?",
                    (ws_id, lim),
                ).fetchall()
            ]

    if not rows:
        return {"ok": False, "error": "Aucune entreprise trouvée à importer."}

    now = _now()
    total_inserted = total_updated = 0
    for r in rows:
        name = (r.get("company_name") or "").strip()
        phone = (r.get("mobile_phone") or r.get("phone") or "").strip()
        email = (r.get("email") or "").strip().lower()
        if not email or "@" not in email:
            digits = re.sub(r"\D+", "", phone)
            slug_n = re.sub(r"[^a-z0-9]+", ".", name.lower()).strip(".")[:28] or "biz"
            email = f"{slug_n}.{digits[-4:] if digits else r['id']}@radar.local"
        sec_lbl = r.get("sector_label") or r.get("sector_slug") or "B2B"
        tag_str = f"Annuaire GoAfrica, Secteur: {sec_lbl}"
        res = db.upsert_contacts(
            records=[{
                "email": email,
                "full_name": name,
                "company": name,
                "phone": phone,
                "website": r.get("website") or "",
                "country": "Togo",
                "industry": sec_lbl,
                "notes": f"Secteur : {sec_lbl} | Adresse : {r.get('address') or r.get('city') or 'Lomé'} | Source : GoAfricaOnline Togo ({r.get('profile_url') or ''})",
                "status": "new",
            }],
            source_type="goafrica",
            source_name=f"Annuaire GoAfrica ({sec_lbl})",
            source_ref=r.get("sector_slug") or "goafrica",
            extra_tag=tag_str,
            workspace_id=ws_id,
        )
        total_inserted += int(res.get("inserted", 0))
        total_updated += int(res.get("updated", 0))
        with db.get_conn() as conn:
            c_row = conn.execute("SELECT id FROM contacts WHERE email = ?", (email,)).fetchone()
            if c_row:
                cid = int(c_row["id"])
                conn.execute(
                    "UPDATE contacts SET lead_score = MAX(lead_score, 68), country = COALESCE(NULLIF(TRIM(country), ''), 'Togo'), industry = COALESCE(NULLIF(TRIM(industry), ''), ?), workspace_id = ?, updated_at = ? WHERE id = ?",
                    (sec_lbl, ws_id, now, cid),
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
