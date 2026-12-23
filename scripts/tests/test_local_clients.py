"""Tests for the AI visibility audit, client separation, local presence and recorded approvals. No network."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import aeo_audit  # noqa: E402
import approval_record  # noqa: E402
import human_gate  # noqa: E402
import local_presence  # noqa: E402
import new_client  # noqa: E402
from aeo import engines, fixkit, report, scoring, site_scan  # noqa: E402

CFG = json.loads((ROOT / "brand" / "aeo.example.json").read_text(encoding="utf-8"))


def row(answer: str, engine: str = "chatgpt", prompt: str = "Best dentist in Mumbai?", sources=(), error: str = "") -> dict:
    return {"prompt_id": "Q1", "prompt": prompt, "engine": engine, "answer": answer, "sources": list(sources), "error": error}


class Resp:
    def __init__(self, text: str = "", status: int = 200, url: str = "https://dental.example.com/", data=None):
        self.text, self.status_code, self.url, self._data = text, status, url, data

    def json(self):
        return self._data


class TestScoring(unittest.TestCase):
    def test_rank_citation_and_points(self) -> None:
        s = scoring.score_answer(row("Try Sample Smile Studio, then **Example Dental**.", sources=["https://www.dental.example.com/a"]), CFG)
        self.assertEqual((s["rank"], s["cited"], s["points"]), (2, True, 90))

    def test_names_match_whole_words_only(self) -> None:
        self.assertEqual(scoring.find_name("Exampledental and Example Dentalworks", ["Example Dental"]), -1)
        self.assertGreaterEqual(scoring.find_name("example\ndental", ["Example Dental"]), 0)

    def test_lookalike_domain_is_not_ours(self) -> None:
        self.assertFalse(scoring.same_site("https://notexample.com", "example.com"))
        self.assertTrue(scoring.same_site("https://blog.example.com/x", "https://www.example.com"))

    def test_branded_and_failed_answers_do_not_move_the_score(self) -> None:
        r = scoring.score_run([row("Example Dental"), row("Example Dental", prompt="Is Example Dental good?"), row("", engine="gemini", error="HTTP 500")], CFG)
        self.assertEqual((r["score"], r["answers_scored"], len(r["fact_check"])), (85.0, 1, 1))
        self.assertIsNone(r["engines"]["gemini"]["score"])

    def test_no_answers_means_no_score(self) -> None:
        r = scoring.score_run([row("", error="x")], CFG)
        self.assertIsNone(r["score"])
        self.assertIn("Not scored yet", report.render(CFG, r, {"ok": False}, None, "today"))

    def test_compare_uses_only_shared_answers(self) -> None:
        old = scoring.score_run([row("nobody"), row("nobody", engine="gemini")], CFG)
        new = scoring.score_run([row("Example Dental")], CFG)
        c = scoring.compare(new, old)
        self.assertEqual((c["shared_answers"], c["change"], len(c["gained"])), (1, 85.0, 1))


class TestSiteAndFixes(unittest.TestCase):
    def _scan(self, home: str, robots: str) -> dict:
        def fetch(url):
            return Resp(robots) if url.endswith("robots.txt") else Resp(status=404) if url.endswith("sitemap.xml") else Resp(home)
        r = site_scan.scan(CFG, fetch)
        return {c["name"]: c["status"] for c in r["checks"]}

    def test_generated_schema_passes_the_scan(self) -> None:
        home = "<title>t</title><meta name=description content=d><h1>Dentist</h1><p>Mumbai 98765 43210 " + "word " * 200 + fixkit.build(CFG)["local-business-schema.html"]
        c = self._scan(home, "User-agent: *\nAllow: /\nSitemap: x")
        self.assertTrue(all(v == "pass" for v in c.values()), c)

    def test_blocked_bot_js_site_and_bad_schema(self) -> None:
        c = self._scan('<script type="application/ld+json">{bad</script><div id=root></div>', "User-agent: OAI-SearchBot\nDisallow: /")
        for name in ("AI search crawlers are allowed", "Text is readable without JavaScript", "Local business schema"):
            self.assertEqual(c[name], "fail")

    def test_unreachable_site_is_reported_not_scored(self) -> None:
        self.assertFalse(site_scan.scan(CFG, mock.Mock(side_effect=OSError()))["ok"])

    def test_empty_facts_are_left_out_and_tags_cannot_break_out(self) -> None:
        cfg = {"name": "A</script><script>x", "country": "IN"}
        data = fixkit.business_schema(cfg)
        self.assertNotIn("telephone", data)
        self.assertNotIn("makesOffer", data)
        self.assertEqual(fixkit.script_tag(data).count("</script>"), 1)

    def test_report_escapes_outside_text(self) -> None:
        r = scoring.score_run([row("x", prompt="<img src=x onerror=1>", sources=["https://<b>.com"])], CFG)
        self.assertNotIn("<img", report.render(CFG, r, {"ok": False}, None, "today"))


class TestEngines(unittest.TestCase):
    def test_openai_and_perplexity_shapes(self) -> None:
        msg = {"type": "message", "content": [{"type": "output_text", "text": "Hi", "annotations": [{"type": "url_citation", "url": "https://a.com"}]}]}
        data = {"output": [{"type": "web_search_call"}, msg], "usage": {"input_tokens": 1000, "output_tokens": 100}}
        with mock.patch.object(engines, "request_with_retry", return_value=Resp(data=data)):
            a = engines.ask_openai("q", {}, {"OPENAI_API_KEY": "k"})
        self.assertEqual((a.text, a.sources, a.cost_usd), ("Hi", ["https://a.com"], 0.013))
        data = {"output": [{"type": "search_results", "results": [{"url": "https://b.com"}]}, {"type": "message", "content": [{"type": "output_text", "text": "Yo"}]}]}
        with mock.patch.object(engines, "request_with_retry", return_value=Resp(data=data)):
            a = engines.ask_perplexity("q", {}, {"PERPLEXITY_API_KEY": "k"})
        self.assertEqual((a.text, a.sources, a.cost_usd), ("Yo", ["https://b.com"], None))

    def test_gemini_shape_and_redirect_sources(self) -> None:
        ann = {"type": "url_citation", "url": "https://vertexaisearch.cloud.google.com/x", "title": "practo.com"}
        data = {"steps": [{"type": "google_search_call", "arguments": {"queries": ["a"]}}, {"type": "model_output", "content": [{"type": "text", "text": "G", "annotations": [ann]}]}]}
        with mock.patch.object(engines, "request_with_retry", return_value=Resp(data=data)):
            a = engines.ask_gemini("q", {}, {"GEMINI_API_KEY": "k"})
        self.assertEqual((a.text, a.sources, a.cost_usd), ("G", ["https://practo.com"], None))


class TestAuditRuns(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        for p in (mock.patch.object(aeo_audit, "OUT", base / "aeo"), mock.patch.object(aeo_audit, "PROMPTS", base / "p.json"), mock.patch.object(aeo_audit, "ROOT", base)):
            p.start()
            self.addCleanup(p.stop)

    def _args(self, **kw) -> argparse.Namespace:
        return argparse.Namespace(**{"engines": "", "limit": 0, "max_cost": 5.0, "yes": True, **kw})

    def test_nothing_is_sent_without_yes(self) -> None:
        ask = mock.Mock()
        with self.assertRaises(SystemExit):
            aeo_audit.collect(CFG, self._args(yes=False), {"K": "1"}, {"fake": ("K", ask)})
        ask.assert_not_called()

    def test_cost_stop_failures_and_trend(self) -> None:
        ask = mock.Mock(side_effect=[engines.Answer("nobody", cost_usd=0.1), RuntimeError("boom"), engines.Answer("Example\u2028Dental", cost_usd=9.0)])
        first = aeo_audit.collect(CFG, self._args(), {"K": "1"}, {"fake": ("K", ask)})
        rows = aeo_audit.read_run(first)
        self.assertEqual([bool(r["error"]) for r in rows], [False, True, False])
        aeo_audit.make_report(CFG, first, do_scan=False)
        ask2 = mock.Mock(return_value=engines.Answer("Example Dental", cost_usd=0.0))
        second = aeo_audit.collect(CFG, self._args(limit=3), {"K": "1"}, {"fake": ("K", ask2)})
        out = aeo_audit.make_report(CFG, second, do_scan=False)
        self.assertEqual(out["trend"]["shared_answers"], 2)
        self.assertEqual(out["trend"]["change"], 42.5)

    def test_worksheet_round_trip_and_no_overwrite(self) -> None:
        path = aeo_audit.write_worksheet(CFG, ["ai_overview"])
        with self.assertRaises(SystemExit):
            aeo_audit.write_worksheet(CFG, ["ai_overview"])
        with self.assertRaises(SystemExit):
            aeo_audit.import_worksheet(path)
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        lines[1] = lines[1][:-1] + "Example Dental,https://dental.example.com"
        path.write_text("\n".join(lines), encoding="utf-8")
        out = aeo_audit.make_report(CFG, aeo_audit.import_worksheet(path), do_scan=False)
        self.assertEqual(out["score"], 100.0)


class TestLocalPresence(unittest.TestCase):
    def test_review_requests_need_consent_and_skip_repeats(self) -> None:
        def cust(name, phone, opted="yes"):
            return {"name": name, "phone": phone, "opted_in": opted, "opt_in_source": "form", "opt_in_timestamp": "2026-12-01"}
        rows = [cust("Asha Rao", "9000011111"), cust("Dup", "+91 90000 11111"), cust("No", "9000022222", "no"), cust("Stop", "9000033333"), cust("Asked", "9000044444"), cust("Bad", "12")]
        ready, skipped = local_presence.plan_requests(rows, "Example & Co", "https://g.page/r/x", calling_code="91", suppressed={"919000033333"}, listed={"919000044444": "2026-12-01"}, today=date(2026, 12, 23))
        self.assertEqual([r["phone"] for r in ready], ["919000011111"])
        self.assertEqual(len(skipped), 5)
        self.assertIn("%26", ready[0]["link"])

    def test_low_or_unreadable_rating_goes_to_owner(self) -> None:
        for rating in ("2", "", "five"):
            self.assertIn("Owner", local_presence.draft_reply({"author": "a", "rating": rating, "text": "t"}, "Biz")["note"])

    def test_unknown_profile_facts_are_not_failures(self) -> None:
        self.assertEqual({c["status"] for c in local_presence.check_profile({}, {})}, {"unknown"})


class TestClients(unittest.TestCase):
    def test_new_client_starts_clean_and_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for d in ("brand/inputs/whatsapp", "ops", "outputs"):
                (root / d).mkdir(parents=True)
            for f in new_client.HEADER_ONLY:
                (root / f).write_text("h1,h2\nsecret,row\n")
            for f in (".env.example", "brand/aeo.example.json", "brand/gbp.example.json"):
                (root / f).write_text("{}")
            (root / "brand/inputs/whatsapp/live_orders.csv").write_text("private")
            dest = new_client.create("smile-dental", root)
            self.assertEqual((dest / "ops/approvals.csv").read_text(), "h1,h2\n")
            self.assertFalse((dest / "brand/inputs/whatsapp/live_orders.csv").exists())
            for bad in ("smile-dental", "../x", "A B"):
                with self.assertRaises(SystemExit):
                    new_client.create(bad, root)


class TestRecordedApproval(unittest.TestCase):
    def test_unattended_approval_is_refused(self) -> None:
        row_ = {"approval_status": "PENDING_APPROVAL"}
        with mock.patch.object(human_gate, "verify_via_live_hq", return_value=False), mock.patch.object(human_gate.sys, "stdin", None):
            with self.assertRaises(human_gate.HumanApprovalRequiredError):
                approval_record.record_approval(row_, "POST-1", "x", expected_hash="abc", provided_hash="abc")
        self.assertNotIn("approved_at", row_)

    def test_typed_approval_is_recorded_for_that_exact_content(self) -> None:
        row_ = {"approval_status": "PENDING_APPROVAL"}
        tty = mock.Mock(isatty=lambda: True, readline=lambda: "APPROVE POST-1:abc\n")
        with mock.patch.object(human_gate, "verify_via_live_hq", return_value=False), mock.patch.object(human_gate.sys, "stdin", tty), mock.patch.object(human_gate.sys, "stdout", tty):
            approval_record.record_approval(row_, "POST-1", "x", expected_hash="abc", provided_hash="abc")
        self.assertEqual(row_["approval_status"], "APPROVED")
        self.assertTrue(approval_record.require_recorded_approval(row_, "POST-1", expected_hash="abc"))

    def test_staged_or_edited_items_are_refused(self) -> None:
        for r in ({"created_at": "2026-12-23 10:00 UTC"}, {"approved_at": "2026-12-23 10:00 UTC", "approved_hash": "old"}):
            with self.assertRaises(human_gate.HumanApprovalRequiredError):
                approval_record.require_recorded_approval(r, "POST-1", expected_hash="new")


if __name__ == "__main__":
    unittest.main()
