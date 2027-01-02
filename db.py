import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if os.environ.get("CONTACTSHUB_DATA_DIR"):
    DATA_DIR = os.environ["CONTACTSHUB_DATA_DIR"]
elif os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"):
    DATA_DIR = "/tmp/contactshub"
else:
    DATA_DIR = BASE_DIR
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "contacts.db")
SECRETS_PATH = os.path.join(DATA_DIR, ".contactshub_secrets.json")


def _load_local_secrets() -> Dict[str, str]:
    try:
        if os.path.isfile(SECRETS_PATH):
            with open(SECRETS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return {str(k): str(v) for k, v in data.items() if v}
    except Exception:
        pass
    return {}


def _save_local_secrets(data: Dict[str, str]) -> None:
    tmp_path = SECRETS_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    os.replace(tmp_path, SECRETS_PATH)


def get_or_create_local_secret(name: str, env_var: str = "", legacy_db_key: str = "") -> str:
    if env_var:
        env_val = os.environ.get(env_var, "").strip()
        if env_val:
            return env_val
    store = _load_local_secrets()
    if store.get(name):
        return store[name]
    val = ""
    if legacy_db_key:
        try:
            with get_conn() as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (legacy_db_key,)).fetchone()
                if row and row["value"]:
                    val = str(row["value"]).strip()
                    # Migrate out of contacts.db so DB backups never leak keys
                    conn.execute("DELETE FROM app_settings WHERE key = ?", (legacy_db_key,))
        except Exception:
            pass
    if not val:
        val = secrets.token_hex(32)
    store[name] = val
    try:
        _save_local_secrets(store)
    except Exception:
        pass
    return val


def get_wa_bridge_secret() -> str:
    return get_or_create_local_secret("wa_bridge_secret", env_var="WA_BRIDGE_SECRET")


# ---------------- SECRET ENCRYPTION AT REST (STDLIB AUTHENTICATED CTR) ----------------

def _get_master_key() -> bytes:
    env_k = os.environ.get("CONTACTSHUB_MASTER_KEY", "").strip()
    if env_k:
        return hashlib.sha256(env_k.encode("utf-8")).digest()
    hex_key = get_or_create_local_secret("master_enc_key", legacy_db_key="master_enc_key")
    try:
        raw = bytes.fromhex(hex_key)
        if len(raw) == 32:
            return raw
    except ValueError:
        pass
    return hashlib.sha256(hex_key.encode("utf-8")).digest()


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    if plaintext.startswith("enc1:"):
        return plaintext
    key = _get_master_key()
    nonce = secrets.token_bytes(16)
    pt = plaintext.encode("utf-8")
    ks = _keystream(key, nonce, len(pt))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    mac = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
    token = base64.urlsafe_b64encode(nonce + mac + ct).decode("ascii")
    return f"enc1:{token}"


def decrypt_secret(stored: str) -> str:
    if not stored:
        return ""
    if not stored.startswith("enc1:"):
        return stored  # Backward compatibility with legacy plaintext
    try:
        raw = base64.urlsafe_b64decode(stored[5:].encode("ascii"))
        nonce, mac, ct = raw[:16], raw[16:32], raw[32:]
        key = _get_master_key()
        expected_mac = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(mac, expected_mac):
            return ""
        ks = _keystream(key, nonce, len(ct))
        pt = bytes(a ^ b for a, b in zip(ct, ks))
        return pt.decode("utf-8")
    except Exception:
        return ""

SYNTHETIC_EMAIL_DOMAINS = (
    "@whatsapp.local", "@booking.local", "@radar.local", "@catalog.local",
)
SYNTHETIC_EMAIL_SUFFIXES = (
    ".local",
    "@s.whatsapp.net",
    "@c.us",
    "@g.us",
    "@lid",
    "@newsletter",
    "@whatsapp.local",
    "@booking.local",
    "@radar.local",
    "@catalog.local",
)
INVALID_EMAIL_TLDS = {
    "local", "csv", "xlsx", "xls", "docx", "doc", "pdf", "db",
    "png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "txt",
    "html", "htm", "js", "css", "zip", "json", "mp3", "mp4", "vcf",
}
FAKE_COMPANY_NAMES = {
    "whatsapp", "s.whatsapp", "whatsapp.net", "gmail", "googlemail",
    "yahoo", "hotmail", "outlook", "live", "msn", "icloud",
    "orange", "wanadoo", "free", "sfr", "laposte", "gmx", "aol",
    "protonmail", "proton", "catalog", "booking", "radar",
}
GLUED_EMAIL_PROVIDER_DOMAINS = (
    "yahoo.co.uk", "googlemail.com", "protonmail.com",
    "hotmail.com", "hotmail.fr", "outlook.com", "outlook.fr",
    "wanadoo.fr", "laposte.net", "gmail.com", "yahoo.fr", "yahoo.com",
    "icloud.com", "orange.fr", "proton.me", "yandex.com",
    "live.com", "live.fr", "free.fr", "ymail.com", "mail.com",
    "zoho.com", "gmx.com", "gmx.fr", "sfr.fr", "msn.com", "aol.com",
)
_CORP_GLUED_DOMAIN_RE = re.compile(
    r"^([a-z0-9][a-z0-9.\-]*\.(?:com|fr|net|org|tg|ci|bj|sn|ml|bf|cm|ga|ma|tn|dz|be|ch|ca|uk|de|es|it|africa|io|co|biz|info))"
    r"(?:pccontacts|pcliste|pclisete|pcbase|pcbenin|particuliers|pcentreprise|contacts|liste|base|benin|togo|csv|xlsx)"
    r"[a-z0-9.\-]*$"
)
_EMAIL_SHAPE_RE = re.compile(
    r"^[a-z0-9._%+\-]+@[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?)+$"
)

GENERIC_PREFIXES = {
    "noreply", "no-reply", "no_reply", "donotreply", "do-not-reply",
    "info", "infos", "contact", "contacts", "support", "help", "aide",
    "admin", "administrator", "administrateur", "adm", "adv", "administration",
    "webmaster", "postmaster",
    "sales", "commercial", "ventes", "hello", "bonjour", "salut",
    "newsletter", "news", "marketing", "communication", "press", "presse",
    "billing", "facturation", "compta", "comptabilite", "finance",
    "service", "services", "client", "clients", "rh", "hr", "jobs",
    "recrutement", "careers", "team", "equipe", "office", "direction",
    "accueil", "secretariat", "notifications", "alert", "alerts", "mailer",
}

PERSONAL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.fr", "yahoo.co.uk",
    "outlook.com", "outlook.fr", "hotmail.com", "hotmail.fr", "live.com",
    "live.fr", "msn.com", "icloud.com", "me.com", "mac.com",
    "orange.fr", "wanadoo.fr", "free.fr", "sfr.fr", "neuf.fr", "bbox.fr",
    "laposte.net", "proton.me", "protonmail.com", "gmx.com", "gmx.fr",
    "aol.com", "yandex.com", "mail.com", "zoho.com", "ymail.com",
}

VALID_STATUSES = {"new", "contacted", "client", "followup", "unsubscribed"}


def is_synthetic_email(email: str) -> bool:
    em = (email or "").strip().lower()
    return any(em.endswith(s) for s in SYNTHETIC_EMAIL_SUFFIXES)


def is_whatsapp_synthetic_email(email: str) -> bool:
    em = (email or "").strip().lower()
    return any(em.endswith(s) for s in ("@whatsapp.local", "@s.whatsapp.net", "@c.us", "@g.us", "@lid"))


def is_real_email(email: str) -> bool:
    em = (email or "").strip().lower()
    if not em or len(em) > 254 or is_synthetic_email(em):
        return False
    if not _EMAIL_SHAPE_RE.match(em):
        return False
    domain = em.split("@", 1)[1]
    tld = domain.rsplit(".", 1)[-1]
    if not (2 <= len(tld) <= 12) or not tld.isalpha():
        return False
    if tld in INVALID_EMAIL_TLDS:
        return False
    return True


def repair_glued_email(email: str) -> str:
    em = (email or "").strip().lower().strip(".,;:)>]\"' ")
    if not em or "@" not in em or is_synthetic_email(em):
        return em
    local, domain = em.split("@", 1)
    local = local.strip()
    domain = domain.strip().strip(".")
    if not local or not domain:
        return em
    # 1. Glued well-known webmail providers (e.g. gmail.compccontacts, yahoo.frpcbenin.csv)
    for prov in GLUED_EMAIL_PROVIDER_DOMAINS:
        if domain.startswith(prov) and len(domain) > len(prov) and domain[len(prov)] != ".":
            clean_prov = "gmail.com" if prov == "googlemail.com" else prov
            cand = f"{local}@{clean_prov}"
            if is_real_email(cand):
                return cand
    # 2. Trailing file extension glued cleanly after a real TLD (e.g. foo@bar.tg.csv)
    for ext in (".csv", ".xlsx", ".xls", ".docx", ".pdf", ".txt"):
        if domain.endswith(ext) and len(domain) > len(ext):
            cand_dom = domain[: -len(ext)].rstrip(".")
            cand = f"{local}@{cand_dom}"
            if is_real_email(cand):
                return cand
    # 3. Corporate domains with glued CSV export suffixes (e.g. .tgpccontacts, .frpcliste)
    m = _CORP_GLUED_DOMAIN_RE.match(domain)
    if m:
        cand = f"{local}@{m.group(1)}"
        if is_real_email(cand):
            return cand
    return f"{local}@{domain}"


def sanitize_phone(phone: str, default_cc: str = "+228") -> str:
    raw = str(phone or "").strip()
    if not raw:
        return ""
    # Extract first plausible number when multiple are separated by / , ; | newline
    parts = [p.strip() for p in re.split(r"[/,;\|\n]+", raw) if re.sub(r"\D+", "", p)]
    candidates = parts or [raw]
    cc_clean = re.sub(r"[^\d+]", "", default_cc or "+228")
    if cc_clean and not cc_clean.startswith("+"):
        cc_clean = "+" + cc_clean
    for cand in candidates:
        digits = re.sub(r"\D+", "", cand)
        if digits.startswith("00"):
            digits = digits[2:]
        # Fix spurious leading '3' glued onto 11-digit Togo/Benin WhatsApp JIDs (12 digits total)
        if len(digits) == 12 and re.match(r"^3(228[279]\d{7}|229[4569]\d{7})$", digits):
            digits = digits[1:]
        if not (8 <= len(digits) <= 15):
            continue
        if len(digits) == 8 and digits[0] in "279" and cc_clean:
            return f"{cc_clean}{digits}"
        return f"+{digits}"
    return ""


def clean_contact_tags(tags: str) -> str:
    parts = [re.sub(r"\s+", " ", t.strip()) for t in str(tags or "").split(",") if t.strip()]
    if not parts:
        return ""
    # Deduplicate case-insensitively while preserving order
    deduped: List[str] = []
    seen = set()
    for p in parts:
        pl = p.lower()
        if pl not in seen:
            seen.add(pl)
            deduped.append(p)
    # Remove redundant truncated `Groupe: X` when `Groupe WA: X...` exists, and bare `Groupe WA` if specific group exists
    wa_group_bodies = [t[len("groupe wa:"):].strip().lower() for t in deduped if t.lower().startswith("groupe wa:")]
    has_named_wa_group = bool(wa_group_bodies)
    final: List[str] = []
    for t in deduped:
        tl = t.lower()
        if has_named_wa_group and tl == "groupe wa":
            continue
        if tl.startswith("groupe:"):
            body = tl[len("groupe:"):].strip()
            if body and any(wb.startswith(body) for wb in wa_group_bodies):
                continue
        final.append(t)
    return ", ".join(final)


def classify_email(email: str) -> str:
    em = (email or "").strip().lower()
    if "@" not in em:
        return "none"
    if is_whatsapp_synthetic_email(em):
        return "whatsapp"
    if is_synthetic_email(em) or not is_real_email(em):
        return "none"
    local, domain = em.split("@", 1)
    if local in GENERIC_PREFIXES or any(local.startswith(p + ".") or local.startswith(p + "-") for p in ("noreply", "no-reply", "support", "info", "contact", "adm", "adv", "admin")):
        return "generic"
    if domain in PERSONAL_DOMAINS:
        return "perso"
    return "pro"


