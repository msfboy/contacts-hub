import base64
import json
import os
import random
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import db
import wa_client

_stop_flags: Dict[int, threading.Event] = {}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def render_wa_template(tpl: str, contact: Dict[str, Any], extra: Optional[Dict[str, str]] = None) -> str:
    full_name = (contact.get("full_name") or "").strip()
    first_name = (contact.get("first_name") or (full_name.split(" ")[0] if full_name else "")).strip()
    last_name = (contact.get("last_name") or (full_name.split(" ", 1)[1] if " " in full_name else "")).strip()
    out = (tpl or "")
    replacements = {
        "{prenom}": first_name,
        "{prénom}": first_name,
        "{nom}": last_name,
        "{nom_complet}": full_name,
        "{entreprise}": contact.get("company") or "votre entreprise",
    }
    if extra:
        for k, v in extra.items():
            replacements[f"{{{k}}}"] = str(v or "")
    for k, v in replacements.items():
        out = out.replace(k, v).replace(k.upper(), v)
    return out.strip()


def _wb_key(workspace_id: int, key: str) -> str:
    ws_id = max(1, int(workspace_id or 1))
    return key if ws_id == 1 else f"ws_{ws_id}:{key}"


def get_auto_welcome_config(workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    with db.get_conn() as conn:
        en = conn.execute("SELECT value FROM app_settings WHERE key = ?", (_wb_key(ws_id, "wa_auto_welcome_enabled"),)).fetchone()
        tpl = conn.execute("SELECT value FROM app_settings WHERE key = ?", (_wb_key(ws_id, "wa_auto_welcome_tpl"),)).fetchone()
    if ws_id == 1:
        default_tpl = (
            "Bonjour {prenom} 👋\n"
            "Merci pour votre inscription / demande auprès de MSF'S English Learning Academy ({source}).\n"
            "Un conseiller vient de recevoir votre dossier et vous répond ici très rapidement !"
        )
    else:
        biz = (db.get_workspace(ws_id).get("name") or "notre équipe").strip()
        default_tpl = (
            f"Bonjour {{prenom}} 👋\n"
            f"Merci pour votre demande auprès de {biz} ({{source}}).\n"
            f"Un conseiller vient de recevoir votre message et vous répond très rapidement !"
        )
    return {
        "enabled": (en["value"] == "1") if en else True,
        "template": tpl["value"] if tpl and tpl["value"].strip() else default_tpl,
    }


def save_auto_welcome_config(enabled: bool, template: str, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (_wb_key(ws_id, "wa_auto_welcome_enabled"), "1" if enabled else "0"),
        )
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (_wb_key(ws_id, "wa_auto_welcome_tpl"), template.strip()),
        )
    return get_auto_welcome_config(workspace_id=ws_id)


def trigger_auto_welcome_wa(
    contact_id: Optional[int],
    phone: str,
    full_name: str = "",
    source_label: str = "ContactsHub",
    extra_vars: Optional[Dict[str, str]] = None,
    workspace_id: int = 1,
) -> None:
    ws_id = max(1, int(workspace_id or 1))
    cfg = get_auto_welcome_config(workspace_id=ws_id)
    if not cfg.get("enabled"):
        return
    norm_phone = wa_client.format_plus_phone(phone)
    if not norm_phone:
        return

    extra = {"source": source_label}
    if extra_vars:
        extra.update(extra_vars)
    msg = render_wa_template(cfg["template"], {"full_name": full_name}, extra=extra)
    if not msg:
        return

    def _bg():
        try:
            if not wa_client.is_bridge_alive(ws_id):
                return
            st = wa_client.bridge_get("/status", timeout=2.0, workspace_id=ws_id)
            if st.get("state") != "connected":
                return
            wa_client.bridge_post("/send", {"phone": norm_phone, "text": msg}, timeout=12.0, workspace_id=ws_id)
        except Exception:
            pass

    threading.Thread(target=_bg, daemon=True).start()


def _parse_manual_phones(raw_manual: Any) -> List[Dict[str, Any]]:
    if not raw_manual:
        return []
    if isinstance(raw_manual, list):
        lines = [str(x).strip() for x in raw_manual if str(x).strip()]
    else:
        lines = [ln.strip() for ln in str(raw_manual).replace(",", "\n").splitlines() if ln.strip()]
    out: List[Dict[str, Any]] = []
    for ln in lines[:200]:
        name_part = ""
        phone_part = ln
        for sep in (";", "|", "\t"):
            if sep in ln:
                left, right = ln.split(sep, 1)
                name_part = left.strip()
                phone_part = right.strip()
                break
        fmt = wa_client.format_plus_phone(phone_part)
        digits = wa_client.normalize_digits(fmt)
        if len(digits) < 6:
            continue
        display = name_part or fmt
        first = display.split(" ")[0] if name_part else ""
        out.append({
            "id": None,
            "full_name": display,
            "first_name": first,
            "last_name": "",
            "email": "",
            "phone": fmt,
            "company": "",
            "status": "manual",
            "lead_score": 0,
            "tags": "Manuel",
        })
    return out


