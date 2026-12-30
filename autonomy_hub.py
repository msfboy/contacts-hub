"""Pack Autonomie #1 — Backups Cloud, Watchdog WhatsApp, Relances Impayés Auto,
Finance (Dépenses, P&L temps réel, Paie/Commissions) et Stock physique MSF GROUP.
"""
from __future__ import annotations

import csv
import gzip
import html
import io
import os
import re
import shutil
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import db

EXPENSE_CATEGORIES = [
    "Loyer & Charges",
    "Salaires & Primes",
    "Publicité & Marketing",
    "Impression Livres & Supports",
    "Internet & Télécom",
    "Électricité & Eau",
    "Transport & Terrain",
    "Matériel & Fournitures",
    "Prestataires & Formateurs",
    "Autre",
]

DEFAULT_INVENTORY_ITEMS = [
    {
        "sku": "LIVRE-ZB",
        "name": "Livre « Zéro Blocage en Anglais »",
        "category": "Livre",
        "unit_price": 10000.0,
        "unit_cost": 2500.0,
        "low_stock_threshold": 15,
    },
    {
        "sku": "KIT-VIP",
        "name": "Pack / Kit VIP MSF GROUP",
        "category": "Kit",
        "unit_price": 15000.0,
        "unit_cost": 4500.0,
        "low_stock_threshold": 10,
    },
    {
        "sku": "TSHIRT-MSF",
        "name": "T-shirt Officiel MSF GROUP",
        "category": "Goodies",
        "unit_price": 5000.0,
        "unit_cost": 2000.0,
        "low_stock_threshold": 10,
    },
    {
        "sku": "MANUEL-BC27",
        "name": "Livret & Supports Bootcamp 2027",
        "category": "Support",
        "unit_price": 5000.0,
        "unit_cost": 1500.0,
        "low_stock_threshold": 15,
    },
]

_SAFE_BACKUP_RE = re.compile(r"^msf_backup_[0-9_]+\.db\.gz$")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _month_str() -> str:
    return datetime.now().strftime("%Y-%m")


def _get_setting(key: str, default: str = "") -> str:
    with db.get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row and row["value"] is not None else default


def _set_setting(key: str, val: str) -> None:
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(val)),
        )


def _ws_key(ws_id: int, name: str) -> str:
    w = int(ws_id or 1)
    return name if w == 1 else f"{name}_ws_{w}"


def get_backup_dir() -> str:
    base = os.path.dirname(os.path.abspath(db.DB_PATH)) if getattr(db, "DB_PATH", "") else db.DATA_DIR
    bdir = os.path.join(base, "backups")
    os.makedirs(bdir, exist_ok=True)
    return bdir


# ==============================================================================
# SETTINGS & SYSTEM EVENTS
# ==============================================================================


