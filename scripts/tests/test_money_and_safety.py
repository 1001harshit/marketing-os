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
import onboard_brand  # noqa: E402
import red_flag_watch  # noqa: E402
import whatsapp_repurchase  # noqa: E402
from engines.assets.make_cutout import remove_light_bg  # noqa: E402
from engines.common.fonts import _find_font_path, get_font  # noqa: E402
from engines.common.layout import IMAGE_ASPECTS  # noqa: E402
from engines.image import render_designs  # noqa: E402


def _approved(row: dict, content_hash: str) -> dict:
    """Stamp the approval a human would have recorded with --action approve."""
    row.update(
        approved_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        approved_hash=content_hash,
        approved_via="TTY_INTERACTIVE_VERIFIED",
        approval_status=row.get("approval_status") if row.get("approval_status") == "IG_QUEUED_FOR_SCHEDULED_TIME" else "APPROVED",
    )
    return row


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

    # --- #2 Chat-Native Approval (Single Item, Content Hash NEVER leaked, Mandatory TTL) + HQ Cookie/Loopback ---
    def test_02_chat_approval_hash_expiry_and_single_item(self) -> None:
        h = human_gate.compute_content_hash({"id": "WA-1", "text": "Hello"})
        now_iso = datetime.now(timezone.utc).isoformat()
        # Rejects multi-item comma list
        with self.assertRaises(human_gate.HumanApprovalRequiredError):
            human_gate.require_single_item_approval("WA-1,WA-2", "Send", expected_hash=h, provided_hash=h, approved_at=now_iso)
        # Rejects wrong hash AND NEVER leaks expected hash in error message (#1)
        with self.assertRaises(human_gate.HumanApprovalRequiredError) as ctx_h:
            human_gate.require_single_item_approval("WA-1", "Send", expected_hash=h, provided_hash="000000000000", approved_at=now_iso)
        self.assertNotIn(h, str(ctx_h.exception))
        # Rejects blank timestamp (#3)
        with self.assertRaises(human_gate.HumanApprovalRequiredError):
            human_gate.require_single_item_approval("WA-1", "Send", expected_hash=h, provided_hash=h)
        # Rejects expired approval (>20 min)
        old_ts = (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()
        with self.assertRaises(human_gate.HumanApprovalRequiredError):
            human_gate.require_single_item_approval("WA-1", "Send", expected_hash=h, provided_hash=h, approved_at=old_ts)
        # Passes when single item + matching hash + fresh timestamp
        prov = human_gate.require_single_item_approval("WA-1", "Send", expected_hash=h, provided_hash=h, approved_at=now_iso)
        self.assertTrue(prov == "CHAT_HASH_VERIFIED" or prov.endswith("_VERIFIED"))
        # Non-loopback HQ URL rejected (#4)
        self.assertFalse(human_gate.verify_via_live_hq("WA-1", hq_url="http://evil.example.test:8765"))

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
            # CSRF without HttpOnly session cookie -> 403 (#4)
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(
                    urllib.request.Request(
                        f"{base}/api/feedback",
                        data=body,
                        headers={"Content-Type": "application/json", "X-HQ-CSRF": hq_server.BOOT_CSRF_TOKEN},
                        method="POST",
                    ),
                    timeout=3,
                )
            self.assertEqual(ctx2.exception.code, 403)

            with tempfile.TemporaryDirectory() as tmp:
                tmp_q = Path(tmp) / "feedback_queue.jsonl"
                tmp_hq = Path(tmp) / "hq.html"
                with mock.patch.object(hq_server.ops, "FEEDBACK_JSONL", tmp_q), mock.patch.object(hq_server.build_hq, "HQ_HTML", tmp_hq):
                    req_ok = urllib.request.Request(
                        f"{base}/api/feedback",
                        data=body,
                        headers={
                            "Content-Type": "application/json",
                            "X-HQ-CSRF": hq_server.BOOT_CSRF_TOKEN,
                            "Cookie": f"hq_session={hq_server.BOOT_SESSION_COOKIE}",
                        },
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
                        "serum-a": {"enabled": True, "product_name": "Botanical Serum", "product_url": "https://shop.shop.example.test/products/serum-a", "offer_hook": "Time to restock your daily serum."},
                        "wash-b": {"enabled": True, "product_name": "Gentle Wash", "product_url": "https://shop.shop.example.test/products/wash-b", "offer_hook": "Time to restock your cleanser."},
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

            # Save queue & verify template check is NEVER skipped when WABA ID is missing or template unapproved
            _approved(planned[0], planned[0]["content_hash"])
            whatsapp_repurchase.write_csv_rows(queue_csv, whatsapp_repurchase.QUEUE_HEADERS, planned)
            rem_id = planned[0]["reminder_id"]
            c_hash = planned[0]["content_hash"]
            with self.assertRaises(RuntimeError):
                whatsapp_repurchase.send_single_reminder(
                    rem_id,
                    content_hash=c_hash,
                    queue_csv=queue_csv,
                    live_log_csv=live_log,
                    suppression_csv=str(sup_p),
                    env={"WHATSAPP_CLOUD_TOKEN": "tok", "WHATSAPP_PHONE_NUMBER_ID": "12345"},
                )

            fake_env = {
                "WHATSAPP_CLOUD_TOKEN": "tok",
                "WHATSAPP_PHONE_NUMBER_ID": "12345",
                "WHATSAPP_BUSINESS_ACCOUNT_ID": "waba_999",
            }
            # Unapproved template status must hard-block before sending
            r_pending = mock.MagicMock(status_code=200)
            r_pending.json.return_value = {"data": [{"name": "repurchase_reminder_v1", "status": "PENDING", "language": "en"}]}
            with mock.patch.object(whatsapp_repurchase, "request_with_retry", return_value=r_pending):
                with self.assertRaises(RuntimeError):
                    whatsapp_repurchase.send_single_reminder(
                        rem_id, content_hash=c_hash, queue_csv=queue_csv, live_log_csv=live_log, suppression_csv=str(sup_p), env=fake_env
                    )

            # Simulate approved template + crash on POST (ReadTimeout -> AmbiguousDeliveryError -> UNKNOWN) then rerun: POST called only ONCE!
            post_calls = []
            def _fake_wa_req(method, url, **kw):
                if method == "GET" and "message_templates" in url:
                    r_ok = mock.MagicMock(status_code=200)
                    r_ok.json.return_value = {"data": [{"name": "repurchase_reminder_v1", "status": "APPROVED", "language": "en"}]}
                    return r_ok
                post_calls.append(url)
                raise http_client.AmbiguousDeliveryError("timeout")

            with mock.patch.object(whatsapp_repurchase, "request_with_retry", side_effect=_fake_wa_req):
                with self.assertRaises(http_client.AmbiguousDeliveryError):
                    whatsapp_repurchase.send_single_reminder(
                        rem_id, content_hash=c_hash, queue_csv=queue_csv, live_log_csv=live_log, suppression_csv=str(sup_p), env=fake_env
                    )
                self.assertEqual(len(post_calls), 1)
                # Rerun after crash: log has UNKNOWN, so POST must NOT be called a second time!
                res2 = whatsapp_repurchase.send_single_reminder(
                    rem_id, content_hash=c_hash, queue_csv=queue_csv, live_log_csv=live_log, suppression_csv=str(sup_p), env=fake_env
                )
                self.assertEqual(res2["status"], "SKIPPED_ALREADY_UNKNOWN")
                self.assertEqual(len(post_calls), 1)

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

    # --- #4b Explicit Currency, CEO/Strategist Cap from ops/goals.md, Meta Account Currency Check ---
    def test_04b_currency_cap_from_goals_and_account_mismatch(self) -> None:
        # Zero silent currency default
        with self.assertRaises(ValueError):
            meta_ads_campaign_builder.resolve_spend_currency("", {}, {})
        self.assertEqual(
            meta_ads_campaign_builder.resolve_spend_currency("", {"market": {"currency_code": "inr"}}, {}),
            "INR",
        )
        # Default red_flag_rules.json has no unitless 500 cap
        with tempfile.TemporaryDirectory() as tmp:
            goals_empty = Path(tmp) / "goals.md"
            goals_empty.write_text("- **Daily Budget Cap:** _Unset — e.g. 1500 INR_\n", encoding="utf-8")
            cap_none, _ = meta_ads_campaign_builder.resolve_budget_cap({}, "INR", goals_path=goals_empty)
            self.assertIsNone(cap_none)

            # Explicit CEO/Strategist cap in ops/goals.md is enforced with its currency
            goals_set = Path(tmp) / "goals_set.md"
            goals_set.write_text("- **Daily Budget Cap:** 1500 INR\n", encoding="utf-8")
            cap_val, src = meta_ads_campaign_builder.resolve_budget_cap({}, "INR", goals_path=goals_set)
            self.assertEqual(cap_val, 1500.0)
            self.assertIn("ops/goals.md", src)
            # Currency mismatch between goals.md (INR) and campaign (USD) raises ValueError
            with self.assertRaises(ValueError):
                meta_ads_campaign_builder.resolve_budget_cap({}, "USD", goals_path=goals_set)

        # Live Meta Ad Account currency mismatch hard-blocks before creating anything
        fake_resp = mock.MagicMock()
        fake_resp.json.return_value = {"id": "act_99", "currency": "USD"}
        with mock.patch.object(meta_ads_campaign_builder, "request_with_retry", return_value=fake_resp):
            with self.assertRaises(ValueError):
                meta_ads_campaign_builder.verify_meta_account_currency("act_99", "tok", "INR", "https://graph.facebook.com/v22.0")

        # Interest search rejects zero-audience and non-exact-match hits[0]
        empty_aud = mock.MagicMock()
        empty_aud.json.return_value = {"data": [{"id": "111", "name": "Yoga", "audience_size_upper_bound": 0}]}
        with mock.patch.object(meta_ads_campaign_builder, "request_with_retry", return_value=empty_aud):
            with self.assertRaises(ValueError):
                meta_ads_campaign_builder.resolve_interests_via_meta(["Yoga"], "tok", "https://graph.facebook.com/v22.0")
        fuzzy_only = mock.MagicMock()
        fuzzy_only.json.return_value = {"data": [{"id": "222", "name": "Unrelated Topic", "audience_size_upper_bound": 50000}]}
        with mock.patch.object(meta_ads_campaign_builder, "request_with_retry", return_value=fuzzy_only):
            with self.assertRaises(ValueError):
                meta_ads_campaign_builder.resolve_interests_via_meta(["Yoga"], "tok", "https://graph.facebook.com/v22.0")
        exact_active = mock.MagicMock()
        exact_active.json.return_value = {"data": [{"id": "333", "name": "Yoga", "audience_size_upper_bound": 500000}]}
        with mock.patch.object(meta_ads_campaign_builder, "request_with_retry", return_value=exact_active):
            self.assertEqual(
                meta_ads_campaign_builder.resolve_interests_via_meta(["Yoga"], "tok", "https://graph.facebook.com/v22.0"),
                ["333"],
            )

    # --- #4c Full Paused Flow for VIDEO, CAROUSEL, CATALOG + Preview Links ---
    def test_04c_full_paused_flow_video_carousel_catalog_and_previews(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            img1 = tp / "card1.png"
            img2 = tp / "card2.png"
            vid1 = tp / "reel.mp4"
            img1.write_bytes(b"PNG1")
            img2.write_bytes(b"PNG2")
            vid1.write_bytes(b"MP4DATA")

            def _fake_upload(url, fpath, **kw):
                m = mock.MagicMock()
                if url.endswith("/adimages"):
                    m.json.return_value = {"images": {Path(fpath).name: {"hash": f"HASH_{Path(fpath).stem}"}}}
                else:
                    m.json.return_value = {"id": "VID_777"}
                return m

            def _fake_req(method, url, **kw):
                m = mock.MagicMock()
                if method == "GET" and url.endswith("/VID_777"):
                    m.json.return_value = {"status": {"video_status": "ready"}}
                elif method == "POST" and url.endswith("/adcreatives"):
                    # Ensure carousel local-only keys were stripped before Meta API call
                    spec_str = (kw.get("data") or {}).get("object_story_spec", "")
                    assert "local_media_path" not in spec_str
                    m.json.return_value = {"id": "CR_101"}
                elif method == "POST" and url.endswith("/ads"):
                    assert (kw.get("data") or {}).get("status") == "PAUSED"
                    m.json.return_value = {"id": "AD_202"}
                elif method == "GET" and url.endswith("/AD_202/previews"):
                    m.json.return_value = {"data": [{"body": "<iframe src='https://www.facebook.com/ads/preview'></iframe>"}]}
                elif method == "GET" and url.endswith("/AD_202"):
                    m.json.return_value = {"preview_shareable_link": "https://fb.me/preview123"}
                else:
                    m.json.return_value = {}
                return m

            with mock.patch.object(meta_ads_campaign_builder, "upload_file_bytes", side_effect=_fake_upload), mock.patch.object(
                meta_ads_campaign_builder, "request_with_retry", side_effect=_fake_req
            ):
                # 1. VIDEO
                res_v = meta_ads_campaign_builder.create_paused_creative_and_ad(
                    "act_55", "ADSET_1",
                    {
                        "name": "VidAd",
                        "format": "VIDEO",
                        "local_media_path": str(vid1),
                        "object_story_spec": {"page_id": "PG1", "video_data": {"video_id": "<UPLOADED_VIDEO_ID>"}},
                    },
                    "tok", "https://graph.facebook.com/v22.0",
                )
                self.assertEqual(res_v["ad_id"], "AD_202")

                # 2. CAROUSEL
                res_c = meta_ads_campaign_builder.create_paused_creative_and_ad(
                    "act_55", "ADSET_1",
                    {
                        "name": "CarAd",
                        "format": "CAROUSEL",
                        "object_story_spec": {
                            "page_id": "PG1",
                            "link_data": {
                                "child_attachments": [
                                    {"local_media_path": str(img1), "media_type": "IMAGE", "image_hash": "<UPLOADED_IMAGE_HASH>"},
                                    {"local_media_path": str(img2), "media_type": "IMAGE", "image_hash": "<UPLOADED_IMAGE_HASH>"},
                                ]
                            },
                        },
                    },
                    "tok", "https://graph.facebook.com/v22.0",
                )
                self.assertEqual(res_c["creative_id"], "CR_101")

                # 3. CATALOG
                res_cat = meta_ads_campaign_builder.create_paused_creative_and_ad(
                    "act_55", "ADSET_1",
                    {
                        "name": "CatAd",
                        "format": "CATALOG",
                        "product_set_id": "PSET_99",
                        "object_story_spec": {"page_id": "PG1", "template_data": {"link": "https://shop.shop.example.test"}},
                    },
                    "tok", "https://graph.facebook.com/v22.0",
                )
                self.assertEqual(res_cat["ad_id"], "AD_202")

                # 4. Preview links & Ads Manager deep link (isolated in temp outputs dir)
                with mock.patch.object(meta_ads_campaign_builder.studio_paths, "OUTPUTS_DIR", tp / "outputs"):
                    pv = meta_ads_campaign_builder.fetch_ad_preview_and_links(
                        "act_55", "CAMP_77", ["AD_202"], "tok", "https://graph.facebook.com/v22.0", run_id="RUN1"
                    )
                    self.assertIn("selected_campaign_ids=CAMP_77", pv["ads_manager_url"])
                    self.assertEqual(pv["shareable_links"], ["https://fb.me/preview123"])
                    self.assertTrue(Path(pv["preview_html_path"]).exists())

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
                "public_media_url": "https://shop.shop.example.test/a.png",
                "caption": "Gentle daily botanical care routine.",
                "approval_status": "PENDING_APPROVAL",
                "fb_review_mode": "LOCAL_ONLY",
                "fb_post_id": "",
                "ig_post_id": "",
                "meta_post_ids": "",
                "preview_notes": "",
            }
            row["content_hash"] = meta_organic_scheduler.post_payload_fingerprint(row)
            meta_organic_scheduler.write_queue([_approved(row, row["content_hash"])], qcsv)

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

            # 1-10 min ahead FB window: gracefully marks QUEUED_SHORT_WINDOW instead of crashing
            short_str = (datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M UTC")
            row_short = dict(row, post_id="POST-SHORT-1", scheduled_time=short_str, fb_post_id="", ig_post_id="", approval_status="PENDING_APPROVAL")
            row_short["content_hash"] = meta_organic_scheduler.post_payload_fingerprint(row_short)
            meta_organic_scheduler.write_queue([_approved(row_short, row_short["content_hash"])], qcsv)
            out_short = meta_organic_scheduler.execute_publish_approved(
                "POST-SHORT-1",
                content_hash=row_short["content_hash"],
                queue_csv=qcsv,
                env={"META_ACCESS_TOKEN": "tok", "BRAND_TIMEZONE": "UTC"},
                id_discoverer=lambda *a, **kw: ("pg1", "ptok", "ig1"),
            )
            self.assertEqual(out_short["status"], "QUEUED_SHORT_WINDOW")

            # Due IG post runner: publishes queued IG post once scheduled time has arrived (without re-posting FB)
            due_str = (datetime.now(timezone.utc) - timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M UTC")
            row_due = dict(row, post_id="POST-DUE-IG", scheduled_time=due_str, fb_post_id="FB:998877", ig_post_id="", approval_status="IG_QUEUED_FOR_SCHEDULED_TIME")
            row_due["content_hash"] = meta_organic_scheduler.post_payload_fingerprint(row_due)
            meta_organic_scheduler.write_queue([_approved(row_due, row_due["content_hash"])], qcsv)
            out_due = meta_organic_scheduler.execute_publish_due_ig(
                "POST-DUE-IG",
                content_hash=row_due["content_hash"],
                queue_csv=qcsv,
                env={"META_ACCESS_TOKEN": "tok", "BRAND_TIMEZONE": "UTC"},
                ig_publisher=lambda *a, **kw: "IG:554433",
                id_discoverer=lambda *a, **kw: ("pg1", "ptok", "ig1"),
            )
            self.assertEqual(out_due["status"], "PUBLISHED")
            self.assertEqual(out_due["ig_post_id"], "IG:554433")
            self.assertEqual(out_due["fb_post_id"], "FB:998877")

    # --- #6 Compliance: Blocks 'clinical-grade' & 'Dermatologically Tested', Requires Human Waiver ---
    def test_06_compliance_blocks_clinical_grade_and_self_waiver(self) -> None:
        with self.assertRaises(compliance_check.ComplianceError):
            compliance_check.assert_copy_compliant("Switch to clinical-grade formulas today!")
        with self.assertRaises(compliance_check.ComplianceError):
            compliance_check.assert_copy_compliant("Clean Formula — Dermatologically Tested & Everyday Safe")
        # Zero silent skincare_haircare default when compliance category is unset
        rules = compliance_check.load_compliance_rules()
        self.assertEqual(compliance_check.resolve_brand_category(rules, ""), "")
        with self.assertRaises(compliance_check.ComplianceError):
            compliance_check.assert_copy_compliant("Clean everyday essentials", require_category=True)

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

        # Analytics currency NEVER silently defaults to '$'
        self.assertEqual(meta_analytics.CURRENCY, "")
        self.assertEqual(meta_analytics.resolve_analytics_currency({}, {}), "")
        self.assertEqual(meta_analytics.resolve_analytics_currency({"market": {"currency_symbol": "₹"}}, {}), "₹")
        self.assertEqual(meta_analytics.resolve_analytics_currency({}, {}, meta_account_currency="INR"), "INR ")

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

        # Upload retry after strictly pre-connect ConnectTimeout still sends full non-empty bytes
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "test.png"
            fp.write_bytes(b"PNGDATA12345")
            seen_sizes = []
            def _fake_req(method, url, **kw):
                _, data_bytes, _ = kw["files"]["file"]
                seen_sizes.append(len(data_bytes))
                if len(seen_sizes) == 1:
                    raise requests.ConnectTimeout("transient pre-connect timeout")
                return mock.MagicMock(status_code=200)
            up_sess = mock.MagicMock()
            up_sess.request.side_effect = _fake_req
            http_client.upload_file_bytes("https://example.org/upload", str(fp), session=up_sess)
            self.assertEqual(seen_sizes, [12, 12])

            # Post-connect ConnectionError (e.g. ConnectionResetError / Connection aborted) MUST NOT auto-retry POST!
            post_drop_sess = mock.MagicMock()
            post_drop_sess.request.side_effect = requests.ConnectionError("Connection aborted: RemoteDisconnected")
            with self.assertRaises(http_client.AmbiguousDeliveryError):
                http_client.request_with_retry("POST", "https://example.org/send", base_delay_s=0.01, session=post_drop_sess)
            self.assertEqual(post_drop_sess.request.call_count, 1)

            up_drop_sess = mock.MagicMock()
            up_drop_sess.request.side_effect = requests.ConnectionError("Connection reset by peer")
            with self.assertRaises(http_client.AmbiguousDeliveryError):
                http_client.upload_file_bytes("https://example.org/upload", str(fp), session=up_drop_sess)
            self.assertEqual(up_drop_sess.request.call_count, 1)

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

    # --- Onboarding refuses placeholders & missing fields, while supporting social/WhatsApp-only brands (no website) ---
    def test_20_onboarding_refuses_missing_country_currency_timezone_or_category(self) -> None:
        import argparse

        def _mk_args(**overrides):
            base = dict(
                brand_name="Kora Botanicals",
                website="",
                instagram="@kora_botanicals",
                phone="",
                country_iso2="IN",
                calling_code="91",
                timezone="Asia/Kolkata",
                currency_code="INR",
                currency_symbol="₹",
                compliance_category="apparel_general",
            )
            base.update(overrides)
            return argparse.Namespace(**base)

        # Creative-only brand (no website, no instagram, no phone yet) passes cleanly!
        onboard_brand.validate_required_onboarding_fields(_mk_args(website="", instagram="", phone=""))

        # Any missing, invalid, or placeholder field raises ValueError (zero silent defaults)
        for bad in (
            {"brand_name": "Your Brand"},
            {"website": "https://example-brand.com"},
            {"instagram": "@your_brand"},
            {"phone": "+1 555-010-0000"},
            {"country_iso2": ""},
            {"calling_code": ""},
            {"timezone": ""},
            {"timezone": "Mars/Olympus"},
            {"currency_code": ""},
            {"currency_symbol": ""},
            {"compliance_category": ""},
        ):
            with self.assertRaises(ValueError):
                onboard_brand.validate_required_onboarding_fields(_mk_args(**bad))

    # --- Product Set deferred creation + full rollback (never orphaned) ---
    def test_21_product_set_rollback_and_live_id_injection(self) -> None:
        adset = {
            "promoted_object": {"pixel_id": "PIX_1"},
            "targeting": {"product_audience_specs": [{"product_set_id": "<STAGED_PRODUCT_SET:S1>"}]},
        }
        creative = {"format": "CATALOG", "product_set_id": "<STAGED_PRODUCT_SET:S1>"}
        meta_ads_campaign_builder.inject_live_product_set_id(adset, creative, "PSET_LIVE_9", "PC")
        self.assertEqual(adset["promoted_object"]["product_set_id"], "PSET_LIVE_9")
        self.assertEqual(adset["targeting"]["product_audience_specs"][0]["product_set_id"], "PSET_LIVE_9")
        self.assertEqual(creative["product_set_id"], "PSET_LIVE_9")

        # Full rollback deletes BOTH campaign and product set
        deleted_urls = []
        def _fake_del(method, url, **kw):
            deleted_urls.append((method, url))
            r = mock.MagicMock(status_code=200)
            r.json.return_value = {"success": True}
            return r
        with mock.patch.object(meta_ads_campaign_builder, "request_with_retry", side_effect=_fake_del):
            st, orphans = meta_ads_campaign_builder.rollback_created_meta_objects(
                "https://graph.facebook.com/v22.0", "tok", campaign_id="CAMP_77", product_set_id="PSET_99"
            )
        self.assertEqual(st, "FAILED_ROLLED_BACK")
        self.assertEqual(orphans, [])
        self.assertEqual(deleted_urls, [
            ("DELETE", "https://graph.facebook.com/v22.0/CAMP_77"),
            ("DELETE", "https://graph.facebook.com/v22.0/PSET_99"),
        ])

        # Partial delete failure flags FAILED_ORPHANED_NEEDS_CLEANUP with the remaining product set ID
        def _fail_pset(method, url, **kw):
            if url.endswith("PSET_99"):
                raise RuntimeError("Meta 500")
            r = mock.MagicMock(status_code=200)
            r.json.return_value = {"success": True}
            return r
        with mock.patch.object(meta_ads_campaign_builder, "request_with_retry", side_effect=_fail_pset):
            st2, orphans2 = meta_ads_campaign_builder.rollback_created_meta_objects(
                "https://graph.facebook.com/v22.0", "tok", campaign_id="CAMP_77", product_set_id="PSET_99"
            )
        self.assertEqual(st2, "FAILED_ORPHANED_NEEDS_CLEANUP")
        self.assertTrue(any("product_set:PSET_99" in o for o in orphans2))

    # --- Modular 6 Distinct Layout Families, Advisory Variety (No Lockout), & Reference Mood Extraction ---
    def test_22_six_distinct_layouts_advisory_variety_and_reference_mood(self) -> None:
        cfg = render_designs.load_layout_families()
        fams = cfg.get("families") or []
        self.assertEqual(len(fams), 6)
        self.assertFalse(cfg.get("enforce_lockout", True))
        # Every family maps to its OWN distinct renderer (not 3 recycled renderers)
        self.assertEqual(len({f["renderer"] for f in fams}), 6)

        pal = {
            "bg": (244, 241, 234, 255),
            "card": (30, 36, 43, 255),
            "seal_bg": (20, 23, 26, 255),
            "accent": (217, 164, 65, 255),
            "accent_light": (243, 229, 171, 255),
            "text": (255, 255, 255, 255),
            "text_muted": (226, 238, 231, 255),
            "danger": (190, 55, 50, 255),
            "danger_card": (58, 22, 20, 255),
        }
        meta = {"brand_name": "Demo Co", "domain": "demo-co.example"}
        copy = {
            "headline": "Daily Clean Ritual",
            "subhead": "Lightweight everyday essentials",
            "cta": "SHOP TODAY",
            "stat_value": "4.9 ★",
            "stat_label": "From 1,200+ verified reviews",
            "callouts": [
                {"title": "Botanical", "benefit": "Gentle daily formula"},
                {"title": "Fast Absorb", "benefit": "Zero greasy feel"},
                {"title": "Small Batch", "benefit": "Freshly crafted"},
            ],
            "mistake_left": ["Heavy residue", "Harsh sulfates"],
            "mistake_right": ["Lightweight glow", "Gentle cleansers"],
            "ritual_steps": [
                {"title": "Step 1", "line": "Apply 2 drops"},
                {"title": "Step 2", "line": "Massage gently"},
                {"title": "Step 3", "line": "Rinse clean"},
            ],
        }
        logo = Image.new("RGBA", (120, 120), (20, 23, 26, 255))
        bottle = Image.new("RGBA", (220, 460), (180, 130, 75, 255))
        studio = Image.new("RGBA", (600, 600), (235, 226, 210, 255))
        badges = [Image.new("RGBA", (120, 120), (217, 164, 65, 255)) for _ in range(4)]

        # Render all 6 families and prove each generates a genuinely distinct image
        rendered_digests = set()
        for f in fams:
            im = render_designs.render_layout_family(
                f["renderer"],
                w=540,
                h=675,
                pal=pal,
                meta=meta,
                copy=copy,
                logo=logo,
                bottle=bottle,
                studio_bg=studio,
                flatlay_bg=studio,
                badges=badges,
                style=f["style"],
                aspect="4:5",
            )
            self.assertEqual(im.size, (540, 675))
            rendered_digests.add(im.tobytes())
        self.assertEqual(len(rendered_digests), 6)

        # Advisory variety: suggests avoiding last N posts WITHOUT locking out explicit user choice
        with tempfile.TemporaryDirectory() as tmp:
            clog = Path(tmp) / "content_log.md"
            clog.write_text(
                "| Date | Layout |\n|---|---|\n"
                "| 2026-01-01 | hero_editorial |\n"
                "| 2026-01-02 | stat_callout |\n",
                encoding="utf-8",
            )
            sug = render_designs.suggest_layout_families(
                requested_families=["stat_callout"], avoid_repeat_last_n=5, content_log_path=clog
            )
            self.assertIn("stat_callout", sug["recently_used"])
            self.assertNotIn("stat_callout", sug["fresh_suggestions"])
            self.assertIn("Honoring your selection", sug["advisory_note"])
            # Explicit pick still resolves to stat_callout (no lockout)
            self.assertEqual(render_designs.pick_layout_family("stat_callout", content_log_path=clog)["id"], "stat_callout")

            # Reference style extraction: dark moody vs bright minimal images
            dark_ref = Path(tmp) / "dark_ref.png"
            dark_im = Image.new("RGB", (120, 120), (18, 20, 26))
            ImageDraw.Draw(dark_im).rectangle([40, 40, 80, 80], fill=(220, 150, 30))
            dark_im.save(dark_ref)
            d_style = render_designs.extract_reference_style(str(dark_ref))
            self.assertEqual(d_style["mood"], "dark_moody")
            self.assertEqual(d_style["suggested_layout_family"], "dark_spotlight")
            blended_pal = render_designs.apply_reference_mood_to_palette(pal, d_style)
            self.assertNotEqual(blended_pal["accent"], pal["accent"])

            bright_ref = Path(tmp) / "bright_ref.png"
            bright_im = Image.new("RGB", (120, 120), (242, 240, 236))
            ImageDraw.Draw(bright_im).rectangle([45, 45, 75, 75], fill=(215, 205, 195))
            bright_im.save(bright_ref)
            b_style = render_designs.extract_reference_style(str(bright_ref))
            self.assertEqual(b_style["mood"], "bright_minimal")
            self.assertEqual(b_style["suggested_layout_family"], "minimal_product_poster")

    # --- Regression Suite for Bugs #1-#8 (MCP tools/list, Combined WA Dedup, FB Double-Post, Currency Offsets, Money Math, BOM) ---
    def test_23_mcp_tools_list_wa_combined_dedup_fb_reconcile_and_currency_offsets(self) -> None:
        # #1: MCP get_combined_tools() must not crash and must filter via REMOTE_READONLY_ALLOWLIST_RE
        with mock.patch.object(meta_mcp_server, "load_env", return_value={"META_ACCESS_TOKEN": "live_tok_123"}):
            with mock.patch.object(
                meta_mcp_server,
                "call_remote_meta_mcp",
                return_value={
                    "result": {
                        "tools": [
                            {"name": "getInsights", "description": "read"},
                            {"name": "createAdSet", "description": "write"},
                            {"name": "updateCampaign", "description": "write"},
                            {"name": "listCampaigns", "description": "read"},
                        ]
                    }
                },
            ):
                names = [t["name"] for t in meta_mcp_server.get_combined_tools()]
        self.assertIn("getInsights", names)
        self.assertIn("listCampaigns", names)
        self.assertNotIn("createAdSet", names)
        self.assertNotIn("updateCampaign", names)

        # #2: Combined WhatsApp message ("ORD-1,ORD-2") must NOT re-plan daily on Day 2, and phone cooldown blocks new order within 14d
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            rules_p = tp / "rules.json"
            rules_p.write_text(
                json.dumps({
                    "defaults": {"country_code": "91", "repurchase_days": 30, "window_days": 14, "min_days_between_reminders": 14, "enabled": True},
                    "rules": {
                        "serum-a": {"enabled": True, "product_name": "Serum A", "product_url": "https://shop.shop.example.test/p/a", "offer_hook": "Restock A."},
                        "wash-b": {"enabled": True, "product_name": "Wash B", "product_url": "https://shop.shop.example.test/p/b", "offer_hook": "Restock B."},
                    },
                }),
                encoding="utf-8",
            )
            orders_p = tp / "orders.csv"
            orders_p.write_text(
                "order_id,customer_name,phone,sku_id,purchase_date,qty,whatsapp_opt_in,opt_in_source,opt_in_timestamp\n"
                "ORD-1,Asha,9000011111,serum-a,2026-05-01,1,yes,checkout_checkbox,2026-05-01T10:00:00Z\n"
                "ORD-2,Asha,9000011111,wash-b,2026-05-01,1,yes,checkout_checkbox,2026-05-01T10:00:00Z\n"
                "ORD-3,Asha,9000011111,serum-a,2026-05-02,1,yes,checkout_checkbox,2026-05-02T10:00:00Z\n",
                encoding="utf-8",
            )
            live_log = tp / "sent_log.csv"
            live_log.write_text(
                "timestamp_utc,mode,reminder_id,order_id,phone_e164,sku_id,status,meta_message_id,error\n"
                "2026-06-05T09:00:00Z,live,WA-20260605-0001,\"ORD-1,ORD-2\",919000011111,\"serum-a,wash-b\",SENT,wamid.1,\n",
                encoding="utf-8",
            )
            planned_day2, skipped_day2 = whatsapp_repurchase.plan_due_reminders(
                str(orders_p), "2026-06-06", rules_path=str(rules_p), suppression_csv=str(tp / "sup.csv"), live_log_csv=str(live_log), skipped_csv=str(tp / "skip.csv"), default_cc_override="91"
            )
            self.assertEqual(len(planned_day2), 0)
            reasons = {s["order_id"]: s["skip_reason"] for s in skipped_day2}
            self.assertEqual(reasons.get("ORD-1"), "already_sent_or_in_flight")
            self.assertEqual(reasons.get("ORD-2"), "already_sent_or_in_flight")
            self.assertIn("phone_cooldown_active", reasons.get("ORD-3", ""))

            # #4 & #6: Facebook pre-post guard + read-only reconciliation prevents double-posting
            qcsv = str(tp / "social_q.csv")
            now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            row_fb = {
                "post_id": "POST-FB-REC",
                "created_at": now_str,
                "scheduled_time": "Immediate upon approval",
                "sku_id": "serum-a",
                "platforms": "FB",
                "media_type": "IMAGE",
                "local_media_path": "outputs/demo.png",
                "public_media_url": "https://cdn.shop.example.test/demo.png",
                "caption": "Fresh clean care for everyday glow.",
                "approval_status": "PENDING_APPROVAL",
                "fb_review_mode": "LOCAL_ONLY",
                "fb_post_id": "",
                "ig_post_id": "",
                "meta_post_ids": "",
                "preview_notes": "",
            }
            row_fb["content_hash"] = meta_organic_scheduler.post_payload_fingerprint(row_fb)
            meta_organic_scheduler.write_queue([_approved(row_fb, row_fb["content_hash"])], qcsv)

            # Case A: drop after send, reconciler finds live post -> saved cleanly, zero duplicate
            res_rec = meta_organic_scheduler.execute_publish_approved(
                "POST-FB-REC",
                content_hash=row_fb["content_hash"],
                queue_csv=qcsv,
                env={"META_ACCESS_TOKEN": "tok", "BRAND_TIMEZONE": "Asia/Kolkata"},
                id_discoverer=lambda t, e: ("PG1", "PTOK", "IG1"),
                fb_publisher=mock.MagicMock(side_effect=http_client.AmbiguousDeliveryError("reset")),
                fb_reconciler=lambda *a, **kw: "FB:RECONCILED_77",
            )
            self.assertEqual(res_rec["fb_post_id"], "FB:RECONCILED_77")
            self.assertEqual(res_rec["status"], "PUBLISHED")

            # Case B: drop after send, reconciler finds nothing -> marked FB_UNKNOWN_VERIFY_IN_META & rerun refuses double-post
            row_fb2 = dict(row_fb, post_id="POST-FB-UNK", fb_post_id="", approval_status="PENDING_APPROVAL")
            row_fb2["content_hash"] = meta_organic_scheduler.post_payload_fingerprint(row_fb2)
            meta_organic_scheduler.write_queue([_approved(row_fb2, row_fb2["content_hash"])], qcsv)
            m_fb = mock.MagicMock(side_effect=http_client.AmbiguousDeliveryError("reset"))
            with self.assertRaises(http_client.AmbiguousDeliveryError):
                meta_organic_scheduler.execute_publish_approved(
                    "POST-FB-UNK",
                    content_hash=row_fb2["content_hash"],
                    queue_csv=qcsv,
                    env={"META_ACCESS_TOKEN": "tok", "BRAND_TIMEZONE": "Asia/Kolkata"},
                    id_discoverer=lambda t, e: ("PG1", "PTOK", "IG1"),
                    fb_publisher=m_fb,
                    fb_reconciler=lambda *a, **kw: "",
                )
            self.assertEqual(m_fb.call_count, 1)
            with self.assertRaises(RuntimeError):
                meta_organic_scheduler.execute_publish_approved(
                    "POST-FB-UNK",
                    content_hash=row_fb2["content_hash"],
                    queue_csv=qcsv,
                    env={"META_ACCESS_TOKEN": "tok", "BRAND_TIMEZONE": "Asia/Kolkata"},
                    id_discoverer=lambda t, e: ("PG1", "PTOK", "IG1"),
                    fb_publisher=m_fb,
                    fb_reconciler=lambda *a, **kw: "",
                )
            self.assertEqual(m_fb.call_count, 1)  # Refused to double-post!

        # #3: Rollback preserves older reused campaign (campaign_id="" passed when created_campaign_this_run is False)
        del_calls = []
        def _rec_del(method, url, **kw):
            del_calls.append(url)
            r = mock.MagicMock(status_code=200)
            r.json.return_value = {"success": True}
            return r
        with mock.patch.object(meta_ads_campaign_builder, "request_with_retry", side_effect=_rec_del):
            st_rb, orph_rb = meta_ads_campaign_builder.rollback_created_meta_objects(
                "https://graph.facebook.com/v22.0", "tok", campaign_id="", product_set_id="PSET_NEW_1"
            )
        self.assertEqual(st_rb, "FAILED_ROLLED_BACK")
        self.assertEqual(del_calls, ["https://graph.facebook.com/v22.0/PSET_NEW_1"])

        # #5 & #20: Meta exact currency minor-unit offsets (IDR/COP/CRC=1, TWD=100, KWD/BHD=1000) + negative margin
        self.assertEqual(meta_ads_campaign_builder.convert_budget_to_minor_units(500, "INR"), (50000, 100))
        self.assertEqual(meta_ads_campaign_builder.convert_budget_to_minor_units(12.50, "USD"), (1250, 100))
        self.assertEqual(meta_ads_campaign_builder.convert_budget_to_minor_units(1000, "TWD"), (100000, 100))
        for zero_cur in ("JPY", "HUF", "IDR", "COP", "CRC", "ISK", "KRW", "VND", "CLP"):
            self.assertEqual(meta_ads_campaign_builder.convert_budget_to_minor_units(5000, zero_cur), (5000, 1))
        for three_cur in ("KWD", "BHD", "OMR", "JOD", "TND"):
            self.assertEqual(meta_ads_campaign_builder.convert_budget_to_minor_units(10.500, three_cur), (10500, 1000))
        with self.assertRaises(ValueError):
            meta_ads_campaign_builder.convert_budget_to_minor_units(10.5, "JPY")
        with self.assertRaises(ValueError):
            meta_ads_campaign_builder.convert_budget_to_minor_units(0, "USD")

        neg_ue = meta_analytics.compute_unit_economics_thresholds(
            products_data={"products": [{"variants": [{"price": 100, "cogs": 90}], "unit_economics": {"shipping_cost": 20}}]},
            brand_tokens={},
        )
        self.assertLessEqual(neg_ue["gross_margin_pct"], 0.0)
        self.assertIsNone(neg_ue["break_even_roas"])

        # #8a: Zero UTF-8 BOM in scripts/whatsapp_repurchase.py
        self.assertFalse((ROOT / "scripts" / "whatsapp_repurchase.py").read_bytes().startswith(b"\xef\xbb\xbf"))

    # --- Round-3 Verification: Phone Formats, Real Analytics->Red-Flag Spike E2E, No Fake 4.8★, QA Warnings, Strict FB Reconcile ---
    def test_24_round3_phone_formats_real_analytics_spike_e2e_and_qa_warnings(self) -> None:
        # #25: Phone normalization edge cases (09..., +91..., short invalid 12345)
        self.assertEqual(whatsapp_repurchase.normalize_phone("09876543210", default_cc="91"), "919876543210")
        self.assertEqual(whatsapp_repurchase.normalize_phone("+91 98765-43210", default_cc="91"), "919876543210")
        with self.assertRaises(ValueError):
            whatsapp_repurchase.normalize_phone("12345", default_cc="91")

        # #22: goals.md parser does NOT skip real cap line containing 'e.g.'
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            gpath = tp / "goals.md"
            gpath.write_text("- **Daily Budget Cap:** 500 INR (e.g. launch phase)\n", encoding="utf-8")
            self.assertEqual(meta_ads_campaign_builder.parse_goals_daily_budget_cap(gpath), (500.0, "INR"))

            # #15, #16, #17: Real meta_analytics -> ads_health_history -> latest_ads_health.json -> red_flag_watch E2E!
            hist_p = str(tp / "ads_health_history.jsonl")
            meta_analytics.append_health_history({"estimated_daily_spend": 100.0, "cac_cpa": 20.0}, history_path=hist_p)
            with mock.patch.object(meta_analytics, "HEALTH_HISTORY_JSONL", hist_p):
                real_data = {
                    "ad_account_id": "act_55",
                    "account_currency": "INR",
                    "campaign_metadata": {"CAMP_ACT_1": {"effective_status": "ACTIVE", "created_time": "2026-06-01"}},
                    "adset_metadata": {},
                    "account_summary": [{"date_start": "2026-06-01", "date_stop": "2026-06-07", "spend": "2800", "impressions": "10000", "reach": "8000", "actions": [{"action_type": "purchase", "value": "70"}], "action_values": [{"action_type": "purchase", "value": "5600"}]}],
                    "campaign_insights": [{"campaign_id": "CAMP_ACT_1", "campaign_name": "Launch", "date_start": "2026-06-01", "date_stop": "2026-06-07", "spend": "2800", "impressions": "10000", "reach": "8000", "actions": [{"action_type": "purchase", "value": "70"}], "action_values": [{"action_type": "purchase", "value": "5600"}]}],
                    "ad_insights": [],
                }
                _, snap = meta_analytics.build_ads_markdown(real_data, "account", "", "last_7d", "quick", "all", "", "")
            self.assertEqual(snap["trailing_7d_avg_daily_spend"], 100.0)
            self.assertEqual(snap["trailing_cpa"], 20.0)
            self.assertEqual(snap["estimated_daily_spend"], 400.0)
            self.assertEqual(snap["cac_cpa"], 40.0)

            (tp / "outputs" / "analytics").mkdir(parents=True)
            (tp / "ops").mkdir(parents=True)
            (tp / "ops" / "approvals.csv").write_text("id,work_item,status\nAPR-1,CAMP_ACT_1,Pending\n", encoding="utf-8")
            (tp / "outputs" / "analytics" / "latest_ads_health.json").write_text(json.dumps(snap), encoding="utf-8")
            flags = red_flag_watch.collect_flags({"thresholds": {"paid_media": {"spend_spike_multiplier": 3.0, "cpa_spike_multiplier": 1.5}}}, root=tp)
            titles = " | ".join(f["title"] for f in flags)
            self.assertIn("Spend spike alert", titles)
            self.assertIn("Cost per purchase spike", titles)
            self.assertIn("Unapproved ACTIVE Meta campaign", titles)  # Pending row is NOT Approve!
            self.assertIn("daily spend cap is not configured", titles.lower())

            # #17: Actual days span handles 180-day maximum window (not hardcoded 30d)
            self.assertEqual(
                meta_analytics.compute_actual_days_span([{"date_start": "2026-01-01", "date_stop": "2026-06-29"}], "maximum"),
                180,
            )

            # #25: Real campaign registry CSV persistence + rollback status update
            reg_csv = str(tp / "meta_campaigns_registry.csv")
            meta_ads_campaign_builder.upsert_campaign_registry_row(
                {"run_id": "R99", "campaign_name": "Camp99", "status": "PAUSED_CAMPAIGN_CREATED", "meta_campaign_id": "CAMP_999"},
                csv_path=reg_csv,
            )
            meta_ads_campaign_builder.upsert_campaign_registry_row(
                {"run_id": "R99", "campaign_name": "Camp99", "status": "FAILED_ROLLED_BACK", "meta_campaign_id": "CAMP_999", "error": "adset failed"},
                csv_path=reg_csv,
            )
            reg_txt = Path(reg_csv).read_text(encoding="utf-8")
            self.assertIn("CAMP_999", reg_txt)
            self.assertIn("FAILED_ROLLED_BACK", reg_txt)

            # #28: creative_qa_gate emits contrast & safe-zone as WARNINGS ONLY (pass_a_ok stays True!)
            reel_img = tp / "low_contrast_reel.png"
            im_r = Image.new("RGB", (1080, 1920), (120, 120, 120))
            im_r.save(reel_img)
            with mock.patch.object(creative_qa_gate.studio_paths, "BRAND_TOKENS_JSON", tp / "missing_tokens.json"):
                qa_w = creative_qa_gate.run_deterministic_qa(
                    copy_texts=["Everyday gentle care"],
                    urls=["https://shop.example.test/p/a"],
                    image_paths=[str(reel_img)],
                )
            self.assertTrue(qa_w["pass_a_ok"])
            self.assertTrue(any("CONTRAST_WARNING" in w for w in qa_w["warnings"]))

        # #7: stat_callout refuses to fabricate fake '4.8 ★ Verified Customer Rating'
        pal = {k: (20, 20, 20, 255) for k in ("bg", "card", "seal_bg", "accent", "accent_light", "text", "text_muted", "danger", "danger_card")}
        dummy_im = Image.new("RGBA", (120, 120), (20, 20, 20, 255))
        with self.assertRaises(ValueError):
            render_designs.render_stat_callout(540, 675, pal, {"brand_name": "Demo", "domain": ""}, {"headline": "Hi"}, dummy_im, dummy_im, dummy_im, [dummy_im])

        # #24: Facebook reconcile ignores posts whose created_time is missing/unparseable
        r_bad_time = mock.MagicMock(status_code=200)
        r_bad_time.json.return_value = {"data": [{"id": "OLD_POST_1", "message": "Exact caption", "created_time": "not-a-timestamp"}]}
        with mock.patch.object(meta_organic_scheduler, "request_with_retry", return_value=r_bad_time):
            self.assertEqual(meta_organic_scheduler.reconcile_recent_facebook_post("PG1", "TOK", "Exact caption"), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
