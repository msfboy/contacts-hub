"""Automated regression & security test suite for ContactsHub.

Run with:
    python -m unittest discover -s tests -v
or (if pytest is installed):
    pytest -v
"""

import os
import re
import tempfile
import unittest

# Isolate DB & secrets in a dedicated temporary directory BEFORE importing app/db
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="contactshub_suite_")
os.environ["CONTACTSHUB_DATA_DIR"] = _TEST_DATA_DIR
os.environ["FLASK_SECRET_KEY"] = "test_flask_secret_" + "a" * 48
os.environ["CONTACTSHUB_MASTER_KEY"] = "test_master_key_" + "b" * 48
os.environ["WA_BRIDGE_SECRET"] = "test_wa_bridge_" + "c" * 48

import ai_assistant  # noqa: E402
import app as app_mod  # noqa: E402
import booking_hub  # noqa: E402
import campaigns  # noqa: E402
import db  # noqa: E402
import enrichment  # noqa: E402
import executive_brief  # noqa: E402
import gdrive_client  # noqa: E402
import licensing  # noqa: E402
import net_guard  # noqa: E402
import parsers  # noqa: E402
import payments_hub  # noqa: E402
import wa_client  # noqa: E402
import workflows_engine  # noqa: E402


class ContactsHubTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()
        cls.client = app_mod.app.test_client()

    def _get_csrf(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        m = re.search(r'name="csrf-token" content="([^"]+)"', r.get_data(as_text=True))
        self.assertIsNotNone(m, "CSRF meta tag missing from index.html")
        return m.group(1)

    # --- 1. Health, Headers & CSRF ---
    def test_01_healthz_and_security_headers(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json().get("status"), "ok")
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.headers.get("X-Frame-Options"), "SAMEORIGIN")
        r_diag = self.client.get("/healthz?diag=1")
        self.assertEqual(r_diag.status_code, 200)
        diag_data = r_diag.get_json() or {}
        self.assertEqual(diag_data.get("status"), "ok")
        self.assertTrue(diag_data.get("db_writable"), f"DB not writable: {diag_data}")

    def test_02_csrf_protection_enforced(self):
        # Mutating without CSRF must return 403
        r_no = self.client.post("/api/webhooks/regenerate", json={})
        self.assertEqual(r_no.status_code, 403)
        # With valid CSRF token it succeeds
        tok = self._get_csrf()
        r_ok = self.client.post("/api/search/natural", json={"query": "togo"}, headers={"X-CSRF-Token": tok})
        self.assertEqual(r_ok.status_code, 200)

    def test_03_wa_bridge_webhook_requires_secret(self):
        r_bad = self.client.post("/api/wa-bridge/webhook", json={"event": "test"})
        self.assertEqual(r_bad.status_code, 401)
        r_ok = self.client.post(
            "/api/wa-bridge/webhook",
            json={"event": "test"},
            headers={"X-WA-Bridge-Secret": db.get_wa_bridge_secret()},
        )
        self.assertEqual(r_ok.status_code, 200)

    # --- 2. Contacts, Tag Sort & Duplicate Phone Prevention ---
    def test_04_contacts_tag_sort_and_phone_duplicate_guard(self):
        tok = self._get_csrf()
        r1 = self.client.post(
            "/api/contacts",
            json={"email": "alice@academy.tg", "full_name": "Alice Koffi", "phone": "+228 93 64 18 44", "tags": "Zeta"},
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r1.status_code, 201)

        # Adding another contact with same phone in different format must return 409
        r_dup = self.client.post(
            "/api/contacts",
            json={"email": "other@academy.tg", "full_name": "Autre", "phone": "93641844", "tags": "Alpha"},
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r_dup.status_code, 409)

        # Add a second distinct contact to test tag sorting
        r2 = self.client.post(
            "/api/contacts",
            json={"email": "bob@academy.tg", "full_name": "Bob Mensah", "phone": "+228 90 11 22 33", "tags": "Alpha"},
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r2.status_code, 201)

        items_asc, _ = db.query_contacts(sort_by="tag_asc")
        tagged = [c["tags"] for c in items_asc if c["tags"]]
        self.assertEqual(tagged[0], "Alpha")

    # --- 3. Quality, Duplicate Merge & Normalization ---
    def test_05_quality_phone_duplicate_merge_and_health(self):
        db.upsert_contacts(
            [
                {"email": "wa.22891000001@whatsapp.local", "full_name": "KODJO", "phone": "+228 91 00 00 01", "tags": "WhatsApp"},
                {"email": "kodjo@pro.tg", "full_name": "Kodjo Ama", "phone": "91000001", "tags": "VIP"},
            ],
            source_type="manual",
            source_name="test",
        )
        groups = [g for g in db.find_duplicate_groups() if g["kind"] == "phone"]
        self.assertGreaterEqual(len(groups), 1)
        # Real email must be recommended primary over @whatsapp.local
        self.assertEqual(groups[0]["contacts"][0]["email"], "kodjo@pro.tg")

        health = db.get_quality_health()
        self.assertGreaterEqual(health["phone_duplicates"], 1)

        res = db.auto_merge_phone_duplicates()
        self.assertGreaterEqual(res["merged_contacts"], 1)
        self.assertEqual(len([g for g in db.find_duplicate_groups() if g["kind"] == "phone"]), 0)

        norm = db.normalize_contacts_data("+228")
        self.assertTrue(norm["ok"])

    # --- 4. Training Form A4 Sheet, Payments Auto-Fill & Signed Receipt ---
    def test_06_training_form_dossier_and_signed_receipt(self):
        tok = self._get_csrf()
        r_f = self.client.post(
            "/api/forms",
            json={
                "title": "Anglais Intensif Test",
                "slug": "anglais-intensif-test",
                "form_kind": "training",
                "config": {
                    "org_name": "Test Academy",
                    "tuition_fee": "30 000 FCFA",
                    "registration_fee": "5 000 FCFA",
                    "total_fee": "35 000 FCFA",
                    "whatsapp_number": "+22890000000",
                },
            },
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r_f.status_code, 201)

        # Submit registration
        r_sub = self.client.post(
            "/f/anglais-intensif-test",
            data={
                "civilite": "M.",
                "last_name": "KOFFI",
                "first_name": "Kodjo",
                "email": "kodjo.inscrit@example.tg",
                "phone": "+22892223344",
                "session_choice": "Soir",
                "level_choice": "Débutant",
                "payment_plan": "Paiement Intégral (35 000 FCFA)",
                "payment_method": "TMoney",
                "payment_ref": "TM-TEST-001",
            },
        )
        self.assertEqual(r_sub.status_code, 200)
        body = r_sub.get_data(as_text=True)
        self.assertIn("Rappel des Modalités de Paiement", body)

        # Registrations API must list the new registration for payment auto-fill
        r_regs = self.client.get("/api/payments/registrations")
        self.assertEqual(r_regs.status_code, 200)
        regs = r_regs.get_json()["items"]
        self.assertTrue(any(x["email"] == "kodjo.inscrit@example.tg" for x in regs))

        # Record payment + check idempotence on payment_ref
        p1 = payments_hub.create_payment({
            "student_name": "Kodjo KOFFI",
            "student_email": "kodjo.inscrit@example.tg",
            "student_phone": "+22892223344",
            "course_name": "Anglais Intensif Test",
            "total_fee": 35000,
            "amount_paid": 35000,
            "payment_method": "TMoney",
            "payment_ref": "TM-TEST-001",
        })
        self.assertTrue(p1["ok"])
        p_dup = payments_hub.create_payment({
            "student_name": "Kodjo KOFFI",
            "course_name": "Anglais Intensif Test",
            "amount_paid": 35000,
            "payment_method": "TMoney",
            "payment_ref": "TM-TEST-001",
        })
        self.assertFalse(p_dup["ok"])
        self.assertTrue(p_dup.get("duplicate"))

        # Receipt page includes signature & official seal
        r_rec = self.client.get(f"/receipt/{p1['id']}")
        self.assertEqual(r_rec.status_code, 200)
        rec_html = r_rec.get_data(as_text=True)
        self.assertIn("VALIDÉ · DIRECTION", rec_html)
        self.assertIn("Signature &amp; Cachet", rec_html)

    # --- 5. Booking /rdv Validation & Anti-Double-Booking ---
    def test_07_booking_validation_and_double_booking(self):
        r_past = booking_hub.create_appointment({
            "full_name": "Test", "phone": "+22890001122",
            "appointment_date": "2020-01-01", "appointment_time": "09:00",
        })
        self.assertFalse(r_past["ok"])

        r_ok = booking_hub.create_appointment({
            "full_name": "Test Future", "phone": "+22890001122",
            "appointment_date": "2099-06-15", "appointment_time": "09:00",
        })
        self.assertTrue(r_ok["ok"])

        # Second booking on exact same slot must fail
        r_dup = booking_hub.create_appointment({
            "full_name": "Test Concurrent", "phone": "+22890003344",
            "appointment_date": "2099-06-15", "appointment_time": "09:00",
        })
        self.assertFalse(r_dup["ok"])

    # --- 6. Security: Anti-SSRF, WhatsApp LID, GDrive, SMTP CRLF, Parsers, Enrichment ---
    def test_08_security_guards(self):
        # Anti-SSRF
        for bad in ("http://127.0.0.1:5055/status", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.1/"):
            with self.assertRaises(ValueError):
                net_guard.validate_public_url(bad)

        # WhatsApp @lid & 14-digit ghost filter + Groups import
        self.assertFalse(wa_client._is_real_wa_phone("29596670013685@lid", "+29596670013685"))
        self.assertFalse(wa_client._is_real_wa_phone("147330296721487@s.whatsapp.net", "+147330296721487"))
        self.assertTrue(wa_client._is_real_wa_phone("22893641844@s.whatsapp.net", "+22893641844"))
        grp = wa_client.import_group_members_to_crm(
            "Groupe Test",
            [
                {"jid": "22897778899@s.whatsapp.net", "phone": "+22897778899", "name": "Afi"},
                {"jid": "29596670013685@lid", "phone": "+29596670013685", "name": "Ghost"},
            ],
            tag="Groupe: Test",
        )
        self.assertEqual(grp["inserted"], 1)
        self.assertEqual(grp["skipped"], 1)

        # GDrive path traversal & anti-SSRF
        self.assertEqual(gdrive_client._safe_filename(".."), "drive_file")
        ok, _, _, _ = gdrive_client.download_from_link("http://127.0.0.1:5050/secret", _TEST_DATA_DIR)
        self.assertFalse(ok)

        # SMTP CRLF sanitization
        self.assertNotIn("\r", campaigns._clean_header("Test\r\nBcc: evil@x.com"))

        # Parsers invalid email filter
        parsed = parsers._rows_to_contacts([["Email", "Name"], ["logo@2x.png", "Bad"], ["ok@domain.tg", "Good"]])
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["email"], "ok@domain.tg")

        # Enrichment word-boundary check
        self.assertLess(
            enrichment.compute_lead_score({"email": "a@b.tg", "email_type": "pro", "role": "assistant budget"}),
            enrichment.compute_lead_score({"email": "a@b.tg", "email_type": "pro", "role": "DG"}),
        )

        # AI builtin fallback
        ai_res = ai_assistant.suggest_reply("Afi", [{"from_me": False, "body": "Quel est le tarif ?"}])
        self.assertTrue(ai_res["ok"] and ai_res["engine"] == "builtin")

    # --- 7. RGPD Forget & Unsubscribe GET Confirmation ---
    def test_09_gdpr_forget_and_unsubscribe(self):
        tok = self._get_csrf()
        r_unsub = self.client.get("/unsubscribe/nonexistent_tracking")
        self.assertEqual(r_unsub.status_code, 200)
        self.assertIn("Confirmer la désinscription", r_unsub.get_data(as_text=True))

        r_forget = self.client.post(
            "/api/gdpr/forget",
            json={"email": "kodjo.inscrit@example.tg"},
            headers={"X-CSRF-Token": tok},
        )
        self.assertEqual(r_forget.status_code, 200)
        with db.get_conn() as conn:
            self.assertIsNone(conn.execute("SELECT id FROM contacts WHERE email = 'kodjo.inscrit@example.tg'").fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM form_submissions WHERE email = 'kodjo.inscrit@example.tg'").fetchone()[0], 0)

    # --- 8. Commercial Landing Page & Signed SaaS Licensing ---
    def test_10_landing_and_licensing(self):
        r_land = self.client.get("/landing")
        self.assertEqual(r_land.status_code, 200)
        self.assertIn("ContactsHub SaaS", r_land.get_data(as_text=True))

        gen = licensing.generate_license_key("Institut Test", plan="pro", days=30)
        key = gen["license_key"]
        self.assertTrue(key.startswith("CHUB-"))

        ver = licensing.verify_license_key(key)
        self.assertTrue(ver["valid"])
        self.assertEqual(ver["client"], "Institut Test")

        # Tampered key must fail
        bad = licensing.verify_license_key(key[:-4] + "FFFF")
        self.assertFalse(bad["valid"])

        # Expired key must fail
        exp_gen = licensing.generate_license_key("Client Expiré", plan="starter", expires_on="2020-01-01")
        exp_ver = licensing.verify_license_key(exp_gen["license_key"])
        self.assertFalse(exp_ver["valid"])
        self.assertTrue(exp_ver.get("expired"))

        # Reseller console history lists generated licenses
        hist = licensing.list_issued_licenses()
        self.assertGreaterEqual(len(hist), 2)

    # --- 9. Unpaid Balances & Cashbook Excel Export ---
    def test_11_unpaid_balances_and_cashbook_export(self):
        p = payments_hub.create_payment({
            "student_name": "Afi Partial",
            "student_phone": "+22894445566",
            "course_name": "Anglais Soir",
            "total_fee": 35000,
            "amount_paid": 15000,
            "payment_method": "Flooz",
            "payment_ref": "FL-PARTIAL-1",
        })
        self.assertTrue(p["ok"])
        unpaid = payments_hub.list_unpaid_balances()
        self.assertTrue(any(u["student_name"] == "Afi Partial" and u["remaining_balance"] == 20000 for u in unpaid))

        r_exp = self.client.get("/api/payments/export")
        self.assertEqual(r_exp.status_code, 200)
        self.assertIn("spreadsheetml", r_exp.content_type)
        self.assertGreater(len(r_exp.data), 500)

    # --- 10. Pack 1 (#1 Executive Brief, #2 WA Autopilot, #3 Workflows) ---
    def test_12_pack1_executive_autopilot_and_workflows(self):
        # #1 Executive Brief + PDF HTML Report
        brief = executive_brief.generate_executive_brief()
        self.assertIn("recommendations", brief)
        r_rep = self.client.get("/executive-report")
        self.assertEqual(r_rep.status_code, 200)
        self.assertIn("Presidential Daily Brief", r_rep.get_data(as_text=True))

        # #2 WhatsApp AI Autopilot config
        cfg = wa_client.save_autopilot_config(True, "payer,directeur")
        self.assertTrue(cfg["enabled"])
        wa_client.save_autopilot_config(False)

        # #3 Workflows engine (If -> Then)
        wf = workflows_engine.create_rule({
            "name": "Test VIP Tag",
            "trigger_event": "payment_received",
            "action_type": "add_tag",
            "action_config": {"tag": "AutoVIP"},
        })
        self.assertTrue(wf["ok"])
        with db.get_conn() as conn:
            c_row = conn.execute("SELECT id FROM contacts LIMIT 1").fetchone()
        if c_row:
            ran = workflows_engine.fire_event("payment_received", {"contact_id": c_row["id"], "full_name": "Test"})
            self.assertGreaterEqual(ran, 1)

    # --- 11. Pack 2 (#4 B2B Quotes, #5 Payment Gateway Webhook, #6 Sales Leaderboard) ---
    def test_13_pack2_quotes_gateway_leaderboard(self):
        import quotes_hub
        # #5 Configure payment gateway & test webhook HMAC validation + auto-receipt
        gw = payments_hub.save_gateway_config(1, {
            "enabled": True,
            "provider": "fedapay",
            "checkout_url_template": "https://me.fedapay.com/msf?amount={amount}&ref={ref}",
            "webhook_secret": "test-gw-secret-999",
        })
        self.assertTrue(gw["enabled"])
        link = payments_hub.build_payment_link(50000, "DEV-1", "Koffi", 1)
        self.assertIn("amount=50000", link)

        # Reject bad signature
        r_bad = self.client.post(
            "/api/webhooks/gateway/fedapay",
            json={"status": "approved", "amount": 25000, "student_name": "Bad Sig"},
            headers={"X-Webhook-Secret": "wrong"},
        )
        self.assertEqual(r_bad.status_code, 401)

        # Accept valid secret & create payment
        r_ok = self.client.post(
            "/api/webhooks/gateway/fedapay",
            json={
                "status": "approved",
                "amount": 25000,
                "student_name": "Mawuli Online",
                "student_phone": "+22897778899",
                "course_name": "Pack Online",
                "transaction_id": "FEDA-TX-001",
            },
            headers={"X-Webhook-Secret": "test-gw-secret-999"},
        )
        self.assertEqual(r_ok.status_code, 201)
        self.assertTrue(r_ok.get_json()["ok"])

        # #4 Create B2B quote -> view HTML -> 1-click convert to payment & receipt
        q = quotes_hub.create_quote({
            "doc_type": "proforma",
            "client_name": "Directeur RH",
            "client_company": "Orabank Togo",
            "client_phone": "+22896665544",
            "title": "Formation Anglais B2B",
            "items": [{"label": "Session Cadres", "qty": 5, "unit_price": 40000}],
            "discount": 10000,
            "tax_rate": 18,
        })
        self.assertTrue(q["ok"])
        self.assertEqual(q["total_amount"], 224200.0)
        r_qhtml = self.client.get(f"/quote/{q['id']}")
        self.assertEqual(r_qhtml.status_code, 200)
        self.assertIn("Orabank Togo", r_qhtml.get_data(as_text=True))
        self.assertIn("Payer en ligne", r_qhtml.get_data(as_text=True))

        conv = quotes_hub.convert_quote_to_payment(q["id"], payment_method="Virement")
        self.assertTrue(conv["ok"])
        self.assertTrue(conv["receipt_num"].startswith("REC-"))

        # #6 Sales Leaderboard
        lb = executive_brief.compute_sales_leaderboard(1)
        self.assertIn("leaderboard", lb)
        self.assertGreaterEqual(len(lb["leaderboard"]), 1)

    # --- 12. Pack 3 (#7 Voice-to-CRM, #8 Geo Map, #9 VIP Client Portal, #10 Notifications) ---
    def test_14_pack3_voice_geo_portal_notifications(self):
        import premium_hub
        with db.get_conn() as conn:
            c = conn.execute("SELECT id FROM contacts LIMIT 1").fetchone()
        self.assertIsNotNone(c)
        cid = int(c["id"])

        # #7 Voice-to-CRM (transcript -> note + automatic follow-up task)
        vres = premium_hub.process_voice_note(cid, "Client très intéressé, rappeler demain pour envoyer le devis")
        self.assertTrue(vres["ok"])
        self.assertIsNotNone(vres["task_created"])

        # #8 Geo-Intelligence Map points
        geo = premium_hub.get_geo_points(1)
        self.assertIn("points", geo)
        self.assertGreaterEqual(geo["total_mapped"], 1)

        # #9 VIP Client Portal (HMAC token verification + HTML rendering)
        tok = premium_hub.make_portal_token(cid)
        self.assertEqual(premium_hub.verify_portal_token(tok), cid)
        self.assertIsNone(premium_hub.verify_portal_token(f"{cid}-tampered000000000000"))

        r_bad = self.client.get(f"/mon-espace/{cid}-invalidtoken")
        self.assertEqual(r_bad.status_code, 403)

        r_ok = self.client.get(f"/mon-espace/{tok}")
        self.assertEqual(r_ok.status_code, 200)
        self.assertIn("ESPACE VIP SÉCURISÉ", r_ok.get_data(as_text=True))

        # #10 Real-Time Notifications Center
        notifs = premium_hub.get_notifications(1)
        self.assertIn("items", notifs)
        self.assertGreaterEqual(notifs["count"], 1)

    # --- 13. Pack 4 (War Room TV, E-Signature, What-If Forecast, At-Risk Win-Back, Viral Referrals) ---
    def test_15_pack4_warroom_esign_forecast_winback_referrals(self):
        import premium_hub
        import quotes_hub

        # War Room TV page & live telemetry
        r_wr = self.client.get("/war-room")
        self.assertEqual(r_wr.status_code, 200)
        self.assertIn("WAR ROOM", r_wr.get_data(as_text=True))
        wr_live = premium_hub.get_war_room_live(1)
        self.assertIn("kpis", wr_live)

        # What-If Revenue Forecast
        fc = premium_hub.compute_revenue_forecast(1)
        self.assertGreater(fc["forecast_90d"], 0)

        # Radar CA en Danger
        ar = premium_hub.detect_at_risk_revenue(1)
        self.assertIn("total_at_risk", ar)

        # Tactile E-Signature on B2B Quote + SHA-256 certificate
        q = quotes_hub.create_quote({
            "client_name": "PDG Test",
            "title": "Pack Enterprise Signature",
            "items": [{"label": "Licence Annuelle", "qty": 1, "unit_price": 150000}],
        })
        self.assertTrue(q["ok"])
        fake_png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        r_sig = self.client.post(
            f"/api/quotes/{q['id']}/sign",
            json={"signed_by": "PDG Test", "signature_data": fake_png},
        )
        self.assertEqual(r_sig.status_code, 200)
        sig_json = r_sig.get_json()
        self.assertTrue(sig_json["ok"])
        self.assertEqual(len(sig_json["signature_hash"]), 32)

        r_qpage = self.client.get(f"/quote/{q['id']}")
        self.assertIn(sig_json["signature_hash"], r_qpage.get_data(as_text=True))

        # Viral Referral Engine
        with db.get_conn() as conn:
            rows = conn.execute("SELECT id FROM contacts ORDER BY id ASC LIMIT 2").fetchall()
        if len(rows) >= 2:
            c1, c2 = int(rows[0]["id"]), int(rows[1]["id"])
            code = premium_hub.ensure_referral_code(c1)
            self.assertTrue(code.startswith("VIP"))
            self.assertTrue(premium_hub.attribute_referral(c2, code))
            stats = premium_hub.get_referral_stats(c1)
            self.assertGreaterEqual(stats["referrals_count"], 1)

    # --- 14. VIP Launch Event Ticketing, QR Check-In & 7-Day Trial Key ---
    def test_16_event_vip_ticketing_checkin_trial(self):
        import events_hub
        ev = events_hub.ensure_default_event(1)
        self.assertEqual(ev["price"], 10000.0)
        self.assertEqual(ev["pro_price"], 25000.0)
        self.assertIn("Adroukpapé", ev["location"])
        self.assertIn("Bootcamp IA & Anglais", ev["title"])

        r_page = self.client.get(f"/event/{ev['slug']}")
        self.assertEqual(r_page.status_code, 200)
        self.assertIn("Bootcamp IA &amp; Anglais", r_page.get_data(as_text=True))

        r_bc = self.client.get("/event/bootcamp-ia-anglais")
        self.assertEqual(r_bc.status_code, 200)
        self.assertIn("bootcamp-ia-anglais-dec2026.jpg", r_bc.get_data(as_text=True))

        r_reg = self.client.post(
            f"/api/events/{ev['slug']}/register",
            json={
                "full_name": "Invité Lomé Pro",
                "phone": "+22891122334",
                "email": "invite.lome@example.com",
                "company": "Togo Tech SARL",
                "ticket_tier": "pro",
                "payment_method": "TMoney",
            },
        )
        self.assertEqual(r_reg.status_code, 201)
        tcode = r_reg.get_json()["ticket_code"]
        reg_id = r_reg.get_json()["id"]
        self.assertEqual(r_reg.get_json()["ticket_tier"], "pro")
        self.assertEqual(r_reg.get_json()["ticket_price"], 25000.0)

        # Confirm payment -> generates 7-day trial license key & records 25 000 FCFA
        conf = events_hub.confirm_registration_payment(reg_id, payment_ref="TM-EVT-01")
        self.assertTrue(conf["ok"])
        self.assertTrue(conf["trial_license_key"].startswith("CHUB-"))

        # Ticket page renders QR + trial key + Pro tier
        r_tkt = self.client.get(f"/event/ticket/{tcode}")
        self.assertEqual(r_tkt.status_code, 200)
        tkt_html = r_tkt.get_data(as_text=True)
        self.assertIn(tcode, tkt_html)
        self.assertIn("CHUB-", tkt_html)
        self.assertIn("25 000", tkt_html)

        # Check-in first time succeeds, second time flags duplicate
        ci1 = events_hub.checkin_ticket(tcode)
        self.assertTrue(ci1["ok"])
        self.assertFalse(ci1["already_checked_in"])
        ci2 = events_hub.checkin_ticket(tcode)
        self.assertTrue(ci2["ok"])
        self.assertTrue(ci2["already_checked_in"])

    # --- 15. Multi-Tenant Google Drive Isolation & Legal Pages (/privacy, /terms) ---
    def test_17_gdrive_workspace_isolation_and_legal_pages(self):
        import gdrive_client

        gdrive_client._save_oauth_tokens({"access_token": "tok_ws1", "email": "ws1@example.com", "expires_at": 9999999999}, workspace_id=1)
        gdrive_client._save_oauth_tokens({"access_token": "tok_ws2", "email": "ws2@example.com", "expires_at": 9999999999}, workspace_id=2)

        t1 = gdrive_client._load_oauth_tokens(workspace_id=1)
        t2 = gdrive_client._load_oauth_tokens(workspace_id=2)
        self.assertEqual(t1["email"], "ws1@example.com")
        self.assertEqual(t2["email"], "ws2@example.com")

        gdrive_client.disconnect_oauth(workspace_id=2)
        self.assertEqual(gdrive_client._load_oauth_tokens(workspace_id=2), {})
        self.assertEqual(gdrive_client._load_oauth_tokens(workspace_id=1)["email"], "ws1@example.com")

        r_priv = self.client.get("/privacy")
        self.assertEqual(r_priv.status_code, 200)
        self.assertIn("Google API Services", r_priv.get_data(as_text=True))

        r_terms = self.client.get("/terms")
        self.assertEqual(r_terms.status_code, 200)
        self.assertIn("Conditions Générales", r_terms.get_data(as_text=True))

    # --- 16. Packs A, B & C Upgrades ---
    def test_18_packs_abc_upgrades(self):
        import io
        import openpyxl
        import booking_hub
        import events_hub
        import executive_brief
        import licensing

        # A1. Event Excel Attendance + Tier breakdown export (2 sheets)
        ev = events_hub.ensure_default_event(1)
        r_exp = self.client.get(f"/api/events/{ev['id']}/export")
        self.assertEqual(r_exp.status_code, 200)
        self.assertIn("spreadsheetml", r_exp.content_type)
        wb = openpyxl.load_workbook(io.BytesIO(r_exp.data))
        self.assertIn("Liste d'Émargement", wb.sheetnames)
        self.assertIn("Répartition Tarifs", wb.sheetnames)

        # B3. Bulk assign commercial (with CSRF token)
        tok = self._get_csrf()
        with db.get_conn() as conn:
            c_row = conn.execute("SELECT id FROM contacts WHERE COALESCE(workspace_id, 1) = 1 LIMIT 1").fetchone()
        if c_row:
            r_bulk = self.client.post(
                "/api/contacts/bulk",
                json={"action": "assign", "ids": [int(c_row["id"])], "assigned_to": "Ignace"},
                headers={"X-CSRF-Token": tok},
            )
            self.assertEqual(r_bulk.status_code, 200)
            self.assertTrue(r_bulk.get_json()["ok"])

        # B4. 6-month revenue trend in /api/dashboard/executive
        r_dash = self.client.get("/api/dashboard/executive")
        self.assertEqual(r_dash.status_code, 200)
        dash_j = r_dash.get_json()
        self.assertEqual(len(dash_j["revenue_trend_6m"]), 6)

        # C1. Director WhatsApp phone config
        phone = executive_brief.set_director_wa_phone("+22890123456", 1)
        self.assertEqual(phone, "+22890123456")
        self.assertEqual(executive_brief.get_director_wa_phone(1), "+22890123456")

        # C2. Calendar .ics export for booking
        appt = booking_hub.create_appointment({
            "full_name": "Test ICS Guest",
            "phone": "+22893334455",
            "email": "ics.guest@example.com",
            "topic": "Test de niveau gratuit",
            "mode": "Présentiel",
            "appointment_date": "2099-05-15",
            "appointment_time": "10:30",
        })
        self.assertTrue(appt["ok"])
        r_ics = self.client.get(f"/api/booking/ics/{appt['booking_ref']}")
        self.assertEqual(r_ics.status_code, 200)
        self.assertIn("BEGIN:VCALENDAR", r_ics.get_data(as_text=True))
        self.assertIn("BEGIN:VEVENT", r_ics.get_data(as_text=True))

        # C3. Integrations health dashboard
        r_hlth = self.client.get("/api/admin/integrations-health")
        self.assertEqual(r_hlth.status_code, 200)
        self.assertEqual(len(r_hlth.get_json()["items"]), 6)

        # A3. Self-service /signup with valid 7-day license key + invalid key guard
        r_spage = self.client.get("/signup")
        self.assertEqual(r_spage.status_code, 200)
        r_bad = self.client.post("/api/signup", json={
            "license_key": "CHUB-INVALID-KEY",
            "company_name": "Bad Corp",
            "full_name": "Bad User",
            "username": "baduser",
            "password": "password123",
        })
        self.assertEqual(r_bad.status_code, 400)

        lic = licensing.generate_license_key("Invité VIP Lomé", plan="pro", expires_on="2099-12-31")
        r_good = self.client.post("/api/signup", json={
            "license_key": lic["license_key"],
            "company_name": "Lomé VIP Client SARL",
            "full_name": "Kodjo Client",
            "username": "kodjo_vip_test",
            "password": "password123",
        })
        self.assertEqual(r_good.status_code, 201)
        self.assertTrue(r_good.get_json()["ok"])
        with self.client.session_transaction() as sess:
            sess["workspace_id"] = 1
        with db.get_conn() as conn:
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '0')")

    # --- 19. Collaborator Tracking (?rep=), Commissions & Personalized Links ---
    def test_19_team_personalized_links_and_commissions(self):
        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # 1. Quick-add a team collaborator & verify duplicate guard
        r_add = self.client.post(
            "/api/crm/team/quick-add",
            headers=hdrs,
            json={"display_name": "Koffi Mensah", "username": "koffi_rep", "role": "commercial"},
        )
        self.assertEqual(r_add.status_code, 201)
        d_add = r_add.get_json()
        self.assertTrue(d_add["ok"])
        self.assertEqual(d_add["user"]["username"], "koffi_rep")
        self.assertIn("?rep=koffi_rep", d_add["links"]["booking"])

        r_dup = self.client.post(
            "/api/crm/team/quick-add",
            headers=hdrs,
            json={"display_name": "Koffi Bis", "username": "koffi_rep"},
        )
        self.assertEqual(r_dup.status_code, 409)

        # 2. Configure commission rate (15%)
        r_comm = self.client.post(
            "/api/crm/leaderboard/commission",
            headers=hdrs,
            json={"commission_pct": 15},
        )
        self.assertEqual(r_comm.status_code, 200)
        self.assertEqual(r_comm.get_json()["commission_pct"], 15.0)

        # 3. Create capture form & ensure VIP event exist
        import events_hub
        ev = events_hub.ensure_default_event(1)
        r_form_create = self.client.post(
            "/api/forms",
            headers=hdrs,
            json={"title": "Formation Anglais Pro Test", "slug": "anglais-pro-rep-test", "form_kind": "simple"},
        )
        self.assertIn(r_form_create.status_code, (200, 201))

        # 4. Track ?rep=koffi_rep via Booking (/rdv)
        r_rdv_get = self.client.get("/rdv?rep=koffi_rep")
        self.assertEqual(r_rdv_get.status_code, 200)
        self.assertIn('value="koffi_rep"', r_rdv_get.get_data(as_text=True))

        slots = booking_hub.get_booking_settings()["slots"]
        r_rdv_post = self.client.post(
            "/rdv?rep=koffi_rep",
            data={
                "full_name": "Ama Prospect RDV",
                "phone": "+22894112233",
                "email": "ama.rep.rdv@example.com",
                "topic": "Test de niveau gratuit",
                "mode": "Présentiel",
                "appointment_date": "2099-06-20",
                "appointment_time": slots[0],
                "rep": "koffi_rep",
            },
        )
        self.assertEqual(r_rdv_post.status_code, 200)

        # 5. Track ?rep=koffi_rep via Form (/f/<slug>)
        r_f_get = self.client.get("/f/anglais-pro-rep-test?rep=koffi_rep")
        self.assertEqual(r_f_get.status_code, 200)
        self.assertIn('value="koffi_rep"', r_f_get.get_data(as_text=True))

        r_f_post = self.client.post(
            "/f/anglais-pro-rep-test",
            data={
                "full_name": "Yao Prospect Form",
                "email": "yao.rep.form@example.com",
                "phone": "+22894223344",
                "company": "Lomé Tech",
                "rep": "koffi_rep",
            },
        )
        self.assertEqual(r_f_post.status_code, 200)

        # 6. Track ?rep=koffi_rep via VIP Event (/event/<slug>) + payment confirmation
        r_ev_get = self.client.get(f"/event/{ev['slug']}?rep=koffi_rep")
        self.assertEqual(r_ev_get.status_code, 200)
        self.assertIn('value="koffi_rep"', r_ev_get.get_data(as_text=True))

        r_ev_reg = self.client.post(
            f"/api/events/{ev['slug']}/register",
            json={
                "full_name": "Sena VIP Attendee",
                "phone": "+22894334455",
                "email": "sena.rep.vip@example.com",
                "company": "Sena Corp",
                "tshirt_size": "L",
                "payment_method": "TMoney",
                "rep": "koffi_rep",
            },
        )
        self.assertEqual(r_ev_reg.status_code, 201)
        reg_data = r_ev_reg.get_json()
        self.assertTrue(reg_data["ok"])

        r_pay = self.client.post(
            f"/api/events/registrations/{reg_data['id']}/confirm-payment",
            headers=hdrs,
            json={"payment_ref": "TM-REP-001"},
        )
        self.assertEqual(r_pay.status_code, 200)

        # 7. Verify all 3 contacts assigned & leaderboard KPIs + commission
        with db.get_conn() as conn:
            for mail in ("ama.rep.rdv@example.com", "yao.rep.form@example.com", "sena.rep.vip@example.com"):
                row = conn.execute("SELECT assigned_to FROM contacts WHERE email = ?", (mail,)).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["assigned_to"], "koffi_rep")
            reg_row = conn.execute("SELECT rep_username FROM event_registrations WHERE id = ?", (reg_data["id"],)).fetchone()
            self.assertEqual(reg_row["rep_username"], "koffi_rep")

        r_lb = self.client.get("/api/crm/leaderboard")
        self.assertEqual(r_lb.status_code, 200)
        lb = r_lb.get_json()
        self.assertEqual(lb["commission_pct"], 15.0)
        rep_entry = next((x for x in lb["leaderboard"] if x["username"] == "koffi_rep"), None)
        self.assertIsNotNone(rep_entry)
        self.assertGreaterEqual(rep_entry["leads_assigned"], 3)
        self.assertEqual(rep_entry["vip_tickets_total"], 1)
        self.assertEqual(rep_entry["vip_tickets_paid"], 1)
        self.assertGreaterEqual(rep_entry["revenue_collected"], 10000.0)
        self.assertEqual(rep_entry["commission_earned"], round(rep_entry["revenue_collected"] * 0.15, 0))
        self.assertIn("?rep=koffi_rep", rep_entry["links"]["event"])
        self.assertIn("?rep=koffi_rep", rep_entry["links"]["form"])
        self.assertIn("?rep=koffi_rep", rep_entry["links"]["booking"])
        self.assertIn("?rep=koffi_rep", rep_entry["links"]["catalog"])
        self.assertIn("?rep=koffi_rep", rep_entry["links"]["voucher"])

    # --- 20. Internal WA/Email Kit, Direct Email, Catalog (3 Poles + Books) & Scorpion 90d ---
    def test_20_direct_wa_email_catalog_and_scorpion(self):
        from unittest.mock import patch
        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # Seed a test SMTP account so direct emails & email kit can run without real network
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO smtp_accounts (label, host, port, username, password, from_name, use_tls, daily_limit, enabled, created_at)
                VALUES ('Test SMTP', 'smtp.example.com', 587, 'noreply@msf.tg', ?, 'MSF GROUP', 1, 500, 1, '2026-01-01T00:00:00')
                """,
                (db.encrypt_secret("secret123"),),
            )

        # 1. Quick-add collaborator with phone & email + send kit internally (WA + Email)
        r_add = self.client.post(
            "/api/crm/team/quick-add",
            headers=hdrs,
            json={
                "display_name": "Afi Scorpion",
                "username": "afi_scorp",
                "phone": "+22890123499",
                "email": "afi.scorp@msf.tg",
            },
        )
        self.assertEqual(r_add.status_code, 201)

        with patch("wa_client.bridge_post", return_value={"ok": True}) as mock_wa, \
             patch("campaigns._smtp_transmit") as mock_smtp:
            r_kit = self.client.post(
                "/api/crm/team/afi_scorp/send-kit",
                headers=hdrs,
                json={"channel": "both"},
            )
            self.assertEqual(r_kit.status_code, 200)
            self.assertTrue(r_kit.get_json()["ok"])
            self.assertTrue(mock_wa.called)
            self.assertTrue(mock_smtp.called)
            self.assertIn("?rep=afi_scorp", mock_wa.call_args[0][1]["text"])

            # 2. Direct 1-to-1 Email endpoint
            db.upsert_contacts(
                records=[{"email": "direct.prospect@example.com", "full_name": "Direct Prospect", "phone": "+22891000011"}],
                source_type="manual",
                source_name="test20",
            )
            with db.get_conn() as conn:
                cid = conn.execute("SELECT id FROM contacts WHERE email = 'direct.prospect@example.com'").fetchone()["id"]
            r_em = self.client.post(
                "/api/email/send-direct",
                headers=hdrs,
                json={
                    "to_email": "direct.prospect@example.com",
                    "subject": "Votre E-Book MSF GROUP",
                    "body": "Bonjour {prenom}, voici les détails.",
                    "contact_id": cid,
                },
            )
            self.assertEqual(r_em.status_code, 200)
            self.assertTrue(r_em.get_json()["ok"])

            # 2b. Explicit SMTP sender account selection in /api/email/send-direct
            with db.get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO smtp_accounts (label, host, port, username, password, from_name, use_tls, daily_limit, enabled, created_at)
                    VALUES ('Second SMTP', 'smtp.example.com', 587, 'sales@msf.tg', ?, 'MSF Sales', 1, 500, 1, '2026-01-01T00:00:00')
                    """,
                    (db.encrypt_secret("secret456"),),
                )
                smtp2_id = conn.execute("SELECT id FROM smtp_accounts WHERE username = 'sales@msf.tg'").fetchone()["id"]
            r_em2 = self.client.post(
                "/api/email/send-direct",
                headers=hdrs,
                json={
                    "to_email": "direct.prospect@example.com",
                    "subject": "Choix expéditeur",
                    "body": "Test choix SMTP.",
                    "contact_id": cid,
                    "smtp_account_id": smtp2_id,
                },
            )
            self.assertEqual(r_em2.status_code, 200)
            self.assertEqual(r_em2.get_json()["from_email"], "sales@msf.tg")

            # 2c. Targeted WhatsApp Broadcast preview, explicit selection, exclusions & manual phones
            import wa_broadcast
            db.upsert_contacts(
                records=[
                    {"email": "bc1@example.com", "full_name": "Koffi BroadcastOne", "phone": "+22890111222", "company": "AlphaTech"},
                    {"email": "bc2@example.com", "full_name": "Ama BroadcastTwo", "phone": "+22890333444", "company": "BetaSARL"},
                ],
                source_type="manual",
                source_name="test20",
                extra_tag="BC_TEST",
            )
            r_prev = self.client.post(
                "/api/wa/broadcasts/preview",
                headers=hdrs,
                json={"tag": "BC_TEST", "search": "AlphaTech", "limit": 10},
            )
            self.assertEqual(r_prev.status_code, 200)
            prev_data = r_prev.get_json()
            self.assertEqual(prev_data["count"], 1)
            self.assertEqual(prev_data["items"][0]["full_name"], "Koffi BroadcastOne")

            aud_full = wa_broadcast.query_audience({"tag": "BC_TEST", "limit": 10})
            self.assertEqual(len(aud_full), 2)
            koffi_id = next(x["id"] for x in aud_full if "BroadcastOne" in x["full_name"])
            ama_id = next(x["id"] for x in aud_full if "BroadcastTwo" in x["full_name"])
            aud_excl = wa_broadcast.query_audience({"tag": "BC_TEST", "excluded_contact_ids": [ama_id]})
            self.assertEqual([x["id"] for x in aud_excl], [koffi_id])

            aud_sel = wa_broadcast.query_audience({
                "selected_contact_ids": [koffi_id],
                "manual_phones": ["Invité Manuel;+22890555666"],
            })
            self.assertEqual(len(aud_sel), 2)
            self.assertEqual(aud_sel[1]["full_name"], "Invité Manuel")

            with patch("wa_client.bridge_get", return_value={"state": "connected"}):
                r_bc = self.client.post(
                    "/api/wa/broadcasts",
                    headers=hdrs,
                    json={
                        "name": "Campagne Cible Test",
                        "message_tpl": "Bonjour {prenom}",
                        "filters": {"selected_contact_ids": [koffi_id], "manual_phones": ["+22890555666"]},
                        "delay_min_sec": 8,
                        "delay_max_sec": 8,
                    },
                )
            self.assertEqual(r_bc.status_code, 200)
            bid = r_bc.get_json()["broadcast_id"]
            self.assertEqual(r_bc.get_json()["total_count"], 2)
            self.client.post(f"/api/wa/broadcasts/{bid}/stop", headers=hdrs)
            r_recs = self.client.get(f"/api/wa/broadcasts/{bid}/recipients")
            self.assertEqual(r_recs.status_code, 200)
            self.assertEqual(len(r_recs.get_json()["items"]), 2)

        # 3. Official Catalog (3 Poles + Electronic & Physical Books) & Paid Fulfillment
        r_cat_pub = self.client.get("/catalogue?rep=afi_scorp")
        self.assertEqual(r_cat_pub.status_code, 200)
        self.assertIn("E-Book PDF", r_cat_pub.get_data(as_text=True))

        r_items = self.client.get("/api/catalog/items")
        self.assertEqual(r_items.status_code, 200)
        items = r_items.get_json()["items"]
        cats = {it["category"] for it in items}
        self.assertTrue({"book_ebook", "book_physical", "pole_1", "pole_2", "pole_3"}.issubset(cats))
        ebook_item = next(it for it in items if it["item_format"] == "ebook")

        # 3b. Full edit of catalog item (title, subtitle, description, price, category, featured, is_active, upload-image)
        r_new = self.client.post(
            "/api/catalog/items",
            headers=hdrs,
            json={"title": "Service Test Boutique", "category": "pole_1", "price": 12000, "description": "Desc init"},
        )
        self.assertEqual(r_new.status_code, 201)
        edit_id = r_new.get_json()["item"]["id"]
        r_upd = self.client.put(
            f"/api/catalog/items/{edit_id}",
            headers=hdrs,
            json={
                "title": "Service Modifié IA Pro",
                "subtitle": "Sous-titre exclusif",
                "description": "Description complète mise à jour",
                "price": 19500,
                "category": "pole_2",
                "featured": 1,
                "is_active": 0,
            },
        )
        self.assertEqual(r_upd.status_code, 200)
        upd_it = r_upd.get_json()["item"]
        self.assertEqual(upd_it["title"], "Service Modifié IA Pro")
        self.assertEqual(upd_it["subtitle"], "Sous-titre exclusif")
        self.assertEqual(upd_it["price"], 19500.0)
        self.assertEqual(upd_it["category"], "pole_2")
        self.assertEqual(upd_it["featured"], 1)
        self.assertEqual(upd_it["is_active"], 0)
        self.assertNotIn("Service Modifié IA Pro", self.client.get("/catalogue").get_data(as_text=True))

        r_show = self.client.put(
            f"/api/catalog/items/{edit_id}",
            headers=hdrs,
            json={"is_active": 1},
        )
        self.assertEqual(r_show.status_code, 200)
        pub_html = self.client.get("/catalogue").get_data(as_text=True)
        self.assertIn("Service Modifié IA Pro", pub_html)
        self.assertIn("19 500", pub_html)

        import io
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        r_img = self.client.post(
            f"/api/catalog/items/{edit_id}/upload-image",
            headers=hdrs,
            data={"file": (io.BytesIO(png_bytes), "flyer_test.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_img.status_code, 200)
        img_url = r_img.get_json()["image_url"]
        self.assertTrue(img_url.startswith("/uploads/"))
        self.assertEqual(self.client.get(img_url).status_code, 200)
        self.client.delete(f"/api/catalog/items/{edit_id}", headers=hdrs)

        with patch("wa_client.is_bridge_alive", return_value=False), \
             patch("campaigns._smtp_transmit"):
            r_ord = self.client.post(
                "/api/catalog/order",
                json={
                    "item_id": ebook_item["id"],
                    "customer_name": "Kossi Acheteur",
                    "customer_phone": "+22894556677",
                    "customer_email": "kossi.ebook@example.com",
                    "quantity": 1,
                    "payment_method": "TMoney",
                    "rep": "afi_scorp",
                },
            )
            self.assertEqual(r_ord.status_code, 201)
            ord_id = r_ord.get_json()["id"]

            r_pay_ord = self.client.post(
                f"/api/catalog/orders/{ord_id}/confirm-payment",
                headers=hdrs,
                json={"payment_ref": "TM-CAT-99"},
            )
            self.assertEqual(r_pay_ord.status_code, 200)
            dl_tok = r_pay_ord.get_json()["download_token"]
            self.assertTrue(bool(dl_tok))

            r_dl = self.client.get(f"/catalogue/download/{dl_tok}")
            self.assertEqual(r_dl.status_code, 200)

        # 4. Scorpion 90-Day Strategy: 15,000 FCFA Voucher, Check-In & 1-3-7 Follow-Up
        r_gen = self.client.post(
            "/api/scorpion/vouchers/generate",
            headers=hdrs,
            json={"channel_tag": "ZED-01", "count": 1, "rep_username": "afi_scorp"},
        )
        self.assertEqual(r_gen.status_code, 201)
        v_code = r_gen.get_json()["created"][0]["code"]
        v_id = r_gen.get_json()["created"][0]["id"]

        r_bon_get = self.client.get(f"/bon/{v_code}?rep=afi_scorp")
        self.assertEqual(r_bon_get.status_code, 200)
        self.assertIn("15 000 FCFA", r_bon_get.get_data(as_text=True))

        with patch("wa_client.is_bridge_alive", return_value=False):
            r_claim = self.client.post(
                "/api/scorpion/claim",
                json={
                    "code": v_code,
                    "holder_name": "Kodjo Zémidjan Lead",
                    "holder_phone": "+22894889900",
                    "holder_email": "kodjo.zed@example.com",
                    "rep": "afi_scorp",
                },
            )
        self.assertEqual(r_claim.status_code, 201)
        v_cid = r_claim.get_json()["voucher"]["contact_id"]

        r_chk = self.client.post(
            f"/api/scorpion/vouchers/{v_id}/checkin",
            headers=hdrs,
            json={"send_bonus_data": True},
        )
        self.assertEqual(r_chk.status_code, 200)
        self.assertEqual(r_chk.get_json()["voucher"]["status"], "checked_in")
        self.assertEqual(r_chk.get_json()["voucher"]["bonus_data_sent"], 1)

        with patch("wa_client.bridge_post", return_value={"ok": True}):
            r_fu = self.client.post(
                "/api/scorpion/followup/send",
                headers=hdrs,
                json={"contact_id": v_cid, "stage": "j1", "channel": "whatsapp"},
            )
            self.assertEqual(r_fu.status_code, 200)

        r_sc_dash = self.client.get("/api/scorpion/dashboard")
        self.assertEqual(r_sc_dash.status_code, 200)
        self.assertGreaterEqual(r_sc_dash.get_json()["kpis"]["vouchers_checked"], 1)

    # --- 21. E-Book PDF Upload/Download, Physical Delivery, Scorpion Print/Batch & Team Edit ---
    def test_21_hardening_ebooks_delivery_scorpion_print_and_batch(self):
        import io
        from unittest.mock import patch
        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # 1. Real E-Book PDF upload & attachment download
        r_items = self.client.get("/api/catalog/items")
        items = r_items.get_json()["items"]
        ebook = next(it for it in items if it["item_format"] == "ebook")
        phys_book = next(it for it in items if it["item_format"] == "physical_book")

        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
        r_up = self.client.post(
            f"/api/catalog/items/{ebook['id']}/upload-pdf",
            headers=hdrs,
            data={"file": (io.BytesIO(pdf_bytes), "guide_msf.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_up.status_code, 200)
        self.assertTrue(r_up.get_json()["delivery_url"].startswith("local:"))

        with patch("wa_client.is_bridge_alive", return_value=False), \
             patch("campaigns._smtp_transmit"):
            r_ord_pdf = self.client.post(
                "/api/catalog/order",
                json={
                    "item_id": ebook["id"],
                    "customer_name": "Ebook PDF Client",
                    "customer_phone": "+22894600001",
                    "customer_email": "pdf.buyer@example.com",
                    "quantity": 1,
                },
            )
            self.assertEqual(r_ord_pdf.status_code, 201)
            r_pay_pdf = self.client.post(
                f"/api/catalog/orders/{r_ord_pdf.get_json()['id']}/confirm-payment",
                headers=hdrs,
                json={},
            )
            self.assertEqual(r_pay_pdf.status_code, 200)
            dl_tok = r_pay_pdf.get_json()["download_token"]
            dl_url = r_pay_pdf.get_json()["download_url"]
            self.assertNotIn("local:", dl_url)

            r_dl = self.client.get(f"/catalogue/download/{dl_tok}")
            self.assertEqual(r_dl.status_code, 200)
            self.assertIn(b"%PDF-1.4", r_dl.data)
            r_dl.close()

            # 2. Physical book order -> confirm payment -> mark delivered
            r_ord_phys = self.client.post(
                "/api/catalog/order",
                json={
                    "item_id": phys_book["id"],
                    "customer_name": "Livre Papier Client",
                    "customer_phone": "+22894600002",
                    "delivery_address": "Avédji Léo 2000",
                    "quantity": 2,
                },
            )
            self.assertEqual(r_ord_phys.status_code, 201)
            phys_oid = r_ord_phys.get_json()["id"]
            self.assertEqual(
                self.client.post(f"/api/catalog/orders/{phys_oid}/confirm-payment", headers=hdrs, json={}).status_code,
                200,
            )
            r_deliv = self.client.post(f"/api/catalog/orders/{phys_oid}/mark-delivered", headers=hdrs, json={})
            self.assertEqual(r_deliv.status_code, 200)
            self.assertEqual(r_deliv.get_json()["status"], "delivered")

        # 3. Scorpion Print A4, Check-In by code & Batch 1-3-7
        r_gen = self.client.post(
            "/api/scorpion/vouchers/generate",
            headers=hdrs,
            json={"channel_tag": "ECOLE", "count": 2, "rep_username": "afi_scorp"},
        )
        self.assertEqual(r_gen.status_code, 201)
        code = r_gen.get_json()["created"][0]["code"]

        r_print = self.client.get("/scorpion/vouchers/print?channel=ECOLE")
        self.assertEqual(r_print.status_code, 200)
        self.assertIn(code, r_print.get_data(as_text=True))

        r_chk_code = self.client.post(
            "/api/scorpion/vouchers/checkin-by-code",
            headers=hdrs,
            json={"code": code, "send_bonus_data": True},
        )
        self.assertEqual(r_chk_code.status_code, 200)
        self.assertEqual(r_chk_code.get_json()["voucher"]["status"], "checked_in")

        with patch("wa_client.bridge_post", return_value={"ok": True}):
            r_batch = self.client.post(
                "/api/scorpion/followup/batch",
                headers=hdrs,
                json={"channel": "whatsapp", "max_count": 3},
            )
            self.assertEqual(r_batch.status_code, 200)
            self.assertGreaterEqual(r_batch.get_json()["sent"], 1)

        # 4. Update collaborator contact info
        r_upd = self.client.post(
            "/api/crm/team/afi_scorp/contact",
            headers=hdrs,
            json={"phone": "+22890123400", "email": "afi.updated@msf.tg"},
        )
        self.assertEqual(r_upd.status_code, 200)
        self.assertEqual(r_upd.get_json()["email"], "afi.updated@msf.tg")

    # --- 22. Packs A, B, C Growth Suite (Rep Portal, Payouts, Quiz, Multi-Cart, Certs, B2B, Autopilot) ---
    def test_22_packs_abc_growth_suite(self):
        from unittest.mock import patch
        import growth_pack
        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # Pack A: Rep mobile portal & commission payouts
        tok = growth_pack.make_rep_portal_token("afi_scorp", 1)
        self.assertEqual(self.client.get(f"/mon-equipe/{tok}").status_code, 200)
        self.assertEqual(self.client.get("/mon-equipe/1.afi_scorp.badsignature").status_code, 403)

        r_cs = self.client.get("/api/growth/commissions")
        self.assertEqual(r_cs.status_code, 200)
        self.assertIn("balances", r_cs.get_json())

        r_pay_rep = self.client.post(
            "/api/growth/commissions/payout",
            headers=hdrs,
            json={"payee_type": "rep", "payee_key": "afi_scorp", "payee_name": "Afi Scorpion", "amount": 500, "payment_method": "TMoney"},
        )
        self.assertEqual(r_pay_rep.status_code, 201)

        # Pack B1: 5-min placement quiz & CRM auto-attribution
        self.assertEqual(self.client.get("/test-niveau?rep=afi_scorp").status_code, 200)
        with patch("wa_client.is_bridge_alive", return_value=False):
            r_qz = self.client.post(
                "/api/placement-test",
                json={
                    "full_name": "Yawa Quiz Lead",
                    "phone": "+22894990011",
                    "email": "yawa.quiz@example.com",
                    "rep": "afi_scorp",
                    "answers": {"q1": 2, "q2": 1, "q3": 2, "q4": 0, "q5": 2, "q6": 1, "q7": 3, "q8": 1, "q9": 1, "q10": 1},
                },
            )
        self.assertEqual(r_qz.status_code, 201)
        self.assertEqual(r_qz.get_json()["english_score"], 6)
        self.assertIn("C1", r_qz.get_json()["english_level"])
        self.assertGreaterEqual(len(self.client.get("/api/growth/placement-tests").get_json()["items"]), 1)

        # Pack B2: Multi-item cart + 15,000 FCFA voucher redemption
        r_vgen = self.client.post(
            "/api/scorpion/vouchers/generate",
            headers=hdrs,
            json={"channel_tag": "CENTRE", "count": 1, "rep_username": "afi_scorp"},
        )
        v_code = r_vgen.get_json()["created"][0]["code"]
        r_val = self.client.post("/api/catalog/validate-voucher", json={"code": v_code})
        self.assertEqual(r_val.status_code, 200)
        self.assertEqual(r_val.get_json()["value_amount"], 15000.0)

        items = self.client.get("/api/catalog/items").get_json()["items"]
        ebook = next(it for it in items if it["item_format"] == "ebook")
        pole1 = next(it for it in items if it["category"] == "pole_1")
        with patch("wa_client.is_bridge_alive", return_value=False):
            r_cart = self.client.post(
                "/api/catalog/order",
                json={
                    "items": [{"item_id": ebook["id"], "quantity": 1}, {"item_id": pole1["id"], "quantity": 1}],
                    "customer_name": "Multi Cart Buyer",
                    "customer_phone": "+22894990022",
                    "voucher_code": v_code,
                    "rep": "afi_scorp",
                },
            )
        self.assertEqual(r_cart.status_code, 201)
        cart_d = r_cart.get_json()
        self.assertEqual(cart_d["discount_amount"], 15000.0)
        self.assertEqual(cart_d["total_amount"], max(0.0, float(ebook["price"]) + float(pole1["price"]) - 15000.0))
        self.assertEqual(self.client.post("/api/catalog/validate-voucher", json={"code": v_code}).status_code, 404)

        # Pack B3: Official QR Certificates + verification page
        with patch("wa_client.is_bridge_alive", return_value=False), \
             patch("campaigns._smtp_transmit"):
            r_cert = self.client.post(
                "/api/growth/certificates",
                headers=hdrs,
                json={
                    "student_name": "Koffi Certifié",
                    "student_phone": "+22894990033",
                    "student_email": "koffi.cert@example.com",
                    "program_title": "Programme Python & IA Appliquée",
                    "grade": "Très Bien",
                },
            )
        self.assertEqual(r_cert.status_code, 201)
        cert_code = r_cert.get_json()["certificate"]["cert_code"]
        self.assertEqual(self.client.get(f"/certificat/{cert_code}").status_code, 200)
        r_ver = self.client.get(f"/verifier/{cert_code}")
        self.assertEqual(r_ver.status_code, 200)
        self.assertIn("Koffi Certifié", r_ver.get_data(as_text=True))

        # Pack C: B2B Partners (10 Schools / 20 PME / Assos) + Autopilot + Weekly Brief
        r_b1 = self.client.post(
            "/api/growth/partners",
            headers=hdrs,
            json={"partner_type": "ecole", "org_name": "Lycée Avédji", "contact_name": "M. Le Proviseur", "stage": "atelier_audit", "leads_collected": 35},
        )
        self.assertEqual(r_b1.status_code, 201)
        pid = r_b1.get_json()["item"]["id"]
        self.assertEqual(self.client.put(f"/api/growth/partners/{pid}", headers=hdrs, json={"stage": "signe", "leads_collected": 42}).status_code, 200)
        b2b_sum = self.client.get("/api/growth/partners").get_json()["summary"]
        self.assertGreaterEqual(b2b_sum["ecoles"], 1)
        self.assertGreaterEqual(b2b_sum["signed"], 1)

        r_ap = self.client.post(
            "/api/growth/autopilot",
            headers=hdrs,
            json={"auto_137": True, "auto_sat_remind": True, "auto_weekly_brief": True, "director_email": "dg@msf.tg"},
        )
        self.assertEqual(r_ap.status_code, 200)
        self.assertTrue(r_ap.get_json()["auto_weekly_brief"])

        with patch("wa_client.bridge_post", return_value={"ok": True}), \
             patch("campaigns._smtp_transmit"):
            r_wb = self.client.post("/api/growth/weekly-brief/send", headers=hdrs, json={})
            self.assertEqual(r_wb.status_code, 200)
            self.assertTrue(r_wb.get_json()["email_sent"])

    # --- 23. Hardened Auto-Merge All (Phone/Email/Name + Sequence Collision) & CSRF Refresh ---
    def test_23_auto_merge_all_and_csrf_refresh(self):
        r_csrf = self.client.get("/api/csrf")
        self.assertEqual(r_csrf.status_code, 200)
        tok = r_csrf.get_json().get("csrf_token")
        self.assertTrue(bool(tok))
        hdrs = {"X-CSRF-Token": tok}

        now = "2026-11-30T10:00:00"
        with db.get_conn() as conn:
            c1 = conn.execute(
                "INSERT INTO contacts (email, full_name, phone, tags, notes, workspace_id, created_at, updated_at) VALUES (?, ?, ?, 'A', '', 1, ?, ?)",
                ("dup.ph.1@example.com", "Koffi Merge", "+22897112233", now, now),
            ).lastrowid
            c2 = conn.execute(
                "INSERT INTO contacts (email, full_name, phone, tags, notes, workspace_id, created_at, updated_at) VALUES (?, ?, ?, 'B', '', 1, ?, ?)",
                ("dup.ph.2@example.com", "", "97112233", now, now),
            ).lastrowid
            seq_id = conn.execute(
                "INSERT INTO sequences (name, status, workspace_id, created_at) VALUES ('SeqMergeTest', 'draft', 1, ?)",
                (now,),
            ).lastrowid
            conn.execute(
                "INSERT INTO sequence_enrollments (sequence_id, contact_id, current_step, state, next_send_at, enrolled_at) VALUES (?, ?, 0, 'active', ?, ?)",
                (seq_id, c1, now, now),
            )
            conn.execute(
                "INSERT INTO sequence_enrollments (sequence_id, contact_id, current_step, state, next_send_at, enrolled_at) VALUES (?, ?, 0, 'active', ?, ?)",
                (seq_id, c2, now, now),
            )
            conn.execute(
                "INSERT INTO contacts (email, full_name, phone, tags, notes, workspace_id, created_at, updated_at) VALUES (?, ?, '', '', '', 1, ?, ?)",
                ("namedup1@example.com", "Kodjo Homonyme", now, now),
            )
            conn.execute(
                "INSERT INTO contacts (email, full_name, phone, tags, notes, workspace_id, created_at, updated_at) VALUES (?, ?, '', '', '', 1, ?, ?)",
                ("namedup2@example.com", "Kodjo Homonyme", now, now),
            )

        r_all = self.client.post(
            "/api/quality/auto-merge-all",
            headers=hdrs,
            json={"kinds": ["phone", "email_norm", "name"]},
        )
        self.assertEqual(r_all.status_code, 200)
        d = r_all.get_json()
        self.assertTrue(d["ok"])
        self.assertGreaterEqual(d["merged_groups"], 2)
        self.assertGreaterEqual(d["merged_contacts"], 2)
        self.assertEqual(d["errors"], [])

    # --- 24. CRM & Croissance : 5 Fonctions Closing & Growth Hub ---
    def test_24_growth_and_closing_5_features(self):
        from datetime import datetime, timedelta
        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        now = datetime.now().isoformat(timespec="seconds")
        old_ts = (datetime.now() - timedelta(days=15)).isoformat(timespec="seconds")

        with db.get_conn() as conn:
            c_dial = conn.execute(
                """
                INSERT INTO contacts
                (email, full_name, phone, tags, status, lead_score, source_type, last_contacted_at, workspace_id, created_at, updated_at)
                VALUES ('dialer.prospect@example.com', 'Abla Dialer', '+22890112233', 'ENQUETTE, Anglais', 'new', 70, 'whatsapp', '', 1, ?, ?)
                """,
                (now, now),
            ).lastrowid
            c_stale = conn.execute(
                """
                INSERT INTO contacts
                (email, full_name, phone, tags, status, lead_score, deal_value, source_type, last_contacted_at, workspace_id, created_at, updated_at)
                VALUES ('stale.hot@example.com', 'Komlan Dormant', '+22890223344', 'ENQUETTE', 'followup', 85, 30000, 'form', ?, 1, ?, ?)
                """,
                (old_ts, old_ts, old_ts),
            ).lastrowid
            c_client = conn.execute(
                """
                INSERT INTO contacts
                (email, full_name, phone, tags, status, lead_score, source_type, workspace_id, created_at, updated_at)
                VALUES ('ambassador.client@example.com', 'Yawa Ambassadrice', '+22890334455', 'Client, Anglais', 'client', 100, 'manual', 1, ?, ?)
                """,
                (now, now),
            ).lastrowid
            conn.execute(
                """
                INSERT INTO student_payments
                (receipt_num, contact_id, student_name, student_phone, course_name, total_fee, amount_paid, payment_method, workspace_id, paid_at, created_at)
                VALUES ('REC-GR-001', ?, 'Yawa Ambassadrice', '+22890334455', 'Anglais Pratique', 30000, 30000, 'TMoney', 1, ?, ?)
                """,
                (c_client, now[:10], now),
            )
            conn.execute(
                """
                INSERT INTO quotes
                (quote_num, doc_type, contact_id, client_name, client_phone, client_email, title, total_amount, status, workspace_id, created_at)
                VALUES ('DEV-GR-001', 'devis', ?, 'Komlan Dormant', '+22890223344', 'stale.hot@example.com', 'Formation Pro Anglais', 45000, 'sent', 1, ?)
                """,
                (c_stale, now),
            )
            conn.execute(
                """
                INSERT INTO privilege_vouchers
                (code, workspace_id, holder_name, holder_phone, interest_pole, value_amount, status, expires_at, contact_id, created_at)
                VALUES ('VIP-GR-15K', 1, 'Komlan Dormant', '+22890223344', 'Bootcamp IA', 15000, 'issued', '2026-12-31', ?, ?)
                """,
                (c_stale, now),
            )

        # 1. Power Dialer queue + outcome ('interested' creates task, 'won' marks client 100)
        r_q = self.client.get("/api/growth/dialer/queue?tag=ENQUETTE&only_with_phone=1")
        self.assertEqual(r_q.status_code, 200)
        q_items = r_q.get_json()["items"]
        self.assertTrue(any(i["id"] == c_dial for i in q_items))

        r_out = self.client.post(
            "/api/growth/dialer/outcome",
            headers=hdrs,
            json={"contact_id": c_dial, "outcome": "interested", "note": "Veut démarrer samedi", "next_followup_days": 2},
        )
        self.assertEqual(r_out.status_code, 200)
        d_out = r_out.get_json()
        self.assertTrue(d_out["ok"])
        self.assertEqual(d_out["contact"]["status"], "followup")
        self.assertEqual(d_out["contact"]["lead_score"], 85)
        self.assertIsNotNone(d_out["task_created"])

        r_won = self.client.post(
            "/api/growth/dialer/outcome",
            headers=hdrs,
            json={"contact_id": c_dial, "outcome": "won", "note": "Payé comptant"},
        )
        self.assertEqual(r_won.status_code, 200)
        self.assertEqual(r_won.get_json()["contact"]["status"], "client")
        self.assertEqual(r_won.get_json()["contact"]["lead_score"], 100)

        # 2. Funnel & ROI par source / tag
        r_fn = self.client.get("/api/growth/funnel-roi")
        self.assertEqual(r_fn.status_code, 200)
        fn_data = r_fn.get_json()
        self.assertGreaterEqual(fn_data["funnel"]["leads"], 3)
        self.assertGreaterEqual(fn_data["funnel"]["revenue"], 30000)
        self.assertTrue(any(s["label"] == "manual" and s["revenue"] >= 30000 for s in fn_data["by_source"]))
        self.assertTrue(any(t["label"] == "Anglais" and t["revenue"] >= 30000 for t in fn_data["by_tag"]))

        # 3. Radar de réactivation (argent qui dort)
        r_re = self.client.get("/api/growth/reactivation?stale_days=7")
        self.assertEqual(r_re.status_code, 200)
        re_data = r_re.get_json()
        self.assertGreater(re_data["summary"]["potential_fcfa"], 0)
        self.assertTrue(any("DEV-GR-001" in u["label"] for u in re_data["unpaid_items"]))
        self.assertTrue(any(s["contact_id"] == c_stale for s in re_data["stale_hot_leads"]))
        self.assertTrue(any(u["contact_id"] == c_client for u in re_data["upsell_candidates"]))
        self.assertTrue(any(v["code"] == "VIP-GR-15K" for v in re_data["expiring_vouchers"]))

        # 4. Hub Parrainage & Ambassadeurs
        r_amb = self.client.post(
            "/api/growth/referrals/ambassador",
            headers=hdrs,
            json={"contact_id": c_client},
        )
        self.assertEqual(r_amb.status_code, 200)
        ref_code = r_amb.get_json()["referral_code"]
        self.assertTrue(ref_code.startswith("VIP"))
        self.assertIn(f"?ref={ref_code}", r_amb.get_json()["bootcamp_url"])

        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO contacts
                (email, full_name, phone, status, referred_by, workspace_id, created_at, updated_at)
                VALUES ('filleul.test@example.com', 'Edem Filleul', '+22890445566', 'client', ?, 1, ?, ?)
                """,
                (ref_code, now, now),
            )

        r_rw = self.client.post(
            "/api/growth/referrals/reward",
            headers=hdrs,
            json={"contact_id": c_client, "reward_label": "Commission Bootcamp", "amount": 5000},
        )
        self.assertEqual(r_rw.status_code, 201)

        r_ref_hub = self.client.get("/api/growth/referrals")
        self.assertEqual(r_ref_hub.status_code, 200)
        hub = r_ref_hub.get_json()
        self.assertGreaterEqual(hub["summary"]["total_referrals"], 1)
        self.assertGreaterEqual(hub["summary"]["converted_referrals"], 1)
        amb_row = next(a for a in hub["ambassadors"] if a["contact_id"] == c_client)
        self.assertEqual(amb_row["rewards_amount"], 5000)

        # 5. Playbook Closing & Objections + A/B Tracker
        r_pbs = self.client.get("/api/growth/playbooks")
        self.assertEqual(r_pbs.status_code, 200)
        self.assertGreaterEqual(len(r_pbs.get_json()["items"]), 6)

        r_pb_new = self.client.post(
            "/api/growth/playbooks",
            headers=hdrs,
            json={
                "category": "objection",
                "title": "Test Objection A/B",
                "objection_trigger": "trop loin",
                "script_a": "Option présentiel ou visio Live {prenom}.",
                "script_b": "Nous avons aussi une session 100% en ligne {prenom} !",
            },
        )
        self.assertEqual(r_pb_new.status_code, 201)
        pid = r_pb_new.get_json()["item"]["id"]

        for _ in range(3):
            self.client.post(f"/api/growth/playbooks/{pid}/track", headers=hdrs, json={"variant": "B", "metric": "sent"})
        self.client.post(f"/api/growth/playbooks/{pid}/track", headers=hdrs, json={"variant": "B", "metric": "win"})
        for _ in range(3):
            self.client.post(f"/api/growth/playbooks/{pid}/track", headers=hdrs, json={"variant": "A", "metric": "sent"})

        r_pbs_after = self.client.get("/api/growth/playbooks")
        pb_item = next(p for p in r_pbs_after.get_json()["items"] if p["id"] == pid)
        self.assertEqual(pb_item["winner"], "B")
        self.assertEqual(pb_item["b_wins"], 1)

        r_pb_del = self.client.delete(f"/api/growth/playbooks/{pid}", headers=hdrs)
        self.assertEqual(r_pb_del.status_code, 200)

    # --- 25. Pilotage : Salle CODIR 3D & Plan d'Action Stratégique ---
    def test_25_codir_3d_strategic_plan(self):
        import io
        import openpyxl

        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # 1. Seeded CODIR state (strategy, pillars, live KPIs, actions, seats)
        r_st = self.client.get("/api/codir/state")
        self.assertEqual(r_st.status_code, 200)
        st = r_st.get_json()
        self.assertIn("MSF", st["strategy"]["title"])
        self.assertGreaterEqual(len(st["pillars"]), 4)
        self.assertGreaterEqual(len(st["kpis"]), 6)
        self.assertGreaterEqual(len(st["actions"]), 8)
        self.assertGreaterEqual(len(st["seats"]), 5)

        # 2. Update Strategy
        r_up = self.client.put(
            "/api/codir/strategy",
            headers=hdrs,
            json={
                "title": "Plan Stratégique CODIR 2027 Test",
                "period_label": "T1 2027",
                "global_objective": "Doubler le CA mensuel et lancer 3 nouvelles cohortes IA.",
                "vision": "Excellence pédagogique et digitale",
                "revenue_target": 5000000,
                "clients_target": 200,
            },
        )
        self.assertEqual(r_up.status_code, 200)
        self.assertEqual(r_up.get_json()["strategy"]["clients_target"], 200)

        # 3. CRUD Pillar, KPI, Action, Seat
        r_p = self.client.post(
            "/api/codir/pillars",
            headers=hdrs,
            json={"code": "S5", "title": "Expansion Togo", "owner_name": "DG", "progress": 20},
        )
        self.assertEqual(r_p.status_code, 201)
        pid = r_p.get_json()["item"]["id"]

        r_k = self.client.post(
            "/api/codir/kpis",
            headers=hdrs,
            json={"pillar_code": "S5", "name": "Partenaires Kara", "current_value": 3, "target_value": 10, "unit": "écoles"},
        )
        self.assertEqual(r_k.status_code, 201)
        kid = r_k.get_json()["item"]["id"]

        r_a = self.client.post(
            "/api/codir/actions",
            headers=hdrs,
            json={"pillar_code": "S5", "title": "Mission prospection Kara", "owner_name": "DG", "priority": "high", "progress": 50},
        )
        self.assertEqual(r_a.status_code, 201)
        aid = r_a.get_json()["item"]["id"]

        r_s = self.client.post(
            "/api/codir/seats",
            headers=hdrs,
            json={"display_name": "Koffi Ops", "job_title": "Chef Projet", "department": "Opérations", "suit_color": "#0e89ab"},
        )
        self.assertEqual(r_s.status_code, 201)
        sid = r_s.get_json()["item"]["id"]

        # 4. View & Download Strategic Plan HTML + Excel XLSX
        r_html = self.client.get("/codir/plan-strategique")
        self.assertEqual(r_html.status_code, 200)
        html_txt = r_html.get_data(as_text=True)
        self.assertIn("Plan Stratégique CODIR 2027 Test", html_txt)
        self.assertIn("Partenaires Kara", html_txt)
        self.assertIn("Mission prospection Kara", html_txt)
        self.assertIn("Koffi Ops", html_txt)

        r_dl = self.client.get("/codir/plan-strategique?download=1")
        self.assertEqual(r_dl.status_code, 200)
        self.assertIn("attachment", r_dl.headers.get("Content-Disposition", ""))

        r_xlsx = self.client.get("/api/codir/export-xlsx")
        self.assertEqual(r_xlsx.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.data))
        self.assertIn("Objectif & KPIs", wb.sheetnames)
        self.assertIn("Stratégies", wb.sheetnames)
        self.assertIn("Plan d'Action", wb.sheetnames)
        r_xlsx.close()

        # 5. Cleanup created items
        self.assertEqual(self.client.delete(f"/api/codir/actions/{aid}", headers=hdrs).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/codir/kpis/{kid}", headers=hdrs).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/codir/pillars/{pid}", headers=hdrs).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/codir/seats/{sid}", headers=hdrs).status_code, 200)

    # --- 26. Pilotage Direction & Stratégie : 5 Modules Exécutifs ---
    def test_26_pilotage_5_executive_modules(self):
        import io
        import openpyxl
        from unittest.mock import patch

        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # 1. Trésorerie & P&L + Dépense + Excel Export
        r_exp = self.client.post(
            "/api/pilotage/expenses",
            headers=hdrs,
            json={
                "expense_date": "2026-12-02",
                "category": "Publicité & Acquisition",
                "program_tag": "Bootcamp IA & Anglais",
                "label": "Test Ads Bootcamp",
                "amount": 35000,
                "payment_method": "TMoney",
                "is_recurring": False,
            },
        )
        self.assertEqual(r_exp.status_code, 201)
        eid = r_exp.get_json()["item"]["id"]

        r_pnl = self.client.get("/api/pilotage/pnl")
        self.assertEqual(r_pnl.status_code, 200)
        pnl = r_pnl.get_json()
        self.assertGreaterEqual(pnl["summary"]["total_expenses"], 35000)
        self.assertEqual(len(pnl["cashflow_forecast"]), 3)

        r_xlsx = self.client.get("/api/pilotage/pnl/export-xlsx")
        self.assertEqual(r_xlsx.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.data))
        self.assertIn("Synthèse P&L", wb.sheetnames)
        self.assertIn("Journal Dépenses", wb.sheetnames)
        r_xlsx.close()
        self.assertEqual(self.client.delete(f"/api/pilotage/expenses/{eid}", headers=hdrs).status_code, 200)

        # 2. OKRs & Primes Équipe (test 100% tier bonus)
        r_okr = self.client.post(
            "/api/pilotage/okrs",
            headers=hdrs,
            json={
                "member_name": "Kossi Commercial",
                "objective_title": "10 clients Bootcamp",
                "metric_type": "manual",
                "current_value": 10,
                "target_value": 10,
                "unit": "clients",
                "bonus_amount": 40000,
            },
        )
        self.assertEqual(r_okr.status_code, 201)
        oid = r_okr.get_json()["item"]["id"]

        r_okrs = self.client.get("/api/pilotage/okrs")
        self.assertEqual(r_okrs.status_code, 200)
        okr_row = next(x for x in r_okrs.get_json()["items"] if x["id"] == oid)
        self.assertEqual(okr_row["pct"], 100.0)
        self.assertEqual(okr_row["earned_bonus"], 40000.0)
        self.assertEqual(self.client.delete(f"/api/pilotage/okrs/{oid}", headers=hdrs).status_code, 200)

        # 3. PV CODIR + PDF + Dispatch
        r_pv = self.client.post(
            "/api/pilotage/minutes",
            headers=hdrs,
            json={
                "meeting_date": "2026-12-02",
                "title": "CODIR Test Décembre",
                "attendees": "DG, Commercial",
                "decisions": "Accélérer relance ENQUETTE.",
            },
        )
        self.assertEqual(r_pv.status_code, 201)
        mid = r_pv.get_json()["item"]["id"]

        r_pv_html = self.client.get(f"/codir/pv/{mid}")
        self.assertEqual(r_pv_html.status_code, 200)
        self.assertIn("CODIR Test Décembre", r_pv_html.get_data(as_text=True))

        with patch("wa_client.is_bridge_alive", return_value=False):
            r_disp = self.client.post(
                f"/api/pilotage/minutes/{mid}/dispatch",
                headers=hdrs,
                json={"channel": "whatsapp"},
            )
        self.assertEqual(r_disp.status_code, 200)
        self.assertGreaterEqual(len(r_disp.get_json()["briefs"]), 5)
        self.assertEqual(self.client.delete(f"/api/pilotage/minutes/{mid}", headers=hdrs).status_code, 200)

        # 4. Météo & Radar des Risques
        r_hlth = self.client.get("/api/pilotage/health")
        self.assertEqual(r_hlth.status_code, 200)
        h = r_hlth.get_json()
        self.assertTrue(0 <= h["score"] <= 100)
        self.assertEqual(len(h["axes"]), 5)
        self.assertGreaterEqual(len(h["alerts"]), 1)

        # 5. Simulateur What-If & Copilote Direction
        r_sim = self.client.post(
            "/api/pilotage/simulate",
            headers=hdrs,
            json={"anglais_students": 40, "bootcamp_students": 20, "bootcamp_pros": 20, "b2b_contracts": 1, "ad_budget": 100000, "fixed_costs": 200000},
        )
        self.assertEqual(r_sim.status_code, 200)
        self.assertGreater(r_sim.get_json()["projected_revenue"], 2000000)

        r_cop = self.client.post(
            "/api/pilotage/copilot",
            headers=hdrs,
            json={"question": "Comment atteindre notre objectif CA ?"},
        )
        self.assertEqual(r_cop.status_code, 200)
        self.assertIn("CODIR", r_cop.get_json()["answer"])

    # --- 27. Audit Regression Fixes (Input Fuzzing, Dispatch Accuracy, WS Isolation, Logo URLs) ---
    def test_27_audit_regression_fixes(self):
        from unittest.mock import patch

        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # 1. Malformed non-numeric inputs must never produce HTTP 500
        fuzz = [
            ("POST", "/api/codir/pillars", {"title": "P Fuzz", "progress": "abc", "sort_order": "xyz"}),
            ("POST", "/api/codir/kpis", {"name": "K Fuzz", "current_value": "abc", "target_value": "xyz"}),
            ("POST", "/api/codir/actions", {"title": "A Fuzz", "progress": "abc"}),
            ("POST", "/api/codir/seats", {"display_name": "N Fuzz", "job_title": "J Fuzz", "seat_order": "abc"}),
            ("POST", "/api/pilotage/okrs", {"member_name": "M", "objective_title": "O", "current_value": "abc", "target_value": "xyz", "bonus_amount": "bad"}),
            ("POST", "/api/pilotage/simulate", {"anglais_students": "abc", "ad_budget": "", "fixed_costs": None, "commission_pct": "bad"}),
        ]
        for method, url, payload in fuzz:
            r = self.client.post(url, headers=hdrs, json=payload)
            self.assertLess(r.status_code, 500, f"Unexpected 500 on {url}")

        # 2. Failed email send must not increment sent_email in dispatch_codir_minute
        with db.get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO users (username, display_name, role, phone, email, password_hash, created_at) VALUES ('pv_fail_user', 'PV Tester', 'commercial', '', 'pv.fail@example.com', 'x', '2026-12-01T00:00:00')"
            )
        r_pv = self.client.post(
            "/api/pilotage/minutes",
            headers=hdrs,
            json={"meeting_date": "2026-12-02", "title": "PV Failure Check", "decisions": "Test"},
        )
        mid = r_pv.get_json()["item"]["id"]
        with patch("wa_client.is_bridge_alive", return_value=False), \
             patch("campaigns.send_direct_email", return_value={"ok": False, "error": "SMTP absent"}):
            r_disp = self.client.post(f"/api/pilotage/minutes/{mid}/dispatch", headers=hdrs, json={"channel": "email"})
        self.assertEqual(r_disp.status_code, 200)
        self.assertEqual(r_disp.get_json()["sent_email"], 0)
        self.client.delete(f"/api/pilotage/minutes/{mid}", headers=hdrs)

        # 3. Cross-workspace reward isolation
        with db.get_conn() as conn:
            c1 = conn.execute(
                "INSERT INTO contacts (email, full_name, workspace_id, created_at, updated_at) VALUES ('ws1.only@example.com', 'WS1 User', 1, '2026-12-01T00:00:00', '2026-12-01T00:00:00')"
            ).lastrowid
        with self.client.session_transaction() as sess:
            sess["workspace_id"] = 2
        r_iso = self.client.post(
            "/api/growth/referrals/reward",
            headers=hdrs,
            json={"contact_id": c1, "reward_label": "Cross WS", "amount": 1000},
        )
        self.assertEqual(r_iso.status_code, 400)
        with self.client.session_transaction() as sess:
            sess["workspace_id"] = 1

        # 4. External https:// logo URLs are not prefixed with base_url in CODIR templates
        with db.get_conn() as conn:
            old_logo = conn.execute("SELECT logo_url FROM workspaces WHERE id = 1").fetchone()["logo_url"]
            conn.execute("UPDATE workspaces SET logo_url = 'https://cdn.example.com/logo.png' WHERE id = 1")
        try:
            r_plan = self.client.get("/codir/plan-strategique")
            txt_plan = r_plan.get_data(as_text=True)
            self.assertIn('src="https://cdn.example.com/logo.png"', txt_plan)
            self.assertNotIn('/https://cdn.example.com', txt_plan)

            r_pv_view = self.client.get("/codir/pv/1")
            txt_pv = r_pv_view.get_data(as_text=True)
            self.assertIn('src="https://cdn.example.com/logo.png"', txt_pv)
            self.assertNotIn('/https://cdn.example.com', txt_pv)
        finally:
            with db.get_conn() as conn:
                conn.execute("UPDATE workspaces SET logo_url = ? WHERE id = 1", (old_logo,))

    # --- 28. Livre Zéro Blocage 3D Cover & Library Integration ---
    def test_28_book_3d_cover_in_library(self):
        for fname in (
            "zero-blocage-3d.png",
            "zero-blocage-front.jpg",
            "zero-blocage-spine.jpg",
            "zero-blocage-back.jpg",
        ):
            r_img = self.client.get(f"/static/books/{fname}")
            self.assertEqual(r_img.status_code, 200, f"Missing /static/books/{fname}")
            r_img.close()

        r_cat_api = self.client.get("/api/catalog/items")
        self.assertEqual(r_cat_api.status_code, 200)
        items = r_cat_api.get_json()["items"]
        zb = next((it for it in items if it["slug"] == "livre-zero-blocage-anglais-couramment"), None)
        self.assertIsNotNone(zb)
        self.assertEqual(zb["price"], 5000.0)
        self.assertEqual(zb["image_url"], "/static/books/zero-blocage-3d.png")

        r_pub = self.client.get("/catalogue")
        self.assertEqual(r_pub.status_code, 200)
        html_pub = r_pub.get_data(as_text=True)
        self.assertIn("ZÉRO BLOCAGE", html_pub)
        self.assertIn("/static/books/zero-blocage-3d.png", html_pub)
        self.assertIn('id="book3dModal"', html_pub)
        self.assertIn("/static/flyers/msf-kid-program.jpg", html_pub)
        self.assertIn("/static/flyers/program-aspire.jpg", html_pub)

        r_kid = self.client.get("/static/flyers/msf-kid-program.jpg")
        self.assertEqual(r_kid.status_code, 200)
        r_kid.close()

        r_asp = self.client.get("/static/flyers/program-aspire.jpg")
        self.assertEqual(r_asp.status_code, 200)
        r_asp.close()

    # --- 29. Réseau Commercial CBA 500 : Inscription Publique & Traitement Automatique ---
    def test_29_cba_500_network_registration_and_automation(self):
        import io
        import openpyxl
        from unittest.mock import patch

        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # 1. Public registration page renders
        r_reg = self.client.get("/cba/rejoindre")
        self.assertEqual(r_reg.status_code, 200)
        self.assertIn("CBA", r_reg.get_data(as_text=True))

        # 2. Automatic application processing (no CSRF needed on public endpoint)
        with patch("wa_client.is_bridge_alive", return_value=False), \
             patch("campaigns.send_direct_email", return_value={"ok": False}):
            r_ap1 = self.client.post(
                "/api/cba/apply",
                json={
                    "full_name": "Koffi CBA Un",
                    "phone": "+22890112201",
                    "email": "koffi.cba1@example.com",
                    "zone": "Campus UL / Tokoin",
                    "school_or_job": "Université de Lomé",
                    "motivation": "Je souhaite développer mes compétences commerciales et promouvoir MSF GROUP sur le campus.",
                    "is_adult": True,
                    "charter_accepted": True,
                    "charter_signature": "Koffi CBA Un",
                },
            )
        self.assertEqual(r_ap1.status_code, 201)
        d1 = r_ap1.get_json()
        self.assertTrue(d1["ok"])
        code1 = d1["ambassador"]["cba_code"]
        self.assertEqual(code1, "CBA-0001")
        tok1 = d1["token"]
        aid1 = d1["ambassador"]["id"]

        # Duplicate phone returns existing ambassador cleanly
        r_dup = self.client.post(
            "/api/cba/apply",
            json={
                "full_name": "Koffi Bis",
                "phone": "90112201",
                "zone": "Campus UL / Tokoin",
                "school_or_job": "UL",
                "charter_accepted": True,
            },
        )
        self.assertEqual(r_dup.status_code, 200)
        self.assertTrue(r_dup.get_json()["already_registered"])
        self.assertEqual(r_dup.get_json()["ambassador"]["cba_code"], code1)

        # Minor without parental consent -> attente_autorisation
        with patch("wa_client.is_bridge_alive", return_value=False):
            r_ap2 = self.client.post(
                "/api/cba/apply",
                json={
                    "full_name": "Yawa Mineure CBA",
                    "phone": "+22890112202",
                    "zone": "Avédji / Adidogomé",
                    "school_or_job": "Lycée Tokoin",
                    "is_adult": False,
                    "parental_consent": False,
                    "charter_accepted": True,
                },
            )
        self.assertEqual(r_ap2.status_code, 201)
        d2 = r_ap2.get_json()
        self.assertEqual(d2["ambassador"]["account_status"], "attente_autorisation")
        code2 = d2["ambassador"]["cba_code"]
        aid2 = d2["ambassador"]["id"]

        # 3. Ambassador Portal & Signed Charter PDF
        r_port = self.client.get(f"/cba/espace/{tok1}")
        self.assertEqual(r_port.status_code, 200)
        self.assertIn(code1, r_port.get_data(as_text=True))

        r_ch = self.client.get(f"/cba/charte/{tok1}")
        self.assertEqual(r_ch.status_code, 200)
        self.assertIn("Koffi CBA Un", r_ch.get_data(as_text=True))

        # 4. Training Evaluation 4x25 pts -> auto 'valide' at >= 70
        r_ev = self.client.post(
            f"/api/cba/admin/ambassadors/{aid1}/evaluate",
            headers=hdrs,
            json={"eval_knowledge": 20, "eval_communication": 20, "eval_simulation": 18, "eval_ethics": 22},
        )
        self.assertEqual(r_ev.status_code, 200)
        self.assertEqual(r_ev.get_json()["item"]["eval_total"], 80)
        self.assertEqual(r_ev.get_json()["item"]["training_status"], "valide")

        # 5. Public prospect registration & Rule 9.2 conflict protection
        r_pf = self.client.get(f"/cba/prospect?code={code1}")
        self.assertEqual(r_pf.status_code, 200)

        r_pr = self.client.post(
            "/api/cba/prospect",
            json={
                "ambassador_code": code1,
                "full_name": "Kodjo Prospect CBA",
                "phone": "+22890334401",
                "desired_program": "Bootcamp IA & Anglais",
                "program_tier": "ia",
                "consent_given": True,
            },
        )
        self.assertEqual(r_pr.status_code, 201)
        pid = r_pr.get_json()["item"]["id"]

        # Activate amb2 then test duplicate prospect conflict (409)
        self.client.put(f"/api/cba/admin/ambassadors/{aid2}", headers=hdrs, json={"account_status": "actif"})
        r_conf = self.client.post(
            "/api/cba/prospect",
            json={"ambassador_code": code2, "full_name": "Kodjo Bis", "phone": "90334401", "consent_given": True},
        )
        self.assertEqual(r_conf.status_code, 409)
        self.assertTrue(r_conf.get_json()["conflict"])

        # 6. Payment validation unlocks 3000 FCFA commission & marks paid
        with patch("wa_client.is_bridge_alive", return_value=False):
            r_pay = self.client.post(
                f"/api/cba/admin/prospects/{pid}/validate-payment",
                headers=hdrs,
                json={"sale_amount": 25000, "payment_method": "TMoney"},
            )
        self.assertEqual(r_pay.status_code, 200)
        self.assertEqual(r_pay.get_json()["item"]["commission_amount"], 3000.0)
        self.assertEqual(r_pay.get_json()["item"]["commission_status"], "due")

        r_cp = self.client.post(f"/api/cba/admin/prospects/{pid}/pay-commission", headers=hdrs, json={})
        self.assertEqual(r_cp.status_code, 200)
        self.assertEqual(r_cp.get_json()["item"]["commission_status"], "payee")

        # 7. Admin overview & Excel export
        r_ov = self.client.get("/api/cba/admin/overview")
        self.assertEqual(r_ov.status_code, 200)
        self.assertEqual(r_ov.get_json()["kpis"]["paid_sales"], 1)
        self.assertEqual(r_ov.get_json()["kpis"]["commissions_paid"], 3000.0)

        r_xlsx = self.client.get("/api/cba/admin/export-xlsx")
        self.assertEqual(r_xlsx.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.data))
        self.assertIn("Ambassadeurs CBA", wb.sheetnames)
        self.assertIn("Prospects & Commissions", wb.sheetnames)
        r_xlsx.close()

    def test_30_cba_whatsapp_kit_and_broadcast_media(self):
        import wa_broadcast

        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        flyer_file = os.path.join(root_dir, "static", "flyers", "cba-ambassadors.jpg")
        self.assertTrue(os.path.isfile(flyer_file))
        self.assertGreater(os.path.getsize(flyer_file), 1000)

        with db.get_conn() as conn:
            wa_tpl = conn.execute(
                "SELECT id, body FROM whatsapp_templates WHERE name LIKE '%Recrutement CBA 500%'"
            ).fetchone()
            em_tpl = conn.execute(
                "SELECT id, body FROM email_templates WHERE name LIKE '%Recrutement CBA 500%'"
            ).fetchone()
        self.assertIsNotNone(wa_tpl)
        self.assertIsNotNone(em_tpl)
        self.assertIn("/cba/rejoindre", wa_tpl["body"])

        r_join = self.client.get("/cba/rejoindre")
        self.assertEqual(r_join.status_code, 200)
        html = r_join.get_data(as_text=True)
        self.assertIn("og:image", html)
        self.assertIn("/static/flyers/cba-ambassadors.jpg", html)

        media = wa_broadcast._resolve_broadcast_media("/static/flyers/cba-ambassadors.jpg")
        self.assertIsNotNone(media)
        self.assertEqual(media["filename"], "cba-ambassadors.jpg")
        self.assertEqual(media["mimetype"], "image/jpeg")
        self.assertTrue(len(media["base64"]) > 100)
        self.assertIsNone(wa_broadcast._resolve_broadcast_media("/static/flyers/../../app.py"))

        r_ov = self.client.get("/api/cba/admin/overview")
        self.assertEqual(r_ov.status_code, 200)
        ov = r_ov.get_json()
        self.assertEqual(ov["flyer_path"], "/static/flyers/cba-ambassadors.jpg")
        self.assertIn("1 000", ov["recruitment_pitch"])

    def test_31_go_live_branding_and_bugfixes(self):
        from unittest.mock import patch
        import growth_pack
        import pilotage_hub

        # 1. Workspace logo + branded login page
        with db.get_conn() as conn:
            conn.execute("UPDATE workspaces SET logo_url = '/uploads/logo_ws_1.png' WHERE id = 1")
            conn.execute(
                """
                INSERT OR IGNORE INTO users (username, password_hash, display_name, role, workspace_id, phone, email, created_at)
                VALUES ('alice_msf', 'x$y', 'Alice MSF', 'commercial', 1, '+22890112233', 'alice@msf.test', '2026-12-04T10:00:00')
                """
            )

        r_login = self.client.get("/login")
        self.assertEqual(r_login.status_code, 200)
        login_html = r_login.get_data(as_text=True)
        self.assertIn("/uploads/logo_ws_1.png", login_html)
        self.assertIn("#02283d", login_html)
        self.assertIn("#006e89", login_html)
        self.assertIn("#facc15", login_html)
        self.assertIn('name="csrf_token"', login_html)

        # 2. Team member personal portal (/mon-equipe/<token>) branded MSF GROUP + case-insensitive lookup
        tok = growth_pack.make_rep_portal_token("alice_msf", 1)
        r_rep = self.client.get(f"/mon-equipe/{tok}")
        self.assertEqual(r_rep.status_code, 200)
        rep_html = r_rep.get_data(as_text=True)
        self.assertIn("/uploads/logo_ws_1.png", rep_html)
        self.assertIn("#02283d", rep_html)
        self.assertIn("#006e89", rep_html)
        self.assertIn("#facc15", rep_html)
        self.assertIn("copy-link-btn", rep_html)
        self.assertIn("wa.me", rep_html)
        self.assertIn("Alice MSF", rep_html)

        rep_upper = growth_pack.get_rep_portal_data("ALICE_MSF", 1, "https://example.com")
        self.assertIsNotNone(rep_upper)
        self.assertEqual(rep_upper["rep"]["username"], "alice_msf")

        # 3. Pilotage CODIR dispatch uses correct /send payload keys ("phone" & "text")
        with db.get_conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO codir_minutes (workspace_id, meeting_date, title, attendees, decisions, blockers, next_meeting_date, created_at)
                VALUES (1, '2026-12-04', 'CODIR Lancement', 'DG, Commercial', 'Validation go-live', '', '2026-12-11', '2026-12-04T10:00:00')
                """
            )
            mid = int(cur.lastrowid)

        fake_codir = {
            "seats": [
                {
                    "display_name": "Alice MSF",
                    "job_title": "Responsable Commerciale",
                    "assigned_actions": [{"pillar_code": "P1", "title": "Partager lien", "due_date": "2026-12-05", "progress": 50}],
                    "crm_stats": {"phone": "90112233", "email": ""},
                }
            ]
        }
        with patch("codir_hub.get_codir_state", return_value=fake_codir), \
             patch("wa_client.is_bridge_alive", return_value=True), \
             patch("wa_client.bridge_post", return_value={"ok": True}) as mock_bp:
            res_disp = pilotage_hub.dispatch_codir_minute(1, mid, channel="whatsapp")
        self.assertTrue(res_disp["ok"])
        self.assertEqual(res_disp["sent_wa"], 1)
        mock_bp.assert_called_once()
        sent_path, sent_payload = mock_bp.call_args[0][0], mock_bp.call_args[0][1]
        self.assertEqual(sent_path, "/send")
        self.assertIn("phone", sent_payload)
        self.assertIn("text", sent_payload)
        self.assertNotIn("to", sent_payload)
        self.assertNotIn("message", sent_payload)

    def test_32_catalog_commissions_on_team_and_cba_public_pages(self):
        from unittest.mock import patch
        import catalog_hub
        import cba_hub
        import executive_brief
        import growth_pack

        # Ensure default catalog is seeded & check CBA per-item commission tiers
        cba_items = cba_hub.build_catalog_commissions(1)
        self.assertGreaterEqual(len(cba_items), 10)
        tiers_seen = {it["tier"] for it in cba_items}
        self.assertTrue({"courte", "standard", "ia", "entreprise"}.issubset(tiers_seen))
        expected_by_tier = {"courte": 1000.0, "standard": 2000.0, "ia": 3000.0, "entreprise": 5000.0}
        for it in cba_items:
            self.assertEqual(it["commission_amount"], expected_by_tier[it["tier"]])

        # Create a commercial team member & CBA ambassador
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO users (username, password_hash, display_name, role, workspace_id, created_at)
                VALUES ('rep_comm', 'x$y', 'Rep Commission', 'commercial', 1, '2026-12-07T10:00:00')
                """
            )
        rep_tok = growth_pack.make_rep_portal_token("rep_comm", 1)

        with patch("wa_client.is_bridge_alive", return_value=False):
            r_apply = self.client.post(
                "/api/cba/apply",
                json={
                    "full_name": "Kossi CBA Comm",
                    "phone": "+22891223344",
                    "zone": "Campus UL / Tokoin",
                    "school_or_job": "Université de Lomé",
                    "is_adult": True,
                    "charter_accepted": True,
                },
            )
        self.assertIn(r_apply.status_code, (200, 201))
        cba_tok = r_apply.get_json()["token"]

        # Add a dynamic new catalog item and verify both portals immediately reflect it
        created = catalog_hub.create_item(
            1,
            {
                "title": "Programme Anglais Intensif Test Comm",
                "category": "pole_1",
                "price": 40000,
                "stock": -1,
            },
        )
        self.assertTrue(created["ok"])

        # 1. Team member portal (/mon-equipe/<token>) shows live commission_pct per catalog item
        pct = float(executive_brief.get_commission_rate(1) or 10.0)
        comm_5k = f"+{int(round(5000 * pct / 100.0)):,}".replace(",", " ") + " FCFA"
        comm_40k = f"+{int(round(40000 * pct / 100.0)):,}".replace(",", " ") + " FCFA"
        r_rep = self.client.get(f"/mon-equipe/{rep_tok}")
        self.assertEqual(r_rep.status_code, 200)
        rep_html = r_rep.get_data(as_text=True)
        self.assertIn("repSimItem", rep_html)
        self.assertIn("ZÉRO BLOCAGE", rep_html)
        self.assertIn(comm_5k, rep_html)
        self.assertIn(comm_40k, rep_html)
        self.assertIn("Programme Anglais Intensif Test Comm", rep_html)

        # 2. CBA portal (/cba/espace/<token>) shows tiered CBA commission per catalog item
        r_cba = self.client.get(f"/cba/espace/{cba_tok}")
        self.assertEqual(r_cba.status_code, 200)
        cba_html = r_cba.get_data(as_text=True)
        self.assertIn("cbaSimItem", cba_html)
        self.assertIn("ZÉRO BLOCAGE", cba_html)
        self.assertIn("Bootcamp IA", cba_html)
        self.assertIn("+1 000", cba_html)
        self.assertIn("+2 000", cba_html)
        self.assertIn("+3 000", cba_html)
        self.assertIn("+5 000", cba_html)
        self.assertIn("Programme Anglais Intensif Test Comm", cba_html)

        # 3. /cba/rejoindre and /cba/prospect display the catalog commissions cleanly
        r_join = self.client.get("/cba/rejoindre")
        self.assertEqual(r_join.status_code, 200)
        join_html = r_join.get_data(as_text=True)
        self.assertIn("Programme Anglais Intensif Test Comm", join_html)
        self.assertIn("ZÉRO BLOCAGE", join_html)

        r_prosp = self.client.get("/cba/prospect")
        self.assertEqual(r_prosp.status_code, 200)
        prosp_html = r_prosp.get_data(as_text=True)
        self.assertIn("pCommPreview", prosp_html)
        self.assertIn("Programme Anglais Intensif Test Comm", prosp_html)

    def test_33_whatsapp_permanent_session_and_admin_guard(self):
        import tempfile
        from unittest.mock import patch
        import wa_client

        # 1. has_saved_session checks creds.json and creds.backup.json
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"WA_BRIDGE_AUTH_DIR": td}):
                self.assertFalse(wa_client.has_saved_session())
                bak = os.path.join(td, "creds.backup.json")
                with open(bak, "w", encoding="utf-8") as f:
                    f.write('{"noiseKey":"ok_session_data"}')
                self.assertTrue(wa_client.has_saved_session())
                os.remove(bak)
                creds = os.path.join(td, "creds.json")
                with open(creds, "w", encoding="utf-8") as f:
                    f.write('{"noiseKey":"ok_session_data"}')
                self.assertTrue(wa_client.has_saved_session())

        # 2. Verify permanent-session hardening in wa-bridge/server.js
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        srv_js = open(os.path.join(root_dir, "wa-bridge", "server.js"), encoding="utf-8").read()
        for tok in ("keepAliveIntervalMs", "creds.backup.json", "SIGTERM", "connectionReplaced", "manualLogout"):
            self.assertIn(tok, srv_js)
        self.assertNotIn("consecutiveFailures <= 3", srv_js)

        # 3. Verify non-admin cannot reset or logout WhatsApp when auth is enabled
        hdrs = {"X-CSRF-Token": self._get_csrf()}
        with db.get_conn() as conn:
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '1')")
        try:
            with self.client.session_transaction() as sess:
                sess["user_id"] = 999
                sess["username"] = "rep_comm"
                sess["role"] = "commercial"

            r_out = self.client.post("/api/wa/logout", headers=hdrs)
            self.assertEqual(r_out.status_code, 403)
            r_rst = self.client.post("/api/wa/connect", headers=hdrs, json={"reset": True})
            self.assertEqual(r_rst.status_code, 403)

            with self.client.session_transaction() as sess:
                sess["user_id"] = 1
                sess["username"] = "admin"
                sess["role"] = "admin"
            with patch("wa_client.bridge_post", return_value={"ok": True}):
                r_adm = self.client.post("/api/wa/logout", headers=hdrs)
                self.assertEqual(r_adm.status_code, 200)
                self.assertTrue(r_adm.get_json()["ok"])
        finally:
            with db.get_conn() as conn:
                conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '0')")

    def test_34_whatsapp_group_broadcast_tags_and_preview(self):
        import wa_client

        # Seed an existing contact with formatted phone (+228 90 99 88 77)
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO contacts (email, full_name, phone, tags, source_type, status, workspace_id, created_at, updated_at)
                VALUES ('fmt.phone@test.local', 'Formatted Phone', '+228 90 99 88 77', '', 'manual', 'new', 1, '2026-12-07T12:00:00', '2026-12-07T12:00:00')
                """
            )

        # Build 125 unique group participants (including existing formatted phone without spaces) + comma in group name
        participants = [
            {"jid": "22890998877@s.whatsapp.net", "phone": "+22890998877", "name": "Formatted Phone"}
        ]
        for idx in range(1, 125):
            num = 22892000000 + idx
            participants.append({
                "jid": f"{num}@s.whatsapp.net",
                "phone": f"+{num}",
                "name": f"Membre Groupe {idx}",
            })

        res_imp = wa_client.import_group_members_to_crm(
            group_subject="MSF, Promo 2026",
            participants=participants,
            tag="",
            workspace_id=1,
        )
        self.assertTrue(res_imp["ok"])
        self.assertEqual(res_imp["tag"], "Groupe: MSF - Promo 2026")
        self.assertEqual(res_imp["inserted"], 124)
        self.assertEqual(res_imp["linked"], 1)
        self.assertEqual(res_imp["total_received"], 125)

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # 1. Verify /api/wa/broadcasts/tags returns the group tag with exact 125 WA count & is_group=True
        r_tags = self.client.get("/api/wa/broadcasts/tags")
        self.assertEqual(r_tags.status_code, 200)
        tags = r_tags.get_json()["items"]
        grp_tag = next((t for t in tags if t["tag"] == "Groupe: MSF - Promo 2026"), None)
        self.assertIsNotNone(grp_tag)
        self.assertTrue(grp_tag["is_group"])
        self.assertEqual(grp_tag["wa_count"], 125)

        # 2. Preview with limit=50 reports truncated=True and total_matching=125
        r_prev50 = self.client.post(
            "/api/wa/broadcasts/preview",
            headers=hdrs,
            json={"workspace_id": 1, "tags": ["Groupe: MSF - Promo 2026"], "limit": 50},
        )
        self.assertEqual(r_prev50.status_code, 200)
        d50 = r_prev50.get_json()
        self.assertEqual(d50["count"], 50)
        self.assertEqual(d50["total_matching"], 125)
        self.assertTrue(d50["truncated"])

        # 3. Preview with limit=500 returns all 125 contacts (truncated=False)
        r_prev500 = self.client.post(
            "/api/wa/broadcasts/preview",
            headers=hdrs,
            json={"workspace_id": 1, "tags": ["Groupe: MSF - Promo 2026"], "limit": 500},
        )
        self.assertEqual(r_prev500.status_code, 200)
        d500 = r_prev500.get_json()
        self.assertEqual(d500["count"], 125)
        self.assertEqual(d500["total_matching"], 125)
        self.assertFalse(d500["truncated"])

        # 4. source_type='whatsapp' includes whatsapp_group contacts (124), excluding pre-existing 'manual' contact (total by tag = 125)
        r_src_wa = self.client.post(
            "/api/wa/broadcasts/preview",
            headers=hdrs,
            json={"workspace_id": 1, "tags": ["Groupe: MSF - Promo 2026"], "source_type": "whatsapp", "limit": 500},
        )
        self.assertEqual(r_src_wa.status_code, 200)
        self.assertEqual(r_src_wa.get_json()["count"], 124)

        r_src_grp = self.client.post(
            "/api/wa/broadcasts/preview",
            headers=hdrs,
            json={"workspace_id": 1, "tags": ["Groupe: MSF - Promo 2026"], "source_type": "whatsapp_group", "limit": 500},
        )
        self.assertEqual(r_src_grp.status_code, 200)
        self.assertEqual(r_src_grp.get_json()["count"], 124)

    def test_35_whatsapp_full_audit_fixes(self):
        from unittest.mock import patch
        import wa_broadcast
        import wa_client

        # P0 #2: Local 8-digit Togo phone auto-normalization (+228) without touching international phones
        self.assertEqual(wa_client.normalize_digits("90 12 34 56"), "22890123456")
        self.assertEqual(wa_client.format_plus_phone("78 26 10 96"), "+22878261096")
        self.assertEqual(wa_client.normalize_digits("+33 6 12 34 56 78"), "33612345678")

        # P0 #1 & P1 #10: list_messages returns 300 MOST RECENT messages + persists media_url/media_type
        test_jid = "22890123456@s.whatsapp.net"
        test_phone = "+22890123456"
        batch_msgs = []
        for idx in range(1, 311):
            m_entry = {
                "id": f"wa_audit_{idx}",
                "jid": test_jid,
                "phone": test_phone,
                "fromMe": idx % 2 == 0,
                "body": f"Message audit num {idx}",
                "timestamp": 1796000000 + idx,
                "pushName": "Audit Client",
            }
            if idx == 310:
                m_entry["media_url"] = "/uploads/wa_in_test.jpg"
                m_entry["media_type"] = "image"
            batch_msgs.append(m_entry)
        res_wh = wa_client.process_webhook_event({"event": "history_sync", "messages": batch_msgs})
        self.assertEqual(res_wh["messages_saved"], 310)

        msgs = wa_client.list_messages(phone=test_phone, jid=test_jid)
        self.assertEqual(len(msgs), 300)
        self.assertEqual(msgs[0]["body"], "Message audit num 11")
        self.assertEqual(msgs[-1]["body"], "Message audit num 310")
        self.assertEqual(msgs[-1]["media_url"], "/uploads/wa_in_test.jpg")
        self.assertEqual(msgs[-1]["media_type"], "image")

        # P1 #7: SQL search in list_conversations finds chats beyond the latest 100
        old_msgs = []
        for idx in range(1, 106):
            num = 22893000000 + idx
            old_msgs.append({
                "id": f"conv_old_{idx}",
                "jid": f"{num}@s.whatsapp.net",
                "phone": f"+{num}",
                "fromMe": False,
                "body": "ANCIEN_CLIENT_UNIQUE" if idx == 1 else f"Chat message {idx}",
                "timestamp": 1795000000 + idx,
                "pushName": f"User {idx}",
            })
        wa_client.process_webhook_event({"event": "history_sync", "messages": old_msgs})
        found_old = wa_client.list_conversations(search="ANCIEN_CLIENT_UNIQUE")
        self.assertEqual(len(found_old), 1)
        self.assertEqual(found_old[0]["phone"], "+22893000001")

        # P0 #4: Recover orphaned 'running' broadcast -> 'interrupted' & resume cleanly
        with db.get_conn() as conn:
            bcur = conn.execute(
                """
                INSERT INTO wa_broadcasts (name, message_tpl, filter_json, delay_min_sec, delay_max_sec, status, total_count, sent_count, failed_count, workspace_id, created_at)
                VALUES ('Campagne Interrompue', 'Bonjour {prenom}', '{}', 8, 10, 'running', 2, 1, 0, 1, '2026-12-07T12:00:00')
                """
            )
            bid = int(bcur.lastrowid)
            conn.execute(
                "INSERT INTO wa_broadcast_recipients (broadcast_id, phone, full_name, status) VALUES (?, '+22890111111', 'Alice', 'sent')",
                (bid,),
            )
            conn.execute(
                "INSERT INTO wa_broadcast_recipients (broadcast_id, phone, full_name, status) VALUES (?, '+22890222222', 'Bob', 'pending')",
                (bid,),
            )

        b_list = wa_broadcast.list_broadcasts(1)
        b_row = next((x for x in b_list if x["id"] == bid), None)
        self.assertIsNotNone(b_row)
        self.assertEqual(b_row["status"], "interrupted")

        hdrs = {"X-CSRF-Token": self._get_csrf()}
        with patch("wa_client.bridge_get", return_value={"state": "connected"}), \
             patch("wa_broadcast.threading.Thread") as mock_thr:
            r_res = self.client.post(f"/api/wa/broadcasts/{bid}/resume", headers=hdrs)
            self.assertEqual(r_res.status_code, 200)
            self.assertTrue(r_res.get_json()["ok"])
            self.assertEqual(r_res.get_json()["remaining_count"], 1)
            mock_thr.assert_called_once()

        # P1 #8: Non-admin blocked on /api/wa/autopilot and /api/wa/auto-welcome POST when auth enabled
        with db.get_conn() as conn:
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '1')")
        try:
            with self.client.session_transaction() as sess:
                sess["user_id"] = 998
                sess["username"] = "rep_test"
                sess["role"] = "commercial"
            self.assertEqual(self.client.post("/api/wa/autopilot", headers=hdrs, json={"enabled": True}).status_code, 403)
            self.assertEqual(self.client.post("/api/wa/auto-welcome", headers=hdrs, json={"enabled": True, "template": "Hi"}).status_code, 403)
        finally:
            with db.get_conn() as conn:
                conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '0')")

        # Verify wa-bridge/server.js contains all audited safeguards
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        srv_js = open(os.path.join(root_dir, "wa-bridge", "server.js"), encoding="utf-8").read()
        for tok in ("downloadMediaMessage", "resolveTargetJid", "DEFAULT_COUNTRY_CODE", "await notifyFlask"):
            self.assertIn(tok, srv_js)

    def test_36_sales_leaderboard_ca_commissions_and_rep_reset(self):
        from unittest.mock import patch
        import executive_brief
        import growth_pack
        import pilotage_hub

        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # Normalize team commission rate to 10% for deterministic assertions
        self.assertEqual(
            self.client.post("/api/crm/leaderboard/commission", headers=hdrs, json={"commission_pct": 10}).status_code,
            200,
        )

        # 1. Create reps representing Adelin, Sylvestre (admin/display_name mismatch), and Rabiou
        for u, dn, role in (
            ("adelin", "Adelin", "commercial"),
            ("sylvestre_adm", "Sylvestre K.", "admin"),
            ("rabiou", "Rabiou", "commercial"),
        ):
            r = self.client.post(
                "/api/crm/team/quick-add",
                headers=hdrs,
                json={"username": u, "display_name": dn, "role": role},
            )
            self.assertIn(r.status_code, (201, 409))

        # Ensure a known catalog book exists
        r_items = self.client.get("/api/catalog/items")
        items = r_items.get_json()["items"]
        book = next((it for it in items if it["item_format"] in ("ebook", "physical_book")), items[0])
        book_price = float(book["price"])
        self.assertGreater(book_price, 0)

        # Scenario A (Adelin): Customer already exists in CRM assigned to 'rabiou', buys book via ?rep=Adelin (mixed case)
        # Confirm payment AND mark delivered -> CA, orders_paid, and 10% commission MUST go 100% to Adelin, 0 to Rabiou!
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO contacts (email, full_name, phone, assigned_to, status, workspace_id, created_at, updated_at)
                VALUES ('client.adelin.audit@example.com', 'Client Pour Adelin', '+22897112233', 'rabiou', 'new', 1, '2026-12-07T09:00:00', '2026-12-07T09:00:00')
                """
            )

        with patch("wa_client.is_bridge_alive", return_value=False), \
             patch("campaigns._smtp_transmit"):
            r_ord_a = self.client.post(
                "/api/catalog/order",
                json={
                    "item_id": book["id"],
                    "customer_name": "Client Pour Adelin",
                    "customer_phone": "+22897112233",
                    "customer_email": "client.adelin.audit@example.com",
                    "quantity": 1,
                    "payment_method": "TMoney",
                    "payment_ref": "TMoney",
                    "rep": "Adelin",
                },
            )
            self.assertEqual(r_ord_a.status_code, 201)
            oid_a = r_ord_a.get_json()["id"]
            self.assertEqual(self.client.post(f"/api/catalog/orders/{oid_a}/confirm-payment", headers=hdrs, json={}).status_code, 200)
            self.assertEqual(self.client.post(f"/api/catalog/orders/{oid_a}/mark-delivered", headers=hdrs, json={}).status_code, 200)

            # Scenario B (Sylvestre): Uses first name 'Sylvestre' + duplicate generic payment_ref='TMoney' + direct mark_order_delivered!
            r_ord_s = self.client.post(
                "/api/catalog/order",
                json={
                    "item_id": book["id"],
                    "customer_name": "Client Pour Sylvestre",
                    "customer_phone": "+22897223344",
                    "customer_email": "client.sylvestre.audit@example.com",
                    "quantity": 1,
                    "payment_method": "TMoney",
                    "payment_ref": "TMoney",
                    "rep": "Sylvestre",
                },
            )
            self.assertEqual(r_ord_s.status_code, 201)
            oid_s = r_ord_s.get_json()["id"]
            self.assertEqual(self.client.post(f"/api/catalog/orders/{oid_s}/mark-delivered", headers=hdrs, json={}).status_code, 200)

        lb = executive_brief.compute_sales_leaderboard(1)
        by_user = {r["username"]: r for r in lb["leaderboard"]}

        adelin_row = by_user["adelin"]
        syl_row = by_user["sylvestre_adm"]
        rabiou_row = by_user["rabiou"]

        self.assertGreaterEqual(adelin_row["orders_paid"], 1)
        self.assertEqual(adelin_row["revenue_collected"], book_price)
        self.assertEqual(adelin_row["commission_earned"], round(book_price * 0.10, 0))

        self.assertGreaterEqual(syl_row["orders_paid"], 1)
        self.assertEqual(syl_row["revenue_collected"], book_price)
        self.assertEqual(syl_row["commission_earned"], round(book_price * 0.10, 0))

        self.assertEqual(rabiou_row["revenue_collected"], 0.0)
        self.assertEqual(rabiou_row["commission_earned"], 0.0)

        comm_sum = growth_pack.get_commission_summary(1)
        comm_by_key = {b["payee_key"]: b for b in comm_sum["balances"] if b["payee_type"] == "rep"}
        self.assertEqual(comm_by_key["adelin"]["earned"], round(book_price * 0.10, 0))
        self.assertEqual(comm_by_key["sylvestre_adm"]["earned"], round(book_price * 0.10, 0))

        portal_s = growth_pack.get_rep_portal_data("sylvestre_adm", 1)
        self.assertIsNotNone(portal_s)
        self.assertTrue(any(o.get("payment_status") == "delivered" and o.get("is_paid") for o in portal_s["orders"]))

        # Scenario C: Manual payment with rep_username='sylvestre_adm' without preexisting contact
        r_man = self.client.post(
            "/api/payments",
            headers=hdrs,
            json={
                "student_name": "Paiement Manuel Sylvestre",
                "student_phone": "+22897334455",
                "course_name": "Coaching Privé",
                "total_fee": 20000,
                "amount_paid": 20000,
                "payment_method": "Flooz",
                "payment_ref": "FL-SYL-01",
                "rep_username": "sylvestre_adm",
                "workspace_id": 1,
            },
        )
        self.assertEqual(r_man.status_code, 200)
        man_pid = r_man.get_json()["id"]
        lb2 = executive_brief.compute_sales_leaderboard(1)
        syl_row2 = next(r for r in lb2["leaderboard"] if r["username"] == "sylvestre_adm")
        self.assertEqual(syl_row2["revenue_collected"], book_price + 20000.0)

        # Scenario D: Retroactive reconciliation repairs legacy paid order missing payment row & rep_username
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO catalog_orders (
                    order_ref, workspace_id, item_id, item_title, item_format, quantity,
                    unit_price, total_amount, customer_name, customer_phone, payment_method,
                    payment_status, rep_username, contact_id, created_at
                ) VALUES ('CMD-LEGACY-RECON', 1, ?, 'Livre Rétroactif', 'ebook', 1, 7500, 7500, 'Client Rétro', '+22897445566', 'TMoney', 'delivered', 'Adelin', NULL, '2026-12-07T08:00:00')
                """,
                (book["id"],),
            )
        r_rec = self.client.post("/api/crm/leaderboard/reconcile", headers=hdrs, json={})
        self.assertEqual(r_rec.status_code, 200)
        self.assertGreaterEqual(r_rec.get_json()["created_payments"], 1)
        adelin_after_rec = next(r for r in r_rec.get_json()["leaderboard"] if r["username"] == "adelin")
        self.assertEqual(adelin_after_rec["revenue_collected"], book_price + 7500.0)

        # Verify pilotage_hub avoids double counting and reads leaderboard correctly for OKRs
        pnl = pilotage_hub.get_finance_pnl(1)
        r_okr_save = pilotage_hub.save_team_okr(1, {
            "member_name": "Adelin",
            "objective_title": "Objectif CA",
            "linked_username": "adelin",
            "metric_type": "revenue",
            "target_value": 100000,
        })
        self.assertTrue(r_okr_save["ok"])
        okrs = pilotage_hub.list_team_okrs(1)
        okr_ad = next(i for i in okrs["items"] if i["linked_username"] == "adelin")
        self.assertEqual(okr_ad["current_value"], book_price + 7500.0)

        # Scenario E (Rabiou reset + order/payment reassign & delete)
        r_assign_p = self.client.post(f"/api/payments/{man_pid}/assign-rep", headers=hdrs, json={"rep_username": "rabiou"})
        self.assertEqual(r_assign_p.status_code, 200)
        rab_before = next(r for r in executive_brief.compute_sales_leaderboard(1)["leaderboard"] if r["username"] == "rabiou")
        self.assertEqual(rab_before["revenue_collected"], 20000.0)

        r_audit = self.client.get("/api/crm/team/rabiou/sales-audit")
        self.assertEqual(r_audit.status_code, 200)
        self.assertEqual(len(r_audit.get_json()["payments"]), 1)

        r_reset_detach = self.client.post("/api/crm/team/rabiou/reset-sales", headers=hdrs, json={"mode": "detach"})
        self.assertEqual(r_reset_detach.status_code, 200)
        self.assertGreaterEqual(r_reset_detach.get_json()["payments_affected"], 1)
        rab_after_detach = next(r for r in executive_brief.compute_sales_leaderboard(1)["leaderboard"] if r["username"] == "rabiou")
        self.assertEqual(rab_after_detach["revenue_collected"], 0.0)
        self.assertEqual(rab_after_detach["leads_assigned"], 0)
        with db.get_conn() as conn:
            self.assertIsNotNone(conn.execute("SELECT id FROM student_payments WHERE id = ?", (man_pid,)).fetchone())

        self.client.post(f"/api/payments/{man_pid}/assign-rep", headers=hdrs, json={"rep_username": "rabiou"})
        r_reset_purge = self.client.post("/api/crm/team/rabiou/reset-sales", headers=hdrs, json={"mode": "purge_test"})
        self.assertEqual(r_reset_purge.status_code, 200)
        with db.get_conn() as conn:
            self.assertIsNone(conn.execute("SELECT id FROM student_payments WHERE id = ?", (man_pid,)).fetchone())

        self.client.post(f"/api/catalog/orders/{oid_s}/assign-rep", headers=hdrs, json={"rep_username": "adelin"})
        audit_a = self.client.get("/api/crm/team/adelin/sales-audit").get_json()
        self.assertTrue(any(o["id"] == oid_s for o in audit_a["orders"]))
        r_del_ord = self.client.delete(f"/api/catalog/orders/{oid_s}", headers=hdrs)
        self.assertEqual(r_del_ord.status_code, 200)
        self.assertGreaterEqual(r_del_ord.get_json()["deleted_payments"], 1)

        pnl_final = pilotage_hub.get_finance_pnl(1)
        with db.get_conn() as conn:
            sp_total = float(conn.execute("SELECT COALESCE(SUM(amount_paid), 0) FROM student_payments WHERE COALESCE(workspace_id, 1) = 1").fetchone()[0])
        self.assertGreater(sp_total, 0)
        self.assertEqual(round(pnl_final["summary"]["total_revenue"], 0), round(sp_total, 0))

    def test_37_bootcamp_express_2027_full_integration(self):
        from unittest.mock import patch
        import executive_brief
        import growth_pack

        csrf = self._get_csrf()
        hdrs = {"X-CSRF-Token": csrf}

        # Normalize rate to 10% for clear commission assertions
        self.assertEqual(
            self.client.post("/api/crm/leaderboard/commission", headers=hdrs, json={"commission_pct": 10}).status_code,
            200,
        )
        self.client.post(
            "/api/crm/team/quick-add",
            headers=hdrs,
            json={"username": "rep_bc27", "display_name": "Rep Bootcamp 2027", "role": "commercial"},
        )

        # 1. Flyer image exists & serves HTTP 200
        r_flyer = self.client.get("/static/flyers/bootcamp-express-2027.jpg")
        self.assertEqual(r_flyer.status_code, 200)
        r_flyer.close()

        # 2. Public Event page /event/bootcamp-express-2027 renders all 5 modules, 4 deliverables, 15 places & duo offer
        r_evt = self.client.get("/event/bootcamp-express-2027?rep=rep_bc27")
        self.assertEqual(r_evt.status_code, 200)
        evt_html = r_evt.get_data(as_text=True)
        for token in (
            "Démarrer 2027 avec une Longueur d&#39;Avance",
            "Module 1 : Bilan de l&#39;année 2026",
            "Module 5 : Application MSF &amp; Clôture",
            "Application Exclusive MSF Group",
            "10 000 FCFA",
            "15 000 FCFA",
            "Offre Duo",
            "15 places restantes",
            "bootcamp-express-2027.jpg",
        ):
            self.assertIn(token, evt_html)

        # 3. Register attendee with Offre Duo (15 000 F) via ?rep=rep_bc27 & confirm payment -> CA + 1 500 F commission!
        with patch("wa_client.is_bridge_alive", return_value=False), \
             patch("wa_client.bridge_post", return_value={"ok": False}):
            r_reg = self.client.post(
                "/api/events/bootcamp-express-2027/register",
                json={
                    "full_name": "Koffi Duo 2027",
                    "phone": "+22896112233",
                    "email": "koffi.duo2027@example.com",
                    "company": "Freelance Remote",
                    "ticket_tier": "duo",
                    "payment_method": "TMoney",
                    "rep": "rep_bc27",
                },
            )
            self.assertEqual(r_reg.status_code, 201)
            reg_data = r_reg.get_json()
            self.assertEqual(float(reg_data["ticket_price"]), 15000.0)
            tcode = reg_data["ticket_code"]
            reg_id = reg_data["id"]

            r_ticket = self.client.get(f"/event/ticket/{tcode}")
            self.assertEqual(r_ticket.status_code, 200)
            self.assertIn("Offre Duo", r_ticket.get_data(as_text=True))

            r_pay = self.client.post(
                f"/api/events/registrations/{reg_id}/confirm-payment",
                headers=hdrs,
                json={"payment_ref": f"TM-{tcode}"},
            )
            self.assertEqual(r_pay.status_code, 200)

        lb = executive_brief.compute_sales_leaderboard(1)
        rep_row = next(r for r in lb["leaderboard"] if r["username"] == "rep_bc27")
        self.assertEqual(rep_row["vip_tickets_paid"], 1)
        self.assertEqual(rep_row["revenue_collected"], 15000.0)
        self.assertEqual(rep_row["commission_earned"], 1500.0)

        # 4. Multi-event /api/events/current lists both bootcamps and allows selecting Bootcamp 2027
        r_cur = self.client.get("/api/events/current?slug=bootcamp-express-2027")
        self.assertEqual(r_cur.status_code, 200)
        cur_data = r_cur.get_json()
        self.assertEqual(cur_data["event"]["slug"], "bootcamp-express-2027")
        self.assertEqual(cur_data["event"]["seats_left"], 14)
        self.assertGreaterEqual(len(cur_data["events"]), 2)
        self.assertTrue(any(e["slug"] == "bootcamp-express-2027" for e in cur_data["events"]))

        # 5. Official A4 form /f/bootcamp-express-2027 works
        r_form = self.client.get("/f/bootcamp-express-2027?rep=rep_bc27")
        self.assertEqual(r_form.status_code, 200)
        form_html = r_form.get_data(as_text=True)
        self.assertIn("BC2027", form_html)
        self.assertIn("19 &amp; Dim. 20 Déc. 2026", form_html)

        # 6. Catalog items + Team Portal Commission table include both Bootcamp 2027 tiers
        r_cat = self.client.get("/catalogue?rep=rep_bc27")
        self.assertEqual(r_cat.status_code, 200)
        cat_html = r_cat.get_data(as_text=True)
        self.assertIn("Démarrer 2027 avec une Longueur", cat_html)
        self.assertIn("Offre Duo Spéciale Fêtes", cat_html)

        tok = growth_pack.make_rep_portal_token("rep_bc27", 1)
        r_portal = self.client.get(f"/mon-equipe/{tok}")
        self.assertEqual(r_portal.status_code, 200)
        p_html = r_portal.get_data(as_text=True)
        self.assertIn("Bootcamp Express", p_html)
        self.assertIn("+1 000 FCFA", p_html)
        self.assertIn("+1 500 FCFA", p_html)

        # 7. WhatsApp & Email templates seeded
        with db.get_conn() as conn:
            wa_t = conn.execute("SELECT body FROM whatsapp_templates WHERE name LIKE '%Bootcamp Express 2027%'").fetchone()
            em_t = conn.execute("SELECT subject, body FROM email_templates WHERE name LIKE '%Bootcamp Express 2027%'").fetchone()
        self.assertIsNotNone(wa_t)
        self.assertIn("OFFRE DUO SPÉCIALE FÊTES", wa_t["body"])
        self.assertIsNotNone(em_t)
        self.assertIn("15 000 FCFA", em_t["body"])

    def test_38_whatsapp_send_bad_request_guards(self):
        from unittest.mock import patch
        import wa_client

        # Multi-phone fields should resolve strictly to the first valid number
        self.assertEqual(wa_client.normalize_digits("+228 90 11 22 33 / +228 91 22 33 44"), "22890112233")
        self.assertEqual(wa_client.normalize_digits("90 12 34 56 / 91 22 33 44"), "22890123456")
        self.assertEqual(wa_client.format_plus_phone("78 26 10 96"), "+22878261096")
        self.assertEqual(wa_client.normalize_digits("+33 6 12 34 56 78"), "33612345678")

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # Broken legacy JID or local 8-digit phone must be canonicalized before hitting wa-bridge
        with patch("wa_client.bridge_post", return_value={"ok": True, "message": {"id": "m1"}}) as mock_post:
            r1 = self.client.post(
                "/api/wa/send",
                headers=hdrs,
                json={"phone": "90 12 34 56 / 91 00 00 00", "jid": "90123456@s.whatsapp.net", "text": "Bonjour Test"},
            )
            self.assertEqual(r1.status_code, 200)
            payload1 = mock_post.call_args[0][1]
            self.assertEqual(payload1["phone"], "+22890123456")
            self.assertEqual(payload1["jid"], "22890123456@s.whatsapp.net")

        # Valid @g.us or @lid JIDs without phone remain intact
        with patch("wa_client.bridge_post", return_value={"ok": True, "message": {"id": "m2"}}) as mock_post2:
            r2 = self.client.post(
                "/api/wa/send",
                headers=hdrs,
                json={"phone": "", "jid": "123456789@lid", "text": "Ping LID"},
            )
            self.assertEqual(r2.status_code, 200)
            payload2 = mock_post2.call_args[0][1]
            self.assertEqual(payload2["jid"], "123456789@lid")

        # Verify wa-bridge/server.js recovery & verification guards exist
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        srv_js = open(os.path.join(root_dir, "wa-bridge", "server.js"), encoding="utf-8").read()
        for tok in ("resolveVerifiedTarget", "sendWithRecovery", "clearRecipientSessions", "pnToLidMap", "extractPrimaryDigits"):
            self.assertIn(tok, srv_js)

    def test_39_email_https_relay_and_smtp_hardening(self):
        from unittest.mock import MagicMock, patch
        import campaigns

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # 1. Default GET /api/smtp includes micro.optima.workshops@gmail.com fallback & http_mail block
        r_get0 = self.client.get("/api/smtp")
        self.assertEqual(r_get0.status_code, 200)
        d0 = r_get0.get_json()
        self.assertIn("http_mail", d0)
        self.assertEqual(d0["http_mail"]["from_email"], "micro.optima.workshops@gmail.com")

        # 2. Save Brevo Cloud HTTPS config with micro.optima.workshops@gmail.com & test sending (/api/smtp/test + direct + campaign)
        r_save = self.client.post(
            "/api/smtp",
            headers=hdrs,
            json={
                "http_mail": {
                    "enabled": True,
                    "provider": "brevo",
                    "from_email": "micro.optima.workshops@gmail.com",
                    "from_name": "MSF GROUP Academy",
                    "api_key": "xkeysib-test-secret-12345",
                }
            },
        )
        self.assertEqual(r_save.status_code, 200)
        self.assertTrue(r_save.get_json()["http_mail"]["secret_configured"])

        r_health = self.client.get("/api/admin/integrations-health")
        self.assertEqual(r_health.status_code, 200)
        smtp_item = next(x for x in r_health.get_json()["items"] if x["key"] == "smtp")
        self.assertTrue(smtp_item["ok"])
        self.assertIn("brevo", smtp_item["detail"])

        ok_resp = MagicMock()
        ok_resp.ok = True
        ok_resp.status_code = 201
        ok_resp.json.return_value = {"messageId": "brevo-ok-1"}
        with patch("campaigns.requests.post", return_value=ok_resp) as mock_http:
            r_test = self.client.post(
                "/api/smtp/test",
                headers=hdrs,
                json={"to_email": "prospect.test@example.com"},
            )
            self.assertEqual(r_test.status_code, 200)
            self.assertTrue(r_test.get_json()["ok"])
            mock_http.assert_called_once()
            call_url = mock_http.call_args[0][0]
            call_json = mock_http.call_args[1]["json"]
            self.assertEqual(call_url, "https://api.brevo.com/v3/smtp/email")
            self.assertEqual(call_json["sender"]["email"], "micro.optima.workshops@gmail.com")
            self.assertEqual(call_json["to"][0]["email"], "prospect.test@example.com")

            # Campaign send via HTTPS Cloud bypasses legacy smtp_config table cleanly
            with db.get_conn() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO contacts (email, full_name, status, tags, workspace_id, created_at, updated_at)
                    VALUES ('camp.https@example.com', 'Camp HTTPS', 'new', 'HTTPS_TEST', 1, '2026-12-09T10:00:00', '2026-12-09T10:00:00')
                    """
                )
            r_camp = self.client.post(
                "/api/campaigns/send",
                headers=hdrs,
                json={"subject": "Bonjour {prenom}", "body": "Message test via Cloud 443", "tag": "HTTPS_TEST"},
            )
            self.assertEqual(r_camp.status_code, 200)
            self.assertGreaterEqual(r_camp.get_json()["sent"], 1)

        # 3. Google Apps Script Webhook relay test
        self.client.post(
            "/api/smtp",
            headers=hdrs,
            json={
                "http_mail": {
                    "enabled": True,
                    "provider": "gas_webhook",
                    "from_email": "micro.optima.workshops@gmail.com",
                    "from_name": "MSF GROUP",
                    "webhook_url": "https://script.google.com/macros/s/AKfy_test/exec",
                    "api_key": "MSF_SECRET",
                }
            },
        )
        gas_resp = MagicMock()
        gas_resp.ok = True
        gas_resp.json.return_value = {"ok": True}
        with patch("campaigns.requests.post", return_value=gas_resp) as mock_gas:
            res_gas = campaigns.send_direct_email(
                to_email="apprenant@example.com",
                subject="Bienvenue MSF",
                body="Texte test",
                to_name="Koffi",
            )
            self.assertTrue(res_gas["ok"])
            self.assertEqual(mock_gas.call_args[0][0], "https://script.google.com/macros/s/AKfy_test/exec")
            self.assertEqual(mock_gas.call_args[1]["json"]["secret"], "MSF_SECRET")

        # 4. Classic SMTP Errno 101 Network unreachable returns friendly French Railway guidance & restores HTTP off cleanly
        self.client.post("/api/smtp", headers=hdrs, json={"http_mail": {"enabled": False}})
        with patch("campaigns.smtplib.SMTP") as mock_smtp_cls:
            mock_srv = mock_smtp_cls.return_value
            mock_srv.connect.side_effect = OSError(101, "Network is unreachable")
            with self.assertRaises(RuntimeError) as ctx:
                campaigns.open_smtp_connection({
                    "host": "smtp.gmail.com",
                    "port": 587,
                    "username": "micro.optima.workshops@gmail.com",
                    "password": "abcd efgh ijkl mnop",
                })
            self.assertIn("Port SMTP 587 bloqué", str(ctx.exception))
            self.assertIn("Envoi Cloud HTTPS", str(ctx.exception))

    def test_40_presidential_contacts_hygiene_and_channel_separation(self):
        # 1. Core sanitization helpers
        self.assertTrue(db.is_real_email("koffi.mensah@entreprise.tg"))
        self.assertFalse(db.is_real_email("wa.22892502728@whatsapp.local"))
        self.assertFalse(db.is_real_email("322892502728@s.whatsapp.net"))
        self.assertFalse(db.is_real_email("cmd.8290be13@catalog.local"))
        self.assertFalse(db.is_real_email("foo@gmail.compccontacts"))

        self.assertEqual(db.repair_glued_email("yannick.agboka@gmail.compccontacts"), "yannick.agboka@gmail.com")
        self.assertEqual(db.repair_glued_email("espoir@yahoo.frpcbenin.csv"), "espoir@yahoo.fr")
        self.assertEqual(db.repair_glued_email("a.b@society.tgpcliste"), "a.b@society.tg")

        self.assertEqual(db.sanitize_phone("+9194272598891380"), "")
        self.assertEqual(db.sanitize_phone("322892502728"), "+22892502728")
        self.assertEqual(db.sanitize_phone("90 12 34 56 / 99 00 11 22"), "+22890123456")

        cleaned_tags = db.clean_contact_tags("Groupe WA, Groupe: FASEG DG YAY, Groupe WA: FASEG DG YAYRA, VIP, vip")
        self.assertEqual(cleaned_tags, "Groupe WA: FASEG DG YAYRA, VIP")

        self.assertEqual(db.classify_email("wa.22892502728@whatsapp.local"), "whatsapp")
        self.assertEqual(db.classify_email("322892502728@s.whatsapp.net"), "whatsapp")
        self.assertEqual(db.classify_email("koffi@msfgroup-togo.com"), "pro")
        self.assertEqual(db.classify_email("koffi@gmail.com"), "perso")

        # 2. Seed dirty database records + child activity
        now = "2026-12-09T15:00:00"
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO contacts (email, first_name, last_name, full_name, phone, company, website, tags, source_type, email_type, lead_score, workspace_id, created_at, updated_at)
                VALUES ('pres.test@gmail.compccontacts', 'Pres', 'Test', 'Pres Test', '+9194272598891380', 'Gmail', 'https://gmail.compccontacts', 'ancienne, VIP', 'gdrive', 'pro', 60, 1, ?, ?)
                """,
                (now, now),
            )
            c_glued_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                """
                INSERT INTO contacts (email, first_name, last_name, full_name, phone, company, tags, source_type, email_type, lead_score, workspace_id, created_at, updated_at)
                VALUES ('wa.22892990011@whatsapp.local', '+22892990011', '', '+22892990011', '+22892990011', '', 'Groupe WA, Groupe: CLUB ANGLAIS, Groupe WA: CLUB ANGLAIS LOME', 'whatsapp_group', 'unknown', 65, 1, ?, ?)
                """,
                (now, now),
            )
            c_wa_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                """
                INSERT INTO contacts (email, first_name, last_name, full_name, phone, company, tags, source_type, email_type, lead_score, workspace_id, created_at, updated_at)
                VALUES ('322892502728@s.whatsapp.net', '', '', '', '', 'Whatsapp', '', 'gdrive', 'pro', 50, 1, ?, ?)
                """,
                (now, now),
            )
            conn.execute(
                """
                INSERT INTO contacts (email, first_name, last_name, full_name, phone, company, tags, source_type, email_type, lead_score, workspace_id, created_at, updated_at)
                VALUES ('pres.test@gmail.com', 'Pres', 'Test', 'Pres Test', '+228 92 99 00 11', '', 'Client VIP', 'manual', 'perso', 40, 1, ?, ?)
                """,
                (now, now),
            )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', 'Historique WA important', ?)",
                (c_wa_id, now),
            )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'note', 'Historique glued', ?)",
                (c_glued_id, now),
            )

        tok = self._get_csrf()
        hdrs = {"X-CSRF-Token": tok}
        r_prev = self.client.post("/api/quality/deep-clean", headers=hdrs, json={"dry_run": True})
        self.assertEqual(r_prev.status_code, 200)
        prev = r_prev.get_json()
        self.assertTrue(prev["dry_run"])
        self.assertGreaterEqual(prev["repaired_glued_emails"], 1)
        self.assertGreaterEqual(prev["converted_wa_jids"], 1)
        self.assertGreaterEqual(prev["cleaned_invalid_phones"], 1)
        self.assertGreaterEqual(prev["merged_duplicates"], 2)

        r_clean = self.client.post("/api/quality/deep-clean", headers=hdrs, json={"dry_run": False})
        self.assertEqual(r_clean.status_code, 200)
        res = r_clean.get_json()
        self.assertFalse(res["dry_run"])

        with db.get_conn() as conn:
            winner = conn.execute("SELECT * FROM contacts WHERE email = 'pres.test@gmail.com'").fetchone()
            self.assertIsNotNone(winner)
            self.assertEqual(winner["phone"], "+22892990011")
            self.assertEqual(winner["company"], "")
            self.assertEqual(winner["website"], "")
            self.assertIn("Groupe WA: CLUB ANGLAIS LOME", winner["tags"])
            self.assertIn("VIP", winner["tags"])
            act_cnt = conn.execute(
                "SELECT COUNT(*) FROM contact_activities WHERE contact_id = ?", (winner["id"],)
            ).fetchone()[0]
            self.assertGreaterEqual(act_cnt, 2)

            wa_conv = conn.execute("SELECT * FROM contacts WHERE email = 'wa.22892502728@whatsapp.local'").fetchone()
            self.assertIsNotNone(wa_conv)
            self.assertEqual(wa_conv["phone"], "+22892502728")
            self.assertEqual(wa_conv["email_type"], "whatsapp")
            self.assertEqual(wa_conv["company"], "")

        # 3. Verify channel separation APIs & exports
        em_items, _ = db.query_contacts(channel="email", workspace_id=1, all_rows=True)
        for item in em_items:
            self.assertTrue(db.is_real_email(item["email"]), f"Synthetic email leaked into email channel: {item['email']}")

        r_emails = self.client.get("/api/contacts/emails")
        self.assertEqual(r_emails.status_code, 200)
        self.assertNotIn("wa.22892502728@whatsapp.local", r_emails.get_json()["emails"])

        r_phones = self.client.get("/api/contacts/phones")
        self.assertEqual(r_phones.status_code, 200)
        self.assertIn("+22892502728", r_phones.get_json()["phones"])

        r_xlsx_wa = self.client.get("/api/export?format=xlsx&channel=whatsapp")
        self.assertEqual(r_xlsx_wa.status_code, 200)
        self.assertIn("contacts_whatsapp_", r_xlsx_wa.headers.get("Content-Disposition", ""))
        r_xlsx_wa.close()

    def test_41_future_lab_jarvis_radar_abm_agent_whatif(self):
        tok = self._get_csrf()
        hdrs = {"X-CSRF-Token": tok}
        now = "2026-12-09T15:30:00"

        # Seed B2B corporate contacts for ABM + inbound signal
        with db.get_conn() as conn:
            for idx, (em, nm, rl, ph) in enumerate([
                ("dg@ecobank-test.tg", "Jean Koffi", "Directeur Général", "+22890112233"),
                ("rh@ecobank-test.tg", "Amina Mensah", "Responsable RH", "+22891223344"),
            ]):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO contacts (email, full_name, role, phone, company, country, email_type, lead_score, status, workspace_id, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 'Ecobank Test', 'Togo', 'pro', 75, 'contacted', 1, ?, ?)
                    """,
                    (em, nm, rl, ph, now, now),
                )
            dg_row = conn.execute("SELECT id FROM contacts WHERE email = 'dg@ecobank-test.tg'").fetchone()
            dg_id = int(dg_row[0])
            conn.execute(
                """
                INSERT OR IGNORE INTO email_logs (tracking_id, contact_id, email, subject, status, opened_count, opened_at, sent_at)
                VALUES ('trk_future_41', ?, 'dg@ecobank-test.tg', 'Offre B2B', 'sent', 3, ?, ?)
                """,
                (dg_id, now, now),
            )

        # 1. JARVIS commands (brief, search, ABM, create_task)
        r_brief = self.client.post("/api/future/jarvis", headers=hdrs, json={"prompt": "Bilan du jour"})
        self.assertEqual(r_brief.status_code, 200)
        self.assertEqual(r_brief.get_json()["intent"], "executive_brief")

        r_task = self.client.post("/api/future/jarvis", headers=hdrs, json={"prompt": "Rappelle-moi demain d'appeler Jean Koffi"})
        self.assertEqual(r_task.status_code, 200)
        self.assertEqual(r_task.get_json()["intent"], "create_task")

        # 2. Intent Radar
        r_radar = self.client.get("/api/future/intent-radar")
        self.assertEqual(r_radar.status_code, 200)
        radar = r_radar.get_json()
        self.assertTrue(radar["ok"])
        self.assertGreaterEqual(len(radar["prospects"]), 1)
        self.assertEqual(len(radar["hourly_heatmap"]), 15)

        # 3. WA Agent 24/7 (config, simulation, inbound draft/handoff, dismiss)
        r_cfg = self.client.post(
            "/api/future/wa-agent/config",
            headers=hdrs,
            json={"enabled": True, "mode": "copilot", "rep_username": "sylvestre", "hours": "24_7"},
        )
        self.assertEqual(r_cfg.status_code, 200)
        self.assertTrue(r_cfg.get_json()["config"]["enabled"])

        r_sim = self.client.post(
            "/api/future/wa-agent/simulate",
            headers=hdrs,
            json={"message": "Bonjour c'est combien le Bootcamp 2027 ?", "push_name": "Koffi"},
        )
        self.assertEqual(r_sim.status_code, 200)
        sim_j = r_sim.get_json()
        self.assertEqual(sim_j["intent"], "bootcamp_2027")
        self.assertIn("?rep=sylvestre", sim_j["reply"])

        import wa_client
        wa_client._maybe_trigger_autopilot("+22890112233", "22890112233@s.whatsapp.net", dg_id, "Jean Koffi", "Je veux acheter le livre Zéro Blocage")
        r_dash = self.client.get("/api/future/wa-agent")
        self.assertEqual(r_dash.status_code, 200)
        logs = r_dash.get_json()["logs"]
        self.assertTrue(any(l["detected_intent"] == "catalogue_livre" and l["status"] == "draft" for l in logs))
        first_log_id = logs[0]["id"]
        r_dis = self.client.post(f"/api/future/wa-agent/drafts/{first_log_id}/dismiss", headers=hdrs)
        self.assertEqual(r_dis.status_code, 200)

        # Turn agent back off after test
        self.client.post("/api/future/wa-agent/config", headers=hdrs, json={"enabled": False, "mode": "copilot"})

        # 4. ABM Corporate Accounts
        r_abm = self.client.get("/api/future/abm?min_contacts=2&q=ecobank-test")
        self.assertEqual(r_abm.status_code, 200)
        accs = r_abm.get_json()["accounts"]
        self.assertTrue(any(a["domain"] == "ecobank-test.tg" and a["contacts_count"] == 2 for a in accs))

        r_tag = self.client.post("/api/future/abm/ecobank-test.tg/tag", headers=hdrs)
        self.assertEqual(r_tag.status_code, 200)
        self.assertEqual(r_tag.get_json()["contacts_tagged"], 2)

        r_pitch = self.client.post("/api/future/abm/ecobank-test.tg/pitch", headers=hdrs)
        self.assertEqual(r_pitch.status_code, 200)
        self.assertIn("ecobank-test.tg", r_pitch.get_json()["email_body"])

        # 5. What-If 90d Simulator + Commit
        r_wi = self.client.post(
            "/api/future/whatif/simulate",
            headers=hdrs,
            json={"offer_key": "bootcamp", "wa_per_week": 200, "email_per_week": 500},
        )
        self.assertEqual(r_wi.status_code, 200)
        self.assertGreater(r_wi.get_json()["projection_90d"]["total_revenue"], 0)

        r_wic = self.client.post(
            "/api/future/whatif/commit",
            headers=hdrs,
            json={"offer_key": "bootcamp", "wa_per_week": 200, "email_per_week": 500},
        )
        self.assertEqual(r_wic.status_code, 200)
        self.assertEqual(r_wic.get_json()["tasks_created"], 3)

    def test_42_team_ops_morning_evening_automation_and_reports(self):
        from unittest.mock import patch
        import team_ops_hub
        import campaigns
        import wa_client

        tok = self._get_csrf()
        hdrs = {"X-CSRF-Token": tok}

        # 1. Dashboard auto-seeds the 9 MSF GROUP operational profiles
        r_dash = self.client.get("/api/team-ops/dashboard")
        self.assertEqual(r_dash.status_code, 200)
        dash = r_dash.get_json()
        self.assertTrue(dash["ok"])
        members = dash["members"]
        self.assertEqual(len(members), 9)
        by_role = {m["role_key"]: m for m in members}
        self.assertIn("fondateur", by_role)
        self.assertIn("assistante_1", by_role)
        self.assertIn("commercial_5", by_role)

        # 2. Configure coordinates for Fondateur (director) and Assistante #1
        fond = by_role["fondateur"]
        ass1 = by_role["assistante_1"]
        r_u1 = self.client.put(
            f"/api/team-ops/members/{fond['id']}",
            headers=hdrs,
            json={"email": "fondateur@msfgroup.tg", "phone": "+22890000001"},
        )
        self.assertEqual(r_u1.status_code, 200)
        r_u2 = self.client.put(
            f"/api/team-ops/members/{ass1['id']}",
            headers=hdrs,
            json={"email": "accueil@msfgroup.tg", "phone": "+22890000003"},
        )
        self.assertEqual(r_u2.status_code, 200)

        # 3. Preview corporate HTML Email & WhatsApp (morning + evening + recap)
        r_prev_m = self.client.get(f"/api/team-ops/members/{ass1['id']}/preview?kind=morning")
        self.assertEqual(r_prev_m.status_code, 200)
        pm = r_prev_m.get_json()
        self.assertIn("Feuille de Route du Jour", pm["subject"])
        self.assertIn("<table", pm["html"])
        self.assertIn("PLAN D'ACTION OFFICIEL", pm["html"])
        self.assertIn("12B", pm["html"])
        self.assertIn(f"/rapport-equipe/{ass1['report_token']}", pm["whatsapp"])

        r_prev_e = self.client.get(f"/api/team-ops/members/{ass1['id']}/preview?kind=evening")
        self.assertEqual(r_prev_e.status_code, 200)
        self.assertIn("Clôture Caisse", r_prev_e.get_json()["html"])

        # 4. Dispatch morning wave (mock WA & Email relays) and verify idempotency
        wa_calls = []
        em_calls = []

        def fake_wa(phone="", text="", **kwargs):
            wa_calls.append((phone, text))
            return {"ok": True, "id": f"wa_{len(wa_calls)}"}

        def fake_em(to_email="", subject="", body="", **kwargs):
            em_calls.append((to_email, subject, body))
            return {"ok": True}

        with patch.object(wa_client, "send_message", side_effect=fake_wa), \
             patch.object(campaigns, "send_direct_email", side_effect=fake_em):
            r_disp = self.client.post("/api/team-ops/dispatch", headers=hdrs, json={"kind": "morning", "force": False})
            self.assertEqual(r_disp.status_code, 200)
            dj = r_disp.get_json()
            self.assertTrue(dj["ok"])
            self.assertEqual(dj["wa_sent"], 2)
            self.assertEqual(dj["email_sent"], 2)
            self.assertEqual(len(wa_calls), 2)
            self.assertEqual(len(em_calls), 2)

            # Second call with force=False must not duplicate today's morning wave
            r_disp2 = self.client.post("/api/team-ops/dispatch", headers=hdrs, json={"kind": "morning", "force": False})
            self.assertEqual(r_disp2.status_code, 200)
            dj2 = r_disp2.get_json()
            self.assertEqual(dj2["wa_sent"], 0)
            self.assertEqual(dj2["email_sent"], 0)

        # 5. Public mobile report form GET + POST for Assistante #1 (including Caisse 12B)
        r_form = self.client.get(f"/rapport-equipe/{ass1['report_token']}")
        self.assertEqual(r_form.status_code, 200)
        self.assertIn("12B", r_form.get_data(as_text=True))

        with patch.object(wa_client, "send_message", return_value={"ok": True}):
            r_sub = self.client.post(
                f"/rapport-equipe/{ass1['report_token']}/submit",
                json={
                    "completed_tasks": ["a1_1", "a1_2", "a1_5"],
                    "contacts_made": 18,
                    "rdv_booked": 5,
                    "sales_closed": 2,
                    "revenue_declared": 95000,
                    "cash_receipts_12b": 2,
                    "cash_amount": 45000,
                    "mobile_money_amount": 50000,
                    "highlights": "2 inscriptions Bootcamp confirmées",
                    "blockers": "",
                    "tomorrow_priority": "Relancer 6 prospects chauds",
                },
            )
            self.assertEqual(r_sub.status_code, 200)
            self.assertTrue(r_sub.get_json()["ok"])

        # 6. Reports summary, evening skip for already-submitted member, & director recap dispatch
        r_rep = self.client.get("/api/team-ops/reports")
        self.assertEqual(r_rep.status_code, 200)
        rep = r_rep.get_json()
        self.assertEqual(rep["submitted_count"], 1)
        self.assertEqual(rep["totals"]["cash_receipts_12b"], 2)
        self.assertEqual(rep["totals"]["revenue_declared"], 95000.0)

        with patch.object(wa_client, "send_message", side_effect=fake_wa), \
             patch.object(campaigns, "send_direct_email", side_effect=fake_em):
            # Evening wave must skip assistante_1 (already submitted today) and notify only fondateur
            r_ev = self.client.post("/api/team-ops/dispatch", headers=hdrs, json={"kind": "evening", "force": False})
            self.assertEqual(r_ev.status_code, 200)
            self.assertEqual(r_ev.get_json()["wa_sent"], 1)
            self.assertEqual(r_ev.get_json()["email_sent"], 1)

            r_rec = self.client.post("/api/team-ops/dispatch", headers=hdrs, json={"kind": "director_recap", "force": True})
            self.assertEqual(r_rec.status_code, 200)
            self.assertEqual(r_rec.get_json()["wa_sent"], 1)
            self.assertEqual(r_rec.get_json()["email_sent"], 1)

        # 7. Schedule settings + tick sanity check
        r_cfg = self.client.post(
            "/api/team-ops/settings",
            headers=hdrs,
            json={"enabled": True, "morning_time": "07:30", "evening_time": "17:45", "recap_time": "18:30", "active_days": "mon,tue,wed,thu,fri,sat", "tz_offset": "0"},
        )
        self.assertEqual(r_cfg.status_code, 200)
        self.assertTrue(r_cfg.get_json()["settings"]["enabled"])
        with patch.object(wa_client, "send_message", side_effect=fake_wa), \
             patch.object(campaigns, "send_direct_email", side_effect=fake_em):
            tick = team_ops_hub.run_scheduled_team_ops_tick(1)
            self.assertIn("ran", tick)

    def test_43_autonomy_pack1_backups_watchdog_unpaid_finance_payroll_stock(self):
        from datetime import datetime
        from unittest.mock import patch
        import autonomy_hub
        import campaigns
        import gdrive_client
        import payments_hub
        import wa_client

        tok = self._get_csrf()
        hdrs = {"X-CSRF-Token": tok}
        ym = datetime.now().strftime("%Y-%m")

        # 1. Dashboard auto-seeds 4 MSF inventory items
        r_dash = self.client.get(f"/api/autonomy/dashboard?month={ym}")
        self.assertEqual(r_dash.status_code, 200)
        dj = r_dash.get_json()
        self.assertTrue(dj["ok"])
        rev_before = dj["pnl"]["revenue"]
        exp_before = dj["pnl"]["expenses_total"]
        items = dj["inventory"]["items"]
        self.assertEqual(len(items), 4)
        livre = next(i for i in items if i["sku"] == "LIVRE-ZB")

        # 2. Backup local + mocked Google Drive upload + gzip download
        with patch.object(gdrive_client, "upload_backup", return_value=(True, "Mock Drive OK", "")):
            r_bk = self.client.post("/api/autonomy/backup/run", headers=hdrs, json={"upload_to_drive": True})
        self.assertEqual(r_bk.status_code, 200)
        bk = r_bk.get_json()
        self.assertTrue(bk["ok"])
        self.assertTrue(bk["drive_uploaded"])
        self.assertTrue(bk["filename"].endswith(".db.gz"))

        r_dl = self.client.get(f"/api/autonomy/backup/download/{bk['filename']}")
        self.assertEqual(r_dl.status_code, 200)
        self.assertEqual(r_dl.data[:2], b"\x1f\x8b")
        r_dl.close()

        # 3. WA Watchdog: config + disconnect alert + recovery notice
        self.client.post(
            "/api/autonomy/config",
            headers=hdrs,
            json={"wa_watchdog_enabled": True, "wa_alert_emails": "alerte@msfgroup.tg", "unpaid_grace_days": 0},
        )
        sent_emails = []

        def fake_email(to_email="", subject="", body="", **kwargs):
            sent_emails.append((to_email, subject))
            return {"ok": True}

        with patch.object(wa_client, "bridge_get", return_value={"state": "offline"}), \
             patch.object(campaigns, "send_direct_email", side_effect=fake_email):
            self.client.post("/api/autonomy/wa-watchdog/check", headers=hdrs, json={})
            r_wd2 = self.client.post("/api/autonomy/wa-watchdog/check", headers=hdrs, json={})
            self.assertEqual(r_wd2.status_code, 200)
            self.assertTrue(r_wd2.get_json()["alert_sent"])

        with patch.object(wa_client, "bridge_get", return_value={"state": "connected", "me": {"id": "22890000001"}}), \
             patch.object(campaigns, "send_direct_email", side_effect=fake_email):
            r_rec = self.client.post("/api/autonomy/wa-watchdog/check", headers=hdrs, json={})
            self.assertEqual(r_rec.status_code, 200)
            self.assertTrue(r_rec.get_json()["recovery_sent"])
        self.assertGreaterEqual(len(sent_emails), 2)
        self.assertTrue(any(em == "alerte@msfgroup.tg" for em, _ in sent_emails))

        # 4. Unpaid tuition reminder wave + cooldown enforcement
        payments_hub.create_payment({
            "student_name": "Koffi Etudiant",
            "student_phone": "+22890123456",
            "student_email": "koffi@test.tg",
            "course_name": "Bootcamp Express 2027",
            "total_fee": 45000,
            "amount_paid": 20000,
            "payment_method": "TMoney",
            "rep_username": "adelin",
            "paid_at": f"{ym}-01",
            "workspace_id": 1,
        })
        with patch.object(wa_client, "bridge_post", return_value={"ok": True}), \
             patch.object(campaigns, "send_direct_email", side_effect=fake_email):
            r_unp = self.client.post("/api/autonomy/unpaid/run", headers=hdrs, json={"force": False})
            self.assertEqual(r_unp.status_code, 200)
            uj = r_unp.get_json()
            self.assertEqual(uj["wa_sent"], 1)
            self.assertEqual(uj["email_sent"], 1)

            # Second wave without force skips due to cooldown
            r_unp2 = self.client.post("/api/autonomy/unpaid/run", headers=hdrs, json={"force": False})
            self.assertEqual(r_unp2.get_json()["wa_sent"], 0)
            self.assertEqual(r_unp2.get_json()["email_sent"], 0)

        # 5. Expenses, P&L & Payroll generation + paid auto-expense + CSV export
        r_ex = self.client.post(
            "/api/autonomy/expenses",
            headers=hdrs,
            json={"expense_date": f"{ym}-05", "category": "Loyer & Charges", "center": "Avédji", "label": "Loyer Mensuel", "amount": 5000},
        )
        self.assertEqual(r_ex.status_code, 201)

        r_pg = self.client.post("/api/autonomy/payroll/generate", headers=hdrs, json={"month_ym": ym})
        self.assertEqual(r_pg.status_code, 200)
        prows = r_pg.get_json()["rows"]
        self.assertEqual(len(prows), 9)
        first_id = prows[0]["id"]

        r_pu = self.client.put(
            f"/api/autonomy/payroll/{first_id}",
            headers=hdrs,
            json={"base_salary": 3000, "bonus_amount": 500, "status": "paid", "auto_log_expense": True},
        )
        self.assertEqual(r_pu.status_code, 200)
        self.assertEqual(r_pu.get_json()["row"]["status"], "paid")
        self.assertEqual(r_pu.get_json()["row"]["net_payable"], 3500.0)

        r_pexp = self.client.get(f"/api/autonomy/payroll/export?month={ym}")
        self.assertEqual(r_pexp.status_code, 200)
        self.assertIn("Collaborateur", r_pexp.get_data(as_text=True))

        pnl = self.client.get(f"/api/autonomy/dashboard?month={ym}").get_json()["pnl"]
        self.assertEqual(pnl["revenue"], rev_before + 20000.0)
        self.assertEqual(pnl["expenses_total"], exp_before + 8500.0)
        self.assertEqual(pnl["net_profit"], pnl["revenue"] - pnl["total_costs"])

        # 6. Physical inventory movements & rep holdings
        for mv in (
            {"item_id": livre["id"], "movement_type": "in_supplier", "center": "Avédji", "quantity": 50},
            {"item_id": livre["id"], "movement_type": "transfer_to_agoe", "quantity": 15},
            {"item_id": livre["id"], "movement_type": "assign_rep", "center": "Avédji", "quantity": 10, "rep_username": "adelin"},
            {"item_id": livre["id"], "movement_type": "sale_rep", "quantity": 4, "rep_username": "adelin", "reference": "12B-004"},
        ):
            r_mv = self.client.post("/api/autonomy/inventory/movements", headers=hdrs, json=mv)
            self.assertEqual(r_mv.status_code, 200)

        inv = self.client.get(f"/api/autonomy/dashboard?month={ym}").get_json()["inventory"]
        livre_after = next(i for i in inv["items"] if i["sku"] == "LIVRE-ZB")
        self.assertEqual(livre_after["stock_avedji"], 25)
        self.assertEqual(livre_after["stock_agoe"], 15)
        self.assertEqual(livre_after["in_rep_hands"], 6)
        rep_adelin = next(r for r in inv["rep_holdings"] if r["rep_username"] == "adelin")
        self.assertEqual(rep_adelin["on_hand"], 6)
        self.assertEqual(rep_adelin["cash_due_fcfa"], 60000.0)

    def test_44_autonomy_pack2_mobile_money_gateway_and_academy_certificates(self):
        import hashlib
        import hmac
        import json
        from unittest.mock import patch
        import academy_hub
        import campaigns
        import catalog_hub
        import wa_client

        tok = self._get_csrf()
        hdrs = {"X-CSRF-Token": tok}

        # 1. Configure PayGate Togo gateway & init checkout session + catalog order link
        gw_secret = "whsec_pack2_test_999"
        r_gw = self.client.post(
            "/api/payments/gateway",
            headers=hdrs,
            json={
                "enabled": True,
                "provider": "paygate",
                "mode": "sandbox",
                "public_key": "pg_token_msf_demo",
                "webhook_secret": gw_secret,
                "auto_send_receipt": True,
            },
        )
        self.assertEqual(r_gw.status_code, 200)
        self.assertEqual(r_gw.get_json()["provider"], "paygate")

        r_chk = self.client.post(
            "/api/checkout/init",
            json={
                "amount": 10000,
                "ref": "CMD-PG-44",
                "customer_name": "Koffi Mensah",
                "customer_phone": "+22890112244",
                "description": "Livre Zéro Blocage",
            },
        )
        self.assertEqual(r_chk.status_code, 201)
        chk = r_chk.get_json()
        self.assertIn("https://paygateglobal.com/v1/page", chk["checkout_url"])
        self.assertIn("CMD-PG-44", chk["checkout_url"])

        # 2. Catalog order auto-generates checkout_url & FedaPay HMAC t=...,s=... webhook fulfills order end-to-end
        items = catalog_hub.list_items(1, active_only=True)
        ord_res = catalog_hub.create_order({
            "item_id": items[0]["id"],
            "quantity": 1,
            "customer_name": "Afiwa Togo",
            "customer_phone": "+22891556677",
            "customer_email": "afiwa@test.tg",
            "payment_method": "TMoney",
            "rep_username": "adelin",
        }, workspace_id=1)
        self.assertTrue(ord_res["ok"])
        self.assertIn("paygateglobal.com", ord_res.get("checkout_url", ""))
        oref = ord_res["order_ref"]

        fp_payload = json.dumps({
            "entity": {
                "status": "approved",
                "reference": f"FP-{oref}",
                "amount": ord_res["total_amount"],
                "custom_metadata": {"order_ref": oref},
                "customer": {"firstname": "Afiwa", "lastname": "Togo", "email": "afiwa@test.tg"},
            }
        }).encode("utf-8")
        ts = "1797000000"
        sig_hex = hmac.new(gw_secret.encode("utf-8"), f"{ts}.".encode("utf-8") + fp_payload, hashlib.sha256).hexdigest()

        with patch.object(wa_client, "send_message", return_value={"ok": True}), \
             patch.object(campaigns, "send_direct_email", return_value={"ok": True}):
            r_wh = self.client.post(
                "/api/webhooks/gateway/fedapay?ws=1",
                data=fp_payload,
                content_type="application/json",
                headers={"X-FedaPay-Signature": f"t={ts},s={sig_hex}"},
            )
            self.assertIn(r_wh.status_code, (200, 201))
            wj = r_wh.get_json()
            self.assertTrue(wj["ok"])
            self.assertEqual(wj["fulfilled_type"], "catalog_order")

        r_sim = self.client.post("/api/payments/gateway/simulate", headers=hdrs, json={"amount": 5000, "customer_name": "Sim Client"})
        self.assertIn(r_sim.status_code, (200, 201))
        self.assertTrue(r_sim.get_json()["ok"])

        sess_list = self.client.get("/api/payments/gateway/sessions").get_json()["sessions"]
        self.assertTrue(any(s["order_ref"] == "CMD-PG-44" for s in sess_list))

        # Disable gateway back so other tests don't make external checkout calls
        self.client.post("/api/payments/gateway", headers=hdrs, json={"enabled": False})

        # 3. Academy Hub: auto-seed cohorts, create cohort, enroll, QR check-in, eval, & PDF certificate
        r_acad = self.client.get("/api/academy/dashboard")
        self.assertEqual(r_acad.status_code, 200)
        self.assertGreaterEqual(len(r_acad.get_json()["cohorts"]), 2)

        r_coh = self.client.post(
            "/api/academy/cohorts",
            headers=hdrs,
            json={"code": "VIP-44", "title": "Bootcamp Test 44", "center": "Agoè", "instructor_name": "Sylvestre", "tuition_fee": 45000},
        )
        self.assertEqual(r_coh.status_code, 201)
        coh_id = r_coh.get_json()["id"]

        r_enr = self.client.post(
            "/api/academy/enrollments",
            headers=hdrs,
            json={
                "cohort_id": coh_id,
                "student_name": "Kodjo Etudiant",
                "student_phone": "+22892334455",
                "student_email": "kodjo@msf.tg",
                "level_start": "A1",
                "score_start": 38,
            },
        )
        self.assertEqual(r_enr.status_code, 201)
        eid = r_enr.get_json()["id"]

        r_ses = self.client.post(
            "/api/academy/sessions",
            headers=hdrs,
            json={"cohort_id": coh_id, "session_date": "2026-12-11", "topic": "Business Pitch"},
        )
        self.assertEqual(r_ses.status_code, 201)
        ptok = r_ses.get_json()["checkin_token"]

        # Public QR attendance page + self check-in
        r_pget = self.client.get(f"/presence/{ptok}")
        self.assertEqual(r_pget.status_code, 200)
        self.assertIn("Business Pitch", r_pget.get_data(as_text=True))

        r_ppost = self.client.post(f"/presence/{ptok}/checkin", json={"query": "+22892334455"})
        self.assertEqual(r_ppost.status_code, 200)
        self.assertEqual(r_ppost.get_json()["student_name"], "Kodjo Etudiant")

        # Update eval & issue verified official certificate
        r_eval = self.client.put(
            f"/api/academy/enrollments/{eid}",
            headers=hdrs,
            json={"level_end": "B2", "score_end": 88},
        )
        self.assertEqual(r_eval.status_code, 200)

        with patch.object(wa_client, "send_message", return_value={"ok": True}) as m_wa, \
             patch.object(campaigns, "send_direct_email", return_value={"ok": True}) as m_em:
            r_cert = self.client.post(f"/api/academy/enrollments/{eid}/certificate", headers=hdrs, json={"send_notifications": True})
            self.assertEqual(r_cert.status_code, 200)
            cj = r_cert.get_json()
            self.assertTrue(cj["certificate_code"].startswith("CERT-MSF-"))
            self.assertTrue(cj["wa_sent"])
            self.assertTrue(cj["email_sent"])
            self.assertTrue(m_wa.called and m_em.called)

        # Public diploma verification page
        r_cpub = self.client.get(f"/certificat/{cj['certificate_code']}")
        self.assertEqual(r_cpub.status_code, 200)
        html_cert = r_cpub.get_data(as_text=True)
        self.assertIn("Kodjo Etudiant", html_cert)
        self.assertIn(cj["certificate_code"], html_cert)
        self.assertIn("88 / 100", html_cert)

    def test_45_autonomy_pack3_governance_sop_hr_portals_and_codir_digest(self):
        from unittest.mock import patch
        import academy_hub
        import campaigns
        import db
        import wa_client

        tok = self._get_csrf()
        hdrs = {"X-CSRF-Token": tok}

        # 1. Governance dashboard auto-seeds 5 SOPs & computes autonomy readiness score
        r_dash = self.client.get("/api/governance/dashboard")
        self.assertEqual(r_dash.status_code, 200)
        gd = r_dash.get_json()
        self.assertTrue(gd["ok"])
        self.assertEqual(len(gd["sops"]), 5)
        self.assertGreaterEqual(gd["score"]["score_pct"], 0)
        self.assertLessEqual(gd["score"]["score_pct"], 100)

        # 2. Delegated approvals: auto-approved under 10k limit & pending + WA alert above 10k
        r_auto = self.client.post(
            "/api/governance/approvals",
            headers=hdrs,
            json={"requester_name": "Assistante #1", "kind": "expense", "center": "Avédji", "title": "Encre imprimante", "amount": 8000},
        )
        self.assertEqual(r_auto.status_code, 201)
        aj = r_auto.get_json()
        self.assertEqual(aj["status"], "auto_approved")
        self.assertIsNotNone(aj["auto_logged_expense_id"])

        with patch.object(wa_client, "send_message", return_value={"ok": True}):
            r_pend = self.client.post(
                "/api/governance/approvals",
                headers=hdrs,
                json={"requester_name": "Pro RH", "kind": "expense", "center": "Agoè", "title": "Sonorisation Journée", "amount": 75000},
            )
            self.assertEqual(r_pend.status_code, 201)
            pj = r_pend.get_json()
            self.assertEqual(pj["status"], "pending")

        r_dec = self.client.post(
            f"/api/governance/approvals/{pj['id']}/decide",
            headers=hdrs,
            json={"decision": "approved", "note": "Validé pour Agoè"},
        )
        self.assertEqual(r_dec.status_code, 200)
        dj = r_dec.get_json()
        self.assertEqual(dj["status"], "approved")
        self.assertIsNotNone(dj["auto_logged_expense_id"])

        # 3. Public team check-in (/pointage-equipe) + late detection
        r_ptg = self.client.get("/pointage-equipe")
        self.assertEqual(r_ptg.status_code, 200)
        r_ptp = self.client.post(
            "/pointage-equipe/submit",
            json={"query": "Assistante #1", "location": "Avédji", "action": "in", "time_hhmm": "09:05"},
        )
        self.assertEqual(r_ptp.status_code, 200)
        self.assertEqual(r_ptp.get_json()["status"], "late")
        r_out = self.client.post(
            "/pointage-equipe/submit",
            json={"query": "Assistante #1", "action": "out", "time_hhmm": "18:05"},
        )
        self.assertEqual(r_out.status_code, 200)

        # 4. Public careers page (/rejoindre-msf) + 1-click hire into team_ops_members
        r_car = self.client.get("/rejoindre-msf")
        self.assertEqual(r_car.status_code, 200)
        r_app = self.client.post(
            "/rejoindre-msf/apply",
            json={
                "full_name": "Yao Recrutement",
                "phone": "+22893445566",
                "email": "yao@msf-test.tg",
                "target_role": "Commercial Terrain",
                "zone": "Agoè",
            },
        )
        self.assertEqual(r_app.status_code, 201)
        cand_id = r_app.get_json()["id"]

        r_hire = self.client.post(f"/api/governance/hr/candidates/{cand_id}/hire", headers=hdrs)
        self.assertEqual(r_hire.status_code, 200)
        self.assertTrue(r_hire.get_json()["ok"])
        with db.get_conn() as conn:
            m_row = conn.execute("SELECT * FROM team_ops_members WHERE full_name = 'Yao Recrutement'").fetchone()
        self.assertIsNotNone(m_row)

        # 5. Public Student Portal (/espace-apprenant) & Instructor Portal (/espace-formateur/<code>)
        cohorts = academy_hub.list_cohorts(1)
        target_code = cohorts[0]["code"]
        academy_hub.enroll_student(1, {
            "cohort_id": cohorts[0]["id"],
            "student_name": "Ama Apprenante",
            "student_phone": "+22891887766",
            "student_email": "ama@msf-test.tg",
            "level_start": "A1",
        })

        r_sp = self.client.get("/espace-apprenant")
        self.assertEqual(r_sp.status_code, 200)
        r_spl = self.client.post("/espace-apprenant/lookup", json={"query": "+22891887766"})
        self.assertEqual(r_spl.status_code, 200)
        sp_json = r_spl.get_json()
        self.assertTrue(sp_json["ok"])
        self.assertEqual(sp_json["student_name"], "Ama Apprenante")
        self.assertGreaterEqual(len(sp_json["enrollments"]), 1)

        r_ip = self.client.get(f"/espace-formateur/{target_code}")
        self.assertEqual(r_ip.status_code, 200)
        r_ips = self.client.post(
            f"/espace-formateur/{target_code}/session",
            json={"session_date": "2026-12-11", "topic": "Prononciation Business"},
        )
        self.assertEqual(r_ips.status_code, 201)
        sid = r_ips.get_json()["id"]
        enr_id = sp_json["enrollments"][0]["id"]
        r_ipa = self.client.post(
            f"/espace-formateur/{target_code}/attendance",
            json={"session_id": sid, "records": [{"enrollment_id": enr_id, "status": "present"}]},
        )
        self.assertEqual(r_ipa.status_code, 200)
        self.assertEqual(r_ipa.get_json()["saved"], 1)

        # 6. Weekly CODIR Digest dispatch
        with patch.object(wa_client, "send_message", return_value={"ok": True}), \
             patch.object(campaigns, "send_direct_email", return_value={"ok": True}):
            r_cod = self.client.post("/api/governance/codir-digest/send", headers=hdrs)
            self.assertEqual(r_cod.status_code, 200)
            self.assertTrue(r_cod.get_json()["ok"])

    def test_46_workshop_avance_2027_full_integration(self):
        import os
        import catalog_hub

        tok = self._get_csrf()
        hdrs = {"X-CSRF-Token": tok}

        # 1. Flyer image exists and is served HTTP 200
        self.assertTrue(os.path.isfile("static/flyers/workshop-avance-2027.jpg"))
        r_img = self.client.get("/static/flyers/workshop-avance-2027.jpg")
        self.assertEqual(r_img.status_code, 200)
        r_img.close()

        # 2. Public Event page shows all 4 tariffs, 5 steps & hybrid selector
        import html as _html
        r_pg = self.client.get("/event/workshop-avance-2027")
        self.assertEqual(r_pg.status_code, 200)
        html_pg = _html.unescape(r_pg.get_data(as_text=True))
        for token in ("Prenez de l'Avance sur 2027", "3 500", "5 000", "10 000", "15 000", "Live Build App", "En ligne", "workshop-avance-2027.jpg"):
            self.assertIn(token, html_pg)

        # 3. Register with etudiant_duo (5 000) & pro_duo (15 000) + attendance_mode
        r_reg1 = self.client.post(
            "/api/events/workshop-avance-2027/register",
            json={
                "full_name": "Kofi Étudiant Duo",
                "phone": "+22890778899",
                "ticket_tier": "etudiant_duo",
                "attendance_mode": "En ligne",
                "rep": "sylvestre",
            },
        )
        self.assertEqual(r_reg1.status_code, 201)
        rj1 = r_reg1.get_json()
        self.assertEqual(rj1["ticket_tier"], "etudiant_duo")
        self.assertEqual(rj1["ticket_price"], 5000.0)
        self.assertEqual(self.client.get(f"/event/ticket/{rj1['ticket_code']}").status_code, 200)

        r_reg2 = self.client.post(
            "/api/events/workshop-avance-2027/register",
            json={
                "full_name": "Akossiwa Pro Duo",
                "phone": "+22891778899",
                "ticket_tier": "pro_duo",
                "attendance_mode": "En salle (Avédji)",
            },
        )
        self.assertEqual(r_reg2.status_code, 201)
        self.assertEqual(r_reg2.get_json()["ticket_price"], 15000.0)

        # 4. All 4 Workshop items in catalog & /catalogue
        catalog_hub._CATALOG_SEEDED_WS.clear()
        slugs = {it["slug"] for it in catalog_hub.list_items(1, active_only=True)}
        for s in (
            "pole2-workshop-avance-2027-etudiant",
            "pole2-workshop-avance-2027-etudiant-duo",
            "pole2-workshop-avance-2027-pro",
            "pole2-workshop-avance-2027-pro-duo",
        ):
            self.assertIn(s, slugs)
        self.assertIn("Workshop « Prenez de l'Avance sur 2027 »", _html.unescape(self.client.get("/catalogue").get_data(as_text=True)))

        # 5. WhatsApp Agent 24/7 recognizes Workshop Avance 2027
        r_wa = self.client.post(
            "/api/future/wa-agent/simulate",
            headers=hdrs,
            json={"message": "Bonjour je veux les tarifs du Workshop Prenez de l'Avance sur 2027", "push_name": "Koffi"},
        )
        self.assertEqual(r_wa.status_code, 200)
        wj = r_wa.get_json()
        self.assertEqual(wj["intent"], "workshop_avance_2027")
        self.assertIn("/event/workshop-avance-2027", wj["reply"])

    def test_47_three_flagship_90_practical_formations(self):
        import html as _html
        import os
        import academy_hub
        import catalog_hub

        tok = self._get_csrf()
        hdrs = {"X-CSRF-Token": tok}

        specs = [
            (
                "ia-recherche-scientifique",
                "ia-recherche-scientifique.jpg",
                "Recherche Scientifique",
                ("25 000", "50 000", "120 000", "Zotero", "IMRAD"),
                "institution",
                120000.0,
                "pole2-ia-recherche-scientifique",
                "IARS-2027",
                "Bonjour je prépare ma thèse, infos sur IA et recherche scientifique ?",
                "ia_recherche",
            ),
            (
                "certificat-puericulture-petite-enfance",
                "certificat-puericulture-petite-enfance.jpg",
                "Puériculture",
                ("45 000", "75 000", "180 000", "Montessori", "Nouveau-Né", "Mawougna Marie-Claire"),
                "institution",
                180000.0,
                "pole1-certificat-puericulture-petite-enfance",
                "CUPPE-2027",
                "Je veux m'inscrire au certificat en puériculture petite enfance",
                "puericulture",
            ),
            (
                "automatisation-sante",
                "automatisation-sante.jpg",
                "Santé",
                ("30 000", "65 000", "160 000", "Bot WhatsApp", "Pharmacie"),
                "institution",
                160000.0,
                "pole3-automatisation-sante",
                "AUTOSANTE-2027",
                "Comment automatiser ma clinique ou pharmacie pour la santé ?",
                "automatisation_sante",
            ),
        ]

        catalog_hub._CATALOG_SEEDED_WS.clear()
        academy_hub._COHORTS_SEEDED_WS.clear()
        cat_slugs = {it["slug"] for it in catalog_hub.list_items(1, active_only=True)}
        coh_codes = {c["code"] for c in academy_hub.list_cohorts(1)}

        for slug, flyer, title_kw, tokens, test_tier, exp_price, cat_slug, coh_code, wa_msg, wa_intent in specs:
            self.assertTrue(os.path.isfile(f"static/flyers/{flyer}"))
            r_img = self.client.get(f"/static/flyers/{flyer}")
            self.assertEqual(r_img.status_code, 200)
            r_img.close()

            r_pg = self.client.get(f"/event/{slug}")
            self.assertEqual(r_pg.status_code, 200)
            body = _html.unescape(r_pg.get_data(as_text=True))
            self.assertIn(title_kw, body)
            self.assertIn("90 % Pratique", body)
            for t in tokens:
                self.assertIn(t, body)

            r_reg = self.client.post(
                f"/api/events/{slug}/register",
                json={
                    "full_name": f"Test {coh_code}",
                    "phone": "+22890119988",
                    "ticket_tier": test_tier,
                    "attendance_mode": "En ligne",
                },
            )
            self.assertEqual(r_reg.status_code, 201)
            rj = r_reg.get_json()
            self.assertEqual(rj["ticket_price"], exp_price)
            self.assertEqual(self.client.get(f"/event/ticket/{rj['ticket_code']}").status_code, 200)

            self.assertIn(cat_slug, cat_slugs)
            self.assertIn(coh_code, coh_codes)
            r_ip = self.client.get(f"/espace-formateur/{coh_code}")
            self.assertEqual(r_ip.status_code, 200)
            if coh_code == "CUPPE-2027":
                self.assertIn("Mawougna Marie-Claire", r_ip.get_data(as_text=True))

            r_wa = self.client.post(
                "/api/future/wa-agent/simulate",
                headers=hdrs,
                json={"message": wa_msg, "push_name": "Koffi"},
            )
            self.assertEqual(r_wa.status_code, 200)
            wj = r_wa.get_json()
            self.assertEqual(wj["intent"], wa_intent)
            self.assertIn(f"/event/{slug}", wj["reply"])

    def test_48_home_tuition_kids_8_16_full_integration(self):
        import html as _html
        import academy_hub
        import catalog_hub

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # 1. Adapted French HD poster
        self.assertTrue(os.path.isfile("static/flyers/home-tuition-kids-8-16.jpg"))
        self.assertGreater(os.path.getsize("static/flyers/home-tuition-kids-8-16.jpg"), 50000)
        r_img = self.client.get("/static/flyers/home-tuition-kids-8-16.jpg")
        self.assertEqual(r_img.status_code, 200)
        r_img.close()

        # 2. Public event page
        r_pg = self.client.get("/event/home-tuition-kids-8-16")
        self.assertEqual(r_pg.status_code, 200)
        body = _html.unescape(r_pg.get_data(as_text=True))
        for tok in ("Home Tuition", "8", "16", "35 000", "60 000", "95 000", "2 séances", "À domicile (Lomé)"):
            self.assertIn(tok, body)

        # 3. Registration tiers + hybrid attendance_mode
        for tier_key, expected_price, mode in [
            ("mensuel_1", 35000.0, "À domicile (Lomé)"),
            ("fratrie_2", 60000.0, "À domicile (Lomé)"),
            ("trimestre", 95000.0, "En ligne"),
        ]:
            r_reg = self.client.post(
                "/api/events/home-tuition-kids-8-16/register",
                json={
                    "full_name": f"Parent {tier_key}",
                    "phone": "+22890127788",
                    "ticket_tier": tier_key,
                    "attendance_mode": mode,
                },
            )
            self.assertEqual(r_reg.status_code, 201)
            rj = r_reg.get_json()
            self.assertEqual(rj["ticket_price"], expected_price)
            self.assertEqual(self.client.get(f"/event/ticket/{rj['ticket_code']}").status_code, 200)

        # 4. Catalog + Public /catalogue
        catalog_hub._CATALOG_SEEDED_WS.clear()
        items = catalog_hub.list_items(1, active_only=True)
        ht_item = next((it for it in items if it["slug"] == "pole1-home-tuition-kids-8-16"), None)
        self.assertIsNotNone(ht_item)
        self.assertEqual(float(ht_item["price"]), 35000.0)
        self.assertEqual(ht_item["image_url"], "/static/flyers/home-tuition-kids-8-16.jpg")
        r_cat = self.client.get("/catalogue")
        self.assertEqual(r_cat.status_code, 200)
        self.assertIn("Home Tuition Kids", _html.unescape(r_cat.get_data(as_text=True)))

        # 5. Academy Cohort HOMEKIDS-2027 + Instructor Portal
        academy_hub._COHORTS_SEEDED_WS.clear()
        cohs = academy_hub.list_cohorts(1)
        hk_coh = next((c for c in cohs if c["code"] == "HOMEKIDS-2027"), None)
        self.assertIsNotNone(hk_coh)
        self.assertEqual(float(hk_coh["tuition_fee"]), 35000.0)
        self.assertEqual(self.client.get("/espace-formateur/HOMEKIDS-2027").status_code, 200)

        # 6. WhatsApp Agent 24/7 intent
        r_wa = self.client.post(
            "/api/future/wa-agent/simulate",
            headers=hdrs,
            json={"message": "Bonjour je cherche un home tuition pour mon enfant de 11 ans à domicile", "push_name": "Afi"},
        )
        self.assertEqual(r_wa.status_code, 200)
        wj = r_wa.get_json()
        self.assertEqual(wj["intent"], "home_tuition_kids")
        self.assertIn("35 000", wj["reply"])
        self.assertIn("/event/home-tuition-kids-8-16", wj["reply"])

    def test_49_attio_pack_full_integration(self):
        import attio_hub

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # 1. Default 5 Attio saved views + create + delete custom view
        r_views = self.client.get("/api/attio/views")
        self.assertEqual(r_views.status_code, 200)
        v_items = r_views.get_json()["items"]
        self.assertGreaterEqual(len(v_items), 5)
        slugs = {v["slug"] for v in v_items}
        for s in ("hot-leads", "cooling-relations", "b2b-pro-emails", "wa-actifs", "clients-vip"):
            self.assertIn(s, slugs)

        r_create_v = self.client.post(
            "/api/attio/views",
            headers=hdrs,
            json={"name": "Top Prospects Togo", "icon": "🎯", "filters": {"channel": "whatsapp", "min_score": 40}},
        )
        self.assertEqual(r_create_v.status_code, 201)
        new_vid = r_create_v.get_json()["view"]["id"]
        self.assertEqual(self.client.delete(f"/api/attio/views/{new_vid}", headers=hdrs).status_code, 200)

        # 2. Seed a rich contact + cooling contact to test connection strength, 360 profile, brief & quick edit
        db.upsert_contacts(
            records=[
                {
                    "email": "attio.vip@entreprise-togo.tg",
                    "full_name": "Koffi Attio VIP",
                    "phone": "+22890887766",
                    "company": "FinTech Lomé",
                    "lead_score": 82,
                    "status": "contacted",
                },
                {
                    "email": "attio.cool@entreprise-togo.tg",
                    "full_name": "Ama Relation Refroidie",
                    "phone": "+22890112233",
                    "company": "FinTech Lomé",
                    "lead_score": 45,
                    "status": "contacted",
                },
            ],
            source_type="manual",
            source_name="Test Attio",
            workspace_id=1,
        )
        with db.get_conn() as conn:
            c_vip = conn.execute("SELECT id FROM contacts WHERE email = 'attio.vip@entreprise-togo.tg'").fetchone()
            c_cool = conn.execute("SELECT id FROM contacts WHERE email = 'attio.cool@entreprise-togo.tg'").fetchone()
            cid_vip, cid_cool = int(c_vip["id"]), int(c_cool["id"])
            from datetime import datetime, timedelta
            old_ts = (datetime.now() - timedelta(days=70)).isoformat(timespec="seconds")
            now_ts = datetime.now().isoformat(timespec="seconds")
            conn.execute(
                "INSERT INTO whatsapp_messages (wa_msg_id, jid, phone, contact_id, from_me, body, sent_at, created_at) VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
                ("attio_m1", "22890887766@s.whatsapp.net", "+22890887766", cid_vip, "Je veux inscrire 2 personnes", now_ts, now_ts),
            )
            conn.execute(
                "INSERT INTO student_payments (receipt_num, contact_id, student_name, course_name, total_fee, amount_paid, payment_method, workspace_id, paid_at, created_at) VALUES (?, ?, ?, ?, 45000, 45000, 'TMoney', 1, ?, ?)",
                ("REC-ATTIO-1", cid_vip, "Koffi Attio VIP", "Anglais Pro", now_ts, now_ts),
            )
            conn.execute(
                "INSERT INTO contact_activities (contact_id, kind, content, created_at) VALUES (?, 'call', 'Ancien appel oct', ?)",
                (cid_cool, old_ts),
            )

        r_list = self.client.get("/api/contacts?q=attio.")
        self.assertEqual(r_list.status_code, 200)
        items_by_id = {c["id"]: c for c in r_list.get_json()["items"]}
        self.assertIn("connection_strength", items_by_id[cid_vip])
        self.assertGreaterEqual(items_by_id[cid_vip]["connection_strength"]["score"], 50)
        self.assertEqual(items_by_id[cid_cool]["connection_strength"]["tier"], "cooling")

        # Filter by strength=cooling
        r_cool = self.client.get("/api/contacts?strength=cooling&channel=all")
        self.assertEqual(r_cool.status_code, 200)
        self.assertIn(cid_cool, {c["id"] for c in r_cool.get_json()["items"]})

        # Quick inline update
        r_q = self.client.patch(
            f"/api/attio/contacts/{cid_vip}/quick",
            headers=hdrs,
            json={"status": "client", "deal_value": 45000, "assigned_to": "sylvestre", "add_tag": "Attio_VIP"},
        )
        self.assertEqual(r_q.status_code, 200)
        qc = r_q.get_json()["contact"]
        self.assertEqual(qc["status"], "client")
        self.assertEqual(qc["connection_strength"]["strongest_rep"], "sylvestre")

        # 360 Profile + AI Brief
        r_prof = self.client.get(f"/api/contacts/{cid_vip}/profile")
        self.assertEqual(r_prof.status_code, 200)
        pj = r_prof.get_json()
        self.assertTrue(any(u["kind"] == "payment" for u in pj["unified_timeline"]))
        self.assertTrue(any(u["kind"] == "whatsapp" for u in pj["unified_timeline"]))
        self.assertGreaterEqual(float(pj["metrics"]["total_spent"]), 45000.0)

        r_brief = self.client.get(f"/api/attio/contacts/{cid_vip}/brief")
        self.assertEqual(r_brief.status_code, 200)
        bj = r_brief.get_json()
        self.assertTrue(bj["ok"])
        self.assertIn("Koffi Attio VIP", bj["headline"])
        self.assertTrue(len(bj["next_best_action"]["draft_message"]) > 20)

        # 4. Attio Workflows (relationship_cooling + dry_run + execute)
        r_wf = self.client.post(
            "/api/workflows",
            headers=hdrs,
            json={
                "name": "Relance Auto Refroidissement",
                "trigger_event": "relationship_cooling",
                "action_type": "add_tag",
                "action_config": {"tag": "Reactivation_Attio"},
            },
        )
        self.assertEqual(r_wf.status_code, 201)
        wf_id = r_wf.get_json()["id"]
        r_dry = self.client.post(f"/api/workflows/{wf_id}/run", headers=hdrs, json={"dry_run": True})
        self.assertEqual(r_dry.status_code, 200)
        self.assertTrue(r_dry.get_json()["dry_run"])
        self.assertGreaterEqual(r_dry.get_json()["matched_count"], 1)

        r_exec = self.client.post(f"/api/workflows/{wf_id}/run", headers=hdrs, json={"dry_run": False})
        self.assertEqual(r_exec.status_code, 200)
        self.assertGreaterEqual(r_exec.get_json()["executed_count"], 1)

        # 5. Universal Multi-Object Ctrl+K Search
        r_srch = self.client.get("/api/attio/search?q=FinTech")
        self.assertEqual(r_srch.status_code, 200)
        sj = r_srch.get_json()
        self.assertTrue(any(c["id"] == cid_vip for c in sj["contacts"]))
        self.assertTrue(any("FinTech" in (co["company"] or "") for co in sj["companies"]))

        r_srch2 = self.client.get("/api/attio/search?q=Home")
        self.assertEqual(r_srch2.status_code, 200)
        sj2 = r_srch2.get_json()
        self.assertGreaterEqual(len(sj2["events"]), 1)
        self.assertGreaterEqual(len(sj2["cohorts"]), 1)

    def test_50_beauty_metamorphosis_ui_and_portals(self):
        # 1. Main app shell HTML has SVG sidebar icons, collapsible rail, accordion groups, collapsible filters & MSF branding
        r_idx = self.client.get("/")
        self.assertEqual(r_idx.status_code, 200)
        idx_html = r_idx.get_data(as_text=True)
        for tok in (
            "toggleSidebarCollapseBtn",
            "toggleAdvFiltersBtn",
            "advFiltersWrap",
            "nav-section-toggle",
            "styles.css?v=20261211-beauty-msf",
            "app.js?v=",
            "<svg ",
            "MSF GROUP",
        ):
            self.assertIn(tok, idx_html)

        # 2. CSS Design System & full Boardroom support
        r_css = self.client.get("/static/styles.css")
        self.assertEqual(r_css.status_code, 200)
        css_txt = r_css.get_data(as_text=True)
        r_css.close()
        for tok in ("#006e89", "#02283d", "sidebar-collapsed", "body.boardroom-mode .attio-views-bar", "adv-filters-wrap"):
            self.assertIn(tok, css_txt)

        # 3. Five upgraded public portals return 200 with MSF typography + logo fallback
        for url in ("/espace-apprenant", "/espace-formateur/HOMEKIDS-2027", "/rdv", "/cba/prospect", "/war-room"):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Portal failed: {url}")
            txt = resp.get_data(as_text=True)
            self.assertIn("Plus Jakarta Sans", txt, f"Missing display font on {url}")
            self.assertTrue("msf-logo" in txt or "logo-fallback" in txt, f"Missing MSF logo markup on {url}")

    def test_51_workshop_avance_2027_session2_and_form(self):
        import html as _html
        import academy_hub
        import catalog_hub

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # 1. All 3 official posters served cleanly
        for flyer in (
            "workshop-avance-2027-s2-matin.jpg",
            "workshop-avance-2027-s2-pro.jpg",
            "workshop-avance-2027-s2-visio.jpg",
        ):
            fp = f"static/flyers/{flyer}"
            self.assertTrue(os.path.isfile(fp), fp)
            self.assertGreater(os.path.getsize(fp), 30000, fp)
            rf = self.client.get(f"/static/flyers/{flyer}")
            self.assertEqual(rf.status_code, 200)
            rf.close()

        # 2. Event page /event/workshop-avance-2027-s2 + 3 tiers registrations
        r_ev = self.client.get("/event/workshop-avance-2027-s2")
        self.assertEqual(r_ev.status_code, 200)
        ev_body = _html.unescape(r_ev.get_data(as_text=True))
        for tok in ("2 000", "5 000", "Sam. 26", "Dim. 27", "Networking", "12B"):
            self.assertIn(tok, ev_body)

        for tier_key, exp_price in [("s2_matin", 2000.0), ("s2_pro", 5000.0), ("s2_visio", 5000.0)]:
            r_reg = self.client.post(
                "/api/events/workshop-avance-2027-s2/register",
                json={"full_name": f"Participant {tier_key}", "phone": "+22890129900", "ticket_tier": tier_key},
            )
            self.assertEqual(r_reg.status_code, 201)
            rj = r_reg.get_json()
            self.assertEqual(rj["ticket_price"], exp_price)
            self.assertEqual(self.client.get(f"/event/ticket/{rj['ticket_code']}").status_code, 200)

        # 3. Official registration form /f/avance-2027-session2 (GET + POST)
        r_fg = self.client.get("/f/avance-2027-session2")
        self.assertEqual(r_fg.status_code, 200)
        fg_body = _html.unescape(r_fg.get_data(as_text=True))
        for tok in ("Session #2", "2 000", "5 000", "Samedi 26 Déc.", "Dimanche 27 Déc.", "tf-flyer-tab"):
            self.assertIn(tok, fg_body)

        r_fp = self.client.post(
            "/f/avance-2027-session2",
            data={
                "civilite": "M.",
                "last_name": "KODJO",
                "first_name": "Edem",
                "email": "edem.s2@test-msf.tg",
                "phone": "+22890556677",
                "profession": "Entrepreneur",
                "adresse": "Avédji, Lomé",
                "session_choice": "💼 Samedi 26 Déc. (14h30–17h30) — Édition Professionnels + 30 min Networking · 5 000 FCFA",
                "level_choice": "Entrepreneur / Dirigeant PME",
                "objectif": "Plan d'action 2027 chiffré & KPI",
                "payment_plan": "5 000 FCFA (Pro)",
                "payment_method": "Mixx by Yas (TMoney)",
            },
        )
        self.assertEqual(r_fp.status_code, 200)
        fp_body = _html.unescape(r_fp.get_data(as_text=True))
        self.assertIn("CAP27-S2", fp_body)
        self.assertIn("Inscription enregistrée", fp_body)
        with db.get_conn() as conn:
            row_c = conn.execute("SELECT tags FROM contacts WHERE email = 'edem.s2@test-msf.tg'").fetchone()
        self.assertIsNotNone(row_c)
        self.assertIn("Workshop Avance 2027 S2", row_c["tags"] or "")

        # 4. Catalog, Academy Cohort & WhatsApp Agent 24/7
        catalog_hub._CATALOG_SEEDED_WS.clear()
        cat_slugs = {it["slug"] for it in catalog_hub.list_items(1, active_only=True)}
        for s in (
            "pole2-workshop-avance-2027-s2-matin",
            "pole2-workshop-avance-2027-s2-pro",
            "pole2-workshop-avance-2027-s2-visio",
        ):
            self.assertIn(s, cat_slugs)

        academy_hub._COHORTS_SEEDED_WS.clear()
        self.assertIn("CAP2027-S2", {c["code"] for c in academy_hub.list_cohorts(1)})
        self.assertEqual(self.client.get("/espace-formateur/CAP2027-S2").status_code, 200)

        r_wa = self.client.post(
            "/api/future/wa-agent/simulate",
            headers=hdrs,
            json={"message": "Je veux m'inscrire à la session 2 du 26 décembre", "push_name": "Koffi"},
        )
        self.assertEqual(r_wa.status_code, 200)
        wj = r_wa.get_json()
        self.assertEqual(wj["intent"], "workshop_avance_2027")
        self.assertIn("/f/avance-2027-session2", wj["reply"])

    def test_52_goafrica_togo_directory_and_prospection(self):
        import json
        import goafrica_hub

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # 1. Seed JSON exists with real extracted Togolese B2B companies across many sectors
        self.assertTrue(os.path.isfile(goafrica_hub.SEED_JSON_PATH))
        with open(goafrica_hub.SEED_JSON_PATH, encoding="utf-8") as f:
            seed = json.load(f)
        items = seed.get("items") or []
        self.assertGreaterEqual(len(items), 150)
        distinct_sectors = {it["sector_slug"] for it in items}
        self.assertGreaterEqual(len(distinct_sectors), 8)

        # 2. Pure HTML listing parser extracts company name, normalized +228 phone, mobile, address & profile URL
        sample_html = '''
        <article>
          <h2><a href="https://www.goafricaonline.com/tg/9999-test-corp-lome">TEST CORP TOGO</a></h2>
          <a href="tel:+228 90 12 34 56">+228 90 12 34 56</a>
          <address>Boulevard du 13 Janvier, Lomé - Togo</address>
          <div class="text-13 text-gray-700">Conseil IT</div>
        </article>
        '''
        parsed = goafrica_hub.parse_listing_html(sample_html, "informatique-internet", "Informatique, internet")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["company_name"], "TEST CORP TOGO")
        self.assertEqual(parsed[0]["mobile_phone"], "+22890123456")
        self.assertEqual(parsed[0]["city"], "Lomé")
        self.assertIn("/tg/9999-test-corp-lome", parsed[0]["profile_url"])

        # 3. API sectors & directory endpoints auto-seed cleanly
        r_sec = self.client.get("/api/goafrica/sectors")
        self.assertEqual(r_sec.status_code, 200)
        self.assertEqual(len(r_sec.get_json()["items"]), 32)

        r_dir = self.client.get("/api/goafrica/directory?per_page=20")
        self.assertEqual(r_dir.status_code, 200)
        dj = r_dir.get_json()
        self.assertGreaterEqual(dj["summary"]["total_companies"], 150)
        self.assertGreaterEqual(len(dj["sectors_breakdown"]), 8)

        # 4. Sync 1 sector to CRM creates contacts with industry, country=Togo, source_type=goafrica & links contact_id
        sample_sec = dj["sectors_breakdown"][0]["sector_slug"]
        sample_lbl = dj["sectors_breakdown"][0]["sector_label"]
        r_sync = self.client.post(
            "/api/goafrica/sync-crm",
            headers=hdrs,
            json={"country_code": "tg", "sector_slug": sample_sec, "limit": 5},
        )
        self.assertEqual(r_sync.status_code, 200)
        sj = r_sync.get_json()
        self.assertGreaterEqual(sj["processed"], 1)

        with db.get_conn() as conn:
            c_rows = conn.execute(
                "SELECT id, industry, country, tags FROM contacts WHERE source_type = 'goafrica'"
            ).fetchall()
            linked = conn.execute(
                "SELECT COUNT(*) FROM b2b_directory WHERE contact_id IS NOT NULL"
            ).fetchone()[0]
        self.assertGreaterEqual(len(c_rows), 1)
        self.assertEqual(c_rows[0]["country"], "Togo")
        self.assertIn("Annuaire GoAfrica", c_rows[0]["tags"] or "")
        self.assertGreaterEqual(int(linked), 1)

        # 5. UI panel markers present in main app HTML
        idx_html = self.client.get("/").get_data(as_text=True)
        for tok in ("goafricaSectorSelect", "goafricaExtractBtn", "goafricaSyncCrmBtn", "goafricaTbody", "app.js?v="):
            self.assertIn(tok, idx_html)

    def test_53_goafrica_multi_country_premium_emails(self):
        import json
        import goafrica_hub

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # 1. Upgraded multi-country seed JSON
        with open(goafrica_hub.SEED_JSON_PATH, encoding="utf-8") as f:
            seed = json.load(f)
        items = seed.get("items") or []
        self.assertGreaterEqual(len(items), 1000)
        ccs = {it.get("country_code") for it in items}
        self.assertGreaterEqual(len(ccs), 6)
        emails_cnt = sum(1 for it in items if (it.get("email") or "").strip() and not it["email"].endswith(".local"))
        self.assertGreaterEqual(emails_cnt, 50)

        # 2. Corporate email quality filter rejects web-agency/noise emails and picks exact site domain
        picked = goafrica_hub._pick_best_corporate_email(
            ["info@techlabpro.com", "contact@fideliaassurances.com"],
            website="https://fideliaassurances.com/",
            company_name="FIDELIA ASSURANCES SA",
        )
        self.assertEqual(picked, "contact@fideliaassurances.com")
        rejected = goafrica_hub._pick_best_corporate_email(
            ["info@techlabpro.com", "noreply@wixpress.com"],
            website="https://fideliaassurances.com/",
            company_name="FIDELIA ASSURANCES SA",
        )
        self.assertEqual(rejected, "")

        # 3. Countries API & filtered directory endpoint
        r_cc = self.client.get("/api/goafrica/countries")
        self.assertEqual(r_cc.status_code, 200)
        self.assertEqual(len(r_cc.get_json()["items"]), 12)

        r_em = self.client.get("/api/goafrica/directory?has_email=1&per_page=20")
        self.assertEqual(r_em.status_code, 200)
        ej = r_em.get_json()
        self.assertGreaterEqual(ej["summary"]["with_email_count"], 50)
        self.assertGreaterEqual(ej["summary"]["countries_covered"], 6)
        for it in ej["items"]:
            self.assertTrue("@" in (it.get("email") or ""))

        # 4. Sync only_with_email creates real email contacts in channel=email
        r_sync = self.client.post(
            "/api/goafrica/sync-crm",
            headers=hdrs,
            json={"only_with_email": True, "limit": 5},
        )
        self.assertEqual(r_sync.status_code, 200)
        self.assertGreaterEqual(r_sync.get_json()["processed"], 1)

        with db.get_conn() as conn:
            real_rows = conn.execute(
                "SELECT email, country, tags FROM contacts WHERE source_type = 'goafrica' AND email NOT LIKE '%.local'"
            ).fetchall()
        self.assertGreaterEqual(len(real_rows), 1)
        self.assertIn("Pays:", real_rows[0]["tags"] or "")

    def test_54_client_value_5_levers_full_integration(self):
        import html as _html
        import academy_hub
        import growth_pack
        import goafrica_hub

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # --- LEVIER 1: Diagnostic Express B2B Gratuit & Mini-Rapport PDF ---
        r_aud_page = self.client.get("/audit-entreprise?company=Clinique+Test&sector=sante&country=Togo")
        self.assertEqual(r_aud_page.status_code, 200)
        self.assertIn("Clinique Test", r_aud_page.get_data(as_text=True))

        r_aud_post = self.client.post(
            "/api/public/audit-entreprise",
            json={
                "company_name": "Clinique Espoir Lomé",
                "sector_slug": "sante",
                "country": "Togo",
                "team_size": "31-100",
                "contact_name": "Dr. Mensah",
                "contact_role": "Directeur Médical",
                "contact_phone": "+22890112299",
                "contact_email": "dr.mensah@clinique-espoir.tg",
                "english_level": 2,
                "ai_level": 1,
                "auto_level": 2,
            },
        )
        self.assertEqual(r_aud_post.status_code, 201)
        aj = r_aud_post.get_json()
        self.assertTrue(aj["ok"])
        audit = aj["audit"]
        self.assertGreater(audit["hours_saved_month"], 0)
        self.assertGreater(audit["fcfa_saved_month"], 0)
        self.assertEqual(len(audit["recommendations"]), 3)
        self.assertIn("Santé", audit["recommendations"][0]["pillar"])

        with db.get_conn() as conn:
            c_aud = conn.execute(
                "SELECT source_type, lead_score, tags FROM contacts WHERE email = 'dr.mensah@clinique-espoir.tg'"
            ).fetchone()
        self.assertIsNotNone(c_aud)
        self.assertEqual(c_aud["source_type"], "b2b_audit")
        self.assertGreaterEqual(int(c_aud["lead_score"]), 85)
        self.assertIn("Audit B2B Gratuit", c_aud["tags"] or "")

        r_rep = self.client.get(f"/audit-entreprise/rapport/{audit['audit_code']}")
        self.assertEqual(r_rep.status_code, 200)
        rep_html = _html.unescape(r_rep.get_data(as_text=True))
        self.assertIn("Clinique Espoir Lomé", rep_html)
        self.assertIn(f"{audit['overall_score']}", rep_html)

        # --- LEVIER 2: Portail DRH / Entreprise B2B ---
        r_cp = self.client.post(
            "/api/value/corporate-portals",
            headers=hdrs,
            json={
                "company_name": "Clinique Espoir Lomé",
                "contact_name": "Mme Lawson DRH",
                "contact_email": "drh@clinique-espoir.tg",
                "cohort_code": "AUTOSANTE-2027",
                "program_focus": "Pack IA & Automatisation Santé",
            },
        )
        self.assertEqual(r_cp.status_code, 201)
        cp_tok = r_cp.get_json()["portal"]["token"]

        # Verify public access works even with auth_enabled='1'
        with db.get_conn() as conn:
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '1')")
        try:
            r_cp_pub = self.client.get(f"/espace-entreprise/{cp_tok}")
            self.assertEqual(r_cp_pub.status_code, 200)
            cp_html = _html.unescape(r_cp_pub.get_data(as_text=True))
            self.assertIn("Clinique Espoir Lomé", cp_html)
            self.assertIn("PORTAIL PRIVÉ DRH", cp_html)
            # Also verify /audit-entreprise and /avis stay public under auth_enabled='1'
            self.assertEqual(self.client.get("/audit-entreprise").status_code, 200)
            self.assertEqual(self.client.get("/avis").status_code, 200)
        finally:
            with db.get_conn() as conn:
                conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '0')")

        # --- LEVIER 3: Bulletin Mensuel Parents (Home Tuition Kids) ---
        academy_hub._COHORTS_SEEDED_WS.clear()
        academy_hub.ensure_default_cohorts_seeded(1)
        r_bul = self.client.post(
            "/espace-formateur/HOMEKIDS-2027/bulletin",
            json={
                "student_name": "Junior Kodjo",
                "parent_name": "M. Kodjo",
                "parent_phone": "+22891002233",
                "month_label": "Décembre 2026",
                "sessions_attended": 7,
                "sessions_total": 8,
                "oral_score": 16.5,
                "participation_score": 18,
                "strengths": "Excellente prononciation et enthousiasme.",
                "focus_area": "Verbes irréguliers au passé.",
                "next_goal": "Mini-dialogue de 3 minutes sans notes.",
            },
        )
        self.assertEqual(r_bul.status_code, 201)
        bj = r_bul.get_json()
        self.assertIn("wa.me/22891002233", bj["wa_share_url"])
        b_tok = bj["bulletin"]["token"]
        r_bul_page = self.client.get(f"/bulletin/{b_tok}")
        self.assertEqual(r_bul_page.status_code, 200)
        bul_html = _html.unescape(r_bul_page.get_data(as_text=True))
        self.assertIn("Junior Kodjo", bul_html)
        self.assertIn("7/8", bul_html)
        self.assertIn("16.5", bul_html)

        # --- LEVIER 4: Certificats LinkedIn 1-clic + Collecte d'Avis NPS ---
        cert_res = growth_pack.issue_certificate(
            1,
            {
                "student_name": "Amina Koffi",
                "program_title": "Anglais Professionnel & IA B2B",
                "grade": "Très Bien",
            },
            public_base_url="https://web-production-c827d2f7.up.railway.app",
        )
        self.assertTrue(cert_res["ok"])
        c_code = cert_res["certificate"]["cert_code"]
        r_cert = self.client.get(f"/certificat/{c_code}")
        self.assertEqual(r_cert.status_code, 200)
        cert_html = _html.unescape(r_cert.get_data(as_text=True))
        self.assertIn("https://www.linkedin.com/profile/add?", cert_html)
        self.assertIn("CERTIFICATION_NAME", cert_html)
        self.assertIn("/avis?", cert_html)

        r_rev_hi = self.client.post(
            "/api/public/avis",
            json={
                "reviewer_name": "Amina Koffi",
                "program_name": "Anglais Professionnel",
                "rating_stars": 5,
                "nps_score": 10,
                "comment": "Formation exceptionnelle, résultats rapides !",
                "consent_public": True,
            },
        )
        self.assertEqual(r_rev_hi.status_code, 201)
        self.assertEqual(r_rev_hi.get_json()["routing"], "promoter")
        self.assertEqual(r_rev_hi.get_json()["review"]["is_public_ready"], 1)

        r_rev_lo = self.client.post(
            "/api/public/avis",
            json={
                "reviewer_name": "Client Mécontent",
                "program_name": "Atelier Samedi",
                "rating_stars": 2,
                "nps_score": 3,
                "comment": "Retard au démarrage de la séance.",
            },
        )
        self.assertEqual(r_rev_lo.status_code, 201)
        lo_id = r_rev_lo.get_json()["review"]["id"]
        self.assertEqual(r_rev_lo.get_json()["routing"], "alert")
        self.assertEqual(r_rev_lo.get_json()["review"]["needs_attention"], 1)

        r_resv = self.client.post(f"/api/value/reviews/{lo_id}/resolve", headers=hdrs, json={"note": "Rappelé & compensé"})
        self.assertEqual(r_resv.status_code, 200)
        r_dash = self.client.get("/api/value/dashboard").get_json()
        self.assertEqual(r_dash["reviews_summary"]["open_alerts_count"], 0)
        self.assertGreaterEqual(r_dash["summary"]["audits_count"], 1)
        self.assertGreaterEqual(r_dash["summary"]["portals_count"], 1)
        self.assertGreaterEqual(r_dash["summary"]["bulletins_count"], 1)

        # --- LEVIER 5: Pitch & Devis Sectoriel GoAfricaOnline ---
        goafrica_hub.ensure_goafrica_seeded(1)
        with db.get_conn() as conn:
            g_row = conn.execute("SELECT id, company_name FROM b2b_directory LIMIT 1").fetchone()
        self.assertIsNotNone(g_row)
        gid = int(g_row["id"])

        r_pitch = self.client.get(f"/api/goafrica/entry/{gid}/pitch")
        self.assertEqual(r_pitch.status_code, 200)
        pj = r_pitch.get_json()
        self.assertTrue(pj["ok"])
        self.assertIn("/audit-entreprise?", pj["whatsapp_pitch"])
        self.assertIn("/audit-entreprise?", pj["email_body"])
        self.assertIn(g_row["company_name"], pj["email_subject"])

        r_q = self.client.post(f"/api/goafrica/entry/{gid}/create-quote", headers=hdrs)
        self.assertEqual(r_q.status_code, 201)
        q_url = r_q.get_json()["quote_url"]
        q_path = q_url.split("/quote/", 1)[1]
        self.assertEqual(self.client.get(f"/quote/{q_path}").status_code, 200)

        # Verify UI markers in main app HTML
        idx_html = self.client.get("/").get_data(as_text=True)
        for tok in ("gaoPitchModal", "cvPortalsTbody", "cvAuditsTbody", "cvBulletinsTbody", "cvReviewsTbody", "gao-pitch-btn" if False else "copyAuditUrlBtn"):
            self.assertIn(tok, idx_html)

    def test_55_commerce_suite_offer_and_field_census(self):
        import html as _html
        import catalog_hub
        import growth_pack

        hdrs = {"X-CSRF-Token": self._get_csrf()}

        # 1. Public offer page /offre-gestion-commerce & alias /mini-app
        for url in ("/offre-gestion-commerce", "/mini-app", "/offre-gestion-commerce?type=pressing"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            body = _html.unescape(r.get_data(as_text=True))
            for tok in ("Boutiques", "Restaurants", "Lavages à Sec", "75 000 FCFA", "150 000 FCFA", "250 000 FCFA", "Stock", "Fidélisation", "Rapports Hebdo"):
                self.assertIn(tok, body)

        # 2. Field census page works WITHOUT auth even when auth_enabled='1'
        with db.get_conn() as conn:
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '1')")
        try:
            r_fc = self.client.get("/recensement-commerce?rep=adelin")
            self.assertEqual(r_fc.status_code, 200)
            self.assertIn("Recensement Commerces", _html.unescape(r_fc.get_data(as_text=True)))

            # Public POST creates census record + CRM contact with rep attribution
            r_post = self.client.post(
                "/api/public/commerce-census",
                json={
                    "source": "field_census",
                    "rep": "adelin",
                    "business_type": "pressing",
                    "business_name": "Pressing Élégance Avédji",
                    "district": "Avédji",
                    "staff_count": 4,
                    "owner_name": "M. Agboka",
                    "owner_phone": "+22897334499",
                    "pain_points": ["stocks_ruptures", "fidelisation_wa", "rapports_hebdo"],
                    "interest_level": "chaud",
                    "demo_date": "2026-12-23",
                },
            )
            self.assertEqual(r_post.status_code, 201)
            pj = r_post.get_json()
            self.assertTrue(pj["ok"])
            import urllib.parse as _up
            self.assertIn("/offre-gestion-commerce?", _up.unquote(pj["wa_share_url"]))
            self.assertIn("wa.me/22897334499", pj["wa_share_url"])
            eid = pj["id"]
        finally:
            with db.get_conn() as conn:
                conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '0')")

        with db.get_conn() as conn:
            c_row = conn.execute(
                "SELECT source_type, assigned_to, tags, industry FROM contacts WHERE phone = '+22897334499'"
            ).fetchone()
        self.assertIsNotNone(c_row)
        self.assertEqual(c_row["source_type"], "field_census")
        self.assertEqual(c_row["assigned_to"], "adelin")
        self.assertIn("Recensement Terrain", c_row["tags"] or "")
        self.assertIn("Mini-App Commerce", c_row["tags"] or "")

        # 3. CRM list, update & 1-click quote generation (/quote/<int:id> returns 200)
        r_list = self.client.get("/api/commerce-suite/census?business_type=pressing")
        self.assertEqual(r_list.status_code, 200)
        lj = r_list.get_json()
        self.assertEqual(lj["summary"]["pressings"], 1)
        self.assertEqual(lj["summary"]["hot_count"], 1)
        self.assertGreaterEqual(lj["summary"]["pipeline_fcfa"], 150000.0)

        r_upd = self.client.put(
            f"/api/commerce-suite/census/{eid}",
            headers=hdrs,
            json={"status": "demo_planifiee"},
        )
        self.assertEqual(r_upd.status_code, 200)
        self.assertEqual(r_upd.get_json()["entry"]["status"], "demo_planifiee")

        r_quote = self.client.post(f"/api/commerce-suite/census/{eid}/create-quote", headers=hdrs)
        self.assertEqual(r_quote.status_code, 201)
        q_url = r_quote.get_json()["quote_url"]
        q_id = q_url.split("/quote/", 1)[1]
        self.assertEqual(self.client.get(f"/quote/{q_id}").status_code, 200)

        # 4. Catalog items + Rep Portal links & WA Agent 24/7
        catalog_hub._CATALOG_SEEDED_WS.clear()
        slugs = {it["slug"] for it in catalog_hub.list_items(1, active_only=True)}
        for s in ("pole3-miniapp-starter", "pole3-miniapp-pro", "pole3-miniapp-multi"):
            self.assertIn(s, slugs)

        self.client.post("/api/crm/team/quick-add", headers=hdrs, json={"username": "rep_cs", "display_name": "Rep Commerce", "role": "commercial"})
        tok = growth_pack.make_rep_portal_token("rep_cs", 1)
        p_html = self.client.get(f"/mon-equipe/{tok}").get_data(as_text=True)
        self.assertIn("/offre-gestion-commerce?rep=rep_cs", p_html)
        self.assertIn("/plaquettes-commerce?rep=rep_cs", p_html)
        self.assertIn("/recensement-commerce?rep=rep_cs", p_html)

        # 4b. All 3 HD flyers & /plaquettes-commerce kit serve HTTP 200 (even with auth_enabled='1')
        for fp in (
            "/static/flyers/plaquette-commerce-boutique.jpg",
            "/static/flyers/plaquette-commerce-restaurant.jpg",
            "/static/flyers/plaquette-commerce-pressing.jpg",
        ):
            r_fl = self.client.get(fp)
            self.assertEqual(r_fl.status_code, 200)
            r_fl.close()
        with db.get_conn() as conn:
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '1')")
        try:
            r_pk = self.client.get("/plaquettes-commerce?type=pressing&rep=adelin")
            self.assertEqual(r_pk.status_code, 200)
            pk_html = r_pk.get_data(as_text=True)
            self.assertIn("plaquette-commerce-pressing.jpg", pk_html)
            self.assertIn("?rep=adelin", pk_html)
            self.assertEqual(self.client.get("/plaquettes-commerce").status_code, 200)
        finally:
            with db.get_conn() as conn:
                conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '0')")

        r_wa = self.client.post(
            "/api/future/wa-agent/simulate",
            headers=hdrs,
            json={"message": "Bonjour je gère un pressing lavage à sec et je veux gérer mes clients et stocks", "push_name": "Koffi"},
        )
        self.assertEqual(r_wa.status_code, 200)
        wj = r_wa.get_json()
        self.assertEqual(wj["intent"], "commerce_mini_app")
        self.assertIn("/offre-gestion-commerce", wj["reply"])

        # 5. CRM UI markers
        idx_html = self.client.get("/").get_data(as_text=True)
        for tok_ui in ("csCensusTbody", "copyCsOfferUrlBtn", "copyCsCensusUrlBtn", "app.js?v=20261231-wa-tags-fix"):
            self.assertIn(tok_ui, idx_html)

    def test_56_payment_qr_codes_mixx_and_flooz(self):
        # 1. Both original QR assets serve HTTP 200
        for fp in ("/static/payments/qr-mixx-by-yas.jpg", "/static/payments/qr-flooz.jpg"):
            r = self.client.get(fp)
            self.assertEqual(r.status_code, 200)
            r.close()

        # 2. Public /payer page works even when auth_enabled='1'
        with db.get_conn() as conn:
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '1')")
        try:
            r_pay = self.client.get("/payer?amount=25000&label=Formation+IA&ref=DEV-QR-1")
            self.assertEqual(r_pay.status_code, 200)
            html = r_pay.get_data(as_text=True)
            for tok in ("qr-mixx-by-yas.jpg", "qr-flooz.jpg", "+22871636346", "66b2ea38-5d83-4e84-b3d7-e7470b5407dc", "YAO OSSENTINI MAWOUGNA", "25 000 FCFA"):
                self.assertIn(tok, html)

            # 3. Public payment declaration endpoint creates/updates contact and returns WA link
            r_dec = self.client.post(
                "/api/public/payment-declare",
                json={
                    "payer_name": "Koffi QR Test",
                    "payer_phone": "+22890998877",
                    "operator": "Mixx by Yas",
                    "amount": 25000,
                    "label": "Formation IA",
                    "payment_ref": "TX-QR-991",
                },
            )
            self.assertEqual(r_dec.status_code, 201)
            dj = r_dec.get_json()
            self.assertTrue(dj["ok"])
            self.assertTrue(dj["declaration_ref"].startswith("QR-"))
            self.assertIn("wa.me/22878261096", dj["wa_confirm_url"])

            # 4. Catalog & Commerce Suite offer expose both QR codes
            cat_html = self.client.get("/catalogue").get_data(as_text=True)
            self.assertIn("qr-mixx-by-yas.jpg", cat_html)
            self.assertIn("qr-flooz.jpg", cat_html)
            off_html = self.client.get("/offre-gestion-commerce").get_data(as_text=True)
            self.assertIn("qr-mixx-by-yas.jpg", off_html)
            self.assertIn("qr-flooz.jpg", off_html)
        finally:
            with db.get_conn() as conn:
                conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '0')")

        idx_html = self.client.get("/").get_data(as_text=True)
        self.assertIn("/payer", idx_html)
        self.assertIn("+22871636346", idx_html)

    def test_57_email_campaign_recipient_picker_and_custom_emails(self):
        from unittest.mock import patch

        csrf = {"X-CSRF-Token": self._get_csrf()}
        # Seed 3 contacts: 1 picked, 1 unpicked, 1 unsubscribed
        db.upsert_contacts(
            records=[
                {"email": "pick1@msftest.tg", "full_name": "Alice Choisie", "company": "Alpha", "tags": "picker_t"},
                {"email": "skip1@msftest.tg", "full_name": "Bob NonChoisi", "company": "Beta", "tags": "picker_t"},
                {"email": "unsub1@msftest.tg", "full_name": "Eve Desinscrite", "company": "Gamma", "tags": "picker_t", "status": "unsubscribed"},
                {"email": "wa.22890112299@whatsapp.local", "full_name": "WA Only", "phone": "+22890112299", "tags": "picker_t"},
            ],
            source_type="manual",
            source_name="test_57",
        )
        with db.get_conn() as conn:
            conn.execute("UPDATE contacts SET status = 'unsubscribed' WHERE email = 'unsub1@msftest.tg'")

        r_rec = self.client.get("/api/campaigns/recipients?tag=picker_t&q=msftest.tg")
        self.assertEqual(r_rec.status_code, 200)
        items = r_rec.get_json()["items"]
        emails_found = {i["email"] for i in items}
        self.assertIn("pick1@msftest.tg", emails_found)
        self.assertIn("skip1@msftest.tg", emails_found)
        self.assertNotIn("unsub1@msftest.tg", emails_found)
        self.assertNotIn("wa.22890112299@whatsapp.local", emails_found)

        pick_id = next(i["id"] for i in items if i["email"] == "pick1@msftest.tg")

        sent_emails = []

        def fake_transmit(smtp_acc, msg, to_email):
            sent_emails.append(to_email)

        with patch("campaigns._pick_smtp_account", return_value={"id": -1, "transport": "http", "username": "test@msf.tg", "from_name": "MSF"}), \
             patch("campaigns._smtp_transmit", side_effect=fake_transmit):
            r_send = self.client.post(
                "/api/campaigns/send",
                headers=csrf,
                json={
                    "subject": "Test Sélection",
                    "body": "Bonjour {prenom}, message test.",
                    "selected_ids": [pick_id],
                    "custom_emails": "manual1@domain.tg; unsub1@msftest.tg\npick1@msftest.tg, bad.local",
                },
            )
        self.assertEqual(r_send.status_code, 200)
        sj = r_send.get_json()
        self.assertEqual(sj["targeted"], 2)
        self.assertEqual(sj["sent"], 2)
        self.assertEqual(set(sent_emails), {"pick1@msftest.tg", "manual1@domain.tg"})

        idx_html = self.client.get("/").get_data(as_text=True)
        for tok in ("campRecipientList", "campCustomEmails", "campSelectedCount", "bulkEmailSelectedBtn"):
            self.assertIn(tok, idx_html)

    def test_58_msf_executive_email_template_and_optional_flyer(self):
        from unittest.mock import patch
        import campaigns

        csrf = {"X-CSRF-Token": self._get_csrf()}

        # 1. Executive MSF GROUP presentation template seeded cleanly with official logo
        r_logo = self.client.get("/static/img/msf-group-logo.png")
        self.assertEqual(r_logo.status_code, 200)
        r_logo.close()
        tpls = self.client.get("/api/templates").get_json()["items"]
        exec_tpl = next((t for t in tpls if "Présentation Officielle" in (t.get("name") or "") and "MSF GROUP" in (t.get("name") or "")), None)
        self.assertIsNotNone(exec_tpl)
        self.assertIn("msf-group-logo.png", exec_tpl["body"])
        self.assertIn("{prenom}", exec_tpl["body"])
        self.assertIn("/catalogue", exec_tpl["body"])
        self.assertIn("MSF GROUP", exec_tpl["body"])

        # 2. Flyers listing API returns existing flyers
        flyers = self.client.get("/api/emailing/flyers").get_json()["items"]
        self.assertGreaterEqual(len(flyers), 1)
        self.assertTrue(any(f["filename"] == "workshop-avance-2027.jpg" for f in flyers))

        # 3. Path traversal blocked
        r_bad = self.client.post(
            "/api/campaigns/send",
            headers=csrf,
            json={"subject": "S", "body": "B", "custom_emails": "ok@msf.tg", "flyer_filename": "../../app.py"},
        )
        with patch("campaigns._pick_smtp_account", return_value={"id": -1, "transport": "http", "username": "t@msf.tg"}):
            r_bad = self.client.post(
                "/api/campaigns/send",
                headers=csrf,
                json={"subject": "S", "body": "B", "custom_emails": "ok@msf.tg", "flyer_filename": "../../app.py"},
            )
        self.assertEqual(r_bad.status_code, 400)

        # 4. Send WITHOUT flyer -> 0 attachments
        captured = []

        def fake_tx(smtp_acc, msg, to_email):
            captured.append((to_email, msg, campaigns._extract_msg_attachments(msg)))

        with patch("campaigns._pick_smtp_account", return_value={"id": -1, "transport": "http", "username": "t@msf.tg", "from_name": "MSF GROUP"}), \
             patch("campaigns._smtp_transmit", side_effect=fake_tx):
            r_no_flyer = self.client.post(
                "/api/campaigns/send",
                headers=csrf,
                json={
                    "subject": exec_tpl["subject"],
                    "body": exec_tpl["body"],
                    "custom_emails": "ceo@client.tg",
                },
            )
        self.assertEqual(r_no_flyer.status_code, 200)
        self.assertFalse(r_no_flyer.get_json()["flyer_attached"])
        self.assertEqual(len(captured[0][2]), 0)

        # 5. Send WITH flyer -> 1 real MIME attachment + inline image HTML
        captured.clear()
        with patch("campaigns._pick_smtp_account", return_value={"id": -1, "transport": "http", "username": "t@msf.tg", "from_name": "MSF GROUP"}), \
             patch("campaigns._smtp_transmit", side_effect=fake_tx):
            r_with_flyer = self.client.post(
                "/api/campaigns/send",
                headers=csrf,
                json={
                    "subject": exec_tpl["subject"],
                    "body": exec_tpl["body"],
                    "custom_emails": "dg@client.tg",
                    "flyer_filename": "workshop-avance-2027.jpg",
                    "embed_flyer_inline": True,
                },
            )
        self.assertEqual(r_with_flyer.status_code, 200)
        self.assertTrue(r_with_flyer.get_json()["flyer_attached"])
        self.assertEqual(len(captured[0][2]), 1)
        self.assertEqual(captured[0][2][0]["filename"], "workshop-avance-2027.jpg")
        _, _, html_part = campaigns._extract_msg_parts(captured[0][1])
        self.assertIn("workshop-avance-2027.jpg", html_part)

        # 6. UI markers
        idx_html = self.client.get("/").get_data(as_text=True)
        for tok in ("campFlyerSelect", "campFlyerUploadBtn", "loadMsfPresentationBtn", "previewEmailBtn", "emailPreviewModal"):
            self.assertIn(tok, idx_html)

    def test_59_anti_spam_headers_dmarc_diagnostics_and_clean_text(self):
        from unittest.mock import patch
        import campaigns
        import services

        csrf = {"X-CSRF-Token": self._get_csrf()}

        # 1. Clean plain text & safe greeting merge when first name is empty
        self.assertEqual(
            services.render_merge_text("Bonjour {prenom}, bienvenue !", {"email": "contact@acme.tg", "full_name": ""}),
            "Bonjour, bienvenue !",
        )
        cleaned = services.html_to_clean_text("<p>L&#39;équipe &amp; vous<br/>Ligne 2</p>")
        self.assertNotIn("&#39;", cleaned)
        self.assertNotIn("&amp;", cleaned)
        self.assertIn("L'équipe & vous", cleaned)
        self.assertIn("Ligne 2", cleaned)

        # 2. Campaign send injects RFC 5322 + Gmail/Yahoo 2024+ headers when public HTTPS base URL is set
        tpls = self.client.get("/api/templates").get_json()["items"]
        exec_tpl = next(t for t in tpls if "Présentation Officielle" in (t.get("name") or ""))
        captured = []

        def fake_tx(smtp_acc, msg, to_email):
            captured.append((to_email, msg, campaigns._extract_msg_headers(msg)))

        prev_ws_pub = db.get_workspace(1).get("public_base_url") or ""
        try:
            with db.get_conn() as conn:
                conn.execute("UPDATE workspaces SET public_base_url = ? WHERE id = 1", ("https://msfgroup.tg",))
            with patch("campaigns._pick_smtp_account", return_value={"id": -1, "transport": "http", "provider": "gas_webhook", "username": "micro.optima.workshops@gmail.com", "from_name": "MSF GROUP"}), \
                 patch("campaigns._smtp_transmit", side_effect=fake_tx):
                r = self.client.post(
                    "/api/campaigns/send",
                    headers=csrf,
                    json={"subject": exec_tpl["subject"], "body": exec_tpl["body"], "custom_emails": "dg@entreprise.tg"},
                )
            self.assertEqual(r.status_code, 200)
            msg = captured[0][1]
            for hdr in ("Date", "Message-ID", "Reply-To", "List-Unsubscribe", "List-Unsubscribe-Post", "MIME-Version"):
                self.assertTrue(bool(msg.get(hdr)), f"Header manquant: {hdr}")
            ext_hdrs = captured[0][2]
            self.assertIn("List-Unsubscribe", ext_hdrs)
            self.assertIn("mailto:micro.optima.workshops@gmail.com", ext_hdrs["List-Unsubscribe"])
            self.assertIn("https://msfgroup.tg/unsubscribe/", ext_hdrs["List-Unsubscribe"])
            self.assertIn("Reply-To", ext_hdrs)
            _, plain_part, _ = campaigns._extract_msg_parts(msg)
            self.assertNotIn("&#39;", plain_part)

            # 2b. When public_base_url is empty/localhost, ZERO 127.0.0.1/localhost URLs leak anywhere
            with db.get_conn() as conn:
                conn.execute("UPDATE workspaces SET public_base_url = '' WHERE id = 1")
            captured.clear()
            with patch("campaigns._pick_smtp_account", return_value={"id": -1, "transport": "http", "provider": "gas_webhook", "username": "micro.optima.workshops@gmail.com", "from_name": "MSF GROUP"}), \
                 patch("campaigns._smtp_transmit", side_effect=fake_tx):
                r_loc = self.client.post(
                    "/api/campaigns/send",
                    headers=csrf,
                    json={
                        "subject": "Invitation atelier pratique",
                        "body": "Bonjour {prenom},\n\nVoici les détails de notre atelier.",
                        "custom_emails": "dg@entreprise.tg",
                        "flyer_filename": "workshop-avance-2027.jpg",
                        "embed_flyer_inline": True,
                    },
                )
            self.assertEqual(r_loc.status_code, 200)
            loc_msg = captured[0][1]
            loc_unsub = str(loc_msg.get("List-Unsubscribe") or "")
            self.assertIn("mailto:micro.optima.workshops@gmail.com", loc_unsub)
            self.assertNotIn("127.0.0.1", loc_unsub)
            self.assertNotIn("localhost", loc_unsub)
            self.assertIsNone(loc_msg.get("List-Unsubscribe-Post"))
            _, loc_plain, loc_html = campaigns._extract_msg_parts(loc_msg)
            for part_txt in (loc_plain, loc_html):
                self.assertNotIn("127.0.0.1", part_txt)
                self.assertNotIn("localhost", part_txt)
            self.assertIn("cid:flyer_", loc_html)
            loc_atts = campaigns._extract_msg_attachments(loc_msg)
            self.assertTrue(loc_atts and loc_atts[0].get("cid", "").startswith("flyer_"))

            # 2c. send_single_tracked_email omits localhost tracking pixel and never uses display:none
            seq_captured = []
            with patch("campaigns._smtp_transmit", side_effect=lambda acc, m, to: seq_captured.append(m)):
                ok_s, _, err_s = campaigns.send_single_tracked_email(
                    contact={"id": 999999, "email": "seq@entreprise.tg", "full_name": "Koffi", "workspace_id": 1},
                    subject_tpl="Suivi atelier",
                    body_tpl="Bonjour {prenom},\n\nUn message simple.",
                    smtp_acc={"id": -1, "transport": "http", "provider": "gas_webhook", "username": "micro.optima.workshops@gmail.com", "from_name": "MSF GROUP"},
                    base_url="http://127.0.0.1:5050",
                    include_unsubscribe=True,
                )
            self.assertTrue(ok_s, err_s)
            _, seq_plain, seq_html = campaigns._extract_msg_parts(seq_captured[0])
            self.assertNotIn("127.0.0.1", seq_plain)
            self.assertNotIn("127.0.0.1", seq_html)
            self.assertNotIn("display:none", seq_html)
            self.assertNotIn("/t/open/", seq_html)
            self.assertIn("mailto:micro.optima.workshops@gmail.com", str(seq_captured[0].get("List-Unsubscribe") or ""))

            # 2d. Contacts with mx_status='invalid' are excluded from campaign sends
            with db.get_conn() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO contacts (email, full_name, status, mx_status, tags, workspace_id, created_at, updated_at)
                    VALUES ('bad.mx@nonexistent.invalid', 'Bad MX', 'new', 'invalid', 'MX_SKIP_TEST', 1, '2026-12-30T10:00:00', '2026-12-30T10:00:00')
                    """
                )
            res_skip = services.send_campaign_smtp(
                contacts=[{"id": None, "email": "bad.mx@nonexistent.invalid", "full_name": "Bad MX", "status": "new", "mx_status": "invalid"}],
                subject_tpl="Test",
                body_tpl="Test body",
                smtp_cfg={"id": -1, "transport": "http", "provider": "gas_webhook", "username": "micro.optima.workshops@gmail.com", "from_name": "MSF GROUP"},
                throttle_sec=0.0,
            )
            self.assertEqual(res_skip["sent"], 0)
            self.assertEqual(res_skip["skipped_invalid_mx"], 1)
        finally:
            with db.get_conn() as conn:
                conn.execute("UPDATE workspaces SET public_base_url = ? WHERE id = 1", (prev_ws_pub,))

        # 3. Spam risk checker catches @gmail.com via Brevo (DMARC critical)
        with patch("campaigns._pick_smtp_account", return_value={"id": -1, "transport": "http", "provider": "brevo", "username": "micro.optima.workshops@gmail.com", "from_name": "MSF GROUP"}):
            r_bad = self.client.post(
                "/api/emailing/spam-check",
                headers=csrf,
                json={"subject": exec_tpl["subject"], "body": exec_tpl["body"]},
            )
        self.assertEqual(r_bad.status_code, 200)
        bj = r_bad.get_json()
        self.assertEqual(bj["level"], "danger")
        self.assertTrue(any(c["level"] == "critical" and "DMARC" in c["title"] for c in bj["checks"]))

        # 4. Same email via Google Apps Script relay scores excellent
        with patch("campaigns._pick_smtp_account", return_value={"id": -1, "transport": "http", "provider": "gas_webhook", "username": "micro.optima.workshops@gmail.com", "from_name": "MSF GROUP"}):
            r_good = self.client.post(
                "/api/emailing/spam-check",
                headers=csrf,
                json={"subject": exec_tpl["subject"], "body": exec_tpl["body"]},
            )
        self.assertEqual(r_good.status_code, 200)
        gj = r_good.get_json()
        self.assertGreaterEqual(gj["score"], 85)
        self.assertEqual(gj["level"], "excellent")

        # 4b. Spam checker flags localhost URLs, shared PaaS domains, and promotional subject emojis
        r_flags = campaigns.analyze_spam_risk(
            subject="🚀 Offre spéciale atelier",
            body="Voir http://127.0.0.1:5050/test et https://demo.up.railway.app/offre",
            smtp_acc={"id": -1, "transport": "http", "provider": "gas_webhook", "username": "micro.optima.workshops@gmail.com"},
            base_url="http://127.0.0.1:5050",
        )
        titles = " | ".join(c["title"] for c in r_flags["checks"])
        self.assertIn("Liens locaux", titles)
        self.assertIn("cloud partagé", titles)
        self.assertIn("Emoji promotionnel", titles)
        self.assertIn("URL publique HTTPS non configurée", titles)

        # 5. UI markers present
        idx_html = self.client.get("/").get_data(as_text=True)
        for tok in ("checkSpamBtn", "spamCheckResult", "dmarcFreeEmailWarn", "switchToGasBtn"):
            self.assertIn(tok, idx_html)

    def test_60_rentree_11_janvier_2027_4_formations_form(self):
        # 1. GET main form returns 200 with all 4 formations, Bon Privilège field, and QR payment box
        r = self.client.get("/f/rentree-11-janvier-2027")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        expected_formations = [
            "Anglais des Affaires pour les Professionnels",
            "Anglais Pratique pour les Étudiants",
            "Informatique pour les Étudiants",
            "IA pour Booster la Productivité des Professionnels",
        ]
        for fname in expected_formations:
            self.assertIn(fname, html)
        self.assertIn("Code Bon Privilège 15 000 FCFA", html)
        self.assertIn("Mixx by Yas", html)
        self.assertIn("Flooz", html)

        # 2. Query param ?formation=4 pre-checks the 4th radio button
        r4 = self.client.get("/f/rentree-11-janvier-2027?formation=4")
        self.assertEqual(r4.status_code, 200)
        html4 = r4.get_data(as_text=True)
        self.assertRegex(
            html4,
            r'value="[^"]*IA pour Booster la Productivité des Professionnels"[^>]*checked',
        )

        # 3. POST submission saves MSF-JAN27 dossier and renders recap with Bon Privilège
        r_post = self.client.post(
            "/f/rentree-11-janvier-2027",
            data={
                "dossier_num": "MSF-JAN27-TEST1",
                "civilite": "M.",
                "last_name": "KOFFI",
                "first_name": "Ama",
                "dob": "1998-05-12",
                "phone": "+22890112233",
                "email": "ama.jan27@example.com",
                "adresse": "Avédji Limousine",
                "profession": "Salarié(e) / Cadre",
                "session_choice": "🤖 4. IA pour Booster la Productivité des Professionnels",
                "level_choice": "Intermédiaire",
                "objectif": "🌙 Soir / Professionnels (18h30 – 20h30)",
                "payment_plan": "Frais d'Inscription (5 000 FCFA)",
                "payment_method": "Mixx by Yas (TMoney)",
                "payment_ref": "TX-JAN27-01",
                "custom_1": "VIP15K-ABC123",
                "consent": "on",
            },
        )
        self.assertEqual(r_post.status_code, 200)
        post_html = r_post.get_data(as_text=True)
        self.assertIn("MSF-JAN27-TEST1", post_html)
        self.assertIn("VIP15K-ABC123", post_html)
        self.assertIn("IA pour Booster la Productivité des Professionnels", post_html)

        # 4. Voucher page ok-box links to the Jan 11 2027 registration form
        r_claim = self.client.post(
            "/bon/VIP15K",
            data={
                "holder_name": "Kodjo Test",
                "holder_phone": "+22890998877",
                "holder_email": "kodjo.jan27@example.com",
                "interest_pole": "Pôle 2 · Informatique, IA Appliquée & Python",
            },
        )
        self.assertEqual(r_claim.status_code, 200)
        self.assertIn("/f/rentree-11-janvier-2027", r_claim.get_data(as_text=True))

    def test_61_multichannel_comm_kit_wa_email_linkedin_social(self):
        csrf = {"X-CSRF-Token": self._get_csrf()}

        # 1. WhatsApp templates include all 6 new Jan 11 2027 scripts + main overview
        wa_res = self.client.get("/api/whatsapp/templates")
        self.assertEqual(wa_res.status_code, 200)
        wa_names = [it["name"] for it in wa_res.get_json()["items"]]
        for expected in (
            "[11 Janv.] Anglais des Affaires",
            "[11 Janv.] Anglais Pratique",
            "[11 Janv.] Informatique",
            "[11 Janv.] IA Productivité",
            "Bon Privilège 15 000 FCFA (Suite Appel)",
            "Relance Dernières Places",
        ):
            self.assertTrue(any(expected in n for n in wa_names), f"Missing WA template: {expected}")

        # 2. Email templates include 5 Executive HTML templates with logo for Jan 11 2027
        em_res = self.client.get("/api/templates")
        self.assertEqual(em_res.status_code, 200)
        em_items = em_res.get_json()["items"]
        jan_emails = [
            it for it in em_items
            if ("11 Janv" in (it.get("name") or "") or "11 Janvier 2027" in (it.get("name") or ""))
        ]
        self.assertGreaterEqual(len(jan_emails), 5)
        for it in jan_emails:
            self.assertIn("msf-group-logo.png", it.get("body") or "", f"Logo missing in email template: {it.get('name')}")

        # 3. Social / SMS / Phone Script library has 12 seeded items covering all channels
        soc_res = self.client.get("/api/social/templates")
        self.assertEqual(soc_res.status_code, 200)
        soc_items = soc_res.get_json()["items"]
        self.assertGreaterEqual(len(soc_items), 12)
        channels = {it["channel"] for it in soc_items}
        for ch in ("linkedin", "linkedin_dm", "facebook", "wa_status", "instagram", "tiktok", "sms", "phone_script"):
            self.assertIn(ch, channels, f"Missing channel: {ch}")

        # 4. Channel filter works
        li_res = self.client.get("/api/social/templates?channel=linkedin")
        self.assertEqual(li_res.status_code, 200)
        li_items = li_res.get_json()["items"]
        self.assertGreaterEqual(len(li_items), 3)
        self.assertTrue(all(it["channel"] == "linkedin" for it in li_items))

        # 5. Full CRUD cycle: POST -> PUT -> DELETE
        c_res = self.client.post(
            "/api/social/templates",
            headers=csrf,
            json={
                "channel": "linkedin",
                "category": "Test Kit",
                "title": "Post LinkedIn Test",
                "body": "Contenu de test 11 Janvier 2027",
                "cta_url": "https://web-production-c827d2f7.up.railway.app/f/rentree-11-janvier-2027",
                "hashtags": "#MSFGROUP",
            },
        )
        self.assertEqual(c_res.status_code, 201)
        tid = c_res.get_json()["item"]["id"]

        u_res = self.client.put(
            f"/api/social/templates/{tid}",
            headers=csrf,
            json={
                "channel": "sms",
                "category": "Test Kit Maj",
                "title": "SMS Test Modifié",
                "body": "SMS court test",
                "cta_url": "",
                "hashtags": "",
            },
        )
        self.assertEqual(u_res.status_code, 200)
        self.assertEqual(u_res.get_json()["item"]["channel"], "sms")
        self.assertEqual(u_res.get_json()["item"]["title"], "SMS Test Modifié")

        d_res = self.client.delete(f"/api/social/templates/{tid}", headers=csrf)
        self.assertEqual(d_res.status_code, 200)

        # 6. UI markers exist in /
        idx_html = self.client.get("/").get_data(as_text=True)
        for tok in ("socialTplGrid", "saveSocialTplBtn", "socialTplChannelFilter"):
            self.assertIn(tok, idx_html)

    def test_62_saas_subscription_keys_binding_revocation_renewal_quota(self):
        import app as app_mod

        admin_client = app_mod.app.test_client()
        sa_client = app_mod.app.test_client()

        def _csrf_for(cli):
            html = cli.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m, "CSRF meta tag missing")
            return {"X-CSRF-Token": m.group(1)}

        # Fetch CSRF token for admin_client
        csrf_admin = _csrf_for(admin_client)

        # 1. Generate a paid starter key with max_contacts=2 via API
        r_gen = admin_client.post(
            "/api/admin/license/generate",
            headers=csrf_admin,
            json={
                "client_name": "Cabinet SaaS Test",
                "client_phone": "+22890123456",
                "client_email": "dg@cabinet-test.tg",
                "plan": "starter",
                "price_fcfa": 15000,
                "days": 30,
                "max_contacts": 2,
            },
        )
        self.assertEqual(r_gen.status_code, 200)
        gdata = r_gen.get_json()
        self.assertTrue(gdata["ok"])
        lic_id = gdata["id"]
        lic_key = gdata["license_key"]
        self.assertIn("/signup?key=", gdata["signup_url"])

        # 2. First self-service /signup binds key to new isolated workspace
        r_up1 = sa_client.post(
            "/api/signup",
            json={
                "license_key": lic_key,
                "company_name": "Cabinet SaaS Test SARL",
                "full_name": "Ama Directeur",
                "username": "ama_saas_t62",
                "password": "Password123!",
            },
        )
        self.assertEqual(r_up1.status_code, 201)
        ws_id = r_up1.get_json()["workspace"]["id"]
        self.assertGreater(ws_id, 1)

        # Anti-sharing: second /signup using the SAME key must be rejected
        r_up2 = app_mod.app.test_client().post(
            "/api/signup",
            json={
                "license_key": lic_key,
                "company_name": "Pirate Copy Corp",
                "full_name": "Pirate User",
                "username": "pirate_t62",
                "password": "Password123!",
            },
        )
        self.assertEqual(r_up2.status_code, 400)
        self.assertIn("déjà utilisée", r_up2.get_json()["error"])

        # 3. Contact quota enforcement on bound client workspace (max_contacts=2)
        csrf_sa = _csrf_for(sa_client)
        c1 = sa_client.post("/api/contacts", headers=csrf_sa, json={"email": "c1@t62.tg", "full_name": "One"})
        c2 = sa_client.post("/api/contacts", headers=csrf_sa, json={"email": "c2@t62.tg", "full_name": "Two"})
        c3 = sa_client.post("/api/contacts", headers=csrf_sa, json={"email": "c3@t62.tg", "full_name": "Three"})
        self.assertEqual(c1.status_code, 201)
        self.assertEqual(c2.status_code, 201)
        self.assertEqual(c3.status_code, 402)
        self.assertTrue(c3.get_json().get("quota_exceeded"))

        # 4. Log admin back in for workspace 1 (auth_enabled was turned on by /api/signup)
        with app_mod.db.get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO users (username, display_name, role, password_hash, workspace_id, created_at) "
                "VALUES ('owner_t62', 'Owner', 'admin', ?, 1, '2026-12-30T00:00:00')",
                (app_mod._hash_password("OwnerPass123!"),),
            )
        admin_csrf_login = admin_client.get("/login").get_data(as_text=True)
        import re as _re
        m_csrf = _re.search(r'name="csrf_token" value="([^"]+)"', admin_csrf_login)
        admin_client.post(
            "/login",
            data={"username": "owner_t62", "password": "OwnerPass123!", "csrf_token": m_csrf.group(1) if m_csrf else ""},
        )
        csrf_admin = _csrf_for(admin_client)

        # Revoke client license -> client immediately gets 402 on API and redirect to /license on /
        r_rev = admin_client.post(f"/api/admin/license/{lic_id}/revoke", headers=csrf_admin)
        self.assertEqual(r_rev.status_code, 200)

        r_blocked_api = sa_client.get("/api/contacts")
        self.assertEqual(r_blocked_api.status_code, 402)
        self.assertTrue(r_blocked_api.get_json().get("revoked"))

        r_blocked_html = sa_client.get("/")
        self.assertIn(r_blocked_html.status_code, (301, 302))
        self.assertIn("/license", r_blocked_html.headers.get("Location", ""))

        # Owner admin (ws_id=1) stays fully operational
        self.assertEqual(admin_client.get("/api/contacts").status_code, 200)

        # 5. Renew license +30j -> auto-applied to bound client workspace & unlocks access immediately
        r_ren = admin_client.post(
            f"/api/admin/license/{lic_id}/renew",
            headers=csrf_admin,
            json={"days": 30, "price_fcfa": 15000},
        )
        self.assertEqual(r_ren.status_code, 200)
        self.assertEqual(r_ren.get_json().get("auto_applied_workspace_id"), ws_id)

        self.assertEqual(sa_client.get("/api/contacts").status_code, 200)

        # 6. Reseller stats exposed in history endpoint
        r_hist = admin_client.get("/api/admin/license/history")
        self.assertEqual(r_hist.status_code, 200)
        stats = r_hist.get_json()["stats"]
        self.assertGreaterEqual(stats["active_count"], 1)
        self.assertGreaterEqual(stats["revenue_fcfa"], 15000)

        # 7. Public sales/activation pages return 200 with QR codes
        for pub_path in ("/license", "/signup", "/landing"):
            rp = app_mod.app.test_client().get(pub_path)
            self.assertEqual(rp.status_code, 200, f"{pub_path} failed")
        self.assertIn("Mixx by Yas", app_mod.app.test_client().get("/license").get_data(as_text=True))
        landing_html = app_mod.app.test_client().get("/landing").get_data(as_text=True)
        for token in ("WhatsApp", "Anti-Spam", "Mixx by Yas", "Kanban", "War Room", "Marque Blanche"):
            self.assertIn(token, landing_html)

        # Restore auth_enabled=0 if test suite expects clean default for subsequent tests
        app_mod._set_setting("auth_enabled", "0")

    def test_63_client_admin_cannot_resell_or_escape_workspace(self):
        import app as app_mod

        owner = app_mod.app.test_client()
        buyer = app_mod.app.test_client()

        def _csrf_for(cli):
            html = cli.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m, "CSRF meta tag missing")
            return {"X-CSRF-Token": m.group(1)}

        # Ensure owner account exists on workspace 1
        with app_mod.db.get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO users (username, display_name, role, password_hash, workspace_id, created_at) "
                "VALUES ('owner_t63', 'Super Owner', 'admin', ?, 1, '2026-12-30T00:00:00')",
                (app_mod._hash_password("OwnerPass123!"),),
            )
            owner_uid = conn.execute("SELECT id FROM users WHERE username = 'owner_t63'").fetchone()["id"]

        # Issue key as owner (local mode auth_enabled=0 -> super admin)
        csrf_o = _csrf_for(owner)
        r_key = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Client Acheteur T63", "plan": "pro", "days": 30, "price_fcfa": 30000},
        )
        self.assertEqual(r_key.status_code, 200)
        lic_id = r_key.get_json()["id"]
        lic_key = r_key.get_json()["license_key"]

        # Buyer activates their own isolated workspace via /api/signup (sets auth_enabled=1)
        r_up = buyer.post(
            "/api/signup",
            json={
                "license_key": lic_key,
                "company_name": "Acheteur T63 SARL",
                "full_name": "Client Acheteur",
                "username": "buyer_t63",
                "password": "BuyerPass123!",
            },
        )
        self.assertEqual(r_up.status_code, 201)
        buyer_ws_id = r_up.get_json()["workspace"]["id"]
        buyer_slug = r_up.get_json()["workspace"]["slug"]
        buyer_login_url = r_up.get_json()["login_url"]
        self.assertGreater(buyer_ws_id, 1)
        self.assertTrue(buyer_login_url.endswith(f"/app/{buyer_slug}/login"))

        csrf_b = _csrf_for(buyer)

        # 1. Buyer CANNOT access ANY reseller / super-admin endpoint (all must return 403)
        self.assertEqual(buyer.get("/api/admin/license/history").status_code, 403)
        self.assertEqual(
            buyer.post("/api/admin/license/generate", headers=csrf_b, json={"client_name": "Pirate"}).status_code,
            403,
        )
        self.assertEqual(buyer.post(f"/api/admin/license/{lic_id}/revoke", headers=csrf_b).status_code, 403)
        self.assertEqual(buyer.post(f"/api/admin/license/{lic_id}/renew", headers=csrf_b, json={"days": 30}).status_code, 403)
        self.assertEqual(buyer.post("/api/workspaces", headers=csrf_b, json={"name": "Rogue WS"}).status_code, 403)
        self.assertEqual(buyer.post("/api/workspaces/switch", headers=csrf_b, json={"workspace_id": 1}).status_code, 403)
        self.assertEqual(buyer.post("/api/admin/auth-toggle", headers=csrf_b, json={"enabled": False}).status_code, 403)
        self.assertEqual(buyer.get("/api/backup/download").status_code, 403)

        # 2. Buyer sees only THEIR workspace and is_super_admin=False
        ws_list = buyer.get("/api/workspaces").get_json()
        self.assertFalse(ws_list["is_super_admin"])
        self.assertEqual([w["id"] for w in ws_list["items"]], [buyer_ws_id])

        st_b = buyer.get("/api/admin/status").get_json()
        self.assertFalse(st_b["is_super_admin"])
        self.assertEqual(st_b["workspace_id"], buyer_ws_id)

        # 3. Buyer can add a commercial in THEIR own workspace, cannot delete owner user in WS #1
        r_add_emp = buyer.post(
            "/api/admin/users",
            headers=csrf_b,
            json={"username": "emp_t63", "display_name": "Commercial Client", "role": "commercial", "password": "EmpPass123!"},
        )
        self.assertEqual(r_add_emp.status_code, 201)
        st_b2 = buyer.get("/api/admin/status").get_json()
        b_usernames = {u["username"] for u in st_b2["users"]}
        self.assertIn("buyer_t63", b_usernames)
        self.assertIn("emp_t63", b_usernames)
        self.assertNotIn("owner_t63", b_usernames)
        self.assertEqual(buyer.delete(f"/api/admin/users/{owner_uid}", headers=csrf_b).status_code, 403)

        # 4. Buyer stays strictly locked to buyer_ws_id after logout + login via private slug URL
        r_lo = buyer.get("/logout")
        self.assertEqual(r_lo.status_code, 302)
        self.assertIn(f"/app/{buyer_slug}/login", r_lo.headers.get("Location", ""))

        # Buyer credentials MUST be rejected on owner's /login portal
        login_html = buyer.get("/login").get_data(as_text=True)
        m = re.search(r'name="csrf_token" value="([^"]+)"', login_html)
        r_wrong_portal = buyer.post(
            "/login",
            data={"username": "buyer_t63", "password": "BuyerPass123!", "csrf_token": m.group(1) if m else ""},
        )
        self.assertEqual(r_wrong_portal.status_code, 200)
        self.assertEqual(buyer.get("/api/admin/status").status_code, 401)

        # Buyer logs in successfully via their own /app/<slug>/login portal
        p_login_html = buyer.get(f"/app/{buyer_slug}/login").get_data(as_text=True)
        mp = re.search(r'name="csrf_token" value="([^"]+)"', p_login_html)
        r_ok_portal = buyer.post(
            f"/app/{buyer_slug}/login",
            data={"username": "buyer_t63", "password": "BuyerPass123!", "csrf_token": mp.group(1) if mp else ""},
        )
        self.assertEqual(r_ok_portal.status_code, 302)
        st_re = buyer.get("/api/admin/status").get_json()
        self.assertEqual(st_re["workspace_id"], buyer_ws_id)
        self.assertFalse(st_re["is_super_admin"])
        self.assertEqual(buyer.get("/api/admin/license/history").status_code, 403)

        # 5. Super-Admin (WS #1) still has full reseller rights after logging in
        o_login_html = owner.get("/login").get_data(as_text=True)
        mo = re.search(r'name="csrf_token" value="([^"]+)"', o_login_html)
        owner.post(
            "/login",
            data={"username": "owner_t63", "password": "OwnerPass123!", "csrf_token": mo.group(1) if mo else ""},
        )
        self.assertTrue(owner.get("/api/admin/status").get_json()["is_super_admin"])
        self.assertEqual(owner.get("/api/admin/license/history").status_code, 200)

        # 6. UI markers for hiding reseller controls exist
        idx_html = owner.get("/").get_data(as_text=True)
        for tok in ("resellerConsoleBlock", "multiTenantAdminBlock", "authEnabledToggleWrap"):
            self.assertIn(tok, idx_html)

        # Restore auth_enabled=0 for clean default
        app_mod._set_setting("auth_enabled", "0")

    def test_64_license_internal_whatsapp_delivery(self):
        from unittest.mock import patch
        import app as app_mod

        owner = app_mod.app.test_client()
        buyer = app_mod.app.test_client()

        def _csrf_for(cli):
            html = cli.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m, "CSRF meta tag missing")
            return {"X-CSRF-Token": m.group(1)}

        csrf_o = _csrf_for(owner)
        r_gen = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={
                "client_name": "Client WA Interne",
                "client_phone": "+22890112244",
                "plan": "pro",
                "days": 30,
                "price_fcfa": 30000,
            },
        )
        self.assertEqual(r_gen.status_code, 200)
        lic_id = r_gen.get_json()["id"]
        lic_key = r_gen.get_json()["license_key"]

        # 1. Deliver succeeds through internal WhatsApp bridge
        with patch("wa_client.send_message", return_value={"ok": True, "id": "WA-123"}) as mock_send:
            r_ok = owner.post(f"/api/admin/license/{lic_id}/deliver-whatsapp", headers=csrf_o, json={})
        self.assertEqual(r_ok.status_code, 200)
        self.assertTrue(r_ok.get_json()["ok"])
        mock_send.assert_called_once()
        kw = mock_send.call_args.kwargs
        self.assertEqual(kw["phone"], "+22890112244")
        self.assertIn(lic_key, kw["text"])
        self.assertIn("/signup?key=", kw["text"])

        # 2. When internal WhatsApp bridge is offline, returns 400 with wa.me fallback URL
        with patch("wa_client.send_message", return_value={"ok": False, "error": "WhatsApp non connecté"}):
            r_fail = owner.post(f"/api/admin/license/{lic_id}/deliver-whatsapp", headers=csrf_o, json={})
        self.assertEqual(r_fail.status_code, 400)
        fdata = r_fail.get_json()
        self.assertFalse(fdata["ok"])
        self.assertTrue(fdata.get("wa_fallback_url", "").startswith("https://wa.me/22890112244?text="))

        # 3. Client buyer workspace cannot call deliver-whatsapp (403)
        r_up = buyer.post(
            "/api/signup",
            json={
                "license_key": lic_key,
                "company_name": "Client WA Corp",
                "full_name": "Client WA",
                "username": "buyer_t64",
                "password": "BuyerPass123!",
            },
        )
        self.assertEqual(r_up.status_code, 201)
        csrf_b = _csrf_for(buyer)
        self.assertEqual(
            buyer.post(f"/api/admin/license/{lic_id}/deliver-whatsapp", headers=csrf_b, json={}).status_code,
            403,
        )

        # Restore auth_enabled=0 for clean default
        app_mod._set_setting("auth_enabled", "0")

    def test_65_full_client_tenant_isolation_all_modules(self):
        import app as app_mod

        owner = app_mod.app.test_client()
        buyer = app_mod.app.test_client()

        def _csrf_for(cli):
            html = cli.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m, "CSRF meta tag missing")
            return {"X-CSRF-Token": m.group(1)}

        csrf_o = _csrf_for(owner)

        # Ensure owner workspace 1 has seeded WhatsApp/Email/Social/Form/Catalog/Academy/QR data
        self.assertGreater(len(owner.get("/api/whatsapp/templates").get_json()["items"]), 0)
        self.assertGreater(len(owner.get("/api/templates").get_json()["items"]), 0)
        self.assertGreater(len(owner.get("/api/social/templates").get_json()["items"]), 0)
        self.assertGreater(len(owner.get("/api/forms").get_json()["items"]), 0)
        self.assertTrue(owner.get("/api/workspace/payment-qr").get_json()["configured"])

        # Add a WA conversation in WS #1
        app_mod.wa_client.process_webhook_event(
            {
                "event": "messages",
                "contacts": [{"jid": "22890001122@s.whatsapp.net", "phone": "+22890001122", "name": "Owner Contact"}],
                "messages": [{"id": "MSG-OWNER-1", "jid": "22890001122@s.whatsapp.net", "phone": "+22890001122", "body": "Message privé MSF"}],
            },
            workspace_id=1,
        )
        self.assertGreaterEqual(len(owner.get("/api/wa/conversations").get_json()["items"]), 1)

        # Owner can configure Google Drive OAuth2 live
        r_go = owner.post(
            "/api/gdrive/oauth/config",
            headers=csrf_o,
            json={"client_id": "test-cid.apps.googleusercontent.com", "client_secret": "GOCSPX-test-secret"},
        )
        self.assertEqual(r_go.status_code, 200)
        self.assertTrue(r_go.get_json()["configured"])

        # Generate key & sign up brand-new paying client workspace (WS #2+)
        r_key = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Client Isolé T65", "plan": "pro", "days": 30, "price_fcfa": 30000},
        )
        self.assertEqual(r_key.status_code, 200)
        lic_key = r_key.get_json()["license_key"]

        r_up = buyer.post(
            "/api/signup",
            json={
                "license_key": lic_key,
                "company_name": "Client Isolé T65 SARL",
                "full_name": "Koffi Acheteur",
                "username": "buyer_t65",
                "password": "BuyerPass123!",
            },
        )
        self.assertEqual(r_up.status_code, 201)
        buyer_ws_id = r_up.get_json()["workspace"]["id"]
        buyer_slug = r_up.get_json()["workspace"]["slug"]
        buyer_login_url = r_up.get_json()["login_url"]
        self.assertGreater(buyer_ws_id, 1)
        self.assertTrue(buyer_login_url.endswith(f"/app/{buyer_slug}/login"))
        csrf_b = _csrf_for(buyer)

        # 1. Zero owner data leaked in ANY module for buyer
        self.assertEqual(buyer.get("/api/whatsapp/templates").get_json()["items"], [])
        self.assertEqual(buyer.get("/api/templates").get_json()["items"], [])
        self.assertEqual(buyer.get("/api/social/templates").get_json()["items"], [])
        self.assertEqual(buyer.get("/api/forms").get_json()["items"], [])
        self.assertEqual(buyer.get("/api/sequences").get_json()["items"], [])
        self.assertEqual(buyer.get("/api/catalog/items").get_json()["items"], [])
        self.assertEqual(buyer.get("/api/academy/dashboard").get_json()["cohorts"], [])
        self.assertEqual(buyer.get("/api/wa/conversations").get_json()["items"], [])

        # 2. Payment QR box is EMPTY for buyer (never shows YAO OSSENTINI MAWOUGNA or MSF QRs)
        pq_b = buyer.get("/api/workspace/payment-qr").get_json()
        self.assertFalse(pq_b["configured"])
        self.assertEqual(pq_b["mixx_alias"], "")
        self.assertEqual(pq_b["mixx_holder"], "")

        # Buyer sets their own QR without affecting WS #1
        buyer.post(
            "/api/workspace/payment-qr",
            headers=csrf_b,
            json={"mixx_holder": "ENTREPRISE CLIENT", "mixx_alias": "+22899887766"},
        )
        self.assertEqual(buyer.get("/api/workspace/payment-qr").get_json()["mixx_alias"], "+22899887766")
        self.assertEqual(app_mod.db.get_workspace_payment_qr(1)["mixx_alias"], "+22871636346")

        # 3. CBA settings for buyer have no Avédji / owner WhatsApp / owner flyer
        cba_b = buyer.get("/api/cba/admin/overview").get_json()
        cba_cfg = cba_b.get("settings") or {}
        self.assertNotIn("Avédji", cba_cfg.get("official_address") or "")
        self.assertNotIn("78 26 10 96", cba_cfg.get("official_whatsapp") or "")
        self.assertNotIn("cba-ambassadors.jpg", cba_cfg.get("flyer_url") or "")

        # 4. Buyer cannot modify global Google Drive OAuth2 credentials
        self.assertEqual(
            buyer.post(
                "/api/gdrive/oauth/config",
                headers=csrf_b,
                json={"client_id": "hijack", "client_secret": "hijack"},
            ).status_code,
            403,
        )

        # 5. WhatsApp bridge ports are strictly distinct per workspace
        self.assertNotEqual(app_mod.wa_client._ws_port(1), app_mod.wa_client._ws_port(buyer_ws_id))
        self.assertNotEqual(app_mod.wa_client._auth_dir(1), app_mod.wa_client._auth_dir(buyer_ws_id))

        # Restore auth_enabled=0 for clean default
        app_mod._set_setting("auth_enabled", "0")

    def test_66_deep_audit_zero_owner_leak_smtp_inventory_sops_workflows_ai(self):
        import app as app_mod
        import future_lab

        owner = app_mod.app.test_client()
        buyer = app_mod.app.test_client()

        def _csrf_for(cli):
            html = cli.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m, "CSRF meta tag missing")
            return {"X-CSRF-Token": m.group(1)}

        csrf_o = _csrf_for(owner)

        # Create a rule in owner workspace 1
        self.assertGreaterEqual(len(owner.get("/api/workflows").get_json()["items"]), 1)

        # Sign up fresh client workspace (WS #2+)
        r_key = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Client Audit T66", "plan": "pro", "days": 30, "price_fcfa": 30000},
        )
        self.assertEqual(r_key.status_code, 200)
        lic_key = r_key.get_json()["license_key"]

        r_up = buyer.post(
            "/api/signup",
            json={
                "license_key": lic_key,
                "company_name": "Clinique Lumière SARL",
                "full_name": "Dr. Mensah",
                "username": "buyer_t66",
                "password": "BuyerPass123!",
            },
        )
        self.assertEqual(r_up.status_code, 201)
        buyer_ws_id = r_up.get_json()["workspace"]["id"]
        csrf_b = _csrf_for(buyer)

        # 1. SMTP & HTTP Mail config MUST NOT contain owner email or MSF GROUP
        smtp_b = buyer.get("/api/smtp").get_json()
        self.assertEqual(smtp_b["username"], "")
        self.assertNotIn("micro.optima", smtp_b["http_mail"]["from_email"].lower())
        self.assertNotIn("msf", smtp_b["http_mail"]["from_name"].lower())
        self.assertEqual(buyer.get("/api/smtp-accounts").get_json()["items"], [])

        # 2. Inventory & SOPs are empty for client (no TSHIRT-MSF / SOP MSF)
        import autonomy_hub, governance_hub
        inv_b = autonomy_hub.get_inventory_overview(buyer_ws_id) if hasattr(autonomy_hub, "get_inventory_overview") else autonomy_hub.list_inventory(buyer_ws_id)
        self.assertEqual(inv_b.get("items") or [], [])
        sops_b = governance_hub.list_sops(buyer_ws_id)
        self.assertEqual(sops_b, [])

        # 3. Workflows are isolated by workspace
        self.assertEqual(buyer.get("/api/workflows").get_json()["items"], [])
        r_wf = buyer.post(
            "/api/workflows",
            headers=csrf_b,
            json={
                "name": "Règle Client T66",
                "trigger_event": "contact_created",
                "action_type": "add_tag",
                "action_config": {"tag": "NouveauPatient"},
            },
        )
        self.assertEqual(r_wf.status_code, 201)
        self.assertEqual(len(buyer.get("/api/workflows").get_json()["items"]), 1)

        # 4. AI WhatsApp auto-reply for buyer workspace uses client brand (zero MSF / Avédji / 98 06 89 85)
        ai_res = future_lab.analyze_and_draft_wa_reply(
            "Bonjour, quels sont vos tarifs ?",
            push_name="Kofi",
            workspace_id=buyer_ws_id,
        )
        self.assertIn("Clinique Lumière SARL", ai_res["reply"])
        for forbidden in ("MSF GROUP", "Avédji", "Avedji", "98 06 89 85"):
            self.assertNotIn(forbidden, ai_res["reply"])

        # 5. Clear result-oriented landing page returns 200 with all required keywords
        land_html = app_mod.app.test_client().get("/landing").get_data(as_text=True)
        for tok in ("Ce que vous gagnez concrètement", "WhatsApp", "Anti-Spam", "Mixx by Yas", "Kanban", "War Room", "Marque Blanche"):
            self.assertIn(tok, land_html)

        # Restore auth_enabled=0 for clean default
        app_mod._set_setting("auth_enabled", "0")

    def test_67_unique_per_client_login_url_and_shared_usernames(self):
        import sqlite3
        import app as app_mod

        owner = app_mod.app.test_client()
        alpha = app_mod.app.test_client()
        beta = app_mod.app.test_client()

        def _csrf_for(cli):
            html = cli.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m)
            return {"X-CSRF-Token": m.group(1)}

        def _form_csrf(html):
            m = re.search(r'name="csrf_token" value="([^"]+)"', html)
            return m.group(1) if m else ""

        # Reset auth_enabled=0 to generate two licenses as owner
        app_mod._set_setting("auth_enabled", "0")
        csrf_o = _csrf_for(owner)
        k_alpha = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Client Alpha", "plan": "pro", "days": 30, "price_fcfa": 30000},
        ).get_json()["license_key"]
        k_beta = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Client Beta", "plan": "starter", "days": 30, "price_fcfa": 15000},
        ).get_json()["license_key"]

        # Both clients sign up using IDENTICAL username "admin" and IDENTICAL password!
        r_a = alpha.post(
            "/api/signup",
            json={
                "license_key": k_alpha,
                "company_name": "Client Alpha T67",
                "full_name": "Directeur Alpha",
                "username": "admin",
                "password": "SamePass123!",
            },
        )
        self.assertEqual(r_a.status_code, 201)
        a_ws = r_a.get_json()["workspace"]
        a_slug = a_ws["slug"]
        a_url = r_a.get_json()["login_url"]
        self.assertTrue(a_url.endswith(f"/app/{a_slug}/login"))

        r_b = beta.post(
            "/api/signup",
            json={
                "license_key": k_beta,
                "company_name": "Client Beta T67",
                "full_name": "Directeur Beta",
                "username": "admin",
                "password": "SamePass123!",
            },
        )
        self.assertEqual(r_b.status_code, 201)
        b_ws = r_b.get_json()["workspace"]
        b_slug = b_ws["slug"]
        b_url = r_b.get_json()["login_url"]
        self.assertTrue(b_url.endswith(f"/app/{b_slug}/login"))
        self.assertNotEqual(a_ws["id"], b_ws["id"])
        self.assertNotEqual(a_slug, b_slug)

        # Invalid slug MUST return 404 (never fall back to WS#1)
        r_404 = app_mod.app.test_client().get("/app/entreprise-inexistante-xyz/login")
        self.assertEqual(r_404.status_code, 404)
        self.assertIn("Espace entreprise introuvable", r_404.get_data(as_text=True))

        # Private login pages are white-labeled with NO "MSF GROUP" mention
        a_html = alpha.get(f"/app/{a_slug}/login").get_data(as_text=True)
        self.assertIn("Client Alpha T67", a_html)
        self.assertNotIn("MSF GROUP", a_html)
        self.assertIn(f'action="/app/{a_slug}/login"', a_html)

        b_html = beta.get(f"/app/{b_slug}/login").get_data(as_text=True)
        self.assertIn("Client Beta T67", b_html)
        self.assertNotIn("MSF GROUP", b_html)

        # /app/<slug> entry redirects to /app/<slug>/login when logged out
        self.assertIn(f"/app/{a_slug}/login", app_mod.app.test_client().get(f"/app/{a_slug}").headers.get("Location", ""))

        # Logout sends each client back to THEIR private login page
        self.assertIn(f"/app/{a_slug}/login", alpha.get("/logout").headers.get("Location", ""))
        self.assertIn(f"/app/{b_slug}/login", beta.get("/logout").headers.get("Location", ""))

        # Login with same username="admin" + password="SamePass123!" opens the exact right workspace
        c1 = app_mod.app.test_client()
        c2 = app_mod.app.test_client()
        r1 = c1.post(
            f"/app/{a_slug}/login",
            data={"username": "admin", "password": "SamePass123!", "csrf_token": _form_csrf(c1.get(f"/app/{a_slug}/login").get_data(as_text=True))},
        )
        r2 = c2.post(
            f"/app/{b_slug}/login",
            data={"username": "admin", "password": "SamePass123!", "csrf_token": _form_csrf(c2.get(f"/app/{b_slug}/login").get_data(as_text=True))},
        )
        self.assertEqual(r1.status_code, 302)
        self.assertEqual(r2.status_code, 302)
        self.assertEqual(c1.get("/api/admin/status").get_json()["workspace_id"], a_ws["id"])
        self.assertEqual(c2.get("/api/admin/status").get_json()["workspace_id"], b_ws["id"])
        self.assertTrue(c1.get("/api/admin/status").get_json()["login_url"].endswith(f"/app/{a_slug}/login"))

        # Client cannot add duplicate username inside THEIR own workspace
        csrf_a = _csrf_for(c1)
        r_dup = c1.post(
            "/api/admin/users",
            headers=csrf_a,
            json={"username": "admin", "display_name": "Dup", "role": "commercial", "password": "DupPass123!"},
        )
        self.assertEqual(r_dup.status_code, 400)

        # Owner /login rejects client credentials (if owner doesn't share that password)
        c3 = app_mod.app.test_client()
        r_own_try = c3.post(
            "/login",
            data={"username": "admin", "password": "SamePass123!", "csrf_token": _form_csrf(c3.get("/login").get_data(as_text=True))},
        )
        self.assertEqual(r_own_try.status_code, 200)
        self.assertEqual(c3.get("/api/admin/status").status_code, 401)

        # list_issued_licenses exposes workspace_slug for bound workspaces
        lic_items = app_mod.licensing.list_issued_licenses()
        slugs_found = {it.get("workspace_slug") for it in lic_items}
        self.assertIn(a_slug, slugs_found)
        self.assertIn(b_slug, slugs_found)

        # Legacy DB migration test: rebuild users table with global UNIQUE -> preserves rows & allows duplicate username across WS
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            legacy_db = os.path.join(td, "legacy_users.db")
            conn = sqlite3.connect(legacy_db)
            conn.row_factory = sqlite3.Row
            conn.execute(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    display_name TEXT DEFAULT '',
                    role TEXT DEFAULT 'admin',
                    password_hash TEXT NOT NULL,
                    workspace_id INTEGER DEFAULT 1,
                    phone TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "INSERT INTO users (id, username, display_name, role, password_hash, workspace_id, created_at) "
                "VALUES (1, 'admin', 'Owner Legacy', 'admin', 'hash1', 1, '2026-01-01T00:00:00')"
            )
            conn.commit()
            conn.close()

            orig_db_path = app_mod.db.DB_PATH
            try:
                app_mod.db.DB_PATH = legacy_db
                app_mod.db.init_db()
                with app_mod.db.get_conn() as c_mig:
                    c_mig.execute(
                        "INSERT INTO users (username, display_name, role, password_hash, workspace_id, created_at) "
                        "VALUES ('admin', 'Client Legacy', 'admin', 'hash2', 2, '2026-01-02T00:00:00')"
                    )
                    rows = c_mig.execute("SELECT id, username, workspace_id FROM users ORDER BY workspace_id").fetchall()
                    self.assertEqual(len(rows), 2)
                    self.assertEqual((rows[0]["username"], rows[0]["workspace_id"]), ("admin", 1))
                    self.assertEqual((rows[1]["username"], rows[1]["workspace_id"]), ("admin", 2))
            finally:
                app_mod.db.DB_PATH = orig_db_path

        # Restore auth_enabled=0 for clean default
        app_mod._set_setting("auth_enabled", "0")

    def test_68_pack_securite_totale_contacts_audit_public_links_pwd_tokens_webhooks(self):
        import sqlite3, tempfile
        import app as app_mod

        owner = app_mod.app.test_client()
        alpha = app_mod.app.test_client()
        beta = app_mod.app.test_client()

        def _csrf_for(cli):
            html = cli.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m)
            return {"X-CSRF-Token": m.group(1)}

        def _form_csrf(html):
            m = re.search(r'name="csrf_token" value="([^"]+)"', html)
            return m.group(1) if m else ""

        app_mod._set_setting("auth_enabled", "0")
        csrf_o = _csrf_for(owner)

        # Ensure owner account on WS#1 exists
        app_mod._RATE_BUCKETS.clear()
        with app_mod.db.get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO users (username, display_name, role, password_hash, workspace_id, created_at) "
                "VALUES ('owner_t68', 'Super Owner', 'admin', ?, 1, '2026-12-30T00:00:00')",
                (app_mod._hash_password("OwnerPass123!"),),
            )

        k_alpha = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Alpha T68", "plan": "pro", "days": 30, "price_fcfa": 30000},
        ).get_json()["license_key"]
        k_beta = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Beta T68", "plan": "pro", "days": 30, "price_fcfa": 30000},
        ).get_json()["license_key"]

        # Both clients sign up with username="admin"
        r_a = alpha.post(
            "/api/signup",
            json={
                "license_key": k_alpha,
                "company_name": "Cabinet Alpha T68",
                "full_name": "Admin Alpha",
                "username": "admin",
                "password": "AlphaPass123!",
            },
        )
        r_b = beta.post(
            "/api/signup",
            json={
                "license_key": k_beta,
                "company_name": "Boutique Beta T68",
                "full_name": "Admin Beta",
                "username": "admin",
                "password": "BetaPass123!",
            },
        )
        self.assertEqual(r_a.status_code, 201)
        self.assertEqual(r_b.status_code, 201)
        a_ws_id = r_a.get_json()["workspace"]["id"]
        a_slug = r_a.get_json()["workspace"]["slug"]
        b_ws_id = r_b.get_json()["workspace"]["id"]
        b_slug = r_b.get_json()["workspace"]["slug"]
        csrf_a = _csrf_for(alpha)
        csrf_b = _csrf_for(beta)

        # 1. Contacts isolation: EXACT same email imported into WS#1, Alpha, and Beta independently!
        shared_em = "shared.prospect.t68@example.com"
        app_mod.db.upsert_contacts(
            [{"email": shared_em, "full_name": "Owner Copy", "company": "MSF"}],
            source_type="manual", source_name="test", extra_tag="MSF-TAG", workspace_id=1,
        )
        app_mod.db.upsert_contacts(
            [{"email": shared_em, "full_name": "Alpha Copy", "company": "Alpha"}],
            source_type="manual", source_name="test", extra_tag="ALPHA-TAG", workspace_id=a_ws_id,
        )
        app_mod.db.upsert_contacts(
            [{"email": shared_em, "full_name": "Beta Copy", "company": "Beta"}],
            source_type="manual", source_name="test", extra_tag="BETA-TAG", workspace_id=b_ws_id,
        )
        with app_mod.db.get_conn() as conn:
            rows = conn.execute(
                "SELECT workspace_id, full_name, tags FROM contacts WHERE email = ? ORDER BY workspace_id",
                (shared_em,),
            ).fetchall()
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["full_name"], "Owner Copy")
            self.assertEqual(rows[1]["full_name"], "Alpha Copy")
            self.assertEqual(rows[2]["full_name"], "Beta Copy")

        # 1b. Legacy contacts table migration (email TEXT UNIQUE -> UNIQUE(workspace_id, email))
        with tempfile.TemporaryDirectory() as td:
            legacy_db = os.path.join(td, "legacy_contacts.db")
            lc = sqlite3.connect(legacy_db)
            lc.row_factory = sqlite3.Row
            lc.execute(
                """
                CREATE TABLE contacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL,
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
                    workspace_id INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            lc.execute(
                "INSERT INTO contacts (id, email, full_name, workspace_id, created_at, updated_at) "
                "VALUES (7, 'dup@test.tg', 'WS1 Row', 1, '2026-01-01', '2026-01-01')"
            )
            lc.commit()
            lc.close()
            orig_db_path = app_mod.db.DB_PATH
            try:
                app_mod.db.DB_PATH = legacy_db
                app_mod.db.init_db()
                with app_mod.db.get_conn() as cm:
                    cm.execute(
                        "INSERT INTO contacts (email, full_name, workspace_id, created_at, updated_at) "
                        "VALUES ('dup@test.tg', 'WS2 Row', 2, '2026-01-02', '2026-01-02')"
                    )
                    m_rows = cm.execute("SELECT id, email, workspace_id FROM contacts ORDER BY workspace_id").fetchall()
                    self.assertEqual(len(m_rows), 2)
                    self.assertEqual((m_rows[0]["id"], m_rows[0]["workspace_id"]), (7, 1))
                    self.assertEqual(m_rows[1]["workspace_id"], 2)
            finally:
                app_mod.db.DB_PATH = orig_db_path

        # 2. Audit logs isolation even when both clients share username "admin"
        with app_mod.app.test_request_context():
            app_mod._log_audit("secret_beta_action", "BETA-ONLY-DETAIL", workspace_id=b_ws_id)
            app_mod._log_audit("alpha_own_action", "ALPHA-ONLY-DETAIL", workspace_id=a_ws_id)
        aud_a = alpha.get("/api/admin/status").get_json()["audits"]
        a_details = " ".join(x.get("detail", "") for x in aud_a)
        self.assertIn("ALPHA-ONLY-DETAIL", a_details)
        self.assertNotIn("BETA-ONLY-DETAIL", a_details)

        # 3. Public client shortcuts /c/<slug>/<subpath> and ?ws=<slug>
        anon = app_mod.app.test_client()
        r_short = anon.get(f"/c/{a_slug}/catalogue")
        self.assertEqual(r_short.status_code, 302)
        self.assertIn(f"/catalogue?ws={a_slug}", r_short.headers.get("Location", ""))
        cat_html = anon.get(f"/catalogue?ws={a_slug}").get_data(as_text=True)
        self.assertIn("Cabinet Alpha T68", cat_html)
        self.assertEqual(anon.get("/c/inconnu-xyz-999/catalogue").status_code, 404)

        # 4. Self-service password change & admin password reset (strict cross-tenant guard)
        self.assertEqual(
            alpha.post(
                "/api/admin/me/password",
                headers=csrf_a,
                json={"current_password": "WRONG", "new_password": "NewAlphaPass123!"},
            ).status_code,
            400,
        )
        self.assertEqual(
            alpha.post(
                "/api/admin/me/password",
                headers=csrf_a,
                json={"current_password": "AlphaPass123!", "new_password": "NewAlphaPass123!"},
            ).status_code,
            200,
        )
        alpha.get("/logout")
        r_relogin = alpha.post(
            f"/app/{a_slug}/login",
            data={"username": "admin", "password": "NewAlphaPass123!", "csrf_token": _form_csrf(alpha.get(f"/app/{a_slug}/login").get_data(as_text=True))},
        )
        self.assertEqual(r_relogin.status_code, 302)
        csrf_a = _csrf_for(alpha)

        # Alpha cannot reset Beta's admin password (403)
        beta_uid = beta.get("/api/admin/status").get_json()["users"][0]["id"]
        self.assertEqual(
            alpha.post(
                f"/api/admin/users/{beta_uid}/reset-password",
                headers=csrf_a,
                json={"new_password": "HackedPass123!"},
            ).status_code,
            403,
        )

        # Owner Super-Admin CAN reset Beta's password (200)
        owner.post(
            "/login",
            data={"username": "owner_t68", "password": "OwnerPass123!", "csrf_token": _form_csrf(owner.get("/login").get_data(as_text=True))},
        )
        csrf_o = _csrf_for(owner)
        self.assertEqual(
            owner.post(
                f"/api/admin/users/{beta_uid}/reset-password",
                headers=csrf_o,
                json={"new_password": "OwnerResetPass123!"},
            ).status_code,
            200,
        )

        # 5. Protected /quote/<id> & /receipt/<id> (unguessable ?t= token required for external viewers)
        q_res = alpha.post(
            "/api/quotes",
            headers=csrf_a,
            json={
                "client_name": "Prospect Devis",
                "title": "Pack Audit Alpha",
                "items": [{"label": "Audit", "qty": 1, "unit_price": 50000}],
            },
        ).get_json()
        qid = q_res["id"]
        qtok = q_res["access_token"]
        self.assertTrue(len(qtok) >= 16)
        self.assertEqual(anon.get(f"/quote/{qid}").status_code, 403)
        self.assertEqual(beta.get(f"/quote/{qid}").status_code, 403)
        self.assertEqual(anon.get(f"/quote/{qid}?t={qtok}").status_code, 200)

        pay_res = app_mod.payments_hub.create_payment({
            "student_name": "Client Recu Alpha",
            "course_name": "Conseil Alpha",
            "total_fee": 25000,
            "amount_paid": 25000,
            "workspace_id": a_ws_id,
        })
        pid = pay_res["id"]
        ptok = pay_res["access_token"]
        self.assertEqual(anon.get(f"/receipt/{pid}").status_code, 403)
        self.assertEqual(beta.get(f"/receipt/{pid}").status_code, 403)
        self.assertEqual(anon.get(f"/receipt/{pid}?t={ptok}").status_code, 200)

        # 6. Per-workspace closing settings & webhooks isolation
        alpha.post(
            "/api/closing/settings",
            headers=csrf_a,
            json={"business_name": "Alpha Biz Custom", "booking_url": "https://alpha.tg/rdv", "payment_url": "https://alpha.tg/pay"},
        )
        owner_close = owner.get("/api/closing/settings").get_json()
        alpha_close = alpha.get("/api/closing/settings").get_json()
        self.assertEqual(alpha_close["business_name"], "Alpha Biz Custom")
        self.assertNotEqual(owner_close["business_name"], "Alpha Biz Custom")

        wh_owner = owner.get("/api/webhooks/info").get_json()["token"]
        wh_alpha = alpha.get("/api/webhooks/info").get_json()["token"]
        self.assertNotEqual(wh_owner, wh_alpha)

        wh_em = "webhook.alpha.only@example.com"
        r_wh = anon.post(
            "/api/webhooks/contacts",
            headers={"X-API-Key": wh_alpha},
            json={"email": wh_em, "full_name": "Lead Webhook Alpha"},
        )
        self.assertEqual(r_wh.status_code, 201)
        with app_mod.db.get_conn() as conn:
            wrow = conn.execute("SELECT workspace_id FROM contacts WHERE email = ?", (wh_em,)).fetchall()
            self.assertEqual(len(wrow), 1)
            self.assertEqual(wrow[0]["workspace_id"], a_ws_id)

        # Restore auth_enabled=0 for clean default
        app_mod._set_setting("auth_enabled", "0")

    def test_69_pack_etancheite_absolue_sequences_apps_script_idor_logs_ai_flyers(self):
        from unittest.mock import patch, MagicMock
        import io
        import app as app_mod

        owner = app_mod.app.test_client()
        alpha = app_mod.app.test_client()
        beta = app_mod.app.test_client()

        def _csrf_for(cli):
            html = cli.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m)
            return {"X-CSRF-Token": m.group(1)}

        app_mod._RATE_BUCKETS.clear()
        app_mod._set_setting("auth_enabled", "0")
        csrf_o = _csrf_for(owner)

        # Configure Owner (WS#1) Google Apps Script, AI key, and Google Maps key
        app_mod.campaigns.save_http_mail_config(
            {
                "enabled": True,
                "provider": "gas_webhook",
                "from_email": "owner.gas@gmail.com",
                "from_name": "MSF GROUP OWNER",
                "webhook_url": "https://script.google.com/macros/s/OWNER_ONLY/exec",
                "api_key": "OWNER_SECRET_GAS",
            },
            workspace_id=1,
        )
        app_mod.ai_assistant.save_ai_config("gemini", "AIzaOWNER_SECRET_KEY", "Contexte MSF secret", workspace_id=1)
        app_mod.local_radar.save_gmaps_key("GMAPS_OWNER_SECRET_KEY", workspace_id=1)

        k_alpha = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Alpha T69", "plan": "pro", "days": 30, "price_fcfa": 30000},
        ).get_json()["license_key"]
        k_beta = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Beta T69", "plan": "pro", "days": 30, "price_fcfa": 30000},
        ).get_json()["license_key"]

        # Create owner contact, task, segment, flyer
        app_mod.db.upsert_contacts(
            [{"email": "owner.secret@msf.tg", "full_name": "Secret Owner Prospect"}],
            source_type="manual", source_name="t69", extra_tag="MSF-SECRET", workspace_id=1,
        )
        with app_mod.db.get_conn() as conn:
            owner_cid = conn.execute(
                "SELECT id FROM contacts WHERE email = 'owner.secret@msf.tg' AND workspace_id = 1"
            ).fetchone()["id"]
        owner.post(
            "/api/crm/tasks",
            headers=csrf_o,
            json={"contact_id": owner_cid, "title": "OWNER-ONLY-TASK", "due_date": "2026-12-31"},
        )
        owner.post(
            "/api/crm/segments",
            headers=csrf_o,
            json={"name": "OWNER-ONLY-SEGMENT", "filters": {"tag": "MSF-SECRET"}},
        )
        owner_task_id = owner.get("/api/crm/tasks").get_json()["items"][0]["id"]
        owner_seg_id = owner.get("/api/crm/segments").get_json()["items"][0]["id"]

        # Sign up Alpha (NO email config) and Beta (OWN Google Apps Script config)
        r_a = alpha.post(
            "/api/signup",
            json={"license_key": k_alpha, "company_name": "Alpha Conseil T69", "full_name": "Alpha Boss", "username": "admin", "password": "AlphaPass123!"},
        )
        r_b = beta.post(
            "/api/signup",
            json={"license_key": k_beta, "company_name": "Beta Santé T69", "full_name": "Beta Boss", "username": "admin", "password": "BetaPass123!"},
        )
        self.assertEqual(r_a.status_code, 201)
        self.assertEqual(r_b.status_code, 201)
        a_ws_id = r_a.get_json()["workspace"]["id"]
        b_ws_id = r_b.get_json()["workspace"]["id"]
        csrf_a = _csrf_for(alpha)
        csrf_b = _csrf_for(beta)

        # Configure Beta's OWN Google Apps Script webhook
        app_mod.campaigns.save_http_mail_config(
            {
                "enabled": True,
                "provider": "gas_webhook",
                "from_email": "beta.sante@gmail.com",
                "from_name": "Beta Santé",
                "webhook_url": "https://script.google.com/macros/s/BETA_OWN/exec",
                "api_key": "BETA_SECRET_GAS",
                "daily_limit": 2,
            },
            workspace_id=b_ws_id,
        )

        # Seed contacts & active sequences for BOTH Alpha and Beta
        app_mod.db.upsert_contacts(
            [{"email": "lead.alpha@example.com", "full_name": "Lead Alpha"}],
            source_type="manual", source_name="t69", extra_tag="ALPHA-SEQ", workspace_id=a_ws_id,
        )
        app_mod.db.upsert_contacts(
            [{"email": "lead.beta@example.com", "full_name": "Lead Beta"}],
            source_type="manual", source_name="t69", extra_tag="BETA-SEQ", workspace_id=b_ws_id,
        )
        alpha.post(
            "/api/sequences",
            headers=csrf_a,
            json={"name": "Seq Alpha", "status": "active", "steps": [{"step_order": 1, "delay_days": 0, "subject": "Hello Alpha", "body": "Corps Alpha"}]},
        )
        a_seq_id = alpha.get("/api/sequences").get_json()["items"][0]["id"]
        alpha.post(f"/api/sequences/{a_seq_id}/enroll", headers=csrf_a, json={"tag": "ALPHA-SEQ"})

        beta.post(
            "/api/sequences",
            headers=csrf_b,
            json={"name": "Seq Beta", "status": "active", "steps": [{"step_order": 1, "delay_days": 0, "subject": "Hello Beta", "body": "Corps Beta"}]},
        )
        b_seq_id = beta.get("/api/sequences").get_json()["items"][0]["id"]
        beta.post(f"/api/sequences/{b_seq_id}/enroll", headers=csrf_b, json={"tag": "BETA-SEQ"})

        # 1. Run sequence scheduler with mocked requests.post & RAILWAY_PUBLIC_DOMAIN
        calls = []

        def _fake_post(url, json=None, timeout=25):
            calls.append((url, json or {}))
            m = MagicMock()
            m.ok = True
            m.status_code = 200
            m.json.return_value = {"ok": True}
            return m

        with patch.dict(os.environ, {"RAILWAY_PUBLIC_DOMAIN": "crm-live.up.railway.app"}), \
             patch("campaigns.requests.post", side_effect=_fake_post):
            res = app_mod.campaigns.process_due_sequences(max_batch=10, apply_delay=False, base_url="")

        # ONLY Beta must have sent — Alpha MUST NOT use Owner's Google Apps Script!
        self.assertEqual(res["sent"], 1)
        self.assertEqual(res["deferred"], 1)
        self.assertEqual(len(calls), 1)
        sent_url, sent_payload = calls[0]
        self.assertEqual(sent_url, "https://script.google.com/macros/s/BETA_OWN/exec")
        self.assertEqual(sent_payload.get("from_name"), "Beta Santé")
        self.assertNotIn("OWNER_ONLY", sent_url)
        self.assertIn("https://crm-live.up.railway.app/unsubscribe/", sent_payload.get("text", ""))
        self.assertNotIn("127.0.0.1:5050", sent_payload.get("text", ""))

        # 2. Email logs isolation: Beta sees ONLY its 1 log; Alpha sees 0 logs
        b_logs = beta.get("/api/emailing/logs").get_json()
        a_logs = alpha.get("/api/emailing/logs").get_json()
        self.assertEqual(b_logs["summary"]["sent"], 1)
        self.assertEqual(a_logs["summary"]["sent"], 0)
        self.assertEqual(len(a_logs["items"]), 0)

        # 3. Quota error defers sequence +24h instead of permanently stopping it
        app_mod.db.upsert_contacts(
            [{"email": "lead.beta2@example.com", "full_name": "Lead Beta 2"}],
            source_type="manual", source_name="t69", extra_tag="BETA-SEQ2", workspace_id=b_ws_id,
        )
        beta.post(f"/api/sequences/{b_seq_id}/enroll", headers=csrf_b, json={"tag": "BETA-SEQ2"})

        def _quota_post(url, json=None, timeout=25):
            m = MagicMock()
            m.ok = True
            m.status_code = 200
            m.json.return_value = {"ok": False, "error": "Service invoked too many times for one day: email."}
            return m

        with patch("campaigns.requests.post", side_effect=_quota_post):
            q_res = app_mod.campaigns.process_due_sequences(max_batch=10, apply_delay=False, workspace_id=b_ws_id)
        self.assertEqual(q_res["deferred"], 1)
        self.assertEqual(q_res["errors"], 0)
        with app_mod.db.get_conn() as conn:
            st_row = conn.execute(
                "SELECT state, last_error FROM sequence_enrollments WHERE sequence_id = ? ORDER BY id DESC LIMIT 1",
                (b_seq_id,),
            ).fetchone()
            self.assertEqual(st_row["state"], "active")
            self.assertIn("reporté 24h", st_row["last_error"])

        # 4. Tasks, segments & flyers isolation
        self.assertEqual(alpha.get("/api/crm/tasks").get_json()["items"], [])
        self.assertEqual(alpha.get("/api/crm/segments").get_json()["items"], [])
        self.assertEqual(alpha.get("/api/emailing/flyers").get_json()["items"], [])
        r_fl = beta.post(
            "/api/emailing/flyers/upload",
            headers=csrf_b,
            data={"file": (io.BytesIO(b"\x89PNG\r\n\x1a\nfake"), "beta_flyer.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_fl.status_code, 201)
        self.assertIn(f"/uploads/flyers/{b_ws_id}/", r_fl.get_json()["url"])
        self.assertEqual(alpha.get("/api/emailing/flyers").get_json()["items"], [])

        # 5. AI & Google Maps keys isolation (zero MSF text in Alpha builtin reply)
        a_ai = alpha.get("/api/ai/config").get_json()
        self.assertFalse(a_ai["has_key"])
        self.assertNotIn("MSF", a_ai["business_context"])
        self.assertFalse(alpha.get("/api/radar/config").get_json()["has_gmaps_key"])
        a_reply = alpha.post(
            "/api/ai/suggest-wa",
            headers=csrf_a,
            json={"contact_name": "Kofi", "goal": "repondre"},
        ).get_json()["reply"]
        self.assertIn("Alpha Conseil T69", a_reply)
        self.assertNotIn("MSF", a_reply)

        # 6. Anti-IDOR checks: Alpha CANNOT read/modify/delete Owner's contact, task, segment, bulk
        self.assertEqual(alpha.get(f"/api/contacts/{owner_cid}/profile").status_code, 404)
        self.assertEqual(alpha.put(f"/api/contacts/{owner_cid}/deal", headers=csrf_a, json={"deal_value": 99999}).status_code, 404)
        self.assertEqual(alpha.delete(f"/api/contacts/{owner_cid}", headers=csrf_a).status_code, 404)
        self.assertEqual(alpha.post(f"/api/contacts/{owner_cid}/assign", headers=csrf_a, json={"assigned_to": "hack"}).status_code, 404)
        bulk_r = alpha.post("/api/contacts/bulk", headers=csrf_a, json={"action": "delete", "ids": [owner_cid]}).get_json()
        self.assertEqual(bulk_r["affected"], 0)
        self.assertEqual(alpha.post(f"/api/crm/tasks/{owner_task_id}/toggle", headers=csrf_a).status_code, 404)
        self.assertEqual(alpha.delete(f"/api/crm/tasks/{owner_task_id}", headers=csrf_a).status_code, 404)
        self.assertEqual(alpha.delete(f"/api/crm/segments/{owner_seg_id}", headers=csrf_a).status_code, 404)
        self.assertEqual(alpha.post(f"/api/sequences/{b_seq_id}/enroll", headers=csrf_a, json={"tag": "ALPHA-SEQ"}).status_code, 404)

        # Restore auth_enabled=0 & clean WS#1 http mail config
        app_mod.campaigns.save_http_mail_config({"enabled": False}, workspace_id=1)
        app_mod._set_setting("auth_enabled", "0")

    def test_70_pack_fermeture_definitive_uploads_quality_gdpr_backup_templates(self):
        import io
        import app as app_mod

        owner = app_mod.app.test_client()
        cli = app_mod.app.test_client()

        def _csrf_for(c):
            html = c.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m)
            return {"X-CSRF-Token": m.group(1)}

        app_mod._RATE_BUCKETS.clear()
        app_mod._set_setting("auth_enabled", "0")
        csrf_o = _csrf_for(owner)

        # Seed Owner (WS#1) unsubscribed contact + social config + appointment
        app_mod.db.upsert_contacts(
            [{"email": "owner.keep.t70@msf.tg", "full_name": "Owner Unsub", "phone": "+22890001122", "status": "unsubscribed"}],
            source_type="manual", source_name="t70", extra_tag="MSF", workspace_id=1,
        )
        with app_mod.db.get_conn() as conn:
            owner_cid = conn.execute(
                "SELECT id FROM contacts WHERE email = 'owner.keep.t70@msf.tg' AND workspace_id = 1"
            ).fetchone()["id"]
        app_mod.social_hub.save_channel_config("facebook", {"page_id": "OWNER_PAGE_1", "access_token": "OWNER_FB_TOKEN"}, workspace_id=1)

        k_cli = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Client T70", "plan": "pro", "days": 30, "price_fcfa": 30000},
        ).get_json()["license_key"]
        r_up = cli.post(
            "/api/signup",
            json={"license_key": k_cli, "company_name": "Optique Lumière T70", "full_name": "Patron T70", "username": "admin", "password": "ClientPass123!"},
        )
        self.assertEqual(r_up.status_code, 201)
        ws_id = r_up.get_json()["workspace"]["id"]
        ws_slug = r_up.get_json()["workspace"]["slug"]
        csrf_c = _csrf_for(cli)

        # 1. Client CSV upload inserts strictly into client's workspace (NOT WS#1)
        csv_bytes = b"email,full_name,phone\nupload.t70@optique.tg,Patient Upload,+22891112233\n"
        r_csv = cli.post(
            "/api/upload",
            headers=csrf_c,
            data={"files": (io.BytesIO(csv_bytes), "patients.csv"), "tag": "OPT-CSV"},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_csv.status_code, 200)
        with app_mod.db.get_conn() as conn:
            urow = conn.execute("SELECT workspace_id FROM contacts WHERE email = 'upload.t70@optique.tg'").fetchone()
            self.assertIsNotNone(urow)
            self.assertEqual(urow["workspace_id"], ws_id)

        # 2. Client manual payment creation writes strictly to client's workspace
        r_pay = cli.post(
            "/api/payments",
            headers=csrf_c,
            json={"student_name": "Patient T70", "course_name": "Lunettes", "total_fee": 20000, "amount_paid": 20000},
        )
        self.assertEqual(r_pay.status_code, 200)
        pid = r_pay.get_json()["id"]
        with app_mod.db.get_conn() as conn:
            self.assertEqual(conn.execute("SELECT workspace_id FROM student_payments WHERE id = ?", (pid,)).fetchone()["workspace_id"], ws_id)

        # 3. Client CANNOT download global backup (403)
        self.assertEqual(cli.get("/api/autonomy/backup/download/test.db.gz").status_code, 403)

        # 4. Quality health, duplicates & purge NEVER touch WS#1 contacts!
        qh = cli.get("/api/quality/health").get_json()
        self.assertEqual(qh["total"], 1)  # Only upload.t70@optique.tg
        pr = cli.post("/api/quality/purge", headers=csrf_c, json={"mode": "unsubscribed"}).get_json()
        self.assertEqual(pr["deleted"], 0)
        with app_mod.db.get_conn() as conn:
            self.assertIsNotNone(conn.execute("SELECT 1 FROM contacts WHERE id = ?", (owner_cid,)).fetchone())

        # 5. GDPR export/forget on WS#1 email returns 404 and preserves WS#1 contact
        self.assertEqual(cli.get("/api/gdpr/export?email=owner.keep.t70@msf.tg").status_code, 404)
        self.assertEqual(cli.post("/api/gdpr/forget", headers=csrf_c, json={"email": "owner.keep.t70@msf.tg"}).status_code, 404)
        with app_mod.db.get_conn() as conn:
            self.assertIsNotNone(conn.execute("SELECT 1 FROM contacts WHERE id = ?", (owner_cid,)).fetchone())

        # 6. Pipeline move, portal link, call log, hot signals, social config, auto-welcome isolation
        self.assertEqual(cli.post("/api/crm/pipeline/move", headers=csrf_c, json={"contact_id": owner_cid, "status": "client"}).status_code, 404)
        self.assertEqual(cli.get(f"/api/contacts/{owner_cid}/portal-link").status_code, 404)
        self.assertEqual(cli.post("/api/call/log", headers=csrf_c, json={"contact_id": owner_cid}).status_code, 404)
        self.assertEqual(cli.get("/api/appointments").get_json()["items"], [])
        hs = cli.get("/api/conversion/hot-signals").get_json()
        self.assertNotIn("owner.keep.t70@msf.tg", " ".join(x.get("email", "") for x in hs["whatsapp_ready"]))
        fb_c = cli.get("/api/social/config").get_json()["facebook"]
        self.assertNotEqual(fb_c.get("page_id"), "OWNER_PAGE_1")
        self.assertFalse(fb_c.get("has_token"))
        self.assertIn(f"?ws={ws_id}", fb_c.get("webhook_url", ""))
        aw_c = cli.get("/api/wa/auto-welcome").get_json()["template"]
        self.assertNotIn("MSF", aw_c)

        # 7. Public templates for client workspace have ZERO hardcoded owner info
        anon = app_mod.app.test_client()
        for pub_path in (f"/payer?ws={ws_slug}", f"/catalogue?ws={ws_slug}", f"/test-niveau?ws={ws_slug}", f"/audit-entreprise?ws={ws_slug}"):
            html = anon.get(pub_path).get_data(as_text=True)
            for forbidden in ("YAO OSSENTINI", "71636346", "78261096", "Avédji Limousine"):
                self.assertNotIn(forbidden, html, f"Found {forbidden!r} in {pub_path}")

        # Restore auth_enabled=0 for clean default
        app_mod._set_setting("auth_enabled", "0")

    def test_71_zero_wa_email_cross_workspace_bleed(self):
        from unittest.mock import patch
        import app as app_mod

        owner = app_mod.app.test_client()
        cli = app_mod.app.test_client()

        def _csrf_for(c):
            html = c.get("/").get_data(as_text=True)
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            self.assertIsNotNone(m)
            return {"X-CSRF-Token": m.group(1)}

        app_mod._RATE_BUCKETS.clear()
        app_mod._set_setting("auth_enabled", "0")
        csrf_o = _csrf_for(owner)

        k_cli = owner.post(
            "/api/admin/license/generate",
            headers=csrf_o,
            json={"client_name": "Client T71", "plan": "pro", "days": 30, "price_fcfa": 30000},
        ).get_json()["license_key"]
        r_up = cli.post(
            "/api/signup",
            json={"license_key": k_cli, "company_name": "Agence Horizon T71", "full_name": "Patron T71", "username": "admin", "password": "ClientPass123!"},
        )
        self.assertEqual(r_up.status_code, 201)
        ws_id = r_up.get_json()["workspace"]["id"]
        ws_slug = r_up.get_json()["workspace"]["slug"]
        csrf_c = _csrf_for(cli)

        # 1. Track workspace_id passed to WA & email helpers from client routes
        wa_calls = []
        em_calls = []

        def _fake_alive(workspace_id=1):
            wa_calls.append(("alive", workspace_id))
            return True

        def _fake_get(path, timeout=2.0, workspace_id=1):
            wa_calls.append(("get", workspace_id, path))
            return {"state": "connected"}

        def _fake_post(path, payload=None, timeout=12.0, workspace_id=1):
            wa_calls.append(("post", workspace_id, path))
            return {"ok": True}

        def _fake_email(**kwargs):
            em_calls.append(kwargs.get("workspace_id"))
            return {"ok": True}

        q_res = cli.post(
            "/api/quotes",
            headers=csrf_c,
            json={"client_name": "Prospect Q71", "client_phone": "+22890112233", "title": "Offre Horizon", "items": [{"label": "Pack", "qty": 1, "unit_price": 10000}]},
        ).get_json()
        p_res = cli.post(
            "/api/payments",
            headers=csrf_c,
            json={"student_name": "Client P71", "student_phone": "+22890112244", "course_name": "Pack", "total_fee": 10000, "amount_paid": 10000},
        ).get_json()
        item_res = cli.post(
            "/api/catalog/items",
            headers=csrf_c,
            json={"title": "Guide Horizon", "category": "livre", "item_format": "ebook", "price": 5000},
        ).get_json()
        item_id_71 = item_res.get("id") or (item_res.get("item") or {}).get("id")
        ord_res = cli.post(
            f"/api/catalog/order?ws={ws_slug}",
            json={"item_id": item_id_71, "customer_name": "Acheteur O71", "customer_phone": "+22890112255", "customer_email": "o71@horizon.tg"},
        ).get_json()
        ord_id_71 = ord_res.get("order_id") or ord_res.get("id") or (ord_res.get("order") or {}).get("id")

        with patch("wa_client.is_bridge_alive", side_effect=_fake_alive), \
             patch("wa_client.bridge_get", side_effect=_fake_get), \
             patch("wa_client.bridge_post", side_effect=_fake_post), \
             patch("campaigns.send_direct_email", side_effect=_fake_email):
            cli.get("/api/admin/integrations-health")
            cli.post(f"/api/quotes/{q_res['id']}/send-wa", headers=csrf_c)
            cli.post(f"/api/payments/{p_res['id']}/send-whatsapp", headers=csrf_c)
            cli.post(f"/api/catalog/orders/{ord_id_71}/confirm-payment", headers=csrf_c)

        # EVERY WA and email call triggered by client MUST use client's ws_id (NEVER 1)
        self.assertTrue(len(wa_calls) >= 4, f"Too few WA calls: {wa_calls}")
        for call in wa_calls:
            self.assertEqual(call[1], ws_id, f"Cross-workspace WA leak: {call}")
        self.assertTrue(len(em_calls) >= 1, f"Missing email call: {em_calls}")
        for wid in em_calls:
            self.assertEqual(wid, ws_id, f"Cross-workspace email leak: {wid}")

        # 2. Prospecting import writes strictly to client workspace
        r_pi = cli.post(
            "/api/prospecting/import",
            headers=csrf_c,
            json={"prospects": [{"email": "crawl.t71@horizon.tg", "full_name": "Crawled T71"}], "tag": "WEB-71"},
        )
        self.assertEqual(r_pi.status_code, 201)
        with app_mod.db.get_conn() as conn:
            self.assertEqual(
                conn.execute("SELECT workspace_id FROM contacts WHERE email = 'crawl.t71@horizon.tg'").fetchone()["workspace_id"],
                ws_id,
            )

        # 3. Public pages /avis, /cba/rejoindre, /c/<slug>/payer, /c/<slug>/catalogue render client brand with zero owner leaks
        anon = app_mod.app.test_client()
        for pub in (f"/avis?ws={ws_slug}", f"/cba/rejoindre?ws={ws_slug}", f"/c/{ws_slug}/payer", f"/c/{ws_slug}/catalogue"):
            r_pub = anon.get(pub, follow_redirects=True)
            self.assertEqual(r_pub.status_code, 200, pub)
            html = r_pub.get_data(as_text=True)
            self.assertIn("Agence Horizon T71", html, pub)
            self.assertNotIn("MSF GROUP", html, pub)
            self.assertNotIn("cba-ambassadors.jpg", html, pub)
            self.assertNotIn("qr-mixx-by-yas.jpg", html, pub)
            self.assertNotIn("qr-flooz.jpg", html, pub)
            self.assertNotIn("66b2ea38-5d83-4e84-b3d7-e7470b5407dc", html, pub)
            self.assertNotIn("22878261096", html, pub)
            self.assertNotIn("YAO OSSENTINI", html, pub)

        # 4. Public payment declaration on client workspace never routes to owner WhatsApp or brand
        r_decl = anon.post(
            f"/api/public/payment-declare?ws={ws_slug}",
            json={"payer_name": "Client Decl", "payer_phone": "+22890998877", "amount": 5000, "operator": "Flooz"},
        )
        self.assertEqual(r_decl.status_code, 201)
        wa_confirm = r_decl.get_json().get("wa_confirm_url") or ""
        self.assertNotIn("22878261096", wa_confirm)
        self.assertNotIn("MSF%20GROUP", wa_confirm)
        self.assertNotIn("MSF+GROUP", wa_confirm)

        # 5. Client SMTP test without configured email returns 400 (never falls back to owner Gmail)
        r_smtp_test = cli.post("/api/smtp/test", headers=csrf_c, json={})
        self.assertEqual(r_smtp_test.status_code, 400)
        self.assertNotIn("micro.optima", r_smtp_test.get_data(as_text=True))

        # Restore auth_enabled=0 for clean default
        app_mod._set_setting("auth_enabled", "0")

    def test_72_whatsapp_phone_pairing_code(self):
        from unittest.mock import patch

        csrf = {"X-CSRF-Token": self._get_csrf()}

        # 1. Verify wa-bridge/server.js exposes /pairing-code and requestPairingCode
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        srv_js = open(os.path.join(root_dir, "wa-bridge", "server.js"), encoding="utf-8").read()
        for tok in ('app.post("/pairing-code"', "requestPairingCode", "formatPairingCode", "restartRequired"):
            self.assertIn(tok, srv_js)

        # 2. Reject empty or too-short phone numbers
        r_empty = self.client.post("/api/wa/pairing-code", headers=csrf, json={"phone": ""})
        self.assertEqual(r_empty.status_code, 400)
        r_short = self.client.post("/api/wa/pairing-code", headers=csrf, json={"phone": "12345"})
        self.assertEqual(r_short.status_code, 400)

        # 3. Non-admin cannot pass reset=True when auth_enabled='1'
        with db.get_conn() as conn:
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '1')")
        try:
            with self.client.session_transaction() as sess:
                sess["user_id"] = 999
                sess["username"] = "rep_comm"
                sess["role"] = "commercial"
            r_deny = self.client.post("/api/wa/pairing-code", headers=csrf, json={"phone": "+22890123456", "reset": True})
            self.assertEqual(r_deny.status_code, 403)
        finally:
            with db.get_conn() as conn:
                conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('auth_enabled', '0')")

        # 4. Local 8-digit phone is normalized (+22890123456) and pairing code is returned
        with patch(
            "wa_client.bridge_post",
            return_value={"ok": True, "code": "ABCD-1234", "phone": "+22890123456", "state": "pairing"},
        ) as mock_post:
            r_ok = self.client.post("/api/wa/pairing-code", headers=csrf, json={"phone": "90123456"})
        self.assertEqual(r_ok.status_code, 200)
        rj = r_ok.get_json()
        self.assertTrue(rj["ok"])
        self.assertEqual(rj["code"], "ABCD-1234")
        self.assertEqual(rj["phone"], "+22890123456")
        self.assertEqual(mock_post.call_args[0][0], "/pairing-code")
        self.assertEqual(mock_post.call_args[0][1]["phone"], "+22890123456")

        # 5. UI markers exist on /
        idx_html = self.client.get("/").get_data(as_text=True)
        for tok in ("waPairPhoneBtn", "waPairPhoneInput", "waRequestPairCodeBtn", "waPairCodeDisplay", "waSharePairCodeBtn"):
            self.assertIn(tok, idx_html)

    def test_73_whatsapp_group_tags_unicode_and_channel_visibility(self):
        from urllib.parse import quote

        csrf = {"X-CSRF-Token": self._get_csrf()}
        tag_name = "Groupe: ÉTUDIANTS LOMÉ 100%"
        r_imp = self.client.post(
            "/api/wa/groups/import",
            headers=csrf,
            json={
                "subject": "ÉTUDIANTS LOMÉ 100%",
                "tag": tag_name,
                "participants": [
                    {"jid": "22890119988@s.whatsapp.net", "phone": "+22890119988", "name": "Koffi Étudiant"},
                    {"jid": "22890229988@s.whatsapp.net", "phone": "+22890229988", "name": "Ama Lomé"},
                ],
            },
        )
        self.assertEqual(r_imp.status_code, 200)
        self.assertEqual(r_imp.get_json()["inserted"], 2)

        # channel=email hides @whatsapp.local contacts (why frontend auto-switches to channel=all)
        r_em = self.client.get(f"/api/contacts?channel=email&tag={quote(tag_name)}")
        self.assertEqual(r_em.status_code, 200)
        self.assertEqual(r_em.get_json()["total"], 0)

        # channel=all and channel=whatsapp both match exact AND lowercase accented Unicode tag + '%'
        for ch in ("all", "whatsapp"):
            for query_tag in (tag_name, tag_name.lower()):
                r_q = self.client.get(f"/api/contacts?channel={ch}&tag={quote(query_tag)}")
                self.assertEqual(r_q.status_code, 200)
                self.assertEqual(r_q.get_json()["total"], 2, f"Failed for channel={ch} tag={query_tag}")


if __name__ == "__main__":
    unittest.main()
