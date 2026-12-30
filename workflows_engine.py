"""No-code 'If -> Then' Workflow Automation Engine for ContactsHub."""

import json
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List

import db
import wa_client

VALID_TRIGGERS = (
    "form_submitted",
    "payment_received",
    "booking_created",
    "contact_hot",
    "contact_created",
    "wa_replied",
    "event_registered",
    "relationship_cooling",
)
VALID_ACTIONS = (
    "add_tag",
    "create_task",
    "update_status",
    "send_whatsapp",
    "assign_rep",
    "log_activity",
)


def init_default_rules() -> None:
    with db.get_conn() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM automation_rules").fetchone()[0]
        if cnt > 0:
            return
        now = datetime.now().isoformat(timespec="seconds")
        defaults = [
            (
                "🔥 Lead Chaud → Tâche d'appel prioritaire",
                1,
                "contact_hot",
                json.dumps({"min_score": 80}),
                "create_task",
                json.dumps({"title": "📞 Appeler ce prospect chaud ({nom})", "due_days": 0}),
                now,
            ),
            (
                "💰 Paiement reçu → Tag Client VIP",
                1,
                "payment_received",
                json.dumps({}),
                "add_tag",
                json.dumps({"tag": "Client VIP"}),
                now,
            ),
            (
                "🎓 Nouvelle inscription → Tâche vérification dossier",
                1,
                "form_submitted",
                json.dumps({}),
                "create_task",
                json.dumps({"title": "✅ Vérifier inscription & paiement de {nom}", "due_days": 1}),
                now,
            ),
        ]
        conn.executemany(
            """
            INSERT INTO automation_rules (name, enabled, trigger_event, condition_json, action_type, action_config_json, runs_count, last_run_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, '', ?)
            """,
            defaults,
        )


def list_rules(workspace_id: int = 1) -> List[Dict[str, Any]]:
    ws_id = max(1, int(workspace_id or 1))
    if ws_id == 1:
        init_default_rules()
    with db.get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM automation_rules WHERE COALESCE(workspace_id, 1) = ? ORDER BY id DESC",
                (ws_id,),
            ).fetchall()
        ]
    for r in rows:
        try:
            r["condition"] = json.loads(r.get("condition_json") or "{}")
        except Exception:
            r["condition"] = {}
        try:
            r["action_config"] = json.loads(r.get("action_config_json") or "{}")
        except Exception:
            r["action_config"] = {}
    return rows


