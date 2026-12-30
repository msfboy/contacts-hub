"""Cryptographically signed SaaS license & subscription management (HMAC-SHA256)."""

import base64
import hashlib
import hmac
import json
import os
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional, Tuple

import db


PLAN_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "trial": {"label": "Essai Gratuit (7 jours)", "days": 7, "price_fcfa": 0, "max_contacts": 500},
    "starter": {"label": "Starter", "days": 30, "price_fcfa": 15000, "max_contacts": 5000},
    "pro": {"label": "Pro Académie & PME", "days": 30, "price_fcfa": 30000, "max_contacts": 25000},
    "business": {"label": "Business & Multi-Sites", "days": 30, "price_fcfa": 55000, "max_contacts": 100000},
    "lifetime": {"label": "Licence À Vie", "days": 36500, "price_fcfa": 350000, "max_contacts": 250000},
}


def _signing_secret() -> bytes:
    raw = os.environ.get("LICENSE_SIGNING_SECRET", "").strip()
    if not raw:
        raw = db.get_or_create_local_secret("license_signing_secret")
    return raw.encode("utf-8")


def is_license_required() -> bool:
    return os.environ.get("CONTACTSHUB_REQUIRE_LICENSE", "0").strip() == "1"


def _ws_setting_key(workspace_id: int) -> str:
    return f"license_key_ws_{int(workspace_id)}"


def _count_workspace_contacts(workspace_id: int) -> int:
    try:
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM contacts WHERE workspace_id = ?",
                (int(workspace_id),),
            ).fetchone()
            return int(row[0] if row else 0)
    except Exception:
        return 0


def _lookup_issued_license(license_key: str) -> Optional[Dict[str, Any]]:
    raw = (license_key or "").strip()
    if not raw:
        return None
    try:
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM issued_licenses WHERE license_key = ? ORDER BY id DESC LIMIT 1",
                (raw,),
            ).fetchone()
            return dict(row) if row else None
    except Exception:
        return None


def generate_license_key(
    client_name: str,
    plan: str = "pro",
    days: int = 30,
    expires_on: Optional[str] = None,
    max_contacts: Optional[int] = None,
    price_fcfa: Optional[int] = None,
    client_phone: str = "",
    client_email: str = "",
    notes: str = "",
    bound_workspace_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Generate a signed CHUB-... license key and record it in issued_licenses."""
    client = (client_name or "Client ContactsHub").strip()[:100]
    plan_clean = (plan or "pro").strip().lower()
    if plan_clean not in PLAN_DEFAULTS:
        plan_clean = "pro"
    defaults = PLAN_DEFAULTS[plan_clean]

    if max_contacts is None:
        max_contacts = int(defaults["max_contacts"])
    if price_fcfa is None:
        price_fcfa = int(defaults["price_fcfa"])

    if plan_clean == "lifetime" or (expires_on and expires_on.strip().lower() == "lifetime"):
        exp_str = "lifetime"
    elif expires_on:
        datetime.strptime(expires_on.strip(), "%Y-%m-%d")
        exp_str = expires_on.strip()
    else:
        exp_str = (date.today() + timedelta(days=max(1, int(days or defaults["days"])))).isoformat()

    payload = {
        "client": client,
        "plan": plan_clean,
        "exp": exp_str,
        "max_contacts": max(1, int(max_contacts)),
        "iat": date.today().isoformat(),
    }
    raw_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()[:16].upper()
    key = f"CHUB-{b64}.{sig}"
    now_iso = datetime.now().isoformat(timespec="seconds")
    row_id = None
    bound_ws = int(bound_workspace_id) if bound_workspace_id else None
    activated_at = now_iso if bound_ws else ""
    try:
        with db.get_conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO issued_licenses (
                    client_name, plan, exp_date, max_contacts, license_key, created_at,
                    status, bound_workspace_id, activated_at, price_fcfa, client_phone, client_email, notes, revoked_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, '')
                """,
                (
                    client,
                    plan_clean,
                    exp_str,
                    payload["max_contacts"],
                    key,
                    now_iso,
                    bound_ws,
                    activated_at,
                    max(0, int(price_fcfa or 0)),
                    (client_phone or "").strip()[:60],
                    (client_email or "").strip()[:160],
                    (notes or "").strip()[:500],
                ),
            )
            row_id = cur.lastrowid
    except Exception:
        pass
    return {
        "ok": True,
        "id": row_id,
        "license_key": key,
        "payload": payload,
        "price_fcfa": max(0, int(price_fcfa or 0)),
        "client_phone": (client_phone or "").strip()[:60],
        "client_email": (client_email or "").strip()[:160],
    }


