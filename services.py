import concurrent.futures
import html
import mimetypes
import os
import random
import re
import smtplib
import threading
import time
import uuid
from datetime import datetime
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from typing import Any, Dict, List, Optional, Tuple

import dns.resolver

import db
import parsers

_MX_CACHE: Dict[str, str] = {}


def check_domain_mx(domain: str) -> str:
    dom = (domain or "").strip().lower()
    if not dom or "." not in dom:
        return "invalid"
    if dom in _MX_CACHE:
        return _MX_CACHE[dom]

    resolver = dns.resolver.Resolver()
    resolver.timeout = 3.0
    resolver.lifetime = 4.0
    try:
        answers = resolver.resolve(dom, "MX")
        status = "valid" if len(answers) > 0 else "invalid"
    except Exception:
        # Fallback: check A record (some small domains accept mail on A record)
        try:
            answers_a = resolver.resolve(dom, "A")
            status = "valid" if len(answers_a) > 0 else "invalid"
        except Exception:
            status = "invalid"

    _MX_CACHE[dom] = status
    return status


def verify_contacts_mx(contact_ids: Optional[List[int]] = None, limit: int = 500, workspace_id: Optional[int] = None) -> Dict[str, Any]:
    ws_and = " AND COALESCE(workspace_id, 1) = ?" if workspace_id is not None else ""
    ws_p = (max(1, int(workspace_id)),) if workspace_id is not None else ()
    with db.get_conn() as conn:
        if contact_ids:
            placeholders = ",".join("?" for _ in contact_ids)
            rows = conn.execute(
                f"SELECT id, email FROM contacts WHERE id IN ({placeholders}){ws_and}",
                list(contact_ids) + list(ws_p),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT id, email FROM contacts WHERE mx_status = 'unchecked' AND {db.REAL_EMAIL_SQL}{ws_and} LIMIT ?",
                list(ws_p) + [limit],
            ).fetchall()
            if not rows:
                rows = conn.execute(
                    f"SELECT id, email FROM contacts WHERE {db.REAL_EMAIL_SQL}{ws_and} LIMIT ?",
                    list(ws_p) + [limit],
                ).fetchall()

    rows = [r for r in rows if db.is_real_email(r["email"])]

    domains = sorted(
        {
            r["email"].split("@", 1)[1].lower()
            for r in rows
            if "@" in r["email"]
        }
    )

    domain_results: Dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futs = {pool.submit(check_domain_mx, d): d for d in domains}
        for fut in concurrent.futures.as_completed(futs):
            d = futs[fut]
            try:
                domain_results[d] = fut.result()
            except Exception:
                domain_results[d] = "invalid"

    valid_cnt = 0
    invalid_cnt = 0
    with db.get_conn() as conn:
        for r in rows:
            dom = r["email"].split("@", 1)[1].lower() if "@" in r["email"] else ""
            st = domain_results.get(dom, "invalid")
            conn.execute("UPDATE contacts SET mx_status = ? WHERE id = ?", (st, r["id"]))
            if st == "valid":
                valid_cnt += 1
            else:
                invalid_cnt += 1

    return {
        "checked_contacts": len(rows),
        "checked_domains": len(domains),
        "valid": valid_cnt,
        "invalid": invalid_cnt,
    }


# ---------------- WATCHED FOLDERS ----------------

SKIP_WATCH_DIRS = {
    "node_modules", ".git", "__pycache__", "AppData", "Windows",
    "Program Files", "Program Files (x86)", "$Recycle.Bin",
}