def _sql_has_tag(tags_csv: Optional[str], wanted: Optional[str]) -> int:
    w = (wanted or "").strip().lower()
    if not w or not tags_csv:
        return 0
    return 1 if any(t.strip().lower() == w for t in str(tags_csv).split(",") if t.strip()) else 0


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """Open a configured SQLite connection, commit/rollback atomically, and always close."""
    conn = sqlite3.connect(DB_PATH, timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.create_function("HAS_TAG", 2, _sql_has_tag)
    try:
        conn.execute("PRAGMA busy_timeout = 20000")
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def get_app_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_app_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


def _resolve_rep_with_conn(conn: sqlite3.Connection, raw_rep: str, workspace_id: int = 1) -> str:
    """Resolve a ?rep= tracking parameter or display name to its canonical team username."""
    cleaned = (raw_rep or "").strip()[:60]
    if not cleaned:
        return ""
    if cleaned.lower() in ("non assigné", "non assigne"):
        return ""
    ws_id = int(workspace_id or 1)
    row = conn.execute(
        "SELECT username FROM users WHERE LOWER(TRIM(username)) = LOWER(?) AND COALESCE(workspace_id, 1) = ?",
        (cleaned, ws_id),
    ).fetchone()
    if row:
        return str(row["username"])
    row_global = conn.execute(
        "SELECT username FROM users WHERE LOWER(TRIM(username)) = LOWER(?) ORDER BY id ASC LIMIT 1",
        (cleaned,),
    ).fetchone()
    if row_global:
        return str(row_global["username"])
    row_disp = conn.execute(
        "SELECT username FROM users WHERE LOWER(TRIM(display_name)) = LOWER(?) AND COALESCE(workspace_id, 1) = ? ORDER BY id ASC LIMIT 1",
        (cleaned, ws_id),
    ).fetchone()
    if row_disp:
        return str(row_disp["username"])
    # Unambiguous first-name match (e.g. "Sylvestre" -> "sylvestre_k" or "admin")
    users = conn.execute(
        "SELECT username, display_name FROM users WHERE COALESCE(workspace_id, 1) = ?",
        (ws_id,),
    ).fetchall()
    matches = []
    target = cleaned.lower()
    for u in users:
        dn = (u["display_name"] or "").strip().lower()
        first = dn.split()[0] if dn else ""
        if first and first == target:
            matches.append(str(u["username"]))
    if len(matches) == 1:
        return matches[0]
    return cleaned.lower()


def resolve_rep_username(raw_rep: str, workspace_id: int = 1) -> str:
    """Resolve a ?rep= tracking parameter to its canonical team username (or clean slug)."""
    cleaned = (raw_rep or "").strip()[:60]
    if not cleaned:
        return ""
    with get_conn() as conn:
        return _resolve_rep_with_conn(conn, cleaned, workspace_id)


def reconcile_sales_attribution(
    workspace_id: Optional[int] = None,
    create_missing_payments: bool = True,
) -> Dict[str, Any]:
    """Normalize rep attributions across orders/tickets/payments and backfill missing payment rows."""
    now = datetime.now().isoformat(timespec="seconds")
    normalized_reps = 0
    linked_payments = 0
    created_payments = 0

    with get_conn() as conn:
        ws_filter = "1=1" if workspace_id is None else "COALESCE(workspace_id, 1) = ?"
        ws_params: Tuple[Any, ...] = () if workspace_id is None else (int(workspace_id or 1),)

        # 1. Normalize rep_username casing/display_name across catalog_orders, event_registrations, student_payments
        for tbl in ("catalog_orders", "student_payments"):
            rows = conn.execute(
                f"SELECT id, rep_username, COALESCE(workspace_id, 1) AS ws_id FROM {tbl} WHERE {ws_filter} AND TRIM(COALESCE(rep_username, '')) != ''",
                ws_params,
            ).fetchall()
            for r in rows:
                canon = _resolve_rep_with_conn(conn, r["rep_username"], int(r["ws_id"] or 1))
                if canon and canon != r["rep_username"]:
                    conn.execute(f"UPDATE {tbl} SET rep_username = ? WHERE id = ?", (canon, r["id"]))
                    normalized_reps += 1

        ev_rows = conn.execute(
            """
            SELECT er.id, er.rep_username, COALESCE(ve.workspace_id, 1) AS ws_id
            FROM event_registrations er
            JOIN vip_events ve ON ve.id = er.event_id
            WHERE TRIM(COALESCE(er.rep_username, '')) != ''
            """
            + ("" if workspace_id is None else " AND COALESCE(ve.workspace_id, 1) = ?"),
            ws_params,
        ).fetchall()
        for r in ev_rows:
            canon = _resolve_rep_with_conn(conn, r["rep_username"], int(r["ws_id"] or 1))
            if canon and canon != r["rep_username"]:
                conn.execute("UPDATE event_registrations SET rep_username = ? WHERE id = ?", (canon, r["id"]))
                normalized_reps += 1

        # 2. Link student_payments missing order_ref or rep_username back to catalog_orders / event_registrations
        orders = conn.execute(
            f"SELECT * FROM catalog_orders WHERE {ws_filter}",
            ws_params,
        ).fetchall()
        for co in orders:
            oref = (co["order_ref"] or "").strip()
            if not oref:
                continue
            co_rep = _resolve_rep_with_conn(conn, co["rep_username"] or "", int(co["workspace_id"] or 1))
            matched = conn.execute(
                """
                SELECT id, order_ref, rep_username
                FROM student_payments
                WHERE COALESCE(workspace_id, 1) = ?
                  AND (order_ref = ? OR course_name LIKE ? OR payment_ref = ? OR payment_ref LIKE ?)
                """,
                (int(co["workspace_id"] or 1), oref, f"%({oref})%", oref, f"%({oref})%"),
            ).fetchall()
            for sp in matched:
                new_oref = sp["order_ref"] or oref
                new_rep = sp["rep_username"] or co_rep
                if new_oref != (sp["order_ref"] or "") or new_rep != (sp["rep_username"] or ""):
                    conn.execute(
                        "UPDATE student_payments SET order_ref = ?, rep_username = ? WHERE id = ?",
                        (new_oref, new_rep, sp["id"]),
                    )
                    linked_payments += 1

        tickets = conn.execute(
            """
            SELECT er.*, COALESCE(ve.workspace_id, 1) AS ws_id, COALESCE(ve.title, 'Événement') AS ev_title,
                   COALESCE(ve.price, 10000) AS ev_price
            FROM event_registrations er
            JOIN vip_events ve ON ve.id = er.event_id
            """
            + ("" if workspace_id is None else " WHERE COALESCE(ve.workspace_id, 1) = ?"),
            ws_params,
        ).fetchall()
        for er in tickets:
            tcode = (er["ticket_code"] or "").strip()
            if not tcode:
                continue
            er_rep = _resolve_rep_with_conn(conn, er["rep_username"] or "", int(er["ws_id"] or 1))
            matched = conn.execute(
                """
                SELECT id, order_ref, rep_username
                FROM student_payments
                WHERE COALESCE(workspace_id, 1) = ?
                  AND (order_ref = ? OR notes LIKE ? OR payment_ref = ? OR payment_ref LIKE ?)
                """,
                (int(er["ws_id"] or 1), tcode, f"%{tcode}%", tcode, f"%({tcode})%"),
            ).fetchall()
            for sp in matched:
                new_oref = sp["order_ref"] or tcode
                new_rep = sp["rep_username"] or er_rep
                if new_oref != (sp["order_ref"] or "") or new_rep != (sp["rep_username"] or ""):
                    conn.execute(
                        "UPDATE student_payments SET order_ref = ?, rep_username = ? WHERE id = ?",
                        (new_oref, new_rep, sp["id"]),
                    )
                    linked_payments += 1

        # 3. Backfill missing student_payments for paid/delivered catalog orders & paid tickets
        if create_missing_payments:
            for co in orders:
                if (co["payment_status"] or "").strip().lower() not in ("paid", "delivered"):
                    continue
                amt = float(co["total_amount"] or 0.0)
                if amt <= 0:
                    continue
                oref = (co["order_ref"] or "").strip()
                o_ws = int(co["workspace_id"] or 1)
                exists = conn.execute(
                    """
                    SELECT id FROM student_payments
                    WHERE COALESCE(workspace_id, 1) = ?
                      AND (order_ref = ? OR course_name LIKE ? OR payment_ref = ? OR payment_ref LIKE ?)
                    LIMIT 1
                    """,
                    (o_ws, oref, f"%({oref})%", oref, f"%({oref})%"),
                ).fetchone()
                if exists:
                    continue
                co_rep = _resolve_rep_with_conn(conn, co["rep_username"] or "", o_ws)
                rnum = f"REC-CAT-{oref}"
                if conn.execute("SELECT id FROM student_payments WHERE receipt_num = ?", (rnum,)).fetchone():
                    rnum = f"REC-CAT-{oref}-{secrets.token_hex(2).upper()}"
                paid_dt = ((co["created_at"] or now)[:10]) or now[:10]
                conn.execute(
                    """
                    INSERT INTO student_payments (
                        receipt_num, contact_id, student_name, student_phone, student_email,
                        course_name, total_fee, amount_paid, payment_method, payment_ref,
                        notes, rep_username, order_ref, workspace_id, paid_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rnum,
                        co["contact_id"],
                        co["customer_name"],
                        co["customer_phone"] or "",
                        co["customer_email"] or "",
                        f"{co['item_title']} ({oref})",
                        amt,
                        amt,
                        co["payment_method"] or "TMoney",
                        oref,
                        f"Catalogue MSF ({co['item_format']}) x{co['quantity']}",
                        co_rep,
                        oref,
                        o_ws,
                        paid_dt,
                        co["created_at"] or now,
                    ),
                )
                created_payments += 1

            for er in tickets:
                if (er["payment_status"] or "").strip().lower() != "paid":
                    continue
                amt = float(er["amount_paid"] or er["ticket_price"] or er["ev_price"] or 0.0)
                if amt <= 0:
                    continue
                tcode = (er["ticket_code"] or "").strip()
                e_ws = int(er["ws_id"] or 1)
                exists = conn.execute(
                    """
                    SELECT id FROM student_payments
                    WHERE COALESCE(workspace_id, 1) = ?
                      AND (order_ref = ? OR notes LIKE ? OR payment_ref = ? OR payment_ref LIKE ?)
                    LIMIT 1
                    """,
                    (e_ws, tcode, f"%{tcode}%", tcode, f"%({tcode})%"),
                ).fetchone()
                if exists:
                    continue
                er_rep = _resolve_rep_with_conn(conn, er["rep_username"] or "", e_ws)
                rnum = f"REC-EVT-{tcode}"
                if conn.execute("SELECT id FROM student_payments WHERE receipt_num = ?", (rnum,)).fetchone():
                    rnum = f"REC-EVT-{tcode}-{secrets.token_hex(2).upper()}"
                paid_dt = ((er["created_at"] or now)[:10]) or now[:10]
                conn.execute(
                    """
                    INSERT INTO student_payments (
                        receipt_num, contact_id, student_name, student_phone, student_email,
                        course_name, total_fee, amount_paid, payment_method, payment_ref,
                        notes, rep_username, order_ref, workspace_id, paid_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rnum,
                        er["contact_id"],
                        er["full_name"],
                        er["phone"] or "",
                        er["email"] or "",
                        f"{er['ev_title']} ({tcode})",
                        amt,
                        amt,
                        er["payment_method"] or "TMoney",
                        tcode,
                        f"Pass {tcode}",
                        er_rep,
                        tcode,
                        e_ws,
                        paid_dt,
                        er["created_at"] or now,
                    ),
                )
                created_payments += 1

    return {
        "ok": True,
        "normalized_reps": normalized_reps,
        "linked_payments": linked_payments,
        "created_payments": created_payments,
    }


def create_hot_backup(dest_path: str) -> str:
    """Create a transactionally consistent SQLite hot backup (safe under WAL mode)."""
    dest_abs = os.path.abspath(dest_path)
    os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
    with get_conn() as src:
        dst = sqlite3.connect(dest_abs)
        try:
            src.backup(dst)
        finally:
            dst.close()
    backups_dir = os.path.abspath(os.path.join(DATA_DIR, "backups"))
    if dest_abs.startswith(backups_dir + os.sep):
        _prune_old_backups(keep=2)
    return dest_path


def _dir_size_and_count(path: str) -> Tuple[int, int]:
    total = 0
    count = 0
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                fp = os.path.join(root, name)
                try:
                    total += os.path.getsize(fp)
                    count += 1
                except OSError:
                    pass
    except OSError:
        pass
    return total, count


def check_db_write_health() -> Dict[str, Any]:
    """Probe SQLite write lockability, real filesystem write space, and volume breakdown."""
    sqlite_ok = False
    fs_ok = False
    db_error = ""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
        sqlite_ok = True
    except Exception as exc:
        db_error = f"{type(exc).__name__}: {exc}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass

    probe_path = os.path.join(DATA_DIR, f".write_probe_{os.getpid()}")
    try:
        with open(probe_path, "wb") as pf:
            pf.write(b"0" * 4096)
            pf.flush()
            os.fsync(pf.fileno())
        fs_ok = True
    except Exception as exc:
        err_fs = f"FS {type(exc).__name__}: {exc}"
        db_error = f"{db_error}; {err_fs}".strip("; ")
    finally:
        try:
            if os.path.exists(probe_path):
                os.remove(probe_path)
        except OSError:
            pass

    def _size_mb(path: str) -> float:
        try:
            return round(os.path.getsize(path) / (1024 * 1024), 3) if os.path.exists(path) else 0.0
        except OSError:
            return 0.0

    disk_free_mb = None
    disk_total_mb = None
    disk_used_mb = None
    try:
        du = shutil.disk_usage(DATA_DIR)
        disk_total_mb = round(du.total / (1024 * 1024), 2)
        disk_used_mb = round(du.used / (1024 * 1024), 2)
        disk_free_mb = round(du.free / (1024 * 1024), 2)
    except OSError:
        pass

    safe_names = {
        "backups", "imports_cache", "uploads", "ebooks", "wa_auth_info",
        "contacts.db", "contacts.db-wal", "contacts.db-shm", "bridge.log",
    }
    breakdown: List[Dict[str, Any]] = []
    try:
        for entry in os.listdir(DATA_DIR):
            if entry.startswith(".write_probe_"):
                continue
            ep = os.path.join(DATA_DIR, entry)
            if os.path.isdir(ep):
                sz, cnt = _dir_size_and_count(ep)
                label = entry if entry in safe_names else f"dir:{len(entry)}"
                breakdown.append({"name": label, "mb": round(sz / (1024 * 1024), 2), "files": cnt})
            elif os.path.isfile(ep):
                try:
                    sz = os.path.getsize(ep)
                except OSError:
                    sz = 0
                label = entry if entry in safe_names else f"file:{os.path.splitext(entry)[1] or 'bin'}"
                breakdown.append({"name": label, "mb": round(sz / (1024 * 1024), 2), "files": 1})
        breakdown.sort(key=lambda item: item["mb"], reverse=True)
        breakdown = breakdown[:10]
    except OSError:
        pass

    return {
        "db_writable": bool(sqlite_ok and fs_ok),
        "sqlite_lock_ok": sqlite_ok,
        "fs_writable": fs_ok,
        "db_error": db_error,
        "db_size_mb": _size_mb(DB_PATH),
        "wal_size_mb": _size_mb(DB_PATH + "-wal"),
        "disk_total_mb": disk_total_mb,
        "disk_used_mb": disk_used_mb,
        "disk_free_mb": disk_free_mb,
        "data_dir": DATA_DIR,
        "data_breakdown": breakdown,
    }


def _prune_old_backups(keep: int = 2) -> None:
    backups_dir = os.path.join(DATA_DIR, "backups")
    if not os.path.isdir(backups_dir):
        return
    try:
        files = [
            os.path.join(backups_dir, name)
            for name in os.listdir(backups_dir)
            if os.path.isfile(os.path.join(backups_dir, name))
        ]
        files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for old_path in files[keep:]:
            try:
                os.remove(old_path)
            except OSError:
                pass
    except OSError:
        pass


def _cleanup_data_dir() -> None:
    """Reclaim non-essential volume space (old backups, expired import caches, huge logs)."""
    low_space = False
    try:
        low_space = shutil.disk_usage(DATA_DIR).free < 100 * 1024 * 1024
    except OSError:
        pass
    _prune_old_backups(keep=1 if low_space else 2)

    imports_dir = os.path.join(DATA_DIR, "imports_cache")
    if os.path.isdir(imports_dir):
        now_ts = time.time()
        cutoff = now_ts if low_space else (now_ts - 86400)
        remaining: List[Tuple[str, float, int]] = []
        total_bytes = 0
        try:
            for root, _dirs, files in os.walk(imports_dir):
                for name in files:
                    fp = os.path.join(root, name)
                    try:
                        mtime = os.path.getmtime(fp)
                        size = os.path.getsize(fp)
                    except OSError:
                        continue
                    if mtime <= cutoff:
                        try:
                            os.remove(fp)
                        except OSError:
                            remaining.append((fp, mtime, size))
                            total_bytes += size
                    else:
                        remaining.append((fp, mtime, size))
                        total_bytes += size
            max_cache_bytes = 25 * 1024 * 1024
            if total_bytes > max_cache_bytes:
                remaining.sort(key=lambda item: item[1])
                for fp, _mtime, size in remaining:
                    if total_bytes <= max_cache_bytes:
                        break
                    try:
                        os.remove(fp)
                        total_bytes -= size
                    except OSError:
                        pass
        except OSError:
            pass

    log_path = os.path.join(DATA_DIR, "bridge.log")
    if os.path.isfile(log_path):
        try:
            if os.path.getsize(log_path) > 2 * 1024 * 1024:
                with open(log_path, "rb") as lf:
                    lf.seek(-256 * 1024, os.SEEK_END)
                    tail = lf.read()
                with open(log_path, "wb") as lf:
                    lf.write(tail)
        except OSError:
            pass


def init_db() -> None:
    _cleanup_data_dir()
    for suffix in ("", "-wal", "-shm"):
        p = DB_PATH + suffix
        if os.path.exists(p):
            try:
                os.chmod(p, 0o664)
            except OSError:
                pass
    with get_conn() as conn:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.OperationalError:
            try:
                conn.execute("PRAGMA journal_mode = DELETE")
            except sqlite3.Error:
                pass
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS contacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL,
                first_name TEXT DEFAULT '',
                last_name TEXT DEFAULT '',
                full_name TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                company TEXT DEFAULT '',
                role TEXT DEFAULT '',
                tags TEXT DEFAULT '',
                source_type TEXT DEFAULT 'manual',
                source_detail TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                status TEXT DEFAULT 'new',
                email_type TEXT DEFAULT 'unknown',
                mx_status TEXT DEFAULT 'unchecked',
                last_contacted_at TEXT DEFAULT '',
                lead_score INTEGER DEFAULT 0,
                website TEXT DEFAULT '',
                country TEXT DEFAULT '',
                industry TEXT DEFAULT '',
                company_desc TEXT DEFAULT '',
                deal_value REAL DEFAULT 0,
                workspace_id INTEGER NOT NULL DEFAULT 1,
                assigned_to TEXT DEFAULT '',
                referral_code TEXT DEFAULT '',
                referred_by TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, email)
            )
            """
        )
        # Safe migration for existing DBs
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(contacts)").fetchall()
        }
        migrations = [
            ("status", "TEXT DEFAULT 'new'"),
            ("email_type", "TEXT DEFAULT 'unknown'"),
            ("mx_status", "TEXT DEFAULT 'unchecked'"),
            ("last_contacted_at", "TEXT DEFAULT ''"),
            ("lead_score", "INTEGER DEFAULT 0"),
            ("website", "TEXT DEFAULT ''"),
            ("country", "TEXT DEFAULT ''"),
            ("industry", "TEXT DEFAULT ''"),
            ("company_desc", "TEXT DEFAULT ''"),
            ("deal_value", "REAL DEFAULT 0"),
            ("workspace_id", "INTEGER DEFAULT 1"),
            ("assigned_to", "TEXT DEFAULT ''"),
            ("referral_code", "TEXT DEFAULT ''"),
            ("referred_by", "TEXT DEFAULT ''"),
        ]
        for col, ddl in migrations:
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE contacts ADD COLUMN {col} {ddl}")
        conn.execute("UPDATE contacts SET workspace_id = 1 WHERE workspace_id IS NULL")
        conn.execute("UPDATE contacts SET deal_value = 0 WHERE deal_value IS NULL")

        # Rebuild contacts table if legacy schema enforced global UNIQUE(email) instead of UNIQUE(workspace_id, email)
        _c_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='contacts'"
        ).fetchone()
        _c_sql_norm = " ".join((_c_sql_row["sql"] or "").upper().split()) if _c_sql_row else ""
        if "EMAIL TEXT UNIQUE" in _c_sql_norm or (
            "UNIQUE(EMAIL)" in _c_sql_norm and "WORKSPACE_ID, EMAIL" not in _c_sql_norm
        ):
            _old_cols = {r["name"] for r in conn.execute("PRAGMA table_info(contacts)").fetchall()}
            conn.execute("ALTER TABLE contacts RENAME TO contacts_legacy_mt")
            conn.execute(
                """
                CREATE TABLE contacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL,
                    first_name TEXT DEFAULT '',
                    last_name TEXT DEFAULT '',
                    full_name TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    company TEXT DEFAULT '',
                    role TEXT DEFAULT '',
                    tags TEXT DEFAULT '',
                    source_type TEXT DEFAULT 'manual',
                    source_detail TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    status TEXT DEFAULT 'new',
                    email_type TEXT DEFAULT 'unknown',
                    mx_status TEXT DEFAULT 'unchecked',
                    last_contacted_at TEXT DEFAULT '',
                    lead_score INTEGER DEFAULT 0,
                    website TEXT DEFAULT '',
                    country TEXT DEFAULT '',
                    industry TEXT DEFAULT '',
                    company_desc TEXT DEFAULT '',
                    deal_value REAL DEFAULT 0,
                    workspace_id INTEGER NOT NULL DEFAULT 1,
                    assigned_to TEXT DEFAULT '',
                    referral_code TEXT DEFAULT '',
                    referred_by TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(workspace_id, email)
                )
                """
            )
            _all_c_cols = [
                "id", "email", "first_name", "last_name", "full_name", "phone",
                "company", "role", "tags", "source_type", "source_detail", "notes",
                "status", "email_type", "mx_status", "last_contacted_at", "lead_score",
                "website", "country", "industry", "company_desc", "deal_value",
                "workspace_id", "assigned_to", "referral_code", "referred_by",
                "created_at", "updated_at",
            ]
            _copy_cols = [c for c in _all_c_cols if c in _old_cols]
            _sel_exprs = [
                "COALESCE(workspace_id, 1)" if c == "workspace_id" else c
                for c in _copy_cols
            ]
            conn.execute(
                f"INSERT OR IGNORE INTO contacts ({', '.join(_copy_cols)}) "
                f"SELECT {', '.join(_sel_exprs)} FROM contacts_legacy_mt"
            )
            conn.execute("DROP TABLE contacts_legacy_mt")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_ws_email ON contacts(workspace_id, email)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS workspaces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                tagline TEXT DEFAULT 'CRM & Centralisation Email',
                logo_url TEXT DEFAULT '',
                primary_color TEXT DEFAULT '#2563eb',
                currency TEXT DEFAULT 'FCFA',
                email_signature TEXT DEFAULT '',
                public_base_url TEXT DEFAULT '',
                imap_host TEXT DEFAULT '',
                imap_port INTEGER DEFAULT 993,
                imap_username TEXT DEFAULT '',
                imap_password TEXT DEFAULT '',
                plan TEXT DEFAULT 'pro',
                onboarding_done INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        ws_cnt = conn.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0]
        if ws_cnt == 0:
            now_ws = datetime.now().isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO workspaces (
                    id, slug, name, tagline, logo_url, primary_color, currency,
                    email_signature, public_base_url, plan, onboarding_done, created_at
                ) VALUES (1, 'msf-academy', ?, ?, '', '#0077e6', 'FCFA', ?, '', 'enterprise', 0, ?)
                """,
                (
                    "MSF'S English Learning Academy",
                    "CRM, Inscriptions & Croissance",
                    "L'équipe MSF'S English Learning Academy\nLomé — Carrefour Adroukpapé, Avedji Limosine",
                    now_ws,
                ),
            )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS import_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_type TEXT NOT NULL,
                source_name TEXT NOT NULL,
                source_ref TEXT DEFAULT '',
                total_found INTEGER DEFAULT 0,
                inserted INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0,
                skipped INTEGER DEFAULT 0,
                workspace_id INTEGER DEFAULT 1,
                imported_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS email_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS watched_folders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT UNIQUE NOT NULL,
                tag TEXT DEFAULT '',
                mode TEXT DEFAULT 'structured',
                enabled INTEGER DEFAULT 1,
                last_scan_at TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS watched_file_state (
                file_path TEXT PRIMARY KEY,
                mtime REAL NOT NULL,
                imported_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS smtp_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                host TEXT DEFAULT '',
                port INTEGER DEFAULT 587,
                username TEXT DEFAULT '',
                password TEXT DEFAULT '',
                from_name TEXT DEFAULT '',
                use_tls INTEGER DEFAULT 1
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS smtp_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL,
                host TEXT NOT NULL,
                port INTEGER DEFAULT 587,
                username TEXT NOT NULL,
                password TEXT NOT NULL,
                from_name TEXT DEFAULT '',
                use_tls INTEGER DEFAULT 1,
                daily_limit INTEGER DEFAULT 100,
                sent_today INTEGER DEFAULT 0,
                last_sent_date TEXT DEFAULT '',
                enabled INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sequences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                status TEXT DEFAULT 'active',
                delay_min_sec INTEGER DEFAULT 20,
                delay_max_sec INTEGER DEFAULT 45,
                include_unsubscribe INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sequence_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sequence_id INTEGER NOT NULL,
                step_order INTEGER NOT NULL,
                delay_days INTEGER DEFAULT 0,
                subject TEXT NOT NULL,
                body TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sequence_enrollments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sequence_id INTEGER NOT NULL,
                contact_id INTEGER NOT NULL,
                current_step INTEGER DEFAULT 0,
                next_send_at TEXT NOT NULL,
                state TEXT DEFAULT 'active',
                last_error TEXT DEFAULT '',
                enrolled_at TEXT NOT NULL,
                UNIQUE(sequence_id, contact_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS email_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tracking_id TEXT UNIQUE NOT NULL,
                contact_id INTEGER,
                email TEXT NOT NULL,
                sequence_id INTEGER,
                step_order INTEGER DEFAULT 0,
                smtp_account_id INTEGER,
                subject TEXT DEFAULT '',
                status TEXT DEFAULT 'sent',
                opened_count INTEGER DEFAULT 0,
                opened_at TEXT DEFAULT '',
                sent_at TEXT NOT NULL,
                error TEXT DEFAULT '',
                workspace_id INTEGER DEFAULT 1
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS contact_activities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contact_id INTEGER NOT NULL,
                kind TEXT DEFAULT 'note',
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS contact_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contact_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                due_date TEXT NOT NULL,
                done INTEGER DEFAULT 0,
                workspace_id INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS smart_segments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                filters_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                display_name TEXT DEFAULT '',
                role TEXT DEFAULT 'admin',
                password_hash TEXT NOT NULL,
                workspace_id INTEGER NOT NULL DEFAULT 1,
                phone TEXT DEFAULT '',
                email TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(workspace_id, username)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT DEFAULT 'local',
                action TEXT NOT NULL,
                detail TEXT DEFAULT '',
                workspace_id INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsapp_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsapp_contacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER NOT NULL DEFAULT 1,
                jid TEXT NOT NULL,
                phone TEXT NOT NULL,
                name TEXT DEFAULT '',
                notify TEXT DEFAULT '',
                contact_id INTEGER,
                last_synced_at TEXT NOT NULL,
                UNIQUE(workspace_id, jid)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsapp_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                wa_msg_id TEXT UNIQUE NOT NULL,
                jid TEXT NOT NULL,
                phone TEXT NOT NULL,
                contact_id INTEGER,
                from_me INTEGER DEFAULT 0,
                body TEXT NOT NULL,
                push_name TEXT DEFAULT '',
                sent_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_wa_msg_phone ON whatsapp_messages(phone, sent_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_wa_msg_cid ON whatsapp_messages(contact_id, sent_at)")
        wm_cols = {r["name"] for r in conn.execute("PRAGMA table_info(whatsapp_messages)").fetchall()}
        if "media_url" not in wm_cols:
            conn.execute("ALTER TABLE whatsapp_messages ADD COLUMN media_url TEXT DEFAULT ''")
        if "media_type" not in wm_cols:
            conn.execute("ALTER TABLE whatsapp_messages ADD COLUMN media_type TEXT DEFAULT ''")

        # Social channels (Facebook Messenger/Lead Ads & TikTok Lead Gen/Bio)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS social_channels (
                platform TEXT PRIMARY KEY,
                page_id TEXT DEFAULT '',
                page_name TEXT DEFAULT '',
                access_token TEXT DEFAULT '',
                verify_token TEXT DEFAULT '',
                lead_tag TEXT DEFAULT '',
                bio_url TEXT DEFAULT '',
                auto_welcome_wa INTEGER DEFAULT 1,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS social_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT NOT NULL,
                external_id TEXT UNIQUE,
                sender_id TEXT NOT NULL,
                sender_name TEXT DEFAULT '',
                contact_id INTEGER,
                from_me INTEGER DEFAULT 0,
                body TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_social_msg_sender ON social_messages(platform, sender_id, sent_at)")

        # Multi-channel Social / SMS / Phone Script Templates Library
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS social_post_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Rentrée 11 Janv. 2027',
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                cta_url TEXT NOT NULL DEFAULT '',
                hashtags TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_social_post_tpl_channel ON social_post_templates(channel)")

        # Targeted WhatsApp Broadcasts
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wa_broadcasts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                message_tpl TEXT NOT NULL,
                filter_json TEXT DEFAULT '{}',
                delay_min_sec INTEGER DEFAULT 18,
                delay_max_sec INTEGER DEFAULT 40,
                status TEXT DEFAULT 'pending',
                total_count INTEGER DEFAULT 0,
                sent_count INTEGER DEFAULT 0,
                failed_count INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                completed_at TEXT DEFAULT ''
            )
            """
        )
        wb_cols = {r["name"] for r in conn.execute("PRAGMA table_info(wa_broadcasts)").fetchall()}
        if "workspace_id" not in wb_cols:
            conn.execute("ALTER TABLE wa_broadcasts ADD COLUMN workspace_id INTEGER DEFAULT 1")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wa_broadcast_recipients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                broadcast_id INTEGER NOT NULL,
                contact_id INTEGER,
                phone TEXT NOT NULL,
                full_name TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                error TEXT DEFAULT '',
                sent_at TEXT DEFAULT ''
            )
            """
        )

        # Student Payments & Receipts (TMoney / Flooz / Cash / Bank)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS student_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                receipt_num TEXT UNIQUE NOT NULL,
                contact_id INTEGER,
                student_name TEXT NOT NULL,
                student_phone TEXT DEFAULT '',
                student_email TEXT DEFAULT '',
                course_name TEXT NOT NULL,
                total_fee REAL DEFAULT 0,
                amount_paid REAL NOT NULL,
                payment_method TEXT DEFAULT 'TMoney',
                payment_ref TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                workspace_id INTEGER DEFAULT 1,
                paid_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        sp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(student_payments)").fetchall()}
        if "rep_username" not in sp_cols:
            conn.execute("ALTER TABLE student_payments ADD COLUMN rep_username TEXT DEFAULT ''")
        if "order_ref" not in sp_cols:
            conn.execute("ALTER TABLE student_payments ADD COLUMN order_ref TEXT DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_rep ON student_payments(rep_username)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_order_ref ON student_payments(order_ref)")

        # Appointments & Placement Tests (RDV)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_ref TEXT UNIQUE NOT NULL,
                contact_id INTEGER,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT DEFAULT '',
                topic TEXT DEFAULT 'Test de niveau gratuit',
                mode TEXT DEFAULT 'Présentiel',
                appointment_date TEXT NOT NULL,
                appointment_time TEXT NOT NULL,
                status TEXT DEFAULT 'confirmed',
                notes TEXT DEFAULT '',
                workspace_id INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_appt_date ON appointments(appointment_date, appointment_time)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lead_forms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                subtitle TEXT DEFAULT '',
                cta_text TEXT DEFAULT 'Recevoir mon accès gratuit',
                tag TEXT DEFAULT 'Lead Chaud',
                redirect_url TEXT DEFAULT '',
                form_kind TEXT DEFAULT 'simple',
                config_json TEXT DEFAULT '{}',
                submissions_count INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        lf_cols = {r["name"] for r in conn.execute("PRAGMA table_info(lead_forms)").fetchall()}
        if "form_kind" not in lf_cols:
            conn.execute("ALTER TABLE lead_forms ADD COLUMN form_kind TEXT DEFAULT 'simple'")
        if "config_json" not in lf_cols:
            conn.execute("ALTER TABLE lead_forms ADD COLUMN config_json TEXT DEFAULT '{}'")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS form_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                form_id INTEGER NOT NULL,
                contact_id INTEGER,
                dossier_num TEXT DEFAULT '',
                full_name TEXT DEFAULT '',
                email TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                session_choice TEXT DEFAULT '',
                level_choice TEXT DEFAULT '',
                payment_plan TEXT DEFAULT '',
                payment_method TEXT DEFAULT '',
                payment_ref TEXT DEFAULT '',
                data_json TEXT DEFAULT '{}',
                submitted_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tracked_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                target_url TEXT NOT NULL,
                clicks_count INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS click_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                link_id INTEGER NOT NULL,
                contact_id INTEGER,
                clicked_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wa_agent_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                contact_id INTEGER,
                phone TEXT DEFAULT '',
                jid TEXT DEFAULT '',
                push_name TEXT DEFAULT '',
                incoming_text TEXT NOT NULL,
                detected_intent TEXT DEFAULT 'general',
                confidence INTEGER DEFAULT 70,
                reply_text TEXT DEFAULT '',
                mode TEXT DEFAULT 'copilot',
                status TEXT DEFAULT 'draft',
                created_at TEXT NOT NULL,
                handled_at TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_wa_agent_logs_status ON wa_agent_logs(status, created_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS team_ops_members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                user_username TEXT DEFAULT '',
                full_name TEXT NOT NULL,
                role_key TEXT DEFAULT 'custom',
                role_title TEXT DEFAULT '',
                mission TEXT DEFAULT '',
                territory TEXT DEFAULT '',
                priority_offers TEXT DEFAULT '',
                daily_tasks_json TEXT DEFAULT '[]',
                kpi_targets TEXT DEFAULT '',
                commission_rule TEXT DEFAULT '',
                email TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                channels TEXT DEFAULT 'both',
                report_token TEXT UNIQUE NOT NULL,
                is_director INTEGER DEFAULT 0,
                is_active INTEGER DEFAULT 1,
                sort_order INTEGER DEFAULT 50,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_team_ops_members_ws ON team_ops_members(workspace_id, is_active, sort_order)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS team_ops_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                member_id INTEGER NOT NULL,
                report_date TEXT NOT NULL,
                completed_tasks_json TEXT DEFAULT '[]',
                total_tasks_count INTEGER DEFAULT 0,
                completed_tasks_count INTEGER DEFAULT 0,
                contacts_made INTEGER DEFAULT 0,
                rdv_booked INTEGER DEFAULT 0,
                sales_closed INTEGER DEFAULT 0,
                revenue_declared REAL DEFAULT 0,
                cash_receipts_12b INTEGER DEFAULT 0,
                cash_amount REAL DEFAULT 0,
                mobile_money_amount REAL DEFAULT 0,
                highlights TEXT DEFAULT '',
                blockers TEXT DEFAULT '',
                tomorrow_priority TEXT DEFAULT '',
                submitted_at TEXT NOT NULL,
                UNIQUE(member_id, report_date)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_team_ops_reports_date ON team_ops_reports(workspace_id, report_date)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS team_ops_dispatch_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                member_id INTEGER NOT NULL,
                dispatch_date TEXT NOT NULL,
                kind TEXT NOT NULL,
                wa_status TEXT DEFAULT 'skipped',
                email_status TEXT DEFAULT 'skipped',
                error_detail TEXT DEFAULT '',
                sent_at TEXT NOT NULL,
                UNIQUE(workspace_id, member_id, dispatch_date, kind)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_team_ops_dispatch_date ON team_ops_dispatch_log(workspace_id, dispatch_date, kind)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS autonomy_system_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                category TEXT NOT NULL,
                severity TEXT DEFAULT 'info',
                title TEXT NOT NULL,
                detail TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_autonomy_events_ws ON autonomy_system_events(workspace_id, category, created_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS unpaid_reminder_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                student_key TEXT NOT NULL,
                student_name TEXT NOT NULL,
                course_name TEXT NOT NULL,
                remaining_balance REAL DEFAULT 0,
                wa_status TEXT DEFAULT 'skipped',
                email_status TEXT DEFAULT 'skipped',
                error_detail TEXT DEFAULT '',
                sent_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_unpaid_rem_key ON unpaid_reminder_logs(workspace_id, student_key, sent_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS finance_expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                expense_date TEXT NOT NULL,
                category TEXT NOT NULL,
                center TEXT DEFAULT 'Global',
                label TEXT NOT NULL,
                amount REAL NOT NULL,
                payment_method TEXT DEFAULT 'Espèces',
                receipt_ref TEXT DEFAULT '',
                approved_by TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_finance_expenses_ws ON finance_expenses(workspace_id, expense_date)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payroll_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                month_ym TEXT NOT NULL,
                member_id INTEGER,
                rep_username TEXT DEFAULT '',
                full_name TEXT NOT NULL,
                role_title TEXT DEFAULT '',
                base_salary REAL DEFAULT 0,
                sales_revenue REAL DEFAULT 0,
                commission_amount REAL DEFAULT 0,
                bonus_amount REAL DEFAULT 0,
                deductions REAL DEFAULT 0,
                net_payable REAL DEFAULT 0,
                status TEXT DEFAULT 'draft',
                paid_at TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, month_ym, full_name)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS inventory_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                sku TEXT NOT NULL,
                name TEXT NOT NULL,
                category TEXT DEFAULT 'Livre',
                unit_price REAL DEFAULT 0,
                unit_cost REAL DEFAULT 0,
                stock_avedji INTEGER DEFAULT 0,
                stock_agoe INTEGER DEFAULT 0,
                low_stock_threshold INTEGER DEFAULT 10,
                is_active INTEGER DEFAULT 1,
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, sku)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS inventory_movements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                item_id INTEGER NOT NULL,
                movement_type TEXT NOT NULL,
                center TEXT DEFAULT 'Avédji',
                rep_username TEXT DEFAULT '',
                quantity INTEGER NOT NULL,
                unit_value REAL DEFAULT 0,
                reference TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_inv_moves_ws ON inventory_movements(workspace_id, item_id, created_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_gateway_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                provider TEXT NOT NULL,
                order_ref TEXT DEFAULT '',
                tx_reference TEXT DEFAULT '',
                amount REAL NOT NULL,
                currency TEXT DEFAULT 'XOF',
                customer_name TEXT DEFAULT '',
                customer_phone TEXT DEFAULT '',
                customer_email TEXT DEFAULT '',
                description TEXT DEFAULT '',
                checkout_url TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                raw_response TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                paid_at TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pgw_sessions_ws ON payment_gateway_sessions(workspace_id, order_ref, created_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS academy_cohorts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                code TEXT NOT NULL,
                title TEXT NOT NULL,
                course_name TEXT NOT NULL,
                center TEXT DEFAULT 'Avédji',
                instructor_name TEXT DEFAULT '',
                schedule_label TEXT DEFAULT '',
                start_date TEXT DEFAULT '',
                end_date TEXT DEFAULT '',
                capacity INTEGER DEFAULT 30,
                tuition_fee REAL DEFAULT 0,
                status TEXT DEFAULT 'active',
                created_at TEXT NOT NULL,
                UNIQUE(workspace_id, code)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS academy_enrollments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                cohort_id INTEGER NOT NULL,
                contact_id INTEGER,
                student_name TEXT NOT NULL,
                student_phone TEXT DEFAULT '',
                student_email TEXT DEFAULT '',
                level_start TEXT DEFAULT 'A1',
                score_start REAL DEFAULT 0,
                level_end TEXT DEFAULT '',
                score_end REAL DEFAULT 0,
                status TEXT DEFAULT 'active',
                certificate_code TEXT DEFAULT '',
                certificate_issued_at TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                enrolled_at TEXT NOT NULL,
                UNIQUE(cohort_id, student_name, student_phone)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_acad_enroll_cohort ON academy_enrollments(workspace_id, cohort_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_acad_cert_code ON academy_enrollments(certificate_code)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS academy_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                cohort_id INTEGER NOT NULL,
                session_date TEXT NOT NULL,
                topic TEXT NOT NULL,
                instructor_name TEXT DEFAULT '',
                checkin_token TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_acad_sess_cohort ON academy_sessions(workspace_id, cohort_id, session_date)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS academy_attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                session_id INTEGER NOT NULL,
                enrollment_id INTEGER NOT NULL,
                status TEXT DEFAULT 'present',
                checked_in_at TEXT NOT NULL,
                notes TEXT DEFAULT '',
                UNIQUE(session_id, enrollment_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS governance_sops (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                code TEXT NOT NULL,
                title TEXT NOT NULL,
                owner_role TEXT DEFAULT '',
                category TEXT DEFAULT 'Opérations',
                delegation_limit_fcfa REAL DEFAULT 0,
                rules_text TEXT NOT NULL,
                is_active INTEGER DEFAULT 1,
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, code)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS governance_approvals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                requester_name TEXT NOT NULL,
                requester_role TEXT DEFAULT '',
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                amount REAL DEFAULT 0,
                center TEXT DEFAULT 'Global',
                justification TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                decided_by TEXT DEFAULT '',
                decision_note TEXT DEFAULT '',
                auto_logged_expense_id INTEGER,
                created_at TEXT NOT NULL,
                decided_at TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gov_approvals_ws ON governance_approvals(workspace_id, status, created_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS hr_team_attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                member_id INTEGER,
                full_name TEXT NOT NULL,
                work_date TEXT NOT NULL,
                check_in_time TEXT DEFAULT '',
                check_out_time TEXT DEFAULT '',
                location TEXT DEFAULT 'Avédji',
                status TEXT DEFAULT 'present',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(workspace_id, full_name, work_date)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_hr_att_date ON hr_team_attendance(workspace_id, work_date)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS hr_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                full_name TEXT NOT NULL,
                phone TEXT DEFAULT '',
                email TEXT DEFAULT '',
                target_role TEXT DEFAULT 'Commercial Terrain',
                zone TEXT DEFAULT 'Lomé',
                experience_summary TEXT DEFAULT '',
                stage TEXT DEFAULT 'new',
                score INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_hr_cand_ws ON hr_candidates(workspace_id, stage, created_at)"
        )

        # Seed default WhatsApp templates & English test capture form
        now_seed = datetime.now().isoformat(timespec="seconds")
        if conn.execute("SELECT COUNT(*) FROM whatsapp_templates").fetchone()[0] == 0:
            wa_defaults = [
                (
                    "Test de niveau d'anglais gratuit (Particuliers)",
                    "Bonjour {prenom} 👋\nNous lançons une nouvelle session de formation en anglais (en présentiel et en ligne).\nSouhaitez-vous faire notre test de niveau gratuit (2 min) pour recevoir le programme adapté à votre objectif ?",
                ),
                (
                    "Offre Anglais Pro Entreprises (B2B)",
                    "Bonjour {prenom},\nNous accompagnons les équipes de {entreprise} pour maîtriser l'anglais professionnel (réunions, emails, TOEIC/Business English).\nPuis-je vous envoyer notre plaquette entreprise ici sur WhatsApp ?",
                ),
                (
                    "Relance rapide après email",
                    "Bonjour {prenom} 👋 Je viens de vous envoyer un email concernant notre prochaine rentrée d'anglais. Avez-vous des questions sur les horaires ou les tarifs ?",
                ),
            ]
            for wname, wbody in wa_defaults:
                conn.execute(
                    "INSERT INTO whatsapp_templates (name, body, created_at) VALUES (?, ?, ?)",
                    (wname, wbody, now_seed),
                )

        if conn.execute("SELECT COUNT(*) FROM lead_forms").fetchone()[0] == 0:
            conn.execute(
                """
                INSERT INTO lead_forms (slug, title, subtitle, cta_text, tag, redirect_url, form_kind, config_json, submissions_count, created_at)
                VALUES (?, ?, ?, ?, ?, '', 'simple', '{}', 0, ?)
                """,
                (
                    "test-anglais-gratuit",
                    "Évaluez votre niveau d'anglais gratuitement",
                    "Laissez vos coordonnées pour recevoir votre test de niveau rapide et découvrir le programme adapté à vos objectifs (Pro, Étudiant, IELTS/TOEFL).",
                    "Recevoir mon test gratuit",
                    "Lead Chaud, Test Anglais",
                    now_seed,
                ),
            )

        # Seed MSF'S English Learning Academy full registration form if not present
        import json as _json
        msf_row = conn.execute(
            "SELECT id, title, subtitle, config_json FROM lead_forms WHERE slug = 'msf-rentree-dec-2026'"
        ).fetchone()
        msf_flyer_url = "/static/flyers/formation-anglais-pratique-dec2026.jpg"
        msf_default_title = "Formation Anglais Pratique — Rentrée 12 Déc. 2026"
        msf_default_sub = (
            "Une méthode communicative pour tous les niveaux pour améliorer votre anglais au quotidien, "
            "développer votre aisance à l'oral et à l'écrit."
        )
        msf_cfg = {
            "org_name": "MSF'S English Learning Academy",
            "badge": "Rentrée le 12 Décembre 2026",
            "location": "Lomé — Carrefour Adroukpapé à Avedji Limosine en allant vers Opéra",
            "primary_color": "#0077e6",
            "whatsapp_number": "+228 98 06 89 85",
            "website": "msfenglishlearningacademy.com",
            "flyer_url": msf_flyer_url,
            "dossier_prefix": "MSF-2026",
            "tuition_fee": "30 000 FCFA",
            "registration_fee": "5 000 FCFA",
            "total_fee": "35 000 FCFA",
            "sessions": [
                "☀️ Session Matin (08h00 - 11h00)",
                "🌤️ Session Midi (12h30 - 14h00)",
                "🌙 Session Soir (18h30 - 20h00)",
            ],
            "levels": [
                "Débutant (A1)",
                "Élémentaire (A2)",
                "Intermédiaire (B1/B2)",
                "Avancé (C1)",
            ],
            "objectives": [
                "Communication & fluidité à l'oral",
                "Carrière & Anglais professionnel",
                "Préparation Examens (IELTS / TOEFL / TOEIC)",
                "Voyage & Études à l'étranger",
            ],
            "payment_methods": [
                "Espèces (sur place)",
                "Mixx by Yas (TMoney)",
                "Flooz (Moov Money)",
                "Virement",
            ],
            "custom_fields": [],
        }
        if not msf_row:
            conn.execute(
                """
                INSERT INTO lead_forms (slug, title, subtitle, cta_text, tag, redirect_url, form_kind, config_json, submissions_count, created_at)
                VALUES (?, ?, ?, ?, ?, '', 'training', ?, 0, ?)
                """,
                (
                    "msf-rentree-dec-2026",
                    msf_default_title,
                    msf_default_sub,
                    "✅ Valider mon inscription",
                    "MSF Rentrée Déc 2026, Inscrit Formation",
                    _json.dumps(msf_cfg, ensure_ascii=False),
                    now_seed,
                ),
            )
        else:
            try:
                cur_cfg = _json.loads(msf_row["config_json"] or "{}")
            except Exception:
                cur_cfg = {}
            cur_title = msf_row["title"] or ""
            cur_sub = msf_row["subtitle"] or ""
            cur_badge = cur_cfg.get("badge") or ""
            if not cur_cfg.get("flyer_url") or "5 Déc" in cur_title or "5 Déc" in cur_badge:
                new_title = msf_default_title if ("5 Déc" in cur_title or not cur_title) else cur_title
                new_sub = (
                    msf_default_sub
                    if (not cur_sub or "Formulaire officiel d'inscription à la Formation Standard" in cur_sub)
                    else cur_sub
                )
                if not cur_badge or "5 Déc" in cur_badge:
                    cur_cfg["badge"] = "Rentrée le 12 Décembre 2026"
                cur_cfg["whatsapp_number"] = cur_cfg.get("whatsapp_number") or "+228 98 06 89 85"
                cur_cfg["location"] = "Lomé — Carrefour Adroukpapé à Avedji Limosine en allant vers Opéra"
                cur_cfg["website"] = cur_cfg.get("website") or "msfenglishlearningacademy.com"
                cur_cfg["flyer_url"] = msf_flyer_url
                conn.execute(
                    "UPDATE lead_forms SET title = ?, subtitle = ?, config_json = ? WHERE id = ?",
                    (new_title, new_sub, _json.dumps(cur_cfg, ensure_ascii=False), msf_row["id"]),
                )

        # Seed official Workshop "Prenez de l'Avance sur 2027" — Session #2 (Sam. 26 & Dim. 27 Déc. 2026)
        s2_row = conn.execute(
            "SELECT id FROM lead_forms WHERE slug = 'avance-2027-session2'"
        ).fetchone()
        s2_title = "Prenez de l'Avance sur 2027 — Session #2 (Sam. 26 & Dim. 27 Déc. 2026)"
        s2_sub = (
            "Formation 100 % Gratuite · Frais d'inscription 2 000 F (Sam. 26 Matin) ou 5 000 F "
            "(Sam. 26 Pro + Networking / Dim. 27 Visio Direct). Reçu officiel 12B & Live App Cap 2027 inclus."
        )
        s2_cfg = {
            "org_name": "MSF GROUP",
            "badge": "Session #2 — Dernière de 2026 • Clôture Ven. 25 / Sam. 26 Déc. Soir",
            "location": "Salle ventilée Avédji Limousine (Face M. Thé), Lomé & 100 % En Direct Visio",
            "primary_color": "#006e89",
            "whatsapp_number": "+228 71 80 12 64",
            "website": "msfenglishlearningacademy.com",
            "flyer_url": "/static/flyers/workshop-avance-2027-s2-matin.jpg",
            "gallery_flyers": [
                {"label": "🌅 Sam. 26 Matin (2 000 F)", "url": "/static/flyers/workshop-avance-2027-s2-matin.jpg"},
                {"label": "💼 Sam. 26 Pro + Networking (5 000 F)", "url": "/static/flyers/workshop-avance-2027-s2-pro.jpg"},
                {"label": "🌐 Dim. 27 Visio Direct (5 000 F)", "url": "/static/flyers/workshop-avance-2027-s2-visio.jpg"},
            ],
            "dossier_prefix": "CAP27-S2",
            "tuition_fee": "FORMATION GRATUITE",
            "registration_fee": "2 000 F (Matin) · 5 000 F (Pro / Visio)",
            "total_fee": "2 000 F ou 5 000 F (Reçu officiel 12B)",
            "sessions": [
                "🌅 Samedi 26 Déc. (08h30–11h30) — Session #2 Matin (Avédji & En ligne) · 2 000 FCFA",
                "💼 Samedi 26 Déc. (14h30–17h30) — Édition Professionnels + 30 min Networking · 5 000 FCFA",
                "🌐 Dimanche 27 Déc. (16h30–19h00) — 100 % En Direct Visio (Togo · Bénin · Diaspora) · 5 000 FCFA",
            ],
            "levels": [
                "Étudiant / Jeune Diplômé",
                "Cadre / Manager / Salarié",
                "Entrepreneur / Dirigeant PME",
                "Diaspora / Autre",
            ],
            "objectives": [
                "Bilan vérité & lever mes freins",
                "Plan d'action 2027 chiffré & KPI",
                "Créer mon outil IA « MSF Cap 2027 » en direct",
                "Networking Cadres & Entrepreneurs PME",
            ],
            "payment_methods": [
                "Mixx by Yas (TMoney)",
                "Flooz (Moov Money)",
                "Espèces (sur place Avédji)",
            ],
            "custom_fields": [],
        }
        if not s2_row:
            conn.execute(
                """
                INSERT INTO lead_forms (slug, title, subtitle, cta_text, tag, redirect_url, form_kind, config_json, submissions_count, created_at)
                VALUES (?, ?, ?, ?, ?, '', 'training', ?, 0, ?)
                """,
                (
                    "avance-2027-session2",
                    s2_title,
                    s2_sub,
                    "✅ Valider mon inscription Session #2",
                    "Workshop Avance 2027 S2, Inscrit Atelier",
                    _json.dumps(s2_cfg, ensure_ascii=False),
                    now_seed,
                ),
            )

        s2_tpl_name = "🚀 Prenez de l'Avance sur 2027 — Session #2 (26 & 27 Déc.)"
        s2_wa_body = (
            "Bonjour {prenom} 👋\n\n"
            "🚀 *PRENEZ DE L'AVANCE SUR 2027 — SESSION #2 (Dernière de 2026)*\n"
            "🎓 *FORMATION GRATUITE* (Frais d'inscription & Reçu officiel 12B)\n\n"
            "Choisissez votre édition du week-end :\n"
            "• 🌅 *Sam. 26 Déc. (08h30–11h30)* — Session #2 Matin (Avédji & En ligne) : *2 000 FCFA*\n"
            "• 💼 *Sam. 26 Déc. (14h30–17h30)* — Édition Professionnels + 30 min Networking : *5 000 FCFA*\n"
            "• 🌐 *Dim. 27 Déc. (16h30–19h00)* — 100 % En Direct Visio (Togo · Bénin · Diaspora) : *5 000 FCFA*\n\n"
            "🎁 Inclus : Bilan Vérité, Plan 2027 chiffré & KPI, Live Build App « MSF Cap 2027 », Cahier Prompts IA & Pacte 2027.\n"
            "📍 Avédji Limousine (Face M. Thé), Lomé · 📞 +228 71 80 12 64\n\n"
            "📝 *Formulaire officiel d'inscription :*\n"
            "https://web-production-c827d2f7.up.railway.app/f/avance-2027-session2\n"
            "🎟️ *Page événement & 3 affiches :*\n"
            "https://web-production-c827d2f7.up.railway.app/event/workshop-avance-2027-s2"
        )
        if not conn.execute("SELECT id FROM whatsapp_templates WHERE name = ?", (s2_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO whatsapp_templates (name, body, created_at) VALUES (?, ?, ?)",
                (s2_tpl_name, s2_wa_body, now_seed),
            )
        s2_email_subject = "🚀 Session #2 (26 & 27 Déc.) : Prenez de l'Avance sur 2027 — MSF GROUP"
        s2_email_body = (
            "Bonjour {prenom},\n\n"
            "Après le succès de la 1re session, MSF GROUP vous invite à la Session #2 (dernière de 2026) du Workshop « Prenez de l'Avance sur 2027 ».\n\n"
            "FORMATION GRATUITE — Frais d'inscription (Reçu officiel 12B) :\n"
            "• Samedi 26 Déc. (08h30–11h30) — Session #2 Matin (Avédji & En ligne) : 2 000 FCFA\n"
            "• Samedi 26 Déc. (14h30–17h30) — Édition Professionnels + 30 min Networking : 5 000 FCFA\n"
            "• Dimanche 27 Déc. (16h30–19h00) — 100 % En Direct Visio : 5 000 FCFA\n\n"
            "Inscrivez-vous dès maintenant via le formulaire officiel :\n"
            "https://web-production-c827d2f7.up.railway.app/f/avance-2027-session2\n\n"
            "Infos : +228 71 80 12 64 / +228 78 26 10 96\n"
            "L'équipe MSF GROUP"
        )
        if not conn.execute("SELECT id FROM email_templates WHERE name = ?", (s2_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO email_templates (name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (s2_tpl_name, s2_email_subject, s2_email_body, now_seed, now_seed),
            )

        # Seed official "Rentrée du 11 Janvier 2027 — 4 Formations" registration form
        jan27_slug = "rentree-11-janvier-2027"
        jan27_row = conn.execute(
            "SELECT id FROM lead_forms WHERE slug = ?", (jan27_slug,)
        ).fetchone()
        jan27_title = "Sessions de Formation — Rentrée du 11 Janvier 2027"
        jan27_sub = (
            "Inscrivez-vous à l'une de nos 4 formations pratiques (Présentiel à Avédji Limousine & En ligne). "
            "Réduction -15 000 FCFA applicable avec votre Bon Privilège."
        )
        jan27_cfg = {
            "org_name": "MSF GROUP",
            "badge": "🎓 Rentrée Officielle — Lundi 11 Janvier 2027 • 4 Formations",
            "location": "MSF GROUP — Avédji Limousine (Carrefour Adroukpapé, face Monsieur Thé), Lomé",
            "primary_color": "#006e89",
            "whatsapp_number": "+228 78 26 10 96",
            "website": "msfenglishlearningacademy.com",
            "dossier_prefix": "MSF-JAN27",
            "tuition_fee": "Selon la formation choisie (-15 000 F avec Bon Privilège)",
            "registration_fee": "5 000 FCFA",
            "total_fee": "Tarif selon parcours (Paiement par tranches possible)",
            "section2_title": "2. Choix de la Formation, Niveau & Créneau Horaire",
            "sessions_label": "Choisissez votre formation (Rentrée du 11 Janvier 2027)",
            "sessions_cols": 2,
            "levels_label": "Niveau actuel estimé",
            "objectives_label": "Créneau horaire souhaité",
            "sessions": [
                "💼 1. Anglais des Affaires pour les Professionnels",
                "🎓 2. Anglais Pratique pour les Étudiants",
                "💻 3. Informatique pour les Étudiants",
                "🤖 4. IA pour Booster la Productivité des Professionnels",
            ],
            "levels": [
                "Débutant",
                "Faux-débutant",
                "Intermédiaire",
                "Avancé / Perfectionnement",
            ],
            "objectives": [
                "🌅 Matin (08h30 – 11h30)",
                "🌤️ Après-midi (14h30 – 17h30)",
                "🌙 Soir / Professionnels (18h30 – 20h30)",
                "📅 Week-end (Samedi)",
                "🌐 100 % En ligne (Visio interactive)",
            ],
            "payment_methods": [
                "Mixx by Yas (TMoney)",
                "Flooz (Moov Money)",
                "Espèces (sur place Avédji)",
            ],
            "custom_fields": [
                "Code Bon Privilège 15 000 FCFA (si vous en avez un)",
                "Attente principale / Précision",
            ],
        }
        if not jan27_row:
            conn.execute(
                """
                INSERT INTO lead_forms (slug, title, subtitle, cta_text, tag, redirect_url, form_kind, config_json, submissions_count, created_at)
                VALUES (?, ?, ?, ?, ?, '', 'training', ?, 0, ?)
                """,
                (
                    jan27_slug,
                    jan27_title,
                    jan27_sub,
                    "✅ Valider mon inscription (11 Janvier 2027)",
                    "Rentrée 11 Janvier 2027, Inscrit Formation",
                    _json.dumps(jan27_cfg, ensure_ascii=False),
                    now_seed,
                ),
            )

        jan27_base_url = "https://web-production-c827d2f7.up.railway.app/f/rentree-11-janvier-2027"
        jan27_bon_url = "https://web-production-c827d2f7.up.railway.app/bon/VIP15K"
        jan27_logo_url = "https://web-production-c827d2f7.up.railway.app/static/img/msf-group-logo.png"

        def _msf_exec_email_html(heading_label: str, body_inner_html: str, cta_label: str = "", cta_url: str = "") -> str:
            cta_block = ""
            if cta_label and cta_url:
                cta_block = (
                    '<div style="text-align:center;margin:26px 0 18px;">'
                    f'<a href="{cta_url}" style="display:inline-block;background:#02283d;color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;padding:13px 26px;border-radius:7px;">{cta_label}</a>'
                    '</div>'
                )
            return (
                '<div style="background:#f8fafc;padding:24px 12px;font-family:Arial,Helvetica,sans-serif;color:#0f172a;">'
                '<div style="max-width:600px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-top:4px solid #0095b6;border-radius:10px;overflow:hidden;">'
                '<div style="padding:26px 32px 18px;border-bottom:1px solid #f1f5f9;">'
                f'<img src="{jan27_logo_url}" alt="MSF GROUP" style="height:44px;width:auto;display:block;border:0;margin:0 0 8px 0;" />'
                f'<div style="font-size:12px;color:#006e89;font-weight:700;letter-spacing:0.03em;text-transform:uppercase;">{heading_label}</div>'
                '</div>'
                '<div style="padding:28px 32px;font-size:14.5px;line-height:1.65;color:#1e293b;">'
                f'{body_inner_html}'
                f'{cta_block}'
                '<p style="margin:22px 0 0;color:#1e293b;">Bien cordialement,</p>'
                '<p style="margin:6px 0 0;"><strong style="color:#02283d;">L&#39;équipe Pédagogique — MSF GROUP</strong></p>'
                '</div>'
                '<div style="padding:16px 32px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#64748b;line-height:1.5;">'
                'Avédji Limousine (Carrefour Adroukpapé, face Monsieur Thé), Lomé &mdash; Togo<br/>'
                'Tél. / WhatsApp : +228 78 26 10 96 &nbsp;|&nbsp; +228 71 80 12 64<br/>'
                'Paiements acceptés : Mixx by Yas (TMoney) &bull; Flooz (Moov Money) &bull; Espèces au centre'
                '</div>'
                '</div>'
                '</div>'
            )

        jan27_tpl_name = "🎓 Rentrée du 11 Janvier 2027 — 4 Formations MSF GROUP"
        jan27_wa_body = (
            "Bonjour {prenom} 👋\n\n"
            "🎓 *RENTRÉE OFFICIELLE DU 11 JANVIER 2027 — MSF GROUP*\n"
            "Inscrivez-vous dès maintenant à l'une de nos *4 formations pratiques* (Présentiel à Avédji Limousine & En ligne) :\n\n"
            "1️⃣ *Anglais des Affaires pour les Professionnels*\n"
            "2️⃣ *Anglais Pratique pour les Étudiants*\n"
            "3️⃣ *Informatique pour les Étudiants*\n"
            "4️⃣ *IA pour Booster la Productivité des Professionnels*\n\n"
            "🎁 *Bon Privilège 15 000 FCFA* applicable sur votre inscription !\n"
            "💳 Paiement simple par Mixx by Yas (TMoney), Flooz (Moov Money) ou espèces au centre.\n"
            "📍 Avédji Limousine (Carrefour Adroukpapé, face Monsieur Thé), Lomé · 📞 +228 78 26 10 96\n\n"
            "📝 *Lien officiel d'inscription :*\n"
            f"{jan27_base_url}"
        )
        if not conn.execute("SELECT id FROM whatsapp_templates WHERE name = ?", (jan27_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO whatsapp_templates (name, body, created_at) VALUES (?, ?, ?)",
                (jan27_tpl_name, jan27_wa_body, now_seed),
            )

        # A. 6 additional WhatsApp templates for Jan 11, 2027
        jan27_wa_extras = [
            (
                "💼 [11 Janv.] Anglais des Affaires — Professionnels",
                (
                    "Bonjour {prenom} 👋\n\n"
                    "💼 *ANGLAIS DES AFFAIRES POUR LES PROFESSIONNELS*\n"
                    "🗓️ Rentrée : *Lundi 11 Janvier 2027* (Présentiel Avédji & En ligne)\n\n"
                    "Gagnez en aisance et en crédibilité à l'international :\n"
                    "• Réunions, présentations & négociations en anglais\n"
                    "• Rédaction d'e-mails pro, rapports & appels clients\n"
                    "• Vocabulaire business, finance, management & projets\n"
                    "• Créneaux adaptés aux cadres : *Soir (18h30–20h30)*, Week-end ou Visio\n\n"
                    "🎁 Réduction de *15 000 FCFA* applicable avec votre Bon Privilège.\n"
                    "📝 *Réservez votre place (inscription pré-sélectionnée) :*\n"
                    f"{jan27_base_url}?formation=1\n\n"
                    "📞 Infos / WhatsApp : +228 78 26 10 96"
                ),
            ),
            (
                "🎓 [11 Janv.] Anglais Pratique — Étudiants",
                (
                    "Bonjour {prenom} 👋\n\n"
                    "🎓 *ANGLAIS PRATIQUE POUR LES ÉTUDIANTS*\n"
                    "🗓️ Rentrée : *Lundi 11 Janvier 2027* — MSF GROUP (Avédji Limousine & En ligne)\n\n"
                    "Parlez anglais avec confiance pour vos études, vos stages et vos futurs entretiens :\n"
                    "• Méthode 90 % pratique & communicative (oral dès le 1er jour)\n"
                    "• Compréhension, prise de parole, présentations & grammaire utile\n"
                    "• Groupes par niveau : Débutant, Faux-débutant, Intermédiaire\n"
                    "• Créneaux compatibles cours universitaires (Matin / Après-midi / Samedi)\n\n"
                    "🎁 *Bon Privilège 15 000 FCFA* applicable !\n"
                    "📝 *Je réserve ma place directement :*\n"
                    f"{jan27_base_url}?formation=2\n\n"
                    "📞 +228 78 26 10 96"
                ),
            ),
            (
                "💻 [11 Janv.] Informatique — Étudiants",
                (
                    "Bonjour {prenom} 👋\n\n"
                    "💻 *INFORMATIQUE PRATIQUE POUR LES ÉTUDIANTS*\n"
                    "🗓️ Rentrée : *Lundi 11 Janvier 2027* — MSF GROUP (Avédji Limousine)\n\n"
                    "Devenez autonome sur les outils numériques indispensables en licence, master et en entreprise :\n"
                    "• Word pro (mémoires, rapports, mise en page automatique)\n"
                    "• Excel pratique (formules, tableaux, graphiques & suivi)\n"
                    "• PowerPoint impactant (soutenances & exposés)\n"
                    "• Internet pro, CV, outils collaboratifs & bases IA pour étudier plus vite\n\n"
                    "🎁 *Bon Privilège 15 000 FCFA* valable sur cette session.\n"
                    "📝 *Inscription directe (formation pré-sélectionnée) :*\n"
                    f"{jan27_base_url}?formation=3\n\n"
                    "📞 +228 78 26 10 96"
                ),
            ),
            (
                "🤖 [11 Janv.] IA Productivité — Professionnels",
                (
                    "Bonjour {prenom} 👋\n\n"
                    "🤖 *IA POUR BOOSTER LA PRODUCTIVITÉ DES PROFESSIONNELS*\n"
                    "🗓️ Rentrée : *Lundi 11 Janvier 2027* (Présentiel Avédji & En ligne)\n\n"
                    "Économisez 5 à 10 heures par semaine grâce à des cas concrets adaptés à votre métier :\n"
                    "• Maîtrise des meilleurs assistants IA (prompting professionnel)\n"
                    "• Rédaction rapide : rapports, comptes rendus, propositions & e-mails\n"
                    "• Analyse de données Excel, synthèses PDF & présentations en quelques minutes\n"
                    "• Automatisation de tâches répétitives (90 % pratique sur vos propres dossiers)\n\n"
                    "🎁 Réduction de *15 000 FCFA* avec votre Bon Privilège.\n"
                    "📝 *Je bloque ma place dès maintenant :*\n"
                    f"{jan27_base_url}?formation=4\n\n"
                    "📞 Infos : +228 78 26 10 96"
                ),
            ),
            (
                "🎁 [11 Janv.] Explication Bon Privilège 15 000 FCFA (Suite Appel)",
                (
                    "Bonjour {prenom} 👋\n\n"
                    "Merci pour votre appel ! Comme convenu, voici le récapitulatif de votre *Bon Privilège de 15 000 FCFA* valable pour la *rentrée du lundi 11 janvier 2027* chez MSF GROUP :\n\n"
                    "✅ *15 000 FCFA de réduction immédiate* sur l'inscription à la formation de votre choix :\n"
                    "1. Anglais des Affaires pour les Professionnels\n"
                    "2. Anglais Pratique pour les Étudiants\n"
                    "3. Informatique pour les Étudiants\n"
                    "4. IA pour Booster la Productivité des Professionnels\n"
                    "✅ *1 Bilan d'orientation gratuit + Session découverte*\n"
                    "✅ *Bonus :* Accès bibliothèque & Wi-Fi haut débit au centre d'Avédji Limousine\n\n"
                    "👉 *Étape 1 — Activer votre bon gratuit (1 min) :*\n"
                    f"{jan27_bon_url}\n\n"
                    "👉 *Étape 2 — Finaliser votre inscription (indiquez le code reçu) :*\n"
                    f"{jan27_base_url}\n\n"
                    "📍 Avédji Limousine (Carrefour Adroukpapé, face Monsieur Thé), Lomé\n"
                    "📞 +228 78 26 10 96 — Je reste disponible pour bloquer votre créneau !"
                ),
            ),
            (
                "⏰ [11 Janv.] Relance Dernières Places (J-3)",
                (
                    "Bonjour {prenom} 👋\n\n"
                    "⏰ *DERNIÈRE LIGNE DROITE — RENTRÉE DU 11 JANVIER 2027*\n"
                    "Les groupes MSF GROUP sont presque complets pour le démarrage de lundi :\n"
                    "• Anglais des Affaires (Pro)\n"
                    "• Anglais Pratique (Étudiants)\n"
                    "• Informatique (Étudiants)\n"
                    "• IA Productivité (Pro)\n\n"
                    "Il reste quelques places pour verrouiller votre horaire préféré et profiter de votre *Bon Privilège 15 000 FCFA*.\n\n"
                    "💳 Règlement rapide et sécurisé par *QR Code Mixx by Yas (TMoney)*, *Flooz (Moov Money)* ou espèces au centre.\n"
                    "📝 *Finaliser mon inscription maintenant :*\n"
                    f"{jan27_base_url}\n\n"
                    "Répondez-moi simplement *1, 2, 3 ou 4* pour que je vous aide à réserver votre place ! 😊"
                ),
            ),
            (
                "🔥 [11 Janv.] Formation Gratuite Étudiants — Informatique + IA (50 places)",
                (
                    "🔥 *FORMATION GRATUITE POUR LES ÉTUDIANTS : SEULEMENT 50 PLACES !* 🔥\n\n"
                    "Et si, en 2027, vous preniez une longueur d'avance ? 🚀\n\n"
                    "💻 *INFORMATIQUE PRATIQUE + INTELLIGENCE ARTIFICIELLE* 🤖\n"
                    "Les compétences qui font la différence pour vos études, vos stages et votre futur emploi !\n\n"
                    "📅 *Rentrée :* lundi 11 janvier 2027\n"
                    "📍 *Lieu :* MSF GROUP, Avédji Limousine\n\n"
                    "🎁 *Formation : 0 FCFA*\n"
                    "📌 Seuls les frais d'inscription sont à payer : *5 000 FCFA*\n\n"
                    "⏳ *50 places, pas une de plus !* N'attendez pas la rentrée pour vous décider.\n\n"
                    "👉 *Inscrivez-vous dès maintenant :*\n"
                    f"{jan27_base_url}?formation=3\n\n"
                    "📞 *Infos / WhatsApp :* +228 71 80 12 64\n\n"
                    "📲 *Partagez à un ami étudiant : il vous dira merci !*"
                ),
            ),
        ]
        for wname, wbody in jan27_wa_extras:
            if not conn.execute("SELECT id FROM whatsapp_templates WHERE name = ?", (wname,)).fetchone():
                conn.execute(
                    "INSERT INTO whatsapp_templates (name, body, created_at) VALUES (?, ?, ?)",
                    (wname, wbody, now_seed),
                )

        # B. Executive HTML Email templates for Jan 11, 2027
        jan27_email_subject = "Rentrée du 11 Janvier 2027 : 4 Formations Pratiques — MSF GROUP"
        jan27_email_body = _msf_exec_email_html(
            "Rentrée Officielle • Lundi 11 Janvier 2027",
            (
                '<p style="margin:0 0 16px;">Bonjour {prenom},</p>'
                '<p style="margin:0 0 16px;">MSF GROUP ouvre officiellement les inscriptions pour sa rentrée du <strong>Lundi 11 Janvier 2027</strong>. Quatre parcours pratiques sont disponibles en présentiel à Avédji Limousine et en ligne :</p>'
                '<div style="margin:0 0 10px;padding:10px 14px;border-left:3px solid #0095b6;background:#f8fafc;">'
                '<strong style="color:#02283d;">1. Anglais des Affaires pour les Professionnels</strong><br/>'
                '<span style="font-size:13px;color:#475569;">Réunions, négociations, e-mails et présentations professionnelles (créneaux soir &amp; week-end).</span></div>'
                '<div style="margin:0 0 10px;padding:10px 14px;border-left:3px solid #0095b6;background:#f8fafc;">'
                '<strong style="color:#02283d;">2. Anglais Pratique pour les Étudiants</strong><br/>'
                '<span style="font-size:13px;color:#475569;">Méthode communicative pour parler avec aisance en cours, stage et entretien.</span></div>'
                '<div style="margin:0 0 10px;padding:10px 14px;border-left:3px solid #0095b6;background:#f8fafc;">'
                '<strong style="color:#02283d;">3. Informatique pour les Étudiants</strong><br/>'
                '<span style="font-size:13px;color:#475569;">Word (mémoires/rapports), Excel, PowerPoint et outils numériques essentiels.</span></div>'
                '<div style="margin:0 0 18px;padding:10px 14px;border-left:3px solid #0095b6;background:#f8fafc;">'
                '<strong style="color:#02283d;">4. IA pour Booster la Productivité des Professionnels</strong><br/>'
                '<span style="font-size:13px;color:#475569;">Prompting métier, automatisation des rapports, synthèses PDF et gain de temps quotidien.</span></div>'
                '<p style="margin:0 0 6px;">Si vous disposez d&#39;un <strong>Bon Privilège de 15 000 FCFA</strong>, indiquez simplement votre code dans le formulaire lors de votre inscription.</p>'
            ),
            "Réserver ma place (11 Janvier 2027)",
            jan27_base_url,
        )
        if not conn.execute("SELECT id FROM email_templates WHERE name = ?", (jan27_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO email_templates (name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (jan27_tpl_name, jan27_email_subject, jan27_email_body, now_seed, now_seed),
            )
        else:
            conn.execute(
                "UPDATE email_templates SET subject = ?, body = ?, updated_at = ? WHERE name = ? AND body NOT LIKE '%msf-group-logo.png%'",
                (jan27_email_subject, jan27_email_body, now_seed, jan27_tpl_name),
            )

        jan27_email_extras = [
            (
                "💼 [11 Janv.] Anglais des Affaires pour les Professionnels",
                "Anglais des Affaires — Session du 11 Janvier 2027 | MSF GROUP",
                _msf_exec_email_html(
                    "Parcours Professionnels • Rentrée 11 Janvier 2027",
                    (
                        '<p style="margin:0 0 16px;">Bonjour {prenom},</p>'
                        '<p style="margin:0 0 16px;">Dans un environnement économique de plus en plus international, maîtriser l&#39;<strong>anglais des affaires</strong> est un véritable levier de performance et d&#39;évolution professionnelle.</p>'
                        '<p style="margin:0 0 12px;font-weight:700;color:#02283d;">Au programme de la session du 11 Janvier 2027 :</p>'
                        '<ul style="margin:0 0 16px;padding-left:20px;color:#334155;">'
                        '<li style="margin-bottom:6px;">Conduite de réunions, appels et présentations en anglais</li>'
                        '<li style="margin-bottom:6px;">Rédaction fluide d&#39;e-mails, propositions commerciales et comptes rendus</li>'
                        '<li style="margin-bottom:6px;">Négociation et vocabulaire management, finance et projets</li>'
                        '<li>Horaires compatibles avec votre agenda (Soir 18h30–20h30, Week-end ou Visio)</li>'
                        '</ul>'
                        '<p style="margin:0;">Une réduction de <strong>15 000 FCFA</strong> s&#39;applique avec le Bon Privilège MSF GROUP. Les places par groupe sont limitées afin de garantir un suivi individualisé.</p>'
                    ),
                    "S'inscrire — Anglais des Affaires",
                    f"{jan27_base_url}?formation=1",
                ),
            ),
            (
                "🎓 [11 Janv.] Pack Étudiants — Anglais Pratique & Informatique",
                "Rentrée Étudiants du 11 Janvier 2027 : Anglais Pratique & Informatique — MSF GROUP",
                _msf_exec_email_html(
                    "Parcours Étudiants • Rentrée 11 Janvier 2027",
                    (
                        '<p style="margin:0 0 16px;">Bonjour {prenom},</p>'
                        '<p style="margin:0 0 16px;">Préparez vos études, vos mémoires et vos futurs entretiens avec deux compétences directement recherchées par les recruteurs dès le <strong>Lundi 11 Janvier 2027</strong> :</p>'
                        '<div style="margin:0 0 12px;padding:12px 14px;border-left:3px solid #0095b6;background:#f8fafc;">'
                        '<strong style="color:#02283d;">Anglais Pratique pour les Étudiants</strong><br/>'
                        '<span style="font-size:13px;color:#475569;">Expression orale, compréhension, exposés et anglais utile au quotidien.</span><br/>'
                        f'<a href="{jan27_base_url}?formation=2" style="color:#006e89;font-size:13px;font-weight:700;">Choisir Anglais Pratique &rarr;</a></div>'
                        '<div style="margin:0 0 18px;padding:12px 14px;border-left:3px solid #0095b6;background:#f8fafc;">'
                        '<strong style="color:#02283d;">Informatique pour les Étudiants</strong><br/>'
                        '<span style="font-size:13px;color:#475569;">Word avancé (mémoires/rapports), Excel pratique, PowerPoint de soutenance &amp; outils collaboratifs.</span><br/>'
                        f'<a href="{jan27_base_url}?formation=3" style="color:#006e89;font-size:13px;font-weight:700;">Choisir Informatique &rarr;</a></div>'
                        '<p style="margin:0;">Présentiel à Avédji Limousine (ou en ligne) avec créneaux adaptés à votre emploi du temps universitaire. Votre <strong>Bon Privilège de 15 000 FCFA</strong> est applicable à l&#39;inscription.</p>'
                    ),
                    "Accéder au formulaire d'inscription",
                    jan27_base_url,
                ),
            ),
            (
                "🤖 [11 Janv.] IA pour Booster la Productivité des Professionnels",
                "Formez-vous à l'IA appliquée au travail — Session du 11 Janvier 2027 | MSF GROUP",
                _msf_exec_email_html(
                    "Intelligence Artificielle & Productivité • 11 Janvier 2027",
                    (
                        '<p style="margin:0 0 16px;">Bonjour {prenom},</p>'
                        '<p style="margin:0 0 16px;">L&#39;Intelligence Artificielle permet déjà aux équipes formées d&#39;économiser <strong>5 à 10 heures par semaine</strong> sur leurs tâches documentaires, analytiques et organisationnelles.</p>'
                        '<p style="margin:0 0 12px;font-weight:700;color:#02283d;">Une formation 90 % pratique sur vos cas métiers :</p>'
                        '<ul style="margin:0 0 16px;padding-left:20px;color:#334155;">'
                        '<li style="margin-bottom:6px;">Méthodologie de prompting professionnel (réponses précises et fiables)</li>'
                        '<li style="margin-bottom:6px;">Production accélérée de rapports, notes de synthèse, présentations et e-mails</li>'
                        '<li style="margin-bottom:6px;">Assistance sur Excel, lecture de documents PDF et veille sectorielle</li>'
                        '<li>Workflows simples pour automatiser vos routines de bureau</li>'
                        '</ul>'
                        '<p style="margin:0;">Démarrage le <strong>Lundi 11 Janvier 2027</strong> en présentiel à Avédji Limousine et en visio interactive. Paiement par tranches et Bon Privilège 15 000 FCFA acceptés.</p>'
                    ),
                    "S'inscrire — IA Productivité Pro",
                    f"{jan27_base_url}?formation=4",
                ),
            ),
            (
                "🎁 [11 Janv.] Suite à votre appel — Votre Bon de Formation 15 000 FCFA",
                "Suite à notre échange — Votre Bon Privilège 15 000 FCFA | MSF GROUP",
                _msf_exec_email_html(
                    "Pass Découverte VIP • Rentrée 11 Janvier 2027",
                    (
                        '<p style="margin:0 0 16px;">Bonjour {prenom},</p>'
                        '<p style="margin:0 0 16px;">Merci pour votre appel auprès de <strong>MSF GROUP</strong>. Voici le récapitulatif complet de votre <strong>Bon Privilège de 15 000 FCFA</strong>, valable pour notre rentrée du <strong>Lundi 11 Janvier 2027</strong> :</p>'
                        '<div style="margin:0 0 16px;padding:14px 16px;border-left:3px solid #0095b6;background:#f8fafc;">'
                        '<strong>Ce que comprend votre Bon :</strong><br/>'
                        '&bull; Réduction immédiate de <strong>15 000 FCFA</strong> sur votre inscription<br/>'
                        '&bull; 1 Bilan d&#39;orientation personnalisé + Session découverte au centre<br/>'
                        '&bull; Bonus : Accès bibliothèque &amp; Wi-Fi haut débit à Avédji Limousine'
                        '</div>'
                        '<p style="margin:0 0 10px;"><strong>4 formations éligibles :</strong> Anglais des Affaires (Pro), Anglais Pratique (Étudiants), Informatique (Étudiants) et IA Productivité (Pro).</p>'
                        f'<p style="margin:0 0 10px;"><strong>Étape 1 :</strong> <a href="{jan27_bon_url}" style="color:#006e89;font-weight:700;">Activer votre Bon Privilège 15 000 FCFA ici</a> (reçu par WhatsApp).</p>'
                        f'<p style="margin:0;"><strong>Étape 2 :</strong> <a href="{jan27_base_url}" style="color:#006e89;font-weight:700;">Compléter votre inscription en ligne</a> en renseignant votre code de bon.</p>'
                    ),
                    "Activer mon Bon 15 000 FCFA",
                    jan27_bon_url,
                ),
            ),
        ]
        for ename, esubj, ebody in jan27_email_extras:
            if not conn.execute("SELECT id FROM email_templates WHERE name = ?", (ename,)).fetchone():
                conn.execute(
                    "INSERT INTO email_templates (name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (ename, esubj, ebody, now_seed, now_seed),
                )

        # C. Multi-channel Social Posts, LinkedIn DMs, WA Status, TikTok, Instagram, SMS & Phone Script
        jan27_social_seeds = [
            (
                "linkedin",
                "Rentrée 11 Janv. 2027",
                "🚀 Lancement Officiel — Rentrée du 11 Janvier 2027 (4 Formations MSF GROUP)",
                (
                    "2027 commence avec des compétences qui font vraiment la différence. 🚀\n\n"
                    "Le lundi 11 janvier 2027, MSF GROUP lance sa nouvelle cohorte de 4 formations 90 % pratiques — en présentiel à Lomé (Avédji Limousine) et en ligne :\n\n"
                    "1️⃣ Anglais des Affaires pour les Professionnels\n"
                    "→ Réunions, présentations, négociations & e-mails internationaux.\n\n"
                    "2️⃣ Anglais Pratique pour les Étudiants\n"
                    "→ Prendre la parole avec confiance en cours, stage et entretien.\n\n"
                    "3️⃣ Informatique pour les Étudiants\n"
                    "→ Word (mémoires & rapports), Excel, PowerPoint & outils collaboratifs.\n\n"
                    "4️⃣ IA pour Booster la Productivité des Professionnels\n"
                    "→ Prompting métier, synthèses, automatisation & gain de temps concret.\n\n"
                    "🎁 Les titulaires d'un Bon Privilège bénéficient de 15 000 FCFA de réduction immédiate.\n\n"
                    "📩 Inscriptions ouvertes (places limitées par groupe) :\n"
                    f"{jan27_base_url}\n\n"
                    "Commentez « 2027 » ou contactez-nous sur WhatsApp au +228 78 26 10 96 pour échanger sur le parcours adapté à vos objectifs."
                ),
                jan27_base_url,
                "#MSFGROUP #FormationProfessionnelle #Lomé #Togo #AnglaisDesAffaires #IntelligenceArtificielle #Productivité #Carrière2027",
            ),
            (
                "linkedin",
                "Rentrée 11 Janv. 2027",
                "🤖 IA pour Booster la Productivité des Professionnels (Session 11 Janvier)",
                (
                    "Combien d'heures vos équipes perdent-elles chaque semaine à rédiger des comptes rendus, analyser des tableaux ou préparer des présentations ?\n\n"
                    "L'IA n'est plus un sujet futuriste : c'est un avantage opérationnel immédiat pour les cadres, managers et entrepreneurs qui savent s'en servir avec méthode.\n\n"
                    "Le 11 janvier 2027, nous ouvrons une session dédiée chez MSF GROUP :\n"
                    "« IA pour Booster la Productivité des Professionnels »\n\n"
                    "✅ Prompting structuré adapté à votre métier\n"
                    "✅ Rédaction & synthèse rapide de rapports et documents PDF\n"
                    "✅ Appui concret sur Excel et présentations exécutives\n"
                    "✅ 90 % de pratique sur des cas réels\n\n"
                    "Format : Présentiel (Avédji Limousine, Lomé) ou 100 % en ligne en visio interactive.\n\n"
                    f"👉 Réserver votre place : {jan27_base_url}?formation=4\n"
                    "💬 Infos : +228 78 26 10 96"
                ),
                f"{jan27_base_url}?formation=4",
                "#IA #Productivité #Management #TransformationDigitale #AfriqueDeLOuest #Togo #MSFGROUP",
            ),
            (
                "linkedin",
                "Rentrée 11 Janv. 2027",
                "💼 Anglais des Affaires : Débloquez votre Carrière en 2027",
                (
                    "On ne rate pas une opportunité internationale par manque de compétence technique… mais trop souvent à cause de la barrière de l'anglais.\n\n"
                    "Vous maîtrisez votre métier. En 2027, donnez-vous les moyens de le défendre avec aisance devant des partenaires, clients et recruteurs internationaux.\n\n"
                    "Notre programme « Anglais des Affaires pour les Professionnels » démarre le lundi 11 janvier 2027 :\n"
                    "• Mises en situation réelles : réunions, pitches, négociations\n"
                    "• Rédaction d'e-mails et rapports professionnels sans blocage\n"
                    "• Horaires flexibles pensés pour les actifs (Soir 18h30–20h30, Samedi ou Visio)\n\n"
                    f"🔗 Inscription directe : {jan27_base_url}?formation=1\n"
                    "📞 +228 78 26 10 96"
                ),
                f"{jan27_base_url}?formation=1",
                "#BusinessEnglish #AnglaisProfessionnel #Leadership #Carrière #Togo #Lomé #MSFGROUP",
            ),
            (
                "linkedin_dm",
                "Rentrée 11 Janv. 2027",
                "💬 Message Privé LinkedIn (DM Prospection Cadres & DRH)",
                (
                    "Bonjour {prenom},\n\n"
                    "Ravi d'être connecté avec vous ! Pour bien démarrer 2027, MSF GROUP lance le 11 janvier deux parcours très demandés par les cadres et entreprises à Lomé et en ligne :\n"
                    "1. Anglais des Affaires pour les Professionnels\n"
                    "2. IA pour Booster la Productivité des Professionnels\n\n"
                    "Seriez-vous ouvert à ce que je vous partage le lien d'inscription ou qu'on prévoie 5 min d'échange pour vos besoins (individuels ou équipe) ?\n\n"
                    f"Voici le détail si utile : {jan27_base_url}\n\n"
                    "Belle journée à vous !"
                ),
                jan27_base_url,
                "",
            ),
            (
                "facebook",
                "Rentrée 11 Janv. 2027",
                "📘 Annonce Officielle Facebook — Rentrée 11 Janvier 2027 (+ Bon 15 000 F)",
                (
                    "🎉 GRANDE RENTRÉE MSF GROUP — LUNDI 11 JANVIER 2027 ! 🎉\n\n"
                    "Cette année, ne remettez plus votre progression à demain ! Choisissez l'une de nos 4 formations 100 % pratiques (Présentiel à Avédji Limousine & En ligne) :\n\n"
                    "💼 1. Anglais des Affaires pour les Professionnels\n"
                    "🎓 2. Anglais Pratique pour les Étudiants\n"
                    "💻 3. Informatique pour les Étudiants\n"
                    "🤖 4. IA pour Booster la Productivité des Professionnels\n\n"
                    "🎁 BONUS : Votre Bon Privilège de 15 000 FCFA est valable sur votre inscription !\n"
                    "💳 Paiement facile par Mixx by Yas (TMoney), Flooz (Moov Money) ou au centre.\n\n"
                    f"👉 Inscrivez-vous ici : {jan27_base_url}\n"
                    "📍 Avédji Limousine (Carrefour Adroukpapé, face Monsieur Thé), Lomé\n"
                    "📞 WhatsApp / Infos : +228 78 26 10 96\n\n"
                    "Commentez « INFO » + le numéro de la formation (1, 2, 3 ou 4) et notre équipe vous répond tout de suite !"
                ),
                jan27_base_url,
                "#MSFGROUP #Lomé #Togo #Formation2027 #Anglais #Informatique #IA",
            ),
            (
                "facebook",
                "Rentrée 11 Janv. 2027",
                "🎓 Post Facebook Spécial Étudiants — Anglais Pratique & Informatique",
                (
                    "📣 ÉTUDIANTS DE LOMÉ & D'AILLEURS : BOOSTEZ VOTRE CV DÈS LE 11 JANVIER 2027 ! 🎓\n\n"
                    "Le diplôme ouvre la porte… mais ce sont vos compétences PRATIQUES qui décrochent le stage et l'emploi :\n\n"
                    "🗣️ Anglais Pratique pour les Étudiants : parlez sans peur à l'oral et brillez en entretien.\n"
                    f"→ {jan27_base_url}?formation=2\n\n"
                    "💻 Informatique pour les Étudiants : maîtrisez Word (mémoires), Excel et PowerPoint comme un pro.\n"
                    f"→ {jan27_base_url}?formation=3\n\n"
                    "⏰ Horaires adaptés à vos cours (Matin, Après-midi ou Samedi).\n"
                    "🎁 Profitez du Bon Privilège 15 000 FCFA !\n"
                    "📞 WhatsApp : +228 78 26 10 96"
                ),
                f"{jan27_base_url}?formation=2",
                "#ÉtudiantsTogo #UniversitéDeLomé #Stage #AnglaisPratique #Informatique #MSFGROUP",
            ),
            (
                "wa_status",
                "Rentrée 11 Janv. 2027",
                "🟢 Séquence Statut WhatsApp (3 Slides — Annonce + 4 Parcours + Lien)",
                (
                    "--- SLIDE 1 (Fond Bleu Nuit / Or) ---\n"
                    "🎓 RENTRÉE OFFICIELLE : 11 JANVIER 2027\n"
                    "Et si 2027 était l'année où vous passez un vrai cap ?\n"
                    "MSF GROUP ouvre 4 formations pratiques à Lomé & en ligne 👇\n\n"
                    "--- SLIDE 2 (Liste claire) ---\n"
                    "1️⃣ Anglais des Affaires (Pro)\n"
                    "2️⃣ Anglais Pratique (Étudiants)\n"
                    "3️⃣ Informatique (Étudiants)\n"
                    "4️⃣ IA Productivité (Pro)\n"
                    "🎁 Bon Privilège -15 000 FCFA accepté !\n\n"
                    "--- SLIDE 3 (Appel à l'action) ---\n"
                    "Places limitées par groupe ⏳\n"
                    "Inscription en 2 min ici :\n"
                    f"{jan27_base_url}\n"
                    "Écris-moi « 1, 2, 3 ou 4 » en réponse !"
                ),
                jan27_base_url,
                "",
            ),
            (
                "wa_status",
                "Rentrée 11 Janv. 2027",
                "🎁 Statut WhatsApp Focus Bon Privilège 15 000 FCFA",
                (
                    "🎁 BON PRIVILÈGE DE 15 000 FCFA — RENTRÉE 11 JANVIER 2027 !\n\n"
                    "Valable sur :\n"
                    "✅ Anglais des Affaires (Pro)\n"
                    "✅ Anglais Pratique (Étudiants)\n"
                    "✅ Informatique (Étudiants)\n"
                    "✅ IA Productivité (Pro)\n\n"
                    f"Active ton bon ici : {jan27_bon_url}\n"
                    "Ou réponds « BON » pour recevoir les détails en 10 secondes !"
                ),
                jan27_bon_url,
                "",
            ),
            (
                "instagram",
                "Rentrée 11 Janv. 2027",
                "📸 Légende Instagram & Plan Carrousel 5 Slides (Rentrée 11 Janvier)",
                (
                    "[STRUCTURE DU CARROUSEL]\n"
                    "• Slide 1 : « 4 formations pour transformer ton année 2027 🚀 | Rentrée 11 Janvier »\n"
                    "• Slide 2 : Anglais des Affaires (Pro) — Réunions, e-mails, négociations\n"
                    "• Slide 3 : Anglais Pratique (Étudiants) — Oral fluide & confiance\n"
                    "• Slide 4 : Informatique (Étudiants) — Word, Excel, PowerPoint pro\n"
                    "• Slide 5 : IA Productivité (Pro) + CTA « Bon 15 000 F & lien en bio »\n\n"
                    "[LÉGENDE]\n"
                    "Lundi 11 janvier 2027, on passe à l'action chez MSF GROUP ! ✨\n"
                    "Que vous soyez étudiant ou professionnel, nos 4 formations pratiques sont conçues pour des résultats concrets dès les premières semaines.\n\n"
                    "📍 Avédji Limousine, Lomé & 100 % En ligne\n"
                    "🎁 Bon Privilège 15 000 FCFA applicable\n"
                    "📲 Lien d'inscription en bio ou tape « 2027 » en DM !"
                ),
                jan27_base_url,
                "#MSFGROUP #Lome #Togo #Formation2027 #Anglais #Informatique #IntelligenceArtificielle #DeveloppementProfessionnel #Etudiants",
            ),
            (
                "tiktok",
                "Rentrée 11 Janv. 2027",
                "🎵 Script Vidéo TikTok / Reels 30 sec (Hook + 4 Formations + CTA Bio)",
                (
                    "[0–3s | HOOK FACE CAMÉRA]\n"
                    "« Si tu veux vraiment changer de niveau en 2027, arrête de scroller 20 secondes ! »\n\n"
                    "[3–12s | LE PROBLÈME]\n"
                    "« À chaque rentrée, les recruteurs et les clients demandent les mêmes choses : parler anglais, maîtriser l'ordi et savoir utiliser l'IA au travail. »\n\n"
                    "[12–23s | LES 4 SOLUTIONS (texte à l'écran)]\n"
                    "« Le 11 janvier, MSF GROUP lance 4 formations pratiques à Lomé et en ligne :\n"
                    "1. Anglais des Affaires pour les pros\n"
                    "2. Anglais Pratique pour les étudiants\n"
                    "3. Informatique pour les étudiants\n"
                    "4. IA pour booster ta productivité ! »\n\n"
                    "[23–30s | CTA]\n"
                    "« Et tu peux même utiliser le Bon Privilège de 15 000 F ! Clique sur le lien en bio ou écris INFO en commentaire. »"
                ),
                jan27_base_url,
                "#Togo #Lomé #228 #Formation #Anglais #IA #EtudiantsTogo #MSFGROUP",
            ),
            (
                "sms",
                "Rentrée 11 Janv. 2027",
                "📱 SMS Court — Rappel Rentrée 11 Janvier 2027 (Format 160 car.)",
                (
                    "MSF GROUP: Rentree 11 Janv 2027! 4 formations (Anglais Pro/Etud, Info, IA Pro). "
                    "Bon 15 000F valable. Insc: https://web-production-c827d2f7.up.railway.app/f/rentree-11-janvier-2027 | +22878261096"
                ),
                jan27_base_url,
                "",
            ),
            (
                "phone_script",
                "Rentrée 11 Janv. 2027",
                "📞 Script d'Appel Téléphonique — Présentation Bon 15 000 F & 4 Formations",
                (
                    "1️⃣ ACCUEIL (10 sec)\n"
                    "« Bonjour [Nom], c'est [Votre Prénom] de MSF GROUP à Avédji Limousine ! Merci pour votre appel. Vous appelez au sujet du Bon Privilège de 15 000 F et de nos sessions du 11 janvier ? »\n\n"
                    "2️⃣ DÉCOUVERTE (20 sec)\n"
                    "« Parfait ! Dites-moi rapidement : vous êtes actuellement étudiant(e) ou professionnel(le) ? Et qu'est-ce qui vous intéresse le plus parmi : Anglais, Informatique ou IA ? »\n\n"
                    "3️⃣ PRÉSENTATION CIBLÉE (30 sec)\n"
                    "• Si Professionnel → « Nous avons exactement Anglais des Affaires (réunions, e-mails, négo) et IA pour Booster la Productivité. Créneaux soir 18h30–20h30, samedi ou visio ! »\n"
                    "• Si Étudiant → « Nous avons Anglais Pratique (90 % oral) et Informatique (Word mémoire, Excel, PowerPoint). Horaires compatibles avec vos cours ! »\n\n"
                    "4️⃣ EXPLICATION DU BON 15 000 F (15 sec)\n"
                    "« Votre Bon Privilège vous donne 15 000 FCFA de réduction immédiate sur votre inscription du 11 janvier + un bilan d'orientation gratuit au centre à Avédji Limousine (face Monsieur Thé). »\n\n"
                    "5️⃣ CLOSING & ACTION (15 sec)\n"
                    "« Je vous envoie tout de suite sur ce numéro WhatsApp le lien d'activation du bon et le formulaire d'inscription. Vous préférez le créneau matin, après-midi, soir ou week-end ? »"
                ),
                jan27_base_url,
                "",
            ),
        ]
        for ch, cat, stitle, sbody, scta, shash in jan27_social_seeds:
            if not conn.execute(
                "SELECT id FROM social_post_templates WHERE channel = ? AND title = ?",
                (ch, stitle),
            ).fetchone():
                conn.execute(
                    """
                    INSERT INTO social_post_templates (channel, category, title, body, cta_url, hashtags, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (ch, cat, stitle, sbody, scta, shash, now_seed, now_seed),
                )

        # Seed SaaS Direct-Style Prospecting Email & WhatsApp templates
        saas_landing_url = "https://web-production-c827d2f7.up.railway.app/landing"
        saas_tpl_name = "🚀 [Vente SaaS] Prospection Plateforme Tout-en-Un (Style Direct)"
        saas_wa_body = (
            "Bonjour {prenom} 👋\n\n"
            "Gérer ses contacts, ses relances WhatsApp, ses inscriptions et ses encaissements dans plusieurs fichiers Excel ou conversations séparées fait perdre un temps énorme chaque semaine — surtout quand il faut retrouver un paiement ou relancer un client vite.\n\n"
            f"C'est exactement pour ça que nous avons créé *ContactsHub SaaS* :\n{saas_landing_url}\n\n"
            "En quelques clics, vous pouvez :\n"
            "• Centraliser tous vos contacts Email & WhatsApp sans doublons (avec pipeline Kanban & IA)\n"
            "• Envoyer vos campagnes WhatsApp, Groupes, Emails anti-spam et posts réseaux depuis un seul espace\n"
            "• Encaisser par *Mixx by Yas / Flooz* et générer automatiquement vos devis, fiches A4 et reçus PDF signés\n"
            "• Piloter votre équipe, vos commissions et votre chiffre d'affaires en temps réel (100 % marque blanche)\n\n"
            "Que vous gériez une école, un centre de formation, une PME, une agence ou un commerce, tout est réuni au même endroit.\n\n"
            f"Jetez un œil : {saas_landing_url}\n"
            "Répondez « DÉMO » si vous voulez tester l'espace pendant 7 jours !"
        )
        if not conn.execute("SELECT id FROM whatsapp_templates WHERE name = ?", (saas_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO whatsapp_templates (name, body, created_at) VALUES (?, ?, ?)",
                (saas_tpl_name, saas_wa_body, now_seed),
            )
        saas_em_subject = "Tout votre CRM, WhatsApp et vos paiements au même endroit"
        saas_em_body = _msf_exec_email_html(
            "ContactsHub SaaS • Plateforme Tout-en-Un",
            (
                '<p style="margin:0 0 14px;">Bonjour {prenom},</p>'
                '<p style="margin:0 0 14px;">Gérer ses contacts, ses messages WhatsApp, ses devis, ses inscriptions et ses encaissements dans des dizaines de fichiers Excel et de conversations éparpillées fait perdre un temps précieux — surtout lorsqu&#39;il faut retrouver un client ou un reçu rapidement.</p>'
                f'<p style="margin:0 0 14px;">C&#39;est pourquoi nous avons conçu <a href="{saas_landing_url}" style="color:#006e89;font-weight:700;text-decoration:underline;">ContactsHub SaaS</a>.</p>'
                '<p style="margin:0 0 8px;">En quelques clics, vous pouvez :</p>'
                '<ul style="margin:0 0 16px;padding-left:20px;color:#334155;">'
                '<li style="margin-bottom:6px;">Centraliser tous vos contacts Email et WhatsApp dans une seule base propre (sans doublons) avec pipeline Kanban et IA.</li>'
                '<li style="margin-bottom:6px;">Piloter vos campagnes WhatsApp, groupes, emails anti-spam et contenus réseaux sociaux depuis un seul tableau de bord.</li>'
                '<li style="margin-bottom:6px;">Encaisser par Mixx by Yas &amp; Flooz et émettre vos devis, fiches d&#39;inscription A4 et reçus PDF signés en un clic.</li>'
                '<li>Suivre votre équipe, vos commissions et votre trésorerie en temps réel dans un espace privé 100 % à votre marque.</li>'
                '</ul>'
                '<p style="margin:0 0 6px;">Que vous dirigiez un centre de formation, une PME, une agence ou un commerce, vous savez toujours où se trouvent vos prospects, vos ventes et vos documents — sans fouiller partout.</p>'
                '<p style="margin:12px 0 0;">Jetez un œil :</p>'
            ),
            "Découvrir toutes les fonctionnalités",
            saas_landing_url,
        )
        if not conn.execute("SELECT id FROM email_templates WHERE name = ?", (saas_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO email_templates (name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (saas_tpl_name, saas_em_subject, saas_em_body, now_seed, now_seed),
            )

        # Seed official WhatsApp & Email template for Formation Anglais Pratique (12 Déc. 2026)
        promo_tpl_name = "🎓 Formation Anglais Pratique — Rentrée 12 Déc. 2026"
        promo_wa_body = (
            "Bonjour {prenom} 👋\n\n"
            "🚀 *NOUVELLE RENTRÉE — FORMATION ANGLAIS PRATIQUE*\n"
            "🎓 *MSF'S English Learning Academy*\n\n"
            "Vous souhaitez enfin parler anglais avec aisance au quotidien, au travail ou dans vos études ?\n"
            "Notre nouvelle cohorte démarre le *12 décembre 2026* avec une *méthode 100 % communicative* adaptée à *tous les niveaux* (oral & écrit).\n\n"
            "🕒 *3 créneaux au choix selon votre emploi du temps :*\n"
            "• ☀️ Session Matin : 08h00 – 11h00\n"
            "• 🌤️ Session Midi : 12h30 – 14h00\n"
            "• 🌙 Session Soir : 18h30 – 20h00\n\n"
            "💰 *Tarif formation :* 30 000 FCFA (Frais d'inscription : 5 000 FCFA)\n"
            "📍 *Lieu :* Carrefour Adroukpapé à Avedji Limosine (en allant vers Opéra), Lomé\n"
            "📞 *Infos / WhatsApp :* +228 98 06 89 85\n"
            "🌐 msfenglishlearningacademy.com\n\n"
            "📝 *Réservez votre place dès maintenant via le formulaire officiel :*\n"
            "https://web-production-c827d2f7.up.railway.app/f/msf-rentree-dec-2026\n\n"
            "Les places par session sont limitées. Répondez-moi si vous avez une question ou souhaitez qu'on bloque votre créneau ! 😊"
        )
        if not conn.execute("SELECT id FROM whatsapp_templates WHERE name = ?", (promo_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO whatsapp_templates (name, body, created_at) VALUES (?, ?, ?)",
                (promo_tpl_name, promo_wa_body, now_seed),
            )
        promo_email_subject = "🎓 Rentrée le 12 Décembre 2026 — Formation Anglais Pratique (MSF'S English Learning Academy)"
        promo_email_body = (
            "Bonjour {prenom},\n\n"
            "Notre nouvelle session de Formation Anglais Pratique à MSF'S English Learning Academy démarre le 12 décembre 2026 !\n\n"
            "Une méthode communicative pour tous les niveaux afin d'améliorer votre anglais au quotidien et développer votre aisance à l'oral comme à l'écrit.\n\n"
            "Horaires des cours au choix :\n"
            "• Session Matin : 08h00 - 11h00\n"
            "• Session Midi : 12h30 - 14h00\n"
            "• Session Soir : 18h30 - 20h00\n\n"
            "Tarif formation : 30 000 FCFA (Inscription : 5 000 FCFA)\n"
            "Lieu : Carrefour Adroukpapé à Avedji Limosine (en allant vers Opéra), Lomé\n"
            "Téléphone / WhatsApp : +228 98 06 89 85\n"
            "Site web : msfenglishlearningacademy.com\n\n"
            "Inscrivez-vous en ligne dès maintenant via notre formulaire officiel :\n"
            "https://web-production-c827d2f7.up.railway.app/f/msf-rentree-dec-2026\n\n"
            "L'équipe MSF'S English Learning Academy"
        )
        if not conn.execute("SELECT id FROM email_templates WHERE name = ?", (promo_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO email_templates (name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (promo_tpl_name, promo_email_subject, promo_email_body, now_seed, now_seed),
            )

        # Seed official WhatsApp & Email template for Bootcamp IA & Anglais (Samedis 12 & 19 Déc. 2026)
        bc_tpl_name = "🚀 Bootcamp IA & Anglais — Samedis 12 & 19 Déc. 2026"
        bc_wa_body = (
            "Bonjour {prenom} 👋\n\n"
            "🚀 *BOOTCAMP IA & ANGLAIS — MSF GROUP*\n"
            "*Boostez votre travail et vos études !*\n"
            "📅 *Samedis 12 & 19 Décembre • 6h pratiques (2×3h)*\n\n"
            "2 samedis intensifs pour maîtriser l'IA au quotidien et l'anglais professionnel.\n\n"
            "📋 *Au programme :*\n"
            "• *Sam. 12 Déc. (3h) :* ChatGPT / Gemini (emails, rapports & mémoires 2× plus vite)\n"
            "• *Outils Pro :* Présentations pro & analyse de données Excel avec l'IA\n"
            "• *Sam. 19 Déc. (3h) :* Rédiger des prompts efficaces en anglais\n"
            "• *Coach Oral IA :* Pratiquer l'anglais oral & corriger ses fautes en temps réel\n\n"
            "🎁 *Vos livrables concrets inclus :*\n"
            "• Assistant IA configuré pour votre métier / études\n"
            "• CV professionnel en anglais optimisé par l'IA\n"
            "• Attestation de participation MSF GROUP\n"
            "• Méthode 100 % pratique dès la 1ère heure\n\n"
            "💰 *Tarif Lancement :* Étudiants *10 000 FCFA* · Pros *25 000 FCFA*\n"
            "📍 *Lieu :* Avédji Limousine • Carrefour Adroukpapé (En face de Monsieur Thé), Lomé\n"
            "📞 *Inscriptions :* +228 78 26 10 96 / +228 71 80 12 64\n\n"
            "🎟️ *Réservez votre place en ligne ici :*\n"
            "https://web-production-c827d2f7.up.railway.app/event/bootcamp-ia-anglais"
        )
        if not conn.execute("SELECT id FROM whatsapp_templates WHERE name = ?", (bc_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO whatsapp_templates (name, body, created_at) VALUES (?, ?, ?)",
                (bc_tpl_name, bc_wa_body, now_seed),
            )
        bc_email_subject = "🚀 Bootcamp IA & Anglais (Samedis 12 & 19 Déc.) — MSF GROUP"
        bc_email_body = (
            "Bonjour {prenom},\n\n"
            "MSF GROUP lance le Bootcamp IA & Anglais : 2 samedis intensifs (12 & 19 Décembre, 6h pratiques) pour booster votre travail et vos études !\n\n"
            "Programme (2 Samedis • 6h) :\n"
            "• Sam. 12 Déc. (3h) : ChatGPT / Gemini (emails, rapports & mémoires 2× plus vite)\n"
            "• Outils Pro : Présentations pro & analyse de données Excel avec l'IA\n"
            "• Sam. 19 Déc. (3h) : Rédiger des prompts efficaces en anglais\n"
            "• Coach Oral IA : Pratiquer l'anglais oral & corriger ses fautes en temps réel\n\n"
            "Vos livrables concrets :\n"
            "- Assistant IA configuré pour votre métier / études\n"
            "- CV professionnel en anglais optimisé par l'IA\n"
            "- Attestation de participation MSF GROUP\n"
            "- Méthode 100 % pratique dès la 1ère heure\n\n"
            "Tarif Lancement : Étudiants 10 000 FCFA · Pros 25 000 FCFA\n"
            "Lieu : Avédji Limousine • Carrefour Adroukpapé (En face de Monsieur Thé), Lomé\n"
            "Inscriptions : +228 78 26 10 96 / +228 71 80 12 64\n\n"
            "Réservez votre place ici :\n"
            "https://web-production-c827d2f7.up.railway.app/event/bootcamp-ia-anglais\n\n"
            "L'équipe MSF GROUP"
        )
        if not conn.execute("SELECT id FROM email_templates WHERE name = ?", (bc_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO email_templates (name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (bc_tpl_name, bc_email_subject, bc_email_body, now_seed, now_seed),
            )

        # Seed official WhatsApp & Email template for Recrutement CBA 500 — Job Étudiant (MSF GROUP)
        cba_tpl_name = "🌐 Recrutement CBA 500 — Job Étudiant (MSF GROUP)"
        cba_wa_body = (
            "Bonjour {prenom} 👋\n\n"
            "🚀 *JOB ÉTUDIANT & RÉSEAU COMMERCIAL — CAMPUS BUSINESS AMBASSADORS (CBA 500)*\n"
            "🎓 *MSF GROUP — Learn. Innovate. Transform.*\n\n"
            "Développez vos compétences business et générez des revenus avec *MSF GROUP* à Lomé !\n\n"
            "🎯 *Votre Mission :*\n"
            "Faire connaître les formations MSF GROUP (Anglais, Informatique, IA & Automatisation), identifier les besoins et orienter les prospects vers le centre.\n\n"
            "👤 *Profil Recherché :*\n"
            "Étudiants, jeunes diplômés ou jeunes pros à Lomé, motivés, à l'aise à l'oral, sérieux et passionnés par le numérique et l'entrepreneuriat.\n\n"
            "🎁 *Vos Avantages :*\n"
            "• ✅ Formation commerciale offerte (2 jours)\n"
            "• 💰 Commissions : *1 000 à 5 000 FCFA / vente validée*\n"
            "• 🏆 Coaching, code ambassadeur unique (CBA), réseau & primes mensuelles\n"
            "• 🆓 Candidature *100 % gratuite*, sans frais d'entrée ni obligation d'achat (compatible avec vos études)\n\n"
            "📝 *Postulez en 1 minute et recevez automatiquement votre Code CBA + Espace Personnel :*\n"
            "https://web-production-c827d2f7.up.railway.app/cba/rejoindre\n\n"
            "📞 *Infos / WhatsApp :* +228 78 26 10 96 / +228 71 80 12 64\n"
            "📍 *Prérequis :* Smartphone & Motivation · Avédji Limousine, Carrefour Adroukpapé (Face Monsieur Thé)"
        )
        if not conn.execute("SELECT id FROM whatsapp_templates WHERE name = ?", (cba_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO whatsapp_templates (name, body, created_at) VALUES (?, ?, ?)",
                (cba_tpl_name, cba_wa_body, now_seed),
            )
        cba_email_subject = "🚀 Job Étudiant — Rejoignez les 500 Campus Business Ambassadors (CBA) · MSF GROUP"
        cba_email_body = (
            "Bonjour {prenom},\n\n"
            "MSF GROUP lance le recrutement de son réseau commercial : 500 Campus Business Ambassadors (CBA) à Lomé !\n\n"
            "Votre mission :\n"
            "Faire connaître les formations MSF GROUP (Anglais, Informatique, IA & Automatisation), identifier les besoins et orienter les prospects vers le centre.\n\n"
            "Vos avantages :\n"
            "- Formation commerciale pratique offerte (2 jours)\n"
            "- Commissions : 1 000 à 5 000 FCFA par vente validée\n"
            "- Coaching, réseau & primes mensuelles\n"
            "- Candidature 100 % gratuite, sans frais d'entrée ni obligation d'achat (compatible avec vos études)\n\n"
            "Postulez en ligne dès maintenant et recevez automatiquement votre Code CBA officiel :\n"
            "https://web-production-c827d2f7.up.railway.app/cba/rejoindre\n\n"
            "Infos / WhatsApp : +228 78 26 10 96 / +228 71 80 12 64\n"
            "Lieu : Avédji Limousine, Carrefour Adroukpapé (Face Monsieur Thé), Lomé\n\n"
            "L'équipe MSF GROUP"
        )
        if not conn.execute("SELECT id FROM email_templates WHERE name = ?", (cba_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO email_templates (name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (cba_tpl_name, cba_email_subject, cba_email_body, now_seed, now_seed),
            )

        # Seed Bootcamp Express 2027 (Sam. 19 & Dim. 20 Déc. 2026) — Training A4 Form + WA & Email Templates
        if not conn.execute("SELECT id FROM lead_forms WHERE slug = 'bootcamp-express-2027'").fetchone():
            bc27_cfg = {
                "org_name": "MSF GROUP",
                "badge": "Sam. 19 & Dim. 20 Déc. 2026 · 15 Places Limitées",
                "location": "MSF GROUP — Avédji Limousine, Carrefour Adroukpapé (En face de Monsieur Thé), Lomé",
                "primary_color": "#006e89",
                "whatsapp_number": "+228 78 26 10 96",
                "website": "msfenglishlearningacademy.com",
                "flyer_url": "/static/flyers/bootcamp-express-2027.jpg",
                "dossier_prefix": "BC2027",
                "tuition_fee": "10 000 FCFA (Individuel)",
                "registration_fee": "Offre Duo : 15 000 FCFA (2 pers.)",
                "total_fee": "10 000 FCFA",
                "sessions": [
                    "👤 Tarif Individuel — 10 000 FCFA (1 place · App MSF offerte + livrables)",
                    "🎁 Offre Duo Spéciale Fêtes — 15 000 FCFA (2 places, -50% sur la 2ème place)",
                ],
                "levels": [
                    "Étudiant / Jeune Diplômé",
                    "Salarié / Cadre d'entreprise",
                    "Entrepreneur / Indépendant",
                    "Recherche d'opportunités / Remote Work",
                ],
                "objectives": [
                    "1. Faire le bilan complet de votre année 2026 (réussites, blocages, acquis)",
                    "2. Déterminer vos objectifs précis pour 2027 (pro, financier, personnel)",
                    "3. Générer un plan d'action 2027 pragmatique avec ChatGPT & Gemini",
                    "4. Créer CV international (FR/EN), profil LinkedIn & simulations en anglais pro",
                ],
                "payment_methods": [
                    "Mixx by Yas (TMoney)",
                    "Flooz (Moov Money)",
                    "Espèces (sur place Avédji)",
                ],
                "custom_fields": [],
            }
            conn.execute(
                """
                INSERT INTO lead_forms (slug, title, subtitle, cta_text, tag, redirect_url, form_kind, config_json, submissions_count, created_at)
                VALUES (?, ?, ?, ?, ?, '', 'training', ?, 0, ?)
                """,
                (
                    "bootcamp-express-2027",
                    "Bootcamp Express : Démarrer 2027 avec une Longueur d'Avance",
                    "Samedi 19 & Dimanche 20 Décembre 2026 (09h00 – 15h00, 100 % Pratique) · Bilan 2026, Plan d'Action 2027 IA, CV International, Anglais Pro & Application Exclusive MSF Group offerte.",
                    "✅ Réserver ma place (15 places max)",
                    "Bootcamp Express 2027, Inscrit Formation",
                    _json.dumps(bc27_cfg, ensure_ascii=False),
                    now_seed,
                ),
            )

        bc27_tpl_name = "🚀 Bootcamp Express 2027 — Démarrer 2027 (19 & 20 Déc. 2026)"
        bc27_wa_body = (
            "Bonjour {prenom} 👋\n\n"
            "🚀 *NE SUBISSEZ PAS 2027 : PRÉPAREZ-LA MAINTENANT !* 🚀\n"
            "En un seul week-end intensif avec *MSF GROUP*, faites le bilan de votre année, bâtissez votre stratégie de réussite et repartez équipé des meilleurs outils numériques et linguistiques !\n\n"
            "🎯 *BOOTCAMP EXPRESS : BILAN, PLAN D'ACTION & COMPÉTENCES 2027*\n"
            "📅 *Dates : Samedi 19 & Dimanche 20 Décembre 2026 | ⏰ 09h00 – 15h00*\n"
            "📍 *Lieu :* MSF GROUP — Avédji Limousine, Carrefour Adroukpapé (En face de Monsieur Thé), Lomé\n\n"
            "🛠 *AU PROGRAMME (100 % PRATIQUE) :*\n"
            "1️⃣ Faire le bilan complet de votre année 2026\n"
            "2️⃣ Déterminer vos objectifs précis pour 2027\n"
            "3️⃣ Dresser un plan d'action concret et pragmatique avec l'IA (ChatGPT & Gemini)\n"
            "4️⃣ Préparer vos fondations : CV international (FR/EN), profil LinkedIn Remote Work & Anglais professionnel\n\n"
            "🎁 *VOS LIVRABLES OFFERTS À LA FIN :*\n"
            "📱 L'Application exclusive conçue par MSF Group installée pour suivre vos objectifs 2027 !\n"
            "📋 Votre Plan d'Action 2027 + CV (FR/EN) + Profil LinkedIn optimisé + Attestation MSF Group\n\n"
            "💰 *PARTICIPATION : 10 000 FCFA seulement !*\n"
            "🎁 *OFFRE DUO SPÉCIALE FÊTES : Venez à deux pour 15 000 FCFA (-50 % sur la 2ème place) !*\n"
            "⚠️ *Places limitées à 15 participants.*\n\n"
            "🎟️ *Réservez votre place en 1 clic ici :*\n"
            "https://web-production-c827d2f7.up.railway.app/event/bootcamp-express-2027\n\n"
            "📲 *WhatsApp / Appel :* +228 78 26 10 96 / +228 71 80 12 64"
        )
        if not conn.execute("SELECT id FROM whatsapp_templates WHERE name = ?", (bc27_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO whatsapp_templates (name, body, created_at) VALUES (?, ?, ?)",
                (bc27_tpl_name, bc27_wa_body, now_seed),
            )
        bc27_email_subject = "🚀 Bootcamp Express : Démarrer 2027 avec une Longueur d'Avance (19 & 20 Déc.) — MSF GROUP"
        bc27_email_body = (
            "Bonjour {prenom},\n\n"
            "Ne laissez pas 2027 commencer sans une feuille de route claire et des outils performants !\n"
            "MSF GROUP vous invite au Bootcamp Express : Démarrer 2027 avec une Longueur d'Avance — Samedi 19 & Dimanche 20 Décembre 2026 (09h00 – 15h00, 100 % pratique).\n\n"
            "Programme détaillé (5 modules) :\n"
            "• Jour 1 (Sam. 19 Déc.) 09h00–10h30 · Module 1 : Bilan complet de l'année 2026\n"
            "• Jour 1 (Sam. 19 Déc.) 10h30–12h30 · Module 2 : Objectifs & Plan d'Action 2027 avec ChatGPT & Gemini\n"
            "• Jour 1 (Sam. 19 Déc.) 13h00–15h00 · Module 3 : Fondations Pro & Remote Work (CV international FR/EN & LinkedIn)\n"
            "• Jour 2 (Dim. 20 Déc.) 09h00–13h00 · Module 4 : Anglais Pro, rédaction d'e-mails & simulations d'entretiens\n"
            "• Jour 2 (Dim. 20 Déc.) 13h30–15h00 · Module 5 : Installation de l'Application Exclusive MSF Group & Clôture\n\n"
            "Vos 4 livrables garantis inclus :\n"
            "- Application Exclusive MSF Group OFFERTE (installée sur votre appareil pour suivre vos objectifs 2027)\n"
            "- Plan d'Action 2027 complet, structuré et chiffré\n"
            "- Pack Carrière International (CV FR/EN + Profil LinkedIn IA)\n"
            "- Attestation de Participation MSF Group\n\n"
            "Participation : 10 000 FCFA (Individuel) · Offre Duo Spéciale Fêtes : 15 000 FCFA pour 2 personnes (-50% sur la 2ème place).\n"
            "Places limitées à 15 participants — Venez avec votre smartphone (et ordinateur portable si possible).\n"
            "Lieu : MSF GROUP — Avédji Limousine, Carrefour Adroukpapé (En face de Monsieur Thé), Lomé\n"
            "Infos / WhatsApp : +228 78 26 10 96 / +228 71 80 12 64\n\n"
            "Réservez votre place en ligne ici :\n"
            "https://web-production-c827d2f7.up.railway.app/event/bootcamp-express-2027\n\n"
            "L'équipe MSF GROUP"
        )
        if not conn.execute("SELECT id FROM email_templates WHERE name = ?", (bc27_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO email_templates (name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (bc27_tpl_name, bc27_email_subject, bc27_email_body, now_seed, now_seed),
            )

        msf_exec_tpl_name = "🏢 Présentation Officielle — MSF GROUP (Standard Executive)"
        msf_exec_subject = "MSF GROUP — Votre partenaire en Formation, IA & Transformation Digitale"
        msf_exec_body = (
            '<div style="background:#f8fafc;padding:24px 12px;font-family:Arial,Helvetica,sans-serif;color:#0f172a;">'
            '<div style="max-width:600px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-top:4px solid #0095b6;border-radius:10px;overflow:hidden;">'
            '<div style="padding:28px 32px 18px;border-bottom:1px solid #f1f5f9;">'
            '<img src="https://web-production-c827d2f7.up.railway.app/static/img/msf-group-logo.png" alt="MSF GROUP" style="height:44px;width:auto;display:block;border:0;margin:0 0 8px 0;" />'
            '<div style="font-size:12px;color:#64748b;margin-top:3px;letter-spacing:0.02em;">Formation d&#39;Excellence &bull; Intelligence Artificielle &bull; Solutions Digitales</div>'
            '</div>'
            '<div style="padding:28px 32px;font-size:14.5px;line-height:1.65;color:#1e293b;">'
            '<p style="margin:0 0 16px;">Bonjour {prenom},</p>'
            '<p style="margin:0 0 16px;">Nous accompagnons les dirigeants, équipes et professionnels dans l&#39;accélération de leurs compétences et de leur performance opérationnelle à travers des solutions concrètes, orientées résultats.</p>'
            '<p style="margin:0 0 18px;font-weight:700;color:#02283d;">Nos trois pôles d&#39;intervention :</p>'
            '<div style="margin:0 0 14px;padding:10px 14px;border-left:3px solid #0095b6;background:#f8fafc;">'
            '<strong style="color:#02283d;">1. Formation Professionnelle &amp; Langues</strong><br/>'
            '<span style="font-size:13.5px;color:#475569;">Programmes pratiques (90 % mise en situation) : Anglais professionnel, IA appliquée, bureautique avancée et certificats métiers.</span>'
            '</div>'
            '<div style="margin:0 0 14px;padding:10px 14px;border-left:3px solid #0095b6;background:#f8fafc;">'
            '<strong style="color:#02283d;">2. Transformation Digitale &amp; Solutions PME</strong><br/>'
            '<span style="font-size:13.5px;color:#475569;">Déploiement de plateformes de gestion, CRM, automatisations WhatsApp/Email et mini-applications métiers sur mesure.</span>'
            '</div>'
            '<div style="margin:0 0 22px;padding:10px 14px;border-left:3px solid #0095b6;background:#f8fafc;">'
            '<strong style="color:#02283d;">3. Conseil, Workshops &amp; Accompagnement</strong><br/>'
            '<span style="font-size:13.5px;color:#475569;">Séminaires exécutifs, audits organisationnels et plans d&#39;action chiffrés pour structurer votre croissance.</span>'
            '</div>'
            '<div style="text-align:center;margin:26px 0 16px;">'
            '<a href="https://web-production-c827d2f7.up.railway.app/catalogue" style="display:inline-block;background:#02283d;color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;padding:12px 26px;border-radius:7px;">Découvrir nos solutions</a>'
            '</div>'
            '<p style="text-align:center;margin:0 0 22px;font-size:13px;color:#475569;">'
            'Souhaitez-vous échanger 15 minutes ? <a href="https://web-production-c827d2f7.up.railway.app/rdv" style="color:#006e89;font-weight:700;text-decoration:underline;">Planifier un rendez-vous</a>'
            '</p>'
            '<p style="margin:0;color:#1e293b;">Bien cordialement,</p>'
            '<p style="margin:6px 0 0;"><strong style="color:#02283d;">La Direction — MSF GROUP</strong></p>'
            '</div>'
            '<div style="padding:16px 32px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#64748b;line-height:1.5;">'
            'Avédji Limousine (Face M. Thé), Lomé &mdash; Togo<br/>'
            'Tél. / WhatsApp : +228 78 26 10 96 &nbsp;|&nbsp; +228 71 80 12 64<br/>'
            'Email : micro.optima.workshops@gmail.com'
            '</div>'
            '</div>'
            '</div>'
        )
        if not conn.execute("SELECT id FROM email_templates WHERE name = ?", (msf_exec_tpl_name,)).fetchone():
            conn.execute(
                "INSERT INTO email_templates (name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (msf_exec_tpl_name, msf_exec_subject, msf_exec_body, now_seed, now_seed),
            )
        else:
            conn.execute(
                "UPDATE email_templates SET body = ?, updated_at = ? WHERE name = ? AND body NOT LIKE '%msf-group-logo.png%'",
                (msf_exec_body, now_seed, msf_exec_tpl_name),
            )
        # Idempotent migration from previous Railway domain to current live URL
        old_dom = "web-production-fd47a0da.up.railway.app"
        new_dom = "web-production-c827d2f7.up.railway.app"
        conn.execute(
            "UPDATE email_templates SET body = REPLACE(body, ?, ?) WHERE body LIKE ?",
            (old_dom, new_dom, f"%{old_dom}%"),
        )
        conn.execute(
            "UPDATE workspaces SET public_base_url = REPLACE(public_base_url, ?, ?) WHERE public_base_url LIKE ?",
            (old_dom, new_dom, f"%{old_dom}%"),
        )
        try:
            conn.execute(
                "UPDATE wa_templates SET body = REPLACE(body, ?, ?) WHERE body LIKE ?",
                (old_dom, new_dom, f"%{old_dom}%"),
            )
        except sqlite3.OperationalError:
            pass
        seg_cnt = conn.execute("SELECT COUNT(*) FROM smart_segments").fetchone()[0]
        if seg_cnt == 0:
            now_s = datetime.now().isoformat(timespec="seconds")
            defaults = [
                ("🔥 Top Leads Pro (Score ≥ 60)", '{"email_type":"pro","min_score":60}'),
                ("💼 Emails Pro jamais contactés", '{"email_type":"pro","status":"new"}'),
                ("📞 Contacts avec téléphone", '{"has_phone":true}'),
            ]
            for sname, sjson in defaults:
                conn.execute(
                    "INSERT INTO smart_segments (name, filters_json, created_at) VALUES (?, ?, ?)",
                    (sname, sjson, now_s),
                )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_email ON contacts(email)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_source ON contacts(source_type)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_status ON contacts(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_type ON contacts(email_type)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_ws ON contacts(workspace_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_score ON contacts(lead_score DESC, updated_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_activities_contact ON contact_activities(contact_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_contact_done ON contact_tasks(contact_id, done)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_email_logs_contact ON email_logs(contact_id, sent_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_seq_enroll_due ON sequence_enrollments(sequence_id, state, next_send_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_form_subs_form ON form_submissions(form_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_ws ON student_payments(workspace_id)")

        # Multi-tenant isolation migrations: add workspace_id DEFAULT 1 to all previously global tables
        for _mt_tbl in (
            "whatsapp_templates",
            "email_templates",
            "social_post_templates",
            "tracked_links",
            "automation_rules",
            "smtp_accounts",
            "social_channels",
            "social_messages",
            "whatsapp_contacts",
            "whatsapp_messages",
        ):
            try:
                _cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({_mt_tbl})").fetchall()}
                if _cols and "workspace_id" not in _cols:
                    conn.execute(f"ALTER TABLE {_mt_tbl} ADD COLUMN workspace_id INTEGER NOT NULL DEFAULT 1")
            except Exception:
                pass

        # Rebuild whatsapp_contacts if legacy schema had global jid PRIMARY KEY (needs UNIQUE(workspace_id, jid))
        try:
            _wc_sql_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='whatsapp_contacts'"
            ).fetchone()
            _wc_sql_norm = " ".join((_wc_sql_row["sql"] or "").upper().split()) if _wc_sql_row else ""
            if "JID TEXT PRIMARY KEY" in _wc_sql_norm or "PRIMARY KEY (JID)" in _wc_sql_norm or "PRIMARY KEY(JID)" in _wc_sql_norm:
                conn.execute("ALTER TABLE whatsapp_contacts RENAME TO whatsapp_contacts_legacy_mt")
                conn.execute(
                    """
                    CREATE TABLE whatsapp_contacts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        workspace_id INTEGER NOT NULL DEFAULT 1,
                        jid TEXT NOT NULL,
                        phone TEXT NOT NULL,
                        name TEXT DEFAULT '',
                        notify TEXT DEFAULT '',
                        contact_id INTEGER,
                        last_synced_at TEXT NOT NULL,
                        UNIQUE(workspace_id, jid)
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO whatsapp_contacts (workspace_id, jid, phone, name, notify, contact_id, last_synced_at)
                    SELECT COALESCE(workspace_id, 1), jid, phone, name, notify, contact_id, last_synced_at
                    FROM whatsapp_contacts_legacy_mt
                    """
                )
                conn.execute("DROP TABLE whatsapp_contacts_legacy_mt")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_wa_contacts_ws_jid ON whatsapp_contacts(workspace_id, jid)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_wa_msg_ws_sent ON whatsapp_messages(workspace_id, sent_at)")
        except Exception:
            pass

        # One-time safe cleanup of MSF default seeds previously leaked into client workspaces (ws_id > 1)
        try:
            _msf_cohorts = (
                "BC27-AVEDJI", "ANGPRO-ONLINE", "IARS-2027", "CUPPE-2027",
                "AUTOSANTE-2027", "HOMEKIDS-2027", "CAP2027-S2",
            )
            _ph = ",".join("?" * len(_msf_cohorts))
            conn.execute(
                f"""
                DELETE FROM academy_cohorts
                WHERE COALESCE(workspace_id, 1) > 1
                  AND code IN ({_ph})
                  AND id NOT IN (SELECT DISTINCT cohort_id FROM academy_enrollments WHERE cohort_id IS NOT NULL)
                """,
                _msf_cohorts,
            )
        except Exception:
            pass
        try:
            conn.execute(
                """
                DELETE FROM catalog_items
                WHERE COALESCE(workspace_id, 1) > 1
                  AND slug LIKE '%-ws' || CAST(workspace_id AS TEXT)
                  AND id NOT IN (SELECT DISTINCT item_id FROM catalog_orders WHERE item_id IS NOT NULL)
                """
            )
        except Exception:
            pass
        try:
            _msf_roles = (
                "dg", "dir_adj", "resp_pedago", "resp_com", "com_terrain",
                "community_mgr", "secretaire", "comptable", "it_auto",
            )
            _ph_r = ",".join("?" * len(_msf_roles))
            conn.execute(
                f"""
                DELETE FROM team_ops_members
                WHERE COALESCE(workspace_id, 1) > 1
                  AND role_key IN ({_ph_r})
                  AND id NOT IN (SELECT DISTINCT member_id FROM team_ops_dispatch_log WHERE member_id IS NOT NULL)
                """,
                _msf_roles,
            )
        except Exception:
            pass
        # Fix legacy Railway domain and broken logo paths inside sequence_steps
        try:
            conn.execute(
                "UPDATE sequence_steps SET body = REPLACE(body, 'web-production-fd47a0da.up.railway.app', 'web-production-c827d2f7.up.railway.app') "
                "WHERE body LIKE '%web-production-fd47a0da.up.railway.app%'"
            )
            conn.execute(
                "UPDATE sequence_steps SET body = REPLACE(body, '/static/logo.png', '/static/img/msf-group-logo.png') "
                "WHERE body LIKE '%/static/logo.png%'"
            )
        except Exception:
            pass
        # Clean up leaked default MSF inventory items & SOPs from client workspaces (ws_id > 1)
        try:
            conn.execute(
                """
                DELETE FROM inventory_items
                WHERE COALESCE(workspace_id, 1) > 1
                  AND sku IN ('TSHIRT-MSF', 'KIT-VIP-MSF', 'LIVRE-ANG-01', 'LIVRE-ZERO-BLOC')
                  AND id NOT IN (SELECT DISTINCT item_id FROM inventory_movements WHERE item_id IS NOT NULL)
                """
            )
            conn.execute(
                """
                DELETE FROM governance_sops
                WHERE COALESCE(workspace_id, 1) > 1
                  AND (owner_role LIKE '%MSF%' OR rules_text LIKE '%MSF GROUP%' OR rules_text LIKE '%Avédji%')
                """
            )
        except Exception:
            pass

        # Auto-migrate reminder flags on appointments + issued_licenses table for SaaS Reseller Console
        appt_cols = {r["name"] for r in conn.execute("PRAGMA table_info(appointments)").fetchall()}
        if "reminded_j1" not in appt_cols:
            conn.execute("ALTER TABLE appointments ADD COLUMN reminded_j1 INTEGER DEFAULT 0")
        if "reminded_h2" not in appt_cols:
            conn.execute("ALTER TABLE appointments ADD COLUMN reminded_h2 INTEGER DEFAULT 0")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS issued_licenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_name TEXT NOT NULL,
                plan TEXT NOT NULL,
                exp_date TEXT NOT NULL,
                max_contacts INTEGER DEFAULT 25000,
                license_key TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        # Idempotent migrations for commercial subscription licensing (binding, revocation, billing)
        lic_cols = {r["name"] for r in conn.execute("PRAGMA table_info(issued_licenses)").fetchall()}
        if "status" not in lic_cols:
            conn.execute("ALTER TABLE issued_licenses ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        if "bound_workspace_id" not in lic_cols:
            conn.execute("ALTER TABLE issued_licenses ADD COLUMN bound_workspace_id INTEGER")
        if "activated_at" not in lic_cols:
            conn.execute("ALTER TABLE issued_licenses ADD COLUMN activated_at TEXT DEFAULT ''")
        if "price_fcfa" not in lic_cols:
            conn.execute("ALTER TABLE issued_licenses ADD COLUMN price_fcfa INTEGER DEFAULT 0")
        if "client_phone" not in lic_cols:
            conn.execute("ALTER TABLE issued_licenses ADD COLUMN client_phone TEXT DEFAULT ''")
        if "client_email" not in lic_cols:
            conn.execute("ALTER TABLE issued_licenses ADD COLUMN client_email TEXT DEFAULT ''")
        if "notes" not in lic_cols:
            conn.execute("ALTER TABLE issued_licenses ADD COLUMN notes TEXT DEFAULT ''")
        if "revoked_at" not in lic_cols:
            conn.execute("ALTER TABLE issued_licenses ADD COLUMN revoked_at TEXT DEFAULT ''")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                enabled INTEGER DEFAULT 1,
                trigger_event TEXT NOT NULL,
                condition_json TEXT DEFAULT '{}',
                action_type TEXT NOT NULL,
                action_config_json TEXT DEFAULT '{}',
                runs_count INTEGER DEFAULT 0,
                last_run_at TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS quotes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                quote_num TEXT UNIQUE NOT NULL,
                doc_type TEXT DEFAULT 'devis',
                contact_id INTEGER,
                client_name TEXT NOT NULL,
                client_company TEXT DEFAULT '',
                client_phone TEXT DEFAULT '',
                client_email TEXT DEFAULT '',
                title TEXT NOT NULL,
                items_json TEXT DEFAULT '[]',
                subtotal REAL DEFAULT 0,
                discount REAL DEFAULT 0,
                tax_rate REAL DEFAULT 0,
                total_amount REAL DEFAULT 0,
                currency TEXT DEFAULT 'FCFA',
                valid_until TEXT DEFAULT '',
                status TEXT DEFAULT 'sent',
                notes TEXT DEFAULT '',
                payment_id INTEGER,
                workspace_id INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_quotes_ws ON quotes(workspace_id)")
        q_cols = {r["name"] for r in conn.execute("PRAGMA table_info(quotes)").fetchall()}
        for col, ddl in (
            ("signed_by", "TEXT DEFAULT ''"),
            ("signed_at", "TEXT DEFAULT ''"),
            ("signature_data", "TEXT DEFAULT ''"),
            ("signature_hash", "TEXT DEFAULT ''"),
            ("signed_ip", "TEXT DEFAULT ''"),
        ):
            if col not in q_cols:
                conn.execute(f"ALTER TABLE quotes ADD COLUMN {col} {ddl}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vip_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                subtitle TEXT DEFAULT '',
                event_date TEXT DEFAULT '',
                event_time TEXT DEFAULT '09:00',
                location TEXT DEFAULT '',
                price REAL DEFAULT 10000,
                currency TEXT DEFAULT 'FCFA',
                capacity INTEGER DEFAULT 100,
                speakers_json TEXT DEFAULT '[]',
                perks_json TEXT DEFAULT '[]',
                trial_days INTEGER DEFAULT 7,
                workspace_id INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """
        )
        vip_cols = {r["name"] for r in conn.execute("PRAGMA table_info(vip_events)").fetchall()}
        if "pro_price" not in vip_cols:
            conn.execute("ALTER TABLE vip_events ADD COLUMN pro_price REAL DEFAULT 25000")
        if "flyer_url" not in vip_cols:
            conn.execute("ALTER TABLE vip_events ADD COLUMN flyer_url TEXT DEFAULT ''")
        if "contact_phones" not in vip_cols:
            conn.execute("ALTER TABLE vip_events ADD COLUMN contact_phones TEXT DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS event_registrations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                ticket_code TEXT UNIQUE NOT NULL,
                contact_id INTEGER,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT DEFAULT '',
                company TEXT DEFAULT '',
                tshirt_size TEXT DEFAULT 'L',
                payment_method TEXT DEFAULT 'TMoney',
                payment_ref TEXT DEFAULT '',
                payment_status TEXT DEFAULT 'pending',
                amount_paid REAL DEFAULT 0,
                checked_in INTEGER DEFAULT 0,
                checked_in_at TEXT DEFAULT '',
                trial_license_key TEXT DEFAULT '',
                referred_by TEXT DEFAULT '',
                rep_username TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        evt_cols = {r["name"] for r in conn.execute("PRAGMA table_info(event_registrations)").fetchall()}
        if "rep_username" not in evt_cols:
            conn.execute("ALTER TABLE event_registrations ADD COLUMN rep_username TEXT DEFAULT ''")
        if "ticket_tier" not in evt_cols:
            conn.execute("ALTER TABLE event_registrations ADD COLUMN ticket_tier TEXT DEFAULT 'etudiant'")
        if "ticket_price" not in evt_cols:
            conn.execute("ALTER TABLE event_registrations ADD COLUMN ticket_price REAL DEFAULT 10000")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_evt_reg_event ON event_registrations(event_id)")

        # Clean up legacy unresolved WhatsApp @lid ghost records (fake 14-15 digit numbers)
        conn.execute("DELETE FROM whatsapp_messages WHERE jid LIKE '%@lid' OR LENGTH(REPLACE(phone, '+', '')) >= 14")
        conn.execute("DELETE FROM whatsapp_contacts WHERE jid LIKE '%@lid' OR LENGTH(REPLACE(phone, '+', '')) >= 14")
        conn.execute(
            "DELETE FROM contacts WHERE source_type = 'whatsapp' AND email LIKE 'wa.%@whatsapp.local' "
            "AND LENGTH(REPLACE(phone, '+', '')) >= 14"
        )
        try:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_appt_active_slot "
                "ON appointments(appointment_date, appointment_time) WHERE status != 'cancelled'"
            )
        except sqlite3.IntegrityError:
            pass

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS catalog_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                workspace_id INTEGER DEFAULT 1,
                category TEXT DEFAULT 'pole_1',
                pole_label TEXT DEFAULT '',
                title TEXT NOT NULL,
                subtitle TEXT DEFAULT '',
                description TEXT DEFAULT '',
                item_format TEXT DEFAULT 'service',
                price REAL DEFAULT 0,
                currency TEXT DEFAULT 'FCFA',
                delivery_url TEXT DEFAULT '',
                stock INTEGER DEFAULT -1,
                is_active INTEGER DEFAULT 1,
                featured INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cat_items_ws ON catalog_items(workspace_id)")
        cat_cols = {r["name"] for r in conn.execute("PRAGMA table_info(catalog_items)").fetchall()}
        if "image_url" not in cat_cols:
            conn.execute("ALTER TABLE catalog_items ADD COLUMN image_url TEXT DEFAULT ''")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS catalog_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_ref TEXT UNIQUE NOT NULL,
                workspace_id INTEGER DEFAULT 1,
                item_id INTEGER NOT NULL,
                item_title TEXT NOT NULL,
                item_format TEXT DEFAULT 'service',
                quantity INTEGER DEFAULT 1,
                unit_price REAL DEFAULT 0,
                total_amount REAL DEFAULT 0,
                customer_name TEXT NOT NULL,
                customer_phone TEXT NOT NULL,
                customer_email TEXT DEFAULT '',
                delivery_address TEXT DEFAULT '',
                payment_method TEXT DEFAULT 'TMoney',
                payment_ref TEXT DEFAULT '',
                payment_status TEXT DEFAULT 'pending',
                rep_username TEXT DEFAULT '',
                contact_id INTEGER,
                download_token TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cat_orders_ws ON catalog_orders(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS privilege_vouchers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                workspace_id INTEGER DEFAULT 1,
                channel_tag TEXT DEFAULT 'VIP15K',
                rep_username TEXT DEFAULT '',
                holder_name TEXT DEFAULT '',
                holder_phone TEXT DEFAULT '',
                holder_email TEXT DEFAULT '',
                interest_pole TEXT DEFAULT '',
                value_amount REAL DEFAULT 15000,
                status TEXT DEFAULT 'issued',
                expires_at TEXT DEFAULT '',
                bonus_data_sent INTEGER DEFAULT 0,
                contact_id INTEGER,
                created_at TEXT NOT NULL,
                checked_in_at TEXT DEFAULT ''
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_vouchers_ws ON privilege_vouchers(workspace_id)")

        # Add workspace_id column safely to secondary tables for SaaS multi-tenancy
        for tbl in ("lead_forms", "sequences", "smart_segments", "users"):
            tcols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
            if "workspace_id" not in tcols:
                conn.execute(f"ALTER TABLE {tbl} ADD COLUMN workspace_id INTEGER DEFAULT 1")
                conn.execute(f"UPDATE {tbl} SET workspace_id = 1 WHERE workspace_id IS NULL")

        ucols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "phone" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN phone TEXT DEFAULT ''")
        if "email" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN email TEXT DEFAULT ''")

        # Rebuild users table if legacy schema enforced global UNIQUE(username) instead of UNIQUE(workspace_id, username)
        _u_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        _u_sql_norm = " ".join((_u_sql_row["sql"] or "").upper().split()) if _u_sql_row else ""
        if "USERNAME TEXT UNIQUE" in _u_sql_norm or (
            "UNIQUE(USERNAME)" in _u_sql_norm and "WORKSPACE_ID, USERNAME" not in _u_sql_norm
        ):
            conn.execute("ALTER TABLE users RENAME TO users_legacy_mt")
            conn.execute(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL,
                    display_name TEXT DEFAULT '',
                    role TEXT DEFAULT 'admin',
                    password_hash TEXT NOT NULL,
                    workspace_id INTEGER NOT NULL DEFAULT 1,
                    phone TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(workspace_id, username)
                )
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO users (id, username, display_name, role, password_hash, workspace_id, phone, email, created_at)
                SELECT id, username, COALESCE(display_name, ''), COALESCE(role, 'admin'), password_hash,
                       COALESCE(workspace_id, 1), COALESCE(phone, ''), COALESCE(email, ''), created_at
                FROM users_legacy_mt
                """
            )
            conn.execute("DROP TABLE users_legacy_mt")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_ws_username ON users(workspace_id, username)")

        # Safe migration: audit_logs.workspace_id for strict per-tenant audit isolation
        al_cols = {r["name"] for r in conn.execute("PRAGMA table_info(audit_logs)").fetchall()}
        if "workspace_id" not in al_cols:
            conn.execute("ALTER TABLE audit_logs ADD COLUMN workspace_id INTEGER DEFAULT 1")
            conn.execute("UPDATE audit_logs SET workspace_id = 1 WHERE workspace_id IS NULL")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_logs_ws ON audit_logs(workspace_id, id)")

        # Safe migration: email_logs.workspace_id & contact_tasks.workspace_id
        el_cols = {r["name"] for r in conn.execute("PRAGMA table_info(email_logs)").fetchall()}
        if "workspace_id" not in el_cols:
            conn.execute("ALTER TABLE email_logs ADD COLUMN workspace_id INTEGER DEFAULT 1")
            conn.execute(
                "UPDATE email_logs SET workspace_id = COALESCE((SELECT c.workspace_id FROM contacts c WHERE c.id = email_logs.contact_id), 1) WHERE workspace_id IS NULL"
            )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_email_logs_ws ON email_logs(workspace_id, id)")

        ct_cols = {r["name"] for r in conn.execute("PRAGMA table_info(contact_tasks)").fetchall()}
        if "workspace_id" not in ct_cols:
            conn.execute("ALTER TABLE contact_tasks ADD COLUMN workspace_id INTEGER DEFAULT 1")
            conn.execute(
                "UPDATE contact_tasks SET workspace_id = COALESCE((SELECT c.workspace_id FROM contacts c WHERE c.id = contact_tasks.contact_id), 1) WHERE workspace_id IS NULL"
            )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_contact_tasks_ws ON contact_tasks(workspace_id, done, due_date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_smart_segments_ws ON smart_segments(workspace_id, id)")

        # Safe migration: import_logs.workspace_id
        il_cols = {r["name"] for r in conn.execute("PRAGMA table_info(import_logs)").fetchall()}
        if "workspace_id" not in il_cols:
            conn.execute("ALTER TABLE import_logs ADD COLUMN workspace_id INTEGER DEFAULT 1")
            conn.execute("UPDATE import_logs SET workspace_id = 1 WHERE workspace_id IS NULL")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_import_logs_ws ON import_logs(workspace_id, id)")

        # Safe migration: unguessable access_token on quotes & student_payments (anti-IDOR)
        for _sec_tbl in ("quotes", "student_payments"):
            _st_cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({_sec_tbl})").fetchall()}
            if "access_token" not in _st_cols:
                conn.execute(f"ALTER TABLE {_sec_tbl} ADD COLUMN access_token TEXT DEFAULT ''")
            _empty_rows = conn.execute(
                f"SELECT id FROM {_sec_tbl} WHERE COALESCE(access_token, '') = ''"
            ).fetchall()
            for _er in _empty_rows:
                conn.execute(
                    f"UPDATE {_sec_tbl} SET access_token = ? WHERE id = ?",
                    (secrets.token_hex(16), _er["id"]),
                )

        co_cols = {r["name"] for r in conn.execute("PRAGMA table_info(catalog_orders)").fetchall()}
        for col, ddl in (
            ("voucher_code", "TEXT DEFAULT ''"),
            ("discount_amount", "REAL DEFAULT 0"),
            ("items_json", "TEXT DEFAULT ''"),
        ):
            if col not in co_cols:
                conn.execute(f"ALTER TABLE catalog_orders ADD COLUMN {col} {ddl}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS commission_payouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                payee_type TEXT DEFAULT 'rep',
                payee_key TEXT NOT NULL,
                payee_name TEXT DEFAULT '',
                amount REAL NOT NULL,
                payment_method TEXT DEFAULT 'TMoney',
                payment_ref TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                paid_at TEXT NOT NULL,
                created_by TEXT DEFAULT 'admin'
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comm_payouts_ws ON commission_payouts(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS placement_tests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT DEFAULT '',
                english_score INTEGER DEFAULT 0,
                english_level TEXT DEFAULT 'A1',
                ai_score INTEGER DEFAULT 0,
                ai_profile TEXT DEFAULT 'Débutant',
                recommended_program TEXT DEFAULT '',
                rep_username TEXT DEFAULT '',
                contact_id INTEGER,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_placement_ws ON placement_tests(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS certificates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cert_code TEXT UNIQUE NOT NULL,
                workspace_id INTEGER DEFAULT 1,
                student_name TEXT NOT NULL,
                student_phone TEXT DEFAULT '',
                student_email TEXT DEFAULT '',
                program_title TEXT NOT NULL,
                pole_label TEXT DEFAULT '',
                grade TEXT DEFAULT 'Validé avec Mention',
                issued_date TEXT NOT NULL,
                contact_id INTEGER,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_certs_ws ON certificates(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS b2b_partners (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                partner_type TEXT DEFAULT 'ecole',
                org_name TEXT NOT NULL,
                contact_name TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                email TEXT DEFAULT '',
                city TEXT DEFAULT 'Lomé',
                stage TEXT DEFAULT 'prospect',
                next_action_date TEXT DEFAULT '',
                leads_collected INTEGER DEFAULT 0,
                estimated_value REAL DEFAULT 0,
                assigned_to TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_b2b_ws ON b2b_partners(workspace_id)")

        # Growth & Closing Hub: Objection Playbook + A/B Script Tracker & Ambassador Rewards
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS growth_playbooks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                category TEXT DEFAULT 'objection',
                title TEXT NOT NULL,
                objection_trigger TEXT DEFAULT '',
                script_a TEXT NOT NULL,
                script_b TEXT DEFAULT '',
                a_sent INTEGER DEFAULT 0,
                a_replies INTEGER DEFAULT 0,
                a_wins INTEGER DEFAULT 0,
                b_sent INTEGER DEFAULT 0,
                b_replies INTEGER DEFAULT 0,
                b_wins INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_growth_playbooks_ws ON growth_playbooks(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS referral_rewards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                ambassador_contact_id INTEGER NOT NULL,
                referral_code TEXT DEFAULT '',
                reward_label TEXT NOT NULL,
                amount REAL DEFAULT 0,
                status TEXT DEFAULT 'granted',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                paid_at TEXT DEFAULT ''
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_referral_rewards_ws ON referral_rewards(workspace_id)")

        if conn.execute("SELECT COUNT(*) FROM growth_playbooks").fetchone()[0] == 0:
            now_pb = datetime.now().isoformat(timespec="seconds")
            pb_seeds = [
                (
                    "objection",
                    "« C'est trop cher / Pas le budget »",
                    "Prix, budget, trop cher, 30 000 F, 25 000 F",
                    "Bonjour {prenom} ! Je comprends tout à fait. C'est justement pour rester accessible que la Formation Anglais Pratique est à 30 000 FCFA (5 000 FCFA d'inscription seulement pour bloquer votre place, puis paiement échelonné). Et pour démarrer à petit budget dès samedi, le Bootcamp IA & Anglais est à 10 000 F (Étudiants) / 25 000 F (Pros). Quel créneau vous arrange pour qu'on en parle 2 min ?",
                    "Bonjour {prenom}, voyez-le comme un investissement rentabilisé dès le 1er mois : avec l'anglais pro + l'IA, nos apprenants rédigent leurs dossiers 2x plus vite et visent de meilleurs postes. Vous pouvez réserver votre siège avec l'acompte d'inscription (5 000 F) et solder à la rentrée du 12 Décembre. On vous bloque une place ?",
                ),
                (
                    "objection",
                    "« Je n'ai pas le temps »",
                    "Pas le temps, occupé, travail, emploi du temps",
                    "C'est exactement pour les personnes très occupées que nous avons prévu 3 créneaux flexibles du lundi au vendredi (Matin 08h-11h, Midi 12h30-14h, Soir 18h30-20h) à Avédji Limousine ! Et si seule la fin de semaine est libre, notre Bootcamp IA & Anglais tient en seulement 2 samedis (12 & 19 Déc., 3h chacun). Quelle tranche horaire colle à votre agenda, {prenom} ?",
                    "Justement {prenom}, l'objectif de la méthode MSF est de vous faire gagner 3 à 5 heures par semaine grâce à l'IA tout en pratiquant l'anglais sur des cas réels. 1h30 le midi ou le soir suffit ! Voulez-vous tester le créneau de 12h30 ou celui de 18h30 ?",
                ),
                (
                    "objection",
                    "« Je vais réfléchir / Je reviens vers vous »",
                    "Réfléchir, plus tard, prochaine session",
                    "Avec plaisir {prenom} ! Petite précision utile : la rentrée du 12 Décembre 2026 approche et les groupes sont limités pour garantir la prise de parole à l'oral. Pendant que vous y réfléchissez, je peux vous envoyer le test de niveau gratuit (2 min) ou vous bloquer une option gratuite 48h sans engagement ?",
                    "Bien sûr {prenom}, prenez le temps nécessaire. Pour vous aider à décider concrètement, qu'est-ce qui vous fait encore hésiter : le programme, les horaires ou les modalités de règlement ?",
                ),
                (
                    "closing",
                    "« Envoyez-moi juste le programme / les infos »",
                    "Envoyez le programme, brochure, détails",
                    "Avec joie {prenom} ! Avant de vous envoyer exactement la bonne fiche, dites-moi en 1 mot : vous cherchez plutôt l'Anglais Pratique du quotidien/pro (rentrée 12 Déc.) ou le Bootcamp intensif IA & Anglais des samedis 12 & 19 Déc. ? Comme ça je vous envoie le bon flyer + le lien direct.",
                    "Je vous envoie tout ça tout de suite {prenom} ! Dites-moi juste si vous êtes plutôt Matin, Midi ou Soir (ou Samedis) afin que je joigne le calendrier exact du groupe qui correspond à votre niveau.",
                ),
                (
                    "objection",
                    "« Je suis débutant complet en Anglais / IA »",
                    "Débutant, nul en anglais, jamais utilisé l'IA",
                    "C'est notre spécialité {prenom} ! Notre méthode communicative est conçue pour tous les niveaux, sans jugement, avec 100 % de pratique dès la 1ère heure. En plus, au Bootcamp IA & Anglais, vous repartez avec votre propre assistant IA configuré étape par étape. Vous serez guidé(e) dès le premier mot !",
                    "Rassurez-vous {prenom} : 70 % de nos inscrits partent de zéro ou n'osent pas encore parler. C'est pour cela qu'on commence par un diagnostic gratuit pour vous placer dans un groupe homogène et bienveillant. On fait votre test rapide aujourd'hui ?",
                ),
                (
                    "relance",
                    "Relance suite Enquête / Pré-inscription non réglée",
                    "Enquête, attente paiement, panier abandonné",
                    "Bonjour {prenom} 👋 Merci encore pour votre intérêt chez MSF GROUP ({entreprise}) ! Il reste quelques places pour la session du 12 Décembre à Avédji Limousine. Souhaitez-vous finaliser votre inscription aujourd'hui ou passer faire un rapide bilan gratuit sur place ?",
                    "Bonjour {prenom}, petit rappel amical de MSF GROUP : votre pré-inscription est toujours ouverte mais les tarifs lancement (10 000 F Étudiants / 25 000 F Pros pour le Bootcamp IA & Anglais) arrivent bientôt à échéance. Répondez-moi « OUI » et je vous envoie le récapitulatif TMoney/Flooz !",
                ),
            ]
            for cat, title, trig, sa, sb in pb_seeds:
                conn.execute(
                    """
                    INSERT INTO growth_playbooks
                    (workspace_id, category, title, objection_trigger, script_a, script_b, created_at, updated_at)
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (cat, title, trig, sa, sb, now_pb, now_pb),
                )

        # Salle CODIR 3D & Plan d'Action Stratégique
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS codir_strategy (
                workspace_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                period_label TEXT DEFAULT 'Décembre 2026 – Mars 2027',
                vision TEXT DEFAULT '',
                global_objective TEXT NOT NULL,
                revenue_target REAL DEFAULT 3000000,
                clients_target INTEGER DEFAULT 120,
                meeting_agenda TEXT DEFAULT '',
                decisions_notes TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS codir_pillars (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                code TEXT DEFAULT 'S1',
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                owner_name TEXT DEFAULT '',
                target_metric TEXT DEFAULT '',
                progress INTEGER DEFAULT 0,
                status TEXT DEFAULT 'on_track',
                sort_order INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_codir_pillars_ws ON codir_pillars(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS codir_kpis (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                pillar_code TEXT DEFAULT 'GLOBAL',
                name TEXT NOT NULL,
                unit TEXT DEFAULT '',
                current_value REAL DEFAULT 0,
                target_value REAL DEFAULT 100,
                auto_metric TEXT DEFAULT '',
                owner_name TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_codir_kpis_ws ON codir_kpis(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS codir_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                pillar_code TEXT DEFAULT 'S1',
                title TEXT NOT NULL,
                owner_name TEXT DEFAULT '',
                priority TEXT DEFAULT 'high',
                due_date TEXT DEFAULT '',
                status TEXT DEFAULT 'in_progress',
                progress INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_codir_actions_ws ON codir_actions(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS codir_seats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                linked_username TEXT DEFAULT '',
                display_name TEXT NOT NULL,
                job_title TEXT NOT NULL,
                department TEXT DEFAULT 'Direction',
                seat_order INTEGER DEFAULT 0,
                suit_color TEXT DEFAULT '#02283d',
                skin_tone TEXT DEFAULT '#8d5524',
                hair_color TEXT DEFAULT '#1a1a1a',
                is_chair INTEGER DEFAULT 0,
                status_label TEXT DEFAULT 'En séance',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_codir_seats_ws ON codir_seats(workspace_id)")

        now_cd = datetime.now().isoformat(timespec="seconds")
        if conn.execute("SELECT COUNT(*) FROM codir_strategy WHERE workspace_id = 1").fetchone()[0] == 0:
            conn.execute(
                """
                INSERT INTO codir_strategy
                (workspace_id, title, period_label, vision, global_objective, revenue_target, clients_target, meeting_agenda, decisions_notes, updated_at)
                VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "Plan Stratégique de Croissance — MSF GROUP",
                    "Décembre 2026 – Mars 2027",
                    "Former et équiper les professionnels, étudiants et entreprises d'Afrique de l'Ouest grâce à l'alliance Anglais Pratique + Intelligence Artificielle appliquée.",
                    "Devenir la référence n°1 à Lomé en Formation Anglais Pratique & Maîtrise de l'IA appliquée, avec 3 000 000 FCFA de CA encaissé et 120 apprenants/clients actifs.",
                    3000000,
                    120,
                    "1. Point remises & remplissage Rentrée 12 Décembre (Anglais + Bootcamp IA)\n2. Activation Power Dialer sur la base ENQUETTE & réactivation devis/impayés\n3. Déploiement B2B Entreprises & Réseau Ambassadeurs (?ref=)",
                    "Priorité absolue T4 : convertir les pré-inscrits Bootcamp & relancer les dossiers ouverts sous 48h.",
                    now_cd,
                ),
            )
        if conn.execute("SELECT COUNT(*) FROM codir_pillars WHERE workspace_id = 1").fetchone()[0] == 0:
            pillars_seed = [
                ("S1", "Acquisition & Remplissage Formations", "Remplir les cohortes Anglais Pratique (30 000 F, rentrée 12 Déc.) et Bootcamp IA & Anglais (10 000 F / 25 000 F).", "Resp. Pédagogique & Formations", "60 places Bootcamp + 60 Anglais", 45, "on_track", 1),
                ("S2", "Machine de Closing CRM & WhatsApp", "Industrialiser la relance 1-à-1 via Power Dialer, campagnes WhatsApp ciblées, séquences 1-3-7 et radar d'impayés.", "Resp. Commercial & Closing", "Taux conversion >= 15%", 55, "on_track", 2),
                ("S3", "Développement B2B & Partenariats", "Signer des contrats Entreprises (Anglais Pro + IA), écoles partenaires et activer les Bons Privilèges 15 000 F.", "Directeur Général", "10 partenaires B2B signés", 30, "at_risk", 3),
                ("S4", "Expérience Client, Parrainage & Upsell", "Maximiser la rétention (> 95 %), activer les Ambassadeurs (?ref=) et upseller les apprenants vers les Pôles 2/3 & Boutique.", "Resp. Marketing & Digital", "25 filleuls convertis", 40, "on_track", 4),
            ]
            for code, title, desc, owner, tm, prog, st, so in pillars_seed:
                conn.execute(
                    """
                    INSERT INTO codir_pillars (workspace_id, code, title, description, owner_name, target_metric, progress, status, sort_order, created_at)
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (code, title, desc, owner, tm, prog, st, so, now_cd),
                )
        if conn.execute("SELECT COUNT(*) FROM codir_kpis WHERE workspace_id = 1").fetchone()[0] == 0:
            kpis_seed = [
                ("GLOBAL", "CA Encaissé Global", "FCFA", 0, 3000000, "revenue_collected", "Resp. Finance & Opérations"),
                ("GLOBAL", "Clients / Apprenants Convertis", "clients", 0, 120, "clients_count", "Resp. Commercial & Closing"),
                ("S1", "Places Bootcamp IA & Anglais Payées", "places", 0, 60, "bootcamp_paid", "Resp. Pédagogique & Formations"),
                ("S2", "Base Leads Qualifiés CRM", "leads", 0, 1500, "total_leads", "Resp. Marketing & Digital"),
                ("S2", "Taux de Conversion Global", "%", 0, 15, "conversion_rate", "Resp. Commercial & Closing"),
                ("S3", "Partenariats B2B & Écoles Signés", "contrats", 2, 10, "", "Directeur Général"),
            ]
            for pcode, name, unit, cur_v, tgt_v, auto_m, owner in kpis_seed:
                conn.execute(
                    """
                    INSERT INTO codir_kpis (workspace_id, pillar_code, name, unit, current_value, target_value, auto_metric, owner_name, updated_at)
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (pcode, name, unit, cur_v, tgt_v, auto_m, owner, now_cd),
                )
        if conn.execute("SELECT COUNT(*) FROM codir_actions WHERE workspace_id = 1").fetchone()[0] == 0:
            actions_seed = [
                ("S1", "Boucler 40 inscriptions Bootcamp IA & Anglais (12 & 19 Déc.)", "Resp. Commercial & Closing", "critical", "2026-12-10", "in_progress", 60, "Campagne WA ciblée + flyer Bootcamp."),
                ("S1", "Finaliser emplois du temps Matin/Midi/Soir Rentrée Anglais 12 Déc.", "Resp. Pédagogique & Formations", "high", "2026-12-08", "in_progress", 75, "3 créneaux validés à Avédji Limousine."),
                ("S2", "Traiter 100 % du tag ENQUETTE via File de Relance Rapide", "Resp. Commercial & Closing", "critical", "2026-12-09", "in_progress", 50, "Scripts Playbook A/B activés."),
                ("S2", "Réactiver tous les devis ouverts et billets en attente de paiement", "Resp. Finance & Opérations", "high", "2026-12-07", "todo", 25, "Suivi TMoney / Flooz via Radar."),
                ("S3", "Démarcher 15 DRH / DG à Lomé pour l'offre Anglais Pro + IA B2B", "Directeur Général", "high", "2026-12-18", "in_progress", 35, "Utiliser dossier pro & devis PDF."),
                ("S3", "Déployer 200 Bons Privilèges 15 000 F sur écoles & partenaires", "Resp. Marketing & Digital", "medium", "2026-12-15", "todo", 20, "Suivi Scorpion par QR code."),
                ("S4", "Activer 10 Ambassadeurs clés avec liens ?ref= et kits WhatsApp", "Resp. Marketing & Digital", "high", "2026-12-12", "in_progress", 40, "Prime par inscrit converti."),
                ("S4", "Publier 5 témoignages vidéo/statut WhatsApp des premiers apprenants", "Resp. Pédagogique & Formations", "medium", "2026-12-20", "todo", 10, "Preuve sociale Bootcamp."),
            ]
            for pcode, title, owner, prio, due, st, prog, notes in actions_seed:
                conn.execute(
                    """
                    INSERT INTO codir_actions (workspace_id, pillar_code, title, owner_name, priority, due_date, status, progress, notes, created_at, updated_at)
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (pcode, title, owner, prio, due, st, prog, notes, now_cd, now_cd),
                )
        if conn.execute("SELECT COUNT(*) FROM codir_seats WHERE workspace_id = 1").fetchone()[0] == 0:
            seats_seed = [
                ("admin", "Directeur Général", "Président / DG", "Direction Générale", 1, "#02283d", "#8d5524", "#111827", 1, "Préside la séance"),
                ("", "Resp. Commercial & Closing", "Dir. Commercial", "Ventes & Closing", 2, "#006e89", "#6f4122", "#111827", 0, "En séance"),
                ("", "Resp. Pédagogique & Formations", "Dir. Pédagogique", "Académique & IA", 3, "#0e89ab", "#a5694f", "#1f2937", 0, "En séance"),
                ("", "Resp. Marketing & Digital", "Head of Growth", "Acquisition & Digital", 4, "#312e81", "#c68642", "#111827", 0, "En séance"),
                ("", "Resp. Finance & Opérations", "DAF / Opérations", "Finances & Contrôle", 5, "#78350f", "#7b4b2a", "#1f2937", 0, "En séance"),
            ]
            for lu, dn, jt, dept, so, sc, sk, hc, ic, sl in seats_seed:
                conn.execute(
                    """
                    INSERT INTO codir_seats
                    (workspace_id, linked_username, display_name, job_title, department, seat_order, suit_color, skin_tone, hair_color, is_chair, status_label, created_at)
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (lu, dn, jt, dept, so, sc, sk, hc, ic, sl, now_cd),
                )

        # Direction & Stratégie : Trésorerie/Dépenses, OKRs Équipe, PV de CODIR
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS exec_expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                expense_date TEXT NOT NULL,
                category TEXT NOT NULL,
                program_tag TEXT DEFAULT 'Général',
                label TEXT NOT NULL,
                amount REAL NOT NULL,
                payment_method TEXT DEFAULT 'Espèces',
                is_recurring INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_exec_expenses_ws ON exec_expenses(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS exec_team_okrs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                period_month TEXT NOT NULL,
                member_name TEXT NOT NULL,
                linked_username TEXT DEFAULT '',
                objective_title TEXT NOT NULL,
                metric_type TEXT DEFAULT 'manual',
                current_value REAL DEFAULT 0,
                target_value REAL DEFAULT 100,
                unit TEXT DEFAULT 'FCFA',
                bonus_amount REAL DEFAULT 0,
                status TEXT DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_exec_team_okrs_ws ON exec_team_okrs(workspace_id)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS codir_minutes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                meeting_date TEXT NOT NULL,
                title TEXT NOT NULL,
                attendees TEXT DEFAULT '',
                absentees TEXT DEFAULT '',
                summary TEXT DEFAULT '',
                decisions TEXT DEFAULT '',
                blockers TEXT DEFAULT '',
                next_meeting_date TEXT DEFAULT '',
                dispatched_count INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_codir_minutes_ws ON codir_minutes(workspace_id)")

        now_pe = datetime.now().isoformat(timespec="seconds")
        cur_month_pe = now_pe[:7]
        if conn.execute("SELECT COUNT(*) FROM exec_expenses WHERE workspace_id = 1").fetchone()[0] == 0:
            exp_seeds = [
                (now_pe[:10], "Loyer & Salle", "Général", "Loyer Mensuel Centre Avédji Limousine", 120000, "Virement", 1, "Charge fixe mensuelle"),
                (now_pe[:10], "Publicité & Acquisition", "Bootcamp IA & Anglais", "Campagne Pub WhatsApp & Réseaux Bootcamp 12 & 19 Déc.", 45000, "TMoney", 0, "Acquisition étudiants & pros"),
                (now_pe[:10], "Impression & Supports", "Formation Anglais Pratique", "Flyers & Supports pédagogiques Rentrée 12 Déc.", 25000, "Espèces", 0, "Kits accueil"),
            ]
            for ed, cat, ptag, lbl, amt, pm, rec, nts in exp_seeds:
                conn.execute(
                    """
                    INSERT INTO exec_expenses (workspace_id, expense_date, category, program_tag, label, amount, payment_method, is_recurring, notes, created_at)
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (ed, cat, ptag, lbl, amt, pm, rec, nts, now_pe),
                )
        if conn.execute("SELECT COUNT(*) FROM exec_team_okrs WHERE workspace_id = 1").fetchone()[0] == 0:
            okr_seeds = [
                (cur_month_pe, "Resp. Commercial & Closing", "", "Clôturer 40 inscriptions Bootcamp & Anglais", "manual", 14, 40, "inscrits", 50000),
                (cur_month_pe, "Resp. Marketing & Digital", "", "Générer 300 leads qualifiés (Enquête / Pub)", "manual", 120, 300, "leads", 35000),
                (cur_month_pe, "Directeur Général", "admin", "Atteindre le CA objectif équipe", "revenue", 0, 1500000, "FCFA", 100000),
            ]
            for pm, mn, lu, obj, mt, cv, tv, un, ba in okr_seeds:
                conn.execute(
                    """
                    INSERT INTO exec_team_okrs (workspace_id, period_month, member_name, linked_username, objective_title, metric_type, current_value, target_value, unit, bonus_amount, status, created_at, updated_at)
                    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    """,
                    (pm, mn, lu, obj, mt, cv, tv, un, ba, now_pe, now_pe),
                )
        if conn.execute("SELECT COUNT(*) FROM codir_minutes WHERE workspace_id = 1").fetchone()[0] == 0:
            conn.execute(
                """
                INSERT INTO codir_minutes (workspace_id, meeting_date, title, attendees, absentees, summary, decisions, blockers, next_meeting_date, dispatched_count, created_at)
                VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    now_pe[:10],
                    "CODIR Stratégique — Lancement Rentrée 12 Déc. & Bootcamp IA",
                    "Directeur Général, Resp. Commercial & Closing, Resp. Pédagogique & Formations, Resp. Marketing & Digital, Resp. Finance & Opérations",
                    "Aucun",
                    "Revue complète du remplissage des cohortes Anglais Pratique (30 000 F) et Bootcamp IA & Anglais (10 000 F / 25 000 F), et activation du Power Dialer CRM.",
                    "1. Lancer la relance systématique de tous les contacts ENQUETTE via Power Dialer.\n2. Relancer chaque devis/billet en attente sous 48h.\n3. Activer le réseau d'Ambassadeurs avec suivi ?ref=.",
                    "Règlements TMoney/Flooz à confirmer rapidement le jour même.",
                    now_pe[:10],
                    now_pe,
                ),
            )

        # Réseau Commercial 500 Campus Business Ambassadors (CBA)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cba_ambassadors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                cba_code TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                phone_norm TEXT DEFAULT '',
                email TEXT DEFAULT '',
                zone TEXT DEFAULT 'Avédji / Adidogomé',
                school_or_job TEXT DEFAULT '',
                education_level TEXT DEFAULT '',
                sales_experience TEXT DEFAULT '',
                skills TEXT DEFAULT '',
                availability TEXT DEFAULT '',
                motivation TEXT DEFAULT '',
                is_adult INTEGER DEFAULT 1,
                parental_consent INTEGER DEFAULT 0,
                charter_accepted INTEGER DEFAULT 0,
                charter_signature TEXT DEFAULT '',
                charter_signed_at TEXT DEFAULT '',
                role TEXT DEFAULT 'ambassadeur',
                team_leader_code TEXT DEFAULT '',
                coordinator_code TEXT DEFAULT '',
                application_score INTEGER DEFAULT 0,
                eval_knowledge INTEGER DEFAULT 0,
                eval_communication INTEGER DEFAULT 0,
                eval_simulation INTEGER DEFAULT 0,
                eval_ethics INTEGER DEFAULT 0,
                eval_total INTEGER DEFAULT 0,
                training_status TEXT DEFAULT 'a_former',
                account_status TEXT DEFAULT 'actif',
                contact_id INTEGER,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cba_amb_ws ON cba_ambassadors(workspace_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cba_amb_phone ON cba_ambassadors(phone_norm)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cba_prospects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER DEFAULT 1,
                prospect_code TEXT UNIQUE NOT NULL,
                ambassador_code TEXT NOT NULL,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                phone_norm TEXT DEFAULT '',
                email TEXT DEFAULT '',
                desired_program TEXT DEFAULT 'MSF English Academy',
                program_tier TEXT DEFAULT 'standard',
                consent_given INTEGER DEFAULT 1,
                status TEXT DEFAULT 'nouveau',
                sale_amount REAL DEFAULT 0,
                payment_status TEXT DEFAULT 'en_attente',
                commission_amount REAL DEFAULT 0,
                commission_status TEXT DEFAULT 'en_attente',
                next_action TEXT DEFAULT '',
                conflict_flag INTEGER DEFAULT 0,
                conflict_note TEXT DEFAULT '',
                contact_id INTEGER,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cba_prosp_ws ON cba_prospects(workspace_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cba_prosp_amb ON cba_prospects(ambassador_code)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cba_prosp_phone ON cba_prospects(phone_norm)")

        # Seed a default welcome template if none exists
        cnt = conn.execute("SELECT COUNT(*) FROM email_templates").fetchone()[0]
        if cnt == 0:
            now = datetime.now().isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO email_templates (name, subject, body, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    "Prise de contact rapide",
                    "Bonjour {prenom}, restons en contact",
                    "Bonjour {prenom},\n\nJ'espère que vous allez bien chez {entreprise}.\nJe vous écris pour prendre de vos nouvelles et voir si nous pouvons collaborer prochainement.\n\nBien cordialement,",
                    now,
                    now,
                ),
            )
    if get_app_setting("migrated_sales_attribution_v1", "0") != "1":
        try:
            reconcile_sales_attribution(workspace_id=None, create_missing_payments=True)
            set_app_setting("migrated_sales_attribution_v1", "1")
        except Exception:
            pass
    _cleanup_data_dir()


def get_workspace(workspace_id: int = 1) -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
        if not row:
            row = conn.execute("SELECT * FROM workspaces ORDER BY id ASC LIMIT 1").fetchone()
    if not row:
        return {
            "id": 1,
            "slug": "msf-academy",
            "name": "MSF'S English Learning Academy",
            "tagline": "CRM, Inscriptions & Croissance",
            "logo_url": "",
            "primary_color": "#0077e6",
            "currency": "FCFA",
            "email_signature": "",
            "public_base_url": "",
            "imap_host": "",
            "imap_port": 993,
            "imap_username": "",
            "imap_configured": False,
            "plan": "enterprise",
            "onboarding_done": 0,
        }
    d = dict(row)
    d["imap_configured"] = bool(d.get("imap_host") and d.get("imap_username") and d.get("imap_password"))
    d.pop("imap_password", None)
    return d


def get_workspace_by_slug(slug: str) -> Optional[Dict[str, Any]]:
    s = (slug or "").strip().lower()
    if not s:
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM workspaces WHERE LOWER(slug) = ? LIMIT 1",
            (s,),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["imap_configured"] = bool(d.get("imap_host") and d.get("imap_username") and d.get("imap_password"))
    d.pop("imap_password", None)
    return d


def get_workspace_imap(workspace_id: int = 1) -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT imap_host, imap_port, imap_username, imap_password FROM workspaces WHERE id = ?",
            (workspace_id,),
        ).fetchone()
    if not row:
        return {}
    return {
        "host": row["imap_host"] or "",
        "port": int(row["imap_port"] or 993),
        "username": row["imap_username"] or "",
        "password": decrypt_secret(row["imap_password"] or ""),
    }


def list_workspaces() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT w.id, w.slug, w.name, w.tagline, w.logo_url, w.primary_color,
                   w.currency, w.plan, w.onboarding_done, w.created_at,
                   (SELECT COUNT(*) FROM contacts c WHERE COALESCE(c.workspace_id, 1) = w.id) AS contacts_count
            FROM workspaces w
            ORDER BY w.id ASC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def create_workspace(name: str, tagline: str = "CRM & Croissance", primary_color: str = "#2563eb", currency: str = "FCFA", plan: str = "pro") -> Dict[str, Any]:
    base_slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workspace"
    now = datetime.now().isoformat(timespec="seconds")
    with get_conn() as conn:
        slug = base_slug
        n = 2
        while conn.execute("SELECT 1 FROM workspaces WHERE slug = ?", (slug,)).fetchone():
            slug = f"{base_slug}-{n}"
            n += 1
        cur = conn.execute(
            """
            INSERT INTO workspaces (slug, name, tagline, primary_color, currency, plan, onboarding_done, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (slug, name.strip(), tagline.strip(), primary_color.strip() or "#2563eb", currency.strip() or "FCFA", plan.strip() or "pro", now),
        )
        ws_id = cur.lastrowid
    return get_workspace(ws_id)


def update_workspace(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    fields = []
    params: List[Any] = []
    for col in ("name", "tagline", "logo_url", "primary_color", "currency", "email_signature", "public_base_url", "imap_host", "imap_username", "plan"):
        if col in data and data[col] is not None:
            fields.append(f"{col} = ?")
            params.append(str(data[col]).strip())
    if "imap_port" in data and data["imap_port"] is not None:
        fields.append("imap_port = ?")
        params.append(int(data["imap_port"] or 993))
    if data.get("imap_password"):
        fields.append("imap_password = ?")
        params.append(encrypt_secret(str(data["imap_password"])))
    if "onboarding_done" in data:
        fields.append("onboarding_done = ?")
        params.append(1 if data["onboarding_done"] else 0)
    if fields:
        params.append(workspace_id)
        with get_conn() as conn:
            conn.execute(f"UPDATE workspaces SET {', '.join(fields)} WHERE id = ?", params)
    return get_workspace(workspace_id)


def get_workspace_payment_qr(workspace_id: int = 1) -> Dict[str, Any]:
    """Return Mobile Money QR payment configuration scoped strictly to workspace_id.
    WS #1 defaults to MSF GROUP official Mixx by Yas & Flooz QR codes.
    Client workspaces (WS #2+) start EMPTY (never show owner QR codes or name)."""
    ws_id = int(workspace_id or 1)
    raw = get_app_setting(f"payment_qr_ws_{ws_id}", "")
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                mixx_img = str(loaded.get("mixx_qr_url") or "").strip()
                mixx_alias = str(loaded.get("mixx_alias") or "").strip()
                mixx_holder = str(loaded.get("mixx_holder") or "").strip()
                flooz_img = str(loaded.get("flooz_qr_url") or "").strip()
                flooz_alias = str(loaded.get("flooz_alias") or "").strip()
                flooz_holder = str(loaded.get("flooz_holder") or "").strip()
                configured = bool(mixx_img or mixx_alias or flooz_img or flooz_alias)
                return {
                    "workspace_id": ws_id,
                    "configured": configured,
                    "mixx_qr_url": mixx_img,
                    "mixx_alias": mixx_alias,
                    "mixx_holder": mixx_holder,
                    "flooz_qr_url": flooz_img,
                    "flooz_alias": flooz_alias,
                    "flooz_holder": flooz_holder,
                }
        except Exception:
            pass
    if ws_id == 1:
        return {
            "workspace_id": 1,
            "configured": True,
            "mixx_qr_url": "/static/payments/qr-mixx-by-yas.jpg",
            "mixx_alias": "+22871636346",
            "mixx_holder": "YAO OSSENTINI MAWOUGNA",
            "flooz_qr_url": "/static/payments/qr-flooz.jpg",
            "flooz_alias": "66b2ea38-5d83-4e84-b3d7-e7470b5407dc",
            "flooz_holder": "QR PI-SPI · Flooz Officiel",
        }
    return {
        "workspace_id": ws_id,
        "configured": False,
        "mixx_qr_url": "",
        "mixx_alias": "",
        "mixx_holder": "",
        "flooz_qr_url": "",
        "flooz_alias": "",
        "flooz_holder": "",
    }


def save_workspace_payment_qr(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    cur = get_workspace_payment_qr(ws_id)
    for k in ("mixx_qr_url", "mixx_alias", "mixx_holder", "flooz_qr_url", "flooz_alias", "flooz_holder"):
        if k in data and data[k] is not None:
            cur[k] = str(data[k]).strip()[:300]
    payload = {k: cur[k] for k in ("mixx_qr_url", "mixx_alias", "mixx_holder", "flooz_qr_url", "flooz_alias", "flooz_holder")}
    set_app_setting(f"payment_qr_ws_{ws_id}", json.dumps(payload, ensure_ascii=False))
    return get_workspace_payment_qr(ws_id)


def normalize_tags(tags_str: str) -> str:
    if not tags_str:
        return ""
    parts = [t.strip() for t in tags_str.replace(";", ",").split(",") if t.strip()]
    seen = []
    seen_lower = set()
    for p in parts:
        pl = p.lower()
        if pl not in seen_lower:
            seen_lower.add(pl)
            seen.append(p)
    return ", ".join(seen)


def merge_tags(existing: str, incoming: str) -> str:
    combined = ",".join([x for x in [existing, incoming] if x])
    return normalize_tags(combined)


def upsert_contacts(
    records: List[Dict[str, Any]],
    source_type: str,
    source_name: str,
    source_ref: str = "",
    extra_tag: str = "",
    workspace_id: int = 1,
) -> Dict[str, Any]:
    now = datetime.now().isoformat(timespec="seconds")
    inserted = 0
    updated = 0
    skipped = 0

    with get_conn() as conn:
        for rec in records:
            email = repair_glued_email((rec.get("email") or "").strip().lower())
            if not email or "@" not in email:
                skipped += 1
                continue

            first_name = (rec.get("first_name") or "").strip()
            last_name = (rec.get("last_name") or "").strip()
            full_name = (rec.get("full_name") or "").strip()
            if full_name.isdigit() or re.match(r"^\+\d{7,}$", full_name.replace(" ", "")):
                full_name = ""
                first_name = ""
                last_name = ""
            if not full_name and (first_name or last_name):
                full_name = f"{first_name} {last_name}".strip()
            elif full_name and not first_name and not last_name:
                parts = full_name.split(None, 1)
                first_name = parts[0]
                last_name = parts[1] if len(parts) > 1 else ""

            phone = sanitize_phone(rec.get("phone") or "")
            company = (rec.get("company") or "").strip()
            if company.lower() in FAKE_COMPANY_NAMES:
                company = ""
            role = (rec.get("role") or "").strip()
            notes = (rec.get("notes") or "").strip()
            try:
                deal_value = float(rec.get("deal_value") or 0)
            except (TypeError, ValueError):
                deal_value = 0.0
            tags = clean_contact_tags(merge_tags(rec.get("tags") or "", extra_tag))
            status = (rec.get("status") or "new").strip().lower()
            if status not in VALID_STATUSES:
                status = "new"
            email_type = classify_email(email)

            existing = conn.execute(
                "SELECT * FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
                (workspace_id, email),
            ).fetchone()

            if existing is None:
                conn.execute(
                    """
                    INSERT INTO contacts (
                        email, first_name, last_name, full_name, phone,
                        company, role, tags, source_type, source_detail,
                        notes, status, email_type, mx_status, last_contacted_at,
                        deal_value, workspace_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unchecked', '', ?, ?, ?, ?)
                    """,
                    (
                        email, first_name, last_name, full_name, phone,
                        company, role, tags, source_type, source_name,
                        notes, status, email_type, deal_value, workspace_id, now, now,
                    ),
                )
                inserted += 1
            else:
                new_first = existing["first_name"] or first_name
                new_last = existing["last_name"] or last_name
                new_full = existing["full_name"] or full_name
                new_phone = existing["phone"] or phone
                new_company = existing["company"] or company
                new_role = existing["role"] or role
                new_notes = existing["notes"] or notes
                new_tags = merge_tags(existing["tags"], tags)
                new_type = existing["email_type"] if existing["email_type"] != "unknown" else email_type

                changed = any(
                    [
                        new_first != existing["first_name"],
                        new_last != existing["last_name"],
                        new_full != existing["full_name"],
                        new_phone != existing["phone"],
                        new_company != existing["company"],
                        new_role != existing["role"],
                        new_notes != existing["notes"],
                        new_tags != existing["tags"],
                        new_type != existing["email_type"],
                    ]
                )
                if changed:
                    conn.execute(
                        """
                        UPDATE contacts SET
                            first_name = ?, last_name = ?, full_name = ?,
                            phone = ?, company = ?, role = ?,
                            tags = ?, notes = ?, email_type = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            new_first, new_last, new_full,
                            new_phone, new_company, new_role,
                            new_tags, new_notes, new_type, now,
                            existing["id"],
                        ),
                    )
                    updated += 1
                else:
                    skipped += 1

        conn.execute(
            """
            INSERT INTO import_logs (
                source_type, source_name, source_ref,
                total_found, inserted, updated, skipped, workspace_id, imported_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_type, source_name, source_ref,
                len(records), inserted, updated, skipped, max(1, int(workspace_id or 1)), now,
            ),
        )

    return {
        "source_type": source_type,
        "source_name": source_name,
        "total_found": len(records),
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
    }


REAL_EMAIL_SQL = (
    "TRIM(COALESCE(email, '')) != '' "
    "AND email LIKE '%@%.%' "
    "AND LOWER(email) NOT LIKE '%.local' "
    "AND LOWER(email) NOT LIKE '%@s.whatsapp.net' "
    "AND LOWER(email) NOT LIKE '%@c.us' "
    "AND LOWER(email) NOT LIKE '%@g.us' "
    "AND LOWER(email) NOT LIKE '%@lid' "
    "AND LOWER(email) NOT LIKE '%@newsletter' "
    "AND COALESCE(email_type, '') NOT IN ('whatsapp', 'none')"
)

VALID_WA_SQL = (
    "(TRIM(COALESCE(phone, '')) != '' "
    "OR LOWER(COALESCE(source_type, '')) IN ('whatsapp', 'whatsapp_group') "
    "OR LOWER(email) LIKE '%@whatsapp.local' "
    "OR LOWER(email) LIKE '%@s.whatsapp.net')"
)

VALID_NAME_SQL = (
    "TRIM(COALESCE(full_name, '')) != '' "
    "AND TRIM(COALESCE(full_name, '')) NOT GLOB '+[0-9]*' "
    "AND TRIM(COALESCE(full_name, '')) NOT GLOB '[0-9]*'"
)

CHILD_CONTACT_TABLES = (
    "contact_activities", "contact_tasks", "email_logs", "sequence_enrollments",
    "form_submissions", "student_payments", "appointments",
    "whatsapp_contacts", "whatsapp_messages", "wa_broadcast_recipients", "click_events",
    "social_messages", "quotes", "event_registrations", "catalog_orders",
    "privilege_vouchers", "placement_tests", "certificates",
)


def query_contacts(
    q: str = "",
    tag: str = "",
    source_type: str = "",
    domain: str = "",
    status: str = "",
    email_type: str = "",
    mx_status: str = "",
    country: str = "",
    min_score: int = 0,
    has_phone: bool = False,
    channel: str = "",
    has_name: bool = False,
    workspace_id: Optional[int] = None,
    sort_by: str = "updated_desc",
    page: int = 1,
    per_page: int = 50,
    all_rows: bool = False,
) -> Tuple[List[Dict[str, Any]], int]:
    where = []
    params: List[Any] = []

    if workspace_id is not None:
        where.append("COALESCE(workspace_id, 1) = ?")
        params.append(int(workspace_id))

    ch = (channel or "").strip().lower()
    if ch == "email":
        where.append(REAL_EMAIL_SQL)
    elif ch == "whatsapp":
        where.append(VALID_WA_SQL)
    elif ch == "both":
        where.append(REAL_EMAIL_SQL)
        where.append("TRIM(COALESCE(phone, '')) != ''")

    if has_name:
        where.append(VALID_NAME_SQL)

    if q:
        like = f"%{q.strip()}%"
        where.append(
            "(email LIKE ? OR full_name LIKE ? OR company LIKE ? OR phone LIKE ? OR tags LIKE ? OR source_detail LIKE ? OR notes LIKE ? OR industry LIKE ? OR country LIKE ?)"
        )
        params.extend([like] * 9)

    if tag:
        where.append("HAS_TAG(tags, ?) = 1")
        params.append(tag.strip())

    if source_type:
        where.append("source_type = ?")
        params.append(source_type.strip())

    if domain:
        where.append("LOWER(email) LIKE ?")
        params.append(f"%@{domain.strip().lower()}")

    if status:
        where.append("status = ?")
        params.append(status.strip().lower())

    if email_type:
        where.append("email_type = ?")
        params.append(email_type.strip().lower())

    if mx_status:
        where.append("mx_status = ?")
        params.append(mx_status.strip().lower())

    if country:
        where.append("LOWER(country) = ?")
        params.append(country.strip().lower())

    if min_score > 0:
        where.append("lead_score >= ?")
        params.append(int(min_score))

    if has_phone:
        where.append("TRIM(COALESCE(phone, '')) != ''")

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""

    order_map = {
        "score_desc": "lead_score DESC, CASE WHEN TRIM(COALESCE(full_name, '')) != '' THEN 0 ELSE 1 END ASC, updated_at DESC",
        "name_asc": "CASE WHEN TRIM(COALESCE(full_name, '')) != '' THEN 0 ELSE 1 END ASC, LOWER(full_name) ASC, email ASC",
        "updated_desc": "updated_at DESC, id DESC",
        "tag_asc": "CASE WHEN TRIM(COALESCE(tags, '')) = '' THEN 1 ELSE 0 END ASC, LOWER(tags) ASC, updated_at DESC",
        "tag_desc": "CASE WHEN TRIM(COALESCE(tags, '')) = '' THEN 1 ELSE 0 END ASC, LOWER(tags) DESC, updated_at DESC",
    }
    order_sql = order_map.get(sort_by, "updated_at DESC, id DESC")

    with get_conn() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM contacts {where_sql}", params
        ).fetchone()[0]

        if all_rows:
            rows = conn.execute(
                f"SELECT * FROM contacts {where_sql} ORDER BY {order_sql}",
                params,
            ).fetchall()
        else:
            offset = max(0, (page - 1) * per_page)
            rows = conn.execute(
                f"SELECT * FROM contacts {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                params + [per_page, offset],
            ).fetchall()

    return [dict(r) for r in rows], total


def reclassify_all_contacts(workspace_id: Optional[int] = None) -> int:
    with get_conn() as conn:
        if workspace_id is not None:
            rows = conn.execute(
                "SELECT id, email, email_type FROM contacts WHERE COALESCE(workspace_id, 1) = ?",
                (max(1, int(workspace_id)),),
            ).fetchall()
        else:
            rows = conn.execute("SELECT id, email, email_type FROM contacts").fetchall()
        updates = []
        for r in rows:
            t = classify_email(r["email"])
            if t != r["email_type"]:
                updates.append((t, r["id"]))
        if updates:
            conn.executemany("UPDATE contacts SET email_type = ? WHERE id = ?", updates)
        return len(updates)


def _phone_match_key(phone: str) -> str:
    d = re.sub(r"\D+", "", str(phone or ""))
    if d.startswith("00"):
        d = d[2:]
    if len(d) < 8 or len(d) > 15:
        return ""
    return d[-8:] if len(d) >= 8 else d


def _is_synthetic_email(email: str) -> bool:
    return is_synthetic_email(email)


def _normalize_email_alias(email: str) -> str:
    em = (email or "").strip().lower()
    if "@" not in em:
        return ""
    local, dom = em.split("@", 1)
    if dom in ("gmail.com", "googlemail.com"):
        local = local.split("+", 1)[0].replace(".", "")
        dom = "gmail.com"
    return f"{local}@{dom}"


def find_contact_by_phone(phone: str, exclude_id: Optional[int] = None, workspace_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    key = _phone_match_key(phone)
    if not key:
        return None
    with get_conn() as conn:
        if workspace_id is not None:
            rows = conn.execute(
                "SELECT id, email, full_name, phone FROM contacts WHERE phone != '' AND COALESCE(workspace_id, 1) = ?",
                (int(workspace_id),),
            ).fetchall()
        else:
            rows = conn.execute("SELECT id, email, full_name, phone FROM contacts WHERE phone != ''").fetchall()
    for r in rows:
        if exclude_id is not None and int(r["id"]) == int(exclude_id):
            continue
        if _phone_match_key(r["phone"]) == key:
            return dict(r)
    return None


def _primary_rank(c: Dict[str, Any]) -> Tuple[int, int, int, int]:
    real_email = 0 if _is_synthetic_email(c.get("email") or "") else 1
    filled = sum(1 for k in ("full_name", "phone", "company", "role", "website", "country", "tags") if (c.get(k) or "").strip())
    score = int(c.get("lead_score") or 0)
    return (real_email, score, filled, -int(c.get("id") or 0))


def find_duplicate_groups(workspace_id: Optional[int] = None) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        if workspace_id is not None:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM contacts WHERE COALESCE(workspace_id, 1) = ? ORDER BY id ASC",
                    (max(1, int(workspace_id)),),
                ).fetchall()
            ]
        else:
            rows = [dict(r) for r in conn.execute("SELECT * FROM contacts ORDER BY id ASC").fetchall()]

    by_phone: Dict[str, List[Dict[str, Any]]] = {}
    by_email_norm: Dict[str, List[Dict[str, Any]]] = {}
    by_name: Dict[str, List[Dict[str, Any]]] = {}

    for r in rows:
        pkey = _phone_match_key(r.get("phone") or "")
        if pkey:
            by_phone.setdefault(pkey, []).append(r)

        ekey = _normalize_email_alias(r.get("email") or "")
        if ekey and not _is_synthetic_email(r.get("email") or ""):
            by_email_norm.setdefault(ekey, []).append(r)

        name_key = re.sub(r"\s+", " ", (r.get("full_name") or "").strip().lower())
        if len(name_key) >= 4 and not name_key.startswith("+"):
            by_name.setdefault(name_key, []).append(r)

    groups: List[Dict[str, Any]] = []
    seen_sets = set()

    # 1. Phone duplicates first (highest priority)
    for _, items in by_phone.items():
        if len(items) > 1:
            sig = tuple(sorted(i["id"] for i in items))
            if sig not in seen_sets:
                seen_sets.add(sig)
                ordered = sorted(items, key=_primary_rank, reverse=True)
                groups.append({
                    "kind": "phone",
                    "reason": f"📞 Même téléphone : {ordered[0]['phone']}",
                    "contacts": ordered,
                })

    # 2. Normalized email aliases (e.g., Gmail dot/plus variants)
    for ekey, items in by_email_norm.items():
        if len(items) > 1:
            sig = tuple(sorted(i["id"] for i in items))
            if sig not in seen_sets:
                seen_sets.add(sig)
                ordered = sorted(items, key=_primary_rank, reverse=True)
                groups.append({
                    "kind": "email_norm",
                    "reason": f"✉️ Email similaire : {ekey}",
                    "contacts": ordered,
                })

    # 3. Same full name
    for _, items in by_name.items():
        if len(items) > 1:
            sig = tuple(sorted(i["id"] for i in items))
            if sig not in seen_sets:
                seen_sets.add(sig)
                ordered = sorted(items, key=_primary_rank, reverse=True)
                groups.append({
                    "kind": "name",
                    "reason": f"👤 Même nom : {ordered[0]['full_name']}",
                    "contacts": ordered,
                })

    return groups


def merge_contacts(primary_id: int, secondary_ids: List[int], workspace_id: Optional[int] = None) -> Dict[str, Any]:
    secondary_ids = [i for i in secondary_ids if i != primary_id]
    if not secondary_ids:
        return {"merged": 0}

    with get_conn() as conn:
        if workspace_id is not None:
            ws = max(1, int(workspace_id))
            primary = conn.execute(
                "SELECT * FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (primary_id, ws),
            ).fetchone()
        else:
            primary = conn.execute("SELECT * FROM contacts WHERE id = ?", (primary_id,)).fetchone()
        if not primary:
            raise ValueError("Contact principal introuvable.")
        primary = dict(primary)

        placeholders = ",".join("?" for _ in secondary_ids)
        if workspace_id is not None:
            others = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM contacts WHERE id IN ({placeholders}) AND COALESCE(workspace_id, 1) = ?",
                    list(secondary_ids) + [max(1, int(workspace_id))],
                ).fetchall()
            ]
        else:
            others = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM contacts WHERE id IN ({placeholders})", secondary_ids
                ).fetchall()
            ]
        if not others:
            return {"merged": 0}

        alt_emails = []
        tags = primary["tags"]
        notes = primary["notes"]
        best_score = int(primary.get("lead_score") or 0)
        best_deal = float(primary.get("deal_value") or 0)

        for o in others:
            for field in ("first_name", "last_name", "full_name", "phone", "company", "role", "website", "country", "industry", "assigned_to"):
                if not (primary.get(field) or "").strip() and (o.get(field) or "").strip():
                    primary[field] = o[field]
            best_score = max(best_score, int(o.get("lead_score") or 0))
            best_deal = max(best_deal, float(o.get("deal_value") or 0))
            tags = merge_tags(tags, o["tags"])
            if o["email"] and o["email"] != primary["email"] and not _is_synthetic_email(o["email"]):
                alt_emails.append(o["email"])
            if o["notes"] and o["notes"] not in notes:
                notes = (notes + "\n" + o["notes"]).strip()

        if alt_emails:
            extra_note = f"Emails fusionnés : {', '.join(alt_emails)}"
            if extra_note not in notes:
                notes = (notes + "\n" + extra_note).strip()

        now = datetime.now().isoformat(timespec="seconds")
        conn.execute(
            """
            UPDATE contacts SET
                first_name = ?, last_name = ?, full_name = ?, phone = ?,
                company = ?, role = ?, website = ?, country = ?, industry = ?,
                assigned_to = ?, lead_score = ?, deal_value = ?, tags = ?, notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                primary["first_name"], primary["last_name"], primary["full_name"],
                primary["phone"], primary["company"], primary["role"],
                primary.get("website") or "", primary.get("country") or "", primary.get("industry") or "",
                primary.get("assigned_to") or "",
                best_score, best_deal, tags, notes, now, primary_id,
            ),
        )

        # Avoid UNIQUE(sequence_id, contact_id) collision before relinking sequence_enrollments
        try:
            conn.execute(
                f"""
                DELETE FROM sequence_enrollments
                WHERE contact_id IN ({placeholders})
                  AND sequence_id IN (SELECT sequence_id FROM sequence_enrollments WHERE contact_id = ?)
                """,
                [*secondary_ids, primary_id],
            )
        except sqlite3.OperationalError:
            pass

        # Re-link all child records so no history/payments/orders/messages are orphaned
        for tbl in CHILD_CONTACT_TABLES:
            try:
                conn.execute(
                    f"UPDATE {tbl} SET contact_id = ? WHERE contact_id IN ({placeholders})",
                    [primary_id, *secondary_ids],
                )
            except (sqlite3.OperationalError, sqlite3.IntegrityError):
                pass

        conn.execute(f"DELETE FROM contacts WHERE id IN ({placeholders})", secondary_ids)

    return {"merged": len(others), "primary_id": primary_id}


def auto_merge_duplicates(kinds: Optional[List[str]] = None, workspace_id: Optional[int] = None) -> Dict[str, Any]:
    allowed = set(kinds or ["phone"])
    groups = [g for g in find_duplicate_groups(workspace_id=workspace_id) if g.get("kind") in allowed]
    merged_groups = 0
    merged_contacts = 0
    consumed_ids = set()
    errors: List[str] = []
    for g in groups:
        cs = [c for c in g["contacts"] if c["id"] not in consumed_ids]
        if len(cs) < 2:
            continue
        primary_id = cs[0]["id"]
        sec_ids = [c["id"] for c in cs[1:]]
        try:
            res = merge_contacts(primary_id, sec_ids, workspace_id=workspace_id)
            if res.get("merged", 0) > 0:
                merged_groups += 1
                merged_contacts += res["merged"]
                consumed_ids.update(sec_ids)
        except Exception as exc:
            errors.append(f"{g.get('reason', '')}: {exc}")
    remaining = len(find_duplicate_groups())
    return {
        "ok": True,
        "merged_groups": merged_groups,
        "merged_contacts": merged_contacts,
        "remaining_groups": remaining,
        "errors": errors[:5],
    }


def auto_merge_phone_duplicates() -> Dict[str, Any]:
    return auto_merge_duplicates(["phone"])


def _is_fake_website(website: str) -> bool:
    w = (website or "").strip().lower()
    if not w:
        return False
    bad_markers = (
        ".local", "s.whatsapp.net", "whatsapp.net", "gmail.com", "googlemail.com",
        "yahoo.", "hotmail.", "outlook.", "live.", "icloud.", "orange.fr",
        "wanadoo.fr", "pccontacts", "pcliste", "pclisete", "pcbenin", "pcbase",
    )
    return any(m in w for m in bad_markers)


def _is_phone_placeholder_name(name: str) -> bool:
    s = re.sub(r"\s+", "", str(name or "").strip())
    if not s:
        return False
    if "@" in s:
        return True
    return bool(re.match(r"^\+?\d{6,}$", s))


def _row_needs_cleaning(row: Dict[str, Any]) -> bool:
    em = (row.get("email") or "").strip().lower()
    etype = (row.get("email_type") or "").strip().lower()
    phone = (row.get("phone") or "").strip()
    comp = (row.get("company") or "").strip().lower()
    web = (row.get("website") or "").strip().lower()
    fname = (row.get("full_name") or "").strip()
    if is_whatsapp_synthetic_email(em):
        if not em.endswith("@whatsapp.local") or etype != "whatsapp" or not sanitize_phone(phone):
            return True
    elif not is_synthetic_email(em):
        if repair_glued_email(em) != em or not is_real_email(em) or etype in ("whatsapp", "none", "unknown", ""):
            return True
    if phone and sanitize_phone(phone) != phone:
        return True
    if comp in FAKE_COMPANY_NAMES or any(m in comp for m in ("pccontacts", "pcliste", "pcbenin")):
        return True
    if _is_fake_website(web):
        return True
    if _is_phone_placeholder_name(fname):
        return True
    return False


_STATUS_RANK = {"unsubscribed": 0, "new": 1, "contacted": 2, "replied": 3, "followup": 4, "client": 5}


def deep_clean_contacts_database(
    workspace_id: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Purify, split, normalize, and deduplicate all contacts atomically and preserve child history."""
    import enrichment

    now = datetime.now().isoformat(timespec="seconds")
    ws_clause = " WHERE COALESCE(workspace_id, 1) = ?" if workspace_id is not None else ""
    ws_params = (int(workspace_id),) if workspace_id is not None else ()

    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(f"SELECT * FROM contacts{ws_clause} ORDER BY id ASC", ws_params).fetchall()
        ]
        other_emails_map: Dict[str, int] = {}
        if workspace_id is not None:
            for er in conn.execute(
                "SELECT id, LOWER(email) AS em FROM contacts WHERE COALESCE(workspace_id, 1) != ?",
                (int(workspace_id),),
            ).fetchall():
                other_emails_map[er["em"]] = int(er["id"])

        table_cids: Dict[str, set] = {}
        protected_ids: set = set()
        for tbl in CHILD_CONTACT_TABLES:
            try:
                cset = {
                    int(r[0])
                    for r in conn.execute(
                        f"SELECT DISTINCT contact_id FROM {tbl} WHERE contact_id IS NOT NULL"
                    ).fetchall()
                }
                table_cids[tbl] = cset
                protected_ids.update(cset)
            except sqlite3.OperationalError:
                table_cids[tbl] = set()

    total_before = len(rows)
    counters = {
        "repaired_glued_emails": 0,
        "converted_wa_jids": 0,
        "cleaned_invalid_phones": 0,
        "cleaned_fake_companies": 0,
        "cleaned_fake_websites": 0,
        "cleaned_phone_names": 0,
        "cleaned_tags": 0,
        "reclassified": 0,
        "deduced_names": 0,
        "deduced_countries": 0,
        "purged_unrecoverable": 0,
        "merged_duplicates": 0,
    }

    originals = {int(r["id"]): dict(r) for r in rows}
    surviving: List[Dict[str, Any]] = []
    purge_ids: List[int] = []

    # Pass 1: per-row sanitization in memory
    for r in rows:
        cid = int(r["id"])
        is_prot = cid in protected_ids
        raw_em = (r.get("email") or "").strip().lower()
        raw_phone = (r.get("phone") or "").strip()
        phone = sanitize_phone(raw_phone)
        if raw_phone and not phone:
            counters["cleaned_invalid_phones"] += 1

        email = raw_em
        source_type = (r.get("source_type") or "manual").strip()

        # 1A. Handle raw WhatsApp JID emails (e.g. 322892502728@s.whatsapp.net)
        if any(email.endswith(suf) for suf in ("@s.whatsapp.net", "@c.us", "@lid", "@g.us")):
            local_digits = re.sub(r"\D+", "", email.split("@", 1)[0])
            jid_phone = sanitize_phone(local_digits) if not email.endswith("@g.us") else ""
            if jid_phone:
                phone = phone or jid_phone
                canon_digits = re.sub(r"\D+", "", phone)
                email = f"wa.{canon_digits}@whatsapp.local"
                if source_type in ("gdrive", "upload", "pc", "manual", ""):
                    source_type = "whatsapp"
                counters["converted_wa_jids"] += 1
            elif phone:
                canon_digits = re.sub(r"\D+", "", phone)
                email = f"wa.{canon_digits}@whatsapp.local"
                if source_type in ("gdrive", "upload", "pc", "manual", ""):
                    source_type = "whatsapp"
                counters["converted_wa_jids"] += 1
            elif not is_prot:
                purge_ids.append(cid)
                counters["purged_unrecoverable"] += 1
                continue
        elif email.endswith("@whatsapp.local"):
            wa_digits = re.sub(r"\D+", "", email.split("@", 1)[0])
            wa_phone = sanitize_phone(wa_digits)
            phone = phone or wa_phone
            if phone:
                canon_digits = re.sub(r"\D+", "", phone)
                email = f"wa.{canon_digits}@whatsapp.local"
        elif not is_synthetic_email(email):
            repaired = repair_glued_email(email)
            if repaired != email:
                email = repaired
                counters["repaired_glued_emails"] += 1
            if not is_real_email(email):
                if phone:
                    canon_digits = re.sub(r"\D+", "", phone)
                    email = f"wa.{canon_digits}@whatsapp.local"
                    if source_type in ("gdrive", "upload", "pc", "manual", ""):
                        source_type = "whatsapp"
                    counters["converted_wa_jids"] += 1
                elif not is_prot:
                    purge_ids.append(cid)
                    counters["purged_unrecoverable"] += 1
                    continue

        # Avoid cross-workspace UNIQUE(email) clash when scoped to a single workspace
        if email != raw_em and email in other_emails_map:
            email = raw_em

        etype = classify_email(email)
        if etype != (r.get("email_type") or ""):
            counters["reclassified"] += 1

        # Company & Website hygiene
        company = re.sub(r"\s+", " ", (r.get("company") or "").strip())
        comp_low = company.lower()
        dom_stem = email.split("@", 1)[1].split(".", 1)[0].lower() if "@" in email else ""
        if comp_low and (
            comp_low in FAKE_COMPANY_NAMES
            or any(m in comp_low for m in ("pccontacts", "pcliste", "pcbenin", "pcbase"))
            or (etype in ("perso", "whatsapp", "none") and dom_stem and comp_low == dom_stem)
        ):
            company = ""
            counters["cleaned_fake_companies"] += 1

        website = (r.get("website") or "").strip()
        if _is_fake_website(website):
            website = ""
            counters["cleaned_fake_websites"] += 1
        elif etype == "pro" and not website and is_real_email(email):
            _, dweb = enrichment.deduce_company_and_website(email, "pro")
            website = dweb

        if etype == "pro" and not company and is_real_email(email):
            dcomp, _ = enrichment.deduce_company_and_website(email, "pro")
            if dcomp and dcomp.lower() not in FAKE_COMPANY_NAMES:
                company = dcomp

        # Name hygiene
        first_name = re.sub(r"\s+", " ", (r.get("first_name") or "").strip())
        last_name = re.sub(r"\s+", " ", (r.get("last_name") or "").strip())
        full_name = re.sub(r"\s+", " ", (r.get("full_name") or "").strip())
        if _is_phone_placeholder_name(full_name):
            full_name = ""
            counters["cleaned_phone_names"] += 1
        if _is_phone_placeholder_name(first_name):
            first_name = ""
        if _is_phone_placeholder_name(last_name):
            last_name = ""
        if full_name.isupper() and len(full_name) > 3:
            full_name = full_name.title()
        if first_name.isupper() and len(first_name) > 2:
            first_name = first_name.title()
        if last_name.isupper() and len(last_name) > 2:
            last_name = last_name.title()
        if not full_name and (first_name or last_name):
            full_name = f"{first_name} {last_name}".strip()
        if not full_name and etype in ("pro", "perso") and is_real_email(email):
            df, dl, dfull = enrichment.deduce_name_from_email(email, etype)
            if dfull:
                first_name = first_name or df
                last_name = last_name or dl
                full_name = dfull
                counters["deduced_names"] += 1

        # Country deduction from valid phone or real pro TLD
        country = (r.get("country") or "").strip()
        if not country:
            dc = enrichment.deduce_country(email if is_real_email(email) else "", phone, etype if is_real_email(email) else "none")
            if dc:
                country = dc
                counters["deduced_countries"] += 1

        raw_tags = r.get("tags") or ""
        tags = clean_contact_tags(raw_tags)
        if tags != raw_tags:
            counters["cleaned_tags"] += 1

        mx_status = (r.get("mx_status") or "unchecked").strip().lower()
        if not is_real_email(email):
            mx_status = "unchecked"

        r["email"] = email
        r["email_type"] = etype
        r["phone"] = phone
        r["company"] = company
        r["website"] = website
        r["first_name"] = first_name
        r["last_name"] = last_name
        r["full_name"] = full_name
        r["country"] = country
        r["tags"] = tags
        r["source_type"] = source_type
        r["mx_status"] = mx_status
        r["lead_score"] = enrichment.compute_lead_score(r)
        surviving.append(r)

    # Pass 2: Union-Find deduplication across surviving rows (exact email, gmail alias, same phone within workspace)
    n = len(surviving)
    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    seen_email: Dict[str, int] = {}
    seen_alias: Dict[str, int] = {}
    seen_phone: Dict[Tuple[int, str], int] = {}

    for idx, r in enumerate(surviving):
        em = r["email"].lower()
        if em in seen_email:
            _union(seen_email[em], idx)
        else:
            seen_email[em] = idx

        if is_real_email(em):
            al = _normalize_email_alias(em)
            if al:
                if al in seen_alias:
                    _union(seen_alias[al], idx)
                else:
                    seen_alias[al] = idx

        pkey = _phone_match_key(r.get("phone") or "")
        if pkey:
            ws_k = (int(r.get("workspace_id") or 1), pkey)
            if ws_k in seen_phone:
                _union(seen_phone[ws_k], idx)
            else:
                seen_phone[ws_k] = idx

    groups: Dict[int, List[Dict[str, Any]]] = {}
    for idx, r in enumerate(surviving):
        groups.setdefault(_find(idx), []).append(r)

    def _winner_key(c: Dict[str, Any]) -> Tuple[int, int, int, int, int]:
        real_e = 1 if is_real_email(c.get("email") or "") else 0
        prot = 1 if int(c["id"]) in protected_ids else 0
        filled = sum(
            1
            for k in ("full_name", "phone", "company", "role", "website", "country", "tags")
            if (c.get(k) or "").strip()
        )
        return (real_e, prot, int(c.get("lead_score") or 0), filled, -int(c["id"]))

    winners: List[Dict[str, Any]] = []
    relink_pairs: List[Tuple[int, int]] = []  # (loser_id, winner_id)
    loser_ids: List[int] = []

    for items in groups.values():
        ordered = sorted(items, key=_winner_key, reverse=True)
        w = ordered[0]
        if len(ordered) > 1:
            counters["merged_duplicates"] += len(ordered) - 1
            alt_emails: List[str] = []
            tags = w.get("tags") or ""
            notes = w.get("notes") or ""
            best_deal = float(w.get("deal_value") or 0)
            best_status = (w.get("status") or "new").strip().lower()
            for o in ordered[1:]:
                for field in ("first_name", "last_name", "full_name", "phone", "company", "role", "website", "country", "industry", "assigned_to"):
                    if not (w.get(field) or "").strip() and (o.get(field) or "").strip():
                        w[field] = o[field]
                best_deal = max(best_deal, float(o.get("deal_value") or 0))
                o_st = (o.get("status") or "new").strip().lower()
                if best_status != "unsubscribed" and o_st != "unsubscribed":
                    if _STATUS_RANK.get(o_st, 1) > _STATUS_RANK.get(best_status, 1):
                        best_status = o_st
                tags = merge_tags(tags, o.get("tags") or "")
                o_em = (o.get("email") or "").strip().lower()
                if o_em and o_em != w["email"] and is_real_email(o_em) and o_em not in alt_emails:
                    alt_emails.append(o_em)
                if (o.get("notes") or "").strip() and o["notes"] not in notes:
                    notes = (notes + "\n" + o["notes"]).strip()
                lid = int(o["id"])
                loser_ids.append(lid)
                if lid in protected_ids:
                    relink_pairs.append((lid, int(w["id"])))

            if alt_emails:
                extra_note = f"Emails fusionnés : {', '.join(alt_emails)}"
                if extra_note not in notes:
                    notes = (notes + "\n" + extra_note).strip()
            w["tags"] = clean_contact_tags(tags)
            w["notes"] = notes
            w["deal_value"] = best_deal
            w["status"] = best_status
            w["lead_score"] = enrichment.compute_lead_score(w)
        winners.append(w)

    # Compute final preview stats
    email_after = sum(1 for w in winners if is_real_email(w["email"]))
    wa_after = sum(
        1
        for w in winners
        if (w.get("phone") or "").strip()
        or (w.get("source_type") or "") in ("whatsapp", "whatsapp_group")
        or (w.get("email") or "").endswith("@whatsapp.local")
    )
    both_after = sum(1 for w in winners if is_real_email(w["email"]) and (w.get("phone") or "").strip())

    # Identify rows whose persisted columns actually changed
    update_tuples = []
    for w in winners:
        cid = int(w["id"])
        orig = originals[cid]
        if any(
            [
                w["email"] != (orig.get("email") or ""),
                w["first_name"] != (orig.get("first_name") or ""),
                w["last_name"] != (orig.get("last_name") or ""),
                w["full_name"] != (orig.get("full_name") or ""),
                w["phone"] != (orig.get("phone") or ""),
                w["company"] != (orig.get("company") or ""),
                (w.get("website") or "") != (orig.get("website") or ""),
                (w.get("country") or "") != (orig.get("country") or ""),
                w["tags"] != (orig.get("tags") or ""),
                w["notes"] != (orig.get("notes") or ""),
                w["status"] != (orig.get("status") or ""),
                w["email_type"] != (orig.get("email_type") or ""),
                w["mx_status"] != (orig.get("mx_status") or ""),
                w["source_type"] != (orig.get("source_type") or ""),
                int(w["lead_score"]) != int(orig.get("lead_score") or 0),
                float(w.get("deal_value") or 0) != float(orig.get("deal_value") or 0),
            ]
        ):
            update_tuples.append(
                (
                    w["email"], w["first_name"], w["last_name"], w["full_name"],
                    w["phone"], w["company"], w.get("website") or "", w.get("country") or "",
                    w["tags"], w["notes"], w["status"], w["email_type"], w["mx_status"],
                    w["source_type"], int(w["lead_score"]), float(w.get("deal_value") or 0),
                    now, cid,
                )
            )

    if not dry_run:
        with get_conn() as conn:
            # 1. Relink child tables only for losers that actually appear in those tables
            if relink_pairs:
                loser_to_winner = {lid: wid for lid, wid in relink_pairs}
                for tbl in CHILD_CONTACT_TABLES:
                    hit_losers = [lid for lid, _ in relink_pairs if lid in table_cids.get(tbl, set())]
                    if not hit_losers:
                        continue
                    if tbl == "sequence_enrollments":
                        for lid in hit_losers:
                            wid = loser_to_winner[lid]
                            try:
                                conn.execute(
                                    "DELETE FROM sequence_enrollments WHERE contact_id = ? "
                                    "AND sequence_id IN (SELECT sequence_id FROM sequence_enrollments WHERE contact_id = ?)",
                                    (lid, wid),
                                )
                            except sqlite3.OperationalError:
                                pass
                    for lid in hit_losers:
                        wid = loser_to_winner[lid]
                        try:
                            conn.execute(f"UPDATE {tbl} SET contact_id = ? WHERE contact_id = ?", (wid, lid))
                        except (sqlite3.OperationalError, sqlite3.IntegrityError):
                            pass

            # 2. Delete losers & unrecoverable junk BEFORE updates so no UNIQUE(email) collides
            all_delete_ids = list(dict.fromkeys(loser_ids + purge_ids))
            for i in range(0, len(all_delete_ids), 450):
                chunk = all_delete_ids[i : i + 450]
                ph = ",".join("?" for _ in chunk)
                conn.execute(f"DELETE FROM contacts WHERE id IN ({ph})", chunk)

            # 3. Apply updates (handle rare email swaps safely via per-row fallback only on IntegrityError)
            if update_tuples:
                try:
                    for i in range(0, len(update_tuples), 500):
                        conn.executemany(
                            """
                            UPDATE contacts SET
                                email = ?, first_name = ?, last_name = ?, full_name = ?,
                                phone = ?, company = ?, website = ?, country = ?,
                                tags = ?, notes = ?, status = ?, email_type = ?, mx_status = ?,
                                source_type = ?, lead_score = ?, deal_value = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            update_tuples[i : i + 500],
                        )
                except sqlite3.IntegrityError:
                    # Two surviving rows swapped emails; stage changed emails with temp prefix first
                    conn.execute("SAVEPOINT sp_swap")
                    for idx_u, row_u in enumerate(update_tuples):
                        orig_em = originals[row_u[-1]]["email"]
                        if row_u[0] != orig_em:
                            conn.execute("UPDATE contacts SET email = ? WHERE id = ?", (f"__tmp_{row_u[-1]}_{idx_u}@tmp.local", row_u[-1]))
                    conn.executemany(
                        """
                        UPDATE contacts SET
                            email = ?, first_name = ?, last_name = ?, full_name = ?,
                            phone = ?, company = ?, website = ?, country = ?,
                            tags = ?, notes = ?, status = ?, email_type = ?, mx_status = ?,
                            source_type = ?, lead_score = ?, deal_value = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        update_tuples,
                    )
                    conn.execute("RELEASE sp_swap")

    return {
        "ok": True,
        "dry_run": dry_run,
        "total_before": total_before,
        "total_after": len(winners),
        "email_contacts_after": email_after,
        "whatsapp_contacts_after": wa_after,
        "multichannel_after": both_after,
        "updated_rows": len(update_tuples),
        **counters,
    }


def get_quality_health(workspace_id: Optional[int] = None) -> Dict[str, Any]:
    ws_clause = " WHERE COALESCE(workspace_id, 1) = ?" if workspace_id is not None else ""
    ws_and = " AND COALESCE(workspace_id, 1) = ?" if workspace_id is not None else ""
    ws_p = (max(1, int(workspace_id)),) if workspace_id is not None else ()
    with get_conn() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM contacts{ws_clause}", ws_p).fetchone()[0]
        invalid_mx = conn.execute(f"SELECT COUNT(*) FROM contacts WHERE mx_status = 'invalid'{ws_and}", ws_p).fetchone()[0]
        email_total = conn.execute(f"SELECT COUNT(*) FROM contacts WHERE {REAL_EMAIL_SQL}{ws_and}", ws_p).fetchone()[0]
        wa_total = conn.execute(f"SELECT COUNT(*) FROM contacts WHERE {VALID_WA_SQL}{ws_and}", ws_p).fetchone()[0]
        multi_total = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE {REAL_EMAIL_SQL} AND TRIM(COALESCE(phone, '')) != ''{ws_and}", ws_p
        ).fetchone()[0]
        generic_cnt = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE {REAL_EMAIL_SQL} AND email_type = 'generic'{ws_and}", ws_p
        ).fetchone()[0]
        missing_phone = conn.execute(f"SELECT COUNT(*) FROM contacts WHERE TRIM(COALESCE(phone, '')) = ''{ws_and}", ws_p).fetchone()[0]
        missing_name = conn.execute(f"SELECT COUNT(*) FROM contacts WHERE TRIM(COALESCE(full_name, '')) = ''{ws_and}", ws_p).fetchone()[0]
        s_wa_net_cnt = conn.execute(f"SELECT COUNT(*) FROM contacts WHERE LOWER(email) LIKE '%@s.whatsapp.net'{ws_and}", ws_p).fetchone()[0]
        synth_emails = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE (LOWER(email) LIKE '%.local' OR LOWER(email) LIKE '%@s.whatsapp.net'){ws_and}", ws_p
        ).fetchone()[0]
        light_rows = conn.execute(
            f"SELECT email, email_type, phone, company, website, full_name FROM contacts{ws_clause}", ws_p
        ).fetchall()

    glued_cnt = 0
    invalid_phones = 0
    dirty_cnt = 0
    for r in light_rows:
        rd = dict(r)
        em = (rd["email"] or "").strip().lower()
        if not is_synthetic_email(em) and repair_glued_email(em) != em:
            glued_cnt += 1
        ph = (rd["phone"] or "").strip()
        if ph and sanitize_phone(ph) != ph:
            invalid_phones += 1
        if _row_needs_cleaning(rd):
            dirty_cnt += 1

    groups = find_duplicate_groups()
    phone_dups = sum(1 for g in groups if g["kind"] == "phone")
    name_dups = sum(1 for g in groups if g["kind"] == "name")
    email_dups = sum(1 for g in groups if g["kind"] == "email_norm")

    if total == 0:
        health_score = 100
    else:
        penalty = (
            min(25, phone_dups * 5)
            + min(10, name_dups * 2)
            + min(25, int((dirty_cnt / max(1, total)) * 80))
            + min(20, int((invalid_mx / max(1, total)) * 100))
            + min(10, int((generic_cnt / max(1, total)) * 40))
            + min(10, int((missing_name / max(1, total)) * 20))
        )
        health_score = max(0, min(100, 100 - penalty))

    return {
        "total": total,
        "health_score": health_score,
        "phone_duplicates": phone_dups,
        "name_duplicates": name_dups,
        "email_duplicates": email_dups,
        "invalid_mx": invalid_mx,
        "generic_emails": generic_cnt,
        "synthetic_emails": synth_emails,
        "s_whatsapp_net_count": s_wa_net_cnt,
        "glued_emails_count": glued_cnt,
        "invalid_phones_count": invalid_phones,
        "dirty_contacts_count": dirty_cnt,
        "email_contacts_total": email_total,
        "whatsapp_contacts_total": wa_total,
        "multichannel_count": multi_total,
        "missing_phone": missing_phone,
        "missing_name": missing_name,
    }


def normalize_contacts_data(default_country_code: str = "+228", workspace_id: Optional[int] = None) -> Dict[str, Any]:
    now = datetime.now().isoformat(timespec="seconds")
    updated = 0
    with get_conn() as conn:
        if workspace_id is not None:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, first_name, last_name, full_name, phone, tags FROM contacts WHERE COALESCE(workspace_id, 1) = ?",
                    (max(1, int(workspace_id)),),
                ).fetchall()
            ]
        else:
            rows = [dict(r) for r in conn.execute("SELECT id, first_name, last_name, full_name, phone, tags FROM contacts").fetchall()]
        updates = []
        for r in rows:
            fn = re.sub(r"\s+", " ", (r["first_name"] or "").strip())
            ln = re.sub(r"\s+", " ", (r["last_name"] or "").strip())
            full = re.sub(r"\s+", " ", (r["full_name"] or "").strip())
            if _is_phone_placeholder_name(full):
                full = ""
            if full.isupper() and len(full) > 3:
                full = full.title()
            if fn.isupper() and len(fn) > 2:
                fn = fn.title()
            if ln.isupper() and len(ln) > 2:
                ln = ln.title()

            raw_phone = (r["phone"] or "").strip()
            norm_phone = sanitize_phone(raw_phone, default_cc=default_country_code or "+228")
            norm_tags = clean_contact_tags(r["tags"] or "")

            if (fn, ln, full, norm_phone, norm_tags) != (
                r["first_name"] or "", r["last_name"] or "", r["full_name"] or "",
                raw_phone, r["tags"] or "",
            ):
                updates.append((fn, ln, full, norm_phone, norm_tags, now, r["id"]))
                updated += 1

        if updates:
            conn.executemany(
                "UPDATE contacts SET first_name = ?, last_name = ?, full_name = ?, phone = ?, tags = ?, updated_at = ? WHERE id = ?",
                updates,
            )
    return {"ok": True, "updated": updated}


def purge_contacts_by_quality(mode: str, workspace_id: Optional[int] = None) -> Dict[str, Any]:
    ws_and = " AND COALESCE(workspace_id, 1) = ?" if workspace_id is not None else ""
    ws_p = (max(1, int(workspace_id)),) if workspace_id is not None else ()
    with get_conn() as conn:
        if mode == "invalid_mx":
            cur = conn.execute(f"DELETE FROM contacts WHERE mx_status = 'invalid'{ws_and}", ws_p)
            return {"ok": True, "deleted": cur.rowcount, "mode": mode}
        if mode == "generic_noreply":
            cur = conn.execute(
                f"DELETE FROM contacts WHERE email_type = 'generic' AND (LOWER(email) LIKE 'noreply@%' OR LOWER(email) LIKE 'no-reply@%' OR LOWER(email) LIKE 'donotreply@%'){ws_and}",
                ws_p,
            )
            return {"ok": True, "deleted": cur.rowcount, "mode": mode}
        if mode == "unsubscribed":
            cur = conn.execute(f"DELETE FROM contacts WHERE status = 'unsubscribed'{ws_and}", ws_p)
            return {"ok": True, "deleted": cur.rowcount, "mode": mode}
    return {"ok": False, "error": "Mode de nettoyage inconnu.", "deleted": 0}


def get_stats(workspace_id: Optional[int] = None) -> Dict[str, Any]:
    ws_clause = " WHERE COALESCE(workspace_id, 1) = ?" if workspace_id is not None else ""
    ws_and = " AND COALESCE(workspace_id, 1) = ?" if workspace_id is not None else ""
    ws_params = (int(workspace_id),) if workspace_id is not None else ()

    with get_conn() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM contacts{ws_clause}", ws_params).fetchone()[0]
        email_contacts_total = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE {REAL_EMAIL_SQL}{ws_and}", ws_params
        ).fetchone()[0]
        email_pro_count = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE {REAL_EMAIL_SQL} AND email_type = 'pro'{ws_and}", ws_params
        ).fetchone()[0]
        email_perso_count = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE {REAL_EMAIL_SQL} AND email_type = 'perso'{ws_and}", ws_params
        ).fetchone()[0]
        email_generic_count = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE {REAL_EMAIL_SQL} AND email_type = 'generic'{ws_and}", ws_params
        ).fetchone()[0]
        whatsapp_contacts_total = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE {VALID_WA_SQL}{ws_and}", ws_params
        ).fetchone()[0]
        multichannel_count = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE {REAL_EMAIL_SQL} AND TRIM(COALESCE(phone, '')) != ''{ws_and}",
            ws_params,
        ).fetchone()[0]
        whatsapp_only_count = conn.execute(
            f"SELECT COUNT(*) FROM contacts WHERE {VALID_WA_SQL} AND NOT ({REAL_EMAIL_SQL}){ws_and}",
            ws_params,
        ).fetchone()[0]

        by_source = {
            r["source_type"]: r["cnt"]
            for r in conn.execute(
                f"SELECT source_type, COUNT(*) AS cnt FROM contacts{ws_clause} GROUP BY source_type",
                ws_params,
            ).fetchall()
        }
        by_status = {
            r["status"]: r["cnt"]
            for r in conn.execute(
                f"SELECT status, COUNT(*) AS cnt FROM contacts{ws_clause} GROUP BY status",
                ws_params,
            ).fetchall()
        }
        pipeline_value_by_status = {
            r["status"]: float(r["val"] or 0)
            for r in conn.execute(
                f"SELECT status, COALESCE(SUM(deal_value), 0) AS val FROM contacts{ws_clause} GROUP BY status",
                ws_params,
            ).fetchall()
        }
        pipeline_value_total = float(
            conn.execute(
                f"SELECT COALESCE(SUM(deal_value), 0) FROM contacts WHERE status != 'unsubscribed'{ws_and}",
                ws_params,
            ).fetchone()[0]
            or 0
        )
        by_email_type = {
            r["email_type"]: r["cnt"]
            for r in conn.execute(
                f"SELECT email_type, COUNT(*) AS cnt FROM contacts{ws_clause} GROUP BY email_type",
                ws_params,
            ).fetchall()
        }
        by_mx = {
            r["mx_status"]: r["cnt"]
            for r in conn.execute(
                f"SELECT mx_status, COUNT(*) AS cnt FROM contacts{ws_clause} GROUP BY mx_status",
                ws_params,
            ).fetchall()
        }
        light_rows = conn.execute(
            f"SELECT email, email_type, phone, company, website, full_name FROM contacts{ws_clause}",
            ws_params,
        ).fetchall()
        tags_rows = [
            r["tags"]
            for r in conn.execute(f"SELECT tags FROM contacts WHERE tags != ''{ws_and}", ws_params).fetchall()
        ]
        imports_count = conn.execute("SELECT COUNT(*) FROM import_logs").fetchone()[0]
        avg_score = conn.execute(f"SELECT COALESCE(ROUND(AVG(lead_score)), 0) FROM contacts{ws_clause}", ws_params).fetchone()[0]
        hot_leads = conn.execute(f"SELECT COUNT(*) FROM contacts WHERE lead_score >= 60{ws_and}", ws_params).fetchone()[0]
        top_countries = [
            {"country": r["country"], "count": r["cnt"]}
            for r in conn.execute(
                f"SELECT country, COUNT(*) AS cnt FROM contacts WHERE country != ''{ws_and} GROUP BY country ORDER BY cnt DESC LIMIT 20",
                ws_params,
            ).fetchall()
        ]
        recent_imports = [
            dict(r)
            for r in conn.execute(
                "SELECT source_name, inserted, updated, imported_at FROM import_logs ORDER BY id DESC LIMIT 10"
            ).fetchall()
        ]

    domain_counts: Dict[str, int] = {}
    dirty_contacts_count = 0
    for row in light_rows:
        rd = dict(row)
        e = (rd["email"] or "").strip().lower()
        if is_real_email(e) and "@" in e:
            d = e.split("@", 1)[1]
            domain_counts[d] = domain_counts.get(d, 0) + 1
        if _row_needs_cleaning(rd):
            dirty_contacts_count += 1

    tag_counts: Dict[str, int] = {}
    for ts in tags_rows:
        for t in ts.split(","):
            t = t.strip()
            if t:
                tag_counts[t] = tag_counts.get(t, 0) + 1

    top_domains = sorted(domain_counts.items(), key=lambda x: x[1], reverse=True)[:15]
    top_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)[:150]

    return {
        "total_contacts": total,
        "email_contacts_total": int(email_contacts_total or 0),
        "email_pro_count": int(email_pro_count or 0),
        "email_perso_count": int(email_perso_count or 0),
        "email_generic_count": int(email_generic_count or 0),
        "whatsapp_contacts_total": int(whatsapp_contacts_total or 0),
        "whatsapp_only_count": int(whatsapp_only_count or 0),
        "multichannel_count": int(multichannel_count or 0),
        "dirty_contacts_count": int(dirty_contacts_count),
        "unique_domains": len(domain_counts),
        "imports_count": imports_count,
        "by_source": by_source,
        "by_status": by_status,
        "pipeline_value_total": pipeline_value_total,
        "pipeline_value_by_status": pipeline_value_by_status,
        "by_email_type": by_email_type,
        "by_mx": by_mx,
        "avg_score": int(avg_score or 0),
        "hot_leads": int(hot_leads or 0),
        "top_countries": top_countries,
        "top_domains": [{"domain": d, "count": c} for d, c in top_domains],
        "top_tags": [{"tag": t, "count": c} for t, c in top_tags],
        "recent_imports": list(reversed(recent_imports)),
    }


def get_import_logs(limit: int = 100, workspace_id: Optional[int] = None) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        if workspace_id is not None:
            rows = conn.execute(
                "SELECT * FROM import_logs WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT ?",
                (max(1, int(workspace_id)), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM import_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
    return [dict(r) for r in rows]


def seed_entrepreneurs_jeunes_femmes_ws1() -> Dict[str, Any]:
    """Idempotently seed 'Liste des Jeunes et femmes entrepreneurs (Togo)' strictly into WS #1."""
    flag_key = "seed_entrepreneurs_jf_v2"
    if get_app_setting(flag_key, "0") == "1":
        return {"skipped": True, "reason": "already_seeded"}

    json_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "entrepreneurs_jeunes_femmes_tg.json")
    if not os.path.isfile(json_path):
        return {"skipped": True, "reason": "file_missing"}

    with open(json_path, "r", encoding="utf-8") as f:
        records = json.load(f)
    if not isinstance(records, list) or not records:
        return {"skipped": True, "reason": "empty_data"}

    res = upsert_contacts(
        records=records,
        source_type="pdf_import",
        source_name="Liste Jeunes & Femmes Entrepreneurs (Togo)",
        source_ref="entrepreneurs_jeunes_femmes_tg.json",
        extra_tag="Entrepreneurs_Togo",
        workspace_id=1,
    )

    phones_repaired = 0
    with get_conn() as conn:
        for rec in records:
            em = repair_glued_email((rec.get("email") or "").strip().lower())
            if not em or "@" not in em:
                continue
            ind = (rec.get("industry") or "").strip()
            country = (rec.get("country") or "Togo").strip()
            clean_ph = (rec.get("phone") or "").strip()
            if clean_ph:
                cur_ph = conn.execute(
                    """
                    UPDATE contacts
                    SET phone = ?
                    WHERE COALESCE(workspace_id, 1) = 1 AND email = ?
                      AND (phone IS NULL OR TRIM(phone) = '' OR phone LIKE '% %' OR phone LIKE '%/%' OR LENGTH(phone) > 13 OR phone NOT LIKE '+%')
                    """,
                    (clean_ph, em),
                )
                phones_repaired += cur_ph.rowcount or 0
            conn.execute(
                """
                UPDATE contacts
                SET country = COALESCE(NULLIF(TRIM(country), ''), ?),
                    industry = COALESCE(NULLIF(TRIM(industry), ''), ?)
                WHERE COALESCE(workspace_id, 1) = 1 AND email = ?
                """,
                (country, ind, em),
            )

    set_app_setting(flag_key, "1")
    return {**res, "phones_repaired": phones_repaired, "skipped": False}
