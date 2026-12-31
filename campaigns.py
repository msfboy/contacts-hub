import email as email_lib
import html
import imaplib
import ipaddress
import json
import logging
import random
import re
import smtplib
import socket
import ssl
import threading
import time
import uuid
from datetime import datetime, timedelta
from email.header import decode_header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid, parseaddr
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import dns.resolver
import requests

import db
import services

logger = logging.getLogger(__name__)
_smtp_lock = threading.Lock()
_seq_process_lock = threading.Lock()


def _clean_header(val: str) -> str:
    return re.sub(r"[\r\n]+", " ", str(val or "")).strip()


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.IGNORECASE)
    txt = re.sub(r"</p\s*>", "\n\n", txt, flags=re.IGNORECASE)
    txt = re.sub(r"<[^>]+>", "", txt)
    return html.unescape(txt).strip()


def _looks_like_html(raw: str) -> bool:
    return bool(re.search(r"<(b|strong|i|em|u|p|br|div|a|ul|ol|li|h[1-6]|span)\b", raw or "", flags=re.IGNORECASE))


_SHARED_PAAS_SUFFIXES = (
    "up.railway.app",
    "onrender.com",
    "herokuapp.com",
    "ngrok.io",
    "ngrok-free.app",
    "trycloudflare.com",
)


