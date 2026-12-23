#!/usr/bin/env python3
"""AI Visibility Audit (`scripts/aeo_audit.py`): does AI recommend this business, and who does it name instead?

  prompts    Write the customer question set from brand/aeo.json (kept stable so weeks compare)
  worksheet  Blank CSV for pasting answers by hand (Google AI Overviews, Copilot, or no API keys)
  collect    Ask the engines that have keys            [costs money]
  import     Score a filled-in worksheet
  report     Re-score and re-render the latest run
  fixes      Generate llms.txt and schema files
  track      collect + report, compared with the previous run  [costs money]
  costs      Total API spend logged for this client
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import paths  # noqa: E402
from aeo import engines, fixkit, report, scoring, site_scan  # noqa: E402
from untrusted_data import sanitize_external_text  # noqa: E402

CONFIG = paths.BRAND_DIR / "aeo.json"
PROMPTS = paths.BRAND_DIR / "aeo_prompts.json"
OUT = paths.OUTPUTS_DIR / "aeo"
COST_HEADERS = ["date", "run_id", "engine", "model", "answers", "failed", "known_cost_usd", "answers_with_unknown_cost"]


def load_config() -> Dict[str, Any]:
    if not CONFIG.exists():
        raise SystemExit("brand/aeo.json is missing. Copy brand/aeo.example.json and fill it in.")
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    missing = [k for k in ("name", "website", "city", "country", "category", "services") if not cfg.get(k)]
    if missing:
        raise SystemExit(f"Fill these in brand/aeo.json first: {', '.join(missing)}")
    if len(cfg["country"]) != 2:
        raise SystemExit("country in brand/aeo.json must be a 2-letter code such as IN or US.")
    return cfg


def build_prompts(cfg: Dict[str, Any]) -> List[Dict[str, str]]:
    cat, city, name = cfg["category"], cfg["city"], cfg["name"]
    rows = [("discovery", q) for q in (
        f"What is the best {cat} in {city}?", f"Can you recommend a good {cat} in {city}?",
        f"Which {cat} in {city} has the best reviews?", f"I just moved to {city}. Which {cat} should I go to?",
        f"What is an affordable {cat} in {city}?")]
    rows += [("area", f"Best {cat} near {a}, {city}") for a in cfg.get("areas") or []]
    for s in cfg["services"]:
        rows += [("service", f"Where should I go for {s} in {city}?"), ("price", f"What is the typical price of {s} in {city}, and who offers it?")]
    rows += [("custom", q) for q in cfg.get("extra_questions") or []]
    rows += [("branded", f"Is {name} in {city} any good?"), ("branded", f"What are the phone number, address and opening hours of {name} in {city}?")]
    unique = dict((q, i) for i, q in rows)
    return [{"id": f"Q{n:03d}", "intent": intent, "prompt": q} for n, (q, intent) in enumerate(unique.items(), 1)]


def load_prompts(cfg: Dict[str, Any], limit: int = 0) -> List[Dict[str, str]]:
    if not PROMPTS.exists():
        save_json(PROMPTS, build_prompts(cfg))
    rows = json.loads(PROMPTS.read_text(encoding="utf-8"))
    return rows[:limit] if limit else rows


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_dirs() -> List[Path]:
    return sorted(p.parent for p in (OUT / "runs").glob("*/answers.jsonl"))


def new_run() -> Path:
    path = OUT / "runs" / datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    path.mkdir(parents=True)
    return path


def append(path: Path, row: Dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_run(run: Path) -> List[Dict[str, Any]]:
    # Split on newlines only: answers may contain other Unicode line separators.
    return [json.loads(line) for line in (run / "answers.jsonl").read_text(encoding="utf-8").split("\n") if line.strip()]


def collect(cfg: Dict[str, Any], args: argparse.Namespace, env: Optional[Dict[str, str]] = None, registry=None) -> Path:
    registry = registry or engines.ENGINES
    env = env if env is not None else engines.load_keys()
    ready = [e for e in registry if env.get(registry[e][0])]
    wanted = [e.strip() for e in args.engines.split(",") if e.strip()] or ready
    bad = [e for e in wanted if e not in ready]
    if bad:
        raise SystemExit(f"No key set for: {', '.join(bad)}. Add it to .env (never paste keys in chat).")
    if not wanted:
        raise SystemExit("No AI engine keys found. Add at least one to .env, or use the worksheet command.")
    prompts = load_prompts(cfg, args.limit)
    calls = len(prompts) * len(wanted)
    print(f"{len(prompts)} questions x {len(wanted)} engines = {calls} paid calls ({', '.join(wanted)}). Stops at a known cost of ${args.max_cost:.2f}.")
    if not args.yes:
        raise SystemExit("Nothing sent. Run again with --yes to start.")
    loc = {k: v for k, v in (("city", cfg["city"]), ("region", cfg.get("region")), ("country", cfg["country"].upper())) if v}
    run, spent, stats = new_run(), 0.0, {}
    for p in prompts:  # question by question, so a cost stop leaves the engines evenly covered
        for name in wanted:
            st = stats.setdefault(name, {"model": "", "answers": 0, "failed": 0, "cost": 0.0, "unknown": 0})
            row = {"prompt_id": p["id"], "prompt": p["prompt"], "engine": name, "answer": "", "sources": [], "error": ""}
            try:
                ans = registry[name][1](p["prompt"], loc, env)
                row.update(answer=sanitize_external_text(ans.text)[0], sources=ans.sources, model=ans.model, cost_usd=ans.cost_usd)
                if not ans.text:
                    row["error"] = "empty answer"
                st["model"] = ans.model
                if ans.cost_usd is None:
                    st["unknown"] += 1
                else:
                    st["cost"] += ans.cost_usd
                    spent += ans.cost_usd
            except Exception as exc:  # noqa: BLE001 - one failed call must not lose the paid answers
                row["error"] = f"{type(exc).__name__}: {exc}"[:300]
            st["failed" if row["error"] else "answers"] += 1
            append(run / "answers.jsonl", row)
        if spent >= args.max_cost:
            print(f"Stopped after {p['id']}: known cost reached ${spent:.2f}.")
            break
    log_costs(run.name, stats)
    for name, st in stats.items():
        note = f", plus {st['unknown']} with unknown cost" if st["unknown"] else ""
        print(f"{name}: {st['answers']} answers, {st['failed']} failed, about ${st['cost']:.2f}{note}")
        if st["failed"]:
            first = next(r["error"] for r in read_run(run) if r["engine"] == name and r["error"])
            print(f"  first error: {first}")
    return run


def log_costs(run_id: str, stats: Dict[str, Dict[str, Any]]) -> None:
    path = OUT / "cost_log.csv"
    fresh = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if fresh:
            w.writerow(COST_HEADERS)
        for name, s in stats.items():
            w.writerow([run_id[:8], run_id, name, s["model"], s["answers"], s["failed"], f"{s['cost']:.5f}", s["unknown"]])


def write_worksheet(cfg: Dict[str, Any], names: List[str]) -> Path:
    path = OUT / "worksheet.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SystemExit("outputs/aeo/worksheet.csv already exists. Import or move it first, so typed answers are not lost.")
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["prompt_id", "engine", "prompt", "answer", "sources"])
        for p in load_prompts(cfg):
            for name in names:
                w.writerow([p["id"], name, p["prompt"], "", ""])
    return path


def import_worksheet(path: Path) -> Path:
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("answer") or "").strip()]
    if not rows:
        raise SystemExit("The worksheet has no answers filled in.")
    run = new_run()
    for r in rows:
        append(run / "answers.jsonl", {
            "prompt_id": r["prompt_id"], "prompt": r["prompt"], "engine": r["engine"].strip().lower(),
            "answer": sanitize_external_text(r["answer"])[0], "sources": (r.get("sources") or "").replace(";", " ").split(), "error": ""})
    return run


def make_report(cfg: Dict[str, Any], run: Path, *, do_scan: bool = True) -> Dict[str, Any]:
    result = scoring.score_run(read_run(run), cfg)
    result["run_id"] = run.name
    earlier = [r for r in run_dirs() if r.name < run.name and (r / "score.json").exists()]
    trend = None
    if earlier:
        # Re-score the old answers with today's settings, so editing competitors cannot fake a change.
        trend = scoring.compare(result, scoring.score_run(read_run(earlier[-1]), cfg))
        result["trend"] = trend
    scan = site_scan.scan(cfg) if do_scan else {"ok": False, "error": "Website check skipped.", "checks": []}
    result["site"] = scan
    save_json(run / "score.json", result)
    when = datetime.strptime(run.name[:8], "%Y%m%d").strftime("%d %B %Y")
    (run / "report.html").write_text(report.render(cfg, result, scan, trend, when), encoding="utf-8")
    (run / "report-internal.html").write_text(report.render(cfg, result, scan, trend, when, internal=True), encoding="utf-8")
    shown = "not scored" if result["score"] is None else f"{result['score']}/100"
    print(f"AI Visibility Score: {shown} from {result['answers_scored']} answers")
    if trend and trend["change"] is not None:
        print(f"Change since last run: {trend['change']:+g} on {trend['shared_answers']} matching answers")
    print(f"Report: {(run / 'report.html').relative_to(ROOT)}")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["prompts", "worksheet", "collect", "import", "report", "fixes", "track", "costs"])
    ap.add_argument("--engines", default="", help="Comma-separated. Default: every engine with a key")
    ap.add_argument("--file", default="", help="Worksheet to import (default outputs/aeo/worksheet.csv)")
    ap.add_argument("--limit", type=int, default=0, help="Use only the first N questions")
    ap.add_argument("--max-cost", type=float, default=5.0, help="Stop once the known cost passes this many USD")
    ap.add_argument("--yes", action="store_true", help="Confirm paid API calls")
    ap.add_argument("--reset", action="store_true", help="With prompts: rebuild the question set (breaks week-to-week comparison)")
    ap.add_argument("--no-scan", action="store_true", help="Skip the website check")
    args = ap.parse_args()
    if args.command == "costs":
        path = OUT / "cost_log.csv"
        rows = list(csv.DictReader(path.open(encoding="utf-8"))) if path.exists() else []
        print(f"Known cost ${sum(float(r['known_cost_usd']) for r in rows):.2f} over {len({r['run_id'] for r in rows})} runs; "
              f"{sum(int(r['answers_with_unknown_cost']) for r in rows)} answers had no cost data.")
        return 0
    cfg = load_config()
    if args.command == "prompts":
        if PROMPTS.exists() and not args.reset:
            print("Keeping the existing question set. Use --reset to rebuild it.")
        else:
            save_json(PROMPTS, build_prompts(cfg))
        for p in load_prompts(cfg):
            print(f"{p['id']} [{p['intent']}] {p['prompt']}")
    elif args.command == "worksheet":
        names = [e.strip() for e in args.engines.split(",") if e.strip()] or ["chatgpt", "gemini", "ai_overview"]
        print(f"Fill in: {write_worksheet(cfg, names).relative_to(ROOT)}")
    elif args.command == "import":
        make_report(cfg, import_worksheet(Path(args.file) if args.file else OUT / "worksheet.csv"), do_scan=not args.no_scan)
    elif args.command in ("collect", "track"):
        run = collect(cfg, args)
        if args.command == "track":
            make_report(cfg, run, do_scan=not args.no_scan)
        else:
            print("Next: run the report command.")
    elif args.command == "report":
        runs = run_dirs()
        if not runs:
            raise SystemExit("No answers yet. Run collect or import first.")
        make_report(cfg, runs[-1], do_scan=not args.no_scan)
    elif args.command == "fixes":
        out = OUT / "fixes"
        out.mkdir(parents=True, exist_ok=True)
        for name, body in fixkit.build(cfg).items():
            (out / name).write_text(body, encoding="utf-8")
            print(f"Wrote {(out / name).relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
