import csv
import hashlib
import hmac
import html as html_lib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import string
import sys
import tempfile
import threading
import time
import unicodedata
from collections import defaultdict, deque
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import openpyxl
from flask import Flask, Response, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.utils import secure_filename

import ai_assistant
import attio_hub
import booking_hub
import campaigns
import catalog_hub
import cba_hub
import client_value_hub
import codir_hub
import commerce_suite_hub
import connectors
import db
import enrichment
import events_hub
import executive_brief
import future_lab
import gdrive_client
import goafrica_hub
import governance_hub
import growth_hub
import growth_pack
import licensing
import local_radar
import net_guard
import parsers
import payments_hub
import pilotage_hub
import academy_hub
import autonomy_hub
import premium_hub
import prospecting
import quotes_hub
import services
import social_hub
import team_ops_hub
import wa_broadcast
import wa_client
import workflows_engine

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IMPORTS_DIR = os.path.join(db.DATA_DIR, "imports_cache")
BACKUPS_DIR = os.path.join(db.DATA_DIR, "backups")
os.makedirs(IMPORTS_DIR, exist_ok=True)
os.makedirs(BACKUPS_DIR, exist_ok=True)

app = Flask(__name__, template_folder="templates", static_folder="static")
db.init_db()
if "unittest" not in sys.modules and not os.environ.get("PYTEST_CURRENT_TEST"):
    try:
        db.seed_entrepreneurs_jeunes_femmes_ws1()
    except Exception as _seed_err:
        logging.getLogger(__name__).warning("Entrepreneurs WS#1 seed skipped: %s", _seed_err)


def _get_setting(key: str, default: str = "") -> str:
    with db.get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def _set_setting(key: str, value: str) -> None:
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def _get_ws_setting(ws_id: int, key: str, default: str = "") -> str:
    w = max(1, int(ws_id or 1))
    return _get_setting(key if w == 1 else f"ws_{w}:{key}", default)


def _set_ws_setting(ws_id: int, key: str, value: str) -> None:
    w = max(1, int(ws_id or 1))
    _set_setting(key if w == 1 else f"ws_{w}:{key}", value)


def _resolve_ws_param(raw: str) -> Optional[int]:
    r = (raw or "").strip()
    if not r:
        return None
    if r.isdigit():
        return max(1, int(r))
    w = db.get_workspace_by_slug(r)
    return int(w["id"]) if w else None


def _active_ws_id() -> int:
    try:
        if session.get("workspace_id"):
            return max(1, int(session.get("workspace_id")))
        resolved = _resolve_ws_param(request.args.get("ws") or "")
        return resolved if resolved else 1
    except Exception:
        return 1


def _public_ws_id() -> int:
    try:
        raw = request.args.get("ws") or request.form.get("ws") or ""
        resolved = _resolve_ws_param(raw)
        if resolved:
            return resolved
    except Exception:
        pass
    return _active_ws_id()


def _record_in_workspace(table: str, rec_id: int, ws_id: int) -> bool:
    """Anti-IDOR ownership guard: verify a row belongs to ws_id."""
    allowed = {
        "contacts", "contact_tasks", "smart_segments", "sequences", "smtp_accounts",
        "student_payments", "appointments", "quotes", "vip_events", "catalog_items",
        "privilege_vouchers", "b2b_partners", "wa_agent_logs", "email_logs",
    }
    if table not in allowed:
        return False
    with db.get_conn() as conn:
        row = conn.execute(
            f"SELECT 1 FROM {table} WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(rec_id), max(1, int(ws_id or 1))),
        ).fetchone()
    return row is not None


def _can_view_protected_doc(doc_ws_id: int, expected_token: str) -> bool:
    provided = (request.args.get("t") or request.args.get("token") or "").strip()
    if expected_token and provided and hmac.compare_digest(provided, expected_token):
        return True
    if session.get("user_id") and (_is_super_admin() or _active_ws_id() == int(doc_ws_id or 1)):
        return True
    if _get_setting("auth_enabled", "0") != "1" and int(doc_ws_id or 1) == 1:
        return True
    return False


def _public_base_url(workspace_id: int = 1) -> str:
    ws = db.get_workspace(workspace_id)
    custom = (ws.get("public_base_url") or "").strip().rstrip("/")
    if custom.startswith(("http://", "https://")):
        return custom
    env_pub = (os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if env_pub.startswith(("http://", "https://")):
        return env_pub
    rail_dom = (os.environ.get("RAILWAY_PUBLIC_DOMAIN") or "").strip().rstrip("/")
    if rail_dom:
        return rail_dom if rail_dom.startswith(("http://", "https://")) else f"https://{rail_dom}"
    return request.host_url.rstrip("/")


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000).hex()
    return f"{salt}${dk}"


def _verify_password(password: str, stored: str) -> bool:
    if "$" not in stored:
        return False
    salt, expected = stored.split("$", 1)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000).hex()
    return hmac.compare_digest(dk, expected)


def _log_audit(action: str, detail: str = "", workspace_id: Optional[int] = None) -> None:
    user = session.get("username") or "local"
    now = datetime.now().isoformat(timespec="seconds")
    try:
        ws_id = int(workspace_id) if workspace_id is not None else _active_ws_id()
    except Exception:
        ws_id = 1
    try:
        with db.get_conn() as conn:
            conn.execute(
                "INSERT INTO audit_logs (username, action, detail, workspace_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (user, action, detail[:300], max(1, ws_id), now),
            )
    except Exception:
        pass


SAAS_MODE = os.environ.get("CONTACTSHUB_SAAS_MODE") == "1" or bool(os.environ.get("RAILWAY_ENVIRONMENT"))
if SAAS_MODE or os.environ.get("CONTACTSHUB_HTTPS") == "1":
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

app.secret_key = db.get_or_create_local_secret(
    "flask_secret_key",
    env_var="FLASK_SECRET_KEY",
    legacy_db_key="flask_secret_key",
)
db._get_master_key()  # Migrate master_enc_key out of contacts.db immediately on boot
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = SAAS_MODE or os.environ.get("CONTACTSHUB_HTTPS") == "1"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=12)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 Mo

# Bootstrap initial admin account from env vars in SaaS deployments
_boot_admin = os.environ.get("CONTACTSHUB_ADMIN_USER", "").strip().lower()
_boot_pass = os.environ.get("CONTACTSHUB_ADMIN_PASSWORD", "")
if _boot_admin and len(_boot_pass) >= 6:
    with db.get_conn() as _conn:
        if _conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0] == 0:
            _conn.execute(
                "INSERT OR IGNORE INTO users (username, display_name, role, password_hash, created_at) VALUES (?, ?, 'admin', ?, ?)",
                (_boot_admin, _boot_admin.title(), _hash_password(_boot_pass), datetime.now().isoformat(timespec="seconds")),
            )
    if SAAS_MODE and _get_setting("auth_enabled", "0") != "1":
        _set_setting("auth_enabled", "1")

if not SAAS_MODE:
    services.start_background_watcher(interval_seconds=60)
campaigns.start_sequence_scheduler(interval_seconds=45)

PUBLIC_PREFIXES = (
    "/healthz",
    "/landing",
    "/signup",
    "/api/signup",
    "/privacy",
    "/terms",
    "/license",
    "/uploads/",
    "/app/",
    "/c/",
    "/login",
    "/logout",
    "/static/",
    "/t/open/",
    "/unsubscribe/",
    "/api/webhooks/contacts",
    "/api/webhooks/payment",
    "/api/webhooks/gateway/",
    "/api/wa-bridge/webhook",
    "/webhooks/facebook",
    "/webhooks/tiktok",
    "/rdv",
    "/api/booking/slots",
    "/api/booking/ics/",
    "/receipt/",
    "/quote/",
    "/api/quotes/",
    "/mon-espace/",
    "/event/",
    "/api/events/",
    "/f/",
    "/l/",
    "/catalogue",
    "/boutique",
    "/bon/",
    "/api/catalog/order",
    "/api/catalog/validate-voucher",
    "/api/scorpion/claim",
    "/mon-equipe/",
    "/test-niveau",
    "/api/placement-test",
    "/certificat/",
    "/verifier/",
    "/cba/",
    "/api/cba/apply",
    "/api/cba/prospect",
    "/rapport-equipe/",
    "/presence/",
    "/api/checkout/init",
    "/espace-apprenant",
    "/espace-formateur/",
    "/pointage-equipe",
    "/rejoindre-msf",
    "/audit-entreprise",
    "/api/public/audit-entreprise",
    "/espace-entreprise/",
    "/bulletin/",
    "/avis",
    "/api/public/avis",
    "/offre-gestion-commerce",
    "/mini-app",
    "/plaquettes-commerce",
    "/recensement-commerce",
    "/api/public/commerce-census",
    "/payer",
    "/api/public/payment-declare",
)

CSRF_EXEMPT_PREFIXES = (
    "/api/signup",
    "/api/webhooks/contacts",
    "/api/webhooks/payment",
    "/api/webhooks/gateway/",
    "/api/wa-bridge/webhook",
    "/webhooks/facebook",
    "/webhooks/tiktok",
    "/unsubscribe/",
    "/f/",
    "/rdv",
    "/api/quotes/",
    "/api/events/",
    "/bon/",
    "/api/catalog/order",
    "/api/catalog/validate-voucher",
    "/api/scorpion/claim",
    "/test-niveau",
    "/api/placement-test",
    "/api/cba/apply",
    "/api/cba/prospect",
    "/rapport-equipe/",
    "/presence/",
    "/api/checkout/init",
    "/espace-apprenant",
    "/espace-formateur/",
    "/pointage-equipe",
    "/rejoindre-msf",
    "/audit-entreprise",
    "/api/public/audit-entreprise",
    "/avis",
    "/api/public/avis",
    "/offre-gestion-commerce",
    "/mini-app",
    "/recensement-commerce",
    "/api/public/commerce-census",
    "/payer",
    "/api/public/payment-declare",
)

ADMIN_ONLY_PREFIXES = (
    "/api/admin/",
    "/api/gdpr/",
    "/api/smtp",
    "/api/ai/config",
    "/api/social/config",
    "/api/local/",
    "/api/watchers",
)

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: Dict[str, List[float]] = defaultdict(list)


def _check_rate_limit(bucket: str, max_hits: int, window_sec: int) -> bool:
    """Return True if request is allowed, False if rate-limited."""
    ip = (request.remote_addr or "local").strip()
    key = f"{bucket}:{ip}"
    now = time.monotonic()
    cutoff = now - window_sec
    with _RATE_LOCK:
        hits = [t for t in _RATE_BUCKETS[key] if t > cutoff]
        if len(hits) >= max_hits:
            _RATE_BUCKETS[key] = hits
            return False
        hits.append(now)
        _RATE_BUCKETS[key] = hits
        return True


def _get_csrf_token() -> str:
    tok = session.get("csrf_token")
    if not tok:
        tok = secrets.token_hex(24)
        session["csrf_token"] = tok
    return tok


@app.context_processor
def _inject_csrf_token():
    try:
        ctx_ws = db.get_workspace(_public_ws_id())
    except Exception:
        ctx_ws = {"id": 1, "name": "ContactsHub", "slug": "", "logo_url": ""}
    return {
        "csrf_token": _get_csrf_token,
        "get_payment_qr": db.get_workspace_payment_qr,
        "workspace": ctx_ws,
    }


def _current_workspace_id() -> int:
    try:
        return max(1, int(session.get("workspace_id") or 1))
    except (TypeError, ValueError):
        return 1


def _is_super_admin() -> bool:
    """True only for the platform owner (workspace #1 admin), never for paying client admins."""
    if _get_setting("auth_enabled", "0") != "1":
        return _active_ws_id() == 1
    if session.get("role") != "admin":
        return False
    try:
        home_ws = int(session.get("home_workspace_id") or session.get("workspace_id") or 1)
    except (TypeError, ValueError):
        return False
    return home_ws == 1


def _require_super_admin():
    if _is_super_admin():
        return None
    return jsonify({"error": "Accès réservé au Super-Administrateur propriétaire de la plateforme."}), 403


@app.before_request
def _enforce_security_and_auth():
    path = request.path or ""

    # 0. Disable host filesystem routes in Cloud/SaaS mode
    if SAAS_MODE and path.startswith(("/api/local/", "/api/watchers", "/api/preview/local")):
        return jsonify({"error": "Explorateur disque local désactivé en mode SaaS Cloud."}), 403

    # 0b. Optional SaaS license enforcement for paid client instances (CONTACTSHUB_REQUIRE_LICENSE=1)
    if licensing.is_license_required() and not any(path.startswith(p) for p in PUBLIC_PREFIXES):
        lic = licensing.get_current_license_status()
        if not lic.get("valid"):
            if path.startswith("/api/"):
                return jsonify({"error": lic.get("error") or "Licence expirée ou manquante.", "license_required": True}), 402
            return redirect(url_for("license_page"))

    # 1. CSRF protection on state-changing requests (exempt signed webhooks & public forms)
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        if not any(path.startswith(p) for p in CSRF_EXEMPT_PREFIXES):
            expected_csrf = session.get("csrf_token") or ""
            provided_csrf = (
                request.headers.get("X-CSRF-Token")
                or request.form.get("csrf_token")
                or ""
            )
            if not expected_csrf or not provided_csrf or not hmac.compare_digest(provided_csrf, expected_csrf):
                if path.startswith("/api/"):
                    return jsonify({"error": "Jeton CSRF invalide ou expiré. Rechargez la page."}), 403
                return Response("Jeton CSRF invalide ou expiré. Rechargez la page.", status=403)

    # 2. Optional authentication & RBAC
    if _get_setting("auth_enabled", "0") != "1":
        return None
    if any(path.startswith(p) for p in PUBLIC_PREFIXES):
        return None
    if not session.get("user_id"):
        if path.startswith("/api/"):
            return jsonify({"error": "Authentification requise."}), 401
        return redirect(url_for("login_page"))

    # 2b. Per-workspace SaaS subscription enforcement (clients created with a license key)
    if not path.startswith("/api/admin/license") and path != "/logout":
        ws_lic = licensing.get_workspace_license_status(_active_ws_id())
        if ws_lic.get("required") and not ws_lic.get("valid"):
            if path.startswith("/api/"):
                return jsonify({
                    "error": ws_lic.get("error") or "Abonnement expiré ou licence révoquée.",
                    "license_required": True,
                    "revoked": bool(ws_lic.get("revoked")),
                    "expired": bool(ws_lic.get("expired")),
                }), 402
            return redirect(url_for("license_page"))

    is_admin_route = (
        any(path.startswith(p) for p in ADMIN_ONLY_PREFIXES)
        and path not in ("/api/admin/status", "/api/admin/me/password")
    ) or path in ("/api/webhooks/info", "/api/webhooks/regenerate", "/api/backup/download", "/api/backup/gdrive")
    if is_admin_route and session.get("role") != "admin":
        return jsonify({"error": "Accès réservé aux administrateurs."}), 403
    if session.get("role") == "viewer" and request.method in ("POST", "PUT", "DELETE"):
        if not path.startswith("/api/search/natural"):
            return jsonify({"error": "Rôle Lecture seule : modification non autorisée."}), 403
    return None


@app.after_request
def _add_security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if (request.path or "").startswith("/t/open/"):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.errorhandler(413)
def _handle_413(_exc):
    if (request.path or "").startswith("/api/"):
        return jsonify({"error": "Fichier trop volumineux (limite maximale : 16 Mo)."}), 413
    return Response("Fichier trop volumineux (16 Mo max).", status=413)


@app.errorhandler(404)
def _handle_404(_exc):
    if (request.path or "").startswith("/api/"):
        return jsonify({"error": "Endpoint introuvable."}), 404
    return Response("Page introuvable.", status=404)


_RECENT_500_ERRORS = deque(maxlen=20)
_RECENT_500_LOCK = threading.Lock()


@app.errorhandler(500)
def _handle_500(exc):
    orig = getattr(exc, "original_exception", None) or exc
    err_type = type(orig).__name__
    err_msg = str(orig).replace("\n", " ").strip()[:300]
    try:
        app.logger.exception("Unhandled 500 on %s %s: %s", request.method, request.path, orig)
    except Exception:
        pass
    with _RECENT_500_LOCK:
        _RECENT_500_ERRORS.append(
            {
                "ts": datetime.now().isoformat(timespec="seconds"),
                "method": request.method or "",
                "path": (request.path or "")[:120],
                "error_type": err_type,
                "error": err_msg[:220],
            }
        )
    if (request.path or "").startswith("/api/"):
        lowered = err_msg.lower()
        if isinstance(orig, sqlite3.Error) or any(k in lowered for k in ("sqlite", "database", "readonly", "locked", "disk")):
            return jsonify({"error": f"Erreur interne du serveur. (SQLite {err_type}: {err_msg[:140]})"}), 500
        return jsonify({"error": "Erreur interne du serveur."}), 500
    return Response("Erreur interne du serveur.", status=500)


@app.route("/healthz", methods=["GET"])
def healthz():
    payload: Dict[str, Any] = {"status": "ok", "mode": "saas" if SAAS_MODE else "local"}
    if (request.args.get("diag") or "").strip() == "1":
        diag = db.check_db_write_health()
        with _RECENT_500_LOCK:
            last_500 = list(_RECENT_500_ERRORS)[-5:]
        payload.update(diag)
        payload["last_500"] = last_500
    return jsonify(payload)


@app.route("/landing", methods=["GET"])
def public_landing_page():
    ws = db.get_workspace(1)
    return render_template("landing.html", workspace=ws)


@app.route("/license", methods=["GET", "POST"])
def license_page():
    ws_id = _active_ws_id()
    ws = db.get_workspace(ws_id)
    error = None
    success = False
    if request.method == "POST":
        key = (request.form.get("license_key") or "").strip()
        res = licensing.save_license_key(key, workspace_id=ws_id if ws_id > 1 else None)
        if res.get("ok"):
            success = True
            _log_audit("license_activate", f"Licence activée WS#{ws_id} ({res['status'].get('client', '')})")
        else:
            error = res.get("error") or "Clé invalide."
    status = licensing.get_workspace_license_status(ws_id)
    return render_template("license.html", status=status, workspace=ws, error=error, success=success)


@app.route("/api/admin/license", methods=["GET"])
def api_admin_license_status():
    return jsonify(licensing.get_workspace_license_status(_active_ws_id()))


@app.route("/api/admin/license/history", methods=["GET"])
def api_admin_license_history():
    guard = _require_super_admin()
    if guard:
        return guard
    return jsonify({
        "items": licensing.list_issued_licenses(),
        "stats": licensing.get_reseller_stats(),
    })


@app.route("/api/admin/license/generate", methods=["POST"])
def api_admin_license_generate():
    guard = _require_super_admin()
    if guard:
        return guard
    data = request.get_json(silent=True) or {}
    try:
        max_c = int(data["max_contacts"]) if data.get("max_contacts") not in (None, "") else None
        price_val = int(data["price_fcfa"]) if data.get("price_fcfa") not in (None, "") else None
        res = licensing.generate_license_key(
            client_name=data.get("client_name") or "Nouveau Client",
            plan=data.get("plan") or "pro",
            days=int(data.get("days") or 30),
            expires_on=data.get("expires_on") or None,
            max_contacts=max_c,
            price_fcfa=price_val,
            client_phone=data.get("client_phone") or "",
            client_email=data.get("client_email") or "",
            notes=data.get("notes") or "",
        )
        base = _public_base_url(_active_ws_id())
        res["signup_url"] = f"{base}/signup?key={res['license_key']}"
        _log_audit("license_generate", f"Clé générée pour {res['payload']['client']} ({res['payload']['plan']}, exp {res['payload']['exp']})")
        return jsonify(res)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/admin/license/<int:lic_id>/revoke", methods=["POST"])
def api_admin_license_revoke(lic_id: int):
    guard = _require_super_admin()
    if guard:
        return guard
    res = licensing.revoke_license(lic_id)
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("license_revoke", f"Licence #{lic_id} révoquée ({res['item'].get('client_name', '')})")
    return jsonify(res)


@app.route("/api/admin/license/<int:lic_id>/reactivate", methods=["POST"])
def api_admin_license_reactivate(lic_id: int):
    guard = _require_super_admin()
    if guard:
        return guard
    res = licensing.reactivate_license(lic_id)
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("license_reactivate", f"Licence #{lic_id} réactivée ({res['item'].get('client_name', '')})")
    return jsonify(res)


@app.route("/api/admin/license/<int:lic_id>/renew", methods=["POST"])
def api_admin_license_renew(lic_id: int):
    guard = _require_super_admin()
    if guard:
        return guard
    data = request.get_json(silent=True) or {}
    days = int(data.get("days") or 30)
    price_val = int(data["price_fcfa"]) if data.get("price_fcfa") not in (None, "") else None
    res = licensing.renew_license(lic_id, days=days, price_fcfa=price_val)
    if not res.get("ok"):
        return jsonify(res), 404
    base = _public_base_url(_active_ws_id())
    res["signup_url"] = f"{base}/signup?key={res['license_key']}"
    _log_audit("license_renew", f"Licence #{lic_id} renouvelée +{days}j pour {res['payload']['client']}")
    return jsonify(res)


@app.route("/api/admin/license/<int:lic_id>/deliver-whatsapp", methods=["POST"])
def api_admin_license_deliver_whatsapp(lic_id: int):
    guard = _require_super_admin()
    if guard:
        return guard
    data = request.get_json(silent=True) or {}
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM issued_licenses WHERE id = ?", (int(lic_id),)).fetchone()
    if not row:
        return jsonify({"ok": False, "error": "Licence introuvable."}), 404
    rec = dict(row)
    phone = (data.get("phone") or rec.get("client_phone") or "").strip()
    digits = wa_client.normalize_digits(phone)
    if not digits:
        return jsonify({"ok": False, "error": "Numéro WhatsApp du client requis."}), 400
    if phone != (rec.get("client_phone") or ""):
        with db.get_conn() as conn:
            conn.execute("UPDATE issued_licenses SET client_phone = ? WHERE id = ?", (phone[:60], int(lic_id)))

    base = _public_base_url(_active_ws_id())
    license_key = (rec.get("license_key") or "").strip()
    is_bound = bool(rec.get("bound_workspace_id"))
    action_url = f"{base}/license" if is_bound else f"{base}/signup?key={license_key}"
    action_label = "Renouveler / gérer votre espace" if is_bound else "Activer votre espace privé en 1 clic"
    login_url = ""
    if is_bound:
        bound_ws = db.get_workspace(int(rec["bound_workspace_id"]))
        bound_slug = (bound_ws.get("slug") or "").strip()
        if bound_slug:
            login_url = f"{base}/app/{bound_slug}/login"
    exp_str = rec.get("exp_date") or ""
    plan_lbl = str(rec.get("plan") or "pro").upper()
    client_name = rec.get("client_name") or "Client"
    login_block = f"\n\n🔐 *Lien de connexion privé de votre entreprise :*\n{login_url}" if login_url else ""
    wa_text = (
        f"Bonjour {client_name} 👋\n\n"
        f"Voici votre *clé d'activation ContactsHub SaaS* (MSF GROUP) :\n"
        f"• Plan : *{plan_lbl}*\n"
        f"• Expiration : *{exp_str}*\n\n"
        f"🔑 Clé : `{license_key}`\n\n"
        f"🚀 *{action_label} :*\n{action_url}{login_block}\n\n"
        f"Conservez bien ce message (1 clé = 1 espace entreprise isolé)."
    )
    wa_res = wa_client.send_message(phone=phone, text=wa_text, timeout=15.0, workspace_id=1)
    if not wa_res.get("ok"):
        from urllib.parse import quote as _url_quote
        fallback_url = f"https://wa.me/{digits}?text={_url_quote(wa_text)}"
        return jsonify({
            "ok": False,
            "error": wa_res.get("error") or "WhatsApp interne non connecté. Scannez le QR dans Conversion → WhatsApp Interne.",
            "wa_fallback_url": fallback_url,
            "signup_url": action_url,
            "login_url": login_url,
        }), 400
    _log_audit("license_deliver_wa", f"Licence #{lic_id} livrée via WhatsApp interne à {phone} ({client_name})")
    return jsonify({"ok": True, "phone": phone, "signup_url": action_url, "login_url": login_url, "wa": wa_res})


@app.route("/api/admin/license/activate", methods=["POST"])
def api_admin_license_activate():
    data = request.get_json(silent=True) or {}
    ws_id = _active_ws_id()
    res = licensing.save_license_key(data.get("license_key") or "", workspace_id=ws_id if ws_id > 1 else None)
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    _log_audit("license_activate", f"Licence activée WS#{ws_id} ({res['status'].get('client', '')})")
    return jsonify(res)


def _render_and_process_workspace_login(ws: dict, login_action: str, is_owner_portal: bool):
    ws_id = int(ws["id"])
    base = _public_base_url(ws_id)
    is_client_portal = ws_id > 1
    if request.method == "POST":
        rl_key = "login" if is_owner_portal else f"login_ws_{ws_id}"
        if not _check_rate_limit(rl_key, max_hits=10, window_sec=300):
            return (
                render_template(
                    "login.html",
                    workspace=ws,
                    base_url=base,
                    login_action=login_action,
                    is_client_portal=is_client_portal,
                    not_found=False,
                    error="Trop de tentatives de connexion. Réessayez dans 5 minutes.",
                ),
                429,
            )
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""
        with db.get_conn() as conn:
            u = conn.execute(
                "SELECT * FROM users WHERE COALESCE(workspace_id, 1) = ? AND LOWER(username) = ?",
                (ws_id, username),
            ).fetchone()
            other_client_match = None
            if not u and is_owner_portal and username:
                other_client_match = conn.execute(
                    "SELECT 1 FROM users WHERE COALESCE(workspace_id, 1) > 1 AND LOWER(username) = ? LIMIT 1",
                    (username,),
                ).fetchone()
        if u and _verify_password(password, u["password_hash"]):
            session.clear()
            session.permanent = True
            session["user_id"] = u["id"]
            session["username"] = u["username"]
            session["display_name"] = u["display_name"] or u["username"]
            session["role"] = u["role"]
            session["workspace_id"] = ws_id
            session["home_workspace_id"] = ws_id
            session["workspace_slug"] = ws.get("slug") or ""
            _log_audit("login", f"Connexion de {u['username']} ({u['role']}, WS#{ws_id})")
            return redirect("/")
        if is_owner_portal and other_client_match:
            err_msg = "Accès refusé sur le portail principal. Utilisez le lien privé de votre entreprise (/app/votre-entreprise/login)."
        elif is_owner_portal:
            err_msg = "Identifiant ou mot de passe incorrect."
        else:
            err_msg = "Identifiant ou mot de passe incorrect pour cet espace entreprise."
        return render_template(
            "login.html",
            workspace=ws,
            base_url=base,
            login_action=login_action,
            is_client_portal=is_client_portal,
            not_found=False,
            error=err_msg,
        )
    return render_template(
        "login.html",
        workspace=ws,
        base_url=base,
        login_action=login_action,
        is_client_portal=is_client_portal,
        not_found=False,
        error=None,
    )


@app.route("/login", methods=["GET", "POST"])
def login_page():
    ws = db.get_workspace(1)
    return _render_and_process_workspace_login(ws, "/login", is_owner_portal=True)


@app.route("/app/<slug>", methods=["GET"])
def workspace_slug_entry(slug: str):
    ws = db.get_workspace_by_slug(slug)
    if not ws:
        return (
            render_template(
                "login.html",
                workspace=None,
                base_url=_public_base_url(1),
                login_action="/login",
                is_client_portal=True,
                not_found=True,
                error=None,
            ),
            404,
        )
    if session.get("user_id") and int(session.get("home_workspace_id") or session.get("workspace_id") or 0) == int(ws["id"]):
        return redirect("/")
    return redirect(f"/app/{ws['slug']}/login")


@app.route("/app/<slug>/login", methods=["GET", "POST"])
def workspace_slug_login_page(slug: str):
    ws = db.get_workspace_by_slug(slug)
    if not ws:
        return (
            render_template(
                "login.html",
                workspace=None,
                base_url=_public_base_url(1),
                login_action="/login",
                is_client_portal=True,
                not_found=True,
                error=None,
            ),
            404,
        )
    return _render_and_process_workspace_login(
        ws,
        f"/app/{ws['slug']}/login",
        is_owner_portal=(int(ws["id"]) == 1),
    )


_PUBLIC_CLIENT_SUBPATHS = {
    "catalogue",
    "boutique",
    "rdv",
    "payer",
    "avis",
    "test-niveau",
    "cba/rejoindre",
    "cba/prospect",
    "espace-apprenant",
    "pointage-equipe",
    "audit-entreprise",
}


@app.route("/c/<slug>/<path:subpath>", methods=["GET"])
def public_client_shortcut(slug: str, subpath: str):
    clean_sub = (subpath or "").strip("/")
    ws = db.get_workspace_by_slug(slug)
    if not ws or clean_sub not in _PUBLIC_CLIENT_SUBPATHS:
        return (
            render_template(
                "login.html",
                workspace=None,
                base_url=_public_base_url(1),
                login_action="/login",
                is_client_portal=True,
                not_found=True,
                error=None,
            ),
            404,
        )
    from urllib.parse import urlencode as _urlencode
    params = request.args.to_dict(flat=True)
    params["ws"] = ws["slug"]
    return redirect(f"/{clean_sub}?{_urlencode(params)}")


@app.route("/logout", methods=["GET", "POST"])
def logout_page():
    try:
        home_ws_id = int(session.get("home_workspace_id") or session.get("workspace_id") or 1)
    except (TypeError, ValueError):
        home_ws_id = 1
    ws_slug = (session.get("workspace_slug") or "").strip()
    if home_ws_id > 1 and not ws_slug:
        ws_slug = (db.get_workspace(home_ws_id).get("slug") or "").strip()
    _log_audit("logout", f"Déconnexion de {session.get('username', 'local')}")
    session.clear()
    if home_ws_id > 1 and ws_slug:
        return redirect(f"/app/{ws_slug}/login")
    return redirect("/login")


@app.route("/uploads/<path:filename>", methods=["GET"])
def public_uploaded_asset(filename: str):
    uploads_dir = os.path.abspath(os.path.join(db.DATA_DIR, "uploads"))
    safe_name = os.path.basename(filename)
    full_path = os.path.abspath(os.path.join(uploads_dir, safe_name))
    if not os.path.isfile(full_path) or os.path.commonpath([uploads_dir, full_path]) != uploads_dir:
        return "Fichier introuvable.", 404
    return send_file(full_path)


@app.route("/api/admin/workspace/logo", methods=["POST"])
def api_upload_workspace_logo():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "Image logo requise (PNG, JPG ou WEBP)."}), 400
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".svg"):
        return jsonify({"error": "Format non supporté. Utilisez PNG, JPG ou WEBP."}), 400
    raw = f.read()
    if len(raw) > 3 * 1024 * 1024:
        return jsonify({"error": "Logo trop volumineux (max 3 Mo)."}), 413
    ws_id = _current_workspace_id()
    uploads_dir = os.path.join(db.DATA_DIR, "uploads")
    os.makedirs(uploads_dir, exist_ok=True)
    fname = f"logo_ws_{ws_id}{ext}"
    with open(os.path.join(uploads_dir, fname), "wb") as out:
        out.write(raw)
    logo_url = f"/uploads/{fname}?v={int(time.time())}"
    db.update_workspace(ws_id, {"logo_url": logo_url})
    return jsonify({"ok": True, "logo_url": logo_url})


@app.route("/api/executive/brief", methods=["GET"])
def api_executive_brief():
    return jsonify(executive_brief.generate_executive_brief(workspace_id=_current_workspace_id()))


@app.route("/api/executive/target", methods=["POST"])
def api_executive_target():
    data = request.get_json(silent=True) or {}
    val = executive_brief.set_monthly_target(float(data.get("monthly_target") or 0), workspace_id=_current_workspace_id())
    return jsonify({"ok": True, "monthly_target": val})


@app.route("/executive-report", methods=["GET"])
def view_executive_report():
    brief = executive_brief.generate_executive_brief(workspace_id=_current_workspace_id())
    return render_template("executive_report.html", **brief)


@app.route("/api/wa/autopilot", methods=["GET", "POST"])
def api_wa_autopilot():
    ws_id = _active_ws_id()
    if request.method == "POST":
        if _get_setting("auth_enabled", "0") == "1" and session.get("role") != "admin":
            return jsonify({"error": "Seul un administrateur peut modifier l'Autopilote WhatsApp IA."}), 403
        data = request.get_json(silent=True) or {}
        cfg = wa_client.save_autopilot_config(
            enabled=bool(data.get("enabled")),
            escalation_keywords=data.get("escalation_keywords") or "",
            workspace_id=ws_id,
        )
        _log_audit("wa_autopilot", f"Autopilote WA IA WS#{ws_id} : {'activé' if cfg['enabled'] else 'désactivé'}")
        return jsonify(cfg)
    return jsonify(wa_client.get_autopilot_config(workspace_id=ws_id))


@app.route("/api/workflows", methods=["GET", "POST"])
def api_workflows():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        res = workflows_engine.create_rule(data, workspace_id=ws_id)
        if not res.get("ok"):
            return jsonify({"error": res.get("error")}), 400
        return jsonify(res), 201
    return jsonify({"items": workflows_engine.list_rules(workspace_id=ws_id)})


@app.route("/api/workflows/<int:rid>/toggle", methods=["POST"])
def api_workflows_toggle(rid: int):
    data = request.get_json(silent=True) or {}
    return jsonify(workflows_engine.toggle_rule(rid, bool(data.get("enabled")), workspace_id=_active_ws_id()))


@app.route("/api/workflows/<int:rid>", methods=["DELETE"])
def api_workflows_delete(rid: int):
    return jsonify(workflows_engine.delete_rule(rid, workspace_id=_active_ws_id()))


@app.route("/api/workflows/<int:rid>/run", methods=["POST"])
def api_workflows_run(rid: int):
    data = request.get_json(silent=True) or {}
    dry_run = bool(data.get("dry_run"))
    res = workflows_engine.run_rule_now(rid, workspace_id=_current_workspace_id(), dry_run=dry_run)
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 404
    return jsonify(res)


# ---------------- ATTIO x MSF: VIEWS, STRENGTH, BRIEF & MULTI-OBJECT SEARCH ----------------


@app.route("/api/attio/views", methods=["GET", "POST"])
def api_attio_views():
    ws_id = _current_workspace_id()
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        res = attio_hub.create_saved_view(ws_id, data, created_by=session.get("username") or "admin")
        if not res.get("ok"):
            return jsonify({"error": res.get("error")}), 400
        return jsonify(res), 201
    return jsonify({"ok": True, "items": attio_hub.list_saved_views(workspace_id=ws_id)})


@app.route("/api/attio/views/<int:vid>", methods=["DELETE"])
def api_attio_delete_view(vid: int):
    res = attio_hub.delete_saved_view(_current_workspace_id(), vid)
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


@app.route("/api/attio/contacts/<int:cid>/quick", methods=["PATCH", "POST"])
def api_attio_quick_update(cid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = attio_hub.quick_update_contact(cid, data, workspace_id=_current_workspace_id())
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 404
    return jsonify(res)


@app.route("/api/attio/contacts/<int:cid>/brief", methods=["GET"])
def api_attio_contact_brief(cid: int):
    res = attio_hub.generate_ai_contact_brief(cid, workspace_id=_current_workspace_id())
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 404
    return jsonify(res)


@app.route("/api/attio/search", methods=["GET"])
def api_attio_universal_search():
    q = (request.args.get("q") or "").strip()
    return jsonify(attio_hub.universal_search(q, workspace_id=_current_workspace_id()))


@app.route("/")
def index():
    return render_template("index.html", saas_mode=SAAS_MODE)


# ---------------- STATS & CONTACTS ----------------


@app.route("/api/stats", methods=["GET"])
def api_stats():
    ws_id = _current_workspace_id()
    stats = db.get_stats(workspace_id=ws_id)
    ws = db.get_workspace(ws_id)
    stats["workspace"] = ws
    return jsonify(stats)


@app.route("/api/dashboard/executive", methods=["GET"])
def api_dashboard_executive():
    ws_id = _current_workspace_id()
    ws = db.get_workspace(ws_id)
    stats = db.get_stats(workspace_id=ws_id)
    today = datetime.now().strftime("%Y-%m-%d")
    since_7d = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")

    with db.get_conn() as conn:
        # Revenue & Payments
        pay_data = payments_hub.list_payments(workspace_id=ws_id)
        pay_sum = pay_data.get("summary") or {}
        recent_payments = (pay_data.get("items") or [])[:5]

        # Pipeline value & hot leads & clients
        row_crm = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status = 'client' THEN 1 ELSE 0 END) AS clients,
                SUM(CASE WHEN lead_score >= 70 AND status != 'client' THEN 1 ELSE 0 END) AS hot_leads,
                SUM(CASE WHEN status NOT IN ('client', 'unsubscribed') THEN COALESCE(deal_value, 0) ELSE 0 END) AS pipeline_value
            FROM contacts
            WHERE COALESCE(workspace_id, 1) = ?
            """,
            (ws_id,),
        ).fetchone()

        total_c = int(row_crm["total"] or 0)
        clients_c = int(row_crm["clients"] or 0)
        hot_c = int(row_crm["hot_leads"] or 0)
        pipeline_val = float(row_crm["pipeline_value"] or 0)
        conv_rate = round((clients_c / total_c * 100), 1) if total_c > 0 else 0.0

        # Activity last 7 days
        wa_7d = conn.execute("SELECT COUNT(*) FROM whatsapp_messages WHERE sent_at >= ?", (since_7d,)).fetchone()[0]
        calls_7d = conn.execute("SELECT COUNT(*) FROM contact_activities WHERE kind = 'call' AND created_at >= ?", (since_7d,)).fetchone()[0]
        emails_7d = conn.execute("SELECT COUNT(*) FROM email_logs WHERE sent_at >= ?", (since_7d,)).fetchone()[0]

        # Upcoming appointments
        upcoming_appts = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM appointments
                WHERE status = 'confirmed' AND appointment_date >= ?
                ORDER BY appointment_date ASC, appointment_time ASC
                LIMIT 6
                """,
                (today,),
            ).fetchall()
        ]
        total_appts = conn.execute("SELECT COUNT(*) FROM appointments WHERE status != 'cancelled'").fetchone()[0]

        # Pending CRM tasks
        pending_tasks = [
            dict(r)
            for r in conn.execute(
                """
                SELECT t.*, c.full_name, c.email, c.phone
                FROM contact_tasks t
                LEFT JOIN contacts c ON c.id = t.contact_id
                WHERE t.done = 0
                ORDER BY t.due_date ASC
                LIMIT 6
                """
            ).fetchall()
        ]

        # Top 5 hot leads to close now
        top_hot = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, full_name, email, phone, company, lead_score, status, deal_value, source_type
                FROM contacts
                WHERE COALESCE(workspace_id, 1) = ? AND status NOT IN ('client', 'unsubscribed')
                ORDER BY lead_score DESC, deal_value DESC, updated_at DESC
                LIMIT 6
                """,
                (ws_id,),
            ).fetchall()
        ]

        # Acquisition by all channels
        src_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(source_type, ''), 'manual') AS src, COUNT(*) AS cnt
            FROM contacts
            WHERE COALESCE(workspace_id, 1) = ?
            GROUP BY src
            ORDER BY cnt DESC
            """,
            (ws_id,),
        ).fetchall()
        by_channel = {r["src"]: r["cnt"] for r in src_rows}

        # 6-month revenue trend + month-over-month comparison
        now_dt = datetime.now()
        months_6 = []
        y, m = now_dt.year, now_dt.month
        for _ in range(6):
            months_6.append(f"{y:04d}-{m:02d}")
            m -= 1
            if m == 0:
                m = 12
                y -= 1
        months_6.reverse()
        trend_rows = conn.execute(
            """
            SELECT SUBSTR(paid_at, 1, 7) AS ym, COALESCE(SUM(amount_paid), 0) AS total
            FROM student_payments
            WHERE COALESCE(workspace_id, 1) = ? AND paid_at != ''
            GROUP BY ym
            """,
            (ws_id,),
        ).fetchall()
        trend_map = {r["ym"]: float(r["total"] or 0) for r in trend_rows}
        revenue_trend_6m = [{"month": ym, "total": trend_map.get(ym, 0.0)} for ym in months_6]
        cur_m_rev = revenue_trend_6m[-1]["total"]
        prev_m_rev = revenue_trend_6m[-2]["total"]
        mom_growth_pct = round(((cur_m_rev - prev_m_rev) / prev_m_rev) * 100.0, 1) if prev_m_rev > 0 else None

    by_st = stats.get("by_status") or {}
    funnel = [
        {"label": "Nouveaux prospects", "count": by_st.get("new", 0), "color": "#64748b"},
        {"label": "Contactés", "count": by_st.get("contacted", 0), "color": "#3b82f6"},
        {"label": "Réponses & À relancer", "count": by_st.get("replied", 0) + by_st.get("followup", 0), "color": "#f59e0b"},
        {"label": "RDV / Tests réservés", "count": total_appts, "color": "#8b5cf6"},
        {"label": "Clients / Inscrits", "count": clients_c, "color": "#16a34a"},
    ]

    return jsonify({
        "workspace": ws,
        "stats": stats,
        "kpis": {
            "total_collected": pay_sum.get("total_collected", 0),
            "total_remaining": pay_sum.get("total_remaining", 0),
            "payments_count": pay_sum.get("count", 0),
            "by_payment_method": pay_sum.get("by_method") or {},
            "pipeline_value": pipeline_val,
            "conversion_rate": conv_rate,
            "total_contacts": total_c,
            "hot_leads": hot_c,
            "clients_count": clients_c,
            "upcoming_appts_count": len(upcoming_appts),
            "wa_messages_7d": wa_7d,
            "calls_7d": calls_7d,
            "emails_7d": emails_7d,
            "mom_growth_pct": mom_growth_pct,
        },
        "revenue_trend_6m": revenue_trend_6m,
        "funnel": funnel,
        "by_channel": by_channel,
        "top_hot_leads": top_hot,
        "upcoming_appointments": upcoming_appts,
        "pending_tasks": pending_tasks,
        "recent_payments": recent_payments,
    })