def is_public_https_url(url: str) -> bool:
    """Return True only when url is a public HTTPS URL (never localhost, .local, loopback or private IP)."""
    raw = (url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlparse(raw)
    except Exception:
        return False
    if (parsed.scheme or "").lower() != "https":
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host or "." not in host:
        return False
    if host == "localhost" or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_unspecified:
            return False
    except ValueError:
        pass
    return True


def is_shared_paas_host(url: str) -> bool:
    """Return True if url points to a shared PaaS subdomain often flagged by spam filters."""
    raw = (url or "").strip()
    if not raw:
        return False
    try:
        host = (urlparse(raw).hostname or "").strip().lower()
    except Exception:
        return False
    return any(host == sfx or host.endswith(f".{sfx}") for sfx in _SHARED_PAAS_SUFFIXES)


def format_plain_to_html(text: str) -> str:
    """Convert plain text into clean, readable HTML paragraphs with escaped clickable links."""
    raw = (text or "").strip()
    if not raw:
        return "<p style=\"margin:0 0 12px 0;\"></p>"
    blocks = re.split(r"\r?\n\s*\r?\n", raw)
    parts: List[str] = []
    for block in blocks:
        b = block.strip()
        if not b:
            continue
        esc = html.escape(b)
        esc = re.sub(
            r"(https?://[^\s<]+)",
            r'<a href="\1" style="color:#006e89;text-decoration:underline;font-weight:600;">\1</a>',
            esc,
        )
        esc = re.sub(r"\r?\n", "<br>", esc)
        parts.append(f'<p style="margin:0 0 12px 0;">{esc}</p>')
    return "\n".join(parts) if parts else '<p style="margin:0 0 12px 0;"></p>'


# ---------------- DELIVERABILITY CHECKER (SPF / DMARC / MX) ----------------


def check_deliverability(domain: str) -> Dict[str, Any]:
    dom = (domain or "").strip().lower()
    if "@" in dom:
        dom = dom.split("@", 1)[1]
    if not dom or "." not in dom:
        raise ValueError("Domaine invalide.")

    resolver = dns.resolver.Resolver()
    resolver.timeout = 3.0
    resolver.lifetime = 5.0

    result: Dict[str, Any] = {
        "domain": dom,
        "mx": {"ok": False, "records": []},
        "spf": {"ok": False, "record": ""},
        "dmarc": {"ok": False, "record": ""},
        "score": 0,
        "advice": [],
    }

    # MX
    try:
        ans = resolver.resolve(dom, "MX")
        result["mx"]["records"] = [str(r.exchange).rstrip(".") for r in ans][:5]
        result["mx"]["ok"] = len(result["mx"]["records"]) > 0
    except Exception:
        pass

    # SPF (TXT on root)
    try:
        ans = resolver.resolve(dom, "TXT")
        for r in ans:
            txt = "".join(s.decode("utf-8", errors="ignore") if isinstance(s, bytes) else str(s) for s in r.strings)
            if txt.lower().startswith("v=spf1"):
                result["spf"]["ok"] = True
                result["spf"]["record"] = txt
                break
    except Exception:
        pass

    # DMARC (TXT on _dmarc.domain)
    try:
        ans = resolver.resolve(f"_dmarc.{dom}", "TXT")
        for r in ans:
            txt = "".join(s.decode("utf-8", errors="ignore") if isinstance(s, bytes) else str(s) for s in r.strings)
            if txt.lower().startswith("v=dmarc1"):
                result["dmarc"]["ok"] = True
                result["dmarc"]["record"] = txt
                break
    except Exception:
        pass

    score = 0
    if result["mx"]["ok"]:
        score += 35
    else:
        result["advice"].append("Aucun enregistrement MX détecté sur ce domaine.")

    if result["spf"]["ok"]:
        score += 35
    else:
        result["advice"].append("Ajoutez un enregistrement TXT SPF (ex: v=spf1 include:_spf.google.com ~all) pour éviter les spams.")

    if result["dmarc"]["ok"]:
        score += 30
    else:
        result["advice"].append("Ajoutez un enregistrement TXT _dmarc (ex: v=DMARC1; p=quarantine;) pour protéger votre réputation.")

    if score == 100:
        result["advice"].append("Excellente configuration DNS ! Votre domaine est prêt pour l'envoi d'emails.")

    result["score"] = score
    return result


# ---------------- MULTI-SMTP ROTATION ----------------

_smtp_rr_index = 0
HTTP_MAIL_PROVIDERS = {"brevo", "gas_webhook", "resend", "sendgrid"}
HTTP_MAIL_DEFAULT_DAILY_LIMITS = {
    "gas_webhook": 90,   # Safe under Gmail free 100/day quota
    "brevo": 290,        # Safe under Brevo free 300/day quota
    "resend": 95,        # Safe under Resend free 100/day quota
    "sendgrid": 95,      # Safe under SendGrid free 100/day quota
}
DEFAULT_FROM_EMAIL = "micro.optima.workshops@gmail.com"


def _default_public_base_url(workspace_id: int = 1, fallback: str = "") -> str:
    import os as _os
    ws_id = max(1, int(workspace_id or 1))
    ws = db.get_workspace(ws_id)
    custom = (ws.get("public_base_url") or "").strip().rstrip("/")
    if custom.startswith(("http://", "https://")):
        return custom
    env_pub = (_os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if env_pub.startswith(("http://", "https://")):
        return env_pub
    rail_dom = (_os.environ.get("RAILWAY_PUBLIC_DOMAIN") or "").strip().rstrip("/")
    if rail_dom:
        return rail_dom if rail_dom.startswith(("http://", "https://")) else f"https://{rail_dom}"
    fb = (fallback or "").strip().rstrip("/")
    return fb or "http://127.0.0.1:5050"


def _http_daily_limit(cfg: Dict[str, Any]) -> int:
    prov = (cfg.get("provider") or "brevo").strip().lower()
    try:
        dl = int(cfg.get("daily_limit") or 0)
    except (TypeError, ValueError):
        dl = 0
    return dl if dl > 0 else HTTP_MAIL_DEFAULT_DAILY_LIMITS.get(prov, 90)


def _get_http_daily_sent(workspace_id: int = 1) -> int:
    ws_id = max(1, int(workspace_id or 1))
    today = datetime.now().strftime("%Y-%m-%d")
    raw = db.get_app_setting(f"http_mail_sent_ws_{ws_id}_{today}", "0")
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError):
        return 0


def _increment_http_daily_sent(workspace_id: int = 1) -> None:
    ws_id = max(1, int(workspace_id or 1))
    today = datetime.now().strftime("%Y-%m-%d")
    cur = _get_http_daily_sent(ws_id)
    db.set_app_setting(f"http_mail_sent_ws_{ws_id}_{today}", str(cur + 1))


def get_http_mail_config(include_secret: bool = False, workspace_id: int = 1) -> Dict[str, Any]:
    """Return Cloud HTTPS Email API config scoped strictly to workspace_id."""
    ws_id = max(1, int(workspace_id or 1))
    key_name = "email_http_cfg" if ws_id == 1 else f"email_http_cfg_ws_{ws_id}"
    raw = db.get_app_setting(key_name, "")
    cfg: Dict[str, Any] = {}
    if raw:
        try:
            cfg = json.loads(raw)
        except Exception:
            cfg = {}
    api_key = db.decrypt_secret(cfg.get("api_key_enc") or "") if cfg.get("api_key_enc") else ""
    default_email = DEFAULT_FROM_EMAIL if ws_id == 1 else ""
    default_name = "MSF GROUP" if ws_id == 1 else (db.get_workspace(ws_id).get("name") or "")
    provider = (cfg.get("provider") or "gas_webhook").strip().lower()
    if provider not in HTTP_MAIL_PROVIDERS:
        provider = "gas_webhook"
    try:
        daily_limit = int(cfg.get("daily_limit") or 0)
    except (TypeError, ValueError):
        daily_limit = 0
    if daily_limit <= 0:
        daily_limit = HTTP_MAIL_DEFAULT_DAILY_LIMITS.get(provider, 90)
    out: Dict[str, Any] = {
        "enabled": bool(cfg.get("enabled", False)),
        "provider": provider,
        "from_email": (cfg.get("from_email") or default_email).strip(),
        "from_name": (cfg.get("from_name") or default_name).strip(),
        "webhook_url": (cfg.get("webhook_url") or "").strip(),
        "daily_limit": daily_limit,
        "sent_today": _get_http_daily_sent(ws_id),
        "secret_configured": bool(api_key),
    }
    if include_secret:
        out["api_key"] = api_key
    return out


def save_http_mail_config(data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    key_name = "email_http_cfg" if ws_id == 1 else f"email_http_cfg_ws_{ws_id}"
    prev = get_http_mail_config(include_secret=True, workspace_id=ws_id)
    provider = str(data.get("provider") or prev.get("provider") or "gas_webhook").strip().lower()
    if provider not in HTTP_MAIL_PROVIDERS:
        provider = "gas_webhook"
    enabled = bool(data.get("enabled", prev.get("enabled", False)))
    default_email = DEFAULT_FROM_EMAIL if ws_id == 1 else ""
    default_name = "MSF GROUP" if ws_id == 1 else (db.get_workspace(ws_id).get("name") or "")
    from_email = str(data.get("from_email") if data.get("from_email") is not None else prev.get("from_email", default_email)).strip().lower()
    from_name = str(data.get("from_name") if data.get("from_name") is not None else prev.get("from_name", default_name)).strip()
    webhook_url = str(data.get("webhook_url") if data.get("webhook_url") is not None else prev.get("webhook_url", "")).strip()
    api_key = str(data.get("api_key") or "").strip() or prev.get("api_key", "")
    try:
        daily_limit = int(data.get("daily_limit") or prev.get("daily_limit") or HTTP_MAIL_DEFAULT_DAILY_LIMITS.get(provider, 90))
    except (TypeError, ValueError):
        daily_limit = HTTP_MAIL_DEFAULT_DAILY_LIMITS.get(provider, 90)
    daily_limit = max(1, min(5000, daily_limit))
    payload = {
        "enabled": enabled,
        "provider": provider,
        "from_email": from_email or default_email,
        "from_name": from_name or default_name,
        "webhook_url": webhook_url,
        "daily_limit": daily_limit,
        "api_key_enc": db.encrypt_secret(api_key) if api_key else "",
    }
    db.set_app_setting(key_name, json.dumps(payload, ensure_ascii=False))
    return get_http_mail_config(include_secret=False, workspace_id=ws_id)


def _http_mail_is_ready(cfg: Dict[str, Any]) -> bool:
    if not cfg or not cfg.get("enabled"):
        return False
    if not (cfg.get("from_email") or "").strip():
        return False
    if cfg.get("provider") == "gas_webhook":
        return bool((cfg.get("webhook_url") or "").strip().startswith("https://"))
    return bool((cfg.get("api_key") or "").strip())


def _pick_smtp_account(smtp_account_id: Optional[int] = None, workspace_id: int = 1) -> Optional[Dict[str, Any]]:
    global _smtp_rr_index
    ws_id = max(1, int(workspace_id or 1))
    today = datetime.now().strftime("%Y-%m-%d")

    if smtp_account_id is None or int(smtp_account_id or 0) <= 0:
        http_cfg = get_http_mail_config(include_secret=True, workspace_id=ws_id)
        if _http_mail_is_ready(http_cfg):
            limit_day = _http_daily_limit(http_cfg)
            if smtp_account_id is None and _get_http_daily_sent(ws_id) >= limit_day:
                logger.info("HTTP mail daily quota reached for WS#%s (%s/%s)", ws_id, _get_http_daily_sent(ws_id), limit_day)
            else:
                return {
                    "id": -1,
                    "workspace_id": ws_id,
                    "transport": "http",
                    "provider": http_cfg["provider"],
                    "host": f"https://{http_cfg['provider']}",
                    "port": 443,
                    "username": http_cfg["from_email"],
                    "from_name": http_cfg["from_name"],
                    "daily_limit": limit_day,
                    "api_key": http_cfg.get("api_key", ""),
                    "webhook_url": http_cfg.get("webhook_url", ""),
                    "password": "",
                }

    with db.get_conn() as conn:
        # Reset daily counters if date changed
        conn.execute(
            "UPDATE smtp_accounts SET sent_today = 0, last_sent_date = ? WHERE last_sent_date != ?",
            (today, today),
        )
        if smtp_account_id is not None and int(smtp_account_id or 0) > 0:
            row = conn.execute(
                "SELECT * FROM smtp_accounts WHERE id = ? AND enabled = 1 AND COALESCE(workspace_id, 1) = ?",
                (int(smtp_account_id), ws_id),
            ).fetchone()
            return dict(row) if row else None
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM smtp_accounts WHERE enabled = 1 AND sent_today < daily_limit AND COALESCE(workspace_id, 1) = ? ORDER BY id ASC",
                (ws_id,),
            ).fetchall()
        ]
        if not rows:
            if ws_id == 1:
                legacy = conn.execute("SELECT * FROM smtp_config WHERE id = 1").fetchone()
                if legacy and legacy["host"] and legacy["username"] and legacy["password"]:
                    d = dict(legacy)
                    d["id"] = 0
                    return d
            else:
                raw_ws = db.get_app_setting(f"smtp_cfg_ws_{ws_id}", "")
                if raw_ws:
                    try:
                        d = json.loads(raw_ws)
                        if d.get("host") and d.get("username") and d.get("password"):
                            d["id"] = 0
                            return d
                    except Exception:
                        pass
            return None

    with _smtp_lock:
        chosen = rows[_smtp_rr_index % len(rows)]
        _smtp_rr_index += 1
    return chosen


