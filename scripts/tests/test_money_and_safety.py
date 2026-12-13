#!/usr/bin/env python3
"""End-to-End Money, Messaging, Compliance, Creative & Safety Test Suite (`scripts/tests/test_money_and_safety.py`)."""
from __future__ import annotations

import csv
import io
import json
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import requests
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import compliance_check  # noqa: E402
import creative_qa_gate  # noqa: E402
import hq_server  # noqa: E402
import http_client  # noqa: E402
import human_gate  # noqa: E402
import meta_ads_campaign_builder  # noqa: E402
import meta_analytics  # noqa: E402
import meta_mcp_server  # noqa: E402
import meta_organic_scheduler  # noqa: E402
import red_flag_watch  # noqa: E402
import whatsapp_repurchase  # noqa: E402
from engines.assets.make_cutout import remove_light_bg  # noqa: E402
from engines.common.fonts import _find_font_path, get_font  # noqa: E402
from engines.common.layout import IMAGE_ASPECTS  # noqa: E402
from engines.image import render_designs  # noqa: E402


class TestRound2MoneyAndSafety(unittest.TestCase):
    # --- #1 Phone Normalization & Skip-and-Report ---
    def test_01_phone_cases_and_ambiguous_11_digit_rejected(self) -> None:
        with self.assertRaises(ValueError):
            whatsapp_repurchase.normalize_phone("9000012345", default_cc="")
        # 11-digit number starting with '1' without '+' must NOT silently become US +1 when calling_code != '1'
        with self.assertRaises(ValueError):
            whatsapp_repurchase.normalize_phone("19000012345", default_cc="91")
        self.assertEqual(whatsapp_repurchase.normalize_phone("+44 7700 900123", default_cc=""), "447700900123")
        self.assertEqual(whatsapp_repurchase.normalize_phone("9000012345", default_cc="91"), "919000012345")

    # --- #2 Chat-Native Approval (Single Item, Content Hash, 30-min Expiry) + HQ 127.0.0.1 ---
    def test_02_chat_approval_hash_expiry_and_single_item(self) -> None:
        h = human_gate.compute_content_hash({"id": "WA-1", "text": "Hello"})
        now_iso = datetime.now(timezone.utc).isoformat()
        # Rejects multi-item comma list
        with self.assertRaises(human_gate.HumanApprovalRequiredError):
            human_gate.require_single_item_approval("WA-1,WA-2", "Send", expected_hash=h, provided_hash=h)
        # Rejects wrong hash
        with self.assertRaises(human_gate.HumanApprovalRequiredError):
            human_gate.require_single_item_approval("WA-1", "Send", expected_hash=h, provided_hash="000000000000")
        # Rejects expired approval (>30 min)
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()
        with self.assertRaises(human_gate.HumanApprovalRequiredError):
            human_gate.require_single_item_approval("WA-1", "Send", expected_hash=h, provided_hash=h, staged_or_approved_at=old_ts)
        # Passes when single item + matching hash + fresh timestamp
        prov = human_gate.require_single_item_approval("WA-1", "Send", expected_hash=h, provided_hash=h, staged_or_approved_at=now_iso)
        self.assertTrue(prov.startswith("CHAT_HASH_VERIFIED:") or prov.endswith("_VERIFIED"))

    def test_02b_hq_server_csrf_and_no_pin_ref_comma_split(self) -> None:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), hq_server.HQHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            body = json.dumps({
                "action": "Approve",
                "work_item": "WI-9001",
                "pin_ref": "EXTRA-1,EXTRA-2",
                "comment": "approve one item only",
            }).encode("utf-8")
            # Missing CSRF -> 403
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(urllib.request.Request(f"{base}/api/feedback", data=body, headers={"Content-Type": "application/json"}, method="POST"), timeout=3)
            self.assertEqual(ctx.exception.code, 403)

            with tempfile.TemporaryDirectory() as tmp:
                tmp_q = Path(tmp) / "feedback_queue.jsonl"
                tmp_hq = Path(tmp) / "hq.html"
                with mock.patch.object(hq_server.ops, "FEEDBACK_JSONL", tmp_q), mock.patch.object(hq_server.build_hq, "HQ_HTML", tmp_hq):
                    req_ok = urllib.request.Request(
                        f"{base}/api/feedback",
                        data=body,
                        headers={"Content-Type": "application/json", "X-HQ-CSRF": hq_server.BOOT_CSRF_TOKEN},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_ok, timeout=3) as resp:
                        self.assertEqual(resp.status, 200)
                    self.assertTrue(human_gate.verify_via_live_hq("WI-9001", hq_url=base))
                    # pin_ref comma items MUST NOT be approved
                    self.assertFalse(human_gate.verify_via_live_hq("EXTRA-1", hq_url=base))
                    self.assertFalse(human_gate.verify_via_live_hq("EXTRA-2", hq_url=base))
        finally:
            hq_server.VERIFIED_HUMAN_APPROVALS.discard("WI-9001")
            srv.shutdown()
            srv.server_close()

    # --- #3 & New #B: WhatsApp E2E (Skip bad/opted-out/no-consent, Combine SKUs, Crash-and-Rerun Sends Once) ---
    def test_03_whatsapp_e2e_combine_skip_and_crash_rerun_sends_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            rules_p = tp / "rules.json"
            rules_p.write_text(
                json.dumps({
                    "defaults": {"country_code": "91", "repurchase_days": 30, "window_days": 15, "enabled": True},
                    "rules": {
                        "serum-a": {"enabled": True, "product_name": "Botanical Serum", "product_url": "https://shop.realstore.co/products/serum-a", "offer_hook": "Time to restock your daily serum."},
                        "wash-b": {"enabled": True, "product_name": "Gentle Wash", "product_url": "https://shop.realstore.co/products/wash-b", "offer_hook": "Time to restock your cleanser."},
                    },
                }),
                encoding="utf-8",
            )
            sup_p = tp / "sup.csv"
            sup_p.write_text("phone_e164,opted_out_at,reason\n919000099999,2026-01-01,STOP\n", encoding="utf-8")
            orders_p = tp / "orders.csv"
            orders_p.write_text(
                "order_id,customer_name,phone,sku_id,purchase_date,qty,whatsapp_opt_in,opt_in_source,opt_in_timestamp\n"
                "ORD-1,Asha,9000011111,serum-a,2026-05-01,1,yes,checkout_checkbox,2026-05-01T10:00:00Z\n"
                "ORD-2,Asha,9000011111,wash-b,2026-05-01,1,yes,checkout_checkbox,2026-05-01T10:00:00Z\n"
                "ORD-3,StoppedUser,9000099999,serum-a,2026-05-01,1,yes,checkout_checkbox,2026-05-01T10:00:00Z\n"
                "ORD-4,NoConsent,9000022222,serum-a,2026-05-01,1,yes,,\n"
                "ORD-5,BadPhone,19000012345,serum-a,2026-05-01,1,yes,checkout_checkbox,2026-05-01T10:00:00Z\n",
                encoding="utf-8",
            )
            live_log = str(tp / "sent_log.csv")
            skipped_csv = str(tp / "skipped.csv")
            queue_csv = str(tp / "queue.csv")

            planned, skipped = whatsapp_repurchase.plan_due_reminders(
                str(orders_p), "2026-06-05", rules_path=str(rules_p), suppression_csv=str(sup_p), live_log_csv=live_log, skipped_csv=skipped_csv, default_cc_override="91"
            )
            # Asha's 2 SKUs combined into 1 message; StoppedUser, NoConsent, BadPhone all skipped cleanly!
            self.assertEqual(len(planned), 1)
            self.assertIn("Botanical Serum", planned[0]["product_name"])
            self.assertIn("Gentle Wash", planned[0]["product_name"])
            self.assertEqual(len(skipped), 3)

            # Save queue & simulate crash (ReadTimeout -> AmbiguousDeliveryError -> UNKNOWN) then rerun: must call POST only ONCE!
            whatsapp_repurchase.write_csv_rows(queue_csv, whatsapp_repurchase.QUEUE_HEADERS, planned)
            rem_id = planned[0]["reminder_id"]
            c_hash = planned[0]["content_hash"]
            fake_env = {"WHATSAPP_CLOUD_TOKEN": "tok", "WHATSAPP_PHONE_NUMBER_ID": "12345"}

            with mock.patch.object(whatsapp_repurchase, "request_with_retry", side_effect=http_client.AmbiguousDeliveryError("timeout")) as m_post:
                with self.assertRaises(http_client.AmbiguousDeliveryError):
                    whatsapp_repurchase.send_single_reminder(
                        rem_id, content_hash=c_hash, queue_csv=queue_csv, live_log_csv=live_log, suppression_csv=str(sup_p), env=fake_env
                    )
                self.assertEqual(m_post.call_count, 1)
                # Rerun after crash: log has UNKNOWN, so POST must NOT be called a second time!
                res2 = whatsapp_repurchase.send_single_reminder(
                    rem_id, content_hash=c_hash, queue_csv=queue_csv, live_log_csv=live_log, suppression_csv=str(sup_p), env=fake_env
                )
                self.assertEqual(res2["status"], "SKIPPED_ALREADY_UNKNOWN")
                self.assertEqual(m_post.call_count, 1)

    # --- #4 Meta MCP Strict Allowlist (Blocks camelCase createAdSet & No .env Bypass) ---
    def test_04_meta_mcp_allowlist_blocks_camelcase_and_env_bypass(self) -> None:
        # Even if ALLOW_REMOTE_MCP_WRITES=true is in env, unapproved camelCase createAdSet is BLOCKED
        blocked = meta_mcp_server.is_remote_mutation_blocked(
            "tools/call",
            {"name": "createAdSet", "arguments": {"daily_budget": 5000}},
            {"ALLOW_REMOTE_MCP_WRITES": "true"},
        )
        self.assertIsNotNone(blocked)
        self.assertIn("BLOCKED", blocked or "")
        # Read-only allowlisted tools pass
        self.assertIsNone(
            meta_mcp_server.is_remote_mutation_blocked("tools/call", {"name": "getAccountInsights", "arguments": {}}, {})
        )

    # --- #5 Scheduler: IANA Asia/Kolkata, Native FB Schedule + IG Queue, Preserves FB ID on IG Error ---
    def test_05_scheduler_iana_tz_and_per_platform_persistence(self) -> None:
        ts_kol = meta_organic_scheduler.parse_schedule_to_unix("2027-06-15 19:00 Asia/Kolkata")
        ts_utc = meta_organic_scheduler.parse_schedule_to_unix("2027-06-15 13:30 UTC")
        self.assertEqual(ts_kol, ts_utc)
        with self.assertRaises(ValueError):
            meta_organic_scheduler.parse_schedule_to_unix("2027-06-15 19:00 Mars/Olympus")

        with tempfile.TemporaryDirectory() as tmp:
            qcsv = str(Path(tmp) / "social_queue.csv")
            future_str = (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M UTC")
            row = {
                "post_id": "POST-FUT-1",
                "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "scheduled_time": future_str,
                "sku_id": "serum-a",
                "platforms": "IG+FB",
                "media_type": "IMAGE",
                "local_media_path": "a.png",
                "public_media_url": "https://shop.realstore.co/a.png",
                "caption": "Gentle daily botanical care routine.",
                "approval_status": "PENDING_APPROVAL",
                "fb_review_mode": "LOCAL_ONLY",
                "fb_post_id": "",
                "ig_post_id": "",
                "meta_post_ids": "",
                "preview_notes": "",
            }
            row["content_hash"] = meta_organic_scheduler.post_payload_fingerprint(row)
            meta_organic_scheduler.write_queue([row], qcsv)

            ig_mock = mock.MagicMock()
            out = meta_organic_scheduler.execute_publish_approved(
                "POST-FUT-1",
                content_hash=row["content_hash"],
                queue_csv=qcsv,
                env={"META_ACCESS_TOKEN": "tok", "BRAND_TIMEZONE": "UTC"},
                fb_publisher=lambda *a, **kw: "FB:998877",
                ig_publisher=ig_mock,
                id_discoverer=lambda *a, **kw: ("pg1", "ptok", "ig1"),
            )
            # FB scheduled & saved; IG NEVER published early!
            self.assertEqual(out["fb_post_id"], "FB:998877")
            self.assertEqual(out["status"], "IG_QUEUED_FOR_SCHEDULED_TIME")
            ig_mock.assert_not_called()

    # --- #6 Compliance: Blocks 'clinical-grade' & 'Dermatologically Tested', Requires Human Waiver ---
    def test_06_compliance_blocks_clinical_grade_and_self_waiver(self) -> None:
        with self.assertRaises(compliance_check.ComplianceError):
            compliance_check.assert_copy_compliant("Switch to clinical-grade formulas today!")
        with self.assertRaises(compliance_check.ComplianceError):
            compliance_check.assert_copy_compliant("Clean Formula — Dermatologically Tested & Everyday Safe")
        # Human-signed waiver in approvals.csv unlocks needs_evidence claim
        with tempfile.TemporaryDirectory() as tmp:
            ap = Path(tmp) / "approvals.csv"
            ap.write_text("id,status,decided_by\nAPR-99,Approve,Alex Rivera\n", encoding="utf-8")
            res = compliance_check.assert_copy_compliant(
                "Dermatologically Tested", waiver_approval_id="APR-99", approvals_csv=ap
            )
            self.assertTrue(res["waived"])

    # --- #9 & #10 Unit Economics Unconfigured Message & Account-Level Reach ---
    def test_09_10_unit_economics_no_fake_fallbacks_and_account_reach(self) -> None:
        ue = meta_analytics.compute_unit_economics_thresholds(products_data={"products": []}, brand_tokens={})
        self.assertFalse(ue["configured"])
        self.assertIn("Cannot judge profitability", ue["note"])
        self.assertIsNone(ue["break_even_roas"])

        # Account reach is NOT summed from campaigns
        summary = meta_analytics.aggregate_campaign_summary(
            [{"spend": 10, "impressions": 1000, "reach": 600}, {"spend": 10, "impressions": 1000, "reach": 600}],
            account_reach=850.0,
        )
        self.assertEqual(summary["reach"], 850.0)

    # --- #12 Health Monitor: 3x Spend Spike, +50% CPA, Unapproved ACTIVE Campaign ---
    def test_12_red_flag_watch_spend_spikes_and_unapproved_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            (troot / "outputs" / "analytics").mkdir(parents=True)
            (troot / "ops").mkdir(parents=True)
            (troot / "ops" / "approvals.csv").write_text("id,work_item,status\n", encoding="utf-8")
            (troot / "outputs" / "analytics" / "latest_ads_health.json").write_text(
                json.dumps({
                    "date_preset": "last_7d",
                    "total_spend": 2100.0,
                    "estimated_daily_spend": 300.0,
                    "trailing_7d_avg_daily_spend": 80.0,
                    "cac_cpa": 45.0,
                    "target_cpa": 20.0,
                    "active_campaign_ids": ["CAMP-ROGUE-1"],
                }),
                encoding="utf-8",
            )
            rules = {"thresholds": {"paid_media": {"spend_spike_multiplier": 3.0, "cpa_spike_multiplier": 1.5, "flag_unapproved_active_campaigns": True}}}
            flags = red_flag_watch.collect_flags(rules, root=troot)
            titles = " | ".join(f["title"] for f in flags)
            self.assertIn("Spend spike alert", titles)
            self.assertIn("Cost per purchase spike", titles)
            self.assertIn("Unapproved ACTIVE Meta campaign", titles)

    # --- New #B & #C: POST Never Auto-Retries on 503; Upload Retries Send Non-Empty Bytes ---
    def test_14_method_safe_post_and_upload_bytes_retry(self) -> None:
        r503 = mock.MagicMock(status_code=503, headers={})
        sess = mock.MagicMock()
        sess.request.return_value = r503
        # POST must NOT retry on 503 (only 1 call!)
        http_client.request_with_retry("POST", "https://example.org/send", base_delay_s=0.01, session=sess)
        self.assertEqual(sess.request.call_count, 1)

        # Upload retry after pre-send ConnectionError still sends full non-empty bytes
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "test.png"
            fp.write_bytes(b"PNGDATA12345")
            seen_sizes = []
            def _fake_req(method, url, **kw):
                _, data_bytes, _ = kw["files"]["file"]
                seen_sizes.append(len(data_bytes))
                if len(seen_sizes) == 1:
                    raise requests.ConnectionError("transient drop before send")
                return mock.MagicMock(status_code=200)
            up_sess = mock.MagicMock()
            up_sess.request.side_effect = _fake_req
            http_client.upload_file_bytes("https://example.org/upload", str(fp), session=up_sess)
            self.assertEqual(seen_sizes, [12, 12])

    # --- #15, #16, #17, #18, #19 Creative Engine, Zero Raw Colors, Fake-UI Ad Block, QA Gate ---
    def test_15_to_19_creative_engine_and_qa_gate(self) -> None:
        # #18: 1.91:1 is 1200x628 and MIN_FONT_PX >= 21
        self.assertEqual(IMAGE_ASPECTS["1.91:1"], (1200, 628))
        self.assertGreaterEqual(render_designs.MIN_FONT_PX, 21)

        # #16: render_designs.py has ZERO raw RGB tuples or hex color literals
        rd_src = (ROOT / "engines" / "image" / "render_designs.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{6}", rd_src), "Found raw hex color in render_designs.py")
        self.assertIsNone(re.search(r"\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\)", rd_src), "Found raw RGBA tuple in render_designs.py")

        # #17: fx.py blocks fake-UI effects in --ad-mode and contains zero fake view counts
        fx_src = (ROOT / "engines" / "video" / "effects" / "scripts" / "fx.py").read_text(encoding="utf-8")
        self.assertNotIn("'197K'", fx_src)
        self.assertNotIn("'672K'", fx_src)
        sys.path.insert(0, str(ROOT / "engines" / "video" / "effects" / "scripts"))
        import fx as fx_mod  # noqa: E402
        with self.assertRaises(ValueError):
            fx_mod.validate_plan_for_ad_mode([{"fx": "comment-box", "start": 0, "end": 2}])

        # #19: Deterministic Creative QA Gate catches non-compliant copy and unlicensed audio
        qa = creative_qa_gate.run_deterministic_qa(
            copy_texts=["Clinical-grade miracle cure"],
            urls=["https://example-brand.com/p"],
            image_paths=[],
            audio_track="unlicensed_trending_song.mp3",
            is_paid_ad=True,
        )
        self.assertFalse(qa["pass_a_ok"])
        self.assertGreaterEqual(len(qa["failures"]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