@app.route("/api/contacts", methods=["GET"])
def api_list_contacts():
    page = max(1, int(request.args.get("page", 1)))
    per_page = min(200, max(10, int(request.args.get("per_page", 50))))
    sort_by = request.args.get("sort_by", "updated_desc")
    ws_id = _current_workspace_id()
    strength = (request.args.get("strength") or "").strip().lower()

    if strength in ("very_strong", "strong", "cooling", "weak"):
        items, total = attio_hub.list_contacts_by_strength(
            strength,
            _filter_args(),
            workspace_id=ws_id,
            sort_by=sort_by,
            page=page,
            per_page=per_page,
        )
    else:
        items, total = db.query_contacts(
            **_filter_args(),
            workspace_id=ws_id,
            sort_by=sort_by,
            page=page,
            per_page=per_page,
        )
        attio_hub.enrich_contacts_with_strength(items, workspace_id=ws_id)

    return jsonify(
        {
            "items": items,
            "total": total,
            "page": page,
            "per_page": per_page,
            "pages": max(1, (total + per_page - 1) // per_page),
        }
    )


@app.route("/api/contacts", methods=["POST"])
def api_add_contact():
    data = dict(request.get_json(force=True, silent=True) or {})
    phone = db.sanitize_phone(data.get("phone") or "")
    email = db.repair_glued_email((data.get("email") or "").strip().lower())
    if not email and phone:
        canon_digits = re.sub(r"\D+", "", phone)
        if canon_digits:
            email = f"wa.{canon_digits}@whatsapp.local"
    if not email or "@" not in email:
        return jsonify({"error": "Adresse email ou numéro WhatsApp valide requis."}), 400
    data["email"] = email
    if phone:
        data["phone"] = phone

    ws_id = _current_workspace_id()
    ok_quota, quota_err = licensing.check_contact_quota(ws_id, additional=1)
    if not ok_quota:
        return jsonify({"error": quota_err, "quota_exceeded": True}), 402
    if phone and not data.get("force"):
        dup = db.find_contact_by_phone(phone, workspace_id=ws_id)
        if dup and (dup.get("email") or "").lower() != email:
            return jsonify({
                "error": f"Doublon téléphone détecté : {phone} appartient déjà à {dup.get('full_name') or dup.get('email')} ({dup.get('email')}).",
                "duplicate_contact": dup,
            }), 409

    src_type = "whatsapp" if db.is_whatsapp_synthetic_email(email) else "manual"
    res = db.upsert_contacts(
        records=[data],
        source_type=src_type,
        source_name="Ajout manuel",
        extra_tag="WhatsApp" if src_type == "whatsapp" else "",
        workspace_id=ws_id,
    )
    return jsonify(res), 201


@app.route("/api/contacts/<int:contact_id>", methods=["PUT"])
def api_update_contact(contact_id: int):
    data = request.get_json(force=True, silent=True) or {}
    phone = db.sanitize_phone(data.get("phone") or "")
    email = db.repair_glued_email((data.get("email") or "").strip().lower())
    if not email and phone:
        canon_digits = re.sub(r"\D+", "", phone)
        if canon_digits:
            email = f"wa.{canon_digits}@whatsapp.local"
    if not email or "@" not in email:
        return jsonify({"error": "Adresse email ou numéro WhatsApp valide requis."}), 400

    first_name = (data.get("first_name") or "").strip()
    last_name = (data.get("last_name") or "").strip()
    full_name = (data.get("full_name") or "").strip() or f"{first_name} {last_name}".strip()
    company = (data.get("company") or "").strip()
    if company.lower() in db.FAKE_COMPANY_NAMES:
        company = ""
    status = (data.get("status") or "new").strip().lower()
    if status not in db.VALID_STATUSES:
        status = "new"
    try:
        deal_value = float(data.get("deal_value") or 0)
    except (TypeError, ValueError):
        deal_value = 0.0
    email_type = db.classify_email(email)
    now = datetime.now().isoformat(timespec="seconds")

    with db.get_conn() as conn:
        if not conn.execute(
            "SELECT 1 FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (contact_id, _active_ws_id()),
        ).fetchone():
            return jsonify({"error": "Contact introuvable."}), 404
        try:
            conn.execute(
                """
                UPDATE contacts SET
                    email = ?, first_name = ?, last_name = ?, full_name = ?,
                    phone = ?, company = ?, role = ?, tags = ?, notes = ?,
                    status = ?, deal_value = ?, email_type = ?, updated_at = ?
                WHERE id = ? AND COALESCE(workspace_id, 1) = ?
                """,
                (
                    email, first_name, last_name, full_name,
                    phone,
                    company,
                    (data.get("role") or "").strip(),
                    db.clean_contact_tags(data.get("tags") or ""),
                    (data.get("notes") or "").strip(),
                    status, deal_value, email_type, now, contact_id, _active_ws_id(),
                ),
            )
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True})


@app.route("/api/contacts/<int:contact_id>/deal", methods=["PUT"])
def api_update_contact_deal(contact_id: int):
    ws_id = _active_ws_id()
    if not _record_in_workspace("contacts", contact_id, ws_id):
        return jsonify({"error": "Contact introuvable."}), 404
    data = request.get_json(force=True, silent=True) or {}
    try:
        deal_value = max(0.0, float(data.get("deal_value") or 0))
    except (TypeError, ValueError):
        return jsonify({"error": "Montant invalide."}), 400
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE contacts SET deal_value = ?, updated_at = ? WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (deal_value, now, contact_id, ws_id),
        )
        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
            (contact_id, f"💰 Montant opportunité mis à jour : {deal_value:,.0f}", now),
        )
    return jsonify({"ok": True, "deal_value": deal_value})


@app.route("/api/contacts/<int:contact_id>", methods=["DELETE"])
def api_delete_contact(contact_id: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (contact_id, ws_id),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "Contact introuvable."}), 404
    return jsonify({"ok": True})


@app.route("/api/contacts/bulk", methods=["POST"])
def api_bulk_contacts():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    action = data.get("action")
    ids = data.get("ids") or []
    if not ids:
        return jsonify({"error": "Aucun contact sélectionné."}), 400

    placeholders = ",".join("?" for _ in ids)
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        if action == "delete":
            cur = conn.execute(
                f"DELETE FROM contacts WHERE id IN ({placeholders}) AND COALESCE(workspace_id, 1) = ?",
                list(ids) + [ws_id],
            )
            return jsonify({"ok": True, "affected": cur.rowcount})
        if action == "add_tag":
            tag = (data.get("tag") or "").strip()
            if not tag:
                return jsonify({"error": "Tag requis."}), 400
            rows = conn.execute(
                f"SELECT id, tags FROM contacts WHERE id IN ({placeholders}) AND COALESCE(workspace_id, 1) = ?",
                list(ids) + [ws_id],
            ).fetchall()
            for r in rows:
                merged = db.merge_tags(r["tags"], tag)
                conn.execute(
                    "UPDATE contacts SET tags = ?, updated_at = ? WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                    (merged, now, r["id"], ws_id),
                )
            return jsonify({"ok": True, "affected": len(rows)})
        if action == "set_status":
            status = (data.get("status") or "").strip().lower()
            if status not in db.VALID_STATUSES:
                return jsonify({"error": "Statut invalide."}), 400
            cur = conn.execute(
                f"UPDATE contacts SET status = ?, updated_at = ? WHERE id IN ({placeholders}) AND COALESCE(workspace_id, 1) = ?",
                [status, now] + list(ids) + [ws_id],
            )
            return jsonify({"ok": True, "affected": cur.rowcount})
        if action == "assign":
            rep = (data.get("assigned_to") or "").strip()[:80]
            cur = conn.execute(
                f"UPDATE contacts SET assigned_to = ?, updated_at = ? WHERE id IN ({placeholders}) AND COALESCE(workspace_id, 1) = ?",
                [rep, now] + list(ids) + [ws_id],
            )
            return jsonify({"ok": True, "affected": cur.rowcount})

    return jsonify({"error": "Action inconnue."}), 400


# ---------------- ENRICHMENT & SMART SEARCH ----------------


@app.route("/api/enrich/auto", methods=["POST"])
def api_enrich_auto():
    res = enrichment.run_auto_enrichment(workspace_id=_active_ws_id())
    return jsonify(res)


@app.route("/api/enrich/web", methods=["POST"])
def api_enrich_web():
    data = request.get_json(silent=True) or {}
    limit_domains = min(100, max(5, int(data.get("limit_domains", 40))))
    res = enrichment.run_web_enrichment(limit_domains=limit_domains, workspace_id=_active_ws_id())
    return jsonify(res)


@app.route("/api/search/natural", methods=["POST"])
def api_search_natural():
    data = request.get_json(force=True, silent=True) or {}
    prompt = data.get("prompt") or ""
    parsed = enrichment.parse_natural_query(prompt)
    return jsonify(parsed)


# ---------------- QUALITY & CLEANING ----------------


@app.route("/api/quality/verify-mx", methods=["POST"])
def api_verify_mx():
    data = request.get_json(silent=True) or {}
    ids = data.get("ids") or None
    limit = min(1000, int(data.get("limit", 500)))
    res = services.verify_contacts_mx(contact_ids=ids, limit=limit, workspace_id=_active_ws_id())
    return jsonify(res)


@app.route("/api/quality/reclassify", methods=["POST"])
def api_reclassify():
    updated = db.reclassify_all_contacts(workspace_id=_active_ws_id())
    return jsonify({"updated": updated})


@app.route("/api/quality/duplicates", methods=["GET"])
def api_duplicates():
    return jsonify({"groups": db.find_duplicate_groups(workspace_id=_active_ws_id())})


@app.route("/api/quality/health", methods=["GET"])
def api_quality_health():
    return jsonify(db.get_quality_health(workspace_id=_active_ws_id()))


@app.route("/api/csrf", methods=["GET"])
def api_get_csrf():
    return jsonify({"csrf_token": _get_csrf_token()})


@app.route("/api/quality/auto-merge-phones", methods=["POST"])
def api_quality_auto_merge_phones():
    data = request.get_json(silent=True) or {}
    kinds = data.get("kinds") if isinstance(data.get("kinds"), list) and data.get("kinds") else ["phone"]
    res = db.auto_merge_duplicates(kinds, workspace_id=_active_ws_id())
    _log_audit("quality_auto_merge", f"{res['merged_contacts']} doublon(s) fusionné(s) ({','.join(kinds)})")
    return jsonify(res)


@app.route("/api/quality/auto-merge-all", methods=["POST"])
def api_quality_auto_merge_all():
    data = request.get_json(silent=True) or {}
    kinds = data.get("kinds") if isinstance(data.get("kinds"), list) and data.get("kinds") else ["phone", "email_norm", "name"]
    res = db.auto_merge_duplicates(kinds, workspace_id=_active_ws_id())
    _log_audit("quality_auto_merge_all", f"{res['merged_contacts']} doublon(s) fusionné(s) ({','.join(kinds)})")
    return jsonify(res)


@app.route("/api/quality/normalize", methods=["POST"])
def api_quality_normalize():
    data = request.get_json(silent=True) or {}
    cc = (data.get("default_country_code") or "+228").strip()
    res = db.normalize_contacts_data(default_country_code=cc, workspace_id=_active_ws_id())
    _log_audit("quality_normalize", f"{res['updated']} fiche(s) normalisée(s)")
    return jsonify(res)


@app.route("/api/quality/purge", methods=["POST"])
def api_quality_purge():
    data = request.get_json(silent=True) or {}
    mode = (data.get("mode") or "").strip()
    res = db.purge_contacts_by_quality(mode, workspace_id=_active_ws_id())
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    _log_audit("quality_purge", f"Nettoyage {mode} : {res['deleted']} contact(s) supprimé(s)")
    return jsonify(res)


@app.route("/api/quality/deep-clean", methods=["POST"])
def api_quality_deep_clean():
    if _get_setting("auth_enabled", "0") == "1" and session.get("role") != "admin":
        return jsonify({"error": "Accès réservé aux administrateurs."}), 403
    data = request.get_json(silent=True) or {}
    dry_run = bool(data.get("dry_run", False))
    res = db.deep_clean_contacts_database(
        workspace_id=_current_workspace_id(),
        dry_run=dry_run,
    )
    if not dry_run:
        _log_audit(
            "quality_deep_clean",
            (
                f"Purification base : {res.get('repaired_glued_emails', 0)} emails réparés, "
                f"{res.get('converted_wa_jids', 0)} WA JIDs convertis, "
                f"{res.get('merged_duplicates', 0)} doublons fusionnés, "
                f"{res.get('purged_unrecoverable', 0)} résidus purgés"
            ),
        )
    return jsonify(res)


@app.route("/api/quality/merge", methods=["POST"])
def api_merge_duplicates():
    data = request.get_json(force=True, silent=True) or {}
    primary_id = int(data.get("primary_id"))
    secondary_ids = [int(x) for x in (data.get("secondary_ids") or [])]
    try:
        res = db.merge_contacts(primary_id, secondary_ids, workspace_id=_active_ws_id())
        return jsonify(res)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


# ---------------- EXPORT & QUICK COPY ----------------


def _filter_args() -> Dict[str, Any]:
    min_score_raw = request.args.get("min_score", "0")
    try:
        min_score = int(min_score_raw) if min_score_raw else 0
    except ValueError:
        min_score = 0
    return {
        "q": request.args.get("q", ""),
        "tag": request.args.get("tag", ""),
        "source_type": request.args.get("source_type", ""),
        "domain": request.args.get("domain", ""),
        "status": request.args.get("status", ""),
        "email_type": request.args.get("email_type", ""),
        "mx_status": request.args.get("mx_status", ""),
        "country": request.args.get("country", ""),
        "min_score": min_score,
        "has_phone": request.args.get("has_phone", "").lower() in ("1", "true", "yes"),
        "channel": request.args.get("channel", "").strip().lower(),
        "has_name": request.args.get("has_name", "").lower() in ("1", "true", "yes"),
    }


@app.route("/api/contacts/emails", methods=["GET"])
def api_contacts_emails():
    flt = _filter_args()
    flt["channel"] = "email"
    items, _ = db.query_contacts(**flt, workspace_id=_current_workspace_id(), all_rows=True)
    emails = [
        c["email"]
        for c in items
        if c.get("email") and db.is_real_email(c["email"]) and c.get("status") != "unsubscribed"
    ]
    return jsonify({"count": len(emails), "emails": emails})


@app.route("/api/contacts/phones", methods=["GET"])
def api_contacts_phones():
    flt = _filter_args()
    if flt.get("channel") not in ("whatsapp", "both"):
        flt["channel"] = "whatsapp"
    items, _ = db.query_contacts(**flt, workspace_id=_current_workspace_id(), all_rows=True)
    phones: List[str] = []
    seen = set()
    for c in items:
        if c.get("status") == "unsubscribed":
            continue
        p = db.sanitize_phone(c.get("phone") or "")
        if p and p not in seen:
            seen.add(p)
            phones.append(p)
    return jsonify({"count": len(phones), "phones": phones})


def _export_real_email(raw_email: str) -> str:
    em = (raw_email or "").strip().lower()
    return em if db.is_real_email(em) else ""


_STATUS_EXPORT_LABELS = {
    "new": "Nouveau",
    "contacted": "Contacté",
    "replied": "A répondu",
    "followup": "À relancer",
    "client": "Client",
    "unsubscribed": "Désinscrit",
}


@app.route("/api/export", methods=["GET"])
def api_export():
    fmt = request.args.get("format", "csv").lower()
    flt = _filter_args()
    channel = flt.get("channel") or "all"
    items, _ = db.query_contacts(**flt, workspace_id=_current_workspace_id(), all_rows=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    ch_slug = {
        "email": "emails",
        "whatsapp": "whatsapp",
        "both": "multicanal",
    }.get(channel, "complet")

    if fmt == "xlsx":
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = {
            "email": "Base Emails",
            "whatsapp": "Base WhatsApp",
            "both": "Multi-canal 360",
        }.get(channel, "Répertoire Contacts")

        if channel == "whatsapp":
            headers = [
                "Nom complet", "Numéro WhatsApp", "Pays", "Email réel",
                "Entreprise", "Statut CRM", "Groupes & Tags", "Source", "Notes",
            ]
        else:
            headers = [
                "Nom complet", "Prénom", "Nom", "Adresse Email", "Type", "MX",
                "Entreprise", "Poste", "Pays", "Téléphone", "Statut CRM",
                "Score", "Tags", "Source",
            ]

        ws.append(headers)
        hdr_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
        hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
        ws.row_dimensions[1].height = 26
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = hdr_fill
            cell.font = hdr_font
            cell.alignment = Alignment(vertical="center", horizontal="left")

        for r_idx, c in enumerate(items, start=2):
            st_lbl = _STATUS_EXPORT_LABELS.get(c.get("status") or "new", c.get("status") or "")
            real_em = _export_real_email(c.get("email") or "")
            src_lbl = c.get("source_detail") or c.get("source_type") or ""
            if channel == "whatsapp":
                row_vals = [
                    c.get("full_name") or "",
                    c.get("phone") or "",
                    c.get("country") or "",
                    real_em,
                    c.get("company") or "",
                    st_lbl,
                    c.get("tags") or "",
                    src_lbl,
                    c.get("notes") or "",
                ]
            else:
                row_vals = [
                    c.get("full_name") or "",
                    c.get("first_name") or "",
                    c.get("last_name") or "",
                    real_em,
                    c.get("email_type") or "",
                    c.get("mx_status") or "",
                    c.get("company") or "",
                    c.get("role") or "",
                    c.get("country") or "",
                    c.get("phone") or "",
                    st_lbl,
                    int(c.get("lead_score") or 0),
                    c.get("tags") or "",
                    src_lbl,
                ]
            ws.append(row_vals)
            if r_idx % 2 == 0:
                for col_idx in range(1, len(headers) + 1):
                    ws.cell(row=r_idx, column=col_idx).fill = zebra_fill

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, len(items) + 1)}"
        for col_idx in range(1, len(headers) + 1):
            col_letter = get_column_letter(col_idx)
            max_len = len(headers[col_idx - 1])
            for row_i in range(2, min(len(items) + 2, 250)):
                v = ws.cell(row=row_i, column=col_idx).value
                if v is not None:
                    max_len = max(max_len, len(str(v)))
            ws.column_dimensions[col_letter].width = min(44, max(12, max_len + 3))

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return send_file(
            buf,
            as_attachment=True,
            download_name=f"contacts_{ch_slug}_{stamp}.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    if fmt == "vcf":
        lines = []
        for c in items:
            lines.append("BEGIN:VCARD")
            lines.append("VERSION:3.0")
            if c.get("full_name"):
                lines.append(f"FN:{c['full_name']}")
            lines.append(f"N:{c.get('last_name','')};{c.get('first_name','')};;;")
            real_em = _export_real_email(c.get("email") or "")
            if real_em:
                lines.append(f"EMAIL;TYPE=INTERNET:{real_em}")
            if c.get("phone"):
                lines.append(f"TEL:{c['phone']}")
            if c.get("company"):
                lines.append(f"ORG:{c['company']}")
            if c.get("role"):
                lines.append(f"TITLE:{c['role']}")
            if c.get("notes"):
                lines.append(f"NOTE:{c['notes']}")
            lines.append("END:VCARD")
        return Response(
            "\r\n".join(lines),
            mimetype="text/vcard; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="contacts_{ch_slug}_{stamp}.vcf"'},
        )

    out = io.StringIO()
    if fmt == "google_contacts":
        writer = csv.writer(out, delimiter=",")
        writer.writerow([
            "Name", "Given Name", "Family Name", "E-mail 1 - Value",
            "Phone 1 - Value", "Organization Name", "Organization Title",
            "Group Membership", "Notes"
        ])
        for c in items:
            writer.writerow([
                c["full_name"], c["first_name"], c["last_name"], _export_real_email(c["email"]),
                c["phone"], c["company"], c["role"], c["tags"], c["notes"]
            ])
        fname = f"google_contacts_{ch_slug}_{stamp}.csv"
    elif fmt == "brevo":
        writer = csv.writer(out, delimiter=";")
        writer.writerow(["EMAIL", "PRENOM", "NOM", "SMS", "ENTREPRISE", "TAGS"])
        for c in items:
            real_em = _export_real_email(c["email"])
            if c["status"] == "unsubscribed" or not real_em:
                continue
            writer.writerow([
                real_em, c["first_name"], c["last_name"],
                c["phone"], c["company"], c["tags"]
            ])
        fname = f"brevo_contacts_{stamp}.csv"
    elif fmt == "mailchimp":
        writer = csv.writer(out, delimiter=",")
        writer.writerow(["Email Address", "First Name", "Last Name", "Phone Number", "Company", "Tags"])
        for c in items:
            real_em = _export_real_email(c["email"])
            if c["status"] == "unsubscribed" or not real_em:
                continue
            writer.writerow([
                real_em, c["first_name"], c["last_name"],
                c["phone"], c["company"], c["tags"]
            ])
        fname = f"mailchimp_contacts_{stamp}.csv"
    else:
        writer = csv.writer(out, delimiter=";")
        writer.writerow([
            "Email", "Nom complet", "Prénom", "Nom", "Téléphone",
            "Entreprise", "Poste", "Pays", "Statut", "Type", "MX", "Tags", "Source", "Notes"
        ])
        for c in items:
            writer.writerow([
                _export_real_email(c["email"]), c["full_name"], c["first_name"], c["last_name"],
                c["phone"], c["company"], c["role"], c.get("country") or "",
                c["status"], c["email_type"], c["mx_status"], c["tags"],
                c["source_detail"] or c["source_type"], c["notes"]
            ])
        fname = f"contacts_{ch_slug}_{stamp}.csv"

    csv_bytes = ("\ufeff" + out.getvalue()).encode("utf-8")
    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------------- GOOGLE DRIVE & BACKUP ----------------


def _gdrive_redirect_uri() -> str:
    ws = db.get_workspace(_current_workspace_id())
    base = (ws.get("public_base_url") or request.host_url).rstrip("/")
    return f"{base}/api/gdrive/oauth/callback"


@app.route("/api/gdrive/status", methods=["GET"])
def api_gdrive_status():
    account = request.args.get("account") or None
    st = gdrive_client.check_status(account=account, workspace_id=_active_ws_id())
    st["redirect_uri"] = _gdrive_redirect_uri()
    st["is_super_admin"] = _is_super_admin()
    return jsonify(st)


@app.route("/api/gdrive/oauth/config", methods=["POST"])
def api_gdrive_oauth_config_save():
    guard = _require_super_admin()
    if guard:
        return guard
    data = request.get_json(silent=True) or {}
    res = gdrive_client.save_oauth_client_config(
        client_id=data.get("client_id") or "",
        client_secret=data.get("client_secret") or "",
    )
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("gdrive_oauth_config", "Identifiants Google Drive OAuth2 enregistrés")
    return jsonify(res)


@app.route("/api/workspace/payment-qr", methods=["GET", "POST"])
def api_workspace_payment_qr():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        cfg = db.save_workspace_payment_qr(ws_id, data)
        _log_audit("payment_qr_update", f"QR Codes Mobile Money mis à jour WS#{ws_id}")
        return jsonify({"ok": True, "config": cfg})
    return jsonify(db.get_workspace_payment_qr(ws_id))


@app.route("/api/workspace/payment-qr/upload", methods=["POST"])
def api_workspace_payment_qr_upload():
    ws_id = _active_ws_id()
    provider = (request.form.get("provider") or "mixx").strip().lower()
    if provider not in ("mixx", "flooz"):
        return jsonify({"error": "Opérateur invalide (mixx ou flooz)."}), 400
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "Image QR Code requise (PNG, JPG ou WEBP)."}), 400
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        return jsonify({"error": "Format image non supporté (PNG, JPG ou WEBP uniquement)."}), 400
    uploads_dir = os.path.join(db.DATA_DIR, "uploads")
    os.makedirs(uploads_dir, exist_ok=True)
    fname = f"qr_{provider}_ws{ws_id}_{int(time.time())}{ext}"
    save_path = os.path.join(uploads_dir, fname)
    f.save(save_path)
    url = f"/uploads/{fname}"
    field = "mixx_qr_url" if provider == "mixx" else "flooz_qr_url"
    cfg = db.save_workspace_payment_qr(ws_id, {field: url})
    return jsonify({"ok": True, "url": url, "config": cfg})


@app.route("/api/gdrive/oauth/start", methods=["GET"])
def api_gdrive_oauth_start():
    if not gdrive_client.is_oauth_configured():
        return Response(
            "Configurez GOOGLE_CLIENT_ID et GOOGLE_CLIENT_SECRET dans les variables Railway pour activer la connexion Google Drive.",
            status=400,
            mimetype="text/plain; charset=utf-8",
        )
    state_tok = secrets.token_urlsafe(24)
    session["gdrive_oauth_state"] = state_tok
    session["gdrive_oauth_ws_id"] = _active_ws_id()
    url = gdrive_client.build_oauth_url(_gdrive_redirect_uri(), state_tok)
    return redirect(url)


@app.route("/api/gdrive/oauth/callback", methods=["GET"])
def api_gdrive_oauth_callback():
    err = request.args.get("error")
    if err:
        return redirect("/?gdrive_error=" + err)
    expected_state = session.pop("gdrive_oauth_state", "") or ""
    ws_id = int(session.pop("gdrive_oauth_ws_id", None) or _active_ws_id())
    provided_state = request.args.get("state") or ""
    if not expected_state or not provided_state or not hmac.compare_digest(provided_state, expected_state):
        return Response("État OAuth invalide ou expiré. Réessayez.", status=400)
    code = (request.args.get("code") or "").strip()
    if not code:
        return Response("Code OAuth manquant.", status=400)
    ok, info = gdrive_client.exchange_oauth_code(code, _gdrive_redirect_uri(), workspace_id=ws_id)
    if not ok:
        return Response(f"Échec connexion Google Drive : {info}", status=400)
    _log_audit("gdrive_oauth", f"Google Drive connecté WS#{ws_id} ({info})")
    return redirect("/?gdrive=connected")


@app.route("/api/gdrive/oauth/disconnect", methods=["POST"])
def api_gdrive_oauth_disconnect():
    ws_id = _active_ws_id()
    gdrive_client.disconnect_oauth(workspace_id=ws_id)
    _log_audit("gdrive_oauth", f"Google Drive déconnecté WS#{ws_id}")
    return jsonify({"ok": True})


@app.route("/api/gdrive/import-link", methods=["POST"])
def api_gdrive_import_link():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    extra_tag = (data.get("tag") or "Google Drive").strip()
    if not url:
        return jsonify({"error": "Collez un lien Google Sheets ou Google Drive."}), 400
    dest_dir = os.path.join(IMPORTS_DIR, "gdrive_links")
    ok, local_path, fname, err = gdrive_client.download_from_link(url, dest_dir, workspace_id=_active_ws_id())
    if not ok:
        return jsonify({"error": err}), 400
    try:
        records = parsers.parse_file(local_path)
        summary = db.upsert_contacts(
            records=records,
            source_type="gdrive",
            source_name=fname,
            source_ref=url[:180],
            extra_tag=extra_tag,
            workspace_id=_active_ws_id(),
        )
        enrichment.run_auto_enrichment(workspace_id=_active_ws_id())
        return jsonify({"ok": True, "filename": fname, "summary": summary})
    except Exception as exc:
        return jsonify({"error": f"Erreur lors de l'analyse du fichier : {exc}"}), 400
    finally:
        if local_path and os.path.isfile(local_path):
            try:
                os.remove(local_path)
            except OSError:
                pass


@app.route("/api/gdrive/files", methods=["GET"])
def api_gdrive_files():
    folder_id = request.args.get("folder_id") or None
    q = request.args.get("q", "").strip()
    file_type = request.args.get("type", "").strip()
    account = request.args.get("account") or None
    ok, items, err = gdrive_client.list_files(
        folder_id=folder_id, query=q, file_type=file_type, max_results=100, account=account, workspace_id=_active_ws_id()
    )
    if not ok:
        return jsonify({"error": err, "items": []}), 500
    return jsonify({"items": items})


@app.route("/api/gdrive/import", methods=["POST"])
def api_gdrive_import():
    data = request.get_json(force=True, silent=True) or {}
    files = data.get("files") or []
    extra_tag = (data.get("tag") or "").strip()
    account = (data.get("account") or "").strip() or None
    if not files:
        return jsonify({"error": "Aucun fichier sélectionné."}), 400

    results = []
    errors = []
    dest_dir = os.path.join(IMPORTS_DIR, "gdrive")
    ws_id = _active_ws_id()

    for f in files:
        fid = f.get("id")
        name = f.get("name") or fid
        mime = f.get("mimeType") or ""
        ok, local_path, err = gdrive_client.download_file(fid, name, mime, dest_dir, account=account, workspace_id=ws_id)
        if not ok:
            errors.append({"name": name, "error": err})
            continue
        try:
            records = parsers.parse_file(local_path)
            summary = db.upsert_contacts(
                records=records,
                source_type="gdrive",
                source_name=name,
                source_ref=fid,
                extra_tag=extra_tag,
                workspace_id=ws_id,
            )
            results.append(summary)
        except Exception as exc:
            errors.append({"name": name, "error": str(exc)})
        finally:
            if local_path and os.path.isfile(local_path):
                try:
                    os.remove(local_path)
                except OSError:
                    pass

    return jsonify({"results": results, "errors": errors})


@app.route("/api/backup/download", methods=["GET"])
def api_backup_download():
    guard = _require_super_admin()
    if guard:
        return guard
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    snap_path = os.path.join(BACKUPS_DIR, f"contactshub_backup_{stamp}.db")
    db.create_hot_backup(snap_path)
    return send_file(
        snap_path,
        as_attachment=True,
        download_name=f"contactshub_backup_{stamp}.db",
        mimetype="application/octet-stream",
    )


@app.route("/api/backup/gdrive", methods=["POST"])
def api_backup_gdrive():
    guard = _require_super_admin()
    if guard:
        return guard
    data = request.get_json(silent=True) or {}
    account = (data.get("account") or "").strip() or None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(BACKUPS_DIR, f"contactshub_backup_{stamp}.db")
    db.create_hot_backup(backup_path)
    ok, out, err = gdrive_client.upload_backup(backup_path, account=account, workspace_id=_active_ws_id())
    if not ok:
        return jsonify({"error": err}), 500
    return jsonify({"ok": True, "filename": os.path.basename(backup_path), "output": out})


# ---------------- PREVIEW BEFORE IMPORT ----------------