def get_autonomy_config(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    return {
        "backup_enabled": _get_setting(_ws_key(ws_id, "autonomy_backup_enabled"), "1") == "1",
        "backup_hour": _get_setting(_ws_key(ws_id, "autonomy_backup_hour"), "02:30") or "02:30",
        "backup_keep_local": int(_get_setting(_ws_key(ws_id, "autonomy_backup_keep_local"), "7") or 7),
        "last_backup_date": _get_setting(_ws_key(ws_id, "autonomy_last_backup_date"), ""),
        "last_backup_file": _get_setting(_ws_key(ws_id, "autonomy_last_backup_file"), ""),
        "wa_watchdog_enabled": _get_setting(_ws_key(ws_id, "autonomy_wa_watchdog_enabled"), "1") == "1",
        "wa_alert_emails": _get_setting(_ws_key(ws_id, "autonomy_wa_alert_emails"), ""),
        "wa_cooldown_min": int(_get_setting(_ws_key(ws_id, "autonomy_wa_cooldown_min"), "120") or 120),
        "wa_last_state": _get_setting(_ws_key(ws_id, "autonomy_wa_last_state"), "unknown"),
        "wa_fail_streak": int(_get_setting(_ws_key(ws_id, "autonomy_wa_fail_streak"), "0") or 0),
        "unpaid_enabled": _get_setting(_ws_key(ws_id, "autonomy_unpaid_enabled"), "0") == "1",
        "unpaid_interval_days": int(_get_setting(_ws_key(ws_id, "autonomy_unpaid_interval_days"), "7") or 7),
        "unpaid_grace_days": int(_get_setting(_ws_key(ws_id, "autonomy_unpaid_grace_days"), "5") or 5),
        "unpaid_channels": _get_setting(_ws_key(ws_id, "autonomy_unpaid_channels"), "both") or "both",
        "last_unpaid_wave_date": _get_setting(_ws_key(ws_id, "autonomy_last_unpaid_wave_date"), ""),
    }


def save_autonomy_config(data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    if "backup_enabled" in data:
        _set_setting(_ws_key(ws_id, "autonomy_backup_enabled"), "1" if data.get("backup_enabled") else "0")
    if "backup_hour" in data and re.fullmatch(r"\d{2}:\d{2}", str(data.get("backup_hour") or "").strip()):
        _set_setting(_ws_key(ws_id, "autonomy_backup_hour"), str(data["backup_hour"]).strip())
    if "backup_keep_local" in data:
        _set_setting(_ws_key(ws_id, "autonomy_backup_keep_local"), str(max(1, min(30, int(data.get("backup_keep_local") or 7)))))
    if "wa_watchdog_enabled" in data:
        _set_setting(_ws_key(ws_id, "autonomy_wa_watchdog_enabled"), "1" if data.get("wa_watchdog_enabled") else "0")
    if "wa_alert_emails" in data:
        _set_setting(_ws_key(ws_id, "autonomy_wa_alert_emails"), str(data.get("wa_alert_emails") or "").strip())
    if "wa_cooldown_min" in data:
        _set_setting(_ws_key(ws_id, "autonomy_wa_cooldown_min"), str(max(5, min(1440, int(data.get("wa_cooldown_min") or 120)))))
    if "unpaid_enabled" in data:
        _set_setting(_ws_key(ws_id, "autonomy_unpaid_enabled"), "1" if data.get("unpaid_enabled") else "0")
    if "unpaid_interval_days" in data:
        _set_setting(_ws_key(ws_id, "autonomy_unpaid_interval_days"), str(max(1, min(60, int(data.get("unpaid_interval_days") or 7)))))
    if "unpaid_grace_days" in data:
        _set_setting(_ws_key(ws_id, "autonomy_unpaid_grace_days"), str(max(0, min(60, int(data.get("unpaid_grace_days") or 5)))))
    if "unpaid_channels" in data:
        ch = str(data.get("unpaid_channels") or "both").strip().lower()
        if ch in ("both", "whatsapp", "email"):
            _set_setting(_ws_key(ws_id, "autonomy_unpaid_channels"), ch)
    return get_autonomy_config(ws_id)


def log_event(workspace_id: int, category: str, severity: str, title: str, detail: str = "") -> None:
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO autonomy_system_events (workspace_id, category, severity, title, detail, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (int(workspace_id or 1), category, severity, title[:200], detail[:1000], _now_iso()),
        )


def list_events(workspace_id: int = 1, limit: int = 40) -> List[Dict[str, Any]]:
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM autonomy_system_events
            WHERE COALESCE(workspace_id, 1) = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(workspace_id or 1), int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


# ==============================================================================
# PILLAR 1 — DAILY DATABASE BACKUP (SQLITE BACKUP API + GZIP + GOOGLE DRIVE)
# ==============================================================================


def list_local_backups() -> List[Dict[str, Any]]:
    bdir = get_backup_dir()
    items: List[Dict[str, Any]] = []
    for fname in os.listdir(bdir):
        if not _SAFE_BACKUP_RE.fullmatch(fname):
            continue
        fpath = os.path.join(bdir, fname)
        if not os.path.isfile(fpath):
            continue
        st = os.stat(fpath)
        items.append({
            "filename": fname,
            "size_kb": round(st.st_size / 1024.0, 1),
            "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        })
    items.sort(key=lambda x: x["filename"], reverse=True)
    return items


def run_database_backup(
    workspace_id: int = 1,
    upload_to_drive: bool = True,
    trigger: str = "manual",
) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    cfg = get_autonomy_config(ws_id)
    bdir = get_backup_dir()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tmp_db = os.path.join(bdir, f"tmp_{stamp}.db")
    gz_name = f"msf_backup_{stamp}.db.gz"
    gz_path = os.path.join(bdir, gz_name)

    src = None
    dst = None
    try:
        src = sqlite3.connect(db.DB_PATH, timeout=20.0)
        dst = sqlite3.connect(tmp_db)
        src.backup(dst)
    finally:
        if dst is not None:
            try:
                dst.close()
            except Exception:
                pass
        if src is not None:
            try:
                src.close()
            except Exception:
                pass

    try:
        with open(tmp_db, "rb") as f_in, gzip.open(gz_path, "wb", compresslevel=6) as f_out:
            shutil.copyfileobj(f_in, f_out)
    finally:
        if os.path.exists(tmp_db):
            try:
                os.remove(tmp_db)
            except Exception:
                pass

    size_kb = round(os.path.getsize(gz_path) / 1024.0, 1)

    # Rotate local snapshots
    keep = max(1, int(cfg.get("backup_keep_local") or 7))
    existing = list_local_backups()
    for old in existing[keep:]:
        try:
            os.remove(os.path.join(bdir, old["filename"]))
        except Exception:
            pass

    drive_uploaded = False
    drive_msg = "Upload Google Drive ignoré (mode local)."
    if upload_to_drive:
        import gdrive_client
        ok_up, msg_up, err_up = gdrive_client.upload_backup(gz_path, workspace_id=ws_id)
        drive_uploaded = bool(ok_up)
        drive_msg = msg_up if ok_up else (err_up or "Google Drive non connecté.")

    _set_setting(_ws_key(ws_id, "autonomy_last_backup_date"), _today_str())
    _set_setting(_ws_key(ws_id, "autonomy_last_backup_file"), gz_name)

    sev = "success" if (drive_uploaded or not upload_to_drive) else "warning"
    log_event(
        ws_id,
        "backup",
        sev,
        f"Sauvegarde {trigger} : {gz_name} ({size_kb} Ko)",
        drive_msg,
    )
    return {
        "ok": True,
        "filename": gz_name,
        "size_kb": size_kb,
        "drive_uploaded": drive_uploaded,
        "drive_message": drive_msg,
        "local_backups": list_local_backups(),
    }


# ==============================================================================
# PILLAR 2 — WHATSAPP DISCONNECTION WATCHDOG
# ==============================================================================


def _resolve_watchdog_emails(ws_id: int) -> List[str]:
    cfg = get_autonomy_config(ws_id)
    out: List[str] = []
    for part in re.split(r"[,;\s]+", cfg.get("wa_alert_emails") or ""):
        em = part.strip().lower()
        if em and "@" in em and em not in out:
            out.append(em)

    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT email FROM team_ops_members
            WHERE COALESCE(workspace_id, 1) = ? AND is_active = 1
              AND (is_director = 1 OR role_key = 'assistante_1')
              AND TRIM(email) != ''
            """,
            (ws_id,),
        ).fetchall()
    for r in rows:
        em = (r["email"] or "").strip().lower()
        if em and "@" in em and em not in out:
            out.append(em)
    return out


def check_wa_watchdog(workspace_id: int = 1, force_alert: bool = False) -> Dict[str, Any]:
    import campaigns
    import wa_client

    ws_id = int(workspace_id or 1)
    cfg = get_autonomy_config(ws_id)
    st = wa_client.bridge_get("/status", timeout=3.0, workspace_id=ws_id) or {}
    state = (st.get("state") or "offline").strip().lower()
    connected = state == "connected"

    prev_state = (cfg.get("wa_last_state") or "unknown").lower()
    fail_streak = int(cfg.get("wa_fail_streak") or 0)
    last_alert_ts = float(_get_setting(_ws_key(ws_id, "autonomy_wa_last_alert_ts"), "0") or 0)
    cooldown_sec = max(300, int(cfg.get("wa_cooldown_min") or 120) * 60)
    now_ts = time.time()

    recipients = _resolve_watchdog_emails(ws_id)
    alert_sent = False
    recovery_sent = False
    ws = db.get_workspace(ws_id)
    ws_name = ws.get("name") or "MSF GROUP"
    pub_url = (os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or "https://web-production-c827d2f7.up.railway.app"

    if not connected:
        fail_streak += 1
        _set_setting(_ws_key(ws_id, "autonomy_wa_fail_streak"), str(fail_streak))
        _set_setting(_ws_key(ws_id, "autonomy_wa_last_state"), state)

        should_alert = force_alert or (fail_streak >= 2 and (now_ts - last_alert_ts) >= cooldown_sec)
        if should_alert and recipients:
            body_html = f"""
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;border:1px solid #fecaca;border-radius:12px;overflow:hidden;">
              <div style="background:#991b1b;color:#fff;padding:18px 22px;">
                <h2 style="margin:0;font-size:18px;">🚨 Alerte : Session WhatsApp déconnectée</h2>
                <div style="font-size:12px;opacity:.9;">{html.escape(ws_name)} · État détecté : {html.escape(state)}</div>
              </div>
              <div style="padding:20px 22px;font-size:14px;color:#0f172a;line-height:1.5;">
                <p>Le Watchdog automatique signale que la connexion WhatsApp officielle est actuellement <strong>hors ligne ({html.escape(state)})</strong>.</p>
                <p>Les campagnes, l'Agent 24/7 et les briefings WhatsApp sont suspendus jusqu'à reconnexion.</p>
                <p style="margin-top:18px;">
                  <a href="{html.escape(pub_url)}" style="display:inline-block;padding:11px 20px;background:#0f172a;color:#fff;text-decoration:none;border-radius:8px;font-weight:700;">
                    📲 Ouvrir le CRM pour scanner / reconnecter
                  </a>
                </p>
              </div>
            </div>
            """
            sent_any = False
            for rcpt in recipients:
                er = campaigns.send_direct_email(
                    to_email=rcpt,
                    subject=f"[URGENT - {ws_name}] WhatsApp déconnecté ({state})",
                    body=body_html,
                    workspace_id=ws_id,
                )
                if er.get("ok"):
                    sent_any = True
            if sent_any:
                alert_sent = True
                _set_setting(_ws_key(ws_id, "autonomy_wa_last_alert_ts"), str(int(now_ts)))
            log_event(
                ws_id,
                "wa_watchdog",
                "critical",
                f"WhatsApp hors ligne ({state}) — alerte email envoyée à {len(recipients)} destinataire(s)",
                st.get("error") or "",
            )
    else:
        was_alerted = last_alert_ts > 0 and prev_state != "connected"
        _set_setting(_ws_key(ws_id, "autonomy_wa_fail_streak"), "0")
        _set_setting(_ws_key(ws_id, "autonomy_wa_last_state"), "connected")
        if was_alerted:
            _set_setting(_ws_key(ws_id, "autonomy_wa_last_alert_ts"), "0")
            if recipients:
                body_rec = (
                    f"<div style='font-family:Arial,sans-serif;padding:18px;border:1px solid #bbf7d0;border-radius:10px;'>"
                    f"<h3 style='color:#065f46;margin-top:0;'>🟢 WhatsApp reconnecté — {html.escape(ws_name)}</h3>"
                    f"<p>La session WhatsApp est de nouveau opérationnelle. Les automatisations reprennent normalement.</p></div>"
                )
                for rcpt in recipients:
                    er = campaigns.send_direct_email(
                        to_email=rcpt,
                        subject=f"[OK - {ws_name}] Session WhatsApp rétablie",
                        body=body_rec,
                        workspace_id=ws_id,
                    )
                    if er.get("ok"):
                        recovery_sent = True
            log_event(ws_id, "wa_watchdog", "success", "Session WhatsApp rétablie (connected)", "")

    return {
        "ok": True,
        "state": state,
        "connected": connected,
        "fail_streak": fail_streak if not connected else 0,
        "alert_sent": alert_sent,
        "recovery_sent": recovery_sent,
        "recipients": recipients,
        "me": st.get("me") or {},
    }


# ==============================================================================
# PILLAR 3 — AUTOMATED UNPAID TUITION REMINDERS
# ==============================================================================


def list_unpaid_reminder_logs(workspace_id: int = 1, limit: int = 50) -> List[Dict[str, Any]]:
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM unpaid_reminder_logs
            WHERE COALESCE(workspace_id, 1) = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(workspace_id or 1), int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def run_unpaid_reminders_wave(
    workspace_id: int = 1,
    force: bool = False,
    max_batch: int = 25,
) -> Dict[str, Any]:
    import campaigns
    import payments_hub

    ws_id = int(workspace_id or 1)
    cfg = get_autonomy_config(ws_id)
    unpaid = payments_hub.list_unpaid_balances(workspace_id=ws_id)
    ws = db.get_workspace(ws_id)
    ws_name = ws.get("name") or "MSF GROUP"
    currency = ws.get("currency") or "FCFA"

    grace_days = max(0, int(cfg.get("unpaid_grace_days") or 5))
    interval_days = max(1, int(cfg.get("unpaid_interval_days") or 7))
    channels = (cfg.get("unpaid_channels") or "both").lower()
    cutoff_grace = (datetime.now() - timedelta(days=grace_days)).strftime("%Y-%m-%d")
    cutoff_cooldown = (datetime.now() - timedelta(days=interval_days)).isoformat(timespec="seconds")

    wa_sent = 0
    em_sent = 0
    skipped = 0
    failed = 0
    details: List[Dict[str, Any]] = []

    with db.get_conn() as conn:
        recent_rows = conn.execute(
            """
            SELECT student_key, MAX(sent_at) AS last_sent
            FROM unpaid_reminder_logs
            WHERE COALESCE(workspace_id, 1) = ? AND (wa_status = 'sent' OR email_status = 'sent')
            GROUP BY student_key
            """,
            (ws_id,),
        ).fetchall()
    last_sent_map = {r["student_key"]: r["last_sent"] for r in recent_rows}

    for item in unpaid[:max_batch]:
        skey = f"{(item['student_name'] or '').strip().lower()}::{(item['course_name'] or '').strip().lower()}"
        if not force:
            last_paid = (item.get("last_paid_at") or "")[:10]
            if last_paid and last_paid > cutoff_grace:
                skipped += 1
                continue
            if last_sent_map.get(skey, "") >= cutoff_cooldown:
                skipped += 1
                continue

        phone = (item.get("student_phone") or "").strip()
        email = (item.get("student_email") or "").strip().lower()
        if not phone and not email:
            skipped += 1
            continue

        wa_status = "skipped"
        em_status = "skipped"
        errs: List[str] = []

        if channels in ("both", "whatsapp") and phone:
            wr = payments_hub.send_unpaid_reminder_wa(
                student_name=item["student_name"],
                phone=phone,
                course_name=item["course_name"],
                remaining_balance=item["remaining_balance"],
                workspace_id=ws_id,
            )
            if wr.get("ok"):
                wa_status = "sent"
                wa_sent += 1
            else:
                wa_status = "failed"
                errs.append(f"WA: {wr.get('error') or 'erreur'}")

        if channels in ("both", "email") and email:
            rem_fmt = f"{int(round(item['remaining_balance'])):,}".replace(",", " ") + f" {currency}"
            paid_fmt = f"{int(round(item['cumulative_paid'])):,}".replace(",", " ") + f" {currency}"
            body_html = f"""
            <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;border:1px solid #cbd5e1;border-radius:12px;overflow:hidden;">
              <div style="background:#0f172a;color:#fff;padding:18px 22px;">
                <div style="font-size:11px;letter-spacing:1.2px;color:#93c5fd;text-transform:uppercase;">{html.escape(ws_name)}</div>
                <h2 style="margin:6px 0 0;font-size:18px;">Rappel courtois de solde d'écolage</h2>
              </div>
              <div style="padding:22px;color:#0f172a;font-size:14px;line-height:1.55;">
                <p>Bonjour <strong>{html.escape(item['student_name'])}</strong>,</p>
                <p>Sauf erreur ou règlement récent de votre part, un reliquat reste dû pour votre inscription à <strong>{html.escape(item['course_name'])}</strong> :</p>
                <ul>
                  <li>Déjà réglé : <strong>{paid_fmt}</strong></li>
                  <li>Reste à solder : <strong style="color:#b91c1c;">{rem_fmt}</strong></li>
                </ul>
                <p>{"Tout règlement s'effectue auprès d'<strong>Assistante #1 au centre d'Avédji (reçu officiel 12B)</strong> ou sur nos comptes officiels TMoney / Flooz." if ws_id == 1 else "Tout règlement s'effectue auprès de <strong>notre secrétariat / caisse officielle</strong> ou sur nos moyens de paiement habituels."}</p>
                <p style="margin-bottom:0;">Merci pour votre confiance et belle progression !</p>
              </div>
            </div>
            """
            er = campaigns.send_direct_email(
                to_email=email,
                subject=f"[{ws_name}] Rappel écolage — {item['course_name']}",
                body=body_html,
                to_name=item["student_name"],
                workspace_id=ws_id,
            )
            if er.get("ok"):
                em_status = "sent"
                em_sent += 1
            else:
                em_status = "failed"
                errs.append(f"Email: {er.get('error') or 'erreur'}")

        if wa_status == "failed" and em_status != "sent":
            failed += 1
        elif em_status == "failed" and wa_status != "sent":
            failed += 1

        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO unpaid_reminder_logs (
                    workspace_id, student_key, student_name, course_name,
                    remaining_balance, wa_status, email_status, error_detail, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ws_id, skey, item["student_name"], item["course_name"],
                    float(item["remaining_balance"]), wa_status, em_status,
                    " | ".join(errs)[:400], _now_iso(),
                ),
            )
        details.append({
            "student_name": item["student_name"],
            "remaining_balance": item["remaining_balance"],
            "wa_status": wa_status,
            "email_status": em_status,
        })

    if wa_sent or em_sent:
        _set_setting(_ws_key(ws_id, "autonomy_last_unpaid_wave_date"), _today_str())
        log_event(
            ws_id,
            "unpaid_auto",
            "info",
            f"Relance impayés : {wa_sent} WhatsApp, {em_sent} Email(s) envoyés",
            f"Éligibles scannés : {len(unpaid)}, ignorés (délai/cooldown) : {skipped}",
        )

    return {
        "ok": True,
        "scanned": len(unpaid),
        "wa_sent": wa_sent,
        "email_sent": em_sent,
        "skipped": skipped,
        "failed": failed,
        "details": details,
    }


# ==============================================================================
# PILLAR 4 — EXPENSES, REAL-TIME P&L & MONTHLY PAYROLL / COMMISSIONS
# ==============================================================================


def list_expenses(workspace_id: int = 1, month_ym: Optional[str] = None) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ym = (month_ym or "").strip()
    with db.get_conn() as conn:
        if ym and ym != "all":
            rows = conn.execute(
                """
                SELECT * FROM finance_expenses
                WHERE COALESCE(workspace_id, 1) = ? AND expense_date LIKE ?
                ORDER BY expense_date DESC, id DESC
                """,
                (ws_id, f"{ym}%"),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM finance_expenses
                WHERE COALESCE(workspace_id, 1) = ?
                ORDER BY expense_date DESC, id DESC
                LIMIT 300
                """,
                (ws_id,),
            ).fetchall()
    return [dict(r) for r in rows]


def add_expense(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    label = (data.get("label") or "").strip()
    try:
        amount = float(data.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0.0
    if not label or amount <= 0:
        return {"ok": False, "error": "Libellé et montant (> 0) requis."}

    exp_date = (data.get("expense_date") or _today_str()).strip()[:10]
    cat = (data.get("category") or "Autre").strip() or "Autre"
    center = (data.get("center") or "Global").strip() or "Global"
    method = (data.get("payment_method") or "Espèces").strip() or "Espèces"
    ref = (data.get("receipt_ref") or "").strip()[:80]
    approved = (data.get("approved_by") or "").strip()[:80]
    notes = (data.get("notes") or "").strip()[:400]

    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO finance_expenses (
                workspace_id, expense_date, category, center, label, amount,
                payment_method, receipt_ref, approved_by, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ws_id, exp_date, cat, center, label[:200], amount, method, ref, approved, notes, _now_iso()),
        )
        eid = cur.lastrowid
    return {"ok": True, "id": eid}


def delete_expense(workspace_id: int, exp_id: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM finance_expenses WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(exp_id), int(workspace_id or 1)),
        )
    return {"ok": cur.rowcount > 0}


def generate_monthly_payroll(workspace_id: int = 1, month_ym: Optional[str] = None) -> Dict[str, Any]:
    import team_ops_hub

    ws_id = int(workspace_id or 1)
    ym = (month_ym or _month_str()).strip()
    if not re.fullmatch(r"\d{4}-\d{2}", ym):
        ym = _month_str()

    members = team_ops_hub.list_members(ws_id, active_only=True)
    try:
        comm_pct = float(_get_setting("sales_commission_pct", "10") or 10.0)
    except (TypeError, ValueError):
        comm_pct = 10.0

    with db.get_conn() as conn:
        pay_rows = conn.execute(
            """
            SELECT sp.amount_paid,
                   COALESCE(
                       NULLIF(TRIM(sp.rep_username), ''),
                       NULLIF(TRIM(co.rep_username), ''),
                       NULLIF(TRIM(er.rep_username), ''),
                       NULLIF(TRIM(c.assigned_to), ''),
                       ''
                   ) AS effective_rep
            FROM student_payments sp
            LEFT JOIN contacts c ON c.id = sp.contact_id
            LEFT JOIN catalog_orders co ON sp.order_ref != '' AND co.order_ref = sp.order_ref
            LEFT JOIN event_registrations er ON sp.order_ref != '' AND er.ticket_code = sp.order_ref
            WHERE COALESCE(sp.workspace_id, 1) = ? AND sp.paid_at LIKE ?
            """,
            (ws_id, f"{ym}%"),
        ).fetchall()

        rep_rev: Dict[str, float] = {}
        for pr in pay_rows:
            rk = (pr["effective_rep"] or "").strip().lower()
            if rk:
                rep_rev[rk] = rep_rev.get(rk, 0.0) + float(pr["amount_paid"] or 0.0)

        existing_rows = conn.execute(
            "SELECT * FROM payroll_runs WHERE COALESCE(workspace_id, 1) = ? AND month_ym = ?",
            (ws_id, ym),
        ).fetchall()
        existing_map = {r["full_name"]: dict(r) for r in existing_rows}

        now_iso = _now_iso()
        count = 0
        for m in members:
            uname = (m.get("user_username") or "").strip().lower()
            ex = existing_map.get(m["full_name"]) or {}
            rate = comm_pct if (m.get("role_key") or "").startswith("commercial") else 0.0
            rev = float(rep_rev.get(uname, 0.0)) if uname else 0.0
            comm = round(rev * (rate / 100.0), 0)

            base_sal = float(ex.get("base_salary") or 0.0)
            bonus = float(ex.get("bonus_amount") or 0.0)
            deduct = float(ex.get("deductions") or 0.0)
            status = ex.get("status") or "draft"
            paid_at = ex.get("paid_at") or ""
            notes = ex.get("notes") or ""
            net = max(0.0, base_sal + comm + bonus - deduct)

            conn.execute(
                """
                INSERT INTO payroll_runs (
                    workspace_id, month_ym, member_id, rep_username, full_name, role_title,
                    base_salary, sales_revenue, commission_amount, bonus_amount, deductions,
                    net_payable, status, paid_at, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_id, month_ym, full_name) DO UPDATE SET
                    member_id = excluded.member_id,
                    rep_username = excluded.rep_username,
                    role_title = excluded.role_title,
                    sales_revenue = excluded.sales_revenue,
                    commission_amount = excluded.commission_amount,
                    net_payable = excluded.net_payable,
                    updated_at = excluded.updated_at
                """,
                (
                    ws_id, ym, m["id"], uname, m["full_name"], m.get("role_title") or "",
                    base_sal, rev, comm, bonus, deduct, net, status, paid_at, notes, now_iso,
                ),
            )
            count += 1

    return {"ok": True, "month_ym": ym, "rows": list_payroll(ws_id, ym), "count": count}


def list_payroll(workspace_id: int = 1, month_ym: Optional[str] = None) -> List[Dict[str, Any]]:
    ws_id = int(workspace_id or 1)
    ym = (month_ym or _month_str()).strip()
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT p.* FROM payroll_runs p
            LEFT JOIN team_ops_members m ON m.id = p.member_id
            WHERE COALESCE(p.workspace_id, 1) = ? AND p.month_ym = ?
            ORDER BY COALESCE(m.sort_order, 99) ASC, p.id ASC
            """,
            (ws_id, ym),
        ).fetchall()
    return [dict(r) for r in rows]


def update_payroll_row(workspace_id: int, row_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM payroll_runs WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(row_id), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Ligne de paie introuvable."}
        cur_row = dict(row)

        def _f(k: str) -> float:
            try:
                return max(0.0, float(data[k]) if k in data else float(cur_row.get(k) or 0))
            except (TypeError, ValueError):
                return float(cur_row.get(k) or 0)

        base_sal = _f("base_salary")
        bonus = _f("bonus_amount")
        deduct = _f("deductions")
        comm = _f("commission_amount")
        status = (data.get("status") or cur_row.get("status") or "draft").strip().lower()
        if status not in ("draft", "validated", "paid"):
            status = "draft"
        notes = (data.get("notes") if "notes" in data else cur_row.get("notes") or "")[:300]
        net = max(0.0, base_sal + comm + bonus - deduct)
        paid_at = cur_row.get("paid_at") or ""
        if status == "paid" and not paid_at:
            paid_at = _today_str()

        conn.execute(
            """
            UPDATE payroll_runs SET
                base_salary = ?, commission_amount = ?, bonus_amount = ?, deductions = ?,
                net_payable = ?, status = ?, paid_at = ?, notes = ?, updated_at = ?
            WHERE id = ? AND COALESCE(workspace_id, 1) = ?
            """,
            (base_sal, comm, bonus, deduct, net, status, paid_at, notes, _now_iso(), int(row_id), ws_id),
        )

    if status == "paid" and cur_row.get("status") != "paid" and data.get("auto_log_expense") and net > 0:
        add_expense(
            ws_id,
            {
                "expense_date": _today_str(),
                "category": "Salaires & Primes",
                "center": "Global",
                "label": f"Paie {cur_row['month_ym']} — {cur_row['full_name']}",
                "amount": net,
                "payment_method": "Virement / Mobile Money",
                "receipt_ref": f"PAIE-{cur_row['month_ym']}-{row_id}",
            },
        )

    with db.get_conn() as conn:
        updated = dict(conn.execute("SELECT * FROM payroll_runs WHERE id = ?", (int(row_id),)).fetchone())
    return {"ok": True, "row": updated}


def export_payroll_csv(workspace_id: int = 1, month_ym: Optional[str] = None) -> bytes:
    ym = (month_ym or _month_str()).strip()
    rows = list_payroll(workspace_id, ym)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Mois", "Collaborateur", "Poste", "Salaire Fixe", "CA Attribue", "Commissions", "Prime", "Retenues", "Net a Payer", "Statut", "Date Paiement", "Notes"])
    for r in rows:
        w.writerow([
            r["month_ym"], r["full_name"], r["role_title"],
            int(r["base_salary"]), int(r["sales_revenue"]), int(r["commission_amount"]),
            int(r["bonus_amount"]), int(r["deductions"]), int(r["net_payable"]),
            r["status"], r["paid_at"], r["notes"],
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def get_pnl_summary(workspace_id: int = 1, month_ym: Optional[str] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    ym = (month_ym or _month_str()).strip()
    is_all = ym == "all"

    with db.get_conn() as conn:
        if is_all:
            pay_row = conn.execute(
                "SELECT COALESCE(SUM(amount_paid), 0) AS rev, COUNT(*) AS cnt FROM student_payments WHERE COALESCE(workspace_id, 1) = ?",
                (ws_id,),
            ).fetchone()
            exp_rows = conn.execute(
                "SELECT category, SUM(amount) AS s, COUNT(*) AS cnt FROM finance_expenses WHERE COALESCE(workspace_id, 1) = ? GROUP BY category",
                (ws_id,),
            ).fetchall()
            pr_row = conn.execute(
                "SELECT COALESCE(SUM(net_payable), 0) AS tot FROM payroll_runs WHERE COALESCE(workspace_id, 1) = ?",
                (ws_id,),
            ).fetchone()
            sal_logged = conn.execute(
                "SELECT COALESCE(SUM(amount), 0) AS s FROM finance_expenses WHERE COALESCE(workspace_id, 1) = ? AND category = 'Salaires & Primes'",
                (ws_id,),
            ).fetchone()
        else:
            pay_row = conn.execute(
                "SELECT COALESCE(SUM(amount_paid), 0) AS rev, COUNT(*) AS cnt FROM student_payments WHERE COALESCE(workspace_id, 1) = ? AND paid_at LIKE ?",
                (ws_id, f"{ym}%"),
            ).fetchone()
            exp_rows = conn.execute(
                "SELECT category, SUM(amount) AS s, COUNT(*) AS cnt FROM finance_expenses WHERE COALESCE(workspace_id, 1) = ? AND expense_date LIKE ? GROUP BY category",
                (ws_id, f"{ym}%"),
            ).fetchall()
            pr_row = conn.execute(
                "SELECT COALESCE(SUM(net_payable), 0) AS tot FROM payroll_runs WHERE COALESCE(workspace_id, 1) = ? AND month_ym = ?",
                (ws_id, ym),
            ).fetchone()
            sal_logged = conn.execute(
                "SELECT COALESCE(SUM(amount), 0) AS s FROM finance_expenses WHERE COALESCE(workspace_id, 1) = ? AND expense_date LIKE ? AND category = 'Salaires & Primes'",
                (ws_id, f"{ym}%"),
            ).fetchone()

    revenue = float(pay_row["rev"] or 0.0)
    payments_count = int(pay_row["cnt"] or 0)
    by_category: Dict[str, float] = {}
    expenses_total = 0.0
    for er in exp_rows:
        amt = float(er["s"] or 0.0)
        by_category[er["category"]] = amt
        expenses_total += amt

    # Avoid double-counting payroll if salaries were already logged into finance_expenses
    payroll_committed = float(pr_row["tot"] or 0.0)
    sal_exp = float(sal_logged["s"] or 0.0)
    unlogged_payroll = max(0.0, payroll_committed - sal_exp)
    total_costs = expenses_total + unlogged_payroll
    net_profit = revenue - total_costs
    margin_pct = round((net_profit / revenue) * 100.0, 1) if revenue > 0 else 0.0

    alerts: List[str] = []
    if revenue > 0 and margin_pct < 20.0:
        alerts.append(f"Marge nette faible ({margin_pct} %) : surveillez les dépenses.")
    if revenue > 0 and expenses_total > revenue * 0.6:
        alerts.append("Dépenses supérieures à 60 % du CA encaissé sur la période.")

    return {
        "month_ym": ym,
        "revenue": revenue,
        "payments_count": payments_count,
        "expenses_total": expenses_total,
        "payroll_committed": payroll_committed,
        "unlogged_payroll": unlogged_payroll,
        "total_costs": total_costs,
        "net_profit": net_profit,
        "margin_pct": margin_pct,
        "by_category": by_category,
        "alerts": alerts,
    }


# ==============================================================================
# PILLAR 5 — PHYSICAL INVENTORY & REP ALLOCATIONS
# ==============================================================================


def ensure_default_inventory_seeded(workspace_id: int = 1) -> None:
    ws_id = int(workspace_id or 1)
    if ws_id != 1:
        return
    with db.get_conn() as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM inventory_items WHERE COALESCE(workspace_id, 1) = ?",
            (ws_id,),
        ).fetchone()[0]
        if cnt > 0:
            return
        now = _now_iso()
        for it in DEFAULT_INVENTORY_ITEMS:
            conn.execute(
                """
                INSERT OR IGNORE INTO inventory_items (
                    workspace_id, sku, name, category, unit_price, unit_cost,
                    stock_avedji, stock_agoe, low_stock_threshold, is_active, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, 1, ?)
                """,
                (ws_id, it["sku"], it["name"], it["category"], it["unit_price"], it["unit_cost"], it["low_stock_threshold"], now),
            )


def _compute_rep_holdings(conn, ws_id: int) -> Dict[tuple, int]:
    rows = conn.execute(
        """
        SELECT item_id, LOWER(TRIM(rep_username)) AS rep, movement_type, SUM(quantity) AS qty
        FROM inventory_movements
        WHERE COALESCE(workspace_id, 1) = ? AND TRIM(rep_username) != ''
          AND movement_type IN ('assign_rep', 'return_rep', 'sale_rep')
        GROUP BY item_id, rep, movement_type
        """,
        (ws_id,),
    ).fetchall()
    balances: Dict[tuple, int] = {}
    for r in rows:
        key = (int(r["item_id"]), r["rep"])
        cur = balances.get(key, 0)
        q = int(r["qty"] or 0)
        if r["movement_type"] == "assign_rep":
            cur += q
        else:
            cur -= q
        balances[key] = cur
    return balances


def list_inventory(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    ensure_default_inventory_seeded(ws_id)
    with db.get_conn() as conn:
        item_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM inventory_items WHERE COALESCE(workspace_id, 1) = ? AND is_active = 1 ORDER BY id ASC",
                (ws_id,),
            ).fetchall()
        ]
        rep_map = _compute_rep_holdings(conn, ws_id)
        move_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT m.*, i.name AS item_name, i.sku
                FROM inventory_movements m
                LEFT JOIN inventory_items i ON i.id = m.item_id
                WHERE COALESCE(m.workspace_id, 1) = ?
                ORDER BY m.id DESC
                LIMIT 40
                """,
                (ws_id,),
            ).fetchall()
        ]

    rep_totals_by_item: Dict[int, int] = {}
    items_by_id: Dict[int, Dict[str, Any]] = {}
    for it in item_rows:
        items_by_id[it["id"]] = it
    for (iid, _rep), q in rep_map.items():
        if q > 0:
            rep_totals_by_item[iid] = rep_totals_by_item.get(iid, 0) + q

    total_units = 0
    total_stock_value = 0.0
    low_alerts: List[Dict[str, Any]] = []
    for it in item_rows:
        center_total = int(it.get("stock_avedji") or 0) + int(it.get("stock_agoe") or 0)
        in_reps = rep_totals_by_item.get(it["id"], 0)
        stock_all = center_total + in_reps
        val = stock_all * float(it.get("unit_price") or 0)
        is_low = center_total <= int(it.get("low_stock_threshold") or 0)
        it["stock_centers"] = center_total
        it["in_rep_hands"] = in_reps
        it["stock_total"] = stock_all
        it["stock_value"] = val
        it["is_low_stock"] = is_low
        total_units += stock_all
        total_stock_value += val
        if is_low:
            low_alerts.append({"id": it["id"], "sku": it["sku"], "name": it["name"], "stock_centers": center_total, "threshold": it["low_stock_threshold"]})

    rep_holdings: List[Dict[str, Any]] = []
    total_rep_cash_due = 0.0
    for (iid, rep), q in sorted(rep_map.items(), key=lambda x: (-x[1], x[0][1])):
        if q <= 0:
            continue
        it = items_by_id.get(iid) or {}
        cash_due = q * float(it.get("unit_price") or 0)
        total_rep_cash_due += cash_due
        rep_holdings.append({
            "item_id": iid,
            "sku": it.get("sku") or "",
            "item_name": it.get("name") or f"Article #{iid}",
            "rep_username": rep,
            "on_hand": q,
            "unit_price": float(it.get("unit_price") or 0),
            "cash_due_fcfa": cash_due,
        })

    return {
        "items": item_rows,
        "rep_holdings": rep_holdings,
        "low_stock_alerts": low_alerts,
        "totals": {
            "total_units": total_units,
            "total_stock_value": total_stock_value,
            "total_rep_cash_due": total_rep_cash_due,
        },
        "recent_movements": move_rows,
    }


def save_inventory_item(workspace_id: int, data: Dict[str, Any], item_id: Optional[int] = None) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    name = (data.get("name") or "").strip()
    sku = (data.get("sku") or "").strip().upper()[:32]
    if not name or not sku:
        return {"ok": False, "error": "Référence SKU et nom du produit requis."}
    try:
        price = max(0.0, float(data.get("unit_price") or 0))
        cost = max(0.0, float(data.get("unit_cost") or 0))
        thresh = max(0, int(data.get("low_stock_threshold") or 10))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Montants ou seuils invalides."}
    cat = (data.get("category") or "Livre").strip() or "Livre"
    now = _now_iso()

    with db.get_conn() as conn:
        if item_id:
            cur = conn.execute(
                """
                UPDATE inventory_items SET sku = ?, name = ?, category = ?, unit_price = ?,
                    unit_cost = ?, low_stock_threshold = ?, updated_at = ?
                WHERE id = ? AND COALESCE(workspace_id, 1) = ?
                """,
                (sku, name[:120], cat, price, cost, thresh, now, int(item_id), ws_id),
            )
            if cur.rowcount == 0:
                return {"ok": False, "error": "Article introuvable."}
            iid = int(item_id)
        else:
            cur = conn.execute(
                """
                INSERT INTO inventory_items (
                    workspace_id, sku, name, category, unit_price, unit_cost,
                    stock_avedji, stock_agoe, low_stock_threshold, is_active, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    ws_id, sku, name[:120], cat, price, cost,
                    max(0, int(data.get("stock_avedji") or 0)),
                    max(0, int(data.get("stock_agoe") or 0)),
                    thresh, now,
                ),
            )
            iid = cur.lastrowid
    return {"ok": True, "id": iid}


def record_inventory_movement(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    try:
        iid = int(data.get("item_id") or 0)
        qty = int(data.get("quantity") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Article et quantité entière valide requis."}
    if iid <= 0 or qty <= 0:
        return {"ok": False, "error": "Article et quantité (> 0) requis."}

    mtype = (data.get("movement_type") or "").strip().lower()
    valid_types = ("in_supplier", "transfer_to_agoe", "transfer_to_avedji", "assign_rep", "return_rep", "sale_direct", "sale_rep", "loss_adjust")
    if mtype not in valid_types:
        return {"ok": False, "error": "Type de mouvement invalide."}

    center_raw = (data.get("center") or "Avédji").strip()
    is_agoe = center_raw.lower().startswith("ago")
    center = "Agoè" if is_agoe else "Avédji"
    rep = (data.get("rep_username") or "").strip().lower()[:60]
    if mtype in ("assign_rep", "return_rep", "sale_rep") and not rep:
        return {"ok": False, "error": "Nom/identifiant du commercial requis pour une dotation."}

    ref = (data.get("reference") or "").strip()[:80]
    notes = (data.get("notes") or "").strip()[:300]
    now = _now_iso()

    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM inventory_items WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (iid, ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Article introuvable."}
        it = dict(row)
        av = int(it["stock_avedji"] or 0)
        ag = int(it["stock_agoe"] or 0)

        if mtype == "in_supplier":
            if is_agoe:
                ag += qty
            else:
                av += qty
        elif mtype == "transfer_to_agoe":
            if av < qty:
                return {"ok": False, "error": f"Stock Avédji insuffisant ({av} disponible(s))."}
            av -= qty
            ag += qty
        elif mtype == "transfer_to_avedji":
            if ag < qty:
                return {"ok": False, "error": f"Stock Agoè insuffisant ({ag} disponible(s))."}
            ag -= qty
            av += qty
        elif mtype in ("assign_rep", "sale_direct"):
            avail = ag if is_agoe else av
            if avail < qty:
                return {"ok": False, "error": f"Stock {center} insuffisant ({avail} disponible(s))."}
            if is_agoe:
                ag -= qty
            else:
                av -= qty
        elif mtype == "return_rep":
            rep_map = _compute_rep_holdings(conn, ws_id)
            held = rep_map.get((iid, rep), 0)
            if held < qty:
                return {"ok": False, "error": f"{rep} ne détient que {held} unité(s) en main."}
            if is_agoe:
                ag += qty
            else:
                av += qty
        elif mtype == "sale_rep":
            rep_map = _compute_rep_holdings(conn, ws_id)
            held = rep_map.get((iid, rep), 0)
            if held < qty:
                return {"ok": False, "error": f"{rep} ne détient que {held} unité(s) en dotation."}
        elif mtype == "loss_adjust":
            if is_agoe:
                ag = max(0, ag - qty)
            else:
                av = max(0, av - qty)

        conn.execute(
            "UPDATE inventory_items SET stock_avedji = ?, stock_agoe = ?, updated_at = ? WHERE id = ?",
            (av, ag, now, iid),
        )
        conn.execute(
            """
            INSERT INTO inventory_movements (
                workspace_id, item_id, movement_type, center, rep_username,
                quantity, unit_value, reference, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ws_id, iid, mtype, center, rep, qty, qty * float(it["unit_price"] or 0), ref, notes, now),
        )

    if (av + ag) <= int(it.get("low_stock_threshold") or 0):
        log_event(
            ws_id,
            "stock",
            "warning",
            f"Stock bas : {it['name']} ({av + ag} unité(s) en centres)",
            f"Avédji={av}, Agoè={ag} · Seuil d'alerte={it['low_stock_threshold']}",
        )

    return {"ok": True, "item_id": iid, "stock_avedji": av, "stock_agoe": ag}


# ==============================================================================
# MASTER AUTONOMY SCHEDULER TICK & UNIFIED DASHBOARD PAYLOAD
# ==============================================================================


def run_scheduled_autonomy_tick(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = int(workspace_id or 1)
    cfg = get_autonomy_config(ws_id)
    results: Dict[str, Any] = {"ok": True}

    if cfg.get("wa_watchdog_enabled"):
        try:
            results["wa_watchdog"] = check_wa_watchdog(ws_id, force_alert=False)
        except Exception as exc:
            results["wa_watchdog"] = {"ok": False, "error": str(exc)}

    today = _today_str()
    now_hhmm = datetime.now().strftime("%H:%M")
    if cfg.get("backup_enabled") and cfg.get("last_backup_date") != today and now_hhmm >= (cfg.get("backup_hour") or "02:30"):
        try:
            results["backup"] = run_database_backup(ws_id, upload_to_drive=True, trigger="scheduled")
        except Exception as exc:
            results["backup"] = {"ok": False, "error": str(exc)}

    if cfg.get("unpaid_enabled") and cfg.get("last_unpaid_wave_date") != today and "09:00" <= now_hhmm <= "18:00":
        try:
            results["unpaid"] = run_unpaid_reminders_wave(ws_id, force=False)
        except Exception as exc:
            results["unpaid"] = {"ok": False, "error": str(exc)}

    return results


def get_autonomy_dashboard(workspace_id: int = 1, month_ym: Optional[str] = None) -> Dict[str, Any]:
    import payments_hub
    import wa_client

    ws_id = int(workspace_id or 1)
    ym = (month_ym or _month_str()).strip()
    cfg = get_autonomy_config(ws_id)
    backups = list_local_backups()
    unpaid_list = payments_hub.list_unpaid_balances(workspace_id=ws_id)
    unpaid_total = sum(float(u.get("remaining_balance") or 0) for u in unpaid_list)
    wa_st = wa_client.bridge_get("/status", timeout=1.5, workspace_id=ws_id) if wa_client.is_bridge_alive(ws_id) else {"state": "offline"}

    return {
        "ok": True,
        "month_ym": ym,
        "config": cfg,
        "backups": backups,
        "wa_status": {"state": (wa_st.get("state") or "offline").lower(), "me": wa_st.get("me") or {}},
        "unpaid_count": len(unpaid_list),
        "unpaid_total": unpaid_total,
        "unpaid_logs": list_unpaid_reminder_logs(ws_id, limit=40),
        "pnl": get_pnl_summary(ws_id, ym),
        "expenses": list_expenses(ws_id, ym),
        "expense_categories": EXPENSE_CATEGORIES,
        "payroll": list_payroll(ws_id, ym),
        "inventory": list_inventory(ws_id),
        "events": list_events(ws_id, limit=40),
    }