def _increment_smtp_usage(account_id: int) -> None:
    if not account_id or int(account_id) <= 0:
        return
    today = datetime.now().strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE smtp_accounts SET sent_today = sent_today + 1, last_sent_date = ? WHERE id = ?",
            (today, account_id),
        )


def send_single_tracked_email(
    contact: Dict[str, Any],
    subject_tpl: str,
    body_tpl: str,
    smtp_acc: Dict[str, Any],
    base_url: str = "http://127.0.0.1:5050",
    include_unsubscribe: bool = True,
    sequence_id: Optional[int] = None,
    step_order: int = 0,
) -> Tuple[bool, str, str]:
    tracking_id = uuid.uuid4().hex
    subj = services.render_merge_text(subject_tpl, contact)
    body_rendered = services.render_merge_text(body_tpl, contact)
    ws_id = max(1, int(contact.get("workspace_id") or 1))
    ws = db.get_workspace(ws_id)
    base_url = _default_public_base_url(ws_id, fallback=base_url)
    sig = (ws.get("email_signature") or "").strip()
    has_public_https = is_public_https_url(base_url)

    unsub_url = f"{base_url.rstrip('/')}/unsubscribe/{tracking_id}" if has_public_https else ""
    pixel_url = f"{base_url.rstrip('/')}/t/open/{tracking_id}.gif" if has_public_https else ""

    if _looks_like_html(body_rendered):
        plain_core = _strip_html(body_rendered)
        html_body = body_rendered
    else:
        plain_core = body_rendered
        html_body = format_plain_to_html(body_rendered)

    if sig:
        plain_core = f"{plain_core}\n\n--\n{sig}"
        sig_html = "<br>".join(html.escape(ln) for ln in sig.splitlines())
        html_body += f'<div style="margin-top:16px;padding-top:10px;border-top:1px solid #e2e8f0;color:#475569;font-size:13px;">{sig_html}</div>'

    plain_full = plain_core
    if include_unsubscribe:
        if unsub_url:
            plain_full += f"\n\n---\nPour ne plus recevoir nos messages : {unsub_url}"
        else:
            plain_full += "\n\n---\nPour ne plus recevoir nos messages, répondez simplement « STOP » à cet email."

    if include_unsubscribe:
        if unsub_url:
            unsub_html = (
                f'<hr style="border:none;border-top:1px solid #e2e8f0;margin:20px 0;">'
                f'<p style="font-size:11px;color:#94a3b8;">Pour ne plus recevoir nos emails, '
                f'<a href="{unsub_url}" style="color:#64748b;">cliquez ici pour vous désinscrire</a>.</p>'
            )
        else:
            unsub_html = (
                '<hr style="border:none;border-top:1px solid #e2e8f0;margin:20px 0;">'
                '<p style="font-size:11px;color:#94a3b8;">Pour ne plus recevoir nos messages, '
                'répondez simplement « STOP » à cet email.</p>'
            )
    else:
        unsub_html = ""
    pixel_html = (
        f'<img src="{pixel_url}" width="1" height="1" alt="" border="0" '
        f'style="width:1px;height:1px;border:0;opacity:0;" />'
        if pixel_url
        else ""
    )
    html_full = (
        f'<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#0f172a;line-height:1.5;">'
        f"{html_body}{unsub_html}{pixel_html}"
        f"</body></html>"
    )

    msg = MIMEMultipart("alternative")
    username = _clean_header(smtp_acc["username"])
    from_name = _clean_header(smtp_acc.get("from_name") or "")
    sender_dom = username.split("@", 1)[1].strip() if "@" in username else "msfgroup.local"
    msg["MIME-Version"] = "1.0"
    msg["Date"] = formatdate(localtime=True)
    if smtp_acc.get("transport") == "http" or sender_dom.lower() not in ("gmail.com", "googlemail.com"):
        msg["Message-ID"] = make_msgid(domain=sender_dom)
    msg["Subject"] = _clean_header(subj)
    to_email = _clean_header(contact["email"])
    smtp_password = db.decrypt_secret(smtp_acc.get("password") or "")
    msg["From"] = formataddr((from_name, username)) if from_name else username
    msg["Reply-To"] = formataddr((from_name, username)) if from_name else username
    msg["To"] = to_email
    if include_unsubscribe:
        if unsub_url:
            if "@" in username:
                msg["List-Unsubscribe"] = f"<mailto:{username}?subject=Desinscription>, <{unsub_url}>"
            else:
                msg["List-Unsubscribe"] = f"<{unsub_url}>"
            msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        elif "@" in username:
            msg["List-Unsubscribe"] = f"<mailto:{username}?subject=Desinscription>"
    msg.attach(MIMEText(plain_full, "plain", "utf-8"))
    msg.attach(MIMEText(html_full, "html", "utf-8"))

    now = datetime.now().isoformat(timespec="seconds")
    try:
        _smtp_transmit(smtp_acc, msg, to_email)

        if smtp_acc.get("transport") == "http":
            _increment_http_daily_sent(ws_id)
        else:
            _increment_smtp_usage(smtp_acc.get("id") or 0)
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO email_logs (
                    tracking_id, contact_id, email, sequence_id, step_order,
                    smtp_account_id, subject, status, sent_at, workspace_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'sent', ?, ?)
                """,
                (tracking_id, contact["id"], contact["email"], sequence_id, step_order, smtp_acc.get("id") or 0, subj, now, ws_id),
            )
            conn.execute(
                """
                UPDATE contacts SET
                    status = CASE WHEN status = 'new' THEN 'contacted' ELSE status END,
                    last_contacted_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, now, contact["id"]),
            )
        return True, tracking_id, ""
    except Exception as exc:
        err = str(exc)
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO email_logs (
                    tracking_id, contact_id, email, sequence_id, step_order,
                    smtp_account_id, subject, status, sent_at, error, workspace_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'failed', ?, ?, ?)
                """,
                (tracking_id, contact["id"], contact["email"], sequence_id, step_order, smtp_acc.get("id") or 0, subj, now, err, ws_id),
            )
        return False, tracking_id, err


def _extract_msg_parts(msg: Any) -> Tuple[str, str, str]:
    subject = _clean_header(msg.get("Subject") or "")
    plain_body = ""
    html_body = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain" and not plain_body:
                plain_body = decoded
            elif ctype == "text/html" and not html_body:
                html_body = decoded
    else:
        payload = msg.get_payload(decode=True)
        if payload is not None:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
        else:
            decoded = str(msg.get_payload() or "")
        if msg.get_content_type() == "text/html":
            html_body = decoded
        else:
            plain_body = decoded
    if not plain_body and html_body:
        plain_body = _strip_html(html_body)
    if not html_body:
        html_body = "<br>".join(html.escape(ln) for ln in plain_body.splitlines()) or "<p></p>"
    return subject, plain_body, html_body


def _extract_msg_attachments(msg: Any) -> List[Dict[str, str]]:
    """Extract non-text file attachments from a MIME message as base64 dicts."""
    import base64 as _b64

    atts: List[Dict[str, str]] = []
    if not msg.is_multipart():
        return atts
    for part in msg.walk():
        disp = (part.get("Content-Disposition") or "").lower()
        fname = part.get_filename()
        if fname or "attachment" in disp:
            raw = part.get_payload(decode=True)
            if not raw:
                continue
            cid_raw = (part.get("Content-ID") or "").strip()
            cid_str = cid_raw.strip("<>").strip() if cid_raw else ""
            atts.append({
                "filename": _clean_header(fname or "piece-jointe"),
                "mime_type": part.get_content_type() or "application/octet-stream",
                "content_b64": _b64.b64encode(raw).decode("ascii"),
                "cid": cid_str,
            })
    return atts


def _extract_msg_headers(msg: Any) -> Dict[str, str]:
    """Extract deliverability-critical headers from a MIME message for HTTPS providers."""
    out: Dict[str, str] = {}
    for h in ("List-Unsubscribe", "List-Unsubscribe-Post", "Reply-To"):
        val = msg.get(h)
        if val:
            out[h] = _clean_header(str(val))
    return out


def analyze_spam_risk(
    subject: str,
    body: str,
    smtp_acc: Optional[Dict[str, Any]] = None,
    flyer_filename: str = "",
    flyer_size_kb: int = 0,
    base_url: str = "",
) -> Dict[str, Any]:
    """Evaluate spam & DMARC deliverability risks before sending a campaign."""
    score = 100
    checks: List[Dict[str, str]] = []
    subj = (subject or "").strip()
    raw_body = (body or "").strip()
    plain = _strip_html(raw_body) if _looks_like_html(raw_body) else raw_body

    acc = smtp_acc or _pick_smtp_account()
    free_domains = ("gmail.com", "googlemail.com", "yahoo.com", "yahoo.fr", "hotmail.com", "hotmail.fr", "outlook.com", "outlook.fr", "live.com")
    if acc:
        from_email = (acc.get("username") or "").strip().lower()
        dom = from_email.split("@", 1)[1] if "@" in from_email else ""
        prov = (acc.get("provider") or ("smtp" if acc.get("transport") != "http" else "")).strip().lower()
        if dom in free_domains and prov in ("brevo", "resend", "sendgrid"):
            score -= 45
            checks.append({
                "level": "critical",
                "title": f"Risque DMARC critique ({dom} via {prov.title()})",
                "detail": f"Envoyer depuis {from_email} via {prov.title()} déclenche presque systématiquement les spams Gmail/Outlook (alignement DMARC échoué).",
                "fix": "Basculez sur « Relais Gmail Google Apps Script » (authentification Google native 100 % PASS) ou utilisez un domaine pro vérifié (@msfgroup.tg).",
            })
        elif prov == "gas_webhook":
            checks.append({
                "level": "ok",
                "title": "Authentification native Gmail / Google (SPF, DKIM, DMARC PASS)",
                "detail": f"Les emails partent directement depuis votre compte Google ({from_email}).",
                "fix": "",
            })
        else:
            checks.append({
                "level": "ok",
                "title": f"Transport configuré ({prov or 'SMTP'} — {from_email})",
                "detail": "Assurez-vous que SPF, DKIM et DMARC sont validés sur le domaine expéditeur.",
                "fix": "",
            })
    else:
        score -= 20
        checks.append({
            "level": "warn",
            "title": "Aucun mode d'envoi configuré",
            "detail": "Configurez le Relais Gmail Apps Script ou un serveur SMTP avant l'envoi.",
            "fix": "Ouvrez ⚙ SMTP rapide pour activer l'envoi.",
        })

    if len(subj) < 5:
        score -= 15
        checks.append({"level": "warn", "title": "Objet trop court", "detail": "Un objet clair de 25 à 60 caractères améliore l'ouverture.", "fix": "Précisez le sujet exact du mail."})
    else:
        letters = [ch for ch in subj if ch.isalpha()]
        upper_ratio = (sum(1 for ch in letters if ch.isupper()) / len(letters)) if letters else 0.0
        if upper_ratio > 0.5 and len(letters) >= 8:
            score -= 15
            checks.append({"level": "warn", "title": "Trop de MAJUSCULES dans l'objet", "detail": "Les objets tout en majuscules sont pénalisés par les filtres anti-spam.", "fix": "Utilisez une casse normale."})
        if re.search(r"(!{2,}|\?{2,}|\$\$)", subj):
            score -= 10
            checks.append({"level": "warn", "title": "Ponctuation excessive dans l'objet", "detail": "Évitez '!!!', '???' ou '$$'.", "fix": "Gardez une ponctuation sobre."})
        if re.search(r"[🚀🔥🎁💰🎉⚡💥🤑]", subj):
            score -= 5
            checks.append({
                "level": "warn",
                "title": "Emoji promotionnel dans l'objet",
                "detail": "Les emojis promotionnels (🚀, 🔥, 🎁, 💰…) augmentent le risque de classement Promotions / Spam sur Gmail et Outlook.",
                "fix": "Retirez les emojis de l'objet pour un ton sobre et professionnel.",
            })

    spam_words = (
        "gratuit", "gratuite", "urgent", "100%", "100 %", "offre limitée",
        "offre spéciale", "dernière chance", "cliquez ici", "gagnez",
        "cadeau", "bonus", "promo choc", "argent facile", "exclusif !!!", "free",
    )
    low_all = f"{subj} {plain}".lower()
    hits = [w for w in spam_words if w in low_all]
    if hits:
        penalty = min(20, len(hits) * 5)
        score -= penalty
        checks.append({
            "level": "warn",
            "title": f"Mots sensibles détectés ({len(hits)})",
            "detail": "Termes à risque spam : " + ", ".join(hits[:6]),
            "fix": "Remplacez-les par un ton sobre et informatif.",
        })

    if re.search(r"https?://(?:127\.0\.0\.1|localhost)(?::\d+)?", raw_body, flags=re.IGNORECASE):
        score -= 30
        checks.append({
            "level": "critical",
            "title": "Liens locaux (127.0.0.1 / localhost) dans le message",
            "detail": "Des liens ou images locales (127.0.0.1 / localhost) ne s'affichent pas chez le destinataire et déclenchent immédiatement les filtres anti-spam.",
            "fix": "Remplacez-les par une URL publique HTTPS (ou retirez-les).",
        })

    all_urls = re.findall(r"https?://[^\s\"'<>]+", raw_body, flags=re.IGNORECASE)
    if any(is_shared_paas_host(u) for u in all_urls):
        score -= 10
        checks.append({
            "level": "warn",
            "title": "Sous-domaine cloud partagé détecté (ex: up.railway.app)",
            "detail": "Gmail et Outlook pénalisent les liens sur sous-domaines cloud partagés associés à une adresse @gmail.com.",
            "fix": "Connectez un domaine personnalisé (ex: msfgroup.tg) pour vos liens et votre adresse d'envoi.",
        })

    if base_url and not is_public_https_url(base_url):
        checks.append({
            "level": "warn",
            "title": "URL publique HTTPS non configurée (envoi local détecté)",
            "detail": f"La base actuelle ({base_url}) n'est pas en HTTPS public. ContactsHub désactive automatiquement le pixel de suivi local et utilise une désinscription mailto: pour éviter le classement spam.",
            "fix": "Renseignez votre URL publique HTTPS dans Paramètres / Workspace pour activer le suivi d'ouverture et la désinscription 1-clic.",
        })

    link_cnt = len(re.findall(r"https?://", raw_body, flags=re.IGNORECASE))
    if link_cnt > 5:
        score -= 10
        checks.append({"level": "warn", "title": f"Beaucoup de liens ({link_cnt})", "detail": "Limitez les emails de prospection à 1–3 liens maximum.", "fix": "Gardez un seul CTA principal."})

    if flyer_filename and flyer_size_kb > 2048:
        score -= 10
        checks.append({"level": "warn", "title": f"Pièce jointe lourde ({flyer_size_kb} Ko)", "detail": "Les flyers > 2 Mo augmentent le risque spam et ralentissent l'ouverture.", "fix": "Compressez le flyer sous 1 Mo (JPG)."})

    checks.append({
        "level": "ok",
        "title": "En-têtes RFC 5322 & List-Unsubscribe (Gmail/Yahoo 2024+)",
        "detail": "Date, Message-ID, Reply-To, version texte brut propre et désinscription 1 clic sont injectés automatiquement.",
        "fix": "",
    })

    score = max(0, min(100, score))
    level = "excellent" if score >= 85 else ("warning" if score >= 60 else "danger")
    return {"ok": True, "score": score, "level": level, "checks": checks}


def _send_via_http_api(
    http_acc: Dict[str, Any],
    to_email: str,
    subject: str,
    plain_body: str,
    html_body: str,
    attachments: Optional[List[Dict[str, str]]] = None,
    extra_headers: Optional[Dict[str, str]] = None,
) -> None:
    provider = (http_acc.get("provider") or "brevo").strip().lower()
    http_ws_id = max(1, int(http_acc.get("workspace_id") or 1))
    default_em = DEFAULT_FROM_EMAIL if http_ws_id == 1 else ""
    default_nm = "MSF GROUP" if http_ws_id == 1 else (db.get_workspace(http_ws_id).get("name") or "")
    from_email = _clean_header(http_acc.get("username") or http_acc.get("from_email") or default_em)
    from_name = _clean_header(http_acc.get("from_name") or default_nm)
    api_key = (http_acc.get("api_key") or "").strip()
    webhook_url = (http_acc.get("webhook_url") or "").strip()
    atts = attachments or []
    hdrs = extra_headers or {}
    unsub_hdr = hdrs.get("List-Unsubscribe", "")
    custom_hdrs = {k: v for k, v in hdrs.items() if k in ("List-Unsubscribe", "List-Unsubscribe-Post")}

    if provider == "gas_webhook":
        if not webhook_url.startswith("https://"):
            raise RuntimeError("URL Web App Google Apps Script manquante ou invalide (doit commencer par https://).")
        gas_payload: Dict[str, Any] = {
            "secret": api_key,
            "to": to_email,
            "subject": subject,
            "text": plain_body,
            "html": html_body,
            "from_name": from_name,
            "reply_to": from_email,
        }
        if unsub_hdr:
            gas_payload["list_unsubscribe"] = unsub_hdr
        if atts:
            gas_payload["attachments"] = [
                {
                    "filename": a["filename"],
                    "mimeType": a["mime_type"],
                    "contentBase64": a["content_b64"],
                    "cid": a.get("cid", ""),
                }
                for a in atts
            ]
        resp = requests.post(webhook_url, json=gas_payload, timeout=25)
        if not resp.ok:
            raise RuntimeError(f"Relais Gmail Apps Script HTTP {resp.status_code} : {(resp.text or '')[:180]}")
        try:
            rj = resp.json()
            if isinstance(rj, dict) and rj.get("ok") is False:
                raise RuntimeError(rj.get("error") or "Erreur du script Google Apps Script.")
        except ValueError:
            pass
        return

    if not api_key:
        raise RuntimeError(f"Clé API manquante pour le fournisseur {provider}.")

    if provider == "brevo":
        sender_obj = {"email": from_email}
        if from_name:
            sender_obj["name"] = from_name
        brevo_payload: Dict[str, Any] = {
            "sender": sender_obj,
            "replyTo": {"email": from_email, "name": from_name or from_email},
            "to": [{"email": to_email}],
            "subject": subject,
            "htmlContent": html_body,
            "textContent": plain_body,
        }
        if custom_hdrs:
            brevo_payload["headers"] = custom_hdrs
        if atts:
            brevo_payload["attachment"] = [{"name": a["filename"], "content": a["content_b64"]} for a in atts]
        resp = requests.post(
            "https://api.brevo.com/v3/smtp/email",
            headers={"api-key": api_key, "Accept": "application/json", "Content-Type": "application/json"},
            json=brevo_payload,
            timeout=25,
        )
        if not resp.ok:
            raise RuntimeError(f"Brevo API HTTP {resp.status_code} : {(resp.text or '')[:220]}")
        return

    if provider == "resend":
        from_hdr = formataddr((from_name, from_email)) if from_name else from_email
        resend_payload: Dict[str, Any] = {
            "from": from_hdr,
            "reply_to": from_email,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": plain_body,
        }
        if custom_hdrs:
            resend_payload["headers"] = custom_hdrs
        if atts:
            resend_payload["attachments"] = [{"filename": a["filename"], "content": a["content_b64"]} for a in atts]
        resp = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=resend_payload,
            timeout=25,
        )
        if not resp.ok:
            raise RuntimeError(f"Resend API HTTP {resp.status_code} : {(resp.text or '')[:220]}")
        return

    if provider == "sendgrid":
        from_obj = {"email": from_email}
        if from_name:
            from_obj["name"] = from_name
        sg_payload: Dict[str, Any] = {
            "personalizations": [{"to": [{"email": to_email}]}],
            "from": from_obj,
            "reply_to": from_obj,
            "subject": subject,
            "content": [
                {"type": "text/plain", "value": plain_body},
                {"type": "text/html", "value": html_body},
            ],
        }
        if custom_hdrs:
            sg_payload["headers"] = custom_hdrs
        if atts:
            sg_payload["attachments"] = [
                {"content": a["content_b64"], "filename": a["filename"], "type": a["mime_type"], "disposition": "attachment"}
                for a in atts
            ]
        resp = requests.post(
            "https://api.sendgrid.com/v3/mail/send",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=sg_payload,
            timeout=25,
        )
        if not resp.ok:
            raise RuntimeError(f"SendGrid API HTTP {resp.status_code} : {(resp.text or '')[:220]}")
        return

    raise RuntimeError(f"Fournisseur HTTPS inconnu : {provider}")


def open_smtp_connection(smtp_acc: Dict[str, Any]):
    """Open an IPv4-preferred SMTP / SMTP_SSL connection with Gmail password normalization & clear Railway error."""
    host = _clean_header(smtp_acc.get("host") or "")
    port = int(smtp_acc.get("port") or 587)
    username = _clean_header(smtp_acc.get("username") or "")
    smtp_password = db.decrypt_secret(smtp_acc.get("password") or "")
    if "gmail" in host.lower():
        no_spaces = smtp_password.replace(" ", "")
        if len(no_spaces) == 16 and no_spaces.isalnum():
            smtp_password = no_spaces

    connect_host = host
    try:
        v4_infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        if v4_infos:
            connect_host = v4_infos[0][4][0]
    except Exception:
        connect_host = host

    try:
        ctx = ssl.create_default_context()
        if port == 465:
            server = smtplib.SMTP_SSL(timeout=20, context=ctx)
            server._host = host
            server.connect(connect_host, port)
        else:
            server = smtplib.SMTP(timeout=20)
            server._host = host
            server.connect(connect_host, port)
            if smtp_acc.get("use_tls", 1):
                server.starttls(context=ctx)
        server.login(username, smtp_password)
        return server, username
    except (OSError, TimeoutError) as exc:
        eno = getattr(exc, "errno", None)
        msg_low = str(exc).lower()
        if eno in (101, 110, 111, 113) or "network is unreachable" in msg_low or "timed out" in msg_low:
            raise RuntimeError(
                f"Port SMTP {port} bloqué par l'hébergeur cloud ([Errno {eno or 'net'}] {exc}). "
                f"Sur Railway, activez le mode « Envoi Cloud HTTPS (Port 443 : Brevo gratuit 300/j ou Relais Gmail Apps Script) » "
                f"dans Emailing → Configuration Email."
            ) from exc
        raise


def _smtp_transmit(smtp_acc: Dict[str, Any], msg: Any, to_email: str) -> None:
    """Transmit a built MIME message over Cloud HTTPS API (port 443) or classic SMTP."""
    if smtp_acc.get("transport") == "http":
        subj, plain_body, html_body = _extract_msg_parts(msg)
        atts = _extract_msg_attachments(msg)
        hdrs = _extract_msg_headers(msg)
        _send_via_http_api(smtp_acc, to_email, subj, plain_body, html_body, attachments=atts, extra_headers=hdrs)
        return
    server, username = open_smtp_connection(smtp_acc)
    try:
        if "gmail" in (smtp_acc.get("host") or "").lower():
            mid = str(msg.get("Message-ID") or "").lower()
            if "@gmail.com" in mid or "@googlemail.com" in mid:
                del msg["Message-ID"]
        server.sendmail(username, [to_email], msg.as_string())
    finally:
        try:
            server.quit()
        except Exception:
            pass


def send_direct_email(
    to_email: str,
    subject: str,
    body: str,
    to_name: str = "",
    workspace_id: int = 1,
    contact_id: Optional[int] = None,
    smtp_account_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Send an immediate 1-to-1 direct email (contact or team collaborator) using configured SMTP."""
    recipient = _clean_header(to_email).lower()
    if not recipient or "@" not in recipient:
        return {"ok": False, "error": "Adresse email destinataire invalide."}
    subj = _clean_header(subject)
    body_raw = (body or "").strip()
    if not subj or not body_raw:
        return {"ok": False, "error": "Objet et message requis."}

    smtp_acc = _pick_smtp_account(smtp_account_id=smtp_account_id, workspace_id=int(workspace_id or 1))
    if not smtp_acc:
        return {
            "ok": False,
            "error": "Aucun serveur SMTP sélectionné ou configuré. Vérifiez Emailing → Délivrabilité & Multi-SMTP.",
        }

    ws = db.get_workspace(int(workspace_id or 1))
    sig = (ws.get("email_signature") or "").strip()
    if to_name and "{prenom}" in body_raw:
        body_raw = body_raw.replace("{prenom}", to_name.split(" ")[0])

    if _looks_like_html(body_raw):
        plain_body = _strip_html(body_raw)
        html_body = body_raw
    else:
        plain_body = body_raw
        html_body = format_plain_to_html(body_raw)

    if sig:
        plain_body = f"{plain_body}\n\n--\n{sig}"
        sig_html = "<br>".join(html.escape(ln) for ln in sig.splitlines())
        html_body += f'<div style="margin-top:16px;padding-top:10px;border-top:1px solid #e2e8f0;color:#475569;font-size:13px;">{sig_html}</div>'

    msg = MIMEMultipart("alternative")
    username = _clean_header(smtp_acc["username"])
    from_name = _clean_header(smtp_acc.get("from_name") or ws.get("name") or "")
    sender_dom = username.split("@", 1)[1].strip() if "@" in username else "msfgroup.local"
    msg["MIME-Version"] = "1.0"
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender_dom)
    msg["Subject"] = subj
    msg["From"] = formataddr((from_name, username)) if from_name else username
    msg["Reply-To"] = formataddr((from_name, username)) if from_name else username
    msg["To"] = formataddr((_clean_header(to_name), recipient)) if to_name else recipient
    msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    msg.attach(MIMEText(
        f'<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#0f172a;line-height:1.5;">{html_body}</body></html>',
        "html",
        "utf-8",
    ))

    tracking_id = uuid.uuid4().hex
    now = datetime.now().isoformat(timespec="seconds")
    ws_id_dir = max(1, int(workspace_id or 1))
    try:
        _smtp_transmit(smtp_acc, msg, recipient)
        if smtp_acc.get("transport") == "http":
            _increment_http_daily_sent(ws_id_dir)
        else:
            _increment_smtp_usage(smtp_acc.get("id") or 0)
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO email_logs (
                    tracking_id, contact_id, email, sequence_id, step_order,
                    smtp_account_id, subject, status, sent_at, workspace_id
                ) VALUES (?, ?, ?, NULL, 0, ?, ?, 'sent', ?, ?)
                """,
                (tracking_id, contact_id, recipient, smtp_acc.get("id") or 0, subj, now, ws_id_dir),
            )
            if contact_id:
                conn.execute(
                    "UPDATE contacts SET last_contacted_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, int(contact_id)),
                )
                conn.execute(
                    "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'email', ?, ?)",
                    (int(contact_id), f"✉️ Email envoyé : {subj}", now),
                )
        return {"ok": True, "tracking_id": tracking_id, "to_email": recipient, "from_email": username}
    except Exception as exc:
        err = str(exc)
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO email_logs (
                    tracking_id, contact_id, email, sequence_id, step_order,
                    smtp_account_id, subject, status, sent_at, error, workspace_id
                ) VALUES (?, ?, ?, NULL, 0, ?, ?, 'failed', ?, ?, ?)
                """,
                (tracking_id, contact_id, recipient, smtp_acc.get("id") or 0, subj, now, err, ws_id_dir),
            )
        return {"ok": False, "error": err}