@app.route("/api/preview/local", methods=["POST"])
def api_preview_local():
    data = request.get_json(force=True, silent=True) or {}
    path = data.get("path") or ""
    if not os.path.isfile(path):
        return jsonify({"error": "Fichier introuvable."}), 404
    try:
        records = parsers.parse_file(path)
        return jsonify({
            "name": os.path.basename(path),
            "total": len(records),
            "sample": records[:25],
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/preview/gdrive", methods=["POST"])
def api_preview_gdrive():
    data = request.get_json(force=True, silent=True) or {}
    fid = data.get("id") or ""
    name = data.get("name") or fid
    mime = data.get("mimeType") or ""
    account = (data.get("account") or "").strip() or None
    with tempfile.TemporaryDirectory() as tmpdir:
        ok, local_path, err = gdrive_client.download_file(fid, name, mime, tmpdir, account=account)
        if not ok:
            return jsonify({"error": err}), 500
        try:
            records = parsers.parse_file(local_path)
            return jsonify({"name": name, "total": len(records), "sample": records[:25]})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400


# ---------------- LOCAL PC BROWSER & UPLOAD ----------------


@app.route("/api/local/shortcuts", methods=["GET"])
def api_local_shortcuts():
    home = os.path.expanduser("~")
    candidates = [
        ("Bureau", os.path.join(home, "Desktop")),
        ("Documents", os.path.join(home, "Documents")),
        ("Téléchargements", os.path.join(home, "Downloads")),
        ("Dossier utilisateur", home),
    ]
    shortcuts = [{"label": lbl, "path": p} for lbl, p in candidates if os.path.isdir(p)]
    for letter in string.ascii_uppercase:
        drive = f"{letter}:\\"
        if os.path.isdir(drive):
            shortcuts.append({"label": f"Disque {letter}:", "path": drive})
    return jsonify({"shortcuts": shortcuts})


@app.route("/api/local/browse", methods=["GET"])
def api_local_browse():
    path = request.args.get("path") or os.path.expanduser("~")
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return jsonify({"error": f"Dossier introuvable : {path}"}), 404

    parent = os.path.dirname(path) if os.path.dirname(path) != path else ""
    entries: List[Dict[str, Any]] = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    is_dir = entry.is_dir()
                    ext = os.path.splitext(entry.name)[1].lower()
                    supported = (not is_dir) and (ext in parsers.SUPPORTED_EXTENSIONS)
                    size = 0 if is_dir else entry.stat().st_size
                    entries.append({
                        "name": entry.name,
                        "path": entry.path,
                        "isDir": is_dir,
                        "ext": ext,
                        "supported": supported,
                        "size": size,
                    })
                except OSError:
                    continue
    except PermissionError:
        return jsonify({"error": "Accès refusé à ce dossier."}), 403

    entries.sort(key=lambda x: (not x["isDir"], not x["supported"], x["name"].lower()))
    return jsonify({"path": path, "parent": parent, "entries": entries})


SKIP_SCAN_DIRS = {
    "node_modules", ".git", "__pycache__", "AppData", "Windows",
    "Program Files", "Program Files (x86)", "$Recycle.Bin",
    "System Volume Information", "Recovery", "PerfLogs", "venv", ".venv",
}


def _scan_directory(root: str, exts: set, max_files: int) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames
            if d not in SKIP_SCAN_DIRS and not d.startswith(".") and not d.startswith("$")
        ]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext in exts:
                full_path = os.path.join(dirpath, fn)
                try:
                    size = os.path.getsize(full_path)
                except OSError:
                    size = 0
                found.append({"name": fn, "path": full_path, "ext": ext, "size": size})
                if len(found) >= max_files:
                    return found
    return found


@app.route("/api/local/scan", methods=["GET"])
def api_local_scan():
    root = request.args.get("path") or os.path.join(os.path.expanduser("~"), "Documents")
    root = os.path.abspath(root)
    max_files = min(400, int(request.args.get("max", 200)))
    mode = request.args.get("mode", "all")
    if not os.path.isdir(root):
        return jsonify({"error": f"Dossier introuvable : {root}"}), 404

    exts = (
        {".csv", ".tsv", ".xlsx", ".xls", ".vcf", ".json"}
        if mode == "structured"
        else {".csv", ".tsv", ".xlsx", ".xls", ".vcf", ".json", ".pdf", ".docx", ".txt"}
    )
    found = _scan_directory(root, exts, max_files)
    return jsonify({"root": root, "files": found, "truncated": len(found) >= max_files})


@app.route("/api/local/scan-all", methods=["GET"])
def api_local_scan_all():
    mode = request.args.get("mode", "structured")
    max_per_root = min(150, int(request.args.get("max_per_root", 80)))
    exts = (
        {".csv", ".tsv", ".xlsx", ".xls", ".vcf", ".json"}
        if mode == "structured"
        else {".csv", ".tsv", ".xlsx", ".xls", ".vcf", ".json", ".pdf", ".docx", ".txt"}
    )

    home = os.path.expanduser("~")
    roots = [
        ("Bureau", os.path.join(home, "Desktop")),
        ("Documents", os.path.join(home, "Documents")),
        ("Téléchargements", os.path.join(home, "Downloads")),
        ("Disque D:", "D:\\"),
    ]
    all_files: List[Dict[str, Any]] = []
    scanned_roots = []
    for label, rpath in roots:
        if os.path.isdir(rpath):
            scanned_roots.append(label)
            hits = _scan_directory(rpath, exts, max_per_root)
            for h in hits:
                h["zone"] = label
            all_files.extend(hits)

    return jsonify({"zones": scanned_roots, "files": all_files})


@app.route("/api/local/import", methods=["POST"])
def api_local_import():
    data = request.get_json(force=True, silent=True) or {}
    paths = data.get("paths") or []
    extra_tag = (data.get("tag") or "").strip()
    if not paths:
        return jsonify({"error": "Aucun fichier sélectionné."}), 400

    results = []
    errors = []
    for p in paths:
        if not os.path.isfile(p):
            errors.append({"name": p, "error": "Fichier introuvable."})
            continue
        try:
            records = parsers.parse_file(p)
            summary = db.upsert_contacts(
                records=records,
                source_type="pc",
                source_name=os.path.basename(p),
                source_ref=p,
                extra_tag=extra_tag,
            )
            results.append(summary)
        except Exception as exc:
            errors.append({"name": os.path.basename(p), "error": str(exc)})

    return jsonify({"results": results, "errors": errors})


@app.route("/api/upload", methods=["POST"])
def api_upload():
    files = request.files.getlist("files")
    extra_tag = (request.form.get("tag") or "").strip()
    if not files:
        return jsonify({"error": "Aucun fichier envoyé."}), 400

    results = []
    errors = []
    with tempfile.TemporaryDirectory() as tmpdir:
        for f in files:
            filename = f.filename or "upload.txt"
            dest = os.path.join(tmpdir, os.path.basename(filename))
            f.save(dest)
            try:
                records = parsers.parse_file(dest)
                summary = db.upsert_contacts(
                    records=records,
                    source_type="upload",
                    source_name=filename,
                    source_ref=filename,
                    extra_tag=extra_tag,
                    workspace_id=_active_ws_id(),
                )
                results.append(summary)
            except Exception as exc:
                errors.append({"name": filename, "error": str(exc)})

    return jsonify({"results": results, "errors": errors})


# ---------------- WATCHED FOLDERS ----------------


@app.route("/api/watchers", methods=["GET"])
def api_list_watchers():
    with db.get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM watched_folders ORDER BY id DESC").fetchall()]
    return jsonify({"items": rows})


@app.route("/api/watchers", methods=["POST"])
def api_add_watcher():
    data = request.get_json(force=True, silent=True) or {}
    path = os.path.abspath((data.get("path") or "").strip())
    if not os.path.isdir(path):
        return jsonify({"error": f"Dossier introuvable : {path}"}), 400
    tag = (data.get("tag") or "").strip()
    mode = data.get("mode") if data.get("mode") in ("structured", "all") else "structured"
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO watched_folders (path, tag, mode, enabled, last_scan_at, created_at)
            VALUES (?, ?, ?, 1, '', ?)
            ON CONFLICT(path) DO UPDATE SET tag = excluded.tag, mode = excluded.mode, enabled = 1
            """,
            (path, tag, mode, now),
        )
    return jsonify({"ok": True}), 201


@app.route("/api/watchers/<int:watcher_id>", methods=["DELETE"])
def api_delete_watcher(watcher_id: int):
    with db.get_conn() as conn:
        conn.execute("DELETE FROM watched_folders WHERE id = ?", (watcher_id,))
    return jsonify({"ok": True})


@app.route("/api/watchers/run", methods=["POST"])
def api_run_watchers():
    res = services.run_watched_folders_once()
    return jsonify(res)


# ---------------- EMAIL TEMPLATES & CAMPAIGNS ----------------


@app.route("/api/templates", methods=["GET"])
def api_list_templates():
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM email_templates WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
    return jsonify({"items": rows})


@app.route("/api/templates", methods=["POST"])
def api_create_template():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    subject = (data.get("subject") or "").strip()
    body = (data.get("body") or "").strip()
    if not name or not subject:
        return jsonify({"error": "Nom et objet requis."}), 400
    ws_id = _active_ws_id()
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO email_templates (workspace_id, name, subject, body, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (ws_id, name, subject, body, now, now),
        )
        tid = cur.lastrowid
    return jsonify({"id": tid, "ok": True}), 201


@app.route("/api/templates/<int:tid>", methods=["PUT"])
def api_update_template(tid: int):
    data = request.get_json(force=True, silent=True) or {}
    ws_id = _active_ws_id()
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE email_templates SET name = ?, subject = ?, body = ?, updated_at = ? WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (
                (data.get("name") or "").strip(),
                (data.get("subject") or "").strip(),
                (data.get("body") or "").strip(),
                now,
                tid,
                ws_id,
            ),
        )
    return jsonify({"ok": True})


@app.route("/api/templates/<int:tid>", methods=["DELETE"])
def api_delete_template(tid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        conn.execute("DELETE FROM email_templates WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (tid, ws_id))
    return jsonify({"ok": True})


@app.route("/api/smtp", methods=["GET"])
def api_get_smtp():
    ws_id = _active_ws_id()
    http_cfg = campaigns.get_http_mail_config(include_secret=False, workspace_id=ws_id)
    http_ready = campaigns._http_mail_is_ready(campaigns.get_http_mail_config(include_secret=True, workspace_id=ws_id))
    if ws_id > 1:
        raw_ws = db.get_app_setting(f"smtp_cfg_ws_{ws_id}", "")
        ws_name = (db.get_workspace(ws_id).get("name") or "").strip()
        if raw_ws:
            try:
                d = json.loads(raw_ws)
                smtp_ready = bool(d.get("host") and d.get("username"))
                return jsonify({
                    "configured": bool(smtp_ready or http_ready),
                    "host": d.get("host") or "smtp.gmail.com",
                    "port": int(d.get("port") or 587),
                    "username": d.get("username") or "",
                    "from_name": d.get("from_name") or ws_name,
                    "use_tls": bool(d.get("use_tls", True)),
                    "http_mail": http_cfg,
                })
            except Exception:
                pass
        return jsonify({
            "configured": bool(http_ready),
            "host": "smtp.gmail.com",
            "port": 587,
            "username": "",
            "from_name": ws_name,
            "use_tls": True,
            "http_mail": http_cfg,
        })
    with db.get_conn() as conn:
        row = conn.execute("SELECT host, port, username, from_name, use_tls FROM smtp_config WHERE id = 1").fetchone()
    if not row:
        return jsonify({
            "configured": bool(http_ready),
            "host": "smtp.gmail.com",
            "port": 587,
            "username": campaigns.DEFAULT_FROM_EMAIL,
            "from_name": "MSF GROUP",
            "use_tls": True,
            "http_mail": http_cfg,
        })
    d = dict(row)
    smtp_ready = bool(d["host"] and d["username"])
    d["configured"] = bool(smtp_ready or http_ready)
    d["use_tls"] = bool(d["use_tls"])
    d["http_mail"] = http_cfg
    return jsonify(d)


@app.route("/api/smtp", methods=["POST"])
def api_save_smtp():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    if isinstance(data.get("http_mail"), dict):
        campaigns.save_http_mail_config(data["http_mail"], workspace_id=ws_id)

    host = (data.get("host") or "").strip()
    port = int(data.get("port") or 587)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    from_name = (data.get("from_name") or "").strip()
    use_tls = 1 if data.get("use_tls", True) else 0

    if host and username or "http_mail" not in data:
        if ws_id > 1:
            raw_prev = db.get_app_setting(f"smtp_cfg_ws_{ws_id}", "")
            prev = {}
            if raw_prev:
                try:
                    prev = json.loads(raw_prev)
                except Exception:
                    prev = {}
            enc_password = db.encrypt_secret(password) if password else (prev.get("password") or "")
            db.set_app_setting(
                f"smtp_cfg_ws_{ws_id}",
                json.dumps({
                    "host": host, "port": port, "username": username,
                    "password": enc_password, "from_name": from_name, "use_tls": use_tls,
                }, ensure_ascii=False),
            )
        else:
            with db.get_conn() as conn:
                existing = conn.execute("SELECT password FROM smtp_config WHERE id = 1").fetchone()
                if not password and existing:
                    enc_password = existing["password"]
                else:
                    enc_password = db.encrypt_secret(password)
                conn.execute(
                    """
                    INSERT INTO smtp_config (id, host, port, username, password, from_name, use_tls)
                    VALUES (1, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        host = excluded.host, port = excluded.port,
                        username = excluded.username, password = excluded.password,
                        from_name = excluded.from_name, use_tls = excluded.use_tls
                    """,
                    (host, port, username, enc_password, from_name, use_tls),
                )
    return jsonify({"ok": True, "http_mail": campaigns.get_http_mail_config(include_secret=False, workspace_id=ws_id)})


@app.route("/api/smtp/test", methods=["POST"])
def api_test_smtp():
    data = request.get_json(force=True, silent=True) or {}
    ws_id = _active_ws_id()
    to_email = (data.get("to_email") or "").strip().lower()
    if not to_email:
        http_cfg = campaigns.get_http_mail_config(include_secret=False, workspace_id=ws_id)
        to_email = (http_cfg.get("from_email") or "").strip().lower()
    if not to_email:
        if ws_id > 1:
            raw_ws_smtp = db.get_app_setting(f"smtp_cfg_ws_{ws_id}", "")
            if raw_ws_smtp:
                try:
                    to_email = (json.loads(raw_ws_smtp).get("username") or "").strip().lower()
                except Exception:
                    to_email = ""
            if not to_email:
                return jsonify({"ok": False, "error": "Renseignez une adresse email de destination pour le test."}), 400
        else:
            with db.get_conn() as conn:
                row = conn.execute("SELECT username FROM smtp_config WHERE id = 1").fetchone()
                to_email = (row["username"] if row else "") or campaigns.DEFAULT_FROM_EMAIL
    ws_name = (db.get_workspace(ws_id).get("name") or "ContactsHub").strip()
    res = campaigns.send_direct_email(
        to_email=to_email,
        subject=f"✅ Test Email — {ws_name}",
        body=(
            "Bonjour,\n\n"
            "Félicitations ! Votre passerelle d'envoi email "
            "est bien configurée et opérationnelle. 🚀"
        ),
        to_name=ws_name,
        workspace_id=ws_id,
    )
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


_FLYER_ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}


def _flyers_dir(workspace_id: int = 1) -> str:
    ws_id = max(1, int(workspace_id or 1))
    if ws_id == 1:
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "flyers")
    else:
        d = os.path.join(db.DATA_DIR, "uploads", f"flyers_ws_{ws_id}")
    os.makedirs(d, exist_ok=True)
    return d


def _flyer_public_url(filename: str, workspace_id: int = 1) -> str:
    ws_id = max(1, int(workspace_id or 1))
    return f"/static/flyers/{filename}" if ws_id == 1 else f"/uploads/flyers/{ws_id}/{filename}"


@app.route("/uploads/flyers/<int:ws_id>/<path:filename>", methods=["GET"])
def public_workspace_flyer(ws_id: int, filename: str):
    if int(ws_id) < 2:
        return "Introuvable.", 404
    fp = _resolve_safe_flyer_path(filename, workspace_id=int(ws_id))
    if not fp:
        return "Flyer introuvable.", 404
    return send_file(fp)


def _resolve_safe_flyer_path(filename: str, workspace_id: int = 1) -> str | None:
    raw = (filename or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw:
        return None
    safe = os.path.basename(raw)
    if safe != raw:
        return None
    ext = os.path.splitext(safe)[1].lower()
    if ext not in _FLYER_ALLOWED_EXT:
        return None
    fdir = os.path.realpath(_flyers_dir(workspace_id))
    full = os.path.realpath(os.path.join(fdir, safe))
    if not full.startswith(fdir + os.sep) or not os.path.isfile(full):
        return None
    return full


def _flyer_label(filename: str) -> str:
    stem = os.path.splitext(filename)[0]
    return stem.replace("-", " ").replace("_", " ").strip().title()


@app.route("/api/emailing/flyers", methods=["GET"])
def api_list_emailing_flyers():
    ws_id = _active_ws_id()
    fdir = _flyers_dir(ws_id)
    items = []
    for fn in sorted(os.listdir(fdir)):
        ext = os.path.splitext(fn)[1].lower()
        if ext not in _FLYER_ALLOWED_EXT:
            continue
        full = os.path.join(fdir, fn)
        if not os.path.isfile(full):
            continue
        items.append({
            "filename": fn,
            "label": _flyer_label(fn),
            "url": _flyer_public_url(fn, ws_id),
            "is_image": ext in (".jpg", ".jpeg", ".png", ".webp"),
            "size_kb": max(1, round(os.path.getsize(full) / 1024)),
        })
    return jsonify({"items": items})


@app.route("/api/emailing/flyers/upload", methods=["POST"])
def api_upload_emailing_flyer():
    ws_id = _active_ws_id()
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "Aucun fichier sélectionné."}), 400
    safe = secure_filename(f.filename)
    ext = os.path.splitext(safe)[1].lower()
    if not safe or ext not in _FLYER_ALLOWED_EXT:
        return jsonify({"ok": False, "error": "Format non autorisé (JPG, PNG, WEBP ou PDF uniquement)."}), 400
    raw = f.read()
    if not raw:
        return jsonify({"ok": False, "error": "Fichier vide."}), 400
    if len(raw) > 8 * 1024 * 1024:
        return jsonify({"ok": False, "error": "Fichier trop volumineux (max 8 Mo)."}), 400
    dest = os.path.join(_flyers_dir(ws_id), safe)
    with open(dest, "wb") as out_f:
        out_f.write(raw)
    return jsonify({
        "ok": True,
        "filename": safe,
        "label": _flyer_label(safe),
        "url": _flyer_public_url(safe, ws_id),
        "is_image": ext in (".jpg", ".jpeg", ".png", ".webp"),
        "size_kb": max(1, round(len(raw) / 1024)),
    }), 201


@app.route("/api/emailing/spam-check", methods=["POST"])
def api_emailing_spam_check():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    flyer_fn = (data.get("flyer_filename") or "").strip()
    flyer_kb = 0
    if flyer_fn:
        fp = _resolve_safe_flyer_path(flyer_fn, workspace_id=ws_id)
        if fp:
            flyer_kb = max(1, round(os.path.getsize(fp) / 1024))
    res = campaigns.analyze_spam_risk(
        subject=data.get("subject") or "",
        body=data.get("body") or "",
        smtp_acc=campaigns._pick_smtp_account(workspace_id=_active_ws_id()),
        flyer_filename=flyer_fn,
        flyer_size_kb=flyer_kb,
        base_url=_public_base_url(ws_id),
    )
    return jsonify(res)


@app.route("/api/campaigns/recipients", methods=["GET"])
def api_campaign_recipients():
    tag = (request.args.get("tag") or "").strip()
    status = (request.args.get("status") or "").strip()
    email_type = (request.args.get("email_type") or "").strip()
    q = (request.args.get("q") or "").strip()
    try:
        limit = min(500, max(1, int(request.args.get("limit") or 250)))
    except Exception:
        limit = 250

    items, _ = db.query_contacts(
        q=q, tag=tag, status=status, email_type=email_type, channel="email",
        workspace_id=_current_workspace_id(), all_rows=True,
    )
    eligible = [
        {
            "id": c["id"],
            "full_name": c.get("full_name") or "",
            "first_name": c.get("first_name") or "",
            "email": (c.get("email") or "").strip().lower(),
            "company": c.get("company") or "",
            "email_type": c.get("email_type") or "",
            "status": c.get("status") or "",
            "tags": c.get("tags") or "",
        }
        for c in items
        if c.get("status") != "unsubscribed"
        and (c.get("mx_status") or "").lower() != "invalid"
        and db.is_real_email(c.get("email") or "")
    ]
    return jsonify({"total": len(eligible), "items": eligible[:limit]})


@app.route("/api/campaigns/send", methods=["POST"])
def api_send_campaign():
    data = request.get_json(force=True, silent=True) or {}
    subject = (data.get("subject") or "").strip()
    body = (data.get("body") or "").strip()
    tag = (data.get("tag") or "").strip()
    status = (data.get("status") or "").strip()
    email_type = (data.get("email_type") or "").strip()
    max_recipients = min(200, max(1, int(data.get("max_recipients", 50))))
    raw_selected_ids = data.get("selected_ids")
    raw_custom_emails = data.get("custom_emails")

    if not subject or not body:
        return jsonify({"error": "Objet et message requis."}), 400

    ws_id = _current_workspace_id()
    cfg_acc = campaigns._pick_smtp_account(workspace_id=ws_id)
    if not cfg_acc:
        return jsonify({"error": "Configurez d'abord votre envoi email (HTTPS Cloud ou SMTP)."}), 400

    sel_ids: List[int] = []
    if isinstance(raw_selected_ids, list):
        for v in raw_selected_ids:
            try:
                iv = int(v)
                if iv > 0 and iv not in sel_ids:
                    sel_ids.append(iv)
            except Exception:
                pass

    custom_list: List[str] = []
    if isinstance(raw_custom_emails, str):
        tokens = re.split(r"[\s,;]+", raw_custom_emails.strip())
    elif isinstance(raw_custom_emails, list):
        tokens = [str(x or "").strip() for x in raw_custom_emails]
    else:
        tokens = []
    for tok in tokens:
        em = tok.strip().lower()
        if em and db.is_real_email(em) and em not in custom_list:
            custom_list.append(em)

    contacts: List[Dict[str, Any]] = []
    seen_emails = set()
    if sel_ids or custom_list:
        with db.get_conn() as conn:
            if sel_ids:
                placeholders = ",".join("?" for _ in sel_ids)
                rows = conn.execute(
                    f"""
                    SELECT * FROM contacts
                    WHERE COALESCE(workspace_id, 1) = ? AND id IN ({placeholders})
                    """,
                    [ws_id] + sel_ids,
                ).fetchall()
                for r in rows:
                    c = dict(r)
                    em = (c.get("email") or "").strip().lower()
                    if (
                        c.get("status") != "unsubscribed"
                        and (c.get("mx_status") or "").lower() != "invalid"
                        and db.is_real_email(em)
                        and em not in seen_emails
                    ):
                        contacts.append(c)
                        seen_emails.add(em)
            if custom_list:
                placeholders = ",".join("?" for _ in custom_list)
                unsub_rows = conn.execute(
                    f"""
                    SELECT LOWER(email) FROM contacts
                    WHERE COALESCE(workspace_id, 1) = ? AND status = 'unsubscribed' AND LOWER(email) IN ({placeholders})
                    """,
                    [ws_id] + custom_list,
                ).fetchall()
                unsub_set = {r[0] for r in unsub_rows}
                for em in custom_list:
                    if em in seen_emails or em in unsub_set:
                        continue
                    contacts.append({
                        "id": None,
                        "email": em,
                        "first_name": "",
                        "last_name": "",
                        "full_name": em.split("@")[0],
                        "company": "",
                        "status": "new",
                    })
                    seen_emails.add(em)
        contacts = contacts[:max_recipients]
    else:
        contacts, _ = db.query_contacts(
            tag=tag, status=status, email_type=email_type, channel="email",
            workspace_id=ws_id, all_rows=True,
        )
        contacts = [
            c for c in contacts
            if c["status"] != "unsubscribed"
            and (c.get("mx_status") or "").lower() != "invalid"
            and db.is_real_email(c.get("email") or "")
        ][:max_recipients]

    if not contacts:
        return jsonify({"error": "Aucun contact éligible trouvé avec ces filtres ou cette sélection."}), 400

    flyer_filename = (data.get("flyer_filename") or "").strip()
    embed_flyer_inline = bool(data.get("embed_flyer_inline", True))
    attachment_path: str | None = None
    embed_flyer_url: str | None = None
    if flyer_filename:
        attachment_path = _resolve_safe_flyer_path(flyer_filename, workspace_id=ws_id)
        if not attachment_path:
            return jsonify({"error": "Flyer introuvable ou format non autorisé."}), 400
        ext_low = os.path.splitext(flyer_filename)[1].lower()
        if ext_low in (".jpg", ".jpeg", ".png", ".webp"):
            embed_flyer_url = f"{_public_base_url(ws_id)}{_flyer_public_url(flyer_filename, ws_id)}"

    try:
        res = services.send_campaign_smtp(
            contacts,
            subject,
            body,
            cfg_acc,
            attachment_path=attachment_path,
            embed_flyer_url=embed_flyer_url,
            include_flyer_inline=embed_flyer_inline,
            base_url=_public_base_url(ws_id),
            include_unsubscribe=True,
            throttle_sec=0.0 if app.config.get("TESTING") else (2.5 if len(contacts) <= 25 else 1.5),
        )
        res["targeted"] = len(contacts)
        res["flyer_attached"] = bool(attachment_path)
        return jsonify(res)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/imports", methods=["GET"])
def api_imports():
    return jsonify({"items": db.get_import_logs()})


# ---------------- CONNECTORS: IMAP, OCR & WEBHOOKS ----------------


def _get_webhook_token(workspace_id: Optional[int] = None) -> str:
    ws_id = max(1, int(workspace_id if workspace_id is not None else _active_ws_id()))
    skey = "webhook_token" if ws_id == 1 else f"ws_{ws_id}:webhook_token"
    with db.get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (skey,)).fetchone()
        if row and row["value"]:
            return row["value"]
        tok = "ch_" + secrets.token_hex(16)
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (skey, tok),
        )
        return tok


def _resolve_webhook_workspace(provided_token: str) -> Optional[int]:
    if not provided_token:
        return None
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT key, value FROM app_settings WHERE key = 'webhook_token' OR key LIKE 'ws_%:webhook_token'"
        ).fetchall()
    for r in rows:
        val = r["value"] or ""
        if val and hmac.compare_digest(provided_token, val):
            k = r["key"] or ""
            if k == "webhook_token":
                return 1
            if k.startswith("ws_") and k.endswith(":webhook_token"):
                try:
                    return max(1, int(k[3:-14]))
                except ValueError:
                    continue
    return None


@app.route("/api/connectors/imap/import", methods=["POST"])
def api_connector_imap():
    data = request.get_json(force=True, silent=True) or {}
    host = (data.get("host") or "").strip()
    port = int(data.get("port") or 993)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    folder = (data.get("folder") or "INBOX").strip()
    limit = min(500, max(10, int(data.get("limit") or 150)))
    parse_signatures = bool(data.get("parse_signatures", True))
    extra_tag = (data.get("tag") or "Boîte Email").strip()

    try:
        fetched = connectors.fetch_imap_contacts(
            host=host,
            port=port,
            username=username,
            password=password,
            folder=folder,
            limit=limit,
            parse_signatures=parse_signatures,
        )
        summary = db.upsert_contacts(
            records=fetched["contacts"],
            source_type="imap",
            source_name=f"{username} ({folder})",
            source_ref=f"{host}/{folder}",
            extra_tag=extra_tag,
            workspace_id=_active_ws_id(),
        )
        summary["emails_scanned"] = fetched["emails_scanned"]
        return jsonify(summary)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/connectors/ocr/scan", methods=["POST"])
def api_connector_ocr():
    files = request.files.getlist("files")
    extra_tag = (request.form.get("tag") or "Carte de visite OCR").strip()
    auto_import = (request.form.get("auto_import") or "true").lower() in ("1", "true", "yes")
    if not files:
        return jsonify({"error": "Aucune image envoyée."}), 400

    all_contacts: List[Dict[str, Any]] = []
    previews: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        for f in files:
            fn = f.filename or "image.png"
            dest = os.path.join(tmpdir, os.path.basename(fn))
            f.save(dest)
            try:
                res = connectors.extract_contacts_from_image(dest)
                previews.append({
                    "filename": fn,
                    "raw_text": res["raw_text"],
                    "contacts": res["contacts"],
                })
                all_contacts.extend(res["contacts"])
            except Exception as exc:
                errors.append({"filename": fn, "error": str(exc)})

    summary = None
    if auto_import and all_contacts:
        summary = db.upsert_contacts(
            records=all_contacts,
            source_type="ocr",
            source_name=f"OCR ({len(files)} image(s))",
            source_ref="ocr",
            extra_tag=extra_tag,
            workspace_id=_active_ws_id(),
        )

    return jsonify({
        "previews": previews,
        "total_contacts": len(all_contacts),
        "import_summary": summary,
        "errors": errors,
    })


@app.route("/api/webhooks/info", methods=["GET"])
def api_webhook_info():
    ws_id = _active_ws_id()
    token = _get_webhook_token(ws_id)
    url = f"{request.host_url.rstrip('/')}/api/webhooks/contacts"
    return jsonify({"url": url, "token": token, "workspace_id": ws_id})


@app.route("/api/webhooks/regenerate", methods=["POST"])
def api_webhook_regenerate():
    ws_id = _active_ws_id()
    skey = "webhook_token" if ws_id == 1 else f"ws_{ws_id}:webhook_token"
    tok = "ch_" + secrets.token_hex(16)
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (skey, tok),
        )
    return jsonify({"token": tok, "workspace_id": ws_id})


@app.route("/api/webhooks/contacts", methods=["POST"])
def api_webhook_receive():
    provided = request.headers.get("X-API-Key") or request.args.get("token") or ""
    wh_ws_id = _resolve_webhook_workspace(provided)
    if wh_ws_id is None:
        return jsonify({"error": "Clé API invalide (header X-API-Key ou ?token= requis)."}), 401

    data = request.get_json(force=True, silent=True) or {}
    if isinstance(data, list):
        records = data
        source_name = "Webhook API"
        tag = "Webhook"
    elif isinstance(data, dict) and isinstance(data.get("contacts"), list):
        records = data["contacts"]
        source_name = (data.get("source") or "Webhook API").strip()
        tag = (data.get("tag") or "Webhook").strip()
    elif isinstance(data, dict) and data.get("email"):
        records = [data]
        source_name = (data.get("source") or "Webhook API").strip()
        tag = (data.get("tag") or "Webhook").strip()
    else:
        return jsonify({"error": "JSON invalide : fournissez un objet contact avec 'email' ou une liste 'contacts'."}), 400

    summary = db.upsert_contacts(
        records=records,
        source_type="webhook",
        source_name=source_name,
        source_ref="webhook",
        extra_tag=tag,
        workspace_id=wh_ws_id,
    )
    return jsonify(summary), 201


# ---------------- SEQUENCES, MULTI-SMTP, DELIVERABILITY & TRACKING ----------------

TRANSPARENT_GIF = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!"
    b"\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00"
    b"\x00\x02\x02D\x01\x00;"
)


@app.route("/t/open/<tracking_id>.gif", methods=["GET"])
def track_email_open(tracking_id: str):
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE email_logs SET
                opened_count = opened_count + 1,
                opened_at = CASE WHEN opened_at = '' THEN ? ELSE opened_at END
            WHERE tracking_id = ?
            """,
            (now, tracking_id),
        )
    return Response(TRANSPARENT_GIF, mimetype="image/gif")


@app.route("/unsubscribe/<tracking_id>", methods=["GET", "POST"])
def public_unsubscribe(tracking_id: str):
    now = datetime.now().isoformat(timespec="seconds")
    email_addr = ""
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT contact_id, email FROM email_logs WHERE tracking_id = ?",
            (tracking_id,),
        ).fetchone()
        if row:
            email_addr = row["email"] or ""
            if request.method == "POST":
                conn.execute(
                    "UPDATE contacts SET status = 'unsubscribed', updated_at = ? WHERE id = ?",
                    (now, row["contact_id"]),
                )
                conn.execute(
                    "UPDATE sequence_enrollments SET state = 'stopped_unsubscribed' WHERE contact_id = ? AND state = 'active'",
                    (row["contact_id"],),
                )
    safe_email = html_lib.escape(email_addr or "votre email")
    if request.method == "GET":
        return (
            "<!doctype html><html lang='fr'><head><meta charset='utf-8'><title>Désinscription</title>"
            "<style>body{font-family:Arial,sans-serif;display:grid;place-items:center;min-height:100vh;background:#f8fafc;color:#0f172a;}"
            ".box{background:#fff;padding:32px;border-radius:12px;box-shadow:0 4px 20px rgba(0,0,0,.08);text-align:center;max-width:440px;}"
            "button{margin-top:16px;padding:10px 22px;border:0;border-radius:8px;background:#dc2626;color:#fff;font-weight:600;cursor:pointer;}</style></head>"
            f"<body><div class='box'><h2>Se désinscrire</h2><p>Confirmez-vous le retrait de <strong>{safe_email}</strong> de nos listes d'envoi ?</p>"
            f"<form method='POST'><button type='submit'>Confirmer la désinscription</button></form></div></body></html>"
        )
    return (
        "<!doctype html><html lang='fr'><head><meta charset='utf-8'><title>Désinscription</title>"
        "<style>body{font-family:Arial,sans-serif;display:grid;place-items:center;min-height:100vh;background:#f8fafc;color:#0f172a;}"
        ".box{background:#fff;padding:32px;border-radius:12px;box-shadow:0 4px 20px rgba(0,0,0,.08);text-align:center;max-width:440px;}</style></head>"
        f"<body><div class='box'><h2>✓ Désinscription confirmée</h2><p>L'adresse <strong>{safe_email}</strong> a bien été retirée de nos listes d'envoi.</p></div></body></html>"
    )


@app.route("/api/emailing/deliverability", methods=["POST"])
def api_deliverability():
    data = request.get_json(force=True, silent=True) or {}
    try:
        res = campaigns.check_deliverability(data.get("domain") or "")
        return jsonify(res)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/smtp-accounts", methods=["GET"])
def api_list_smtp_accounts():
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, label, host, port, username, from_name, use_tls, daily_limit, sent_today, last_sent_date, enabled FROM smtp_accounts WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
    return jsonify({"items": rows})


@app.route("/api/smtp-accounts", methods=["POST"])
def api_add_smtp_account():
    data = request.get_json(force=True, silent=True) or {}
    label = (data.get("label") or data.get("username") or "").strip()
    host = (data.get("host") or "").strip()
    port = int(data.get("port") or 587)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    from_name = (data.get("from_name") or "").strip()
    daily_limit = max(5, min(2000, int(data.get("daily_limit") or 100)))
    if not host or not username or not password:
        return jsonify({"error": "Serveur SMTP, email et mot de passe requis."}), 400

    now = datetime.now().isoformat(timespec="seconds")
    today = datetime.now().strftime("%Y-%m-%d")
    enc_password = db.encrypt_secret(password)
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO smtp_accounts (workspace_id, label, host, port, username, password, from_name, use_tls, daily_limit, sent_today, last_sent_date, enabled, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 0, ?, 1, ?)
            """,
            (ws_id, label, host, port, username, enc_password, from_name, daily_limit, today, now),
        )
    return jsonify({"ok": True}), 201


@app.route("/api/smtp-accounts/<int:aid>", methods=["DELETE"])
def api_delete_smtp_account(aid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        conn.execute("DELETE FROM smtp_accounts WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (aid, ws_id))
    return jsonify({"ok": True})


@app.route("/api/sequences", methods=["GET"])
def api_list_sequences():
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        seqs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM sequences WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
        for s in seqs:
            s["steps"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM sequence_steps WHERE sequence_id = ? ORDER BY step_order ASC",
                    (s["id"],),
                ).fetchall()
            ]
            counts = {
                r["state"]: r["cnt"]
                for r in conn.execute(
                    "SELECT state, COUNT(*) AS cnt FROM sequence_enrollments WHERE sequence_id = ? GROUP BY state",
                    (s["id"],),
                ).fetchall()
            }
            s["enrollments"] = {
                "active": counts.get("active", 0),
                "completed": counts.get("completed", 0),
                "replied": counts.get("stopped_replied", 0),
                "bounced": counts.get("stopped_bounced", 0),
                "stopped": counts.get("stopped_unsubscribed", 0) + counts.get("stopped_error", 0),
            }
    return jsonify({"items": seqs})


@app.route("/api/sequences", methods=["POST"])
def api_create_sequence():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    steps = data.get("steps") or []
    delay_min = max(5, int(data.get("delay_min_sec") or 20))
    delay_max = max(delay_min, int(data.get("delay_max_sec") or 45))
    include_unsub = 1 if data.get("include_unsubscribe", True) else 0
    if not name or not steps:
        return jsonify({"error": "Nom de séquence et au moins 1 étape requis."}), 400

    now = datetime.now().isoformat(timespec="seconds")
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO sequences (workspace_id, name, status, delay_min_sec, delay_max_sec, include_unsubscribe, created_at)
            VALUES (?, ?, 'active', ?, ?, ?, ?)
            """,
            (ws_id, name, delay_min, delay_max, include_unsub, now),
        )
        sid = cur.lastrowid
        for idx, st in enumerate(steps, start=1):
            conn.execute(
                """
                INSERT INTO sequence_steps (sequence_id, step_order, delay_days, subject, body)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    idx,
                    max(0, int(st.get("delay_days") or 0)),
                    (st.get("subject") or "").strip(),
                    (st.get("body") or "").strip(),
                ),
            )
    return jsonify({"id": sid, "ok": True}), 201


@app.route("/api/sequences/<int:sid>/toggle", methods=["POST"])
def api_toggle_sequence(sid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        row = conn.execute("SELECT status FROM sequences WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (sid, ws_id)).fetchone()
        if not row:
            return jsonify({"error": "Séquence introuvable."}), 404
        new_st = "paused" if row["status"] == "active" else "active"
        conn.execute("UPDATE sequences SET status = ? WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (new_st, sid, ws_id))
    return jsonify({"status": new_st})


@app.route("/api/sequences/<int:sid>", methods=["DELETE"])
def api_delete_sequence(sid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        row = conn.execute("SELECT id FROM sequences WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (sid, ws_id)).fetchone()
        if not row:
            return jsonify({"error": "Séquence introuvable."}), 404
        conn.execute("DELETE FROM sequence_enrollments WHERE sequence_id = ?", (sid,))
        conn.execute("DELETE FROM sequence_steps WHERE sequence_id = ?", (sid,))
        conn.execute("DELETE FROM sequences WHERE id = ?", (sid,))
    return jsonify({"ok": True})


@app.route("/api/sequences/<int:sid>/enroll", methods=["POST"])
def api_enroll_sequence(sid: int):
    data = request.get_json(force=True, silent=True) or {}
    tag = (data.get("tag") or "").strip()
    status = (data.get("status") or "").strip()
    email_type = (data.get("email_type") or "").strip()
    min_score = int(data.get("min_score") or 0)
    max_count = min(500, max(1, int(data.get("max_count") or 50)))

    contacts, _ = db.query_contacts(
        tag=tag, status=status, email_type=email_type, min_score=min_score,
        channel="email", workspace_id=_current_workspace_id(), all_rows=True
    )
    eligible = [
        c for c in contacts
        if c["status"] != "unsubscribed" and db.is_real_email(c.get("email") or "")
    ][:max_count]
    now = datetime.now().isoformat(timespec="seconds")
    enrolled = 0

    ws_id = _active_ws_id()
    if not _record_in_workspace("sequences", sid, ws_id):
        return jsonify({"error": "Séquence introuvable."}), 404
    with db.get_conn() as conn:
        for c in eligible:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO sequence_enrollments (sequence_id, contact_id, current_step, next_send_at, state, enrolled_at)
                VALUES (?, ?, 0, ?, 'active', ?)
                """,
                (sid, c["id"], now, now),
            )
            if cur.rowcount:
                enrolled += 1

    return jsonify({"enrolled": enrolled, "eligible_found": len(eligible)})


@app.route("/api/sequences/run-now", methods=["POST"])
def api_run_sequences_now():
    ws_id = _active_ws_id()
    res = campaigns.process_due_sequences(
        max_batch=15, apply_delay=False, base_url=_public_base_url(ws_id), workspace_id=ws_id
    )
    return jsonify(res)


@app.route("/api/sequences/check-replies", methods=["POST"])
def api_check_sequence_replies():
    data = request.get_json(silent=True) or {}
    ws_id = _current_workspace_id()
    try:
        res = campaigns.check_replies_and_bounces(
            workspace_id=ws_id,
            host=(data.get("host") or "").strip(),
            port=int(data.get("port") or 993),
            username=(data.get("username") or "").strip(),
            password=data.get("password") or "",
        )
        _log_audit(
            "check_replies",
            f"Scan IMAP: {res['scanned']} lus, {res['replies_stopped']} réponses, {res['bounces_stopped']} bounces",
        )
        return jsonify(res)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/emailing/logs", methods=["GET"])
def api_emailing_logs():
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM email_logs WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 150",
                (ws_id,),
            ).fetchall()
        ]
        total_sent = conn.execute(
            "SELECT COUNT(*) FROM email_logs WHERE status = 'sent' AND COALESCE(workspace_id, 1) = ?",
            (ws_id,),
        ).fetchone()[0]
        total_opened = conn.execute(
            "SELECT COUNT(*) FROM email_logs WHERE opened_count > 0 AND COALESCE(workspace_id, 1) = ?",
            (ws_id,),
        ).fetchone()[0]
        total_failed = conn.execute(
            "SELECT COUNT(*) FROM email_logs WHERE status = 'failed' AND COALESCE(workspace_id, 1) = ?",
            (ws_id,),
        ).fetchone()[0]
    open_rate = round((total_opened / total_sent) * 100, 1) if total_sent > 0 else 0.0
    return jsonify({
        "summary": {
            "sent": total_sent,
            "opened": total_opened,
            "failed": total_failed,
            "open_rate": open_rate,
        },
        "items": rows,
    })


# ---------------- CRM: PIPELINE KANBAN, 360 PROFILE, TASKS & SEGMENTS ----------------


@app.route("/api/crm/pipeline", methods=["GET"])
def api_crm_pipeline():
    q = request.args.get("q", "")
    tag = request.args.get("tag", "")
    min_score = int(request.args.get("min_score") or 0)
    limit = min(60, max(10, int(request.args.get("limit") or 25)))
    ws_id = _current_workspace_id()
    ws = db.get_workspace(ws_id)

    stages = ["new", "contacted", "followup", "client"]
    columns: Dict[str, Any] = {}
    pipeline_value_total = 0.0
    with db.get_conn() as conn:
        for st in stages:
            items, total = db.query_contacts(
                q=q, tag=tag, status=st, min_score=min_score,
                workspace_id=ws_id,
                sort_by="score_desc", page=1, per_page=limit
            )
            val_row = conn.execute(
                "SELECT COALESCE(SUM(deal_value), 0) AS val FROM contacts WHERE status = ? AND COALESCE(workspace_id, 1) = ?",
                (st, ws_id),
            ).fetchone()
            stage_val = float(val_row["val"] or 0) if val_row else 0.0
            pipeline_value_total += stage_val
            columns[st] = {"items": items, "total": total, "value_total": stage_val}
    return jsonify({
        "columns": columns,
        "pipeline_value_total": pipeline_value_total,
        "currency": ws.get("currency") or "FCFA",
    })


@app.route("/api/crm/pipeline/move", methods=["POST"])
def api_crm_pipeline_move():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    cid = int(data.get("contact_id"))
    if not _record_in_workspace("contacts", cid, ws_id):
        return jsonify({"error": "Contact introuvable."}), 404
    new_status = (data.get("status") or "").strip().lower()
    if new_status not in db.VALID_STATUSES:
        return jsonify({"error": "Statut invalide."}), 400

    now = datetime.now().isoformat(timespec="seconds")
    labels = {
        "new": "Nouveau", "contacted": "Contacté",
        "followup": "À relancer", "client": "Client",
        "unsubscribed": "Ne plus contacter",
    }
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE contacts SET status = ?, updated_at = ? WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (new_status, now, cid, ws_id),
        )
        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'status_change', ?, ?)",
            (cid, f"Déplacé vers l'étape : {labels.get(new_status, new_status)}", now),
        )
    return jsonify({"ok": True})


@app.route("/api/contacts/<int:cid>/profile", methods=["GET"])
def api_contact_profile(cid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (cid, ws_id),
        ).fetchone()
        if not row:
            return jsonify({"error": "Contact introuvable."}), 404
        activities = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM contact_activities WHERE contact_id = ? ORDER BY id DESC LIMIT 50",
                (cid,),
            ).fetchall()
        ]
        tasks = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM contact_tasks WHERE contact_id = ? ORDER BY done ASC, due_date ASC",
                (cid,),
            ).fetchall()
        ]
        emails = [
            dict(r)
            for r in conn.execute(
                "SELECT subject, status, opened_count, sent_at FROM email_logs WHERE contact_id = ? ORDER BY id DESC LIMIT 20",
                (cid,),
            ).fetchall()
        ]
    attio_360 = attio_hub.get_contact_360_enrichment(cid, workspace_id=_current_workspace_id())
    return jsonify({
        "contact": dict(row),
        "activities": activities,
        "tasks": tasks,
        "emails": emails,
        "connection_strength": attio_360.get("connection_strength") or {},
        "unified_timeline": attio_360.get("unified_timeline") or [],
        "metrics": attio_360.get("metrics") or {},
    })