def list_wa_tags(workspace_id: int = 1) -> List[Dict[str, Any]]:
    """Return every tag with exact deduplicated WhatsApp-reachable count & group flag."""
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT tags, phone, source_type
            FROM contacts
            WHERE COALESCE(workspace_id, 1) = ? AND phone != '' AND status != 'unsubscribed' AND tags != ''
            """,
            (ws_id,),
        ).fetchall()

    tag_info: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        digits = wa_client.normalize_digits(r["phone"])
        if len(digits) < 6:
            continue
        is_grp_src = (r["source_type"] or "") == "whatsapp_group"
        for raw_t in (r["tags"] or "").split(","):
            t = raw_t.strip()
            if not t:
                continue
            k = t.lower()
            if k not in tag_info:
                tag_info[k] = {
                    "tag": t,
                    "phones": set(),
                    "is_group": t.lower().startswith("groupe:") or is_grp_src,
                }
            elif is_grp_src:
                tag_info[k]["is_group"] = True
            tag_info[k]["phones"].add(digits)

    out = [
        {"tag": v["tag"], "wa_count": len(v["phones"]), "is_group": bool(v["is_group"])}
        for v in tag_info.values()
        if len(v["phones"]) > 0
    ]
    out.sort(key=lambda x: (not x["is_group"], -x["wa_count"], x["tag"].lower()))
    return out


def query_audience_detailed(filters: Dict[str, Any]) -> Dict[str, Any]:
    filters = filters or {}
    has_explicit_ids = isinstance(filters.get("selected_contact_ids"), list)
    selected_ids = [int(x) for x in (filters.get("selected_contact_ids") or []) if str(x).strip().isdigit()]
    excluded_ids = {int(x) for x in (filters.get("excluded_contact_ids") or []) if str(x).strip().isdigit()}
    limit = max(1, min(int(filters.get("limit") or 500), 2000))

    rows: List[Dict[str, Any]] = []
    if has_explicit_ids:
        if selected_ids:
            clauses = [f"id IN ({','.join('?' for _ in selected_ids)})", "phone != ''", "status != 'unsubscribed'"]
            params: List[Any] = list(selected_ids)
            if filters.get("workspace_id"):
                clauses.append("COALESCE(workspace_id, 1) = ?")
                params.append(int(filters["workspace_id"]))
            sql = f"""
                SELECT id, full_name, first_name, last_name, email, phone, company, status, source_type, lead_score, tags
                FROM contacts
                WHERE {' AND '.join(clauses)}
                ORDER BY lead_score DESC, id DESC
                LIMIT 5000
            """
            with db.get_conn() as conn:
                rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    else:
        clauses = ["phone != ''", "status != 'unsubscribed'"]
        params = []
        if filters.get("workspace_id"):
            clauses.append("COALESCE(workspace_id, 1) = ?")
            params.append(int(filters["workspace_id"]))
        if filters.get("status"):
            clauses.append("status = ?")
            params.append(filters["status"])

        raw_tags = filters.get("tags")
        tag_list: List[str] = []
        if isinstance(raw_tags, list):
            tag_list = [str(x).strip() for x in raw_tags if str(x).strip()]
        single_tag = (filters.get("tag") or "").strip()
        if single_tag and not tag_list:
            tag_list = [single_tag]

        if tag_list:
            tag_or = []
            for tg in tag_list:
                tl = tg.lower()
                tag_or.append("LOWER(tags) LIKE ?")
                params.append(f"%{tl}%")
            clauses.append(f"({' OR '.join(tag_or)})")

        src = (filters.get("source_type") or "").strip()
        if src == "whatsapp":
            clauses.append("source_type IN ('whatsapp', 'whatsapp_group')")
        elif src:
            clauses.append("source_type = ?")
            params.append(src)

        if filters.get("country"):
            clauses.append("LOWER(country) LIKE ?")
            params.append(f"%{filters['country'].strip().lower()}%")
        if filters.get("search"):
            q_like = f"%{filters['search'].strip().lower()}%"
            clauses.append(
                "(LOWER(full_name) LIKE ? OR LOWER(phone) LIKE ? OR LOWER(email) LIKE ? OR LOWER(company) LIKE ? OR LOWER(tags) LIKE ?)"
            )
            params.extend([q_like, q_like, q_like, q_like, q_like])
        if filters.get("min_score"):
            clauses.append("lead_score >= ?")
            params.append(int(filters["min_score"]))

        sql = f"""
            SELECT id, full_name, first_name, last_name, email, phone, company, status, source_type, lead_score, tags
            FROM contacts
            WHERE {' AND '.join(clauses)}
            ORDER BY lead_score DESC, id DESC
            LIMIT 5000
        """
        with db.get_conn() as conn:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    # Deduplicate by normalized phone digits BEFORE applying limit so groups never shrink prematurely
    seen = set()
    unique: List[Dict[str, Any]] = []
    for r in rows:
        if r.get("id") and int(r["id"]) in excluded_ids:
            continue
        d = wa_client.normalize_digits(r["phone"])
        if len(d) < 6 or d in seen:
            continue
        seen.add(d)
        unique.append(r)

    for mr in _parse_manual_phones(filters.get("manual_phones")):
        d = wa_client.normalize_digits(mr["phone"])
        if len(d) < 6 or d in seen:
            continue
        seen.add(d)
        unique.append(mr)

    total_matching = len(unique)
    items = unique[:limit]
    return {
        "items": items,
        "count": len(items),
        "total_matching": total_matching,
        "truncated": total_matching > len(items),
        "limit": limit,
    }


def query_audience(filters: Dict[str, Any]) -> List[Dict[str, Any]]:
    return query_audience_detailed(filters)["items"]


def _resolve_broadcast_media(media_url: str) -> Optional[Dict[str, str]]:
    """Resolve an official flyer path under static/flyers safely for WhatsApp media broadcasts."""
    raw = (media_url or "").strip().split("?", 1)[0]
    if not raw.startswith("/static/flyers/"):
        return None
    fname = os.path.basename(raw)
    if not fname:
        return None
    ext = os.path.splitext(fname)[1].lower()
    mime_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }
    mime = mime_map.get(ext)
    if not mime:
        return None
    flyers_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "static", "flyers"))
    full_path = os.path.abspath(os.path.join(flyers_dir, fname))
    if os.path.commonpath([flyers_dir, full_path]) != flyers_dir or not os.path.isfile(full_path):
        return None
    try:
        with open(full_path, "rb") as f:
            data = f.read()
        if not data:
            return None
        return {
            "filename": fname,
            "mimetype": mime,
            "base64": base64.b64encode(data).decode("ascii"),
        }
    except Exception:
        return None


def recover_interrupted_broadcasts() -> int:
    """Mark orphaned 'running' broadcasts (after server restart) as 'interrupted' so they can be resumed."""
    with db.get_conn() as conn:
        rows = conn.execute("SELECT id FROM wa_broadcasts WHERE status = 'running'").fetchall()
        recovered = 0
        for r in rows:
            bid = int(r["id"])
            if bid not in _stop_flags:
                conn.execute("UPDATE wa_broadcasts SET status = 'interrupted' WHERE id = ?", (bid,))
                recovered += 1
        return recovered


def create_and_start_broadcast(
    name: str,
    message_tpl: str,
    filters: Dict[str, Any],
    delay_min: int = 18,
    delay_max: int = 40,
    media_url: str = "",
    workspace_id: int = 1,
) -> Dict[str, Any]:
    ws_id = int(workspace_id or filters.get("workspace_id") or 1)
    st = wa_client.bridge_get("/status", timeout=3.0, workspace_id=ws_id)
    if st.get("state") != "connected":
        return {"ok": False, "error": "WhatsApp n'est pas connecté. Scannez d'abord le QR Code dans l'onglet WhatsApp Interne."}

    filters = dict(filters or {})
    filters["workspace_id"] = ws_id
    media_url = (media_url or filters.get("media_url") or "").strip()
    if media_url:
        filters["media_url"] = media_url

    audience = query_audience(filters)
    if not audience:
        return {"ok": False, "error": "Aucun contact sélectionné ou joignable sur WhatsApp pour cette cible."}

    d_min = max(8, min(int(delay_min or 18), 180))
    d_max = max(d_min, min(int(delay_max or 40), 300))
    now = _now()

    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO wa_broadcasts (name, message_tpl, filter_json, delay_min_sec, delay_max_sec, status, total_count, workspace_id, created_at)
            VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?)
            """,
            (name.strip() or f"Campagne WA {now[:10]}", message_tpl.strip(), json.dumps(filters), d_min, d_max, len(audience), ws_id, now),
        )
        bid = cur.lastrowid
        for c in audience:
            rcur = conn.execute(
                """
                INSERT INTO wa_broadcast_recipients (broadcast_id, contact_id, phone, full_name, status)
                VALUES (?, ?, ?, ?, 'pending')
                """,
                (bid, c["id"], wa_client.format_plus_phone(c["phone"]), c.get("full_name") or c.get("email") or c["phone"]),
            )
            c["_rec_id"] = rcur.lastrowid

    stop_ev = threading.Event()
    _stop_flags[bid] = stop_ev
    threading.Thread(
        target=_run_broadcast_worker,
        args=(bid, message_tpl, audience, d_min, d_max, stop_ev, media_url, 0, 0, ws_id),
        daemon=True,
    ).start()
    return {"ok": True, "broadcast_id": bid, "total_count": len(audience)}


