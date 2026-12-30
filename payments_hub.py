import hashlib
import hmac
import json
import secrets
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

import db
import wa_client


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _fmt_money(amount: float, currency: str = "FCFA") -> str:
    return f"{int(round(float(amount or 0))):,}".replace(",", " ") + f" {currency}"


def create_payment(data: Dict[str, Any]) -> Dict[str, Any]:
    student_name = (data.get("student_name") or "").strip()
    course_name = (data.get("course_name") or "").strip()
    try:
        amount_paid = float(data.get("amount_paid") or 0)
    except Exception:
        amount_paid = 0.0
    try:
        total_fee = float(data.get("total_fee") or 0)
    except Exception:
        total_fee = 0.0

    if not student_name or not course_name or amount_paid <= 0:
        return {"ok": False, "error": "Nom de l'apprenant, formation et montant payé (> 0) requis."}

    student_phone = wa_client.format_plus_phone(data.get("student_phone") or "") if data.get("student_phone") else ""
    student_email = (data.get("student_email") or "").strip().lower()
    method = (data.get("payment_method") or "TMoney").strip()
    ref = (data.get("payment_ref") or "").strip()
    notes = (data.get("notes") or "").strip()
    ws_id = int(data.get("workspace_id") or 1)
    paid_at = (data.get("paid_at") or datetime.now().strftime("%Y-%m-%d")).strip()
    raw_rep = (data.get("rep_username") or data.get("rep") or "").strip()[:60]
    rep_username = db.resolve_rep_username(raw_rep, ws_id) if raw_rep else ""
    order_ref = (data.get("order_ref") or "").strip()[:80]
    now = _now()
    receipt_num = f"REC-{datetime.now().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"

    cid = data.get("contact_id")
    with db.get_conn() as conn:
        if order_ref:
            existing_order_pay = conn.execute(
                """
                SELECT id, receipt_num FROM student_payments
                WHERE COALESCE(workspace_id, 1) = ? AND order_ref = ?
                LIMIT 1
                """,
                (ws_id, order_ref),
            ).fetchone()
            if existing_order_pay:
                return {
                    "ok": True,
                    "id": existing_order_pay["id"],
                    "receipt_num": existing_order_pay["receipt_num"],
                    "already_exists": True,
                }
        if ref:
            dup = conn.execute(
                """
                SELECT id, receipt_num FROM student_payments
                WHERE COALESCE(workspace_id, 1) = ? AND LOWER(payment_method) = LOWER(?) AND payment_ref = ?
                LIMIT 1
                """,
                (ws_id, method, ref),
            ).fetchone()
            if dup:
                return {"ok": False, "error": f"Référence de paiement déjà enregistrée (reçu {dup['receipt_num']}).", "duplicate": True, "receipt_num": dup["receipt_num"]}

        if not cid and student_email:
            r = conn.execute(
                "SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = ? AND email = ?",
                (ws_id, student_email),
            ).fetchone()
            if r:
                cid = int(r["id"])
        if not cid and student_phone:
            cid = wa_client.find_contact_id_by_phone(conn, student_phone, workspace_id=ws_id)

        access_token = secrets.token_hex(16)
        cur = conn.execute(
            """
            INSERT INTO student_payments (
                receipt_num, contact_id, student_name, student_phone, student_email,
                course_name, total_fee, amount_paid, payment_method, payment_ref,
                notes, rep_username, order_ref, workspace_id, access_token, paid_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                receipt_num, cid, student_name, student_phone, student_email,
                course_name, total_fee, amount_paid, method, ref,
                notes, rep_username, order_ref, ws_id, access_token, paid_at, now,
            ),
        )
        pid = cur.lastrowid

        if cid:
            if rep_username:
                conn.execute(
                    """
                    UPDATE contacts SET
                        status = 'client',
                        deal_value = MAX(COALESCE(deal_value, 0), ?),
                        assigned_to = COALESCE(NULLIF(TRIM(assigned_to), ''), ?),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (max(total_fee, amount_paid), rep_username, now, cid),
                )
            else:
                conn.execute(
                    """
                    UPDATE contacts SET
                        status = 'client',
                        deal_value = MAX(COALESCE(deal_value, 0), ?),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (max(total_fee, amount_paid), now, cid),
                )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', ?, ?)",
                (cid, f"💰 Paiement reçu : {_fmt_money(amount_paid)} ({method}) — {course_name} · Reçu {receipt_num}" + (f" · Rep: {rep_username}" if rep_username else ""), now),
            )

    try:
        import workflows_engine
        workflows_engine.fire_event("payment_received", {
            "contact_id": cid,
            "full_name": student_name,
            "email": student_email,
            "phone": student_phone,
            "course_name": course_name,
        })
    except Exception:
        pass

    return {"ok": True, "id": pid, "receipt_num": receipt_num, "access_token": access_token}


def _student_course_key(r: Dict[str, Any]) -> str:
    ident = f"cid:{r['contact_id']}" if r.get("contact_id") else f"name:{(r.get('student_name') or '').strip().lower()}"
    return f"{ident}::{(r.get('course_name') or '').strip().lower()}"


def list_payments(search: str = "", workspace_id: int = 1) -> Dict[str, Any]:
    with db.get_conn() as conn:
        # Full SQL aggregation across ALL workspace payments (no LIMIT 300 truncation)
        agg_rows = conn.execute(
            """
            SELECT
                CASE WHEN contact_id IS NOT NULL THEN 'cid:' || contact_id
                     ELSE 'name:' || LOWER(TRIM(student_name)) END AS skey,
                LOWER(TRIM(course_name)) AS ckey,
                SUM(amount_paid) AS cum_paid,
                MAX(total_fee) AS eff_fee
            FROM student_payments
            WHERE COALESCE(workspace_id, 1) = ?
            GROUP BY skey, ckey
            """,
            (workspace_id,),
        ).fetchall()
        cum_map: Dict[str, float] = {}
        fee_map: Dict[str, float] = {}
        for a in agg_rows:
            k = f"{a['skey']}::{a['ckey']}"
            cum_map[k] = float(a["cum_paid"] or 0.0)
            fee_map[k] = float(a["eff_fee"] or 0.0)

        method_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(payment_method, ''), 'Autre') AS m, SUM(amount_paid) AS s, COUNT(*) AS cnt
            FROM student_payments
            WHERE COALESCE(workspace_id, 1) = ?
            GROUP BY m
            """,
            (workspace_id,),
        ).fetchall()
        by_method: Dict[str, float] = {}
        total_collected = 0.0
        total_count = 0
        for mr in method_rows:
            amt = float(mr["s"] or 0.0)
            by_method[mr["m"]] = amt
            total_collected += amt
            total_count += int(mr["cnt"] or 0)

        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT sp.*,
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
                WHERE COALESCE(sp.workspace_id, 1) = ?
                ORDER BY sp.paid_at DESC, sp.id DESC
                LIMIT 300
                """,
                (workspace_id,),
            ).fetchall()
        ]

        q = search.strip().lower()
        items = []
        for r in rows:
            key = _student_course_key(r)
            r["cumulative_paid"] = cum_map.get(key, float(r["amount_paid"] or 0))
            r["effective_fee"] = fee_map.get(key, float(r["total_fee"] or 0))
            r["remaining_balance"] = max(0.0, r["effective_fee"] - r["cumulative_paid"])
            if q:
                hay = f"{r['receipt_num']} {r['student_name']} {r['student_phone']} {r['course_name']} {r['payment_method']} {r['payment_ref']} {r.get('effective_rep', '')}".lower()
                if q not in hay:
                    continue
            items.append(r)

        total_remaining = sum(max(0.0, fee_map[k] - cum_map[k]) for k in fee_map)
        return {
            "items": items,
            "summary": {
                "count": total_count,
                "total_collected": total_collected,
                "total_remaining": total_remaining,
                "by_method": by_method,
            },
        }


def get_receipt_data(pid: int) -> Optional[Dict[str, Any]]:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM student_payments WHERE id = ?", (pid,)).fetchone()
        if not row:
            return None
        p = dict(row)
        ws_id = p.get("workspace_id") or 1
        ws = conn.execute("SELECT * FROM workspaces WHERE id = ?", (ws_id,)).fetchone()
        ws_dict = dict(ws) if ws else {"name": "MSF'S English Learning Academy", "tagline": "Centre de Formation", "currency": "FCFA", "primary_color": "#2563eb"}

        # Cumulative paid scoped to workspace + contact_id (if known) + course
        if p.get("contact_id"):
            cum = conn.execute(
                """
                SELECT SUM(amount_paid) AS s, MAX(total_fee) AS f
                FROM student_payments
                WHERE COALESCE(workspace_id, 1) = ? AND contact_id = ? AND LOWER(TRIM(course_name)) = LOWER(TRIM(?))
                """,
                (ws_id, p["contact_id"], p["course_name"]),
            ).fetchone()
        else:
            cum = conn.execute(
                """
                SELECT SUM(amount_paid) AS s, MAX(total_fee) AS f
                FROM student_payments
                WHERE COALESCE(workspace_id, 1) = ? AND contact_id IS NULL
                  AND LOWER(TRIM(student_name)) = LOWER(TRIM(?)) AND LOWER(TRIM(course_name)) = LOWER(TRIM(?))
                """,
                (ws_id, p["student_name"], p["course_name"]),
            ).fetchone()
        cum_paid = float(cum["s"] or p["amount_paid"] or 0)
        eff_fee = float(cum["f"] or p["total_fee"] or 0)
        remaining = max(0.0, eff_fee - cum_paid)
        return {
            "payment": p,
            "workspace": ws_dict,
            "cumulative_paid": cum_paid,
            "effective_fee": eff_fee,
            "remaining_balance": remaining,
        }


def delete_payment(pid: int) -> Dict[str, Any]:
    with db.get_conn() as conn:
        conn.execute("DELETE FROM student_payments WHERE id = ?", (pid,))
    return {"ok": True}


def assign_payment_rep(pid: int, raw_rep: str, workspace_id: int = 1) -> Dict[str, Any]:
    """Assign or clear the sales rep attributed to a payment (and any linked order/ticket)."""
    ws_id = int(workspace_id or 1)
    rep_username = db.resolve_rep_username(raw_rep, ws_id) if (raw_rep or "").strip() else ""
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM student_payments WHERE id = ? AND COALESCE(workspace_id, 1) = ?",
            (int(pid), ws_id),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "Paiement introuvable."}
        sp = dict(row)
        conn.execute("UPDATE student_payments SET rep_username = ? WHERE id = ?", (rep_username, int(pid)))
        oref = (sp.get("order_ref") or "").strip()
        if oref:
            conn.execute(
                "UPDATE catalog_orders SET rep_username = ? WHERE order_ref = ? AND COALESCE(workspace_id, 1) = ?",
                (rep_username, oref, ws_id),
            )
            conn.execute(
                "UPDATE event_registrations SET rep_username = ? WHERE ticket_code = ?",
                (rep_username, oref),
            )
    return {"ok": True, "id": int(pid), "rep_username": rep_username}


def send_receipt_via_whatsapp(pid: int, receipt_url: str) -> Dict[str, Any]:
    data = get_receipt_data(pid)
    if not data:
        return {"ok": False, "error": "Reçu introuvable."}
    p = data["payment"]
    ws = data["workspace"]
    currency = ws.get("currency") or "FCFA"
    phone = p.get("student_phone") or ""
    if not phone:
        return {"ok": False, "error": "Aucun numéro de téléphone enregistré pour cet apprenant."}

    rem_line = (
        f"• Reste à payer : {_fmt_money(data['remaining_balance'], currency)}"
        if data["effective_fee"] > 0
        else "• Statut : Soldé ✅"
    )
    msg = (
        f"🧾 *REÇU DE PAIEMENT — {ws.get('name', 'ContactsHub')}*\n"
        f"N° Reçu : *{p['receipt_num']}*\n"
        f"Apprenant : {p['student_name']}\n"
        f"Formation : {p['course_name']}\n"
        f"• Montant payé : *{_fmt_money(p['amount_paid'], currency)}*\n"
        f"• Mode : {p['payment_method']}" + (f" (Réf: {p['payment_ref']})" if p.get("payment_ref") else "") + "\n"
        f"• Date : {p['paid_at']}\n"
        f"{rem_line}\n\n"
        f"Merci pour votre confiance ! 🙏"
    )
    res = wa_client.bridge_post("/send", {"phone": phone, "text": msg}, timeout=15.0, workspace_id=max(1, int(p.get("workspace_id") or 1)))
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "WhatsApp non connecté. Scannez le QR Code d'abord."}
    return {"ok": True}


def list_unpaid_balances(workspace_id: int = 1) -> List[Dict[str, Any]]:
    data = list_payments(search="", workspace_id=workspace_id)
    seen = set()
    unpaid: List[Dict[str, Any]] = []
    for r in data.get("items") or []:
        rem = float(r.get("remaining_balance") or 0)
        if rem <= 0:
            continue
        key = _student_course_key(r)
        if key in seen:
            continue
        seen.add(key)
        unpaid.append({
            "payment_id": r["id"],
            "student_name": r["student_name"],
            "student_phone": r.get("student_phone") or "",
            "student_email": r.get("student_email") or "",
            "course_name": r["course_name"],
            "effective_fee": float(r.get("effective_fee") or 0),
            "cumulative_paid": float(r.get("cumulative_paid") or 0),
            "remaining_balance": rem,
            "last_paid_at": r.get("paid_at") or "",
        })
    unpaid.sort(key=lambda x: x["remaining_balance"], reverse=True)
    return unpaid


def send_unpaid_reminder_wa(
    student_name: str,
    phone: str,
    course_name: str,
    remaining_balance: float,
    workspace_id: int = 1,
) -> Dict[str, Any]:
    if not phone:
        return {"ok": False, "error": "Aucun numéro WhatsApp pour cet apprenant."}
    ws = db.get_workspace(workspace_id)
    currency = ws.get("currency") or "FCFA"
    first = (student_name or "").strip().split(" ")[0] or "Cher apprenant"
    pay_url = build_payment_link(
        amount=remaining_balance,
        ref=f"SOLDE-{datetime.now().strftime('%m%d')}",
        customer_name=student_name,
        workspace_id=workspace_id,
    )
    pay_line = f"\n💳 Régler en ligne en 1 clic : {pay_url}\n" if pay_url else ""
    msg = (
        f"Bonjour {first} 👋\n"
        f"Petit rappel amical de *{ws['name']}* concernant votre formation *{course_name}*.\n\n"
        f"• Solde restant à régler : *{_fmt_money(remaining_balance, currency)}*\n"
        f"• Moyens acceptés : TMoney, Flooz, Espèces ou Virement.{pay_line}\n"
        f"Dès réception de votre règlement, nous vous transmettrons immédiatement votre reçu officiel signé ici sur WhatsApp. Merci ! 🙏"
    )
    res = wa_client.bridge_post("/send", {"phone": phone, "text": msg}, timeout=15.0, workspace_id=max(1, int(workspace_id or 1)))
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "WhatsApp non connecté."}
    return {"ok": True}


def export_cashbook_xlsx(workspace_id: int = 1, month: str = "") -> bytes:
    import io
    import openpyxl

    ws_info = db.get_workspace(workspace_id)
    currency = ws_info.get("currency") or "FCFA"
    with db.get_conn() as conn:
        if month and len(month) == 7:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM student_payments WHERE COALESCE(workspace_id, 1) = ? AND paid_at LIKE ? ORDER BY paid_at ASC, id ASC",
                    (workspace_id, f"{month}%"),
                ).fetchall()
            ]
        else:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM student_payments WHERE COALESCE(workspace_id, 1) = ? ORDER BY paid_at ASC, id ASC",
                    (workspace_id,),
                ).fetchall()
            ]

    wb = openpyxl.Workbook()
    sheet = wb.active
    sheet.title = "Journal de Caisse"
    sheet.append([
        "Date", "N° Reçu", "Apprenant", "Téléphone", "Formation",
        "Mode de paiement", "Référence", f"Montant versé ({currency})", f"Frais total ({currency})", "Notes",
    ])
    by_method: Dict[str, float] = {}
    total_amt = 0.0
    for r in rows:
        amt = float(r.get("amount_paid") or 0)
        total_amt += amt
        m = r.get("payment_method") or "Autre"
        by_method[m] = by_method.get(m, 0.0) + amt
        sheet.append([
            r.get("paid_at") or "",
            r.get("receipt_num") or "",
            r.get("student_name") or "",
            r.get("student_phone") or "",
            r.get("course_name") or "",
            m,
            r.get("payment_ref") or "",
            amt,
            float(r.get("total_fee") or 0),
            r.get("notes") or "",
        ])
    sheet.append([])
    sheet.append(["TOTAL ENCAISSÉ", "", "", "", "", "", "", total_amt, "", ""])
    for m, val in by_method.items():
        sheet.append([f"Sous-total {m}", "", "", "", "", m, "", val, "", ""])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# #5 Online Payment Gateway (FedaPay / CinetPay / PayGate / Stripe / Custom)
# ---------------------------------------------------------------------------

VALID_GATEWAY_PROVIDERS = {"fedapay", "cinetpay", "paygate", "kkiapay", "stripe", "custom_link"}


def _gw_key(workspace_id: int) -> str:
    return f"payment_gateway_ws_{int(workspace_id or 1)}"


def get_gateway_config(workspace_id: int = 1, include_secrets: bool = False) -> Dict[str, Any]:
    raw = db.get_app_setting(_gw_key(workspace_id), "")
    cfg: Dict[str, Any] = {}
    if raw:
        try:
            cfg = json.loads(raw)
        except Exception:
            cfg = {}
    secret_plain = db.decrypt_secret(cfg.get("secret_key_enc") or "") if cfg.get("secret_key_enc") else ""
    webhook_plain = db.decrypt_secret(cfg.get("webhook_secret_enc") or "") if cfg.get("webhook_secret_enc") else ""
    out = {
        "enabled": bool(cfg.get("enabled", False)),
        "provider": cfg.get("provider") or "fedapay",
        "mode": cfg.get("mode") if cfg.get("mode") in ("sandbox", "live") else "sandbox",
        "site_id": cfg.get("site_id") or "",
        "auto_send_receipt": bool(cfg.get("auto_send_receipt", True)),
        "public_key": cfg.get("public_key") or "",
        "checkout_url_template": cfg.get("checkout_url_template") or "",
        "instructions": cfg.get("instructions") or "",
        "secret_configured": bool(secret_plain),
        "webhook_secret_configured": bool(webhook_plain),
    }
    if include_secrets:
        out["secret_key"] = secret_plain
        out["webhook_secret"] = webhook_plain
    return out


def save_gateway_config(workspace_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    prev = get_gateway_config(workspace_id, include_secrets=True)
    provider = str(data.get("provider") or prev.get("provider") or "fedapay").strip().lower()
    if provider not in VALID_GATEWAY_PROVIDERS:
        provider = "custom_link"
    mode = str(data.get("mode") or prev.get("mode") or "sandbox").strip().lower()
    if mode not in ("sandbox", "live"):
        mode = "sandbox"
    secret_key = str(data.get("secret_key") or "").strip() or prev.get("secret_key", "")
    webhook_secret = str(data.get("webhook_secret") or "").strip() or prev.get("webhook_secret", "")
    if not webhook_secret:
        webhook_secret = secrets.token_hex(16)
    payload = {
        "enabled": bool(data.get("enabled", prev.get("enabled", False))),
        "provider": provider,
        "mode": mode,
        "site_id": str(data.get("site_id") if data.get("site_id") is not None else prev.get("site_id", "")).strip(),
        "auto_send_receipt": bool(data.get("auto_send_receipt", prev.get("auto_send_receipt", True))),
        "public_key": str(data.get("public_key") if data.get("public_key") is not None else prev.get("public_key", "")).strip(),
        "checkout_url_template": str(
            data.get("checkout_url_template")
            if data.get("checkout_url_template") is not None
            else prev.get("checkout_url_template", "")
        ).strip(),
        "instructions": str(data.get("instructions") if data.get("instructions") is not None else prev.get("instructions", "")).strip(),
        "secret_key_enc": db.encrypt_secret(secret_key) if secret_key else "",
        "webhook_secret_enc": db.encrypt_secret(webhook_secret) if webhook_secret else "",
    }
    db.set_app_setting(_gw_key(workspace_id), json.dumps(payload, ensure_ascii=False))
    res = get_gateway_config(workspace_id, include_secrets=False)
    res["webhook_secret_preview"] = webhook_secret[:6] + "…" + webhook_secret[-4:] if len(webhook_secret) >= 10 else ""
    return res


def build_payment_link(
    amount: float,
    ref: str = "",
    customer_name: str = "",
    workspace_id: int = 1,
) -> str:
    cfg = get_gateway_config(workspace_id, include_secrets=False)
    if not cfg.get("enabled"):
        return ""
    tpl = (cfg.get("checkout_url_template") or "").strip()
    if not tpl or not (tpl.startswith("https://") or tpl.startswith("http://")):
        return ""
    amt_str = str(int(round(float(amount or 0))))
    url = (
        tpl.replace("{amount}", quote_plus(amt_str))
        .replace("{ref}", quote_plus(str(ref or "")))
        .replace("{name}", quote_plus(str(customer_name or "")))
    )
    return url


def create_gateway_checkout(
    workspace_id: int,
    amount: float,
    ref: str = "",
    customer_name: str = "",
    customer_email: str = "",
    customer_phone: str = "",
    description: str = "",
    base_url: str = "",
    provider: Optional[str] = None,
) -> Dict[str, Any]:
    import requests

    ws_id = int(workspace_id or 1)
    cfg = get_gateway_config(ws_id, include_secrets=True)
    if not cfg.get("enabled"):
        return {"ok": False, "error": "Passerelle de paiement en ligne désactivée."}
    try:
        amt = int(round(float(amount or 0)))
    except (TypeError, ValueError):
        amt = 0
    if amt <= 0:
        return {"ok": False, "error": "Montant invalide (> 0 requis)."}

    prov = (provider or cfg.get("provider") or "fedapay").strip().lower()
    if prov not in VALID_GATEWAY_PROVIDERS:
        prov = cfg.get("provider") or "custom_link"
    order_ref = (ref or f"PAY-{datetime.now().strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}").strip()[:80]
    ws = db.get_workspace(ws_id)
    description = (description or f"Paiement {ws.get('name') or 'En ligne'}").strip()
    pub = (base_url or ws.get("public_base_url") or "").strip().rstrip("/") or "https://web-production-c827d2f7.up.railway.app"
    notify_url = f"{pub}/api/webhooks/gateway/{prov}?ws={ws_id}&secret={quote_plus(cfg.get('webhook_secret') or '')}"
    return_url = f"{pub}/catalogue?paid_ref={quote_plus(order_ref)}"

    checkout_url = ""
    tx_ref = order_ref
    raw_resp = ""
    parts = (customer_name or "Client MSF").strip().split(" ", 1)
    fname = parts[0]
    lname = parts[1] if len(parts) > 1 else "Client"

    if prov == "paygate":
        token = (cfg.get("public_key") or cfg.get("secret_key") or "").strip()
        if not token:
            return {"ok": False, "error": "Jeton PayGateGlobal manquant (clé publique / auth_token)."}
        checkout_url = (
            f"https://paygateglobal.com/v1/page?token={quote_plus(token)}"
            f"&amount={amt}&description={quote_plus(description[:120])}"
            f"&identifier={quote_plus(order_ref)}&url={quote_plus(return_url)}"
        )
    elif prov == "fedapay":
        skey = (cfg.get("secret_key") or "").strip()
        if skey:
            api_base = "https://sandbox-api.fedapay.com/v1" if cfg.get("mode") == "sandbox" else "https://api.fedapay.com/v1"
            hdrs = {"Authorization": f"Bearer {skey}", "Content-Type": "application/json"}
            tx_payload: Dict[str, Any] = {
                "description": description[:160],
                "amount": amt,
                "currency": {"iso": "XOF"},
                "callback_url": return_url,
                "custom_metadata": {"order_ref": order_ref},
            }
            if customer_email or customer_phone or customer_name:
                cust: Dict[str, Any] = {"firstname": fname, "lastname": lname}
                if customer_email:
                    cust["email"] = customer_email
                if customer_phone:
                    cust["phone_number"] = {"number": customer_phone, "country": "tg"}
                tx_payload["customer"] = cust
            try:
                r = requests.post(f"{api_base}/transactions", json=tx_payload, headers=hdrs, timeout=15)
                raw_resp = r.text[:800]
                rj = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                tx_obj = rj.get("v1/transaction") or rj.get("transaction") or rj
                tid = tx_obj.get("id") if isinstance(tx_obj, dict) else None
                if tid:
                    tx_ref = str(tx_obj.get("reference") or tid)
                    r_tok = requests.post(f"{api_base}/transactions/{tid}/token", headers=hdrs, timeout=15)
                    tj = r_tok.json() if r_tok.status_code in (200, 201) else {}
                    checkout_url = (tj.get("url") or "").strip()
            except Exception as exc:
                raw_resp = str(exc)[:400]
        if not checkout_url:
            checkout_url = build_payment_link(amt, ref=order_ref, customer_name=customer_name, workspace_id=ws_id)
    elif prov == "cinetpay":
        apikey = (cfg.get("secret_key") or cfg.get("public_key") or "").strip()
        site_id = (cfg.get("site_id") or "").strip()
        if apikey and site_id:
            try:
                r = requests.post(
                    "https://api-checkout.cinetpay.com/v2/payment",
                    json={
                        "apikey": apikey,
                        "site_id": site_id,
                        "transaction_id": order_ref,
                        "amount": amt,
                        "currency": "XOF",
                        "description": description[:120],
                        "notify_url": notify_url,
                        "return_url": return_url,
                        "channels": "ALL",
                        "customer_name": fname,
                        "customer_surname": lname,
                        "customer_email": customer_email or ("client@msfgroup.tg" if ws_id == 1 else f"client@{ws.get('slug') or 'client'}.local"),
                        "customer_phone_number": customer_phone or "+22890000000",
                    },
                    timeout=15,
                )
                raw_resp = r.text[:800]
                rj = r.json()
                checkout_url = ((rj.get("data") or {}).get("payment_url") or "").strip()
            except Exception as exc:
                raw_resp = str(exc)[:400]
        if not checkout_url:
            checkout_url = build_payment_link(amt, ref=order_ref, customer_name=customer_name, workspace_id=ws_id)
    else:
        checkout_url = build_payment_link(amt, ref=order_ref, customer_name=customer_name, workspace_id=ws_id)

    if not checkout_url:
        return {"ok": False, "error": f"Impossible de générer l'URL de paiement ({prov}). Vérifiez vos clés ou le modèle d'URL.", "detail": raw_resp}

    now = _now()
    with db.get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO payment_gateway_sessions (
                workspace_id, provider, order_ref, tx_reference, amount, currency,
                customer_name, customer_phone, customer_email, description,
                checkout_url, status, raw_response, created_at
            ) VALUES (?, ?, ?, ?, ?, 'XOF', ?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                ws_id, prov, order_ref, tx_ref, float(amt),
                customer_name, customer_phone, customer_email, description[:200],
                checkout_url, raw_resp[:800], now,
            ),
        )
        sid = cur.lastrowid

    return {
        "ok": True,
        "session_id": sid,
        "provider": prov,
        "order_ref": order_ref,
        "tx_reference": tx_ref,
        "checkout_url": checkout_url,
    }


def list_gateway_sessions(workspace_id: int = 1, limit: int = 50) -> List[Dict[str, Any]]:
    with db.get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM payment_gateway_sessions
            WHERE COALESCE(workspace_id, 1) = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(workspace_id or 1), int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def _verify_gateway_signature(expected_secret: str, raw_body: bytes, signature: str) -> bool:
    sig = (signature or "").strip()
    if not sig:
        return False
    expected_hmac = hmac.new(expected_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if (
        hmac.compare_digest(sig, expected_secret)
        or hmac.compare_digest(sig.lower(), expected_hmac.lower())
        or hmac.compare_digest(sig.lower(), f"sha256={expected_hmac.lower()}")
    ):
        return True
    # FedaPay style: "t=1700000000,s=<hmac(secret, f'{t}.'.encode() + raw_body)>"
    if "t=" in sig and "s=" in sig:
        parts = {}
        for item in sig.split(","):
            if "=" in item:
                k, v = item.strip().split("=", 1)
                parts[k.strip()] = v.strip()
        ts = parts.get("t", "")
        s_val = parts.get("s", "")
        if ts and s_val:
            signed_payload = f"{ts}.".encode("utf-8") + raw_body
            fp_hmac = hmac.new(expected_secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
            if hmac.compare_digest(s_val.lower(), fp_hmac.lower()):
                return True
    return False


def _send_auto_gateway_receipt(ws_id: int, pay_res: Dict[str, Any], student_name: str, student_phone: str, student_email: str, course_name: str, amount: float, method: str, tx_ref: str) -> None:
    try:
        ws = db.get_workspace(ws_id)
        ws_name = ws.get("name") or "MSF GROUP"
        currency = ws.get("currency") or "FCFA"
        rnum = pay_res.get("receipt_num") or tx_ref
        if student_phone:
            msg = (
                f"✅ *PAIEMENT CONFIRMÉ — {ws_name}*\n"
                f"Merci {student_name.split(' ')[0]} !\n"
                f"• Reçu officiel : *{rnum}*\n"
                f"• Offre : {course_name}\n"
                f"• Montant : *{_fmt_money(amount, currency)}*\n"
                f"• Canal : {method} (Réf: {tx_ref})\n\n"
                f"Votre règlement a été enregistré automatiquement 24/7. 🙏"
            )
            wa_client.send_message(phone=student_phone, text=msg, workspace_id=ws_id)
        if student_email and "@" in student_email:
            import campaigns
            body_html = (
                f"<div style='font-family:Arial,sans-serif;max-width:580px;margin:0 auto;border:1px solid #cbd5e1;border-radius:12px;overflow:hidden;'>"
                f"<div style='background:#0f172a;color:#fff;padding:18px 22px;'><h2 style='margin:0;font-size:18px;'>✅ Reçu de Paiement Automatique — {ws_name}</h2></div>"
                f"<div style='padding:20px 22px;color:#0f172a;font-size:14px;line-height:1.55;'>"
                f"<p>Bonjour <strong>{student_name}</strong>,</p>"
                f"<p>Nous confirmons la réception de votre paiement en ligne :</p>"
                f"<ul><li>N° Reçu : <strong>{rnum}</strong></li><li>Offre : <strong>{course_name}</strong></li>"
                f"<li>Montant : <strong>{_fmt_money(amount, currency)}</strong></li><li>Référence : <strong>{tx_ref}</strong></li></ul>"
                f"<p>Merci pour votre confiance !</p></div></div>"
            )
            campaigns.send_direct_email(to_email=student_email, subject=f"[{ws_name}] Reçu {rnum} — Paiement confirmé", body=body_html, to_name=student_name, workspace_id=ws_id)
    except Exception:
        pass


def process_gateway_webhook(
    provider: str,
    payload: Dict[str, Any],
    raw_body: bytes,
    signature: str = "",
    workspace_id: int = 1,
    base_url: str = "",
) -> Dict[str, Any]:
    cfg = get_gateway_config(workspace_id, include_secrets=True)
    expected_secret = (cfg.get("webhook_secret") or "").strip()
    if not expected_secret:
        return {"ok": False, "error": "Passerelle non configurée (secret webhook manquant).", "status": 403}

    if not _verify_gateway_signature(expected_secret, raw_body, signature):
        return {"ok": False, "error": "Signature webhook invalide.", "status": 401}

    # Normalize common fields across FedaPay / CinetPay / PayGate / Kkiapay / Stripe / Custom
    entity = payload.get("entity") if isinstance(payload.get("entity"), dict) else payload
    status_val = str(entity.get("status") or payload.get("status") or "approved").strip().lower()
    if status_val not in ("approved", "paid", "succeeded", "completed", "accepted", "success", "00"):
        return {"ok": True, "ignored": True, "reason": f"Statut non payé ({status_val})"}

    customer = entity.get("customer") if isinstance(entity.get("customer"), dict) else {}
    student_name = (
        entity.get("student_name")
        or entity.get("customer_name")
        or f"{customer.get('firstname', '')} {customer.get('lastname', '')}".strip()
        or "Client En Ligne"
    )
    student_phone = entity.get("student_phone") or entity.get("phone") or customer.get("phone_number") or ""
    if isinstance(student_phone, dict):
        student_phone = student_phone.get("number") or ""
    student_email = entity.get("student_email") or entity.get("email") or customer.get("email") or ""
    course_name = entity.get("course_name") or entity.get("description") or entity.get("title") or "Paiement en ligne"
    try:
        amount = float(entity.get("amount") or entity.get("amount_paid") or 0)
    except Exception:
        amount = 0.0
    tx_ref = str(
        entity.get("reference")
        or entity.get("transaction_id")
        or entity.get("tx_reference")
        or entity.get("id")
        or f"{provider.upper()}-{secrets.token_hex(4).upper()}"
    ).strip()

    custom_meta = entity.get("custom_metadata") if isinstance(entity.get("custom_metadata"), dict) else {}
    meta = entity.get("metadata") if isinstance(entity.get("metadata"), dict) else {}
    order_ref = str(
        entity.get("order_ref")
        or entity.get("identifier")
        or entity.get("cpm_trans_id")
        or custom_meta.get("order_ref")
        or meta.get("order_ref")
        or ""
    ).strip()

    prov_label = {
        "fedapay": "FedaPay (En ligne)",
        "cinetpay": "CinetPay (En ligne)",
        "paygate": "PayGate (Mobile Money)",
        "kkiapay": "Kkiapay (Mobile Money)",
        "stripe": "Stripe (Carte)",
        "custom_link": "Paiement en ligne",
    }.get(provider.lower(), f"{provider} (En ligne)")

    fulfilled_type = "direct_payment"
    res: Dict[str, Any] = {"ok": False}

    # 1. Auto-fulfill matching Catalog Order (Ebook/Training delivery + stock + rep commission)
    if order_ref:
        with db.get_conn() as conn:
            cat_row = conn.execute(
                "SELECT id FROM catalog_orders WHERE COALESCE(workspace_id, 1) = ? AND order_ref = ? LIMIT 1",
                (int(workspace_id or 1), order_ref),
            ).fetchone()
            ev_row = None if cat_row else conn.execute(
                "SELECT * FROM event_registrations WHERE ticket_code = ? LIMIT 1",
                (order_ref,),
            ).fetchone()
        if cat_row:
            import catalog_hub
            res = catalog_hub.confirm_order_payment(int(cat_row["id"]), payment_ref=tx_ref, base_url=base_url)
            fulfilled_type = "catalog_order"
        elif ev_row:
            ev = dict(ev_row)
            with db.get_conn() as conn:
                conn.execute(
                    "UPDATE event_registrations SET payment_status = 'paid', payment_ref = ? WHERE id = ?",
                    (tx_ref, ev["id"]),
                )
            res = create_payment({
                "student_name": ev.get("full_name") or str(student_name),
                "student_phone": ev.get("phone") or str(student_phone),
                "student_email": ev.get("email") or str(student_email),
                "course_name": f"Billet Événement ({order_ref})",
                "total_fee": amount or float(ev.get("amount_paid") or 0),
                "amount_paid": amount or float(ev.get("amount_paid") or 0),
                "payment_method": prov_label,
                "payment_ref": tx_ref,
                "rep_username": ev.get("rep_username") or "",
                "order_ref": order_ref,
                "notes": f"Billet confirmé automatiquement via {prov_label}",
                "workspace_id": workspace_id,
            })
            fulfilled_type = "event_ticket"

    # 2. Fallback direct payment creation
    if fulfilled_type == "direct_payment":
        res = create_payment({
            "student_name": str(student_name),
            "student_phone": str(student_phone),
            "student_email": str(student_email),
            "course_name": str(course_name),
            "total_fee": float(entity.get("total_fee") or amount),
            "amount_paid": amount,
            "payment_method": prov_label,
            "payment_ref": tx_ref,
            "order_ref": order_ref,
            "notes": f"Encaissement automatique via {prov_label}",
            "workspace_id": workspace_id,
        })
        if res.get("ok") and not res.get("already_exists") and cfg.get("auto_send_receipt", True):
            _send_auto_gateway_receipt(
                int(workspace_id or 1), res, str(student_name), str(student_phone),
                str(student_email), str(course_name), amount, prov_label, tx_ref,
            )

    if res.get("ok"):
        now = _now()
        with db.get_conn() as conn:
            if order_ref:
                conn.execute(
                    "UPDATE payment_gateway_sessions SET status = 'paid', tx_reference = ?, paid_at = ? WHERE COALESCE(workspace_id, 1) = ? AND order_ref = ?",
                    (tx_ref, now, int(workspace_id or 1), order_ref),
                )
        try:
            import autonomy_hub
            autonomy_hub.log_event(
                int(workspace_id or 1),
                "payment_auto",
                "success",
                f"Paiement {prov_label} auto-validé ({int(round(amount))} F)",
                f"Ref={tx_ref} · Client={student_name} · Type={fulfilled_type}",
            )
        except Exception:
            pass
        res["fulfilled_type"] = fulfilled_type

    return res