# ---------------- SEQUENCE SCHEDULER ----------------


def process_due_sequences(
    max_batch: int = 10,
    apply_delay: bool = False,
    base_url: str = "",
    workspace_id: Optional[int] = None,
) -> Dict[str, Any]:
    if not _seq_process_lock.acquire(blocking=False):
        return {"processed": 0, "sent": 0, "errors": 0, "completed": 0, "skipped_busy": True}
    try:
        return _process_due_sequences_locked(
            max_batch=max_batch,
            apply_delay=apply_delay,
            base_url=base_url,
            workspace_id=workspace_id,
        )
    finally:
        _seq_process_lock.release()


def _is_quota_error(err: str) -> bool:
    low = (err or "").lower()
    return any(
        tok in low
        for tok in ("quota", "too many times", "daily limit", "limit exceeded", "service invoked too many", "http 429", "rate limit")
    )


def _process_due_sequences_locked(
    max_batch: int = 10,
    apply_delay: bool = False,
    base_url: str = "",
    workspace_id: Optional[int] = None,
) -> Dict[str, Any]:
    now_iso = datetime.now().isoformat(timespec="seconds")
    sent = 0
    errors = 0
    deferred = 0
    completed = 0

    ws_filter_sql = "AND COALESCE(s.workspace_id, 1) = ?" if workspace_id is not None else ""
    params: List[Any] = [now_iso]
    if workspace_id is not None:
        params.append(max(1, int(workspace_id)))
    params.append(max_batch)

    with db.get_conn() as conn:
        due = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT e.*, s.status AS seq_status, s.delay_min_sec, s.delay_max_sec,
                       s.include_unsubscribe, COALESCE(s.workspace_id, 1) AS seq_workspace_id
                FROM sequence_enrollments e
                JOIN sequences s ON s.id = e.sequence_id
                WHERE e.state = 'active' AND s.status = 'active' AND e.next_send_at <= ? {ws_filter_sql}
                ORDER BY e.next_send_at ASC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        ]

    for enr in due:
        with db.get_conn() as conn:
            contact_row = conn.execute("SELECT * FROM contacts WHERE id = ?", (enr["contact_id"],)).fetchone()
            steps = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM sequence_steps WHERE sequence_id = ? ORDER BY step_order ASC",
                    (enr["sequence_id"],),
                ).fetchall()
            ]

        if not contact_row or contact_row["status"] == "unsubscribed":
            with db.get_conn() as conn:
                conn.execute(
                    "UPDATE sequence_enrollments SET state = 'stopped_unsubscribed' WHERE id = ?",
                    (enr["id"],),
                )
            continue

        contact = dict(contact_row)
        if (contact.get("mx_status") or "").lower() == "invalid":
            with db.get_conn() as conn:
                conn.execute(
                    "UPDATE sequence_enrollments SET state = 'stopped_bounced', last_error = ? WHERE id = ?",
                    ("Domaine MX invalide (prévention bounce/spam)", enr["id"]),
                )
            continue
        enr_ws_id = max(1, int(enr.get("seq_workspace_id") or contact.get("workspace_id") or 1))
        contact["workspace_id"] = enr_ws_id
        next_step_idx = enr["current_step"]
        if next_step_idx >= len(steps):
            with db.get_conn() as conn:
                conn.execute("UPDATE sequence_enrollments SET state = 'completed' WHERE id = ?", (enr["id"],))
            completed += 1
            continue

        step = steps[next_step_idx]
        smtp_acc = _pick_smtp_account(workspace_id=enr_ws_id)
        if not smtp_acc:
            deferred += 1
            continue  # Skip this workspace (no account or daily quota reached) without blocking other workspaces

        eff_base = _default_public_base_url(enr_ws_id, fallback=base_url)
        ok, _, err = send_single_tracked_email(
            contact=contact,
            subject_tpl=step["subject"],
            body_tpl=step["body"],
            smtp_acc=smtp_acc,
            base_url=eff_base,
            include_unsubscribe=bool(enr["include_unsubscribe"]),
            sequence_id=enr["sequence_id"],
            step_order=step["step_order"],
        )

        if ok:
            sent += 1
            new_step = next_step_idx + 1
            if new_step >= len(steps):
                with db.get_conn() as conn:
                    conn.execute(
                        "UPDATE sequence_enrollments SET current_step = ?, state = 'completed', last_error = '' WHERE id = ?",
                        (new_step, enr["id"]),
                    )
                completed += 1
            else:
                delay_days = max(0, int(steps[new_step].get("delay_days") or 1))
                next_dt = (datetime.now() + timedelta(days=delay_days)).isoformat(timespec="seconds")
                with db.get_conn() as conn:
                    conn.execute(
                        "UPDATE sequence_enrollments SET current_step = ?, next_send_at = ?, last_error = '' WHERE id = ?",
                        (new_step, next_dt, enr["id"]),
                    )
        elif _is_quota_error(err):
            deferred += 1
            retry_dt = (datetime.now() + timedelta(hours=24)).isoformat(timespec="seconds")
            with db.get_conn() as conn:
                conn.execute(
                    "UPDATE sequence_enrollments SET next_send_at = ?, last_error = ? WHERE id = ?",
                    (retry_dt, f"Quota atteint — reporté 24h ({err[:220]})", enr["id"]),
                )
        else:
            errors += 1
            with db.get_conn() as conn:
                conn.execute(
                    "UPDATE sequence_enrollments SET state = 'stopped_error', last_error = ? WHERE id = ?",
                    (err[:300], enr["id"]),
                )

        if apply_delay and sent < len(due):
            dmin = max(1, int(enr.get("delay_min_sec") or 15))
            dmax = max(dmin, int(enr.get("delay_max_sec") or 40))
            time.sleep(random.uniform(dmin, dmax))

    return {"due_checked": len(due), "sent": sent, "errors": errors, "deferred": deferred, "completed": completed}