def _run_broadcast_worker(
    bid: int,
    message_tpl: str,
    audience: List[Dict[str, Any]],
    d_min: int,
    d_max: int,
    stop_ev: threading.Event,
    media_url: str = "",
    initial_sent: int = 0,
    initial_failed: int = 0,
    workspace_id: int = 1,
) -> None:
    sent = int(initial_sent or 0)
    failed = int(initial_failed or 0)
    media_payload = _resolve_broadcast_media(media_url)
    for idx, c in enumerate(audience):
        if stop_ev.is_set():
            with db.get_conn() as conn:
                conn.execute("UPDATE wa_broadcasts SET status = 'stopped', completed_at = ? WHERE id = ?", (_now(), bid))
            return

        phone = wa_client.format_plus_phone(c["phone"])
        text = render_wa_template(message_tpl, c)
        if media_payload:
            res = wa_client.bridge_post(
                "/send-media",
                {
                    "phone": phone,
                    "caption": text,
                    "filename": media_payload["filename"],
                    "mimetype": media_payload["mimetype"],
                    "base64": media_payload["base64"],
                },
                timeout=30.0,
                workspace_id=workspace_id,
            )
        else:
            res = wa_client.bridge_post("/send", {"phone": phone, "text": text}, timeout=15.0, workspace_id=workspace_id)
        now = _now()
        rec_id = c.get("_rec_id")
        with db.get_conn() as conn:
            if res.get("ok"):
                sent += 1
                if rec_id:
                    conn.execute(
                        "UPDATE wa_broadcast_recipients SET status = 'sent', sent_at = ? WHERE id = ?",
                        (now, rec_id),
                    )
                else:
                    conn.execute(
                        "UPDATE wa_broadcast_recipients SET status = 'sent', sent_at = ? WHERE broadcast_id = ? AND phone = ?",
                        (now, bid, phone),
                    )
            else:
                failed += 1
                err_txt = str(res.get("error") or "Échec")[:200]
                if rec_id:
                    conn.execute(
                        "UPDATE wa_broadcast_recipients SET status = 'failed', error = ?, sent_at = ? WHERE id = ?",
                        (err_txt, now, rec_id),
                    )
                else:
                    conn.execute(
                        "UPDATE wa_broadcast_recipients SET status = 'failed', error = ?, sent_at = ? WHERE broadcast_id = ? AND phone = ?",
                        (err_txt, now, bid, phone),
                    )
            conn.execute(
                "UPDATE wa_broadcasts SET sent_count = ?, failed_count = ? WHERE id = ?",
                (sent, failed, bid),
            )

        if idx < len(audience) - 1:
            wait_s = random.uniform(d_min, d_max)
            if stop_ev.wait(wait_s):
                with db.get_conn() as conn:
                    conn.execute("UPDATE wa_broadcasts SET status = 'stopped', completed_at = ? WHERE id = ?", (_now(), bid))
                return

    with db.get_conn() as conn:
        conn.execute("UPDATE wa_broadcasts SET status = 'completed', completed_at = ? WHERE id = ?", (_now(), bid))
    _stop_flags.pop(bid, None)