@app.route("/api/contacts/<int:cid>/activities", methods=["POST"])
def api_add_activity(cid: int):
    ws_id = _active_ws_id()
    if not _record_in_workspace("contacts", cid, ws_id):
        return jsonify({"error": "Contact introuvable."}), 404
    data = request.get_json(force=True, silent=True) or {}
    kind = (data.get("kind") or "note").strip().lower()
    content = (data.get("content") or "").strip()
    if not content:
        return jsonify({"error": "Contenu requis."}), 400
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, ?, ?, ?)",
            (cid, kind, content, now),
        )
        conn.execute(
            "UPDATE contacts SET last_contacted_at = ?, updated_at = ? WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (now, now, cid, ws_id),
        )
    return jsonify({"ok": True}), 201


@app.route("/api/crm/tasks", methods=["GET"])
def api_list_tasks():
    ws_id = _active_ws_id()
    only_open = request.args.get("only_open", "").lower() in ("1", "true")
    where = "WHERE COALESCE(t.workspace_id, 1) = ?" + (" AND t.done = 0" if only_open else "")
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT t.*, c.email AS contact_email, c.full_name AS contact_name, c.company AS contact_company
                FROM contact_tasks t
                LEFT JOIN contacts c ON c.id = t.contact_id
                {where}
                ORDER BY t.done ASC, t.due_date ASC, t.id DESC
                LIMIT 150
                """,
                (ws_id,),
            ).fetchall()
        ]
    return jsonify({"items": rows})


@app.route("/api/crm/tasks", methods=["POST"])
def api_create_task():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    cid = int(data.get("contact_id"))
    if not _record_in_workspace("contacts", cid, ws_id):
        return jsonify({"error": "Contact introuvable."}), 404
    title = (data.get("title") or "").strip()
    due_date = (data.get("due_date") or datetime.now().strftime("%Y-%m-%d")).strip()
    if not title:
        return jsonify({"error": "Titre du rappel requis."}), 400
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO contact_tasks (contact_id, title, due_date, done, workspace_id, created_at) VALUES (?, ?, ?, 0, ?, ?)",
            (cid, title, due_date, ws_id, now),
        )
    return jsonify({"ok": True}), 201


@app.route("/api/crm/tasks/<int:tid>/toggle", methods=["POST"])
def api_toggle_task(tid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        cur = conn.execute(
            "UPDATE contact_tasks SET done = CASE WHEN done = 1 THEN 0 ELSE 1 END WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (tid, ws_id),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "Tâche introuvable."}), 404
    return jsonify({"ok": True})


@app.route("/api/crm/tasks/<int:tid>", methods=["DELETE"])
def api_delete_task(tid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM contact_tasks WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (tid, ws_id),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "Tâche introuvable."}), 404
    return jsonify({"ok": True})


@app.route("/api/crm/segments", methods=["GET"])
def api_list_segments():
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM smart_segments WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
    items = []
    for r in rows:
        try:
            flt = json.loads(r["filters_json"])
        except Exception:
            flt = {}
        _, count = db.query_contacts(
            q=flt.get("q", ""),
            tag=flt.get("tag", ""),
            source_type=flt.get("source_type", ""),
            domain=flt.get("domain", ""),
            status=flt.get("status", ""),
            email_type=flt.get("email_type", ""),
            mx_status=flt.get("mx_status", ""),
            country=flt.get("country", ""),
            min_score=int(flt.get("min_score") or 0),
            has_phone=bool(flt.get("has_phone", False)),
            workspace_id=ws_id,
            page=1,
            per_page=1,
        )
        items.append({
            "id": r["id"],
            "name": r["name"],
            "filters": flt,
            "count": count,
            "created_at": r["created_at"],
        })
    return jsonify({"items": items})


@app.route("/api/crm/segments", methods=["POST"])
def api_create_segment():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    filters = data.get("filters") or {}
    if not name:
        return jsonify({"error": "Nom du segment requis."}), 400
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO smart_segments (name, filters_json, workspace_id, created_at) VALUES (?, ?, ?, ?)",
            (name, json.dumps(filters, ensure_ascii=False), ws_id, now),
        )
    return jsonify({"ok": True}), 201


@app.route("/api/crm/segments/<int:sid>", methods=["DELETE"])
def api_delete_segment(sid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM smart_segments WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (sid, ws_id),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "Segment introuvable."}), 404
    return jsonify({"ok": True})


# ---------------- SAAS WORKSPACES, WHITE-LABEL & ONBOARDING ----------------


@app.route("/api/workspaces", methods=["GET"])
def api_list_workspaces():
    ws_id = _current_workspace_id()
    cur = db.get_workspace(ws_id)
    is_sa = _is_super_admin()
    cur["login_url"] = (
        f"{_public_base_url(ws_id)}/app/{cur['slug']}/login"
        if ws_id > 1 and cur.get("slug")
        else f"{_public_base_url(1)}/login"
    )
    return jsonify({
        "current": cur,
        "login_url": cur["login_url"],
        "items": db.list_workspaces() if is_sa else [cur],
        "is_super_admin": is_sa,
    })


@app.route("/api/workspaces", methods=["POST"])
def api_create_workspace():
    guard = _require_super_admin()
    if guard:
        return guard
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Nom de l'espace client requis."}), 400
    ws = db.create_workspace(
        name=name,
        tagline=(data.get("tagline") or "CRM & Croissance").strip(),
        primary_color=(data.get("primary_color") or "#2563eb").strip(),
        currency=(data.get("currency") or "FCFA").strip(),
        plan=(data.get("plan") or "pro").strip(),
    )
    session["workspace_id"] = ws["id"]
    _log_audit("workspace_create", f"Nouvel espace SaaS créé : {ws['name']} ({ws['slug']})")
    return jsonify({"ok": True, "workspace": ws}), 201


@app.route("/api/workspaces/switch", methods=["POST"])
def api_switch_workspace():
    guard = _require_super_admin()
    if guard:
        return guard
    data = request.get_json(force=True, silent=True) or {}
    try:
        ws_id = int(data.get("workspace_id") or 1)
    except (TypeError, ValueError):
        return jsonify({"error": "ID d'espace invalide."}), 400
    ws = db.get_workspace(ws_id)
    session["workspace_id"] = ws["id"]
    _log_audit("workspace_switch", f"Changement d'espace actif : {ws['name']}")
    return jsonify({"ok": True, "workspace": ws})


@app.route("/api/workspaces/current", methods=["PUT"])
def api_update_current_workspace():
    data = dict(request.get_json(force=True, silent=True) or {})
    if not _is_super_admin():
        data.pop("plan", None)
    ws_id = _current_workspace_id()
    ws = db.update_workspace(ws_id, data)
    _log_audit("workspace_update", f"Marque blanche / config mise à jour pour {ws['name']}")
    return jsonify({"ok": True, "workspace": ws})


# ---------------- ADMIN, USERS, SECURITY, AUDIT & GDPR ----------------


@app.route("/api/admin/status", methods=["GET"])
def api_admin_status():
    auth_on = _get_setting("auth_enabled", "0") == "1"
    is_admin = (not auth_on) or (session.get("role") == "admin")
    is_sa = _is_super_admin()
    ws_id = _active_ws_id()
    users: List[Dict[str, Any]] = []
    audits: List[Dict[str, Any]] = []
    if is_admin:
        with db.get_conn() as conn:
            if is_sa:
                users = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, username, display_name, role, workspace_id, created_at FROM users ORDER BY id ASC"
                    ).fetchall()
                ]
                audits = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM audit_logs ORDER BY id DESC LIMIT 60"
                    ).fetchall()
                ]
            else:
                users = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, username, display_name, role, workspace_id, created_at FROM users WHERE workspace_id = ? ORDER BY id ASC",
                        (ws_id,),
                    ).fetchall()
                ]
                audits = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM audit_logs WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 60",
                        (ws_id,),
                    ).fetchall()
                ]
    ws_cur = db.get_workspace(ws_id)
    ws_slug = (ws_cur.get("slug") or "").strip()
    ws_login_url = (
        f"{_public_base_url(ws_id)}/app/{ws_slug}/login"
        if ws_id > 1 and ws_slug
        else f"{_public_base_url(1)}/login"
    )
    return jsonify({
        "auth_enabled": auth_on,
        "is_super_admin": is_sa,
        "workspace_id": ws_id,
        "workspace_slug": ws_slug,
        "login_url": ws_login_url,
        "current_user": {
            "username": session.get("username") or "local",
            "display_name": session.get("display_name") or "Mode Local",
            "role": session.get("role") or "admin",
        },
        "users": users,
        "audits": audits,
    })


@app.route("/api/admin/users", methods=["POST"])
def api_admin_add_user():
    data = request.get_json(force=True, silent=True) or {}
    username = (data.get("username") or "").strip().lower()
    display_name = (data.get("display_name") or username).strip()
    role = (data.get("role") or "commercial").strip().lower()
    password = data.get("password") or ""
    if role not in ("admin", "commercial", "viewer"):
        role = "commercial"
    if not username or len(password) < 6:
        return jsonify({"error": "Identifiant requis et mot de passe de 6 caractères minimum."}), 400
    ws_id = _active_ws_id()
    now = datetime.now().isoformat(timespec="seconds")
    try:
        with db.get_conn() as conn:
            dup = conn.execute(
                "SELECT 1 FROM users WHERE COALESCE(workspace_id, 1) = ? AND LOWER(username) = ?",
                (ws_id, username),
            ).fetchone()
            if dup:
                return jsonify({"error": "Cet identifiant existe déjà dans votre espace."}), 400
            conn.execute(
                "INSERT INTO users (username, display_name, role, password_hash, workspace_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (username, display_name, role, _hash_password(password), ws_id, now),
            )
        _log_audit("user_create", f"Utilisateur créé : {username} ({role}, WS#{ws_id})")
        return jsonify({"ok": True}), 201
    except Exception:
        return jsonify({"error": "Cet identifiant existe déjà dans votre espace."}), 400


@app.route("/api/admin/users/<int:uid>", methods=["DELETE"])
def api_admin_del_user(uid: int):
    if session.get("user_id") and int(session.get("user_id")) == int(uid):
        return jsonify({"error": "Vous ne pouvez pas supprimer votre propre compte."}), 400
    with db.get_conn() as conn:
        target = conn.execute("SELECT id, workspace_id FROM users WHERE id = ?", (uid,)).fetchone()
        if not target:
            return jsonify({"error": "Utilisateur introuvable."}), 404
        if not _is_super_admin() and int(target["workspace_id"] or 1) != _active_ws_id():
            return jsonify({"error": "Action non autorisée sur un autre espace."}), 403
        conn.execute("DELETE FROM users WHERE id = ?", (uid,))
    _log_audit("user_delete", f"Utilisateur #{uid} supprimé")
    return jsonify({"ok": True})


@app.route("/api/admin/me/password", methods=["POST"])
def api_admin_change_my_password():
    uid = session.get("user_id")
    if not uid:
        return jsonify({"error": "Authentification requise."}), 401
    data = request.get_json(force=True, silent=True) or {}
    cur_pwd = data.get("current_password") or ""
    new_pwd = data.get("new_password") or ""
    if len(new_pwd) < 6:
        return jsonify({"error": "Le nouveau mot de passe doit contenir au moins 6 caractères."}), 400
    with db.get_conn() as conn:
        u = conn.execute("SELECT id, username, workspace_id, password_hash FROM users WHERE id = ?", (int(uid),)).fetchone()
        if not u or not _verify_password(cur_pwd, u["password_hash"]):
            return jsonify({"error": "Mot de passe actuel incorrect."}), 400
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (_hash_password(new_pwd), int(uid)))
    _log_audit("password_change", f"Mot de passe modifié par {u['username']}", workspace_id=int(u["workspace_id"] or 1))
    return jsonify({"ok": True})


@app.route("/api/admin/users/<int:uid>/reset-password", methods=["POST"])
def api_admin_reset_user_password(uid: int):
    data = request.get_json(force=True, silent=True) or {}
    new_pwd = data.get("new_password") or ""
    if len(new_pwd) < 6:
        return jsonify({"error": "Le nouveau mot de passe doit contenir au moins 6 caractères."}), 400
    with db.get_conn() as conn:
        target = conn.execute("SELECT id, username, workspace_id FROM users WHERE id = ?", (int(uid),)).fetchone()
        if not target:
            return jsonify({"error": "Utilisateur introuvable."}), 404
        target_ws = int(target["workspace_id"] or 1)
        if not _is_super_admin() and target_ws != _active_ws_id():
            return jsonify({"error": "Action non autorisée sur un autre espace."}), 403
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (_hash_password(new_pwd), int(uid)))
    _log_audit("password_reset", f"Mot de passe réinitialisé pour {target['username']} (WS#{target_ws})", workspace_id=target_ws)
    return jsonify({"ok": True, "username": target["username"]})


@app.route("/api/admin/auth-toggle", methods=["POST"])
def api_admin_auth_toggle():
    guard = _require_super_admin()
    if guard:
        return guard
    data = request.get_json(force=True, silent=True) or {}
    enable = bool(data.get("enabled"))
    if enable:
        with db.get_conn() as conn:
            admins = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
        if admins == 0:
            return jsonify({"error": "Créez d'abord au moins un compte Administrateur avant d'activer la protection."}), 400
    _set_setting("auth_enabled", "1" if enable else "0")
    _log_audit("auth_toggle", f"Protection par mot de passe : {'activée' if enable else 'désactivée'}")
    return jsonify({"auth_enabled": enable})


@app.route("/api/gdpr/export", methods=["GET"])
def api_gdpr_export():
    ws_id = _active_ws_id()
    em = (request.args.get("email") or "").strip().lower()
    if not em:
        return jsonify({"error": "Adresse email requise."}), 400
    with db.get_conn() as conn:
        c = conn.execute(
            "SELECT * FROM contacts WHERE LOWER(email) = ? AND COALESCE(workspace_id, 1) = ?",
            (em, ws_id),
        ).fetchone()
        if not c:
            return jsonify({"error": "Aucun contact trouvé pour cette adresse."}), 404
        cid = c["id"]
        activities = [dict(r) for r in conn.execute("SELECT * FROM contact_activities WHERE contact_id = ?", (cid,)).fetchall()]
        tasks = [dict(r) for r in conn.execute("SELECT * FROM contact_tasks WHERE contact_id = ?", (cid,)).fetchall()]
        emails = [dict(r) for r in conn.execute("SELECT subject, status, sent_at, opened_count FROM email_logs WHERE contact_id = ?", (cid,)).fetchall()]
    dossier = {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "contact": dict(c),
        "activities": activities,
        "tasks": tasks,
        "email_history": emails,
    }
    _log_audit("gdpr_export", f"Export RGPD pour {em}")
    return Response(
        json.dumps(dossier, ensure_ascii=False, indent=2),
        mimetype="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="gdpr_{em}.json"'},
    )


@app.route("/api/gdpr/forget", methods=["POST"])
def api_gdpr_forget():
    ws_id = _active_ws_id()
    data = request.get_json(silent=True) or {}
    em = (data.get("email") or "").strip().lower()
    if not em:
        return jsonify({"error": "Adresse email requise."}), 400
    em_hash = hashlib.sha256(em.encode("utf-8")).hexdigest()[:12]
    with db.get_conn() as conn:
        c = conn.execute(
            "SELECT id, phone FROM contacts WHERE LOWER(email) = ? AND COALESCE(workspace_id, 1) = ?",
            (em, ws_id),
        ).fetchone()
        if not c:
            return jsonify({"error": "Aucun contact trouvé pour cette adresse."}), 404
        cid = c["id"]
        phone = (c["phone"] or "").strip()
        conn.execute("DELETE FROM contact_activities WHERE contact_id = ?", (cid,))
        conn.execute("DELETE FROM contact_tasks WHERE contact_id = ?", (cid,))
        conn.execute("DELETE FROM sequence_enrollments WHERE contact_id = ?", (cid,))
        conn.execute("DELETE FROM click_events WHERE contact_id = ?", (cid,))
        conn.execute("DELETE FROM wa_broadcast_recipients WHERE contact_id = ?", (cid,))
        conn.execute(
            "UPDATE email_logs SET email = '[effacé RGPD]' WHERE contact_id = ? OR LOWER(email) = ?",
            (cid, em),
        )
        conn.execute(
            "DELETE FROM form_submissions WHERE contact_id = ? OR LOWER(email) = ?",
            (cid, em),
        )
        conn.execute(
            "UPDATE student_payments SET student_name = '[effacé RGPD]', student_email = '', student_phone = '', notes = '' WHERE contact_id = ? OR LOWER(student_email) = ?",
            (cid, em),
        )
        conn.execute(
            "DELETE FROM appointments WHERE contact_id = ? OR LOWER(email) = ?",
            (cid, em),
        )
        conn.execute("DELETE FROM whatsapp_messages WHERE contact_id = ?", (cid,))
        conn.execute("DELETE FROM whatsapp_contacts WHERE contact_id = ?", (cid,))
        if phone:
            conn.execute("DELETE FROM whatsapp_messages WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM whatsapp_contacts WHERE phone = ?", (phone,))
        conn.execute("DELETE FROM contacts WHERE id = ?", (cid,))
    _log_audit("gdpr_forget", f"Droit à l'oubli appliqué (sha256:{em_hash})")
    return jsonify({"ok": True, "erased_hash": em_hash})


# ---------------- PACK CONVERSION: WHATSAPP, CLICK TRACKING & LEAD FORMS ----------------


@app.route("/api/whatsapp/templates", methods=["GET"])
def api_wa_templates():
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM whatsapp_templates WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
    return jsonify({"items": rows})


@app.route("/api/whatsapp/templates", methods=["POST"])
def api_wa_create_template():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    body = (data.get("body") or "").strip()
    if not name or not body:
        return jsonify({"error": "Nom et message requis."}), 400
    ws_id = _active_ws_id()
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO whatsapp_templates (workspace_id, name, body, created_at) VALUES (?, ?, ?, ?)",
            (ws_id, name, body, now),
        )
    return jsonify({"ok": True}), 201


@app.route("/api/whatsapp/templates/<int:tid>", methods=["DELETE"])
def api_wa_delete_template(tid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        conn.execute("DELETE FROM whatsapp_templates WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (tid, ws_id))
    return jsonify({"ok": True})


@app.route("/api/whatsapp/log", methods=["POST"])
def api_wa_log():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    cid = int(data.get("contact_id"))
    if not _record_in_workspace("contacts", cid, ws_id):
        return jsonify({"error": "Contact introuvable."}), 404
    preview = (data.get("message") or "Message WhatsApp envoyé").strip()[:220]
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'whatsapp', ?, ?)",
            (cid, f"💬 WhatsApp : {preview}", now),
        )
        conn.execute(
            """
            UPDATE contacts SET
                status = CASE WHEN status = 'new' THEN 'contacted' ELSE status END,
                last_contacted_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now, now, cid),
        )
    return jsonify({"ok": True})


# ---------------- INTERNAL WHATSAPP BRIDGE & INBOX ----------------

@app.route("/api/wa-bridge/webhook", methods=["POST"])
def api_wa_bridge_webhook():
    expected = db.get_wa_bridge_secret()
    provided = request.headers.get("X-WA-Bridge-Secret") or ""
    if expected and (not provided or not hmac.compare_digest(provided, expected)):
        return jsonify({"error": "Signature bridge invalide."}), 401
    payload = request.get_json(silent=True) or {}
    try:
        ws_id = max(1, int(request.args.get("ws") or payload.get("workspace_id") or 1))
    except (TypeError, ValueError):
        ws_id = 1
    res = wa_client.process_webhook_event(payload, workspace_id=ws_id)
    return jsonify(res)


@app.route("/api/wa/status", methods=["GET"])
def api_wa_status():
    ws_id = _active_ws_id()
    st = wa_client.bridge_get("/status", workspace_id=ws_id)
    with db.get_conn() as conn:
        db_contacts = conn.execute("SELECT COUNT(*) FROM whatsapp_contacts WHERE COALESCE(workspace_id, 1) = ?", (ws_id,)).fetchone()[0]
        db_messages = conn.execute("SELECT COUNT(*) FROM whatsapp_messages WHERE COALESCE(workspace_id, 1) = ?", (ws_id,)).fetchone()[0]
    st["db_counts"] = {"contacts": db_contacts, "messages": db_messages}
    st["workspace_id"] = ws_id
    return jsonify(st)


@app.route("/api/wa/groups", methods=["GET"])
def api_wa_groups():
    res = wa_client.list_groups(workspace_id=_active_ws_id())
    if not res.get("ok"):
        return jsonify({"error": res.get("error") or "Impossible de charger les groupes WhatsApp.", "items": []}), 400
    return jsonify(res)


@app.route("/api/wa/groups/import", methods=["POST"])
def api_wa_groups_import():
    data = request.get_json(silent=True) or {}
    subject = (data.get("subject") or "Groupe WhatsApp").strip()
    participants = data.get("participants") or []
    tag = (data.get("tag") or "").strip()
    ws_id = _current_workspace_id()
    if not participants:
        return jsonify({"error": "Aucun membre exploitable dans ce groupe."}), 400
    res = wa_client.import_group_members_to_crm(
        group_subject=subject,
        participants=participants,
        tag=tag,
        workspace_id=ws_id,
    )
    return jsonify(res)


@app.route("/api/wa/send-media", methods=["POST"])
def api_wa_send_media():
    import base64
    f = request.files.get("file")
    phone = (request.form.get("phone") or "").strip()
    jid = (request.form.get("jid") or "").strip()
    caption = (request.form.get("caption") or "").strip()
    if not f or not (phone or jid):
        return jsonify({"error": "Fichier et destinataire WhatsApp requis."}), 400
    norm_phone = wa_client.format_plus_phone(phone) if phone else ""
    if norm_phone and jid and not jid.endswith(("@g.us", "@lid")):
        jid = wa_client.phone_to_jid(norm_phone)
    elif jid and not jid.endswith(("@g.us", "@lid")):
        jid = wa_client.phone_to_jid(jid.split("@")[0])
    phone = norm_phone or phone
    fname = os.path.basename(f.filename or "fichier")
    ext = os.path.splitext(fname)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".pdf", ".docx", ".xlsx", ".csv", ".txt"):
        return jsonify({"error": f"Format de fichier non autorisé ({ext}). Formats acceptés : JPG, PNG, PDF, DOCX, XLSX."}), 400
    raw = f.read()
    if len(raw) > 10 * 1024 * 1024:
        return jsonify({"error": "Fichier trop volumineux pour WhatsApp (max 10 Mo)."}), 413
    b64 = base64.b64encode(raw).decode("ascii")
    res = wa_client.bridge_post(
        "/send-media",
        {
            "phone": phone,
            "jid": jid,
            "caption": caption,
            "filename": fname,
            "mimetype": f.mimetype or "application/octet-stream",
            "base64": b64,
        },
        timeout=30.0,
        workspace_id=_active_ws_id(),
    )
    if not res.get("ok"):
        return jsonify({"error": res.get("error") or "Échec d'envoi du fichier WhatsApp."}), 400
    return jsonify(res)


@app.route("/api/wa/connect", methods=["POST"])
def api_wa_connect():
    data = request.get_json(force=True, silent=True) or {}
    if data.get("reset") is True and _get_setting("auth_enabled", "0") == "1" and session.get("role") != "admin":
        return jsonify({"error": "Seul un administrateur peut réinitialiser la session WhatsApp officielle."}), 403
    res = wa_client.bridge_post("/connect", data, workspace_id=_active_ws_id())
    return jsonify(res)


@app.route("/api/wa/pairing-code", methods=["POST"])
def api_wa_pairing_code():
    data = request.get_json(force=True, silent=True) or {}
    if data.get("reset") is True and _get_setting("auth_enabled", "0") == "1" and session.get("role") != "admin":
        return jsonify({"ok": False, "error": "Seul un administrateur peut réinitialiser la session WhatsApp officielle."}), 403
    digits = wa_client.normalize_digits(data.get("phone") or "")
    if len(digits) < 8 or len(digits) > 15:
        return jsonify({
            "ok": False,
            "error": "Numéro WhatsApp invalide. Indiquez l'indicatif pays + le numéro (ex: +228 90 12 34 56).",
        }), 400
    res = wa_client.bridge_post(
        "/pairing-code",
        {"phone": f"+{digits}", "reset": bool(data.get("reset"))},
        timeout=32.0,
        workspace_id=_active_ws_id(),
    )
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/wa/logout", methods=["POST"])
def api_wa_logout():
    if _get_setting("auth_enabled", "0") == "1" and session.get("role") != "admin":
        return jsonify({"error": "Seul un administrateur peut déconnecter le numéro WhatsApp officiel."}), 403
    res = wa_client.bridge_post("/logout", workspace_id=_active_ws_id())
    return jsonify(res)


@app.route("/api/wa/sync", methods=["POST"])
def api_wa_sync():
    ws_id = _active_ws_id()
    res = wa_client.bridge_post("/sync", timeout=30.0, workspace_id=ws_id)
    if res.get("ok") and not res.get("webhookOk"):
        p_contacts = res.pop("payload_contacts", None) or []
        p_messages = res.pop("payload_messages", None) or []
        if p_contacts or p_messages:
            direct = wa_client.process_webhook_event(
                {"event": "history_sync", "contacts": p_contacts, "messages": p_messages},
                workspace_id=ws_id,
            )
            res["direct_ingested"] = direct
    res.pop("payload_contacts", None)
    res.pop("payload_messages", None)
    return jsonify(res)


@app.route("/api/wa/import-contacts", methods=["POST"])
def api_wa_import_contacts():
    data = request.get_json(silent=True) or {}
    ws_id = _active_ws_id()
    only_with_msgs = bool(data.get("only_with_messages", False))
    res = wa_client.import_wa_contacts_to_crm(workspace_id=ws_id, only_with_messages=only_with_msgs)
    return jsonify(res)


@app.route("/api/wa/conversations", methods=["GET"])
def api_wa_conversations():
    q = (request.args.get("q") or "").strip()
    items = wa_client.list_conversations(search=q, workspace_id=_active_ws_id())
    return jsonify({"items": items})


@app.route("/api/wa/messages", methods=["GET"])
def api_wa_messages():
    phone = (request.args.get("phone") or "").strip()
    jid = (request.args.get("jid") or "").strip()
    cid_raw = request.args.get("contact_id")
    cid = int(cid_raw) if cid_raw and cid_raw.isdigit() else None
    items = wa_client.list_messages(phone=phone, jid=jid, contact_id=cid, workspace_id=_active_ws_id())
    return jsonify({"items": items})


@app.route("/api/wa/send", methods=["POST"])
def api_wa_send():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    text = (data.get("text") or "").strip()
    phone = (data.get("phone") or "").strip()
    jid = (data.get("jid") or "").strip()
    cid = data.get("contact_id")
    if cid is not None and not phone and not jid:
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT phone FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(cid), ws_id),
            ).fetchone()
            if row:
                phone = row["phone"]
    if not text or (not phone and not jid):
        return jsonify({"error": "Numéro de téléphone et message requis."}), 400

    norm_phone = wa_client.format_plus_phone(phone) if phone else ""
    if norm_phone and jid and not jid.endswith(("@g.us", "@lid")):
        jid = wa_client.phone_to_jid(norm_phone)
    elif jid and not jid.endswith(("@g.us", "@lid")):
        jid = wa_client.phone_to_jid(jid.split("@")[0])
    elif norm_phone and not jid:
        jid = wa_client.phone_to_jid(norm_phone)
    phone = norm_phone or phone

    res = wa_client.bridge_post("/send", {"phone": phone, "jid": jid, "text": text}, workspace_id=_active_ws_id())
    if not res.get("ok"):
        return jsonify({"error": res.get("error") or "Échec de l'envoi WhatsApp."}), 400
    return jsonify(res)


# ---------------- WHATSAPP BROADCASTS & AUTO-WELCOME ----------------

@app.route("/api/wa/auto-welcome", methods=["GET", "POST"])
def api_wa_auto_welcome():
    ws_id = _active_ws_id()
    if request.method == "POST":
        if _get_setting("auth_enabled", "0") == "1" and session.get("role") != "admin":
            return jsonify({"error": "Seul un administrateur peut modifier le message de bienvenue automatique."}), 403
        data = request.get_json(force=True, silent=True) or {}
        cfg = wa_broadcast.save_auto_welcome_config(
            bool(data.get("enabled", True)),
            data.get("template") or "",
            workspace_id=ws_id,
        )
        return jsonify(cfg)
    return jsonify(wa_broadcast.get_auto_welcome_config(workspace_id=ws_id))


@app.route("/api/wa/broadcasts", methods=["GET"])
def api_wa_broadcasts_list():
    return jsonify({"items": wa_broadcast.list_broadcasts(_active_ws_id())})


@app.route("/api/wa/broadcasts/tags", methods=["GET"])
def api_wa_broadcasts_tags():
    return jsonify({"items": wa_broadcast.list_wa_tags(_active_ws_id())})


@app.route("/api/wa/broadcasts/preview", methods=["POST"])
def api_wa_broadcasts_preview():
    filters = request.get_json(force=True, silent=True) or {}
    if not filters.get("workspace_id"):
        filters["workspace_id"] = _active_ws_id()
    res = wa_broadcast.query_audience_detailed(filters)
    return jsonify({
        "count": res["count"],
        "total_matching": res["total_matching"],
        "truncated": res["truncated"],
        "limit": res["limit"],
        "items": res["items"],
        "sample": res["items"][:8],
    })


@app.route("/api/wa/broadcasts", methods=["POST"])
def api_wa_broadcasts_create():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    tpl = (data.get("message_tpl") or "").strip()
    if not tpl:
        return jsonify({"error": "Message de campagne requis."}), 400
    ws_id = _active_ws_id()
    filters = dict(data.get("filters") or {})
    if not filters.get("workspace_id"):
        filters["workspace_id"] = ws_id
    res = wa_broadcast.create_and_start_broadcast(
        name=name,
        message_tpl=tpl,
        filters=filters,
        delay_min=int(data.get("delay_min_sec") or 18),
        delay_max=int(data.get("delay_max_sec") or 40),
        media_url=(data.get("media_url") or filters.get("media_url") or "").strip(),
        workspace_id=ws_id,
    )
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


@app.route("/api/wa/broadcasts/<int:bid>/recipients", methods=["GET"])
def api_wa_broadcast_recipients(bid: int):
    return jsonify({"items": wa_broadcast.list_broadcast_recipients(bid, workspace_id=_active_ws_id())})


@app.route("/api/wa/broadcasts/<int:bid>/stop", methods=["POST"])
def api_wa_broadcasts_stop(bid: int):
    res = wa_broadcast.stop_broadcast(bid, workspace_id=_active_ws_id())
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/wa/broadcasts/<int:bid>/resume", methods=["POST"])
def api_wa_broadcasts_resume(bid: int):
    res = wa_broadcast.resume_broadcast(bid, workspace_id=_active_ws_id())
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


# ---------------- FACEBOOK (MESSENGER + LEAD ADS) & TIKTOK ----------------

@app.route("/api/social/config", methods=["GET"])
def api_social_config_get():
    ws_id = _active_ws_id()
    base = _public_base_url(ws_id)
    fb = social_hub.get_channel_config("facebook", workspace_id=ws_id)
    tt = social_hub.get_channel_config("tiktok", workspace_id=ws_id)
    sfx = f"?ws={ws_id}" if ws_id > 1 else ""
    fb["webhook_url"] = f"{base}/webhooks/facebook{sfx}"
    tt["webhook_url"] = f"{base}/webhooks/tiktok{sfx}"
    return jsonify({"facebook": fb, "tiktok": tt})


@app.route("/api/social/config/<platform>", methods=["POST"])
def api_social_config_save(platform: str):
    if platform not in ("facebook", "tiktok"):
        return jsonify({"error": "Plateforme invalide"}), 400
    data = request.get_json(force=True, silent=True) or {}
    cfg = social_hub.save_channel_config(platform, data, workspace_id=_active_ws_id())
    return jsonify({"ok": True, "config": cfg})


@app.route("/webhooks/facebook", methods=["GET", "POST"])
def webhook_facebook():
    if request.method == "GET":
        mode = request.args.get("hub.mode")
        token = request.args.get("hub.verify_token") or ""
        challenge = request.args.get("hub.challenge", "")
        cfg = social_hub.get_channel_config("facebook")
        expected_tok = cfg.get("verify_token") or ""
        if mode == "subscribe" and token and expected_tok and hmac.compare_digest(token, expected_tok):
            return Response(challenge, status=200, mimetype="text/plain")
        return Response("Forbidden", status=403)
    fb_app_secret = os.environ.get("FB_APP_SECRET", "").strip()
    if fb_app_secret:
        sig_header = request.headers.get("X-Hub-Signature-256") or ""
        expected_sig = "sha256=" + hmac.new(fb_app_secret.encode("utf-8"), request.get_data(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig_header, expected_sig):
            return jsonify({"error": "Signature Meta invalide."}), 403
    payload = request.get_json(silent=True) or {}
    return jsonify(social_hub.process_facebook_webhook(payload))


@app.route("/webhooks/tiktok", methods=["GET", "POST"])
def webhook_tiktok():
    if request.method == "GET":
        challenge = request.args.get("challenge") or request.args.get("hub.challenge") or "ok"
        return Response(challenge, status=200, mimetype="text/plain")
    payload = request.get_json(silent=True) or {}
    return jsonify(social_hub.process_tiktok_webhook(payload))


@app.route("/api/social/conversations", methods=["GET"])
def api_social_conversations():
    platform = (request.args.get("platform") or "").strip()
    return jsonify({"items": social_hub.list_social_conversations(platform, workspace_id=_active_ws_id())})


@app.route("/api/social/messages", methods=["GET"])
def api_social_messages():
    platform = (request.args.get("platform") or "facebook").strip()
    sender_id = (request.args.get("sender_id") or "").strip()
    return jsonify({"items": social_hub.list_social_messages(platform, sender_id, workspace_id=_active_ws_id())})


@app.route("/api/social/send", methods=["POST"])
def api_social_send():
    data = request.get_json(force=True, silent=True) or {}
    sender_id = (data.get("sender_id") or "").strip()
    text = (data.get("text") or "").strip()
    if not sender_id or not text:
        return jsonify({"error": "Destinataire et message requis."}), 400
    res = social_hub.send_facebook_messenger_reply(sender_id, text, workspace_id=_active_ws_id())
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


@app.route("/api/social/convert", methods=["POST"])
def api_social_convert():
    data = request.get_json(force=True, silent=True) or {}
    res = social_hub.convert_social_sender_to_crm(
        platform=data.get("platform") or "facebook",
        sender_id=data.get("sender_id") or "",
        phone=data.get("phone") or "",
        email=data.get("email") or "",
        full_name=data.get("full_name") or "",
        workspace_id=_active_ws_id(),
    )
    return jsonify(res)


@app.route("/api/social/import-csv/<platform>", methods=["POST"])
def api_social_import_csv(platform: str):
    if platform not in ("facebook", "tiktok"):
        return jsonify({"error": "Plateforme invalide"}), 400
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "Fichier CSV requis."}), 400
    tag = (request.form.get("tag") or "").strip()
    ws_id = int(request.form.get("workspace_id") or 1)
    res = social_hub.import_social_leads_csv(platform, f.read(), tag=tag, workspace_id=ws_id)
    return jsonify(res)


_SOCIAL_TPL_CHANNELS = {
    "linkedin",
    "linkedin_dm",
    "facebook",
    "wa_status",
    "instagram",
    "tiktok",
    "sms",
    "phone_script",
    "other",
}


@app.route("/api/social/templates", methods=["GET"])
def api_social_templates_list():
    ws_id = _active_ws_id()
    channel = (request.args.get("channel") or "").strip().lower()
    q = (request.args.get("q") or "").strip()
    sql = "SELECT * FROM social_post_templates WHERE COALESCE(workspace_id, 1) = ?"
    params: List[Any] = [ws_id]
    if channel and channel != "all":
        sql += " AND channel = ?"
        params.append(channel)
    if q:
        like = f"%{q}%"
        sql += " AND (title LIKE ? OR body LIKE ? OR category LIKE ? OR hashtags LIKE ?)"
        params.extend([like, like, like, like])
    sql += " ORDER BY id DESC"
    with db.get_conn() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    return jsonify({"items": rows})


@app.route("/api/social/templates", methods=["POST"])
def api_social_templates_create():
    data = request.get_json(force=True, silent=True) or {}
    channel = (data.get("channel") or "").strip().lower()
    category = (data.get("category") or "Campagne").strip()[:120]
    title = (data.get("title") or "").strip()[:200]
    body = (data.get("body") or "").strip()
    cta_url = (data.get("cta_url") or "").strip()[:500]
    hashtags = (data.get("hashtags") or "").strip()[:500]
    if channel not in _SOCIAL_TPL_CHANNELS:
        return jsonify({"error": "Canal invalide."}), 400
    if not title or not body:
        return jsonify({"error": "Titre et contenu requis."}), 400
    ws_id = _active_ws_id()
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO social_post_templates (workspace_id, channel, category, title, body, cta_url, hashtags, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ws_id, channel, category, title, body, cta_url, hashtags, now, now),
        )
        item = dict(conn.execute("SELECT * FROM social_post_templates WHERE id = ?", (cur.lastrowid,)).fetchone())
    return jsonify({"ok": True, "item": item}), 201


@app.route("/api/social/templates/<int:tid>", methods=["PUT"])
def api_social_templates_update(tid: int):
    data = request.get_json(force=True, silent=True) or {}
    channel = (data.get("channel") or "").strip().lower()
    category = (data.get("category") or "Campagne").strip()[:120]
    title = (data.get("title") or "").strip()[:200]
    body = (data.get("body") or "").strip()
    cta_url = (data.get("cta_url") or "").strip()[:500]
    hashtags = (data.get("hashtags") or "").strip()[:500]
    if channel not in _SOCIAL_TPL_CHANNELS:
        return jsonify({"error": "Canal invalide."}), 400
    if not title or not body:
        return jsonify({"error": "Titre et contenu requis."}), 400
    ws_id = _active_ws_id()
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE social_post_templates
            SET channel = ?, category = ?, title = ?, body = ?, cta_url = ?, hashtags = ?, updated_at = ?
            WHERE id = ? AND COALESCE(workspace_id, 1) = ?
            """,
            (channel, category, title, body, cta_url, hashtags, now, tid, ws_id),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "Modèle introuvable."}), 404
        item = dict(conn.execute("SELECT * FROM social_post_templates WHERE id = ?", (tid,)).fetchone())
    return jsonify({"ok": True, "item": item})


@app.route("/api/social/templates/<int:tid>", methods=["DELETE"])
def api_social_templates_delete(tid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        conn.execute("DELETE FROM social_post_templates WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (tid, ws_id))
    return jsonify({"ok": True})


# ---------------- STUDENT PAYMENTS & RECEIPTS (TMONEY / FLOOZ / CASH) ----------------

@app.route("/api/payments", methods=["GET"])
def api_payments_list():
    q = (request.args.get("q") or "").strip()
    ws_id = int(request.args.get("workspace_id") or 1)
    return jsonify(payments_hub.list_payments(search=q, workspace_id=ws_id))


@app.route("/api/payments/registrations", methods=["GET"])
def api_payments_registrations():
    import re as _re
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT fs.id, fs.form_id, fs.contact_id, fs.dossier_num, fs.full_name, fs.email, fs.phone,
                   fs.session_choice, fs.level_choice, fs.payment_plan, fs.payment_method,
                   fs.payment_ref, fs.submitted_at,
                   lf.title AS form_title, lf.config_json AS form_config_json
            FROM form_submissions fs
            LEFT JOIN lead_forms lf ON lf.id = fs.form_id
            WHERE COALESCE(lf.workspace_id, 1) = ?
            ORDER BY fs.id DESC
            LIMIT 200
            """,
            (ws_id,),
        ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        total_fee_num = 0
        try:
            fcfg = json.loads(d.pop("form_config_json", None) or "{}")
        except Exception:
            fcfg = {}
        fee_str = str(fcfg.get("total_fee") or fcfg.get("tuition_fee") or d.get("payment_plan") or "")
        digits = _re.sub(r"[^\d]", "", fee_str)
        if digits:
            try:
                total_fee_num = int(digits)
            except ValueError:
                total_fee_num = 0
        d["suggested_fee"] = total_fee_num
        d["course_name"] = d.get("form_title") or "Formation Intensive"
        items.append(d)
    return jsonify({"items": items})