# ---------------- IMAP REPLY & BOUNCE AUTO-STOP ----------------

BOUNCE_SENDERS = ("mailer-daemon", "postmaster", "mail delivery subsystem", "mail-daemon")
BOUNCE_SUBJECT_HINTS = (
    "undelivered", "delivery status notification", "failure notice",
    "returned mail", "mail delivery failed", "address not found",
    "undeliverable", "delivery has failed", "non remis",
)
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")


def _decode_hdr(val: str) -> str:
    if not val:
        return ""
    parts = decode_header(val)
    out = []
    for text, enc in parts:
        if isinstance(text, bytes):
            out.append(text.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(text))
    return "".join(out)


def check_replies_and_bounces(
    workspace_id: int = 1,
    host: str = "",
    port: int = 993,
    username: str = "",
    password: str = "",
    max_messages: int = 80,
) -> Dict[str, Any]:
    if not host or not username or not password:
        ws_imap = db.get_workspace_imap(workspace_id)
        host = host or ws_imap.get("host", "")
        port = port or ws_imap.get("port", 993)
        username = username or ws_imap.get("username", "")
        password = password or ws_imap.get("password", "")

    if not host or not username or not password:
        raise ValueError("Configuration IMAP manquante. Configurez votre boîte IMAP dans Admin / Marque blanche ou Séquences.")

    with db.get_conn() as conn:
        active_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT e.id AS enrollment_id, e.sequence_id, c.id AS contact_id, LOWER(c.email) AS email
                FROM sequence_enrollments e
                JOIN contacts c ON c.id = e.contact_id
                WHERE e.state = 'active'
                """
            ).fetchall()
        ]

    active_by_email: Dict[str, List[Dict[str, Any]]] = {}
    for r in active_rows:
        active_by_email.setdefault(r["email"], []).append(r)

    if not active_by_email:
        return {"scanned": 0, "replies_stopped": 0, "bounces_stopped": 0, "details": []}

    imap = imaplib.IMAP4_SSL(host, int(port or 993), timeout=20)
    replies_stopped = 0
    bounces_stopped = 0
    scanned = 0
    details: List[Dict[str, str]] = []
    now = datetime.now().isoformat(timespec="seconds")

    try:
        imap.login(username, password)
        imap.select("INBOX", readonly=True)
        status, data = imap.search(None, "ALL")
        if status != "OK" or not data or not data[0]:
            return {"scanned": 0, "replies_stopped": 0, "bounces_stopped": 0, "details": []}

        msg_ids = data[0].split()[-max_messages:]
        for mid in reversed(msg_ids):
            scanned += 1
            st, msg_data = imap.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)] BODY.PEEK[TEXT]<0.2048>)")
            if st != "OK" or not msg_data:
                continue

            raw_bytes = b""
            for part in msg_data:
                if isinstance(part, tuple) and len(part) > 1 and isinstance(part[1], bytes):
                    raw_bytes += part[1] + b"\n"

            msg = email_lib.message_from_bytes(raw_bytes)
            from_hdr = _decode_hdr(msg.get("From", ""))
            subj_hdr = _decode_hdr(msg.get("Subject", ""))
            _, from_addr = parseaddr(from_hdr)
            from_addr = (from_addr or "").strip().lower()
            from_lower = from_hdr.lower()
            subj_lower = subj_hdr.lower()

            is_bounce = any(k in from_lower for k in BOUNCE_SENDERS) or any(k in subj_lower for k in BOUNCE_SUBJECT_HINTS)

            if is_bounce:
                body_text = raw_bytes.decode("utf-8", errors="ignore").lower()
                found_emails = set(EMAIL_RE.findall(body_text))
                for bounced_em in found_emails:
                    if bounced_em in active_by_email and bounced_em != username.lower():
                        targets = active_by_email.pop(bounced_em, [])
                        with db.get_conn() as conn:
                            for t in targets:
                                conn.execute(
                                    "UPDATE sequence_enrollments SET state = 'stopped_bounced', last_error = ? WHERE id = ?",
                                    (f"Bounce détecté: {subj_hdr[:120]}", t["enrollment_id"]),
                                )
                                conn.execute(
                                    "UPDATE contacts SET mx_status = 'invalid', updated_at = ? WHERE id = ?",
                                    (now, t["contact_id"]),
                                )
                                conn.execute(
                                    "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'email', ?, ?)",
                                    (t["contact_id"], f"⚠️ Bounce détecté ({subj_hdr[:80]}) — séquence arrêtée automatiquement.", now),
                                )
                                bounces_stopped += 1
                                details.append({"email": bounced_em, "type": "bounce", "subject": subj_hdr[:80]})
            elif from_addr and from_addr in active_by_email:
                targets = active_by_email.pop(from_addr, [])
                with db.get_conn() as conn:
                    for t in targets:
                        conn.execute(
                            "UPDATE sequence_enrollments SET state = 'stopped_replied', last_error = '' WHERE id = ?",
                            (t["enrollment_id"],),
                        )
                        conn.execute(
                            "UPDATE contacts SET status = CASE WHEN status IN ('new','contacted') THEN 'followup' ELSE status END, lead_score = MIN(100, COALESCE(lead_score, 0) + 15), last_contacted_at = ?, updated_at = ? WHERE id = ?",
                            (now, now, t["contact_id"]),
                        )
                        conn.execute(
                            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'email', ?, ?)",
                            (t["contact_id"], f"💬 Réponse email détectée ({subj_hdr[:80]}) — séquence arrêtée automatiquement.", now),
                        )
                        replies_stopped += 1
                        details.append({"email": from_addr, "type": "reply", "subject": subj_hdr[:80]})
    finally:
        try:
            imap.logout()
        except Exception:
            pass

    return {
        "scanned": scanned,
        "replies_stopped": replies_stopped,
        "bounces_stopped": bounces_stopped,
        "details": details,
    }


_seq_scheduler_started = False


def start_sequence_scheduler(interval_seconds: int = 45) -> None:
    global _seq_scheduler_started
    if _seq_scheduler_started:
        return
    _seq_scheduler_started = True

    def _active_ws_ids() -> List[int]:
        try:
            with db.get_conn() as conn:
                ids = [int(r["id"]) for r in conn.execute("SELECT id FROM workspaces ORDER BY id ASC").fetchall()]
        except Exception:
            ids = [1]
        active: List[int] = []
        try:
            import licensing
        except Exception:
            licensing = None
        for wid in ids or [1]:
            if wid > 1 and licensing is not None:
                try:
                    if not licensing.get_workspace_license_status(wid).get("valid"):
                        continue
                except Exception:
                    continue
            active.append(wid)
        return active or [1]

    def _loop() -> None:
        tick = 0
        while True:
            time.sleep(interval_seconds)
            tick += 1
            try:
                ws_ids = _active_ws_ids()
                # Every ~5 minutes, auto-check IMAP replies & bounces per active workspace
                if tick % 7 == 1:
                    for wid in ws_ids:
                        try:
                            ws_imap = db.get_workspace_imap(wid)
                            if ws_imap.get("host") and ws_imap.get("username") and ws_imap.get("password"):
                                check_replies_and_bounces(workspace_id=wid)
                        except Exception:
                            logger.exception("Erreur IMAP check WS#%s", wid)
                process_due_sequences(max_batch=8, apply_delay=True, base_url="")
                # Every ~2 minutes, check automated Morning/Evening Team Ops briefings
                if tick % 2 == 0:
                    import team_ops_hub
                    for wid in ws_ids:
                        try:
                            team_ops_hub.run_scheduled_team_ops_tick(wid)
                        except Exception:
                            logger.exception("Erreur Team Ops tick WS#%s", wid)
                # Every ~10 minutes, send automated J-1 / H-2 WhatsApp appointment reminders
                if tick % 14 == 3:
                    import booking_hub
                    booking_hub.process_due_appointment_reminders()
                # Every ~15 minutes, run Autopilot checks per active workspace
                if tick % 20 == 5:
                    import growth_pack
                    for wid in ws_ids:
                        try:
                            growth_pack.run_scheduled_autopilot_tick(wid)
                        except Exception:
                            logger.exception("Erreur Autopilot tick WS#%s", wid)
                # Every ~5 minutes, run Autonomy Pack #1 checks per active workspace
                if tick % 7 == 4:
                    import autonomy_hub
                    for wid in ws_ids:
                        try:
                            autonomy_hub.run_scheduled_autonomy_tick(wid)
                        except Exception:
                            logger.exception("Erreur Autonomy tick WS#%s", wid)
                # Every ~11 minutes, check Weekly CODIR Digest per active workspace
                if tick % 15 == 6:
                    import governance_hub
                    for wid in ws_ids:
                        try:
                            governance_hub.run_scheduled_governance_tick(wid)
                        except Exception:
                            logger.exception("Erreur Governance tick WS#%s", wid)
            except Exception:
                logger.exception("Erreur dans la boucle du scheduler de séquences")

    t = threading.Thread(target=_loop, daemon=True)
    t.start()