def resume_broadcast(bid: int, workspace_id: Optional[int] = None) -> Dict[str, Any]:
    """Resume a stopped or interrupted broadcast for remaining 'pending' recipients."""
    with db.get_conn() as conn:
        _b_chk = conn.execute("SELECT workspace_id FROM wa_broadcasts WHERE id = ?", (int(bid),)).fetchone()
    if not _b_chk:
        return {"ok": False, "error": "Diffusion introuvable."}
    b_ws = max(1, int(_b_chk["workspace_id"] or 1))
    if workspace_id is not None and b_ws != max(1, int(workspace_id)):
        return {"ok": False, "error": "Diffusion introuvable."}
    st = wa_client.bridge_get("/status", timeout=3.0, workspace_id=b_ws)
    if st.get("state") != "connected":
        return {"ok": False, "error": "WhatsApp n'est pas connecté. Scannez d'abord le QR Code."}

    with db.get_conn() as conn:
        b = conn.execute("SELECT * FROM wa_broadcasts WHERE id = ?", (int(bid),)).fetchone()
        if not b:
            return {"ok": False, "error": "Campagne introuvable."}
        if workspace_id is not None and int(b["workspace_id"] or 1) != int(workspace_id):
            return {"ok": False, "error": "Campagne introuvable."}
        if b["status"] not in ("stopped", "interrupted"):
            return {"ok": False, "error": "Seule une campagne arrêtée ou interrompue peut être reprise."}

        rows = conn.execute(
            """
            SELECT r.id AS _rec_id, r.contact_id, r.phone, r.full_name,
                   COALESCE(c.first_name, '') AS first_name,
                   COALESCE(c.last_name, '') AS last_name,
                   COALESCE(c.company, '') AS company
            FROM wa_broadcast_recipients r
            LEFT JOIN contacts c ON c.id = r.contact_id
            WHERE r.broadcast_id = ? AND r.status = 'pending'
            ORDER BY r.id ASC
            """,
            (int(bid),),
        ).fetchall()
        pending_aud = [dict(r) for r in rows]
        if not pending_aud:
            conn.execute("UPDATE wa_broadcasts SET status = 'completed', completed_at = ? WHERE id = ?", (_now(), int(bid)))
            return {"ok": False, "error": "Tous les destinataires ont déjà été traités."}
        conn.execute("UPDATE wa_broadcasts SET status = 'running', completed_at = '' WHERE id = ?", (int(bid),))

    try:
        filt = json.loads(b["filter_json"] or "{}")
    except Exception:
        filt = {}
    media_url = (filt.get("media_url") or "").strip()

    stop_ev = threading.Event()
    _stop_flags[int(bid)] = stop_ev
    threading.Thread(
        target=_run_broadcast_worker,
        args=(
            int(bid),
            b["message_tpl"],
            pending_aud,
            int(b["delay_min_sec"] or 18),
            int(b["delay_max_sec"] or 40),
            stop_ev,
            media_url,
            int(b["sent_count"] or 0),
            int(b["failed_count"] or 0),
        ),
        daemon=True,
    ).start()
    return {"ok": True, "broadcast_id": int(bid), "remaining_count": len(pending_aud)}