def run_watched_folders_once() -> Dict[str, Any]:
    with db.get_conn() as conn:
        watchers = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM watched_folders WHERE enabled = 1"
            ).fetchall()
        ]
        known_files = {
            r["file_path"]: r["mtime"]
            for r in conn.execute("SELECT file_path, mtime FROM watched_file_state").fetchall()
        }

    total_files = 0
    total_inserted = 0
    total_updated = 0
    now = datetime.now().isoformat(timespec="seconds")

    for w in watchers:
        root = w["path"]
        if not os.path.isdir(root):
            continue
        exts = (
            {".csv", ".tsv", ".xlsx", ".xls", ".vcf", ".json"}
            if w["mode"] == "structured"
            else {".csv", ".tsv", ".xlsx", ".xls", ".vcf", ".json", ".pdf", ".docx", ".txt"}
        )

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                d for d in dirnames
                if d not in SKIP_WATCH_DIRS and not d.startswith(".")
            ]
            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                if ext not in exts:
                    continue
                fp = os.path.join(dirpath, fn)
                try:
                    mtime = os.path.getmtime(fp)
                except OSError:
                    continue

                if fp in known_files and abs(known_files[fp] - mtime) < 1.0:
                    continue

                try:
                    records = parsers.parse_file(fp)
                    if records:
                        res = db.upsert_contacts(
                            records=records,
                            source_type="pc",
                            source_name=f"[Auto] {fn}",
                            source_ref=fp,
                            extra_tag=w["tag"] or "Auto-Import",
                        )
                        total_files += 1
                        total_inserted += res["inserted"]
                        total_updated += res["updated"]
                except Exception:
                    pass

                with db.get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO watched_file_state (file_path, mtime, imported_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(file_path) DO UPDATE SET mtime = excluded.mtime, imported_at = excluded.imported_at
                        """,
                        (fp, mtime, now),
                    )
                known_files[fp] = mtime

        with db.get_conn() as conn:
            conn.execute(
                "UPDATE watched_folders SET last_scan_at = ? WHERE id = ?",
                (now, w["id"]),
            )

    return {
        "watchers_checked": len(watchers),
        "files_imported": total_files,
        "inserted": total_inserted,
        "updated": total_updated,
    }


_watcher_started = False


def start_background_watcher(interval_seconds: int = 60) -> None:
    global _watcher_started
    if _watcher_started:
        return
    _watcher_started = True

    def _loop() -> None:
        while True:
            time.sleep(interval_seconds)
            try:
                run_watched_folders_once()
            except Exception:
                pass

    t = threading.Thread(target=_loop, daemon=True)
    t.start()


# ---------------- SMTP MAIL MERGE ----------------


def html_to_clean_text(raw: str) -> str:
    """Convert HTML email body to crisp, entity-decoded plain text (anti-spam best practice)."""
    s = str(raw or "")
    s = re.sub(r"<style[\s\S]*?</style>", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"<script[\s\S]*?</script>", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"</(p|div|li|tr|h[1-6])\s*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<li[^>]*>", "• ", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in s.splitlines()]
    out_lines: List[str] = []
    prev_blank = False
    for ln in lines:
        if not ln:
            if not prev_blank and out_lines:
                out_lines.append("")
            prev_blank = True
        else:
            out_lines.append(ln)
            prev_blank = False
    return "\n".join(out_lines).strip()


def render_merge_text(template_str: str, contact: Dict[str, Any]) -> str:
    raw_first = (contact.get("first_name") or "").strip()
    if not raw_first:
        fn_src = (contact.get("full_name") or "").strip()
        if fn_src and "@" not in fn_src:
            cand = fn_src.split()[0]
            if cand and cand.lower() not in (contact.get("email") or "").split("@")[0].lower():
                raw_first = cand
            elif fn_src.replace(".", " ").strip().isalpha():
                raw_first = cand
    first = raw_first
    last = (contact.get("last_name") or "").strip()
    full = (contact.get("full_name") or first or "").strip()
    company = (contact.get("company") or "").strip() or "votre organisation"
    email = (contact.get("email") or "").strip()

    replacements = {
        "{prenom}": first,
        "{prénom}": first,
        "{nom}": last,
        "{nom_complet}": full,
        "{entreprise}": company,
        "{email}": email,
    }
    out = template_str
    for k, v in replacements.items():
        out = out.replace(k, v)
    # Clean awkward greeting spacing when first name is unknown (e.g. "Bonjour ,")
    if not first:
        out = re.sub(r"\b(Bonjour|Bonsoir|Salut|Hello|Cher|Chère)\s+([,!.:])", r"\1\2", out)
    return out


def send_campaign_smtp(
    contacts: List[Dict[str, Any]],
    subject_tpl: str,
    body_tpl: str,
    smtp_cfg: Dict[str, Any],
    attachment_path: Optional[str] = None,
    embed_flyer_url: Optional[str] = None,
    include_flyer_inline: bool = True,
    base_url: str = "",
    include_unsubscribe: bool = True,
    throttle_sec: float = 2.5,
) -> Dict[str, Any]:
    import campaigns

    is_http = smtp_cfg.get("transport") == "http"
    host = (smtp_cfg.get("host") or "").strip()
    username = (smtp_cfg.get("username") or "").strip()
    password = db.decrypt_secret(smtp_cfg.get("password") or "")
    from_name = (smtp_cfg.get("from_name") or "").strip()
    ws_id = max(1, int(smtp_cfg.get("workspace_id") or 1))
    try:
        daily_limit = int(smtp_cfg.get("daily_limit") or 0)
    except (TypeError, ValueError):
        daily_limit = 0

    if not is_http and (not host or not username or not password):
        raise ValueError("Configuration SMTP incomplète (hôte, email et mot de passe requis).")

    sender_domain = username.split("@", 1)[1].strip() if "@" in username else "contactshub.local"
    base_clean = (base_url or "").rstrip("/")
    has_public_https = campaigns.is_public_https_url(base_clean)

    att_bytes: Optional[bytes] = None
    att_name = ""
    att_mime = "application/octet-stream"
    if attachment_path and os.path.isfile(attachment_path):
        with open(attachment_path, "rb") as af:
            att_bytes = af.read()
        att_name = os.path.basename(attachment_path)
        guessed, _ = mimetypes.guess_type(att_name)
        att_mime = guessed or "application/octet-stream"

    flyer_cid = ""
    inline_img_html = ""
    if embed_flyer_url and include_flyer_inline:
        ext_low = os.path.splitext(embed_flyer_url.split("?", 1)[0])[1].lower()
        if ext_low in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            if campaigns.is_public_https_url(embed_flyer_url):
                inline_img_html = (
                    f'<div style="margin:20px auto 8px;max-width:560px;text-align:center;">'
                    f'<img src="{embed_flyer_url}" alt="Flyer" '
                    f'style="max-width:100%;height:auto;border-radius:10px;border:1px solid #e2e8f0;display:block;margin:0 auto;" />'
                    f'</div>'
                )
            elif att_bytes is not None and att_mime.startswith("image/"):
                flyer_cid = f"flyer_{re.sub(r'[^a-zA-Z0-9._-]', '_', att_name)}"
                inline_img_html = (
                    f'<div style="margin:20px auto 8px;max-width:560px;text-align:center;">'
                    f'<img src="cid:{flyer_cid}" alt="{html.escape(att_name)}" '
                    f'style="max-width:100%;height:auto;border-radius:10px;border:1px solid #e2e8f0;display:block;margin:0 auto;" />'
                    f'</div>'
                )

    non_unsub = [c for c in contacts if c.get("status") != "unsubscribed"]
    skipped_unsub = len(contacts) - len(non_unsub)
    eligible = [c for c in non_unsub if (c.get("mx_status") or "").lower() != "invalid"]
    skipped_invalid_mx = len(non_unsub) - len(eligible)

    sent = 0
    quota_used = 0
    http_sent_now = campaigns._get_http_daily_sent(ws_id) if (is_http and daily_limit > 0) else 0
    errors: List[Dict[str, str]] = []
    now = datetime.now().isoformat(timespec="seconds")

    server = None
    if not is_http:
        server, username = campaigns.open_smtp_connection(smtp_cfg)

    try:
        with db.get_conn() as conn:
            for idx, c in enumerate(eligible):
                if is_http and daily_limit > 0 and (http_sent_now + quota_used) >= daily_limit:
                    errors.append({
                        "email": c["email"],
                        "error": f"Quota journalier atteint ({daily_limit}/jour). Envoi interrompu pour protéger la réputation de votre compte.",
                    })
                    break
                try:
                    tracking_id = uuid.uuid4().hex
                    unsub_url = f"{base_clean}/unsubscribe/{tracking_id}" if (include_unsubscribe and has_public_https) else ""
                    subj = render_merge_text(subject_tpl, c)
                    body = render_merge_text(body_tpl, c)
                    is_html = bool(re.search(r"<(b|strong|i|em|u|p|br|div|a|ul|ol|li|h[1-6]|span)\b", body, flags=re.IGNORECASE))
                    if is_html or inline_img_html or include_unsubscribe:
                        alt_msg = MIMEMultipart("alternative")
                        plain_src = html_to_clean_text(body) if is_html else body.strip()
                        if include_unsubscribe:
                            if unsub_url:
                                plain_src += f"\n\n---\nNe plus recevoir nos messages : {unsub_url}"
                            else:
                                plain_src += "\n\n---\nPour ne plus recevoir nos messages, répondez simplement « STOP » à cet email."
                        alt_msg.attach(MIMEText(plain_src, "plain", "utf-8"))
                        html_inner = body if is_html else campaigns.format_plain_to_html(body)
                        if include_unsubscribe:
                            if unsub_url:
                                unsub_html = (
                                    f'<div style="max-width:600px;margin:14px auto 0;padding:0 12px;text-align:center;'
                                    f'font-size:11px;color:#94a3b8;font-family:Arial,sans-serif;">'
                                    f'Vous recevez ce message de {html.escape(from_name or "ContactsHub")}. '
                                    f'<a href="{unsub_url}" style="color:#64748b;text-decoration:underline;">Se désinscrire</a>.'
                                    f'</div>'
                                )
                            else:
                                unsub_html = (
                                    f'<div style="max-width:600px;margin:14px auto 0;padding:0 12px;text-align:center;'
                                    f'font-size:11px;color:#94a3b8;font-family:Arial,sans-serif;">'
                                    f'Vous recevez ce message de {html.escape(from_name or "ContactsHub")}. '
                                    f'Pour ne plus recevoir nos messages, répondez simplement « STOP » à cet email.'
                                    f'</div>'
                                )
                        else:
                            unsub_html = ""
                        alt_msg.attach(MIMEText(
                            f'<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"/></head>'
                            f'<body style="font-family:Arial,sans-serif;font-size:14px;color:#0f172a;line-height:1.5;margin:0;padding:0;">'
                            f'{html_inner}{inline_img_html}{unsub_html}</body></html>',
                            "html",
                            "utf-8",
                        ))
                        content_msg: Any = alt_msg
                    else:
                        content_msg = MIMEText(body, "plain", "utf-8")

                    if att_bytes is not None:
                        msg: Any = MIMEMultipart("mixed")
                        msg.attach(content_msg)
                        maintype, subtype = att_mime.split("/", 1) if "/" in att_mime else ("application", "octet-stream")
                        part = MIMEBase(maintype, subtype)
                        part.set_payload(att_bytes)
                        encoders.encode_base64(part)
                        part.add_header("Content-Disposition", "attachment", filename=att_name)
                        if flyer_cid:
                            part.add_header("Content-ID", f"<{flyer_cid}>")
                        msg.attach(part)
                    else:
                        msg = content_msg

                    to_name = (c.get("full_name") or "").strip()
                    to_name = "" if ("@" in to_name or not to_name) else to_name
                    msg["MIME-Version"] = "1.0"
                    msg["Date"] = formatdate(localtime=True)
                    if is_http or not ("gmail" in host.lower() and sender_domain.lower() in ("gmail.com", "googlemail.com")):
                        msg["Message-ID"] = make_msgid(domain=sender_domain)
                    msg["Subject"] = re.sub(r"[\r\n]+", " ", subj).strip()
                    msg["From"] = formataddr((from_name, username)) if from_name else username
                    msg["Reply-To"] = formataddr((from_name, username)) if from_name else username
                    msg["To"] = formataddr((to_name, c["email"])) if to_name else c["email"]
                    if include_unsubscribe:
                        if unsub_url:
                            if "@" in username:
                                msg["List-Unsubscribe"] = f"<mailto:{username}?subject=Desinscription>, <{unsub_url}>"
                            else:
                                msg["List-Unsubscribe"] = f"<{unsub_url}>"
                            msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
                        elif "@" in username:
                            msg["List-Unsubscribe"] = f"<mailto:{username}?subject=Desinscription>"

                    if is_http:
                        campaigns._smtp_transmit(smtp_cfg, msg, c["email"])
                    else:
                        server.sendmail(username, [c["email"]], msg.as_string())
                    sent += 1
                    quota_used += 1
                    if c.get("id"):
                        conn.execute(
                            """
                            INSERT INTO email_logs (
                                tracking_id, contact_id, email, sequence_id, step_order,
                                smtp_account_id, subject, status, sent_at
                            ) VALUES (?, ?, ?, NULL, 0, ?, ?, 'sent', ?)
                            """,
                            (tracking_id, c["id"], c["email"], smtp_cfg.get("id") or 0, subj, now),
                        )
                        conn.execute(
                            """
                            UPDATE contacts SET
                                status = CASE WHEN status = 'new' THEN 'contacted' ELSE status END,
                                last_contacted_at = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (now, now, c["id"]),
                        )
                    # Human-like pacing between batch emails to avoid spam burst flags
                    if throttle_sec and throttle_sec > 0 and idx < len(eligible) - 1:
                        time.sleep(throttle_sec + random.uniform(0.4, 1.4))
                except Exception as exc:
                    errors.append({"email": c["email"], "error": str(exc)})
    finally:
        if quota_used > 0:
            try:
                if is_http:
                    for _ in range(quota_used):
                        campaigns._increment_http_daily_sent(ws_id)
                else:
                    for _ in range(quota_used):
                        campaigns._increment_smtp_usage(smtp_cfg.get("id") or 0)
            except Exception:
                pass
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass

    return {
        "sent": sent,
        "skipped_unsubscribed": skipped_unsub,
        "skipped_invalid_mx": skipped_invalid_mx,
        "errors": errors,
    }
