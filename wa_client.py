import atexit
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests

import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BRIDGE_DIR = os.path.join(BASE_DIR, "wa-bridge")
BRIDGE_URL = os.environ.get("WA_BRIDGE_URL", "http://127.0.0.1:5055")
BRIDGE_BASE_PORT = int(os.environ.get("WA_BRIDGE_BASE_PORT") or "5055")
DEFAULT_COUNTRY_CODE = re.sub(r"\D+", "", os.environ.get("WA_DEFAULT_COUNTRY_CODE", "228")) or "228"
_bridge_proc = None
_BRIDGE_PROCS: Dict[int, subprocess.Popen] = {}
_watchdog_started = False
_BRIDGE_START_LOCK = threading.Lock()


def _ws_port(workspace_id: int = 1) -> int:
    ws_id = max(1, int(workspace_id or 1))
    return BRIDGE_BASE_PORT + (ws_id - 1)


def _bridge_url(workspace_id: int = 1) -> str:
    ws_id = max(1, int(workspace_id or 1))
    if ws_id == 1:
        return BRIDGE_URL
    return f"http://127.0.0.1:{_ws_port(ws_id)}"


def _auth_dir(workspace_id: int = 1) -> str:
    ws_id = max(1, int(workspace_id or 1))
    if ws_id == 1:
        env_dir = (os.environ.get("WA_BRIDGE_AUTH_DIR") or "").strip()
        if env_dir:
            return env_dir
        if os.environ.get("CONTACTSHUB_DATA_DIR"):
            return os.path.join(db.DATA_DIR, "wa_auth_info")
        return os.path.join(BRIDGE_DIR, "auth_info")
    base_root = db.DATA_DIR if os.environ.get("CONTACTSHUB_DATA_DIR") else BRIDGE_DIR
    return os.path.join(base_root, f"wa_auth_info_ws_{ws_id}")


def has_saved_session(workspace_id: int = 1) -> bool:
    """Return True if valid WhatsApp credentials exist on disk for this workspace."""
    ad = _auth_dir(workspace_id)
    for fname in ("creds.json", "creds.backup.json"):
        fp = os.path.join(ad, fname)
        try:
            if os.path.isfile(fp) and os.path.getsize(fp) > 10:
                return True
        except OSError:
            pass
    return False


def stop_bridge_gracefully() -> None:
    """Terminate all wa-bridge processes cleanly so creds are preserved without logging out."""
    procs = list(_BRIDGE_PROCS.values())
    if _bridge_proc is not None and _bridge_proc not in procs:
        procs.append(_bridge_proc)
    for proc in procs:
        if proc is None:
            continue
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=4.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


atexit.register(stop_bridge_gracefully)


def start_bridge_watchdog() -> None:
    """Auto-boot wa-bridge on server startup if a WhatsApp session was previously paired, and keep it alive."""
    global _watchdog_started
    if _watchdog_started:
        return
    _watchdog_started = True

    def _loop():
        time.sleep(2.0)
        while True:
            try:
                if has_saved_session(1):
                    ensure = ensure_bridge_running(1)
                    if ensure.get("ok"):
                        st = bridge_get("/status", timeout=3.0, workspace_id=1)
                        if (
                            st.get("state") == "disconnected"
                            and st.get("hasSavedSession")
                            and not st.get("manualLogout")
                        ):
                            bridge_post("/connect", {}, timeout=5.0, workspace_id=1)
            except Exception:
                pass
            time.sleep(45.0)

    threading.Thread(target=_loop, daemon=True).start()


def normalize_digits(phone: str) -> str:
    raw = str(phone or "").strip()
    if not raw:
        return ""
    parts = [p.strip() for p in re.split(r"[/,;|\\\r\n]+", raw) if p.strip()]
    chosen = parts[0] if parts else raw
    if len(parts) > 1:
        for p in parts:
            if len(re.sub(r"\D+", "", p)) >= 7:
                chosen = p
                break
    d = re.sub(r"\D+", "", chosen)
    if d.startswith("00"):
        d = d[2:]
    if len(d) == 8 and d[0] in ("2", "7", "9"):
        d = f"{DEFAULT_COUNTRY_CODE}{d}"
    return d