def stop_broadcast(bid: int, workspace_id: Optional[int] = None) -> Dict[str, Any]:
    with db.get_conn() as conn:
        if workspace_id is not None:
            ok = conn.execute(
                "SELECT 1 FROM wa_broadcasts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(bid), max(1, int(workspace_id))),
            ).fetchone()
            if not ok:
                return {"ok": False, "error": "Diffusion introuvable."}
        ev = _stop_flags.get(bid)
        if ev:
            ev.set()
        conn.execute("UPDATE wa_broadcasts SET status = 'stopped', completed_at = ? WHERE id = ? AND status = 'running'", (_now(), bid))
    return {"ok": True}


def list_broadcasts(workspace_id: Optional[int] = None) -> List[Dict[str, Any]]:
    recover_interrupted_broadcasts()
    with db.get_conn() as conn:
        if workspace_id is not None:
            rows = conn.execute(
                "SELECT * FROM wa_broadcasts WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC LIMIT 30",
                (int(workspace_id),),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM wa_broadcasts ORDER BY id DESC LIMIT 30").fetchall()
        return [dict(r) for r in rows]


def list_broadcast_recipients(bid: int, workspace_id: Optional[int] = None) -> List[Dict[str, Any]]:
    with db.get_conn() as conn:
        if workspace_id is not None:
            ok = conn.execute(
                "SELECT 1 FROM wa_broadcasts WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
                (int(bid), max(1, int(workspace_id))),
            ).fetchone()
            if not ok:
                return []
        rows = conn.execute(
            "SELECT id, broadcast_id, contact_id, phone, full_name, status, error, sent_at "
            "FROM wa_broadcast_recipients WHERE broadcast_id = ? ORDER BY id ASC",
            (int(bid),),
        ).fetchall()
        return [dict(r) for r in rows]