@app.route("/api/payments", methods=["POST"])
def api_payments_create():
    data = request.get_json(force=True, silent=True) or {}
    data["workspace_id"] = _active_ws_id()
    res = payments_hub.create_payment(data)
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


@app.route("/api/payments/<int:pid>", methods=["DELETE"])
def api_payments_delete(pid: int):
    if not _record_in_workspace("student_payments", pid, _active_ws_id()):
        return jsonify({"error": "Paiement introuvable."}), 404
    return jsonify(payments_hub.delete_payment(pid))


@app.route("/api/payments/<int:pid>/assign-rep", methods=["POST"])
def api_payments_assign_rep(pid: int):
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = payments_hub.assign_payment_rep(pid, data.get("rep_username") or "", ws_id)
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("payment_rep_assigned", f"Paiement #{pid} attribué à {res.get('rep_username') or 'Non assigné'}")
    return jsonify(res)


@app.route("/api/payments/unpaid", methods=["GET"])
def api_payments_unpaid():
    ws_id = int(request.args.get("workspace_id") or _current_workspace_id())
    return jsonify({"items": payments_hub.list_unpaid_balances(workspace_id=ws_id)})


@app.route("/api/payments/remind-whatsapp", methods=["POST"])
def api_payments_remind_wa():
    data = request.get_json(silent=True) or {}
    res = payments_hub.send_unpaid_reminder_wa(
        student_name=data.get("student_name") or "",
        phone=data.get("phone") or "",
        course_name=data.get("course_name") or "",
        remaining_balance=float(data.get("remaining_balance") or 0),
        workspace_id=_current_workspace_id(),
    )
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


@app.route("/api/payments/export", methods=["GET"])
def api_payments_export():
    ws_id = int(request.args.get("workspace_id") or _current_workspace_id())
    month = (request.args.get("month") or "").strip()
    raw_xlsx = payments_hub.export_cashbook_xlsx(workspace_id=ws_id, month=month)
    fname = f"journal_caisse_{month or datetime.now().strftime('%Y%m%d')}.xlsx"
    return Response(
        raw_xlsx,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.route("/receipt/<int:pid>", methods=["GET"])
def view_payment_receipt(pid: int):
    data = payments_hub.get_receipt_data(pid)
    if not data:
        return "Reçu introuvable", 404
    pay = data.get("payment") or {}
    if not _can_view_protected_doc(int(pay.get("workspace_id") or 1), pay.get("access_token") or ""):
        return "Lien de reçu sécurisé requis (jeton manquant ou invalide).", 403
    return render_template("receipt.html", **data)


@app.route("/api/payments/<int:pid>/send-whatsapp", methods=["POST"])
def api_payment_send_wa(pid: int):
    ws_id = _active_ws_id()
    if not _record_in_workspace("student_payments", pid, ws_id):
        return jsonify({"error": "Paiement introuvable."}), 404
    data = payments_hub.get_receipt_data(pid)
    tok = ((data or {}).get("payment") or {}).get("access_token") or ""
    url = f"{_public_base_url(ws_id)}/receipt/{pid}" + (f"?t={tok}" if tok else "")
    res = payments_hub.send_receipt_via_whatsapp(pid, url)
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


# ---------------- LOCAL RADAR (OPENSTREETMAP FREE + GOOGLE MAPS) ----------------

@app.route("/api/radar/config", methods=["GET", "POST"])
def api_radar_config():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        local_radar.save_gmaps_key(data.get("google_maps_api_key") or "", workspace_id=ws_id)
        return jsonify({"ok": True, "has_gmaps_key": bool(local_radar.get_gmaps_key(workspace_id=ws_id))})
    return jsonify({"has_gmaps_key": bool(local_radar.get_gmaps_key(workspace_id=ws_id))})


@app.route("/api/radar/search", methods=["POST"])
def api_radar_search():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    keyword = (data.get("keyword") or "hotel").strip()
    city = (data.get("city") or "Lomé, Togo").strip()
    engine = (data.get("engine") or "osm").strip()
    enrich = bool(data.get("enrich_emails", False))
    res = local_radar.search_local_businesses(keyword=keyword, city=city, engine=engine, enrich_emails=enrich, workspace_id=ws_id)
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


@app.route("/api/radar/import", methods=["POST"])
def api_radar_import():
    data = request.get_json(force=True, silent=True) or {}
    items = data.get("items") or []
    tag = (data.get("tag") or "Radar B2B").strip()
    ws_id = int(data.get("workspace_id") or 1)
    res = local_radar.import_radar_businesses(items, tag=tag, workspace_id=ws_id)
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


# ---------------- GOAFRICAONLINE AFRICA PREMIUM B2B DIRECTORY ----------------


@app.route("/api/goafrica/countries", methods=["GET"])
def api_goafrica_countries():
    return jsonify({"ok": True, "items": goafrica_hub.list_countries_with_counts(workspace_id=_current_workspace_id())})


@app.route("/api/goafrica/sectors", methods=["GET"])
def api_goafrica_sectors():
    ws_id = _current_workspace_id()
    cc = (request.args.get("country") or "").strip().lower()
    return jsonify({"ok": True, "items": goafrica_hub.list_sectors_with_counts(workspace_id=ws_id, country_code=cc)})


@app.route("/api/goafrica/directory", methods=["GET"])
def api_goafrica_directory():
    ws_id = _current_workspace_id()
    try:
        min_q = int(request.args.get("min_quality") or 0)
    except ValueError:
        min_q = 0
    return jsonify(
        goafrica_hub.list_directory(
            workspace_id=ws_id,
            country_code=(request.args.get("country") or "").strip().lower(),
            sector_slug=(request.args.get("sector") or "").strip(),
            q=(request.args.get("q") or "").strip(),
            has_phone=request.args.get("has_phone", "").lower() in ("1", "true", "yes"),
            has_mobile=request.args.get("has_mobile", "").lower() in ("1", "true", "yes"),
            has_email=request.args.get("has_email", "").lower() in ("1", "true", "yes"),
            min_quality=min_q,
            only_unimported=request.args.get("only_unimported", "").lower() in ("1", "true", "yes"),
            page=int(request.args.get("page") or 1),
            per_page=int(request.args.get("per_page") or 50),
        )
    )


@app.route("/api/goafrica/extract", methods=["POST"])
def api_goafrica_extract():
    data = request.get_json(force=True, silent=True) or {}
    sector_slug = (data.get("sector_slug") or "").strip()
    country_code = (data.get("country_code") or "tg").strip().lower()
    max_pages = max(1, min(3, int(data.get("max_pages") or 1)))
    enrich_profiles = bool(data.get("enrich_profiles"))
    res = goafrica_hub.extract_sector(
        sector_slug=sector_slug,
        country_code=country_code,
        max_pages=max_pages,
        enrich_profiles=enrich_profiles,
        save_to_db=True,
        workspace_id=_current_workspace_id(),
    )
    if not res.get("ok"):
        return jsonify({"error": res.get("error") or "Extraction impossible.", "errors": res.get("errors", [])}), 400
    return jsonify(res)


@app.route("/api/goafrica/enrich/<int:entry_id>", methods=["POST"])
def api_goafrica_enrich(entry_id: int):
    res = goafrica_hub.enrich_directory_company(entry_id, workspace_id=_current_workspace_id())
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 404
    return jsonify(res)


@app.route("/api/goafrica/enrich-batch", methods=["POST"])
def api_goafrica_enrich_batch():
    data = request.get_json(force=True, silent=True) or {}
    res = goafrica_hub.enrich_batch(
        workspace_id=_current_workspace_id(),
        country_code=(data.get("country_code") or "").strip().lower(),
        sector_slug=(data.get("sector_slug") or "").strip(),
        limit=int(data.get("limit") or 20),
    )
    return jsonify(res)


@app.route("/api/goafrica/sync-crm", methods=["POST"])
def api_goafrica_sync_crm():
    data = request.get_json(force=True, silent=True) or {}
    res = goafrica_hub.sync_directory_to_crm(
        workspace_id=_current_workspace_id(),
        entry_ids=data.get("entry_ids"),
        country_code=(data.get("country_code") or "").strip().lower(),
        sector_slug=(data.get("sector_slug") or "").strip(),
        only_with_email=bool(data.get("only_with_email")),
        only_premium=bool(data.get("only_premium")),
        limit=int(data.get("limit") or 300),
    )
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


# ---------------- AI SALES ASSISTANT (WHATSAPP & CRM) ----------------

@app.route("/api/ai/config", methods=["GET", "POST"])
def api_ai_config():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        cfg = ai_assistant.save_ai_config(
            data.get("provider") or "builtin",
            data.get("api_key") or "",
            data.get("business_context") or "",
            workspace_id=ws_id,
        )
        return jsonify({"ok": True, "config": cfg})
    return jsonify(ai_assistant.get_ai_config(include_secret=False, workspace_id=ws_id))


@app.route("/api/ai/suggest-wa", methods=["POST"])
def api_ai_suggest_wa():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    phone = (data.get("phone") or "").strip()
    jid = (data.get("jid") or "").strip()
    cid = data.get("contact_id")
    name = (data.get("contact_name") or "").strip()
    goal = (data.get("goal") or "repondre").strip()
    msgs = wa_client.list_messages(phone=phone, jid=jid, contact_id=int(cid) if cid else None, workspace_id=ws_id)
    ws_slug = (db.get_workspace(ws_id).get("slug") or "").strip()
    booking_url = f"{_public_base_url(ws_id)}/c/{ws_slug}/rdv" if ws_id > 1 and ws_slug else f"{_public_base_url(ws_id)}/rdv"
    res = ai_assistant.suggest_reply(contact_name=name, messages=msgs, goal=goal, booking_url=booking_url, workspace_id=ws_id)
    return jsonify(res)


@app.route("/api/ai/summarize-wa", methods=["POST"])
def api_ai_summarize_wa():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    cid = data.get("contact_id")
    phone = (data.get("phone") or "").strip()
    jid = (data.get("jid") or "").strip()
    name = (data.get("contact_name") or "").strip()
    if not cid:
        return jsonify({"error": "Contact non lié au CRM."}), 400
    if not _record_in_workspace("contacts", int(cid), ws_id):
        return jsonify({"error": "Contact introuvable."}), 404
    msgs = wa_client.list_messages(phone=phone, jid=jid, contact_id=int(cid), workspace_id=ws_id)
    res = ai_assistant.summarize_chat_to_crm(int(cid), name, msgs)
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


# ---------------- PUBLIC APPOINTMENT BOOKING (/rdv) & AGENDA ----------------

@app.route("/rdv", methods=["GET", "POST"])
def public_booking_page():
    ws_id = _public_ws_id()
    cfg = booking_hub.get_booking_settings(ws_id)
    today = datetime.now().strftime("%Y-%m-%d")
    rep_code = (request.args.get("rep") or request.form.get("rep") or "").strip()[:60]
    if request.method == "POST":
        if not _check_rate_limit("rdv", max_hits=10, window_sec=600):
            return render_template(
                "booking.html",
                workspace=cfg["workspace"],
                location=cfg["location"],
                slots=cfg["slots"],
                topics=cfg["topics"],
                today=today,
                default_date=request.form.get("appointment_date") or today,
                confirmed=False,
                rep_code=rep_code,
                error="Trop de demandes en peu de temps. Réessayez dans quelques minutes.",
            ), 429
        res = booking_hub.create_appointment({
            "full_name": request.form.get("full_name"),
            "phone": request.form.get("phone"),
            "email": request.form.get("email"),
            "topic": request.form.get("topic"),
            "mode": request.form.get("mode"),
            "appointment_date": request.form.get("appointment_date"),
            "appointment_time": request.form.get("appointment_time"),
            "notes": request.form.get("notes"),
            "rep": rep_code,
            "workspace_id": ws_id,
        })
        if not res.get("ok"):
            return render_template(
                "booking.html",
                workspace=cfg["workspace"],
                location=cfg["location"],
                slots=cfg["slots"],
                topics=cfg["topics"],
                today=today,
                default_date=request.form.get("appointment_date") or today,
                confirmed=False,
                rep_code=rep_code,
                error=res.get("error"),
            )
        return render_template(
            "booking.html",
            workspace=cfg["workspace"],
            location=cfg["location"],
            slots=cfg["slots"],
            topics=cfg["topics"],
            today=today,
            default_date=today,
            confirmed=True,
            rep_code=rep_code,
            booking_ref=res["booking_ref"],
            full_name=request.form.get("full_name"),
            appt_date=request.form.get("appointment_date"),
            appt_time=request.form.get("appointment_time"),
            mode=request.form.get("mode"),
        )
    return render_template(
        "booking.html",
        workspace=cfg["workspace"],
        location=cfg["location"],
        slots=cfg["slots"],
        topics=cfg["topics"],
        today=today,
        default_date=today,
        confirmed=False,
        rep_code=rep_code,
        error=None,
    )


@app.route("/api/booking/slots", methods=["GET"])
def api_booking_slots():
    ws_id = _public_ws_id()
    d = (request.args.get("date") or datetime.now().strftime("%Y-%m-%d")).strip()
    return jsonify({"date": d, "booked": booking_hub.get_booked_slots(d, ws_id)})


@app.route("/api/booking/settings", methods=["GET", "POST"])
def api_booking_settings():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        cfg = booking_hub.save_booking_settings(
            data.get("slots") or "",
            data.get("location") or "",
            data.get("topics") or "",
            workspace_id=ws_id,
        )
        ws_slug = (cfg.get("workspace") or {}).get("slug") or ""
        cfg["public_url"] = f"{request.host_url.rstrip('/')}/c/{ws_slug}/rdv" if ws_id > 1 and ws_slug else f"{request.host_url.rstrip('/')}/rdv"
        return jsonify(cfg)
    cfg = booking_hub.get_booking_settings(ws_id)
    cfg["public_url"] = f"{request.host_url.rstrip('/')}/rdv"
    return jsonify(cfg)


@app.route("/api/appointments", methods=["GET"])
def api_appointments_list():
    st = (request.args.get("status") or "").strip()
    return jsonify({"items": booking_hub.list_appointments(status=st, workspace_id=_active_ws_id())})


@app.route("/api/appointments/<int:aid>/status", methods=["POST"])
def api_appointment_status(aid: int):
    if not _record_in_workspace("appointments", aid, _active_ws_id()):
        return jsonify({"error": "Rendez-vous introuvable."}), 404
    data = request.get_json(force=True, silent=True) or {}
    res = booking_hub.update_appointment_status(aid, data.get("status") or "confirmed")
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


@app.route("/api/appointments/<int:aid>/remind-wa", methods=["POST"])
def api_appointment_remind_wa(aid: int):
    if not _record_in_workspace("appointments", aid, _active_ws_id()):
        return jsonify({"error": "Rendez-vous introuvable."}), 404
    res = booking_hub.send_appointment_reminder_wa(aid)
    if not res.get("ok"):
        return jsonify({"error": res.get("error")}), 400
    return jsonify(res)


@app.route("/api/call/log", methods=["POST"])
def api_call_log():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    cid = int(data.get("contact_id"))
    if not _record_in_workspace("contacts", cid, ws_id):
        return jsonify({"error": "Contact introuvable."}), 404
    phone = (data.get("phone") or "").strip()[:60]
    note = (data.get("note") or "").strip()[:220]
    content = f"Appel téléphonique vers {phone}" if phone else "Appel téléphonique lancé"
    if note:
        content = f"{content} — {note}"
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'call', ?, ?)",
            (cid, content, now),
        )
        conn.execute(
            """
            UPDATE contacts SET
                status = CASE WHEN status = 'new' THEN 'contacted' ELSE status END,
                last_contacted_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now, now, cid),
        )
    return jsonify({"ok": True})


@app.route("/api/links", methods=["GET"])
def api_list_links():
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM tracked_links WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
    base = request.host_url.rstrip("/")
    for r in rows:
        r["short_url"] = f"{base}/l/{r['code']}"
    return jsonify({"items": rows})


@app.route("/api/links", methods=["POST"])
def api_create_link():
    data = request.get_json(force=True, silent=True) or {}
    title = (data.get("title") or "").strip()
    target_url = (data.get("target_url") or "").strip()
    if not title or not target_url.startswith(("http://", "https://")):
        return jsonify({"error": "Titre et URL valide (http:// ou https://) requis."}), 400
    code = secrets.token_urlsafe(5).replace("-", "").replace("_", "")[:7]
    ws_id = _active_ws_id()
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO tracked_links (workspace_id, code, title, target_url, clicks_count, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            (ws_id, code, title, target_url, now),
        )
    return jsonify({"ok": True, "code": code, "short_url": f"{request.host_url.rstrip('/')}/l/{code}"}), 201


@app.route("/api/links/<int:lid>", methods=["DELETE"])
def api_delete_link(lid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        row = conn.execute("SELECT id FROM tracked_links WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (lid, ws_id)).fetchone()
        if not row:
            return jsonify({"error": "Lien introuvable."}), 404
        conn.execute("DELETE FROM click_events WHERE link_id = ?", (lid,))
        conn.execute("DELETE FROM tracked_links WHERE id = ?", (lid,))
    return jsonify({"ok": True})


@app.route("/l/<code>", methods=["GET"])
def public_tracked_link(code: str):
    cid_raw = request.args.get("cid")
    cid = int(cid_raw) if cid_raw and cid_raw.isdigit() else None
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        link = conn.execute("SELECT * FROM tracked_links WHERE code = ?", (code,)).fetchone()
        if not link:
            return "Lien introuvable.", 404
        conn.execute("UPDATE tracked_links SET clicks_count = clicks_count + 1 WHERE id = ?", (link["id"],))
        conn.execute(
            "INSERT INTO click_events (link_id, contact_id, clicked_at) VALUES (?, ?, ?)",
            (link["id"], cid, now),
        )
        if cid:
            conn.execute(
                """
                UPDATE contacts SET
                    lead_score = MIN(100, lead_score + 30),
                    status = CASE WHEN status IN ('new', 'contacted') THEN 'followup' ELSE status END,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, cid),
            )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'click', ?, ?)",
                (cid, f"🔥 A cliqué sur le lien tracké : {link['title']}", now),
            )
    return redirect(link["target_url"])


@app.route("/api/conversion/hot-signals", methods=["GET"])
def api_hot_signals():
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT c.id, c.email, c.full_name, c.phone, c.company, c.lead_score, c.status,
                       a.kind AS signal_kind, a.content AS signal_text, a.created_at AS signal_at
                FROM contact_activities a
                JOIN contacts c ON c.id = a.contact_id
                WHERE a.kind IN ('click', 'form_submit', 'whatsapp') AND COALESCE(c.workspace_id, 1) = ?
                ORDER BY a.id DESC
                LIMIT 40
                """,
                (ws_id,),
            ).fetchall()
        ]
        # Also include top high-score leads with phone if no signals yet
        top_ready = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, email, full_name, phone, company, country, lead_score, status
                FROM contacts
                WHERE phone != '' AND status != 'unsubscribed' AND COALESCE(workspace_id, 1) = ?
                ORDER BY lead_score DESC, updated_at DESC
                LIMIT 40
                """,
                (ws_id,),
            ).fetchall()
        ]
    return jsonify({"signals": rows, "whatsapp_ready": top_ready})


@app.route("/api/forms", methods=["GET"])
def api_list_forms():
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM lead_forms WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
    base = request.host_url.rstrip("/")
    for r in rows:
        r["public_url"] = f"{base}/f/{r['slug']}"
        try:
            r["config"] = json.loads(r.get("config_json") or "{}")
        except Exception:
            r["config"] = {}
    return jsonify({"items": rows})


@app.route("/api/forms", methods=["POST"])
def api_create_form():
    data = request.get_json(force=True, silent=True) or {}
    title = (data.get("title") or "").strip()
    raw_slug = (data.get("slug") or title).strip().lower()
    slug = "".join(ch if ch.isalnum() else "-" for ch in raw_slug).strip("-")
    slug = "-".join(p for p in slug.split("-") if p)[:45] or secrets.token_hex(4)
    form_kind = data.get("form_kind") if data.get("form_kind") in ("simple", "training") else "simple"
    config = data.get("config") or {}
    if not title:
        return jsonify({"error": "Titre du formulaire requis."}), 400
    try:
        safe_redirect = net_guard.validate_http_url_syntax(data.get("redirect_url") or "")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    ws_id = _active_ws_id()
    now = datetime.now().isoformat(timespec="seconds")
    try:
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO lead_forms (workspace_id, slug, title, subtitle, cta_text, tag, redirect_url, form_kind, config_json, submissions_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    ws_id,
                    slug,
                    title,
                    (data.get("subtitle") or "").strip(),
                    (data.get("cta_text") or "✅ Valider mon inscription").strip(),
                    (data.get("tag") or "Inscrit Formation").strip(),
                    safe_redirect,
                    form_kind,
                    json.dumps(config, ensure_ascii=False),
                    now,
                ),
            )
        return jsonify({"ok": True, "slug": slug, "public_url": f"{request.host_url.rstrip('/')}/f/{slug}"}), 201
    except Exception:
        return jsonify({"error": "Ce slug existe déjà. Choisissez un autre nom."}), 400


@app.route("/api/forms/<int:fid>", methods=["PUT"])
def api_update_form(fid: int):
    data = request.get_json(force=True, silent=True) or {}
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify({"error": "Titre requis."}), 400
    try:
        safe_redirect = net_guard.validate_http_url_syntax(data.get("redirect_url") or "")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    ws_id = _active_ws_id()
    config = data.get("config") or {}
    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE lead_forms SET
                title = ?, subtitle = ?, cta_text = ?, tag = ?,
                redirect_url = ?, form_kind = ?, config_json = ?
            WHERE id = ? AND COALESCE(workspace_id, 1) = ?
            """,
            (
                title,
                (data.get("subtitle") or "").strip(),
                (data.get("cta_text") or "✅ Valider mon inscription").strip(),
                (data.get("tag") or "Inscrit Formation").strip(),
                safe_redirect,
                data.get("form_kind") if data.get("form_kind") in ("simple", "training") else "training",
                json.dumps(config, ensure_ascii=False),
                fid,
                ws_id,
            ),
        )
    return jsonify({"ok": True})


@app.route("/api/forms/<int:fid>/duplicate", methods=["POST"])
def api_duplicate_form(fid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM lead_forms WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (fid, ws_id)).fetchone()
        if not row:
            return jsonify({"error": "Formulaire introuvable."}), 404
        r = dict(row)
        new_slug = f"{r['slug']}-{secrets.token_hex(2)}"
        now = datetime.now().isoformat(timespec="seconds")
        conn.execute(
            """
            INSERT INTO lead_forms (workspace_id, slug, title, subtitle, cta_text, tag, redirect_url, form_kind, config_json, submissions_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                ws_id,
                new_slug,
                f"{r['title']} (Copie)",
                r["subtitle"],
                r["cta_text"],
                r["tag"],
                r["redirect_url"],
                r["form_kind"],
                r["config_json"],
                now,
            ),
        )
    return jsonify({"ok": True, "slug": new_slug}), 201


@app.route("/api/forms/<int:fid>/submissions", methods=["GET"])
def api_form_submissions(fid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        own = conn.execute("SELECT id FROM lead_forms WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (fid, ws_id)).fetchone()
        if not own:
            return jsonify({"items": []})
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM form_submissions WHERE form_id = ? ORDER BY id DESC LIMIT 300",
                (fid,),
            ).fetchall()
        ]
    return jsonify({"items": rows})


@app.route("/api/forms/<int:fid>/submissions/export", methods=["GET"])
def api_export_form_submissions(fid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        form = conn.execute("SELECT slug, title FROM lead_forms WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (fid, ws_id)).fetchone()
        if not form:
            return jsonify({"error": "Formulaire introuvable."}), 404
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM form_submissions WHERE form_id = ? ORDER BY id DESC",
                (fid,),
            ).fetchall()
        ]
    slug = form["slug"] if form else f"form_{fid}"
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow([
        "N° Dossier", "Nom complet", "Email", "Téléphone",
        "Session", "Niveau", "Formule", "Mode règlement", "Réf. TX", "Date inscription"
    ])
    for r in rows:
        writer.writerow([
            r["dossier_num"], r["full_name"], r["email"], r["phone"],
            r["session_choice"], r["level_choice"], r["payment_plan"],
            r["payment_method"], r["payment_ref"], r["submitted_at"],
        ])
    return Response(
        ("\ufeff" + out.getvalue()).encode("utf-8"),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="inscrits_{slug}.csv"'},
    )