def bind_license_to_workspace(license_key: str, workspace_id: int) -> bool:
    """Bind a signed key to a specific workspace (1 key = 1 workspace anti-sharing)."""
    raw = (license_key or "").strip()
    ws_id = int(workspace_id or 0)
    if not raw or ws_id <= 0:
        return False
    now_iso = datetime.now().isoformat(timespec="seconds")
    db.set_app_setting(_ws_setting_key(ws_id), raw)
    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE issued_licenses
            SET bound_workspace_id = ?, activated_at = CASE WHEN COALESCE(activated_at, '') = '' THEN ? ELSE activated_at END
            WHERE license_key = ?
            """,
            (ws_id, now_iso, raw),
        )
    return True


def revoke_license(license_id: int) -> Dict[str, Any]:
    now_iso = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        cur = conn.execute(
            "UPDATE issued_licenses SET status = 'revoked', revoked_at = ? WHERE id = ?",
            (now_iso, int(license_id)),
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": "Licence introuvable."}
        row = dict(conn.execute("SELECT * FROM issued_licenses WHERE id = ?", (int(license_id),)).fetchone())
    return {"ok": True, "item": row}


def reactivate_license(license_id: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "UPDATE issued_licenses SET status = 'active', revoked_at = '' WHERE id = ?",
            (int(license_id),),
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": "Licence introuvable."}
        row = dict(conn.execute("SELECT * FROM issued_licenses WHERE id = ?", (int(license_id),)).fetchone())
    return {"ok": True, "item": row}


def renew_license(license_id: int, days: int = 30, price_fcfa: Optional[int] = None) -> Dict[str, Any]:
    """Issue a fresh renewed key for an existing license and auto-apply it if bound to a workspace."""
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM issued_licenses WHERE id = ?", (int(license_id),)).fetchone()
    if not row:
        return {"ok": False, "error": "Licence introuvable."}
    rec = dict(row)
    plan_clean = (rec.get("plan") or "pro").strip().lower()
    if plan_clean == "trial":
        plan_clean = "pro"
    if price_fcfa is None:
        price_fcfa = int(rec.get("price_fcfa") or PLAN_DEFAULTS.get(plan_clean, {}).get("price_fcfa") or 0)
    bound_ws = rec.get("bound_workspace_id")
    res = generate_license_key(
        client_name=rec.get("client_name") or "Client ContactsHub",
        plan=plan_clean,
        days=max(1, int(days or 30)),
        max_contacts=int(rec.get("max_contacts") or 25000),
        price_fcfa=int(price_fcfa),
        client_phone=rec.get("client_phone") or "",
        client_email=rec.get("client_email") or "",
        notes=f"Renouvellement de la licence #{rec['id']}",
        bound_workspace_id=int(bound_ws) if bound_ws else None,
    )
    if bound_ws:
        bind_license_to_workspace(res["license_key"], int(bound_ws))
        res["auto_applied_workspace_id"] = int(bound_ws)
    return res


def list_issued_licenses(limit: int = 200) -> list:
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT il.*, COALESCE(w.slug, '') AS workspace_slug, COALESCE(w.name, '') AS workspace_name
                FROM issued_licenses il
                LEFT JOIN workspaces w ON w.id = il.bound_workspace_id
                ORDER BY il.id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        ]
    for r in rows:
        v = verify_license_key(r["license_key"])
        r["valid"] = bool(v.get("valid"))
        r["expired"] = bool(v.get("expired"))
        r["revoked"] = (r.get("status") == "revoked")
        r["days_left"] = v.get("days_left", 0)
        r["expiring_soon"] = bool(r["valid"] and r.get("exp_date") != "lifetime" and 0 <= int(r["days_left"] or 0) <= 7)
    return rows


def get_reseller_stats() -> Dict[str, Any]:
    items = list_issued_licenses(limit=1000)
    active_count = 0
    expiring_soon_count = 0
    expired_or_revoked_count = 0
    revenue_fcfa = 0
    for it in items:
        if it.get("valid"):
            active_count += 1
            if it.get("expiring_soon"):
                expiring_soon_count += 1
        else:
            expired_or_revoked_count += 1
        if not it.get("revoked"):
            revenue_fcfa += int(it.get("price_fcfa") or 0)
    return {
        "total_issued": len(items),
        "active_count": active_count,
        "expiring_soon_count": expiring_soon_count,
        "expired_or_revoked_count": expired_or_revoked_count,
        "revenue_fcfa": revenue_fcfa,
    }


def verify_license_key(
    license_key: str,
    workspace_id: Optional[int] = None,
    for_new_signup: bool = False,
) -> Dict[str, Any]:
    """Verify HMAC signature, expiration, revocation status, and workspace binding."""
    raw = (license_key or "").strip()
    if not raw.startswith("CHUB-") or "." not in raw:
        return {"valid": False, "error": "Format de clé invalide (doit commencer par CHUB-)."}

    body = raw[5:]
    try:
        b64, sig = body.rsplit(".", 1)
    except ValueError:
        return {"valid": False, "error": "Format de clé invalide."}

    expected_sig = hmac.new(_signing_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()[:16].upper()
    if not hmac.compare_digest(sig.upper(), expected_sig):
        return {"valid": False, "error": "Signature de licence invalide ou clé falsifiée."}

    try:
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        return {"valid": False, "error": "Contenu de licence corrompu."}

    # Check DB status (revocation & anti-sharing binding)
    rec = _lookup_issued_license(raw)
    bound_ws = int(rec["bound_workspace_id"]) if (rec and rec.get("bound_workspace_id")) else None
    if rec and rec.get("status") == "revoked":
        return {
            "valid": False,
            "revoked": True,
            "expired": False,
            "client": payload.get("client") or "",
            "plan": payload.get("plan") or "pro",
            "exp": str(payload.get("exp") or ""),
            "bound_workspace_id": bound_ws,
            "error": "Cette clé de licence a été révoquée par l'administrateur.",
        }
    if for_new_signup and bound_ws and bound_ws > 0:
        return {
            "valid": False,
            "already_used": True,
            "revoked": False,
            "bound_workspace_id": bound_ws,
            "error": "Cette clé d'activation est déjà utilisée par un autre espace client.",
        }
    if workspace_id and int(workspace_id) > 0 and bound_ws and bound_ws > 0 and bound_ws != int(workspace_id):
        return {
            "valid": False,
            "already_used": True,
            "revoked": False,
            "bound_workspace_id": bound_ws,
            "error": "Cette clé est déjà liée à un autre espace client.",
        }

    exp_str = str(payload.get("exp") or "")
    if exp_str == "lifetime":
        return {
            "valid": True,
            "expired": False,
            "revoked": False,
            "days_left": 99999,
            "client": payload.get("client") or "",
            "plan": payload.get("plan") or "lifetime",
            "exp": "lifetime",
            "max_contacts": int(payload.get("max_contacts") or 250000),
            "bound_workspace_id": bound_ws,
        }

    try:
        exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
    except ValueError:
        return {"valid": False, "error": "Date d'expiration invalide dans la clé."}

    days_left = (exp_date - date.today()).days
    if days_left < 0:
        return {
            "valid": False,
            "expired": True,
            "revoked": False,
            "days_left": days_left,
            "client": payload.get("client") or "",
            "plan": payload.get("plan") or "pro",
            "exp": exp_str,
            "max_contacts": int(payload.get("max_contacts") or 25000),
            "bound_workspace_id": bound_ws,
            "error": f"Abonnement expiré le {exp_str}. Renouvelez votre clé de licence.",
        }

    return {
        "valid": True,
        "expired": False,
        "revoked": False,
        "days_left": days_left,
        "client": payload.get("client") or "",
        "plan": payload.get("plan") or "pro",
        "exp": exp_str,
        "max_contacts": int(payload.get("max_contacts") or 25000),
        "bound_workspace_id": bound_ws,
    }


def get_stored_license_key(workspace_id: Optional[int] = None) -> str:
    if workspace_id and int(workspace_id) > 1:
        try:
            with db.get_conn() as conn:
                row = conn.execute(
                    "SELECT value FROM app_settings WHERE key = ?",
                    (_ws_setting_key(int(workspace_id)),),
                ).fetchone()
                return (row["value"] or "").strip() if row else ""
        except Exception:
            return ""
    env_key = os.environ.get("CONTACTSHUB_LICENSE_KEY", "").strip()
    if env_key:
        return env_key
    try:
        with db.get_conn() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'saas_license_key'").fetchone()
            return (row["value"] or "").strip() if row else ""
    except Exception:
        return ""


def save_license_key(license_key: str, workspace_id: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id) if (workspace_id and int(workspace_id) > 1) else None
    check = verify_license_key(license_key, workspace_id=ws_id)
    if not check.get("valid"):
        return {"ok": False, "error": check.get("error") or "Clé de licence invalide."}
    clean_key = license_key.strip()
    if ws_id:
        bind_license_to_workspace(clean_key, ws_id)
        return {"ok": True, "status": check}
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES ('saas_license_key', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (clean_key,),
        )
    return {"ok": True, "status": check}


def get_current_license_status() -> Dict[str, Any]:
    required = is_license_required()
    key = get_stored_license_key()
    if key:
        info = verify_license_key(key)
        info["required"] = required
        info["has_key"] = True
        info["workspace_id"] = 1
        info["contacts_used"] = _count_workspace_contacts(1)
        return info
    if not required:
        return {
            "valid": True,
            "required": False,
            "has_key": False,
            "mode": "owner_unlimited",
            "client": "Instance Propriétaire (Illimitée)",
            "plan": "owner",
            "exp": "illimité",
            "days_left": 99999,
            "workspace_id": 1,
            "contacts_used": _count_workspace_contacts(1),
        }
    return {
        "valid": False,
        "required": True,
        "has_key": False,
        "expired": False,
        "workspace_id": 1,
        "error": "Aucune clé de licence active. Entrez votre clé d'abonnement pour débloquer l'application.",
    }


def get_workspace_license_status(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    if ws_id > 1:
        ws_key = get_stored_license_key(ws_id)
        if ws_key:
            info = verify_license_key(ws_key, workspace_id=ws_id)
            info["required"] = True
            info["has_key"] = True
            info["workspace_id"] = ws_id
            info["contacts_used"] = _count_workspace_contacts(ws_id)
            return info
    return get_current_license_status()


def check_contact_quota(workspace_id: int, additional: int = 1) -> Tuple[bool, str]:
    st = get_workspace_license_status(int(workspace_id or 1))
    if not st.get("required"):
        return True, ""
    max_c = int(st.get("max_contacts") or 0)
    if max_c <= 0:
        return True, ""
    used = int(st.get("contacts_used") or 0)
    if used + max(1, int(additional or 1)) > max_c:
        return (
            False,
            f"Quota de contacts atteint ({used}/{max_c}) pour votre plan {str(st.get('plan') or '').upper()}. Passez au plan supérieur ou renouvelez votre licence.",
        )
    return True, ""