def format_plus_phone(phone: str) -> str:
    d = normalize_digits(phone)
    return f"+{d}" if d else ""


def phone_to_jid(phone: str) -> str:
    d = normalize_digits(phone)
    return f"{d}@s.whatsapp.net" if d else ""


def _find_node_exe() -> Optional[str]:
    portable = os.path.join(BRIDGE_DIR, "node", "node.exe")
    if os.path.isfile(portable):
        return portable
    return shutil.which("node")


def _bridge_headers() -> Dict[str, str]:
    secret = db.get_wa_bridge_secret()
    return {"Authorization": f"Bearer {secret}"} if secret else {}


def is_bridge_alive(workspace_id: int = 1) -> bool:
    try:
        r = requests.get(f"{_bridge_url(workspace_id)}/status", headers=_bridge_headers(), timeout=1.2)
        return r.status_code == 200
    except Exception:
        return False


def ensure_bridge_running(workspace_id: int = 1) -> Dict[str, Any]:
    global _bridge_proc
    ws_id = max(1, int(workspace_id or 1))
    if is_bridge_alive(ws_id):
        return {"ok": True}

    with _BRIDGE_START_LOCK:
        if is_bridge_alive(ws_id):
            return {"ok": True}

        node_exe = _find_node_exe()
        server_js = os.path.join(BRIDGE_DIR, "server.js")
        node_modules = os.path.join(BRIDGE_DIR, "node_modules")
        if not node_exe:
            return {"ok": False, "error": "Runtime Node.js introuvable pour le pont WhatsApp."}
        if not os.path.isfile(server_js) or not os.path.isdir(node_modules):
            return {"ok": False, "error": "Dépendances du pont WhatsApp (wa-bridge) non installées."}

        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        env = os.environ.copy()
        env["WA_BRIDGE_SECRET"] = db.get_wa_bridge_secret()
        env["WA_BRIDGE_PORT"] = str(_ws_port(ws_id))
        default_port = "8080" if os.environ.get("CONTACTSHUB_SAAS_MODE") == "1" else "5050"
        flask_port = os.environ.get("PORT") or default_port
        env["CONTACTSHUB_WEBHOOK"] = f"http://127.0.0.1:{flask_port}/api/wa-bridge/webhook?ws={ws_id}"
        env.setdefault("WA_DEFAULT_COUNTRY_CODE", DEFAULT_COUNTRY_CODE)
        env["WA_MEDIA_DIR"] = os.path.join(db.DATA_DIR, "uploads")
        env["WA_BRIDGE_AUTH_DIR"] = _auth_dir(ws_id)

        log_name = "bridge.log" if ws_id == 1 else f"bridge_ws_{ws_id}.log"
        log_path = os.path.join(db.DATA_DIR if os.environ.get("CONTACTSHUB_DATA_DIR") else BRIDGE_DIR, log_name)
        try:
            if os.path.isfile(log_path) and os.path.getsize(log_path) > 5 * 1024 * 1024:
                with open(log_path, "rb") as lf:
                    lf.seek(-256 * 1024, os.SEEK_END)
                    tail = lf.read()
                with open(log_path, "wb") as lf:
                    lf.write(tail)
        except OSError:
            pass
        with open(log_path, "a", encoding="utf-8") as log_f:
            proc = subprocess.Popen(
                [node_exe, server_js],
                cwd=BRIDGE_DIR,
                env=env,
                stdout=log_f,
                stderr=log_f,
                creationflags=creationflags,
            )
            _BRIDGE_PROCS[ws_id] = proc
            if ws_id == 1:
                _bridge_proc = proc

        for _ in range(25):
            time.sleep(0.25)
            if is_bridge_alive(ws_id):
                return {"ok": True}
        return {"ok": False, "error": "Le pont WhatsApp met trop de temps à démarrer."}