@app.route("/api/forms/<int:fid>", methods=["DELETE"])
def api_delete_form(fid: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        row = conn.execute("SELECT id FROM lead_forms WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (fid, ws_id)).fetchone()
        if not row:
            return jsonify({"error": "Formulaire introuvable."}), 404
        conn.execute("DELETE FROM form_submissions WHERE form_id = ?", (fid,))
        conn.execute("DELETE FROM lead_forms WHERE id = ?", (fid,))
    return jsonify({"ok": True})


@app.route("/f/dossier/<dossier_num>", methods=["GET"])
def public_view_dossier(dossier_num: str):
    with db.get_conn() as conn:
        sub = conn.execute(
            "SELECT * FROM form_submissions WHERE dossier_num = ? ORDER BY id DESC LIMIT 1",
            (dossier_num.strip(),),
        ).fetchone()
        if not sub:
            return "Fiche d'inscription introuvable.", 404
        sub = dict(sub)
        form = conn.execute("SELECT * FROM lead_forms WHERE id = ?", (sub["form_id"],)).fetchone()
    if not form:
        return "Formulaire introuvable.", 404
    form = dict(form)
    try:
        cfg = json.loads(form.get("config_json") or "{}")
    except Exception:
        cfg = {}
    try:
        extra_data = json.loads(sub.get("data_json") or "{}")
    except Exception:
        extra_data = {}
    ws = db.get_workspace(int(form.get("workspace_id") or 1))
    wa_num = "".join(ch for ch in (cfg.get("whatsapp_number") or "") if ch.isdigit())
    wa_url = ""
    if wa_num:
        import urllib.parse as _up
        wa_msg = f"Bonjour, je confirme mon inscription ({sub['dossier_num']}) pour {form['title']}. Nom : {sub['full_name']}."
        wa_url = f"https://wa.me/{wa_num}?text={_up.quote(wa_msg)}"
    return render_template(
        "training_form.html",
        form=form,
        cfg=cfg,
        workspace=ws,
        dossier_num=sub["dossier_num"],
        today=(sub.get("submitted_at") or "")[:10],
        submitted=True,
        name=sub["full_name"],
        submitted_data=extra_data,
        wa_confirm_url=wa_url,
        dossier_url=request.url,
    )


@app.route("/f/<slug>", methods=["GET", "POST"])
def public_capture_form(slug: str):
    with db.get_conn() as conn:
        form = conn.execute("SELECT * FROM lead_forms WHERE slug = ?", (slug,)).fetchone()
    if not form:
        return "Formulaire introuvable.", 404
    form = dict(form)
    try:
        cfg = json.loads(form.get("config_json") or "{}")
    except Exception:
        cfg = {}
    ws = db.get_workspace(int(form.get("workspace_id") or 1))

    is_training = (form.get("form_kind") == "training")
    today = datetime.now().strftime("%d/%m/%Y")
    prefix = cfg.get("dossier_prefix") or "INS"
    dossier_num = f"{prefix}-{datetime.now().strftime('%m%d')}-{secrets.token_hex(2).upper()}"
    form_ws_id = int(form.get("workspace_id") or 1)
    rep_code = (request.args.get("rep") or request.form.get("rep") or "").strip()[:60]
    rep_username = db.resolve_rep_username(rep_code, form_ws_id) if rep_code else ""

    if request.method == "POST":
        email_addr = (request.form.get("email") or "").strip().lower()
        phone = (request.form.get("phone") or "").strip()
        if not email_addr or "@" not in email_addr:
            tpl = "training_form.html" if is_training else "capture_form.html"
            return render_template(tpl, form=form, cfg=cfg, workspace=ws, dossier_num=dossier_num, today=today, submitted=False, rep_code=rep_code, error="Adresse email invalide.")

        def _apply_form_rep(conn_obj, contact_id_val, stamp: str, activity_msg: str) -> None:
            if not contact_id_val:
                return
            if rep_username:
                conn_obj.execute(
                    "UPDATE contacts SET lead_score = MAX(lead_score, 95), status = 'followup', assigned_to = COALESCE(NULLIF(TRIM(assigned_to), ''), ?), updated_at = ? WHERE id = ?",
                    (rep_username, stamp, contact_id_val),
                )
                conn_obj.execute(
                    "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                    (contact_id_val, f"🏷️ Lead capturé via lien collaborateur : {rep_username}", stamp),
                )
            else:
                conn_obj.execute(
                    "UPDATE contacts SET lead_score = MAX(lead_score, 95), status = 'followup', updated_at = ? WHERE id = ?",
                    (stamp, contact_id_val),
                )
            conn_obj.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'form_submit', ?, ?)",
                (contact_id_val, activity_msg, stamp),
            )

        if is_training:
            civilite = (request.form.get("civilite") or "").strip()
            last_name = (request.form.get("last_name") or "").strip().upper()
            first_name = (request.form.get("first_name") or "").strip()
            full_name = f"{civilite} {first_name} {last_name}".strip()
            dossier_used = (request.form.get("dossier_num") or dossier_num).strip()
            session_choice = (request.form.get("session_choice") or "").strip()
            level_choice = (request.form.get("level_choice") or "").strip()
            payment_plan = (request.form.get("payment_plan") or "").strip()
            payment_method = (request.form.get("payment_method") or "").strip()
            payment_ref = (request.form.get("payment_ref") or "").strip()
            profession = (request.form.get("profession") or "").strip()
            adresse = (request.form.get("adresse") or "").strip()
            objectif = (request.form.get("objectif") or "").strip()

            extra_data = dict(request.form)
            notes_summary = f"Dossier {dossier_used} | {session_choice} | Niveau: {level_choice} | {payment_plan} ({payment_method}) | Adresse: {adresse}"

            db.upsert_contacts(
                records=[{
                    "email": email_addr,
                    "first_name": first_name,
                    "last_name": last_name,
                    "full_name": f"{first_name} {last_name}".strip(),
                    "phone": phone,
                    "role": profession,
                    "company": adresse,
                    "notes": notes_summary,
                    "status": "followup",
                }],
                source_type="form",
                source_name=form["title"],
                source_ref=form["slug"],
                extra_tag=form["tag"],
                workspace_id=form_ws_id,
            )
            now = datetime.now().isoformat(timespec="seconds")
            with db.get_conn() as conn:
                conn.execute("UPDATE lead_forms SET submissions_count = submissions_count + 1 WHERE id = ?", (form["id"],))
                c = conn.execute(
                    "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
                    (form_ws_id, email_addr),
                ).fetchone()
                cid = c["id"] if c else None
                _apply_form_rep(
                    conn,
                    cid,
                    now,
                    f"🎓 Inscription {dossier_used} : {form['title']} ({session_choice}, {level_choice}, {payment_plan})",
                )
                conn.execute(
                    """
                    INSERT INTO form_submissions (
                        form_id, contact_id, dossier_num, full_name, email, phone,
                        session_choice, level_choice, payment_plan, payment_method, payment_ref,
                        data_json, submitted_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        form["id"], cid, dossier_used, full_name, email_addr, phone,
                        session_choice, level_choice, payment_plan, payment_method, payment_ref,
                        json.dumps(extra_data, ensure_ascii=False), now,
                    ),
                )

            base_pub = (ws.get("public_base_url") or request.host_url).rstrip("/")
            dossier_url = f"{base_pub}/f/dossier/{dossier_used}"
            try:
                workflows_engine.fire_event("form_submitted", {
                    "contact_id": cid,
                    "full_name": full_name,
                    "email": email_addr,
                    "phone": phone,
                    "course_name": form["title"],
                    "lead_score": 95,
                })
            except Exception:
                pass

            if phone:
                wa_broadcast.trigger_auto_welcome_wa(
                    contact_id=cid,
                    phone=phone,
                    full_name=full_name,
                    source_label=form["title"],
                    extra_vars={"dossier": dossier_used, "formation": form["title"], "fiche_url": dossier_url},
                )

            wa_num = "".join(ch for ch in (cfg.get("whatsapp_number") or "") if ch.isdigit())
            wa_url = ""
            if wa_num:
                import urllib.parse as _up
                wa_msg = f"Bonjour, je viens de valider mon inscription ({dossier_used}) pour {form['title']}. Nom : {full_name}, Session : {session_choice}, Niveau : {level_choice}, Formule : {payment_plan}. Ma fiche : {dossier_url}"
                wa_url = f"https://wa.me/{wa_num}?text={_up.quote(wa_msg)}"

            return render_template(
                "training_form.html",
                form=form,
                cfg=cfg,
                workspace=ws,
                dossier_num=dossier_used,
                today=today,
                submitted=True,
                name=full_name,
                submitted_data=extra_data,
                wa_confirm_url=wa_url,
                dossier_url=dossier_url,
                rep_code=rep_code,
            )

        # Simple capture form
        full_name = (request.form.get("full_name") or "").strip()
        company = (request.form.get("company") or "").strip()
        db.upsert_contacts(
            records=[{
                "email": email_addr,
                "full_name": full_name,
                "phone": phone,
                "company": company,
                "status": "followup",
            }],
            source_type="form",
            source_name=form["title"],
            source_ref=form["slug"],
            extra_tag=form["tag"],
            workspace_id=form_ws_id,
        )
        now = datetime.now().isoformat(timespec="seconds")
        with db.get_conn() as conn:
            conn.execute("UPDATE lead_forms SET submissions_count = submissions_count + 1 WHERE id = ?", (form["id"],))
            c = conn.execute(
                "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
                (form_ws_id, email_addr),
            ).fetchone()
            cid = c["id"] if c else None
            _apply_form_rep(conn, cid, now, f"🔥 Inscrit via la page : {form['title']}")
            conn.execute(
                """
                INSERT INTO form_submissions (form_id, contact_id, dossier_num, full_name, email, phone, data_json, submitted_at)
                VALUES (?, ?, '', ?, ?, ?, ?, ?)
                """,
                (form["id"], cid, full_name, email_addr, phone, json.dumps(dict(request.form), ensure_ascii=False), now),
            )
        if phone:
            wa_broadcast.trigger_auto_welcome_wa(
                contact_id=cid,
                phone=phone,
                full_name=full_name,
                source_label=form["title"],
            )
        if form.get("redirect_url"):
            return redirect(form["redirect_url"])
        return render_template("capture_form.html", form=form, submitted=True, name=full_name or email_addr, rep_code=rep_code)

    if is_training:
        return render_template("training_form.html", form=form, cfg=cfg, workspace=ws, dossier_num=dossier_num, today=today, submitted=False, rep_code=rep_code, error=None)
    return render_template("capture_form.html", form=form, submitted=False, rep_code=rep_code, error=None)


# ---------------- B2B PROSPECTING, SALES COPY & CLOSING LINKS ----------------


@app.route("/api/prospecting/crawl", methods=["POST"])
def api_prospecting_crawl():
    data = request.get_json(force=True, silent=True) or {}
    raw_urls = data.get("urls") or []
    if isinstance(raw_urls, str):
        raw_urls = [u.strip() for u in raw_urls.splitlines() if u.strip()]
    if not raw_urls:
        return jsonify({"error": "Fournissez au moins une URL ou un domaine d'entreprise."}), 400
    res = prospecting.crawl_company_websites(raw_urls, max_sites=25)
    return jsonify(res)


@app.route("/api/prospecting/import", methods=["POST"])
def api_prospecting_import():
    data = request.get_json(force=True, silent=True) or {}
    prospects = data.get("prospects") or []
    tag = (data.get("tag") or "Prospection B2B").strip()
    if not prospects:
        return jsonify({"error": "Aucun prospect à importer."}), 400
    summary = db.upsert_contacts(
        records=prospects,
        source_type="b2b_web",
        source_name="Prospection Web B2B",
        source_ref="b2b_web",
        extra_tag=tag,
        workspace_id=_active_ws_id(),
    )
    enrichment.run_auto_enrichment(workspace_id=_active_ws_id())
    return jsonify(summary), 201


@app.route("/api/closing/settings", methods=["GET"])
def api_get_closing():
    ws_id = _active_ws_id()
    default_biz = "Mon Centre de Formation en Anglais" if ws_id == 1 else (db.get_workspace(ws_id).get("name") or "Mon Entreprise")
    return jsonify({
        "business_name": _get_ws_setting(ws_id, "business_name", default_biz),
        "booking_url": _get_ws_setting(ws_id, "booking_url", ""),
        "payment_url": _get_ws_setting(ws_id, "payment_url", ""),
        "payment_webhook_url": f"{request.host_url.rstrip('/')}/api/webhooks/payment",
        "webhook_token": _get_webhook_token(ws_id),
    })


@app.route("/api/closing/settings", methods=["POST"])
def api_save_closing():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    _set_ws_setting(ws_id, "business_name", (data.get("business_name") or "").strip())
    _set_ws_setting(ws_id, "booking_url", (data.get("booking_url") or "").strip())
    _set_ws_setting(ws_id, "payment_url", (data.get("payment_url") or "").strip())
    return jsonify({"ok": True})


@app.route("/api/closing/generate-copy", methods=["POST"])
def api_generate_copy():
    ws_id = _active_ws_id()
    default_biz = "Mon Centre de Formation en Anglais" if ws_id == 1 else (db.get_workspace(ws_id).get("name") or "Mon Entreprise")
    data = request.get_json(force=True, silent=True) or {}
    res = prospecting.generate_sales_copy(
        offer_type=data.get("offer_type") or "b2b_english",
        channel=data.get("channel") or "email",
        tone=data.get("tone") or "pro",
        business_name=_get_ws_setting(ws_id, "business_name", default_biz),
        booking_url=_get_ws_setting(ws_id, "booking_url", ""),
        payment_url=_get_ws_setting(ws_id, "payment_url", ""),
    )
    return jsonify(res)


@app.route("/api/webhooks/payment", methods=["POST"])
def api_webhook_payment():
    provided = request.headers.get("X-API-Key") or request.args.get("token") or ""
    wh_ws_id = _resolve_webhook_workspace(provided)
    if wh_ws_id is None:
        return jsonify({"error": "Clé API invalide."}), 401
    data = request.get_json(force=True, silent=True) or {}
    em = (data.get("email") or "").strip().lower()
    amount = str(data.get("amount") or "").strip()
    currency = str(data.get("currency") or "FCFA").strip()
    if not em or "@" not in em:
        return jsonify({"error": "Email client requis."}), 400

    db.upsert_contacts(
        records=[{
            "email": em,
            "full_name": data.get("full_name") or "",
            "phone": data.get("phone") or "",
            "status": "client",
        }],
        source_type="payment",
        source_name="Paiement confirmé",
        extra_tag="Client Payant",
        workspace_id=wh_ws_id,
    )
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        c = conn.execute(
            "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
            (wh_ws_id, em),
        ).fetchone()
        if c:
            conn.execute(
                "UPDATE contacts SET status = 'client', lead_score = 100, updated_at = ? WHERE id = ?",
                (now, c["id"]),
            )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'payment', ?, ?)",
                (c["id"], f"💳 Paiement reçu : {amount} {currency}".strip(), now),
            )
    try:
        amt_float = float(str(amount).replace(" ", "").replace(",", ".") or 0)
    except ValueError:
        amt_float = 0.0
    if amt_float > 0:
        pay_res = payments_hub.create_payment({
            "student_name": data.get("full_name") or em,
            "student_email": em,
            "student_phone": data.get("phone") or "",
            "course_name": data.get("course_name") or "Paiement en ligne",
            "amount_paid": amt_float,
            "total_fee": float(data.get("total_fee") or amt_float),
            "payment_method": data.get("payment_method") or "Webhook",
            "payment_ref": data.get("payment_ref") or data.get("transaction_id") or "",
            "notes": f"Webhook ({currency})",
            "workspace_id": wh_ws_id,
        })
        if pay_res.get("duplicate"):
            return jsonify({"ok": True, "duplicate": True, "receipt_num": pay_res.get("receipt_num")}), 200
    _log_audit("payment_received", f"Client {em} ({amount} {currency})", workspace_id=wh_ws_id)
    return jsonify({"ok": True, "client": em}), 201


# ---------------- PACK 2: B2B QUOTES, PAYMENT GATEWAY & SALES LEADERBOARD ----------------

@app.route("/api/quotes", methods=["GET"])
def api_list_quotes():
    ws_id = _active_ws_id()
    q = (request.args.get("q") or "").strip()
    return jsonify(quotes_hub.list_quotes(workspace_id=ws_id, search=q))


@app.route("/api/quotes", methods=["POST"])
def api_create_quote():
    data = request.get_json(force=True, silent=True) or {}
    data["workspace_id"] = _active_ws_id()
    res = quotes_hub.create_quote(data)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("quote_created", f"{res.get('quote_num')} ({res.get('total_amount')})")
    return jsonify(res), 201


@app.route("/quote/<int:qid>", methods=["GET"])
def public_quote_view(qid: int):
    data = quotes_hub.get_quote_data(qid)
    if not data:
        return "Devis introuvable", 404
    q = data.get("quote") or {}
    if not _can_view_protected_doc(int(q.get("workspace_id") or 1), q.get("access_token") or ""):
        return "Lien de devis sécurisé requis (jeton manquant ou invalide).", 403
    return render_template(
        "quote.html",
        quote=data["quote"],
        workspace=data["workspace"],
        online_payment_url=data["online_payment_url"],
    )


@app.route("/api/quotes/<int:qid>/convert", methods=["POST"])
def api_convert_quote(qid: int):
    if not _record_in_workspace("quotes", qid, _active_ws_id()):
        return jsonify({"error": "Devis introuvable."}), 404
    data = request.get_json(force=True, silent=True) or {}
    res = quotes_hub.convert_quote_to_payment(
        qid=qid,
        payment_method=(data.get("payment_method") or "Virement").strip(),
        payment_ref=(data.get("payment_ref") or "").strip(),
    )
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("quote_converted", f"Quote #{qid} -> {res.get('receipt_num')}")
    return jsonify(res)


@app.route("/api/quotes/<int:qid>/send-wa", methods=["POST"])
def api_send_quote_wa(qid: int):
    ws_id = _active_ws_id()
    if not _record_in_workspace("quotes", qid, ws_id):
        return jsonify({"error": "Devis introuvable."}), 404
    data = quotes_hub.get_quote_data(qid)
    tok = ((data or {}).get("quote") or {}).get("access_token") or ""
    base = _public_base_url(ws_id)
    quote_url = f"{base}/quote/{qid}" + (f"?t={tok}" if tok else "")
    res = quotes_hub.send_quote_via_whatsapp(qid, quote_url=quote_url)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/quotes/<int:qid>", methods=["DELETE"])
def api_delete_quote(qid: int):
    if not _record_in_workspace("quotes", qid, _active_ws_id()):
        return jsonify({"error": "Devis introuvable."}), 404
    return jsonify(quotes_hub.delete_quote(qid))


@app.route("/api/payments/gateway", methods=["GET"])
def api_get_payment_gateway():
    ws_id = _active_ws_id()
    cfg = payments_hub.get_gateway_config(ws_id, include_secrets=False)
    base = _public_base_url(ws_id)
    cfg["webhook_url"] = f"{base}/api/webhooks/gateway/{cfg.get('provider') or 'fedapay'}?ws={ws_id}"
    return jsonify(cfg)


@app.route("/api/payments/gateway", methods=["POST"])
def api_save_payment_gateway():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    cfg = payments_hub.save_gateway_config(ws_id, data)
    base = _public_base_url(ws_id)
    cfg["webhook_url"] = f"{base}/api/webhooks/gateway/{cfg.get('provider') or 'fedapay'}?ws={ws_id}"
    _log_audit("gateway_updated", f"Provider={cfg.get('provider')} enabled={cfg.get('enabled')}")
    return jsonify(cfg)


@app.route("/api/webhooks/gateway/<provider>", methods=["POST"])
def api_gateway_webhook(provider: str):
    if not _check_rate_limit("gw_webhook", max_hits=60, window_sec=60):
        return jsonify({"error": "Trop de requêtes webhook."}), 429
    raw_body = request.get_data() or b""
    payload = request.get_json(force=True, silent=True) or {}
    sig = (
        request.headers.get("X-Webhook-Secret")
        or request.headers.get("X-FedaPay-Signature")
        or request.headers.get("X-CinetPay-Signature")
        or request.headers.get("Stripe-Signature")
        or request.headers.get("X-Signature")
        or request.args.get("secret")
        or ""
    )
    try:
        ws_id = int(request.args.get("ws") or 1)
    except Exception:
        ws_id = 1
    res = payments_hub.process_gateway_webhook(
        provider=provider,
        payload=payload,
        raw_body=raw_body,
        signature=sig,
        workspace_id=ws_id,
        base_url=_public_base_url(ws_id),
    )
    if not res.get("ok"):
        code = int(res.get("status") or 400)
        if res.get("duplicate"):
            return jsonify({"ok": True, "duplicate": True, "receipt_num": res.get("receipt_num")}), 200
        return jsonify(res), code
    return jsonify(res), 201 if not res.get("ignored") else 200


@app.route("/api/crm/leaderboard", methods=["GET"])
def api_crm_leaderboard():
    ws_id = _active_ws_id()
    return jsonify(executive_brief.compute_sales_leaderboard(ws_id, _public_base_url(ws_id)))


@app.route("/api/crm/leaderboard/commission", methods=["POST"])
def api_crm_leaderboard_commission():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    if "commission_pct" not in data:
        return jsonify({"ok": False, "error": "Taux de commission manquant."}), 400
    rate = executive_brief.set_commission_rate(data.get("commission_pct"), ws_id)
    _log_audit("commission_updated", f"Taux commission équipe ws={ws_id} -> {rate}%")
    return jsonify({"ok": True, "commission_pct": rate})


@app.route("/api/crm/leaderboard/reconcile", methods=["POST"])
def api_crm_leaderboard_reconcile():
    if _get_setting("auth_enabled", "0") == "1" and session.get("role") != "admin":
        return jsonify({"ok": False, "error": "Réservé aux administrateurs."}), 403
    ws_id = _active_ws_id()
    rec = db.reconcile_sales_attribution(ws_id, create_missing_payments=True)
    _log_audit(
        "sales_reconcile",
        f"Réconciliation CA ws={ws_id} (norm={rec['normalized_reps']}, liés={rec['linked_payments']}, créés={rec['created_payments']})",
    )
    lb = executive_brief.compute_sales_leaderboard(ws_id, _public_base_url(ws_id))
    return jsonify({**rec, **lb})


@app.route("/api/crm/team/quick-add", methods=["POST"])
def api_crm_team_quick_add():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    display_name = (data.get("display_name") or "").strip()[:80]
    raw_user = (data.get("username") or "").strip().lower()
    role = (data.get("role") or "commercial").strip().lower()
    if role not in ("commercial", "manager", "admin"):
        role = "commercial"
    if not display_name and not raw_user:
        return jsonify({"ok": False, "error": "Nom du collaborateur requis."}), 400
    if not raw_user:
        ascii_name = unicodedata.normalize("NFKD", display_name).encode("ascii", "ignore").decode("ascii").lower()
        raw_user = re.sub(r"[^a-z0-9_.-]+", "", ascii_name.replace(" ", "_"))[:24].strip("_.-")
    username = re.sub(r"[^a-z0-9_.-]", "", raw_user)[:40]
    if len(username) < 2:
        return jsonify({"ok": False, "error": "Identifiant invalide (min. 2 caractères a-z, 0-9, _)."}), 400
    display_name = display_name or username
    phone = wa_client.format_plus_phone(data.get("phone") or "") if (data.get("phone") or "").strip() else ""
    email_addr = (data.get("email") or "").strip().lower()[:160]
    raw_pwd = (data.get("password") or "").strip()
    temp_pwd = raw_pwd or secrets.token_urlsafe(8)
    now = datetime.now().isoformat(timespec="seconds")
    try:
        with db.get_conn() as conn:
            conn.execute(
                "INSERT INTO users (username, display_name, role, phone, email, password_hash, workspace_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (username, display_name, role, phone, email_addr, _hash_password(temp_pwd), ws_id, now),
            )
    except Exception:
        return jsonify({"ok": False, "error": f"L'identifiant « {username} » existe déjà."}), 409

    base_url = _public_base_url(ws_id)
    slugs = executive_brief.get_workspace_tracking_slugs(ws_id)
    links = executive_brief.build_rep_links(
        username,
        base_url,
        event_slug=slugs["event_slug"],
        form_slug=slugs["form_slug"],
        workspace_id=ws_id,
    )
    _log_audit("team_quick_add", f"Collaborateur ajouté : {username} ({role})")
    return jsonify({
        "ok": True,
        "user": {"username": username, "display_name": display_name, "role": role, "phone": phone, "email": email_addr},
        "temp_password": temp_pwd if not raw_pwd else "",
        "links": links,
    }), 201


@app.route("/api/crm/team/<username>/contact", methods=["POST"])
def api_crm_team_contact(username: str):
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    phone = wa_client.format_plus_phone(data.get("phone") or "") if (data.get("phone") or "").strip() else None
    email_addr = (data.get("email") or "").strip().lower()[:160] if "email" in data else None
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? AND COALESCE(workspace_id, 1) = ?",
            (username, ws_id),
        ).fetchone()
        if not row:
            return jsonify({"ok": False, "error": "Collaborateur introuvable."}), 404
        cur = dict(row)
        new_phone = phone if phone is not None else (cur.get("phone") or "")
        new_email = email_addr if email_addr is not None else (cur.get("email") or "")
        conn.execute(
            "UPDATE users SET phone = ?, email = ? WHERE id = ?",
            (new_phone, new_email, cur["id"]),
        )
    return jsonify({"ok": True, "username": username, "phone": new_phone, "email": new_email})


@app.route("/api/crm/team/<username>/sales-audit", methods=["GET"])
def api_crm_team_sales_audit(username: str):
    return jsonify(executive_brief.get_rep_sales_audit(username, _active_ws_id()))


@app.route("/api/crm/team/<username>/reset-sales", methods=["POST"])
def api_crm_team_reset_sales(username: str):
    if _get_setting("auth_enabled", "0") == "1" and session.get("role") != "admin":
        return jsonify({"ok": False, "error": "Réservé aux administrateurs."}), 403
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    mode = (data.get("mode") or "detach").strip().lower()
    unassign_contacts = bool(data.get("unassign_contacts", True))
    res = executive_brief.reset_rep_sales(username, ws_id, mode=mode, unassign_contacts=unassign_contacts)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit(
        "rep_sales_reset",
        f"Init. stats rep={res.get('rep')} mode={res.get('mode')} (orders={res.get('orders_affected')}, pays={res.get('payments_affected')})",
    )
    return jsonify(res)


@app.route("/api/crm/team/<username>/send-kit", methods=["POST"])
def api_crm_team_send_kit(username: str):
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    channel = (data.get("channel") or "whatsapp").strip().lower()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? AND COALESCE(workspace_id, 1) = ?",
            (username, ws_id),
        ).fetchone()
        if not row:
            return jsonify({"ok": False, "error": "Collaborateur introuvable."}), 404
        u = dict(row)
        phone = wa_client.format_plus_phone(data.get("phone") or "") if (data.get("phone") or "").strip() else (u.get("phone") or "").strip()
        email_addr = (data.get("email") or "").strip().lower()[:160] or (u.get("email") or "").strip()
        if phone != (u.get("phone") or "") or email_addr != (u.get("email") or ""):
            conn.execute("UPDATE users SET phone = ?, email = ? WHERE id = ?", (phone, email_addr, u["id"]))

    base_url = _public_base_url(ws_id)
    slugs = executive_brief.get_workspace_tracking_slugs(ws_id)
    links = executive_brief.build_rep_links(
        u["username"],
        base_url,
        event_slug=slugs["event_slug"],
        form_slug=slugs["form_slug"],
        workspace_id=ws_id,
    )
    display_name = u.get("display_name") or u["username"]
    ws = db.get_workspace(ws_id)
    org_name = ws.get("name") or "MSF GROUP"

    wa_text = (
        f"Bonjour *{display_name}* 👋\n"
        f"Voici votre *Kit de Liens Personnels {org_name}* (`?rep={u['username']}`) — chaque inscrit ou commande est automatiquement crédité(e) à votre nom :\n\n"
        + (f"📱 *Votre Portail Personnel (Stats & Commissions) :* {links['portal']}\n" if links.get("portal") else "")
        + (f"🛍️ *Librairie & 3 Pôles :* {links['catalog']}\n" if links.get("catalog") else "")
        + (f"🧠 *Quiz Niveau Anglais & IA (5 min) :* {links['quiz']}\n" if links.get("quiz") else "")
        + (f"🎫 *Bon Privilège 15 000 F :* {links['voucher']}\n" if links.get("voucher") else "")
        + (f"🎟️ *Événement VIP :* {links['event']}\n" if links.get("event") else "")
        + (f"🎓 *Inscription Formation :* {links['form']}\n" if links.get("form") else "")
        + (f"📅 *Prise de RDV :* {links['booking']}\n" if links.get("booking") else "")
        + "\nBon succès commercial ! 🚀"
    )

    out: Dict[str, Any] = {"ok": True, "username": u["username"], "phone": phone, "email": email_addr, "links": links}
    if channel in ("whatsapp", "both"):
        if not phone:
            return jsonify({"ok": False, "error": "Numéro WhatsApp du collaborateur requis pour l'envoi interne."}), 400
        wa_res = wa_client.bridge_post("/send", {"phone": phone, "text": wa_text}, timeout=12.0, workspace_id=ws_id)
        out["whatsapp"] = wa_res
        if not wa_res.get("ok"):
            return jsonify({"ok": False, "error": wa_res.get("error") or "WhatsApp interne non connecté (connectez le QR dans WhatsApp Interne).", **out}), 400

    if channel in ("email", "both"):
        if not email_addr or "@" not in email_addr:
            return jsonify({"ok": False, "error": "Adresse email du collaborateur requise."}), 400
        html_rows = "".join(
            f'<li><strong>{lbl} :</strong> <a href="{url}">{url}</a></li>'
            for lbl, url in (
                ("📱 Votre Portail Personnel (Stats & Commissions)", links.get("portal")),
                ("🛍️ Catalogue & Livres (3 Pôles)", links.get("catalog")),
                ("🧠 Quiz Niveau Anglais & IA (5 min)", links.get("quiz")),
                ("🎫 Bon Privilège 15 000 FCFA", links.get("voucher")),
                ("🎟️ Événement VIP", links.get("event")),
                ("🎓 Formulaire Formation", links.get("form")),
                ("📅 Prise de RDV", links.get("booking")),
            )
            if url
        )
        em_res = campaigns.send_direct_email(
            to_email=email_addr,
            subject=f"Votre Kit de Liens Personnels (?rep={u['username']}) — {org_name}",
            body=(
                f"<p>Bonjour <strong>{html_lib.escape(display_name)}</strong>,</p>"
                f"<p>Voici vos liens de tracking personnels. Toutes les inscriptions, commandes de livres/formations et paiements issus de vos liens sont automatiquement attribués à votre compte :</p>"
                f"<ul>{html_rows}</ul>"
                f"<p>Excellentes ventes !<br/>L'équipe {html_lib.escape(org_name)}</p>"
            ),
            to_name=display_name,
            workspace_id=ws_id,
        )
        out["email"] = em_res
        if not em_res.get("ok"):
            return jsonify({"ok": False, "error": em_res.get("error") or "Échec envoi email.", **out}), 400

    _log_audit("team_send_kit", f"Kit envoyé à {u['username']} via {channel}")
    return jsonify(out)


@app.route("/api/email/send-direct", methods=["POST"])
def api_email_send_direct():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    to_email = (data.get("to_email") or "").strip()
    subject = (data.get("subject") or "").strip()
    body = (data.get("body") or "").strip()
    cid = data.get("contact_id")
    to_name = (data.get("to_name") or "").strip()
    raw_smtp_id = data.get("smtp_account_id")
    smtp_account_id = int(raw_smtp_id) if str(raw_smtp_id or "").strip().isdigit() else None
    if cid is not None and not to_email:
        with db.get_conn() as conn:
            r = conn.execute(
                "SELECT email, full_name FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(cid), ws_id),
            ).fetchone()
            if r:
                to_email = r["email"] or ""
                to_name = to_name or (r["full_name"] or "")
    res = campaigns.send_direct_email(
        to_email=to_email,
        subject=subject,
        body=body,
        to_name=to_name,
        workspace_id=ws_id,
        contact_id=int(cid) if cid else None,
        smtp_account_id=smtp_account_id,
    )
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/contacts/<int:cid>/assign", methods=["POST"])
def api_assign_contact(cid: int):
    ws_id = _active_ws_id()
    if not _record_in_workspace("contacts", cid, ws_id):
        return jsonify({"error": "Contact introuvable."}), 404
    data = request.get_json(force=True, silent=True) or {}
    rep = (data.get("assigned_to") or "").strip()[:80]
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE contacts SET assigned_to = ?, updated_at = ? WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (rep, now, cid, ws_id),
        )
        conn.execute(
            "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
            (cid, f"👤 Contact assigné à : {rep or 'Non assigné'}", now),
        )
    return jsonify({"ok": True, "assigned_to": rep})


# ---------------- PACK 3: VOICE-TO-CRM, GEO MAP, VIP CLIENT PORTAL & NOTIFICATIONS ----------------

@app.route("/api/ai/voice-to-crm", methods=["POST"])
def api_voice_to_crm():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    try:
        cid = int(data.get("contact_id") or 0)
    except Exception:
        cid = 0
    if cid <= 0:
        return jsonify({"ok": False, "error": "contact_id requis."}), 400
    if not _record_in_workspace("contacts", cid, ws_id):
        return jsonify({"ok": False, "error": "Contact introuvable."}), 404
    res = premium_hub.process_voice_note(cid, data.get("transcript") or "")
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/geo/points", methods=["GET"])
def api_geo_points():
    return jsonify(premium_hub.get_geo_points(_active_ws_id()))


@app.route("/api/contacts/<int:cid>/portal-link", methods=["GET"])
def api_contact_portal_link(cid: int):
    ws_id = _active_ws_id()
    if not _record_in_workspace("contacts", cid, ws_id):
        return jsonify({"ok": False, "error": "Contact introuvable."}), 404
    tok = premium_hub.make_portal_token(cid)
    base = _public_base_url(ws_id)
    return jsonify({"ok": True, "token": tok, "url": f"{base}/mon-espace/{tok}"})


@app.route("/mon-espace/<token>", methods=["GET"])
def public_client_portal(token: str):
    cid = premium_hub.verify_portal_token(token)
    if cid is None:
        return "Lien Portail Client invalide ou expiré.", 403
    data = premium_hub.get_portal_data(cid)
    if not data:
        return "Espace client introuvable.", 404
    return render_template(
        "client_portal.html",
        contact=data["contact"],
        workspace=data["workspace"],
        payments=data["payments"],
        submissions=data["submissions"],
        quotes=data["quotes"],
        appointments=data["appointments"],
        summary=data["summary"],
        online_pay_url=data["online_pay_url"],
        referral=data.get("referral"),
        public_base_url=_public_base_url(int(data["workspace"].get("id") or 1)),
    )


@app.route("/api/notifications", methods=["GET"])
def api_notifications():
    return jsonify(premium_hub.get_notifications(_active_ws_id()))


# ---------------- PACK 4: WAR ROOM TV, E-SIGN, WHAT-IF FORECAST, WIN-BACK & REFERRALS ----------------

@app.route("/war-room", methods=["GET"])
def war_room_page():
    ws = db.get_workspace(_active_ws_id())
    return render_template("war_room.html", workspace=ws)


@app.route("/api/war-room/live", methods=["GET"])
def api_war_room_live():
    return jsonify(premium_hub.get_war_room_live(_active_ws_id()))


@app.route("/api/executive/forecast", methods=["GET"])
def api_executive_forecast():
    return jsonify(premium_hub.compute_revenue_forecast(_active_ws_id()))


@app.route("/api/executive/at-risk", methods=["GET"])
def api_executive_at_risk():
    return jsonify(premium_hub.detect_at_risk_revenue(_active_ws_id()))


@app.route("/api/executive/winback", methods=["POST"])
def api_executive_winback():
    data = request.get_json(force=True, silent=True) or {}
    res = premium_hub.send_winback_whatsapp(
        kind=(data.get("kind") or "").strip(),
        item_id=int(data.get("item_id") or 0),
        workspace_id=_active_ws_id(),
    )
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/quotes/<int:qid>/sign", methods=["POST"])
def api_sign_quote(qid: int):
    if not _check_rate_limit("quote_sign", max_hits=15, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de tentatives."}), 429
    data = request.get_json(force=True, silent=True) or {}
    res = quotes_hub.sign_quote(
        qid=qid,
        signed_by=data.get("signed_by") or "",
        signature_data=data.get("signature_data") or "",
        client_ip=(request.remote_addr or ""),
    )
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("quote_signed", f"{res.get('quote_num')} signé par {res.get('signed_by')}")
    return jsonify(res)


@app.route("/api/referrals/leaderboard", methods=["GET"])
def api_referral_leaderboard():
    return jsonify({"items": premium_hub.get_referral_leaderboard(_active_ws_id())})


# ---------------- VIP LAUNCH EVENT, QR TICKETING, CHECK-IN & 7-DAY TRIAL ----------------

@app.route("/event/<slug>", methods=["GET"])
def public_event_page(slug: str):
    ev = events_hub.get_event_by_slug(slug)
    if not ev:
        return "Événement introuvable", 404
    ref_code = (request.args.get("ref") or "").strip().upper()
    rep_code = (request.args.get("rep") or "").strip()[:60]
    ev_ws = db.get_workspace(int(ev.get("workspace_id") or 1))
    return render_template("event_page.html", event=ev, workspace=ev_ws, ref_code=ref_code, rep_code=rep_code)


@app.route("/api/events/<slug>/register", methods=["POST"])
def api_event_register(slug: str):
    if not _check_rate_limit("evt_reg", max_hits=20, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de tentatives."}), 429
    data = request.get_json(force=True, silent=True) or {}
    res = events_hub.register_attendee(slug, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/event/ticket/<ticket_code>", methods=["GET"])
def public_event_ticket(ticket_code: str):
    data = events_hub.get_ticket_data(ticket_code)
    if not data:
        return "Billet VIP introuvable", 404
    return render_template(
        "event_ticket.html",
        registration=data["registration"],
        event=data["event"],
        workspace=data["workspace"],
        referral_code=data["referral_code"],
        online_pay_url=data["online_pay_url"],
        public_base_url=_public_base_url(int(data["workspace"].get("id") or 1)),
    )


@app.route("/event/<slug>/checkin", methods=["GET"])
def event_checkin_page(slug: str):
    ev = events_hub.get_event_by_slug(slug)
    if not ev:
        return "Événement introuvable", 404
    return render_template("event_checkin.html", event=ev)


@app.route("/api/events/checkin", methods=["POST"])
def api_event_checkin():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    tcode = (data.get("ticket_code") or "").strip().upper()
    if tcode:
        with db.get_conn() as conn:
            ok_t = conn.execute(
                "SELECT 1 FROM event_registrations r JOIN vip_events e ON e.id = r.event_id WHERE UPPER(r.ticket_code) = ? AND COALESCE(e.workspace_id, 1) = ?",
                (tcode, ws_id),
            ).fetchone()
            if not ok_t:
                return jsonify({"ok": False, "error": "Billet introuvable dans votre espace."}), 404
    res = events_hub.checkin_ticket(
        ticket_code=tcode,
        auto_confirm_payment=bool(data.get("auto_confirm_payment")),
    )
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/events/current", methods=["GET"])
def api_event_current():
    ws_id = _active_ws_id()
    events_list = events_hub.list_events(ws_id)
    req_eid = request.args.get("event_id")
    req_slug = (request.args.get("slug") or "").strip()
    ev = None
    if req_eid:
        try:
            eid_int = int(req_eid)
            ev = next((x for x in events_list if int(x["id"]) == eid_int), None) or events_hub.get_event_by_id(eid_int)
        except (TypeError, ValueError):
            ev = None
    if not ev and req_slug:
        ev = next((x for x in events_list if (x.get("slug") or "") == req_slug), None) or events_hub.get_event_by_slug(req_slug)
    if not ev:
        ev = events_list[0] if events_list else events_hub.ensure_default_event(ws_id)
    if not ev:
        return jsonify({
            "event": None,
            "events": [],
            "registrations": [],
            "public_url": "",
            "checkin_url": "",
        })
    regs = events_hub.list_registrations(ev["id"])
    base = _public_base_url(ws_id)
    return jsonify({
        "event": ev,
        "events": [
            {
                "id": x["id"],
                "slug": x["slug"],
                "title": x["title"],
                "event_time": x.get("event_time") or "",
                "price": x.get("price") or 10000,
                "pro_price": x.get("pro_price") or 25000,
                "capacity": x.get("capacity") or 100,
                "registered_count": x.get("registered_count") or 0,
            }
            for x in events_list
        ],
        "registrations": regs,
        "public_url": f"{base}/event/{ev['slug']}",
        "checkin_url": f"{base}/event/{ev['slug']}/checkin",
    })


@app.route("/api/events/<int:event_id>", methods=["POST"])
def api_event_update(event_id: int):
    if not _record_in_workspace("vip_events", event_id, _active_ws_id()):
        return jsonify({"error": "Événement introuvable."}), 404
    data = request.get_json(force=True, silent=True) or {}
    ev = events_hub.update_event(event_id, data)
    return jsonify({"ok": True, "event": ev})


@app.route("/api/events/registrations/<int:reg_id>/confirm-payment", methods=["POST"])
def api_event_confirm_payment(reg_id: int):
    ws_id = _active_ws_id()
    with db.get_conn() as conn:
        ok_reg = conn.execute(
            "SELECT 1 FROM event_registrations r JOIN vip_events e ON e.id = r.event_id WHERE r.id = ? AND COALESCE(e.workspace_id, 1) = ?",
            (reg_id, ws_id),
        ).fetchone()
    if not ok_reg:
        return jsonify({"ok": False, "error": "Inscription introuvable."}), 404
    data = request.get_json(force=True, silent=True) or {}
    res = events_hub.confirm_registration_payment(reg_id, payment_ref=data.get("payment_ref") or "")
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/events/<int:event_id>/remind-pending", methods=["POST"])
def api_event_remind_pending(event_id: int):
    if not _record_in_workspace("vip_events", event_id, _active_ws_id()):
        return jsonify({"ok": False, "error": "Événement introuvable."}), 404
    res = events_hub.remind_pending_registrations(event_id, public_base_url=_public_base_url(_active_ws_id()))
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/events/<int:event_id>/remind-j1", methods=["POST"])
def api_event_remind_j1(event_id: int):
    if not _record_in_workspace("vip_events", event_id, _active_ws_id()):
        return jsonify({"ok": False, "error": "Événement introuvable."}), 404
    res = events_hub.remind_confirmed_j1(event_id, public_base_url=_public_base_url(_active_ws_id()))
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/events/<int:event_id>/export", methods=["GET"])
def api_event_export(event_id: int):
    if not _record_in_workspace("vip_events", event_id, _active_ws_id()):
        return jsonify({"error": "Événement introuvable."}), 404
    raw = events_hub.export_event_xlsx(event_id)
    if not raw:
        return jsonify({"error": "Événement introuvable."}), 404
    return send_file(
        io.BytesIO(raw),
        as_attachment=True,
        download_name=f"emargement_tshirts_event_{event_id}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.route("/signup", methods=["GET"])
def public_signup_page():
    prefill_key = (request.args.get("key") or "").strip()
    return render_template("signup.html", prefill_key=prefill_key)


@app.route("/api/signup", methods=["POST"])
def api_public_signup():
    if not _check_rate_limit("public_signup", max_hits=10, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de tentatives. Réessayez dans une minute."}), 429
    data = request.get_json(force=True, silent=True) or {}
    license_key = (data.get("license_key") or "").strip()
    company_name = (data.get("company_name") or "").strip()
    full_name = (data.get("full_name") or "").strip()
    username = (data.get("username") or "").strip().lower()
    password = data.get("password") or ""

    if not license_key or not company_name or not full_name or not username or len(password) < 6:
        return jsonify({"ok": False, "error": "Tous les champs sont requis (mot de passe min. 6 caractères)."}), 400
    if not username.isalnum() and not all(ch.isalnum() or ch in "._-" for ch in username):
        return jsonify({"ok": False, "error": "Identifiant invalide (lettres, chiffres, . _ - uniquement)."}), 400

    ver = licensing.verify_license_key(license_key, for_new_signup=True)
    if not ver.get("valid"):
        return jsonify({"ok": False, "error": ver.get("error") or "Clé de licence invalide ou expirée."}), 400

    ws = db.create_workspace(name=company_name, plan=ver.get("plan") or "pro")
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO users (username, display_name, role, password_hash, workspace_id, created_at) VALUES (?, ?, 'admin', ?, ?, ?)",
            (username, full_name, _hash_password(password), int(ws["id"]), now),
        )
        uid = cur.lastrowid
    licensing.bind_license_to_workspace(license_key, int(ws["id"]))
    if _get_setting("auth_enabled", "0") != "1":
        _set_setting("auth_enabled", "1")

    base = _public_base_url(1)
    login_url = f"{base}/app/{ws['slug']}/login"
    session.clear()
    session.permanent = True
    session["user_id"] = uid
    session["username"] = username
    session["display_name"] = full_name
    session["role"] = "admin"
    session["workspace_id"] = int(ws["id"])
    session["home_workspace_id"] = int(ws["id"])
    session["workspace_slug"] = ws.get("slug") or ""
    _log_audit("self_signup", f"Nouveau client SaaS '{company_name}' ({username}, WS#{ws['id']}, /app/{ws['slug']}/login)")
    return jsonify({"ok": True, "workspace": ws, "login_url": login_url, "redirect": "/"}), 201


@app.route("/api/executive/director-wa", methods=["GET", "POST"])
def api_executive_director_wa():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        phone = executive_brief.set_director_wa_phone(data.get("phone") or "", workspace_id=ws_id)
        return jsonify({"ok": True, "phone": phone})
    return jsonify({"phone": executive_brief.get_director_wa_phone(ws_id)})


@app.route("/api/executive/send-wa", methods=["POST"])
def api_executive_send_wa():
    data = request.get_json(force=True, silent=True) or {}
    res = executive_brief.send_daily_brief_whatsapp(
        workspace_id=_active_ws_id(),
        phone_override=data.get("phone") or "",
    )
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/booking/ics/<booking_ref>", methods=["GET"])
def api_booking_ics(booking_ref: str):
    ref = (booking_ref or "").strip()
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM appointments WHERE booking_ref = ?", (ref,)).fetchone()
    if not row:
        return "Rendez-vous introuvable", 404
    a = dict(row)
    ws = db.get_workspace(int(a.get("workspace_id") or 1))
    cfg = booking_hub.get_booking_settings()
    try:
        dt_start = datetime.strptime(f"{a['appointment_date']} {a['appointment_time']}", "%Y-%m-%d %H:%M")
    except Exception:
        dt_start = datetime.now()
    dt_end = dt_start + timedelta(minutes=45)
    ics_lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ContactsHub//Booking//FR",
        "BEGIN:VEVENT",
        f"UID:{a['booking_ref']}@contactshub",
        f"DTSTAMP:{datetime.now().strftime('%Y%m%dT%H%M%S')}",
        f"DTSTART:{dt_start.strftime('%Y%m%dT%H%M%S')}",
        f"DTEND:{dt_end.strftime('%Y%m%dT%H%M%S')}",
        f"SUMMARY:{a.get('topic') or 'Rendez-vous'} — {ws.get('name') or 'ContactsHub'}",
        f"LOCATION:{cfg.get('location') or 'En ligne'}",
        f"DESCRIPTION:Référence {a['booking_ref']} · Mode : {a.get('mode') or ''}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return Response(
        "\r\n".join(ics_lines) + "\r\n",
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="rdv-{a["booking_ref"]}.ics"'},
    )


@app.route("/api/admin/integrations-health", methods=["GET"])
def api_admin_integrations_health():
    ws_id = _active_ws_id()
    wa_st = wa_client.bridge_get("/status", timeout=1.5, workspace_id=ws_id) if wa_client.is_bridge_alive(ws_id) else {}
    wa_ok = (wa_st.get("state") == "connected")
    gd_st = gdrive_client.check_status(workspace_id=ws_id)
    gd_ok = bool(gd_st.get("connected"))
    ai_cfg = ai_assistant.get_ai_config(workspace_id=ws_id)
    gw_cfg = payments_hub.get_gateway_config(ws_id, include_secrets=False)
    lic_st = licensing.get_workspace_license_status(ws_id)

    with db.get_conn() as conn:
        smtp_row = conn.execute("SELECT host, username FROM smtp_config WHERE id = 1").fetchone() if ws_id == 1 else None
        smtp_cnt = int(conn.execute("SELECT COUNT(*) FROM smtp_accounts WHERE enabled = 1 AND COALESCE(workspace_id, 1) = ?", (ws_id,)).fetchone()[0] or 0)
    http_cfg_full = campaigns.get_http_mail_config(include_secret=True, workspace_id=ws_id)
    http_ok = campaigns._http_mail_is_ready(http_cfg_full)
    smtp_ok = bool(http_ok or (smtp_row and smtp_row["host"] and smtp_row["username"]) or smtp_cnt > 0)
    smtp_detail = (
        f"Cloud HTTPS ({http_cfg_full['provider']} · {http_cfg_full['from_email']})"
        if http_ok
        else (f"{smtp_cnt} compte(s) / SMTP prêt" if smtp_ok else "Email à configurer (HTTPS/SMTP)")
    )

    items = [
        {
            "key": "whatsapp",
            "name": "WhatsApp Bridge",
            "ok": wa_ok,
            "detail": f"Connecté ({wa_st.get('phone') or 'actif'})" if wa_ok else "Non scanné / Hors ligne",
            "tab": "conversion",
        },
        {
            "key": "gdrive",
            "name": "Google Drive OAuth2",
            "ok": gd_ok,
            "detail": f"Connecté ({gd_st.get('email') or gd_st.get('mode')})" if gd_ok else "Non connecté",
            "tab": "gdrive",
        },
        {
            "key": "smtp",
            "name": "Emailing (Cloud HTTPS / SMTP)",
            "ok": smtp_ok,
            "detail": smtp_detail,
            "tab": "emailing",
        },
        {
            "key": "ai",
            "name": "Assistant IA Commercial",
            "ok": True,
            "detail": f"Moteur actif : {ai_cfg.get('provider') or 'builtin'}",
            "tab": "conversion",
        },
        {
            "key": "gateway",
            "name": "Paiement Mobile Money / Carte",
            "ok": bool(gw_cfg.get("enabled")),
            "detail": f"Actif ({gw_cfg.get('provider')})" if gw_cfg.get("enabled") else "Désactivé",
            "tab": "payments",
        },
        {
            "key": "license",
            "name": "Licence SaaS",
            "ok": bool(lic_st.get("valid")),
            "detail": f"Plan {lic_st.get('plan') or 'owner'}" if lic_st.get("valid") else "Inactive",
            "tab": "admin",
        },
    ]
    return jsonify({"items": items})


@app.route("/privacy", methods=["GET"])
def legal_privacy_page():
    ws = db.get_workspace(_active_ws_id())
    return render_template(
        "legal.html",
        doc_kind="privacy",
        page_title="Politique de Confidentialité & Protection des Données",
        workspace=ws,
        updated_date=datetime.now().strftime("%d/%m/%Y"),
    )


@app.route("/terms", methods=["GET"])
def legal_terms_page():
    ws = db.get_workspace(_active_ws_id())
    return render_template(
        "legal.html",
        doc_kind="terms",
        page_title="Conditions Générales d'Utilisation (CGU)",
        workspace=ws,
        updated_date=datetime.now().strftime("%d/%m/%Y"),
    )


# ---------------- CATALOGUE (3 PÔLES + LIVRES E-BOOK & PHYSIQUES) & PLAN SCORPION 90J ----------------


@app.route("/catalogue", methods=["GET"])
@app.route("/boutique", methods=["GET"])
def public_catalog_page():
    ws_id = _public_ws_id()
    ws = db.get_workspace(ws_id)
    rep_code = (request.args.get("rep") or "").strip()[:60]
    items = catalog_hub.list_items(ws_id, active_only=True)
    return render_template("catalog_public.html", workspace=ws, items=items, rep_code=rep_code)


@app.route("/api/catalog/order", methods=["POST"])
def api_catalog_order():
    if not _check_rate_limit("cat_order", max_hits=20, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de commandes envoyées."}), 429
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.create_order(data, workspace_id=_public_ws_id())
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/catalogue/download/<token>", methods=["GET"])
def public_catalog_download(token: str):
    order = catalog_hub.get_order_by_download_token(token)
    if not order:
        return "Lien de téléchargement invalide ou paiement non encore validé.", 404
    durl = (order.get("delivery_url") or "").strip()
    local_path = catalog_hub.resolve_local_ebook_path(durl)
    if local_path:
        return send_file(local_path, as_attachment=True, download_name=os.path.basename(local_path))
    if durl.startswith(("http://", "https://")):
        return redirect(durl)
    return (
        f"<!DOCTYPE html><html lang='fr'><head><meta charset='UTF-8'><title>Téléchargement E-Book</title></head>"
        f"<body style='font-family:Inter,sans-serif;background:#0b1220;color:#f8fafc;display:grid;place-items:center;min-height:100vh;padding:24px;'>"
        f"<div style='max-width:520px;background:#111827;border:1px solid #334155;border-radius:16px;padding:28px;'>"
        f"<h2 style='margin:0 0 8px;color:#fde047;'>📱 E-Book Débloqué — {html_lib.escape(order['item_title'])}</h2>"
        f"<p>Réf. commande : <strong>{html_lib.escape(order['order_ref'])}</strong> · Client : {html_lib.escape(order['customer_name'])}</p>"
        f"<p style='color:#cbd5e1;font-size:14px;'>Votre paiement est confirmé. Pour obtenir le fichier PDF directement sur WhatsApp ou y joindre un lien Drive, téléversez le PDF sur la fiche produit dans le Back-Office.</p>"
        f"</div></body></html>"
    )


@app.route("/api/catalog/items/<int:item_id>/upload-pdf", methods=["POST"])
def api_catalog_upload_pdf(item_id: int):
    if not _record_in_workspace("catalog_items", item_id, _active_ws_id()):
        return jsonify({"ok": False, "error": "Article introuvable."}), 404
    f = request.files.get("file")
    if not f:
        return jsonify({"ok": False, "error": "Fichier PDF/EPUB manquant."}), 400
    res = catalog_hub.save_item_ebook_file(item_id, f.filename or "ebook.pdf", f.read())
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("catalog_ebook_uploaded", f"E-Book attaché item={item_id} ({res['filename']})")
    return jsonify(res)


@app.route("/api/catalog/items/<int:item_id>/upload-image", methods=["POST"])
def api_catalog_upload_image(item_id: int):
    if not _record_in_workspace("catalog_items", item_id, _active_ws_id()):
        return jsonify({"ok": False, "error": "Article introuvable."}), 404
    f = request.files.get("file")
    if not f:
        return jsonify({"ok": False, "error": "Fichier image manquant."}), 400
    res = catalog_hub.save_item_image_file(item_id, f.filename or "image.png", f.read())
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("catalog_image_uploaded", f"Image attachée item={item_id} ({res['filename']})")
    return jsonify(res)


@app.route("/api/catalog/orders/<int:oid>/mark-delivered", methods=["POST"])
def api_catalog_mark_delivered(oid: int):
    ws_id = _active_ws_id()
    res = catalog_hub.mark_order_delivered(oid, base_url=_public_base_url(ws_id))
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("catalog_order_delivered", f"Commande livrée {res.get('order_ref')}")
    return jsonify(res)


@app.route("/api/catalog/orders/<int:oid>/assign-rep", methods=["POST"])
def api_catalog_assign_rep(oid: int):
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.assign_order_rep(oid, data.get("rep_username") or "", ws_id)
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("catalog_order_rep", f"Commande {res.get('order_ref')} attribuée à {res.get('rep_username') or 'Non assigné'}")
    return jsonify(res)


@app.route("/api/catalog/orders/<int:oid>", methods=["DELETE"])
def api_catalog_delete_order(oid: int):
    if _get_setting("auth_enabled", "0") == "1" and session.get("role") != "admin":
        return jsonify({"ok": False, "error": "Réservé aux administrateurs."}), 403
    ws_id = _active_ws_id()
    res = catalog_hub.delete_order(oid, ws_id)
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("catalog_order_deleted", f"Commande supprimée {res.get('order_ref')} (paiements={res.get('deleted_payments')})")
    return jsonify(res)


@app.route("/api/catalog/items", methods=["GET", "POST"])
def api_catalog_items():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        res = catalog_hub.create_item(ws_id, data)
        if not res.get("ok"):
            return jsonify(res), 400
        return jsonify(res), 201
    cat = (request.args.get("category") or "").strip()
    return jsonify({"items": catalog_hub.list_items(ws_id, category=cat, active_only=False)})


@app.route("/api/catalog/items/<int:item_id>", methods=["PUT", "DELETE"])
def api_catalog_item_detail(item_id: int):
    if not _record_in_workspace("catalog_items", item_id, _active_ws_id()):
        return jsonify({"ok": False, "error": "Article introuvable."}), 404
    if request.method == "DELETE":
        return jsonify(catalog_hub.delete_item(item_id))
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.update_item(item_id, data)
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/catalog/orders", methods=["GET"])
def api_catalog_orders():
    return jsonify({"orders": catalog_hub.list_orders(_active_ws_id())})


@app.route("/api/catalog/orders/<int:oid>/confirm-payment", methods=["POST"])
def api_catalog_confirm_payment(oid: int):
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.confirm_order_payment(
        oid,
        payment_ref=data.get("payment_ref") or "",
        base_url=_public_base_url(ws_id),
    )
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("catalog_payment_confirmed", f"Commande {res.get('order_ref')} validée")
    return jsonify(res)


@app.route("/bon/<code_or_channel>", methods=["GET", "POST"])
def public_voucher_page(code_or_channel: str):
    ws_id = _active_ws_id()
    ws = db.get_workspace(ws_id)
    rep_code = (request.args.get("rep") or request.form.get("rep") or "").strip()[:60]
    code_clean = re.sub(r"[^A-Z0-9_-]", "", (code_or_channel or "VIP15K").strip().upper())[:32] or "VIP15K"
    if request.method == "POST":
        if not _check_rate_limit("voucher_claim", max_hits=15, window_sec=60):
            return render_template("voucher_public.html", workspace=ws, code_display=code_clean, rep_code=rep_code, voucher=None, error="Trop de demandes."), 429
        res = catalog_hub.claim_voucher(code_clean, dict(request.form), workspace_id=ws_id)
        if not res.get("ok"):
            return render_template("voucher_public.html", workspace=ws, code_display=code_clean, rep_code=rep_code, voucher=None, error=res.get("error"))
        return render_template("voucher_public.html", workspace=ws, code_display=code_clean, rep_code=rep_code, voucher=res["voucher"], error=None)
    return render_template("voucher_public.html", workspace=ws, code_display=code_clean, rep_code=rep_code, voucher=None, error=None)


@app.route("/api/scorpion/claim", methods=["POST"])
def api_scorpion_claim():
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.claim_voucher(data.get("code") or "VIP15K", data, workspace_id=_active_ws_id())
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/scorpion/dashboard", methods=["GET"])
def api_scorpion_dashboard():
    ws_id = _active_ws_id()
    return jsonify(catalog_hub.get_scorpion_dashboard(ws_id, _public_base_url(ws_id)))


@app.route("/api/scorpion/vouchers/generate", methods=["POST"])
def api_scorpion_vouchers_generate():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.generate_voucher_batch(
        workspace_id=ws_id,
        channel_tag=data.get("channel_tag") or "ZED-01",
        count=int(data.get("count") or 1),
        rep_username=data.get("rep_username") or "",
        value_amount=float(data.get("value_amount") or 15000),
        expiry_days=int(data.get("expiry_days") or 14),
    )
    _log_audit("scorpion_vouchers", f"Génération {res.get('count')} bon(s) canal={data.get('channel_tag')}")
    return jsonify(res), 201


@app.route("/api/scorpion/vouchers/<int:vid>/checkin", methods=["POST"])
def api_scorpion_voucher_checkin(vid: int):
    if not _record_in_workspace("privilege_vouchers", vid, _active_ws_id()):
        return jsonify({"ok": False, "error": "Bon introuvable."}), 404
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.checkin_voucher(vid, send_bonus_data=bool(data.get("send_bonus_data", True)))
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("scorpion_checkin", f"Check-in bon id={vid}")
    return jsonify(res)


@app.route("/api/scorpion/followup/send", methods=["POST"])
def api_scorpion_followup_send():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.send_scorpion_followup(
        contact_id=int(data.get("contact_id") or 0),
        stage=(data.get("stage") or "j1").strip().lower(),
        channel=(data.get("channel") or "whatsapp").strip().lower(),
        workspace_id=ws_id,
        custom_message=data.get("message") or "",
    )
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/scorpion/vouchers/checkin-by-code", methods=["POST"])
def api_scorpion_voucher_checkin_by_code():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.checkin_voucher_by_code(
        code=data.get("code") or "",
        workspace_id=ws_id,
        send_bonus_data=bool(data.get("send_bonus_data", True)),
    )
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("scorpion_checkin_code", f"Check-in code={data.get('code')}")
    return jsonify(res)


@app.route("/api/scorpion/followup/batch", methods=["POST"])
def api_scorpion_followup_batch():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.send_scorpion_followup_batch(
        workspace_id=ws_id,
        channel=(data.get("channel") or "whatsapp").strip().lower(),
        max_count=int(data.get("max_count") or 10),
    )
    _log_audit("scorpion_followup_batch", f"Lot relance 1-3-7 envoyés={res.get('sent')}")
    return jsonify(res)


@app.route("/scorpion/vouchers/print", methods=["GET"])
def admin_scorpion_vouchers_print():
    ws_id = _active_ws_id()
    ws = db.get_workspace(ws_id)
    ch = (request.args.get("channel") or "").strip().upper()
    vouchers = catalog_hub.list_vouchers_for_print(
        workspace_id=ws_id,
        channel_tag=ch,
        limit=18,
        public_base_url=_public_base_url(ws_id),
    )
    return render_template("vouchers_print.html", workspace=ws, vouchers=vouchers, channel_filter=ch)


# ---------------- GROWTH PACKS A, B, C: REP PORTAL, QUIZ, CERTIFICATES, B2B & AUTOPILOT ----------------


@app.route("/mon-equipe/<token>", methods=["GET"])
def public_rep_portal(token: str):
    parsed = growth_pack.verify_rep_portal_token(token)
    if not parsed:
        return "Lien Portail Collaborateur invalide.", 403
    ws_id = parsed["workspace_id"]
    ws = db.get_workspace(ws_id)
    base = _public_base_url(ws_id)
    data = growth_pack.get_rep_portal_data(parsed["username"], ws_id, base)
    if not data:
        return "Collaborateur introuvable.", 404
    return render_template(
        "rep_portal.html",
        workspace=ws,
        base_url=base,
        rep=data["rep"],
        currency=data["currency"],
        commission_pct=data["commission_pct"],
        balance=data["balance"],
        catalog_commissions=data["catalog_commissions"],
        leads=data["leads"],
        orders=data["orders"],
        payouts=data["payouts"],
    )


@app.route("/api/growth/commissions", methods=["GET"])
def api_growth_commissions():
    return jsonify(growth_pack.get_commission_summary(_active_ws_id()))


@app.route("/api/growth/commissions/payout", methods=["POST"])
def api_growth_commission_payout():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = growth_pack.record_commission_payout(ws_id, data, created_by=(session.get("username") or "admin"))
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("commission_payout", f"Versement {res['payout']['amount']} ({res['payout']['payee_key']})")
    return jsonify(res), 201


@app.route("/api/catalog/validate-voucher", methods=["POST"])
def api_catalog_validate_voucher():
    data = request.get_json(force=True, silent=True) or {}
    res = catalog_hub.validate_voucher_code(data.get("code") or "", _active_ws_id())
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/test-niveau", methods=["GET", "POST"])
def public_placement_test():
    ws_id = _public_ws_id()
    ws = db.get_workspace(ws_id)
    rep_code = (request.args.get("rep") or request.form.get("rep") or "").strip()[:60]
    if request.method == "POST":
        if not _check_rate_limit("quiz_submit", max_hits=15, window_sec=60):
            return render_template("placement_test.html", workspace=ws, questions=growth_pack.PLACEMENT_QUESTIONS, rep_code=rep_code, result=None, error="Trop de soumissions."), 429
        answers = {q["id"]: request.form.get(q["id"]) for q in growth_pack.PLACEMENT_QUESTIONS}
        res = growth_pack.submit_placement_test({
            "full_name": request.form.get("full_name"),
            "phone": request.form.get("phone"),
            "email": request.form.get("email"),
            "rep": rep_code,
            "answers": answers,
        }, workspace_id=ws_id)
        if not res.get("ok"):
            return render_template("placement_test.html", workspace=ws, questions=growth_pack.PLACEMENT_QUESTIONS, rep_code=rep_code, result=None, error=res.get("error"))
        return render_template("placement_test.html", workspace=ws, questions=growth_pack.PLACEMENT_QUESTIONS, rep_code=rep_code, result=res, error=None)
    return render_template("placement_test.html", workspace=ws, questions=growth_pack.PLACEMENT_QUESTIONS, rep_code=rep_code, result=None, error=None)


@app.route("/api/placement-test", methods=["POST"])
def api_placement_test_submit():
    data = request.get_json(force=True, silent=True) or {}
    res = growth_pack.submit_placement_test(data, workspace_id=_active_ws_id())
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/growth/placement-tests", methods=["GET"])
def api_growth_placement_tests():
    return jsonify({"items": growth_pack.list_placement_tests(_active_ws_id())})


@app.route("/certificat/<cert_code>", methods=["GET"])
def public_certificate_view(cert_code: str):
    cert = growth_pack.get_certificate_by_code(cert_code)
    if cert:
        ws_id = int(cert.get("workspace_id") or 1)
        ws = db.get_workspace(ws_id)
        base = _public_base_url(ws_id)
        verify_url = f"{base}/verifier/{cert['cert_code']}" if base.startswith("http") else f"/verifier/{cert['cert_code']}"
        linkedin_url = client_value_hub.build_linkedin_cert_url(
            program_title=cert.get("program_title") or "Certificat MSF GROUP",
            cert_code=cert.get("cert_code") or "",
            verify_url=verify_url,
            issued_date=cert.get("issued_date") or "",
            org_name=ws.get("name") or "MSF GROUP",
        )
        return render_template("certificate_view.html", workspace=ws, cert=cert, verify_url=verify_url, linkedin_url=linkedin_url)
    acad = academy_hub.get_certificate_by_code(cert_code)
    if acad:
        acert = acad["certificate"]
        aws = acad["workspace"]
        ws_id = int(acert.get("workspace_id") or 1)
        base = _public_base_url(ws_id)
        v_url = f"{base}/certificat/{acert['certificate_code']}" if base.startswith("http") else f"/certificat/{acert['certificate_code']}"
        linkedin_url = client_value_hub.build_linkedin_cert_url(
            program_title=acert.get("course_name") or acert.get("cohort_title") or "Certificat MSF GROUP",
            cert_code=acert.get("certificate_code") or "",
            verify_url=v_url,
            issued_date=acert.get("certificate_issued_at") or "",
            org_name=aws.get("name") or "MSF GROUP",
        )
        return render_template("certificate_public.html", workspace=aws, cert=acert, verify_url=v_url, linkedin_url=linkedin_url)
    return "Certificat introuvable.", 404


@app.route("/verifier/<cert_code>", methods=["GET"])
def public_certificate_verify(cert_code: str):
    cert = growth_pack.get_certificate_by_code(cert_code)
    ws = db.get_workspace(int(cert["workspace_id"]) if cert else _active_ws_id())
    return render_template("certificate_verify.html", workspace=ws, cert=cert, code=cert_code)


@app.route("/api/growth/certificates", methods=["GET", "POST"])
def api_growth_certificates():
    ws_id = _active_ws_id()
    base = _public_base_url(ws_id)
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        res = growth_pack.issue_certificate(ws_id, data, public_base_url=base)
        if not res.get("ok"):
            return jsonify(res), 400
        _log_audit("certificate_issued", f"Certificat {res['certificate']['cert_code']} pour {res['certificate']['student_name']}")
        return jsonify(res), 201
    return jsonify({"items": growth_pack.list_certificates(ws_id, public_base_url=base)})


@app.route("/api/growth/partners", methods=["GET", "POST"])
def api_growth_partners():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        res = growth_pack.create_partner(ws_id, data)
        if not res.get("ok"):
            return jsonify(res), 400
        _log_audit("b2b_partner_added", f"{res['item']['partner_type']}: {res['item']['org_name']}")
        return jsonify(res), 201
    ptype = (request.args.get("partner_type") or "").strip()
    return jsonify(growth_pack.list_partners(ws_id, partner_type=ptype))


@app.route("/api/growth/partners/<int:pid>", methods=["PUT", "DELETE"])
def api_growth_partner_detail(pid: int):
    if not _record_in_workspace("b2b_partners", pid, _active_ws_id()):
        return jsonify({"ok": False, "error": "Partenaire introuvable."}), 404
    if request.method == "DELETE":
        return jsonify(growth_pack.delete_partner(pid))
    data = request.get_json(force=True, silent=True) or {}
    res = growth_pack.update_partner(pid, data)
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/growth/autopilot", methods=["GET", "POST"])
def api_growth_autopilot():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        cfg = growth_pack.save_autopilot_settings(ws_id, data)
        _log_audit("scorpion_autopilot", f"137={cfg['auto_137']} sat={cfg['auto_sat_remind']} weekly={cfg['auto_weekly_brief']}")
        return jsonify(cfg)
    return jsonify(growth_pack.get_autopilot_settings(ws_id))


@app.route("/api/growth/weekly-brief/send", methods=["POST"])
def api_growth_weekly_brief_send():
    res = growth_pack.send_weekly_director_brief(_active_ws_id())
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


# ---------------- CRM & CROISSANCE : 5 FONCTIONS CLOSING & GROWTH HUB ----------------


@app.route("/api/growth/dialer/queue", methods=["GET"])
def api_growth_dialer_queue():
    try:
        min_score = int(request.args.get("min_score") or 0)
    except ValueError:
        min_score = 0
    try:
        stale_days = int(request.args.get("stale_days") or 0)
    except ValueError:
        stale_days = 0
    try:
        limit = int(request.args.get("limit") or 50)
    except ValueError:
        limit = 50
    only_phone = (request.args.get("only_with_phone") or "").strip().lower() in ("1", "true", "yes")
    res = growth_hub.get_dialer_queue(
        workspace_id=_active_ws_id(),
        tag=(request.args.get("tag") or "").strip(),
        status=(request.args.get("status") or "").strip(),
        min_score=min_score,
        stale_days=stale_days,
        search=(request.args.get("search") or "").strip(),
        only_with_phone=only_phone,
        limit=limit,
    )
    return jsonify(res)


@app.route("/api/growth/dialer/outcome", methods=["POST"])
def api_growth_dialer_outcome():
    data = request.get_json(force=True, silent=True) or {}
    try:
        cid = int(data.get("contact_id") or 0)
    except (TypeError, ValueError):
        cid = 0
    try:
        next_days = int(data.get("next_followup_days") or 0)
    except (TypeError, ValueError):
        next_days = 0
    if cid <= 0:
        return jsonify({"ok": False, "error": "contact_id invalide"}), 400
    res = growth_hub.log_dialer_outcome(
        contact_id=cid,
        outcome=(data.get("outcome") or "").strip(),
        note=(data.get("note") or "").strip(),
        next_followup_days=next_days,
        workspace_id=_active_ws_id(),
    )
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("growth_dialer_outcome", f"cid={cid} outcome={res.get('outcome')}")
    return jsonify(res)


@app.route("/api/growth/funnel-roi", methods=["GET"])
def api_growth_funnel_roi():
    return jsonify(growth_hub.get_conversion_funnel_roi(_active_ws_id()))


@app.route("/api/growth/reactivation", methods=["GET"])
def api_growth_reactivation():
    try:
        stale_days = int(request.args.get("stale_days") or 7)
    except ValueError:
        stale_days = 7
    return jsonify(growth_hub.get_reactivation_radar(_active_ws_id(), stale_days=stale_days))


@app.route("/api/growth/referrals", methods=["GET"])
def api_growth_referrals():
    ws_id = _active_ws_id()
    return jsonify(growth_hub.get_referral_hub(ws_id, _public_base_url(ws_id)))


@app.route("/api/growth/referrals/ambassador", methods=["POST"])
def api_growth_referrals_ambassador():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    try:
        cid = int(data.get("contact_id") or 0)
    except (TypeError, ValueError):
        cid = 0
    if cid <= 0:
        return jsonify({"ok": False, "error": "contact_id invalide"}), 400
    res = growth_hub.activate_ambassador(cid, ws_id, _public_base_url(ws_id))
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("growth_ambassador_activate", f"cid={cid} code={res.get('referral_code')}")
    return jsonify(res)


@app.route("/api/growth/referrals/reward", methods=["POST"])
def api_growth_referrals_reward():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    try:
        cid = int(data.get("contact_id") or 0)
    except (TypeError, ValueError):
        cid = 0
    try:
        amt = float(data.get("amount") or 0)
    except (TypeError, ValueError):
        amt = 0.0
    if cid <= 0:
        return jsonify({"ok": False, "error": "contact_id invalide"}), 400
    res = growth_hub.grant_referral_reward(
        contact_id=cid,
        reward_label=(data.get("reward_label") or "").strip(),
        amount=amt,
        notes=(data.get("notes") or "").strip(),
        workspace_id=ws_id,
    )
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("growth_referral_reward", f"cid={cid} amount={amt}")
    return jsonify(res), 201


@app.route("/api/growth/playbooks", methods=["GET", "POST"])
def api_growth_playbooks():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        res = growth_hub.save_playbook(ws_id, data)
        if not res.get("ok"):
            return jsonify(res), 400
        _log_audit("growth_playbook_create", res["item"]["title"])
        return jsonify(res), 201
    cat = (request.args.get("category") or "").strip()
    return jsonify({"items": growth_hub.list_playbooks(ws_id, category=cat)})


@app.route("/api/growth/playbooks/<int:pid>", methods=["PUT", "DELETE"])
def api_growth_playbook_item(pid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        res = growth_hub.delete_playbook(pid, ws_id)
        if not res.get("ok"):
            return jsonify({"ok": False, "error": "Playbook introuvable"}), 404
        return jsonify(res)
    data = request.get_json(force=True, silent=True) or {}
    res = growth_hub.save_playbook(ws_id, data, pid=pid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/growth/playbooks/<int:pid>/track", methods=["POST"])
def api_growth_playbook_track(pid: int):
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = growth_hub.record_playbook_event(
        pid=pid,
        variant=(data.get("variant") or "A").strip(),
        metric=(data.get("metric") or "").strip(),
        workspace_id=ws_id,
    )
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


# ---------------- PILOTAGE : SALLE CODIR 3D & PLAN D'ACTION STRATÉGIQUE ----------------


@app.route("/api/codir/state", methods=["GET"])
def api_codir_state():
    ws_id = _active_ws_id()
    return jsonify(codir_hub.get_codir_state(ws_id, _public_base_url(ws_id)))


@app.route("/api/codir/strategy", methods=["PUT", "POST"])
def api_codir_strategy():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = codir_hub.update_strategy(ws_id, data)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("codir_strategy_update", res["strategy"]["title"])
    return jsonify(res)


@app.route("/api/codir/pillars", methods=["POST"])
def api_codir_pillar_create():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = codir_hub.save_pillar(ws_id, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/codir/pillars/<int:pid>", methods=["PUT", "DELETE"])
def api_codir_pillar_item(pid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        res = codir_hub.delete_pillar(ws_id, pid)
        if not res.get("ok"):
            return jsonify({"ok": False, "error": "Pilier introuvable"}), 404
        return jsonify(res)
    data = request.get_json(force=True, silent=True) or {}
    res = codir_hub.save_pillar(ws_id, data, pid=pid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/codir/kpis", methods=["POST"])
def api_codir_kpi_create():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = codir_hub.save_kpi(ws_id, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/codir/kpis/<int:kid>", methods=["PUT", "DELETE"])
def api_codir_kpi_item(kid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        res = codir_hub.delete_kpi(ws_id, kid)
        if not res.get("ok"):
            return jsonify({"ok": False, "error": "KPI introuvable"}), 404
        return jsonify(res)
    data = request.get_json(force=True, silent=True) or {}
    res = codir_hub.save_kpi(ws_id, data, kid=kid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/codir/actions", methods=["POST"])
def api_codir_action_create():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = codir_hub.save_action(ws_id, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/codir/actions/<int:aid>", methods=["PUT", "DELETE"])
def api_codir_action_item(aid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        res = codir_hub.delete_action(ws_id, aid)
        if not res.get("ok"):
            return jsonify({"ok": False, "error": "Action introuvable"}), 404
        return jsonify(res)
    data = request.get_json(force=True, silent=True) or {}
    res = codir_hub.save_action(ws_id, data, aid=aid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/codir/seats", methods=["POST"])
def api_codir_seat_create():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = codir_hub.save_seat(ws_id, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/codir/seats/<int:sid>", methods=["PUT", "DELETE"])
def api_codir_seat_item(sid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        res = codir_hub.delete_seat(ws_id, sid)
        if not res.get("ok"):
            return jsonify({"ok": False, "error": "Membre introuvable"}), 404
        return jsonify(res)
    data = request.get_json(force=True, silent=True) or {}
    res = codir_hub.save_seat(ws_id, data, sid=sid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/codir/plan-strategique", methods=["GET"])
def view_codir_strategic_plan():
    ws_id = _active_ws_id()
    base = _public_base_url(ws_id)
    state_data = codir_hub.get_codir_state(ws_id, base)
    html_out = render_template("codir_plan.html", base_url=base, **state_data)
    if (request.args.get("download") or "").strip() in ("1", "true", "yes"):
        return Response(
            html_out,
            mimetype="text/html; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="Plan_Action_Strategique_CODIR.html"'},
        )
    return html_out


@app.route("/api/codir/export-xlsx", methods=["GET"])
def api_codir_export_xlsx():
    ws_id = _active_ws_id()
    buf = codir_hub.export_codir_plan_xlsx(ws_id, _public_base_url(ws_id))
    return send_file(
        buf,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="Plan_Action_Strategique_CODIR.xlsx",
    )


# ---------------- PILOTAGE : 5 MODULES DIRECTION & STRATÉGIE ----------------


@app.route("/api/pilotage/pnl", methods=["GET"])
def api_pilotage_pnl():
    return jsonify(pilotage_hub.get_finance_pnl(_active_ws_id()))


@app.route("/api/pilotage/pnl/export-xlsx", methods=["GET"])
def api_pilotage_pnl_xlsx():
    buf = pilotage_hub.export_pnl_xlsx(_active_ws_id())
    return send_file(
        buf,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="Tresorerie_PnL_MSF.xlsx",
    )


@app.route("/api/pilotage/expenses", methods=["POST"])
def api_pilotage_expense_create():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = pilotage_hub.save_expense(ws_id, data)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("pilotage_expense_add", f"{res['item']['label']} ({res['item']['amount']})")
    return jsonify(res), 201


@app.route("/api/pilotage/expenses/<int:eid>", methods=["DELETE"])
def api_pilotage_expense_delete(eid: int):
    res = pilotage_hub.delete_expense(_active_ws_id(), eid)
    if not res.get("ok"):
        return jsonify({"ok": False, "error": "Dépense introuvable"}), 404
    return jsonify(res)


@app.route("/api/pilotage/okrs", methods=["GET", "POST"])
def api_pilotage_okrs():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        res = pilotage_hub.save_team_okr(ws_id, data)
        if not res.get("ok"):
            return jsonify(res), 400
        return jsonify(res), 201
    pm = (request.args.get("period_month") or "").strip()
    return jsonify(pilotage_hub.list_team_okrs(ws_id, pm))


@app.route("/api/pilotage/okrs/<int:oid>", methods=["PUT", "DELETE"])
def api_pilotage_okr_item(oid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        res = pilotage_hub.delete_team_okr(ws_id, oid)
        if not res.get("ok"):
            return jsonify({"ok": False, "error": "Objectif introuvable"}), 404
        return jsonify(res)
    data = request.get_json(force=True, silent=True) or {}
    res = pilotage_hub.save_team_okr(ws_id, data, oid=oid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/pilotage/minutes", methods=["GET", "POST"])
def api_pilotage_minutes():
    ws_id = _active_ws_id()
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        res = pilotage_hub.save_codir_minute(ws_id, data)
        if not res.get("ok"):
            return jsonify(res), 400
        return jsonify(res), 201
    return jsonify({"items": pilotage_hub.list_codir_minutes(ws_id)})


@app.route("/api/pilotage/minutes/<int:mid>", methods=["PUT", "DELETE"])
def api_pilotage_minute_item(mid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        res = pilotage_hub.delete_codir_minute(ws_id, mid)
        if not res.get("ok"):
            return jsonify({"ok": False, "error": "PV introuvable"}), 404
        return jsonify(res)
    data = request.get_json(force=True, silent=True) or {}
    res = pilotage_hub.save_codir_minute(ws_id, data, mid=mid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/pilotage/minutes/<int:mid>/dispatch", methods=["POST"])
def api_pilotage_minute_dispatch(mid: int):
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = pilotage_hub.dispatch_codir_minute(ws_id, mid, channel=(data.get("channel") or "both").strip())
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("codir_pv_dispatch", f"mid={mid} wa={res.get('sent_wa')} em={res.get('sent_email')}")
    return jsonify(res)


@app.route("/codir/pv/<int:mid>", methods=["GET"])
def view_codir_pv(mid: int):
    ws_id = _active_ws_id()
    pv = pilotage_hub.get_codir_minute(ws_id, mid)
    if not pv:
        return "Procès-verbal CODIR introuvable.", 404
    base = _public_base_url(ws_id)
    st = codir_hub.get_codir_state(ws_id, base)
    return render_template("codir_pv.html", pv=pv, workspace=st["workspace"], actions=st["actions"], base_url=base)


@app.route("/api/pilotage/health", methods=["GET"])
def api_pilotage_health():
    return jsonify(pilotage_hub.get_health_radar(_active_ws_id()))


@app.route("/api/pilotage/simulate", methods=["POST"])
def api_pilotage_simulate():
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(pilotage_hub.simulate_what_if(_active_ws_id(), data))


@app.route("/api/pilotage/copilot", methods=["POST"])
def api_pilotage_copilot():
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(pilotage_hub.ask_executive_copilot(_active_ws_id(), data.get("question") or ""))


# ---------------- RÉSEAU COMMERCIAL 500 AMBASSADEURS (CBA) ----------------


@app.route("/cba/rejoindre", methods=["GET"])
def public_cba_register():
    ws_id = _public_ws_id()
    base = _public_base_url(ws_id)
    ws = db.get_workspace(ws_id)
    cfg = cba_hub.get_cba_settings(ws_id)
    return render_template(
        "cba_register.html",
        workspace=ws,
        base_url=base,
        zones=cba_hub.CBA_ZONES,
        settings=cfg,
        currency=ws.get("currency") or "FCFA",
        catalog_commissions=cba_hub.build_catalog_commissions(ws_id, cfg),
    )


@app.route("/api/cba/apply", methods=["POST"])
def api_cba_apply():
    if not _check_rate_limit(f"cba_apply:{request.remote_addr}", 15, 300):
        return jsonify({"ok": False, "error": "Trop de candidatures envoyées. Réessayez dans quelques minutes."}), 429
    ws_id = _public_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = cba_hub.apply_ambassador(data, workspace_id=ws_id, public_base_url=_public_base_url(ws_id))
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("cba_apply", f"{res['ambassador']['cba_code']} ({res['ambassador']['full_name']})")
    return jsonify(res), 201 if not res.get("already_registered") else 200


@app.route("/cba/espace/<token>", methods=["GET"])
def public_cba_portal(token: str):
    data = cba_hub.get_portal_data(token, request.host_url.rstrip("/"))
    if not data:
        return "Lien Espace Ambassadeur CBA invalide ou expiré.", 403
    ws_id = int(data["workspace"].get("id") or 1)
    return render_template("cba_portal.html", base_url=_public_base_url(ws_id), **data)


@app.route("/cba/charte/<token>", methods=["GET"])
def public_cba_charter(token: str):
    data = cba_hub.get_portal_data(token, request.host_url.rstrip("/"))
    if not data:
        return "Lien Fiche d'Engagement CBA invalide.", 403
    ws_id = int(data["workspace"].get("id") or 1)
    return render_template("cba_charter.html", base_url=_public_base_url(ws_id), **data)


@app.route("/cba/prospect", methods=["GET"])
def public_cba_prospect_form():
    ws_id = _public_ws_id()
    code = (request.args.get("code") or request.args.get("rep") or "").strip().upper()
    ws = db.get_workspace(ws_id)
    cfg = cba_hub.get_cba_settings(ws_id)
    return render_template(
        "cba_prospect_form.html",
        workspace=ws,
        prefill_code=code,
        settings=cfg,
        currency=ws.get("currency") or "FCFA",
        catalog_commissions=cba_hub.build_catalog_commissions(ws_id, cfg),
    )


@app.route("/api/cba/prospect", methods=["POST"])
def api_cba_prospect():
    if not _check_rate_limit(f"cba_prosp:{request.remote_addr}", 30, 300):
        return jsonify({"ok": False, "error": "Trop de soumissions. Réessayez plus tard."}), 429
    data = request.get_json(force=True, silent=True) or {}
    res = cba_hub.register_cba_prospect(data, workspace_id=_public_ws_id())
    if not res.get("ok"):
        return jsonify(res), 409 if res.get("conflict") else 400
    _log_audit("cba_prospect", f"{res['item']['prospect_code']} -> {res['item']['ambassador_code']}")
    return jsonify(res), 201


@app.route("/api/cba/admin/overview", methods=["GET"])
def api_cba_admin_overview():
    ws_id = _active_ws_id()
    return jsonify(cba_hub.get_cba_admin_overview(ws_id, _public_base_url(ws_id)))


@app.route("/api/cba/admin/ambassadors/<int:aid>", methods=["PUT", "DELETE"])
def api_cba_admin_ambassador_item(aid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        res = cba_hub.delete_ambassador(ws_id, aid)
        if not res.get("ok"):
            return jsonify({"ok": False, "error": "Ambassadeur introuvable"}), 404
        return jsonify(res)
    data = request.get_json(force=True, silent=True) or {}
    res = cba_hub.update_ambassador(ws_id, aid, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/cba/admin/ambassadors/<int:aid>/evaluate", methods=["POST"])
def api_cba_admin_evaluate(aid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = cba_hub.evaluate_ambassador(_active_ws_id(), aid, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/cba/admin/prospects/<int:pid>", methods=["PUT"])
def api_cba_admin_prospect_update(pid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = cba_hub.update_prospect(_active_ws_id(), pid, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/cba/admin/prospects/<int:pid>/validate-payment", methods=["POST"])
def api_cba_admin_validate_payment(pid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = cba_hub.validate_prospect_payment(_active_ws_id(), pid, data)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("cba_validate_payment", f"pid={pid} comm={res['item']['commission_amount']}")
    return jsonify(res)


@app.route("/api/cba/admin/prospects/<int:pid>/pay-commission", methods=["POST"])
def api_cba_admin_pay_commission(pid: int):
    res = cba_hub.mark_commission_paid(_active_ws_id(), pid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/cba/admin/settings", methods=["GET", "PUT"])
def api_cba_admin_settings():
    ws_id = _active_ws_id()
    if request.method == "PUT":
        data = request.get_json(force=True, silent=True) or {}
        return jsonify({"ok": True, "settings": cba_hub.save_cba_settings(ws_id, data)})
    return jsonify({"settings": cba_hub.get_cba_settings(ws_id)})


@app.route("/api/cba/admin/export-xlsx", methods=["GET"])
def api_cba_admin_export_xlsx():
    ws_id = _active_ws_id()
    buf = cba_hub.export_cba_xlsx(ws_id, _public_base_url(ws_id))
    return send_file(
        buf,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="Reseau_CBA_500_MSF.xlsx",
    )


# ---------------- FUTURISTE & REEL : JARVIS, RADAR, AGENT WA 24/7, ABM & WHAT-IF ----------------


@app.route("/api/future/jarvis", methods=["POST"])
def api_future_jarvis():
    data = request.get_json(force=True, silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    ws_id = _active_ws_id()
    res = future_lab.execute_jarvis_command(
        prompt=prompt,
        workspace_id=ws_id,
        username=str(session.get("username") or ""),
    )
    return jsonify(res)


@app.route("/api/future/intent-radar", methods=["GET"])
def api_future_intent_radar():
    ws_id = _active_ws_id()
    limit = min(100, max(5, int(request.args.get("limit", 40))))
    return jsonify(future_lab.get_intent_radar(workspace_id=ws_id, limit=limit))


@app.route("/api/future/wa-agent", methods=["GET"])
def api_future_wa_agent_dashboard():
    ws_id = _active_ws_id()
    return jsonify(future_lab.get_wa_agent_dashboard(workspace_id=ws_id))


@app.route("/api/future/wa-agent/config", methods=["POST"])
def api_future_wa_agent_config():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    cfg = future_lab.save_wa_agent_config(
        enabled=bool(data.get("enabled", False)),
        mode=(data.get("mode") or "copilot"),
        rep_username=(data.get("rep_username") or ""),
        hours=(data.get("hours") or "24_7"),
        escalation_keywords=(data.get("escalation_keywords") or ""),
        workspace_id=ws_id,
    )
    _log_audit("wa_agent_config", f"Agent WA enabled={cfg['enabled']} mode={cfg['mode']} hours={cfg['hours']}")
    return jsonify({"ok": True, "config": cfg})


@app.route("/api/future/wa-agent/simulate", methods=["POST"])
def api_future_wa_agent_simulate():
    data = request.get_json(force=True, silent=True) or {}
    ws_id = _active_ws_id()
    res = future_lab.analyze_and_draft_wa_reply(
        incoming_text=(data.get("message") or "").strip(),
        push_name=(data.get("push_name") or "Prospect").strip(),
        workspace_id=ws_id,
        rep_username=(data.get("rep_username") or "").strip(),
    )
    return jsonify({"ok": True, **res})


@app.route("/api/future/wa-agent/drafts/<int:log_id>/approve", methods=["POST"])
def api_future_wa_agent_approve(log_id: int):
    if not _record_in_workspace("wa_agent_logs", log_id, _active_ws_id()):
        return jsonify({"ok": False, "error": "Brouillon introuvable."}), 404
    data = request.get_json(silent=True) or {}
    edited = data.get("reply_text") if "reply_text" in data else None
    res = future_lab.approve_wa_agent_draft(log_id, edited_reply=edited)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("wa_agent_approve", f"log_id={log_id} envoyé")
    return jsonify(res)


@app.route("/api/future/wa-agent/drafts/<int:log_id>/dismiss", methods=["POST"])
def api_future_wa_agent_dismiss(log_id: int):
    if not _record_in_workspace("wa_agent_logs", log_id, _active_ws_id()):
        return jsonify({"ok": False, "error": "Brouillon introuvable."}), 404
    res = future_lab.dismiss_wa_agent_draft(log_id)
    return jsonify(res)


@app.route("/api/future/abm", methods=["GET"])
def api_future_abm_list():
    ws_id = _active_ws_id()
    min_contacts = max(1, int(request.args.get("min_contacts", 2)))
    q = (request.args.get("q") or "").strip()
    limit = min(100, max(5, int(request.args.get("limit", 50))))
    return jsonify(future_lab.get_abm_accounts(workspace_id=ws_id, min_contacts=min_contacts, q=q, limit=limit))


@app.route("/api/future/abm/<path:domain>/tag", methods=["POST"])
def api_future_abm_tag(domain: str):
    ws_id = _active_ws_id()
    res = future_lab.tag_abm_account(domain, workspace_id=ws_id)
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("abm_tag", f"Grand compte @{domain} tagué ({res['contacts_tagged']} contacts)")
    return jsonify(res)


@app.route("/api/future/abm/<path:domain>/pitch", methods=["POST"])
def api_future_abm_pitch(domain: str):
    ws_id = _active_ws_id()
    res = future_lab.generate_abm_pitch(domain, workspace_id=ws_id)
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/future/abm/<path:domain>", methods=["GET"])
def api_future_abm_detail(domain: str):
    ws_id = _active_ws_id()
    res = future_lab.get_abm_account_detail(domain, workspace_id=ws_id)
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/future/whatif/simulate", methods=["POST"])
def api_future_whatif_simulate():
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(future_lab.run_whatif_simulation(data, workspace_id=_active_ws_id()))


@app.route("/api/future/whatif/commit", methods=["POST"])
def api_future_whatif_commit():
    data = request.get_json(force=True, silent=True) or {}
    res = future_lab.commit_whatif_plan(data, workspace_id=_active_ws_id())
    _log_audit("whatif_commit", f"Plan 90j converti en {res.get('tasks_created', 0)} tâche(s) CRM")
    return jsonify(res)


# ---------------- ROUTINES MATIN & RAPPORTS SOIR EQUIPE (9 PROFILS MSF) ----------------


@app.route("/rapport-equipe/<token>", methods=["GET"])
def public_team_daily_report_page(token: str):
    m = team_ops_hub.get_member_by_token(token)
    if not m:
        return "Lien de rapport collaborateur introuvable.", 404
    ws_id = int(m.get("workspace_id") or 1)
    ws = db.get_workspace(ws_id)
    rdate = team_ops_hub._local_now(ws_id).strftime("%Y-%m-%d")
    tasks = team_ops_hub.get_tasks_for_member_on_date(m, rdate)
    with db.get_conn() as conn:
        rep = conn.execute(
            "SELECT * FROM team_ops_reports WHERE member_id = ? AND report_date = ?",
            (m["id"], rdate),
        ).fetchone()
    rep_dict = dict(rep) if rep else None
    completed_set = set()
    if rep_dict:
        try:
            completed_set = set(json.loads(rep_dict.get("completed_tasks_json") or "[]"))
        except Exception:
            completed_set = set()
    return render_template(
        "team_daily_report.html",
        member=m,
        workspace=ws,
        date_fr=team_ops_hub._format_date_fr(rdate),
        tasks=tasks,
        existing_report=rep_dict,
        completed_set=completed_set,
    )


@app.route("/rapport-equipe/<token>/submit", methods=["POST"])
def public_team_daily_report_submit(token: str):
    m = team_ops_hub.get_member_by_token(token)
    if not m:
        return jsonify({"ok": False, "error": "Lien de rapport invalide."}), 404
    data = request.get_json(force=True, silent=True) or {}
    res = team_ops_hub.submit_daily_report(m["id"], data)
    return jsonify(res)


@app.route("/api/team-ops/dashboard", methods=["GET"])
def api_team_ops_dashboard():
    ws_id = _active_ws_id()
    rdate = (request.args.get("date") or "").strip() or None
    return jsonify({
        "ok": True,
        "settings": team_ops_hub.get_schedule_config(ws_id),
        "members": team_ops_hub.list_members(ws_id),
        "summary": team_ops_hub.get_daily_reports_summary(ws_id, report_date=rdate),
        "logs": team_ops_hub.list_dispatch_logs(ws_id, limit=60),
    })


@app.route("/api/team-ops/settings", methods=["POST"])
def api_team_ops_settings():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    cfg = team_ops_hub.save_schedule_config(data, workspace_id=ws_id)
    _log_audit("team_ops_schedule", f"enabled={cfg['enabled']} morning={cfg['morning_time']} evening={cfg['evening_time']}")
    return jsonify({"ok": True, "settings": cfg})


@app.route("/api/team-ops/seed-default", methods=["POST"])
def api_team_ops_seed_default():
    data = request.get_json(silent=True) or {}
    res = team_ops_hub.ensure_default_team_seeded(_active_ws_id(), reset=bool(data.get("reset", False)))
    return jsonify({"ok": True, **res})


@app.route("/api/team-ops/members", methods=["POST"])
def api_team_ops_add_member():
    data = request.get_json(force=True, silent=True) or {}
    res = team_ops_hub.save_member(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/team-ops/members/<int:mid>", methods=["PUT", "DELETE"])
def api_team_ops_member_item(mid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        return jsonify(team_ops_hub.delete_member(ws_id, mid))
    data = request.get_json(force=True, silent=True) or {}
    res = team_ops_hub.save_member(ws_id, data, member_id=mid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/team-ops/members/<int:mid>/preview", methods=["GET"])
def api_team_ops_member_preview(mid: int):
    ws_id = _active_ws_id()
    m = team_ops_hub.get_member(mid, ws_id)
    if not m:
        return jsonify({"ok": False, "error": "Membre introuvable."}), 404
    kind = (request.args.get("kind") or "morning").strip().lower()
    rdate = team_ops_hub._local_now(ws_id).strftime("%Y-%m-%d")
    base = _public_base_url(ws_id)
    if kind == "evening":
        msg = team_ops_hub.build_evening_prompt(m, rdate, base_url=base)
    elif kind == "director_recap":
        msg = team_ops_hub.build_director_recap(ws_id, rdate)
    else:
        msg = team_ops_hub.build_morning_briefing(m, rdate, base_url=base)
    return jsonify({"ok": True, "kind": kind, "member": m, **msg})


@app.route("/api/team-ops/dispatch", methods=["POST"])
def api_team_ops_dispatch():
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    kind = (data.get("kind") or "morning").strip().lower()
    if kind not in ("morning", "evening", "director_recap"):
        return jsonify({"error": "Type d'envoi invalide."}), 400
    mid = int(data["member_id"]) if data.get("member_id") else None
    force = bool(data.get("force", False))
    res = team_ops_hub.dispatch_team_wave(
        workspace_id=ws_id,
        kind=kind,
        base_url=_public_base_url(ws_id),
        force=force,
        member_id=mid,
    )
    _log_audit("team_ops_dispatch", f"kind={kind} wa={res.get('wa_sent')} em={res.get('email_sent')}")
    return jsonify(res)


@app.route("/api/team-ops/reports", methods=["GET"])
def api_team_ops_reports():
    rdate = (request.args.get("date") or "").strip() or None
    return jsonify(team_ops_hub.get_daily_reports_summary(_active_ws_id(), report_date=rdate))


# ---------------- PACK AUTONOMIE #1 (BACKUPS, WATCHDOG, IMPAYÉS, FINANCE, PAIE, STOCK) ----------------

@app.route("/api/autonomy/dashboard", methods=["GET"])
def api_autonomy_dashboard():
    month = (request.args.get("month") or "").strip() or None
    return jsonify(autonomy_hub.get_autonomy_dashboard(_active_ws_id(), month_ym=month))


@app.route("/api/autonomy/config", methods=["POST"])
def api_autonomy_config():
    data = request.get_json(force=True, silent=True) or {}
    cfg = autonomy_hub.save_autonomy_config(data, workspace_id=_active_ws_id())
    _log_audit("autonomy_config", f"backup={cfg['backup_enabled']} wa_wd={cfg['wa_watchdog_enabled']} unpaid={cfg['unpaid_enabled']}")
    return jsonify({"ok": True, "config": cfg})


@app.route("/api/autonomy/backup/run", methods=["POST"])
def api_autonomy_backup_run():
    data = request.get_json(silent=True) or {}
    res = autonomy_hub.run_database_backup(
        workspace_id=_active_ws_id(),
        upload_to_drive=bool(data.get("upload_to_drive", True)),
        trigger="manual",
    )
    _log_audit("autonomy_backup", f"file={res.get('filename')} drive={res.get('drive_uploaded')}")
    return jsonify(res)


@app.route("/api/autonomy/backup/download/<filename>", methods=["GET"])
def api_autonomy_backup_download(filename: str):
    guard = _require_super_admin()
    if guard:
        return guard
    if not autonomy_hub._SAFE_BACKUP_RE.fullmatch(filename or ""):
        return jsonify({"error": "Nom de sauvegarde invalide."}), 400
    bdir = autonomy_hub.get_backup_dir()
    fpath = os.path.abspath(os.path.join(bdir, filename))
    if not fpath.startswith(os.path.abspath(bdir) + os.sep) or not os.path.isfile(fpath):
        return jsonify({"error": "Sauvegarde introuvable."}), 404
    return send_file(fpath, as_attachment=True, download_name=filename, mimetype="application/gzip")


@app.route("/api/autonomy/wa-watchdog/check", methods=["POST"])
def api_autonomy_wa_watchdog_check():
    data = request.get_json(silent=True) or {}
    res = autonomy_hub.check_wa_watchdog(_active_ws_id(), force_alert=bool(data.get("force_alert", False)))
    return jsonify(res)


@app.route("/api/autonomy/unpaid/run", methods=["POST"])
def api_autonomy_unpaid_run():
    data = request.get_json(silent=True) or {}
    res = autonomy_hub.run_unpaid_reminders_wave(_active_ws_id(), force=bool(data.get("force", False)))
    _log_audit("autonomy_unpaid", f"wa={res.get('wa_sent')} em={res.get('email_sent')}")
    return jsonify(res)


@app.route("/api/autonomy/expenses", methods=["POST"])
def api_autonomy_add_expense():
    data = request.get_json(force=True, silent=True) or {}
    res = autonomy_hub.add_expense(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("autonomy_expense_add", f"label={data.get('label')} amt={data.get('amount')}")
    return jsonify(res), 201


@app.route("/api/autonomy/expenses/<int:eid>", methods=["DELETE"])
def api_autonomy_delete_expense(eid: int):
    res = autonomy_hub.delete_expense(_active_ws_id(), eid)
    if not res.get("ok"):
        return jsonify({"ok": False, "error": "Dépense introuvable."}), 404
    return jsonify(res)


@app.route("/api/autonomy/payroll/generate", methods=["POST"])
def api_autonomy_payroll_generate():
    data = request.get_json(silent=True) or {}
    res = autonomy_hub.generate_monthly_payroll(_active_ws_id(), month_ym=(data.get("month_ym") or "").strip() or None)
    _log_audit("autonomy_payroll_gen", f"month={res.get('month_ym')} rows={res.get('count')}")
    return jsonify(res)


@app.route("/api/autonomy/payroll/<int:pid>", methods=["PUT"])
def api_autonomy_payroll_update(pid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = autonomy_hub.update_payroll_row(_active_ws_id(), pid, data)
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/autonomy/payroll/export", methods=["GET"])
def api_autonomy_payroll_export():
    ym = (request.args.get("month") or "").strip() or autonomy_hub._month_str()
    csv_bytes = autonomy_hub.export_payroll_csv(_active_ws_id(), ym)
    return Response(
        csv_bytes,
        status=200,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="paie_msf_{ym}.csv"'},
    )


@app.route("/api/autonomy/inventory/items", methods=["POST"])
def api_autonomy_inv_add_item():
    data = request.get_json(force=True, silent=True) or {}
    res = autonomy_hub.save_inventory_item(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/autonomy/inventory/items/<int:iid>", methods=["PUT"])
def api_autonomy_inv_edit_item(iid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = autonomy_hub.save_inventory_item(_active_ws_id(), data, item_id=iid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/autonomy/inventory/movements", methods=["POST"])
def api_autonomy_inv_movement():
    data = request.get_json(force=True, silent=True) or {}
    res = autonomy_hub.record_inventory_movement(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("autonomy_stock_move", f"type={data.get('movement_type')} item={data.get('item_id')} qty={data.get('quantity')}")
    return jsonify(res)


# ---------------- PACK AUTONOMIE #2 (GATEWAY AUTO CHECKOUT + ACADEMIE & CERTIFICATS) ----------------

@app.route("/api/checkout/init", methods=["POST"])
def api_checkout_init():
    if not _check_rate_limit("checkout_init", max_hits=30, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de tentatives."}), 429
    data = request.get_json(force=True, silent=True) or {}
    try:
        ws_id = int(data.get("workspace_id") or _active_ws_id())
    except (TypeError, ValueError):
        ws_id = 1
    res = payments_hub.create_gateway_checkout(
        workspace_id=ws_id,
        amount=float(data.get("amount") or 0),
        ref=(data.get("ref") or "").strip(),
        customer_name=(data.get("customer_name") or "").strip(),
        customer_email=(data.get("customer_email") or "").strip(),
        customer_phone=(data.get("customer_phone") or "").strip(),
        description=(data.get("description") or f"Paiement {db.get_workspace(ws_id).get('name') or 'En ligne'}").strip(),
        base_url=_public_base_url(ws_id),
        provider=(data.get("provider") or "").strip() or None,
    )
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/payments/gateway/sessions", methods=["GET"])
def api_payment_gateway_sessions():
    return jsonify({"ok": True, "sessions": payments_hub.list_gateway_sessions(_active_ws_id(), limit=50)})


@app.route("/api/payments/gateway/simulate", methods=["POST"])
def api_payment_gateway_simulate():
    ws_id = _active_ws_id()
    cfg = payments_hub.get_gateway_config(ws_id, include_secrets=True)
    if not cfg.get("webhook_secret"):
        return jsonify({"ok": False, "error": "Enregistrez d'abord la passerelle pour générer un secret webhook."}), 400
    data = request.get_json(silent=True) or {}
    prov = cfg.get("provider") or "fedapay"
    tx_ref = (data.get("reference") or f"SIM-{secrets.token_hex(3).upper()}").strip()
    payload = {
        "status": "approved",
        "reference": tx_ref,
        "order_ref": (data.get("order_ref") or "").strip(),
        "amount": float(data.get("amount") or 10000),
        "customer_name": (data.get("customer_name") or "Client Test Mobile Money").strip(),
        "student_phone": (data.get("student_phone") or "+22890000000").strip(),
        "student_email": (data.get("student_email") or "").strip(),
        "course_name": (data.get("course_name") or "Livre Zéro Blocage (Test)").strip(),
    }
    raw_bytes = json.dumps(payload).encode("utf-8")
    res = payments_hub.process_gateway_webhook(
        provider=prov,
        payload=payload,
        raw_body=raw_bytes,
        signature=cfg["webhook_secret"],
        workspace_id=ws_id,
        base_url=_public_base_url(ws_id),
    )
    return jsonify(res)


@app.route("/presence/<token>", methods=["GET"])
def public_attendance_checkin_page(token: str):
    sess = academy_hub.get_session_by_token(token)
    if not sess:
        return "Lien de pointage introuvable.", 404
    ws = db.get_workspace(int(sess.get("workspace_id") or 1))
    return render_template("attendance_checkin.html", sess=sess, workspace=ws)


@app.route("/presence/<token>/checkin", methods=["POST"])
def public_attendance_checkin_submit(token: str):
    data = request.get_json(force=True, silent=True) or {}
    res = academy_hub.student_self_checkin(token, data.get("query") or "")
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/academy/dashboard", methods=["GET"])
def api_academy_dashboard():
    cid = request.args.get("cohort_id")
    cohort_id = int(cid) if cid and cid.isdigit() else None
    return jsonify(academy_hub.get_academy_dashboard(_active_ws_id(), cohort_id=cohort_id))


@app.route("/api/academy/cohorts", methods=["POST"])
def api_academy_add_cohort():
    data = request.get_json(force=True, silent=True) or {}
    res = academy_hub.save_cohort(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/academy/cohorts/<int:cid>", methods=["PUT", "DELETE"])
def api_academy_cohort_item(cid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        return jsonify(academy_hub.delete_cohort(ws_id, cid))
    data = request.get_json(force=True, silent=True) or {}
    res = academy_hub.save_cohort(ws_id, data, cohort_id=cid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/academy/enrollments", methods=["POST"])
def api_academy_enroll():
    data = request.get_json(force=True, silent=True) or {}
    res = academy_hub.enroll_student(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/academy/enrollments/<int:eid>", methods=["PUT"])
def api_academy_update_enrollment(eid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = academy_hub.update_enrollment_eval(_active_ws_id(), eid, data)
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/academy/enrollments/<int:eid>/certificate", methods=["POST"])
def api_academy_issue_certificate(eid: int):
    ws_id = _active_ws_id()
    data = request.get_json(silent=True) or {}
    res = academy_hub.issue_certificate(
        ws_id,
        eid,
        base_url=_public_base_url(ws_id),
        send_notifications=bool(data.get("send_notifications", True)),
    )
    if not res.get("ok"):
        return jsonify(res), 404
    _log_audit("academy_cert_issued", f"enroll={eid} code={res.get('certificate_code')}")
    return jsonify(res)


@app.route("/api/academy/sessions", methods=["POST"])
def api_academy_create_session():
    data = request.get_json(force=True, silent=True) or {}
    try:
        cid = int(data.get("cohort_id") or 0)
    except (TypeError, ValueError):
        cid = 0
    if cid <= 0:
        return jsonify({"ok": False, "error": "Cohorte requise."}), 400
    res = academy_hub.create_session(_active_ws_id(), cid, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/academy/sessions/<int:sid>/attendance", methods=["POST"])
def api_academy_mark_attendance(sid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = academy_hub.mark_attendance_batch(_active_ws_id(), sid, data.get("records") or [])
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


# ---------------- PACK AUTONOMIE #3 (GOUVERNANCE, SOP, RH, PORTAILS SELF-SERVICE & CODIR) ----------------

@app.route("/espace-apprenant", methods=["GET"])
def public_student_portal_page():
    ws = db.get_workspace(_public_ws_id())
    return render_template("student_portal.html", workspace=ws)


@app.route("/espace-apprenant/lookup", methods=["POST"])
def public_student_portal_lookup():
    if not _check_rate_limit("student_portal", max_hits=30, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de requêtes."}), 429
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(governance_hub.lookup_student_portal(_active_ws_id(), data.get("query") or ""))


@app.route("/espace-formateur/<cohort_code>", methods=["GET"])
def public_instructor_portal_page(cohort_code: str):
    portal = governance_hub.get_instructor_portal(cohort_code)
    if not portal:
        return "Cohorte introuvable.", 404
    ws_id = int(portal["cohort"].get("workspace_id") or 1)
    bulletins = client_value_hub.list_parent_bulletins(
        ws_id,
        cohort_code=cohort_code,
        limit=15,
        public_base_url=_public_base_url(ws_id),
    )
    return render_template("instructor_portal.html", portal=portal, bulletins=bulletins, workspace=db.get_workspace(ws_id))


@app.route("/espace-formateur/<cohort_code>/bulletin", methods=["POST"])
def public_instructor_create_bulletin(cohort_code: str):
    portal = governance_hub.get_instructor_portal(cohort_code)
    if not portal:
        return jsonify({"ok": False, "error": "Cohorte introuvable."}), 404
    coh = portal["cohort"]
    ws_id = int(coh.get("workspace_id") or 1)
    data = request.get_json(force=True, silent=True) or {}
    data["cohort_code"] = coh["code"]
    data.setdefault("instructor_name", coh.get("instructor_name") or "Équipe Pédagogique MSF")
    res = client_value_hub.create_parent_bulletin(ws_id, data, public_base_url=_public_base_url(ws_id))
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/espace-formateur/<cohort_code>/session", methods=["POST"])
def public_instructor_create_session(cohort_code: str):
    portal = governance_hub.get_instructor_portal(cohort_code)
    if not portal:
        return jsonify({"ok": False, "error": "Cohorte introuvable."}), 404
    coh = portal["cohort"]
    data = request.get_json(force=True, silent=True) or {}
    res = academy_hub.create_session(int(coh.get("workspace_id") or 1), int(coh["id"]), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/espace-formateur/<cohort_code>/attendance", methods=["POST"])
def public_instructor_mark_attendance(cohort_code: str):
    portal = governance_hub.get_instructor_portal(cohort_code)
    if not portal:
        return jsonify({"ok": False, "error": "Cohorte introuvable."}), 404
    coh = portal["cohort"]
    data = request.get_json(force=True, silent=True) or {}
    try:
        sid = int(data.get("session_id") or 0)
    except (TypeError, ValueError):
        sid = 0
    if sid <= 0:
        return jsonify({"ok": False, "error": "Séance requise."}), 400
    res = academy_hub.mark_attendance_batch(int(coh.get("workspace_id") or 1), sid, data.get("records") or [])
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/pointage-equipe", methods=["GET"])
def public_team_checkin_page():
    ws_id = _public_ws_id()
    cfg = governance_hub.get_governance_settings(ws_id)
    return render_template("team_checkin.html", workspace=db.get_workspace(ws_id), cutoff=cfg["late_cutoff_time"])


@app.route("/pointage-equipe/submit", methods=["POST"])
def public_team_checkin_submit():
    data = request.get_json(force=True, silent=True) or {}
    res = governance_hub.record_team_checkin(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/rejoindre-msf", methods=["GET"])
def public_careers_page():
    return render_template("careers_apply.html", workspace=db.get_workspace(_active_ws_id()))


@app.route("/rejoindre-msf/apply", methods=["POST"])
def public_careers_apply():
    if not _check_rate_limit("careers_apply", max_hits=15, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de soumissions."}), 429
    data = request.get_json(force=True, silent=True) or {}
    res = governance_hub.create_candidate(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/governance/dashboard", methods=["GET"])
def api_governance_dashboard():
    return jsonify(governance_hub.get_governance_dashboard(_active_ws_id()))


@app.route("/api/governance/settings", methods=["POST"])
def api_governance_settings():
    data = request.get_json(force=True, silent=True) or {}
    cfg = governance_hub.save_governance_settings(data, workspace_id=_active_ws_id())
    _log_audit("governance_settings", f"limit={cfg['auto_approve_expense_limit']} cutoff={cfg['late_cutoff_time']}")
    return jsonify({"ok": True, "settings": cfg})


@app.route("/api/governance/sops", methods=["POST"])
def api_governance_add_sop():
    data = request.get_json(force=True, silent=True) or {}
    res = governance_hub.save_sop(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/governance/sops/<int:sid>", methods=["PUT", "DELETE"])
def api_governance_sop_item(sid: int):
    ws_id = _active_ws_id()
    if request.method == "DELETE":
        return jsonify(governance_hub.delete_sop(ws_id, sid))
    data = request.get_json(force=True, silent=True) or {}
    res = governance_hub.save_sop(ws_id, data, sop_id=sid)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/governance/approvals", methods=["POST"])
def api_governance_create_approval():
    data = request.get_json(force=True, silent=True) or {}
    res = governance_hub.create_approval_request(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/governance/approvals/<int:aid>/decide", methods=["POST"])
def api_governance_decide_approval(aid: int):
    data = request.get_json(force=True, silent=True) or {}
    decided_by = session.get("user") or "Direction"
    res = governance_hub.decide_approval(
        _active_ws_id(),
        aid,
        data.get("decision") or "",
        decided_by=decided_by,
        note=data.get("note") or "",
    )
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("governance_approval_decide", f"id={aid} status={res.get('status')}")
    return jsonify(res)


@app.route("/api/governance/hr/checkin", methods=["POST"])
def api_governance_hr_checkin():
    data = request.get_json(force=True, silent=True) or {}
    res = governance_hub.record_team_checkin(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/governance/hr/candidates", methods=["POST"])
def api_governance_add_candidate():
    data = request.get_json(force=True, silent=True) or {}
    res = governance_hub.create_candidate(_active_ws_id(), data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res), 201


@app.route("/api/governance/hr/candidates/<int:cid>", methods=["PUT"])
def api_governance_update_candidate(cid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = governance_hub.update_candidate(_active_ws_id(), cid, data)
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/governance/hr/candidates/<int:cid>/hire", methods=["POST"])
def api_governance_hire_candidate(cid: int):
    res = governance_hub.hire_candidate_to_team(_active_ws_id(), cid)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("governance_hr_hire", f"candidate={cid} member={res.get('id')}")
    return jsonify(res)


@app.route("/api/governance/codir-digest/send", methods=["POST"])
def api_governance_send_codir_digest():
    res = governance_hub.dispatch_weekly_codir_digest(_active_ws_id(), force=True)
    _log_audit("governance_codir_send", f"wa={res.get('wa_sent')} em={res.get('email_sent')}")
    return jsonify(res)


# ==============================================================================
# 5 LEVIERS DE VALEUR CLIENT (AUDIT B2B, PORTAIL DRH, BULLETINS, AVIS, PITCH)
# ==============================================================================


@app.route("/audit-entreprise", methods=["GET"])
def public_b2b_audit_page():
    ws_id = _public_ws_id()
    return render_template(
        "audit_entreprise.html",
        workspace=db.get_workspace(ws_id),
        sectors=goafrica_hub.GOAFRICA_SECTORS,
        countries=goafrica_hub.GOAFRICA_COUNTRIES,
        prefill_company=(request.args.get("company") or "").strip()[:140],
        prefill_sector=(request.args.get("sector") or "").strip()[:80],
        prefill_country=(request.args.get("country") or "Togo").strip()[:60],
        prefill_rep=(request.args.get("rep") or "").strip()[:60],
    )


@app.route("/api/public/audit-entreprise", methods=["POST"])
def api_public_b2b_audit_submit():
    if not _check_rate_limit("b2b_audit", max_hits=20, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de soumissions. Réessayez dans une minute."}), 429
    ws_id = _public_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = client_value_hub.submit_b2b_audit(ws_id, data, public_base_url=_public_base_url(ws_id))
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("b2b_audit_submitted", f"{res['audit']['audit_code']} {res['audit']['company_name']} score={res['audit']['overall_score']}")
    return jsonify(res), 201


@app.route("/audit-entreprise/rapport/<audit_code>", methods=["GET"])
def public_b2b_audit_report_page(audit_code: str):
    ws_id = _active_ws_id()
    audit = client_value_hub.get_b2b_audit(audit_code, public_base_url=_public_base_url(ws_id))
    if not audit:
        return "Rapport d'audit introuvable.", 404
    ws = db.get_workspace(int(audit.get("workspace_id") or ws_id))
    return render_template("audit_entreprise_report.html", workspace=ws, audit=audit)


@app.route("/espace-entreprise/<token>", methods=["GET"])
def public_corporate_portal_page(token: str):
    ws_id = _active_ws_id()
    data = client_value_hub.get_corporate_portal_data(token, public_base_url=_public_base_url(ws_id))
    if not data:
        return "Portail entreprise introuvable ou désactivé.", 404
    return render_template("corporate_portal.html", **data)


@app.route("/bulletin/<token>", methods=["GET"])
def public_parent_bulletin_page(token: str):
    ws_id = _active_ws_id()
    b = client_value_hub.get_parent_bulletin(token, public_base_url=_public_base_url(ws_id))
    if not b:
        return "Bulletin mensuel introuvable.", 404
    ws = db.get_workspace(int(b.get("workspace_id") or ws_id))
    return render_template("parent_bulletin.html", workspace=ws, bulletin=b)


@app.route("/avis", methods=["GET"])
def public_nps_feedback_page():
    ws_id = _public_ws_id()
    return render_template(
        "nps_feedback.html",
        workspace=db.get_workspace(ws_id),
        prefill_name=(request.args.get("name") or "").strip()[:120],
        prefill_program=(request.args.get("program") or "").strip()[:140],
        prefill_ref=(request.args.get("ref") or "").strip()[:60],
    )


@app.route("/api/public/avis", methods=["POST"])
def api_public_nps_feedback_submit():
    if not _check_rate_limit("nps_feedback", max_hits=20, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de soumissions. Réessayez dans une minute."}), 429
    ws_id = _public_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = client_value_hub.submit_client_review(ws_id, data)
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("client_review", f"stars={res['review']['rating_stars']} routing={res['routing']} name={res['review']['reviewer_name']}")
    return jsonify(res), 201


@app.route("/api/value/dashboard", methods=["GET"])
def api_value_dashboard():
    ws_id = _active_ws_id()
    return jsonify(client_value_hub.get_value_hub_dashboard(ws_id, public_base_url=_public_base_url(ws_id)))


@app.route("/api/value/corporate-portals", methods=["GET", "POST"])
def api_value_corporate_portals():
    ws_id = _active_ws_id()
    base = _public_base_url(ws_id)
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        res = client_value_hub.create_corporate_portal(ws_id, data, public_base_url=base)
        if not res.get("ok"):
            return jsonify(res), 400
        _log_audit("corporate_portal_created", f"{res['portal']['company_name']} token={res['portal']['token']}")
        return jsonify(res), 201
    return jsonify({"items": client_value_hub.list_corporate_portals(ws_id, public_base_url=base)})


@app.route("/api/value/corporate-portals/<int:pid>", methods=["DELETE"])
def api_value_corporate_portal_delete(pid: int):
    return jsonify(client_value_hub.delete_corporate_portal(_active_ws_id(), pid))


@app.route("/api/value/bulletins", methods=["GET", "POST"])
def api_value_bulletins():
    ws_id = _active_ws_id()
    base = _public_base_url(ws_id)
    if request.method == "POST":
        data = request.get_json(force=True, silent=True) or {}
        res = client_value_hub.create_parent_bulletin(ws_id, data, public_base_url=base)
        if not res.get("ok"):
            return jsonify(res), 400
        _log_audit("parent_bulletin_created", f"{res['bulletin']['student_name']} {res['bulletin']['month_label']}")
        return jsonify(res), 201
    coh = (request.args.get("cohort_code") or "").strip()
    return jsonify({"items": client_value_hub.list_parent_bulletins(ws_id, cohort_code=coh, public_base_url=base)})


@app.route("/api/value/reviews", methods=["GET"])
def api_value_reviews():
    return jsonify(client_value_hub.list_client_reviews(_active_ws_id()))


@app.route("/api/value/reviews/<int:rid>/resolve", methods=["POST"])
def api_value_review_resolve(rid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = client_value_hub.resolve_review_alert(_active_ws_id(), rid, note=data.get("note") or "")
    _log_audit("review_alert_resolved", f"review_id={rid}")
    return jsonify(res)


@app.route("/api/goafrica/entry/<int:entry_id>/pitch", methods=["GET"])
def api_goafrica_entry_pitch(entry_id: int):
    ws_id = _active_ws_id()
    res = client_value_hub.build_sectoral_b2b_pitch(ws_id, entry_id, public_base_url=_public_base_url(ws_id))
    if not res.get("ok"):
        return jsonify(res), 404
    return jsonify(res)


@app.route("/api/goafrica/entry/<int:entry_id>/create-quote", methods=["POST"])
def api_goafrica_entry_create_quote(entry_id: int):
    ws_id = _active_ws_id()
    res = client_value_hub.create_sectoral_quote_from_goafrica(ws_id, entry_id, public_base_url=_public_base_url(ws_id))
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("goafrica_quote_created", f"entry_id={entry_id} quote={res['quote']['quote_num']}")
    return jsonify(res), 201


# ==============================================================================
# MSF COMMERCE SUITE — MINI-APP BOUTIQUES, RESTAURANTS, PRESSINGS & RECENSEMENT
# ==============================================================================


@app.route("/offre-gestion-commerce", methods=["GET"])
@app.route("/mini-app", methods=["GET"])
def public_commerce_suite_offer_page():
    ws_id = _active_ws_id()
    req_type = (request.args.get("type") or "boutique").strip().lower()
    if req_type not in ("boutique", "restaurant", "pressing"):
        req_type = "boutique"
    pack = commerce_suite_hub.get_offer_catalog_payload()
    return render_template(
        "commerce_suite_offer.html",
        workspace=db.get_workspace(ws_id),
        active_type=req_type,
        prefill_rep=(request.args.get("rep") or "").strip()[:60],
        **pack,
    )


@app.route("/recensement-commerce", methods=["GET"])
def public_commerce_census_field_page():
    ws_id = _active_ws_id()
    pack = commerce_suite_hub.get_offer_catalog_payload()
    scripts_map = {v["key"]: v["field_script"] for v in pack["verticals"]}
    scripts_map["autre"] = pack["verticals"][0]["field_script"]
    return render_template(
        "commerce_census_field.html",
        workspace=db.get_workspace(ws_id),
        prefill_rep=(request.args.get("rep") or "").strip()[:60],
        scripts_json=json.dumps(scripts_map, ensure_ascii=False),
        **pack,
    )


@app.route("/plaquettes-commerce", methods=["GET"])
def public_commerce_plaquettes_kit_page():
    ws_id = _active_ws_id()
    req_type = (request.args.get("type") or "all").strip().lower()
    if req_type not in ("boutique", "restaurant", "pressing", "all"):
        req_type = "all"
    rep = (request.args.get("rep") or "").strip()[:60]
    base = _public_base_url(ws_id).rstrip("/") or request.host_url.rstrip("/")
    pack = commerce_suite_hub.get_offer_catalog_payload()
    enriched_verticals = []
    for v in pack["verticals"]:
        vd = dict(v)
        q = f"type={vd['key']}" + (f"&rep={rep}" if rep else "")
        vd["offer_qr_url"] = f"{base}/offre-gestion-commerce?{q}"
        enriched_verticals.append(vd)
    return render_template(
        "commerce_plaquettes_kit.html",
        workspace=db.get_workspace(ws_id),
        verticals=enriched_verticals,
        packs=pack["packs"],
        active_type=req_type,
        prefill_rep=rep,
        base_url=base,
    )


@app.route("/api/public/commerce-census", methods=["POST"])
def api_public_commerce_census_submit():
    if not _check_rate_limit("commerce_census", max_hits=40, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de soumissions. Réessayez dans une minute."}), 429
    ws_id = _active_ws_id()
    data = request.get_json(force=True, silent=True) or {}
    res = commerce_suite_hub.submit_census_entry(ws_id, data, public_base_url=_public_base_url(ws_id))
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit(
        "commerce_census_submitted",
        f"{res['entry']['census_code']} {res['entry']['business_type']} {res['entry']['business_name']} rep={res['entry']['rep_username']}",
    )
    return jsonify(res), 201


@app.route("/api/commerce-suite/census", methods=["GET"])
def api_commerce_suite_census_list():
    ws_id = _active_ws_id()
    return jsonify(
        commerce_suite_hub.list_census_entries(
            workspace_id=ws_id,
            business_type=(request.args.get("business_type") or "").strip(),
            interest_level=(request.args.get("interest_level") or "").strip(),
            status=(request.args.get("status") or "").strip(),
            q=(request.args.get("q") or "").strip(),
            rep=(request.args.get("rep") or "").strip(),
            public_base_url=_public_base_url(ws_id),
        )
    )


@app.route("/api/commerce-suite/census/<int:cid>", methods=["PUT"])
def api_commerce_suite_census_update(cid: int):
    data = request.get_json(force=True, silent=True) or {}
    res = commerce_suite_hub.update_census_entry(_active_ws_id(), cid, data)
    if not res.get("ok"):
        return jsonify(res), 400
    return jsonify(res)


@app.route("/api/commerce-suite/census/<int:cid>/create-quote", methods=["POST"])
def api_commerce_suite_census_create_quote(cid: int):
    ws_id = _active_ws_id()
    res = commerce_suite_hub.create_quote_from_census(ws_id, cid, public_base_url=_public_base_url(ws_id))
    if not res.get("ok"):
        return jsonify(res), 400
    _log_audit("commerce_census_quote", f"census_id={cid} quote_id={res['quote']['id']}")
    return jsonify(res), 201


@app.route("/payer", methods=["GET"])
def public_payment_qr_page():
    ws_id = _public_ws_id()
    return render_template(
        "pay_qr_public.html",
        workspace=db.get_workspace(ws_id),
        prefill_amount=(request.args.get("amount") or "").strip()[:20],
        prefill_label=(request.args.get("label") or "").strip()[:160],
        prefill_ref=(request.args.get("ref") or "").strip()[:80],
        prefill_name=(request.args.get("name") or "").strip()[:120],
        prefill_phone=(request.args.get("phone") or "").strip()[:40],
    )


@app.route("/api/public/payment-declare", methods=["POST"])
def api_public_payment_declare():
    if not _check_rate_limit("pay_qr_declare", max_hits=20, window_sec=60):
        return jsonify({"ok": False, "error": "Trop de soumissions. Réessayez dans une minute."}), 429
    ws_id = _public_ws_id()
    ws = db.get_workspace(ws_id)
    ws_name = (ws.get("name") or ("MSF GROUP" if ws_id == 1 else "l'entreprise")).strip()
    data = request.get_json(force=True, silent=True) or {}
    payer_name = (data.get("payer_name") or "").strip()[:120]
    payer_phone = (data.get("payer_phone") or "").strip()[:40]
    operator = (data.get("operator") or "Mixx by Yas").strip()[:40]
    if operator not in ("Mixx by Yas", "Flooz"):
        operator = "Mixx by Yas"
    label = (data.get("label") or f"Paiement {ws_name}").strip()[:160]
    pay_ref = (data.get("payment_ref") or "").strip()[:80]
    try:
        amount = float(data.get("amount") or 0)
    except Exception:
        amount = 0.0
    if not payer_name or not payer_phone or amount <= 0:
        return jsonify({"ok": False, "error": "Nom, numéro WhatsApp et montant (> 0) sont obligatoires."}), 400

    norm_phone = wa_client.format_plus_phone(payer_phone) or payer_phone
    decl_ref = f"QR-{datetime.now().strftime('%y%m%d')}-{secrets.token_hex(2).upper()}"
    now = datetime.now().isoformat(timespec="seconds")
    note_line = f"[Paiement QR {decl_ref}] {operator} · {int(round(amount)):,} FCFA · {label}".replace(",", " ")
    if pay_ref:
        note_line += f" · Réf. {pay_ref}"

    with db.get_conn() as conn:
        cid = wa_client.find_contact_id_by_phone(conn, norm_phone, workspace_id=ws_id)
        if cid:
            cur_row = conn.execute("SELECT notes, tags FROM contacts WHERE id = ?", (cid,)).fetchone()
            old_notes = (cur_row["notes"] or "").strip() if cur_row else ""
            old_tags = (cur_row["tags"] or "").strip() if cur_row else ""
            new_notes = f"{old_notes}\n{note_line}".strip()[:2000]
            tag_set = {t.strip() for t in f"{old_tags},paiement-qr".split(",") if t.strip()}
            conn.execute(
                "UPDATE contacts SET notes = ?, tags = ?, updated_at = ? WHERE id = ?",
                (new_notes, ",".join(sorted(tag_set)), now, cid),
            )
        else:
            parts = payer_name.split(None, 1)
            fn = parts[0] if parts else payer_name
            ln = parts[1] if len(parts) > 1 else ""
            synth_email = f"qr.{secrets.token_hex(4)}@paiement.local"
            conn.execute(
                """
                INSERT INTO contacts (email, first_name, last_name, full_name, phone, source_type, source_detail, status, email_type, tags, notes, deal_value, workspace_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'paiement_qr', ?, 'new', 'whatsapp', 'paiement-qr', ?, ?, ?, ?, ?)
                """,
                (synth_email, fn, ln, payer_name, norm_phone, f"{operator} · {label}", note_line, amount, ws_id, now, now),
            )

    _log_audit("qr_payment_declared", f"{decl_ref} {operator} {int(round(amount))} FCFA {payer_name} ({pay_ref or 'sans ref'})")
    wa_msg = (
        f"Bonjour {ws_name}, j'ai effectué un paiement par QR Code ({operator}).\n"
        f"• Déclaration : {decl_ref}\n"
        f"• Nom : {payer_name}\n"
        f"• Montant : {int(round(amount)):,} FCFA\n".replace(",", " ")
        + f"• Objet : {label}\n"
        + (f"• Réf. SMS : {pay_ref}\n" if pay_ref else "")
        + "Je vous joins la capture d'écran pour validation."
    )
    from urllib.parse import quote as _url_quote
    if ws_id == 1:
        wa_confirm_url = f"https://wa.me/22878261096?text={_url_quote(wa_msg)}"
    else:
        pqr = db.get_workspace_payment_qr(ws_id) or {}
        digits = wa_client.normalize_digits(pqr.get("mixx_alias") or pqr.get("flooz_alias") or "")
        wa_confirm_url = f"https://wa.me/{digits}?text={_url_quote(wa_msg)}" if len(digits) >= 8 else f"https://wa.me/?text={_url_quote(wa_msg)}"
    return jsonify({
        "ok": True,
        "declaration_ref": decl_ref,
        "operator": operator,
        "amount": amount,
        "wa_confirm_url": wa_confirm_url,
    }), 201


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5050, debug=False)