def create_rule(data: Dict[str, Any], workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    name = (data.get("name") or "").strip()[:120]
    trigger = (data.get("trigger_event") or "").strip()
    action = (data.get("action_type") or "").strip()
    if not name or trigger not in VALID_TRIGGERS or action not in VALID_ACTIONS:
        return {"ok": False, "error": "Nom, déclencheur et action valides requis."}
    cond = data.get("condition") or {}
    act_cfg = data.get("action_config") or {}
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO automation_rules (workspace_id, name, enabled, trigger_event, condition_json, action_type, action_config_json, runs_count, last_run_at, created_at)
            VALUES (?, ?, 1, ?, ?, ?, ?, 0, '', ?)
            """,
            (ws_id, name, trigger, json.dumps(cond, ensure_ascii=False), action, json.dumps(act_cfg, ensure_ascii=False), now),
        )
        rid = cur.lastrowid
    return {"ok": True, "id": rid}


def toggle_rule(rid: int, enabled: bool, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE automation_rules SET enabled = ? WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (1 if enabled else 0, rid, ws_id),
        )
    return {"ok": True}


def delete_rule(rid: int, workspace_id: int = 1) -> Dict[str, Any]:
    ws_id = max(1, int(workspace_id or 1))
    with db.get_conn() as conn:
        conn.execute(
            "DELETE FROM automation_rules WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (rid, ws_id),
        )
    return {"ok": True}


def _render(tpl: str, ctx: Dict[str, Any]) -> str:
    out = str(tpl or "")
    for k, v in {
        "{nom}": ctx.get("full_name") or ctx.get("email") or "Client",
        "{prenom}": (ctx.get("full_name") or "Client").split(" ")[0],
        "{email}": ctx.get("email") or "",
        "{phone}": ctx.get("phone") or "",
        "{formation}": ctx.get("course_name") or ctx.get("source") or "",
    }.items():
        out = out.replace(k, str(v))
    return out


def _matches_condition(cond: Dict[str, Any], context: Dict[str, Any]) -> bool:
    min_score = int(cond.get("min_score") or 0)
    if min_score > 0 and int(context.get("lead_score") or 0) < min_score:
        return False
    tag_contains = (cond.get("tag_contains") or "").strip().lower()
    if tag_contains and tag_contains not in str(context.get("tags") or "").lower():
        return False
    st_flt = (cond.get("status_filter") or "").strip().lower()
    if st_flt and str(context.get("status") or "").lower() != st_flt:
        return False
    return True


def _execute_rule_action(rule: Dict[str, Any], act_cfg: Dict[str, Any], context: Dict[str, Any], now: datetime, now_iso: str) -> bool:
    action = rule["action_type"]
    cid = context.get("contact_id")
    did_run = False

    if action == "add_tag" and cid and act_cfg.get("tag"):
        with db.get_conn() as conn:
            row = conn.execute("SELECT tags FROM contacts WHERE id = ?", (cid,)).fetchone()
            if row:
                merged = db.merge_tags(row["tags"] or "", str(act_cfg["tag"]))
                conn.execute("UPDATE contacts SET tags = ?, updated_at = ? WHERE id = ?", (merged, now_iso, cid))
                did_run = True

    elif action == "update_status" and cid and act_cfg.get("status") in db.VALID_STATUSES:
        with db.get_conn() as conn:
            conn.execute("UPDATE contacts SET status = ?, updated_at = ? WHERE id = ?", (act_cfg["status"], now_iso, cid))
            did_run = True

    elif action == "assign_rep" and cid and (act_cfg.get("rep") or act_cfg.get("assigned_to")):
        rep = str(act_cfg.get("rep") or act_cfg.get("assigned_to")).strip()[:60]
        if rep:
            with db.get_conn() as conn:
                conn.execute("UPDATE contacts SET assigned_to = ?, updated_at = ? WHERE id = ?", (rep, now_iso, cid))
                conn.execute(
                    "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                    (cid, f"⚡ Workflow '{rule['name']}' : assigné à {rep}", now_iso),
                )
                did_run = True

    elif action == "log_activity" and cid:
        note_txt = _render(act_cfg.get("note") or act_cfg.get("message") or f"Action auto ({rule['name']})", context)
        with db.get_conn() as conn:
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                (cid, note_txt[:300], now_iso),
            )
            did_run = True

    elif action == "create_task" and cid:
        title = _render(act_cfg.get("title") or f"Action auto ({rule['name']})", context)
        due_days = int(act_cfg.get("due_days") or 0)
        due_str = (now + timedelta(days=due_days)).strftime("%Y-%m-%d")
        with db.get_conn() as conn:
            conn.execute(
                "INSERT INTO contact_tasks (contact_id, title, due_date, done, created_at) VALUES (?, ?, ?, 0, ?)",
                (cid, title[:200], due_str, now_iso),
            )
            did_run = True

    elif action == "send_whatsapp" and context.get("phone") and act_cfg.get("message"):
        msg = _render(act_cfg["message"], context)
        phone = str(context["phone"])

        wf_ws = max(1, int(rule.get("workspace_id") or context.get("workspace_id") or 1))
        def _bg_send(p=phone, text=msg, wid=wf_ws):
            try:
                if wa_client.is_bridge_alive(wid):
                    wa_client.bridge_post("/send", {"phone": p, "text": text}, timeout=12.0, workspace_id=wid)
            except Exception:
                pass

        threading.Thread(target=_bg_send, daemon=True).start()
        did_run = True

    return did_run


def fire_event(trigger_event: str, context: Dict[str, Any]) -> int:
    """Evaluate and execute all enabled automation rules matching trigger_event."""
    if trigger_event not in VALID_TRIGGERS:
        return 0
    try:
        init_default_rules()
    except Exception:
        return 0

    now = datetime.now()
    now_iso = now.isoformat(timespec="seconds")
    executed = 0

    with db.get_conn() as conn:
        rules = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM automation_rules WHERE enabled = 1 AND trigger_event = ?",
                (trigger_event,),
            ).fetchall()
        ]

    for r in rules:
        try:
            cond = json.loads(r.get("condition_json") or "{}")
            act_cfg = json.loads(r.get("action_config_json") or "{}")
        except Exception:
            continue

        if not _matches_condition(cond, context):
            continue

        if _execute_rule_action(r, act_cfg, context, now, now_iso):
            executed += 1
            with db.get_conn() as conn:
                conn.execute(
                    "UPDATE automation_rules SET runs_count = runs_count + 1, last_run_at = ? WHERE id = ?",
                    (now_iso, r["id"]),
                )

    return executed


def run_rule_now(rid: int, workspace_id: int = 1, dry_run: bool = False) -> Dict[str, Any]:
    """Manually test (dry-run) or execute an automation rule on matching workspace contacts."""
    ws_id = int(workspace_id or 1)
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM automation_rules WHERE id = ?", (int(rid),)).fetchone()
    if not row:
        return {"ok": False, "error": "Règle introuvable."}
    rule = dict(row)
    try:
        cond = json.loads(rule.get("condition_json") or "{}")
        act_cfg = json.loads(rule.get("action_config_json") or "{}")
    except Exception:
        cond, act_cfg = {}, {}

    trig = rule.get("trigger_event") or ""
    candidates: List[Dict[str, Any]] = []
    if trig == "relationship_cooling":
        import attio_hub
        candidates = attio_hub.list_cooling_contacts(workspace_id=ws_id, limit=25)
    else:
        min_score = int(cond.get("min_score") or (70 if trig == "contact_hot" else 0))
        with db.get_conn() as conn:
            candidates = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM contacts
                    WHERE COALESCE(workspace_id, 1) = ? AND status != 'unsubscribed' AND lead_score >= ?
                    ORDER BY lead_score DESC, updated_at DESC LIMIT 40
                    """,
                    (ws_id, min_score),
                ).fetchall()
            ]

    matched = [
        c for c in candidates
        if _matches_condition(cond, {
            "contact_id": c["id"],
            "lead_score": c.get("lead_score", 0),
            "tags": c.get("tags", ""),
            "status": c.get("status", "new"),
        })
    ][:25]

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "matched_count": len(matched),
            "sample": [
                {"id": c["id"], "full_name": c.get("full_name") or c.get("email") or c.get("phone"), "lead_score": c.get("lead_score", 0)}
                for c in matched[:5]
            ],
        }

    now = datetime.now()
    now_iso = now.isoformat(timespec="seconds")
    ran = 0
    for c in matched:
        ctx = {
            "contact_id": c["id"],
            "full_name": c.get("full_name") or "",
            "email": c.get("email") or "",
            "phone": c.get("phone") or "",
            "lead_score": c.get("lead_score") or 0,
            "tags": c.get("tags") or "",
            "status": c.get("status") or "new",
        }
        if _execute_rule_action(rule, act_cfg, ctx, now, now_iso):
            ran += 1

    if ran > 0:
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE automation_rules SET runs_count = runs_count + ?, last_run_at = ? WHERE id = ?",
                (ran, now_iso, int(rid)),
            )
    return {"ok": True, "dry_run": False, "matched_count": len(matched), "executed_count": ran}