def bridge_get(path: str, params: Optional[Dict[str, Any]] = None, timeout: float = 5.0, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    ensure = ensure_bridge_running(ws_id)
    if not ensure.get("ok"):
        return {"state": "offline", "error": ensure.get("error")}
    try:
        r = requests.get(f"{_bridge_url(ws_id)}{path}", params=params, headers=_bridge_headers(), timeout=timeout)
        return r.json()
    except Exception as exc:
        return {"state": "offline", "error": str(exc)}


def bridge_post(path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 15.0, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    ensure = ensure_bridge_running(ws_id)
    if not ensure.get("ok"):
        return {"ok": False, "error": ensure.get("error")}
    try:
        r = requests.post(f"{_bridge_url(ws_id)}{path}", json=payload or {}, headers=_bridge_headers(), timeout=timeout)
        data = r.json()
        if r.status_code >= 400 and "error" not in data:
            data["error"] = f"Erreur bridge HTTP {r.status_code}"
        return data
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def send_message(phone: str = "", text: str = "", jid: str = "", timeout: float = 15.0, workspace_id: int = 1, **_kwargs) -> Dict[str, Any]:
    """Normalize phone/JID and send a text message via the workspace-isolated WhatsApp bridge."""
    body = (text or "").strip()
    norm_phone = format_plus_phone(phone) if phone else ""
    target_jid = (jid or "").strip()
    if norm_phone and (not target_jid or not target_jid.endswith(("@g.us", "@lid"))):
        target_jid = phone_to_jid(norm_phone)
    elif target_jid and not target_jid.endswith(("@g.us", "@lid")):
        target_jid = phone_to_jid(target_jid.split("@")[0])
    if not body or (not norm_phone and not target_jid):
        return {"ok": False, "error": "Numéro de téléphone et message requis."}
    return bridge_post("/send", {"phone": norm_phone or phone, "jid": target_jid, "text": body}, timeout=timeout, workspace_id=workspace_id)


def find_contact_id_by_phone(conn, phone: str, workspace_id: Optional[int] = None) -> Optional[int]:
    digits = normalize_digits(phone)
    if len(digits) < 6:
        return None
    tail8 = digits[-8:]
    sql = "SELECT id, phone FROM contacts WHERE phone != '' AND REPLACE(REPLACE(REPLACE(phone, ' ', ''), '-', ''), '.', '') LIKE ?"
    params: List[Any] = [f"%{tail8[-6:]}%"]
    if workspace_id is not None:
        sql += " AND COALESCE(workspace_id, 1) = ?"
        params.append(int(workspace_id))
    rows = conn.execute(sql, tuple(params)).fetchall()
    for r in rows:
        rd = normalize_digits(r["phone"])
        if not rd:
            continue
        if rd == digits or (len(rd) >= 8 and len(digits) >= 8 and rd[-8:] == tail8):
            return int(r["id"])
    return None


def _is_real_wa_phone(jid: str, phone: str) -> bool:
    if not jid or jid.endswith("@lid") or jid.endswith("@g.us") or jid.endswith("@newsletter"):
        return False
    d = normalize_digits(phone)
    # Real international phone numbers are 7–13 digits; WhatsApp privacy LIDs are 14–15 digits
    return 7 <= len(d) <= 13


_AUTOPILOT_COOLDOWN: Dict[str, float] = {}
DEFAULT_ESCALATION_KEYWORDS = "payer,paiement,remise,réduction,directeur,plainte,problème,urgence,appeler,remboursement"


def get_autopilot_config(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    k_en = "wa_autopilot_enabled" if ws_id == 1 else f"wa_autopilot_enabled_ws_{ws_id}"
    k_kw = "wa_autopilot_escalation" if ws_id == 1 else f"wa_autopilot_escalation_ws_{ws_id}"
    with db.get_conn() as conn:
        en = conn.execute("SELECT value FROM app_settings WHERE key = ?", (k_en,)).fetchone()
        kw = conn.execute("SELECT value FROM app_settings WHERE key = ?", (k_kw,)).fetchone()
    return {
        "enabled": bool(en and en["value"] == "1"),
        "escalation_keywords": kw["value"] if kw and kw["value"] else DEFAULT_ESCALATION_KEYWORDS,
    }


def save_autopilot_config(enabled: bool, escalation_keywords: str = "", workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    k_en = "wa_autopilot_enabled" if ws_id == 1 else f"wa_autopilot_enabled_ws_{ws_id}"
    k_kw = "wa_autopilot_escalation" if ws_id == 1 else f"wa_autopilot_escalation_ws_{ws_id}"
    kw_clean = (escalation_keywords or DEFAULT_ESCALATION_KEYWORDS).strip()[:400]
    with db.get_conn() as conn:
        for k, v in [(k_en, "1" if enabled else "0"), (k_kw, kw_clean)]:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, v),
            )
    return get_autopilot_config(ws_id)


def _maybe_trigger_autopilot(phone: str, jid: str, cid: Optional[int], push_name: str, body: str) -> None:
    try:
        import future_lab
        future_lab.handle_incoming_wa_message(
            phone=phone,
            jid=jid,
            cid=cid,
            push_name=push_name,
            body=body,
            workspace_id=1,
        )
        return
    except Exception:
        pass
    cfg = get_autopilot_config()
    if not cfg.get("enabled"):
        return
    now_ts = time.time()
    if len(_AUTOPILOT_COOLDOWN) > 200:
        cutoff = now_ts - 3600.0
        for k_old in [k for k, ts_old in _AUTOPILOT_COOLDOWN.items() if ts_old < cutoff]:
            _AUTOPILOT_COOLDOWN.pop(k_old, None)
    last_ts = _AUTOPILOT_COOLDOWN.get(phone, 0.0)
    if now_ts - last_ts < 90.0:
        return

    body_low = (body or "").lower()
    if body_low.strip() in ("stop", "arreter", "arrêter", "desinscrire", "désinscrire"):
        if cid:
            with db.get_conn() as conn:
                conn.execute("UPDATE contacts SET status = 'unsubscribed', updated_at = ? WHERE id = ?", (datetime.now().isoformat(timespec="seconds"), cid))
        return

    esc_words = [w.strip().lower() for w in (cfg.get("escalation_keywords") or "").split(",") if w.strip()]
    if any(w in body_low for w in esc_words):
        if cid:
            now_iso = datetime.now().isoformat(timespec="seconds")
            today_str = datetime.now().strftime("%Y-%m-%d")
            with db.get_conn() as conn:
                conn.execute("UPDATE contacts SET status = 'followup', lead_score = MAX(COALESCE(lead_score, 0), 95), updated_at = ? WHERE id = ?", (now_iso, cid))
                conn.execute(
                    "INSERT INTO contact_tasks (contact_id, title, due_date, done, created_at) VALUES (?, ?, ?, 0, ?)",
                    (cid, f"🚨 Escalade Autopilote WA ({push_name or phone}) : {body[:90]}", today_str, now_iso),
                )
        return

    _AUTOPILOT_COOLDOWN[phone] = now_ts

    def _bg_reply():
        try:
            import ai_assistant
            msgs = list_messages(phone=phone, jid=jid, contact_id=cid)
            ws = db.get_workspace(1)
            base_pub = (ws.get("public_base_url") or "").strip().rstrip("/")
            if base_pub.startswith(("http://", "https://")) and "127.0.0.1" not in base_pub and "localhost" not in base_pub:
                b_url = f"{base_pub}/rdv"
            else:
                b_url = ""
            res = ai_assistant.suggest_reply(
                contact_name=push_name or phone,
                messages=msgs,
                goal="repondre",
                booking_url=b_url,
            )
            reply = (res.get("reply") or "").strip()
            if reply:
                bridge_post("/send", {"phone": phone, "jid": jid, "text": reply}, timeout=15.0)
        except Exception:
            pass

    import threading
    threading.Thread(target=_bg_reply, daemon=True).start()


def process_webhook_event(payload: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    event = payload.get("event") or ""
    now = datetime.now().isoformat(timespec="seconds")
    contacts_saved = 0
    messages_saved = 0

    with db.get_conn() as conn:
        for c in payload.get("contacts") or []:
            jid = (c.get("jid") or "").strip()
            phone = format_plus_phone(c.get("phone") or "")
            if not _is_real_wa_phone(jid, phone):
                continue
            cid = find_contact_id_by_phone(conn, phone, workspace_id=ws_id)
            name = (c.get("name") or "").strip()
            notify = (c.get("notify") or "").strip()
            conn.execute(
                """
                INSERT INTO whatsapp_contacts (workspace_id, jid, phone, name, notify, contact_id, last_synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_id, jid) DO UPDATE SET
                    phone = excluded.phone,
                    name = CASE WHEN excluded.name != '' THEN excluded.name ELSE whatsapp_contacts.name END,
                    notify = CASE WHEN excluded.notify != '' THEN excluded.notify ELSE whatsapp_contacts.notify END,
                    contact_id = COALESCE(excluded.contact_id, whatsapp_contacts.contact_id),
                    last_synced_at = excluded.last_synced_at
                """,
                (ws_id, jid, phone, name, notify, cid, now),
            )
            contacts_saved += 1

        is_realtime = event == "messages"
        for m in payload.get("messages") or []:
            wa_id = str(m.get("id") or "").strip()
            jid = (m.get("jid") or "").strip()
            phone = format_plus_phone(m.get("phone") or "")
            body = (m.get("body") or "").strip()
            if not wa_id or not body or not _is_real_wa_phone(jid, phone):
                continue
            ts = int(m.get("timestamp") or time.time())
            sent_at = datetime.fromtimestamp(ts).isoformat(timespec="seconds")
            from_me = 1 if m.get("fromMe") else 0
            push_name = (m.get("pushName") or "").strip()
            media_url = (m.get("media_url") or "").strip()[:300]
            media_type = (m.get("media_type") or "").strip()[:32]
            cid = find_contact_id_by_phone(conn, phone, workspace_id=ws_id)
            scoped_wa_id = wa_id if ws_id == 1 else f"ws{ws_id}:{wa_id}"

            cur = conn.execute(
                """
                INSERT OR IGNORE INTO whatsapp_messages
                (workspace_id, wa_msg_id, jid, phone, contact_id, from_me, body, push_name, sent_at, created_at, media_url, media_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ws_id, scoped_wa_id, jid, phone, cid, from_me, body, push_name, sent_at, now, media_url, media_type),
            )
            if cur.rowcount > 0:
                messages_saved += 1
                # Ensure whatsapp_contacts entry exists scoped to workspace
                conn.execute(
                    """
                    INSERT INTO whatsapp_contacts (workspace_id, jid, phone, name, notify, contact_id, last_synced_at)
                    VALUES (?, ?, ?, '', ?, ?, ?)
                    ON CONFLICT(workspace_id, jid) DO UPDATE SET
                        notify = CASE WHEN excluded.notify != '' AND whatsapp_contacts.notify = '' THEN excluded.notify ELSE whatsapp_contacts.notify END,
                        contact_id = COALESCE(excluded.contact_id, whatsapp_contacts.contact_id),
                        last_synced_at = excluded.last_synced_at
                    """,
                    (ws_id, jid, phone, "" if from_me else push_name, cid, now),
                )
                # Log real-time messages into CRM timeline for matched contacts
                if is_realtime and cid:
                    prefix = "💬 WhatsApp envoyé : " if from_me else "💬 WhatsApp reçu : "
                    conn.execute(
                        "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'whatsapp', ?, ?)",
                        (cid, f"{prefix}{body[:220]}", now),
                    )
                    if from_me:
                        conn.execute(
                            """
                            UPDATE contacts SET
                                status = CASE WHEN status = 'new' THEN 'contacted' ELSE status END,
                                last_contacted_at = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (now, now, cid),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE contacts SET
                                status = CASE WHEN status IN ('new', 'contacted') THEN 'replied' ELSE status END,
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (now, cid),
                        )
                if is_realtime and not from_me:
                    _maybe_trigger_autopilot(phone=phone, jid=jid, cid=cid, push_name=push_name, body=body)

    return {"ok": True, "contacts_saved": contacts_saved, "messages_saved": messages_saved}


def list_conversations(search: str = "", limit: int = 100, workspace_id: int = 1) -> List[Dict[str, Any]]:
    ws_id = max(1, int(workspace_id or 1))
    q = (search or "").strip().lower()
    with db.get_conn() as conn:
        sql = """
            SELECT
                m.jid,
                m.phone,
                MAX(m.sent_at) AS last_sent_at,
                COUNT(*) AS message_count,
                (SELECT body FROM whatsapp_messages m2 WHERE m2.jid = m.jid AND COALESCE(m2.workspace_id, 1) = ? ORDER BY m2.sent_at DESC, m2.id DESC LIMIT 1) AS last_body,
                (SELECT from_me FROM whatsapp_messages m2 WHERE m2.jid = m.jid AND COALESCE(m2.workspace_id, 1) = ? ORDER BY m2.sent_at DESC, m2.id DESC LIMIT 1) AS last_from_me,
                wc.name AS wa_name,
                wc.notify AS wa_notify,
                COALESCE(wc.contact_id, m.contact_id) AS contact_id,
                c.full_name AS crm_name,
                c.email AS crm_email,
                c.company AS crm_company,
                c.lead_score AS crm_score,
                c.status AS crm_status
            FROM whatsapp_messages m
            LEFT JOIN whatsapp_contacts wc ON wc.jid = m.jid AND COALESCE(wc.workspace_id, 1) = ?
            LEFT JOIN contacts c ON c.id = COALESCE(wc.contact_id, m.contact_id) AND COALESCE(c.workspace_id, 1) = ?
            WHERE COALESCE(m.workspace_id, 1) = ?
        """
        params: List[Any] = [ws_id, ws_id, ws_id, ws_id, ws_id]
        if q:
            like = f"%{q}%"
            sql += """
            AND (
                LOWER(COALESCE(c.full_name, '')) LIKE ?
                OR LOWER(COALESCE(wc.name, '')) LIKE ?
                OR LOWER(COALESCE(wc.notify, '')) LIKE ?
                OR LOWER(m.phone) LIKE ?
                OR LOWER(COALESCE(c.company, '')) LIKE ?
                OR LOWER(m.body) LIKE ?
            )
            """
            params.extend([like, like, like, like, like, like])
        sql += """
            GROUP BY m.jid
            ORDER BY last_sent_at DESC
            LIMIT ?
        """
        params.append(limit)
        rows = conn.execute(sql, tuple(params)).fetchall()

        items = []
        for r in rows:
            d = dict(r)
            d["display_name"] = d["crm_name"] or d["wa_name"] or d["wa_notify"] or d["phone"]
            items.append(d)
        return items


def list_messages(phone: str = "", jid: str = "", contact_id: Optional[int] = None, workspace_id: int = 1) -> List[Dict[str, Any]]:
    ws_id = max(1, int(workspace_id or 1))
    with db.get_conn() as conn:
        if contact_id and not phone and not jid:
            row = conn.execute("SELECT phone FROM contacts WHERE id = ? AND COALESCE(workspace_id, 1) = ?", (contact_id, ws_id)).fetchone()
            if row and row["phone"]:
                phone = row["phone"]
        norm_phone = format_plus_phone(phone)
        target_jid = jid or phone_to_jid(norm_phone)

        clauses = []
        params: List[Any] = [ws_id]
        if target_jid:
            clauses.append("jid = ?")
            params.append(target_jid)
        if norm_phone:
            clauses.append("phone = ?")
            params.append(norm_phone)
        if contact_id:
            clauses.append("contact_id = ?")
            params.append(int(contact_id))
        if not clauses:
            return []

        sql = f"""
            SELECT * FROM (
                SELECT id, wa_msg_id, jid, phone, contact_id, from_me, body, push_name, sent_at,
                       COALESCE(media_url, '') AS media_url, COALESCE(media_type, '') AS media_type
                FROM whatsapp_messages
                WHERE COALESCE(workspace_id, 1) = ? AND ({' OR '.join(clauses)})
                ORDER BY sent_at DESC, id DESC
                LIMIT 300
            ) sub
            ORDER BY sent_at ASC, id ASC
        """
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def import_wa_contacts_to_crm(workspace_id: int = 1, only_with_messages: bool = False) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    now = datetime.now().isoformat(timespec="seconds")
    inserted = 0
    linked = 0
    with db.get_conn() as conn:
        if only_with_messages:
            wa_rows = conn.execute(
                """
                SELECT wc.* FROM whatsapp_contacts wc
                WHERE COALESCE(wc.workspace_id, 1) = ?
                  AND EXISTS (SELECT 1 FROM whatsapp_messages m WHERE m.jid = wc.jid AND COALESCE(m.workspace_id, 1) = ?)
                """,
                (ws_id, ws_id),
            ).fetchall()
        else:
            wa_rows = conn.execute("SELECT * FROM whatsapp_contacts WHERE COALESCE(workspace_id, 1) = ?", (ws_id,)).fetchall()

        for wc in wa_rows:
            phone = wc["phone"]
            digits = normalize_digits(phone)
            if not _is_real_wa_phone(wc["jid"], phone):
                continue
            existing_id = find_contact_id_by_phone(conn, phone, workspace_id=ws_id)
            if existing_id:
                conn.execute("UPDATE whatsapp_contacts SET contact_id = ? WHERE jid = ? AND COALESCE(workspace_id, 1) = ?", (existing_id, wc["jid"], ws_id))
                conn.execute("UPDATE whatsapp_messages SET contact_id = ? WHERE jid = ? AND COALESCE(workspace_id, 1) = ? AND contact_id IS NULL", (existing_id, wc["jid"], ws_id))
                linked += 1
                continue

            full_name = (wc["name"] or wc["notify"] or phone).strip()
            parts = full_name.split(" ", 1)
            first_name = parts[0] if parts else ""
            last_name = parts[1] if len(parts) > 1 else ""
            synth_email = f"wa.{digits}@whatsapp.local"

            row_email = conn.execute("SELECT id FROM contacts WHERE email = ? AND COALESCE(workspace_id, 1) = ?", (synth_email, ws_id)).fetchone()
            if row_email:
                cid = int(row_email["id"])
                conn.execute("UPDATE whatsapp_contacts SET contact_id = ? WHERE jid = ? AND COALESCE(workspace_id, 1) = ?", (cid, wc["jid"], ws_id))
                conn.execute("UPDATE whatsapp_messages SET contact_id = ? WHERE jid = ? AND COALESCE(workspace_id, 1) = ? AND contact_id IS NULL", (cid, wc["jid"], ws_id))
                linked += 1
                continue

            cur = conn.execute(
                """
                INSERT INTO contacts (
                    email, first_name, last_name, full_name, phone,
                    tags, source_type, source_detail, status, email_type, mx_status,
                    lead_score, workspace_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'WhatsApp', 'whatsapp', 'Sync WhatsApp interne', 'new', 'unknown', 'unchecked', 35, ?, ?, ?)
                """,
                (synth_email, first_name, last_name, full_name, phone, ws_id, now, now),
            )
            cid = cur.lastrowid
            conn.execute("UPDATE whatsapp_contacts SET contact_id = ? WHERE jid = ? AND COALESCE(workspace_id, 1) = ?", (cid, wc["jid"], ws_id))
            conn.execute("UPDATE whatsapp_messages SET contact_id = ? WHERE jid = ? AND COALESCE(workspace_id, 1) = ? AND contact_id IS NULL", (cid, wc["jid"], ws_id))
            inserted += 1

    return {"ok": True, "inserted": inserted, "linked": linked}


def list_groups(workspace_id: int = 1) -> Dict[str, Any]:
    res = bridge_get("/groups", timeout=25.0, workspace_id=workspace_id)
    if res.get("error") and not res.get("ok"):
        return {"ok": False, "error": res.get("error"), "items": []}
    return {"ok": True, "items": res.get("items") or []}


def import_group_members_to_crm(
    group_subject: str,
    participants: List[Dict[str, Any]],
    tag: str = "",
    workspace_id: int = 1,
) -> Dict[str, Any]:
    now = datetime.now().isoformat(timespec="seconds")
    ws_id = max(1, int(workspace_id or 1))
    subj = (group_subject or "Groupe WhatsApp").strip()[:100]
    raw_tag = (tag or f"Groupe: {subj}").strip()
    group_tag = re.sub(r"\s*,\s*", " - ", raw_tag).strip()[:80]
    inserted = 0
    linked = 0
    skipped = 0
    total_received = len(participants or [])

    with db.get_conn() as conn:
        for p in participants or []:
            jid = (p.get("jid") or "").strip()
            phone = format_plus_phone(p.get("phone") or "")
            if not _is_real_wa_phone(jid, phone):
                skipped += 1
                continue
            digits = normalize_digits(phone)
            name = (p.get("name") or "").strip()

            # Upsert into whatsapp_contacts scoped to workspace
            conn.execute(
                """
                INSERT INTO whatsapp_contacts (workspace_id, jid, phone, name, notify, last_synced_at)
                VALUES (?, ?, ?, ?, '', ?)
                ON CONFLICT(workspace_id, jid) DO UPDATE SET
                    phone = excluded.phone,
                    name = CASE WHEN excluded.name != '' AND whatsapp_contacts.name = '' THEN excluded.name ELSE whatsapp_contacts.name END,
                    last_synced_at = excluded.last_synced_at
                """,
                (ws_id, jid, phone, name, now),
            )

            existing_id = find_contact_id_by_phone(conn, phone, workspace_id=ws_id)
            if existing_id:
                row = conn.execute("SELECT tags FROM contacts WHERE id = ?", (existing_id,)).fetchone()
                cur_tags = [t.strip() for t in (row["tags"] or "").split(",") if t.strip()] if row else []
                if group_tag and group_tag.lower() not in {t.lower() for t in cur_tags}:
                    cur_tags.append(group_tag)
                    conn.execute("UPDATE contacts SET tags = ?, updated_at = ? WHERE id = ?", (", ".join(cur_tags), now, existing_id))
                conn.execute("UPDATE whatsapp_contacts SET contact_id = ? WHERE jid = ? AND COALESCE(workspace_id, 1) = ?", (existing_id, jid, ws_id))
                linked += 1
                continue

            full_name = name or phone
            parts = full_name.split(" ", 1)
            first_name = parts[0] if parts else ""
            last_name = parts[1] if len(parts) > 1 else ""
            synth_email = f"wa.{digits}@whatsapp.local"

            row_email = conn.execute(
                "SELECT id, tags FROM contacts WHERE LOWER(email) = ? AND COALESCE(workspace_id, 1) = ?",
                (synth_email, ws_id),
            ).fetchone()
            if row_email:
                cid = int(row_email["id"])
                cur_tags = [t.strip() for t in (row_email["tags"] or "").split(",") if t.strip()]
                if group_tag and group_tag.lower() not in {t.lower() for t in cur_tags}:
                    cur_tags.append(group_tag)
                    conn.execute("UPDATE contacts SET tags = ?, updated_at = ? WHERE id = ?", (", ".join(cur_tags), now, cid))
                conn.execute("UPDATE whatsapp_contacts SET contact_id = ? WHERE jid = ? AND COALESCE(workspace_id, 1) = ?", (cid, jid, ws_id))
                linked += 1
                continue

            cur = conn.execute(
                """
                INSERT INTO contacts (
                    email, first_name, last_name, full_name, phone,
                    tags, source_type, source_detail, status, email_type, mx_status,
                    lead_score, workspace_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'whatsapp_group', ?, 'new', 'unknown', 'unchecked', 40, ?, ?, ?)
                """,
                (synth_email, first_name, last_name, full_name, phone, group_tag, f"Groupe WA: {subj}", ws_id, now, now),
            )
            cid = cur.lastrowid
            conn.execute("UPDATE whatsapp_contacts SET contact_id = ? WHERE jid = ? AND COALESCE(workspace_id, 1) = ?", (cid, jid, ws_id))
            inserted += 1

    return {"ok": True, "inserted": inserted, "linked": linked, "skipped": skipped, "total_received": total_received, "tag": group_tag}
