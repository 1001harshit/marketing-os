#!/usr/bin/env python3
"""Studio Orchestration & Workflow State CLI (`scripts/ops.py`).

Manages `ops/backlog.csv`, `ops/approvals.csv`, `ops/red_flags.csv`,
`ops/feedback_queue.jsonl`, optional `ops/drive.json` scope checks, and per-run
`outputs/<run>/RUN.json` + `RUN.md` state files across the 3 Pods
(`strategy-pod`, `creative-pod`, `execution-pod`). Zero external dependencies.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
OPS_DIR = ROOT / "ops"
BACKLOG_CSV = OPS_DIR / "backlog.csv"
APPROVALS_CSV = OPS_DIR / "approvals.csv"
RED_FLAGS_CSV = OPS_DIR / "red_flags.csv"
FEEDBACK_JSONL = OPS_DIR / "feedback_queue.jsonl"
DRIVE_JSON = OPS_DIR / "drive.json"
DIRECTIVES_MD = ROOT / "brand" / "memory" / "human_directives.md"
ROSTER_MD = OPS_DIR / "agents" / "ROSTER.md"

VALID_PODS = {"strategy-pod", "creative-pod", "execution-pod", "red-flag-watch"}
VALID_STATUSES = {
    "Intake", "Triage", "Planned", "In-Progress",
    "Awaiting-Approval", "Approved", "Live", "Measured", "Learned", "Killed",
}
VALID_TIERS = {"T1", "T2", "T3", "T4"}
VALID_DECISIONS = {"Pending", "Approve", "Iterate", "Hold", "Kill", "Reject"}

BACKLOG_FIELDS = [
    "id", "created", "title", "type", "focus", "source_hat", "pod", "sku",
    "hypothesis", "impact", "confidence", "ease", "ice", "status",
    "approver_hat", "run_folder", "notes",
]
APPROVAL_FIELDS = [
    "id", "work_item", "pod", "gate", "tier", "approver_hat",
    "summary_why", "summary_what", "summary_how", "artifacts",
    "status", "decided_by", "decided_at", "decision_note",
]
RED_FLAG_FIELDS = [
    "id", "created_at", "category", "severity", "title", "detail",
    "owning_pod", "owner_hat", "proposed_fix", "status", "resolved_at",
]

AGENT_HANDBOOKS = [
    "shared/ai_creative_strategist",
    "strategy/market_researcher",
    "strategy/business_analyst",
    "strategy/growth_planner",
    "strategy/red_team_reviewer",
    "creative/copywriter",
    "creative/graphic_designer",
    "creative/video_maker",
    "creative/brand_critic",
    "execution/media_planner",
    "execution/website_cro_ops",
    "execution/performance_analyst",
    "red_flag/red_flag_sentinel",
]


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def today_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


def read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, fieldnames: List[str], rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})


def next_id(rows: List[Dict[str, str]], prefix: str) -> str:
    max_num = 0
    for r in rows:
        rid = r.get("id", "")
        if rid.startswith(prefix + "-"):
            try:
                max_num = max(max_num, int(rid.split("-", 1)[1]))
            except ValueError:
                pass
    return f"{prefix}-{max_num + 1:04d}"


def resolve_path(p: str | Path) -> Path:
    path = Path(p)
    return path if path.is_absolute() else ROOT / path


def render_run_md(run_data: Dict[str, Any]) -> str:
    lines = [
        f"# Run State: `{run_data.get('run_id', '')}` (`{run_data.get('work_item_id', '')}`)",
        "",
        f"- **Pod:** `{run_data.get('pod', '')}` · **Focus:** `{run_data.get('focus', '')}` · **SKU:** `{run_data.get('sku', '')}`",
        f"- **Status:** `{run_data.get('status', '')}` · **Current Gate:** `{run_data.get('current_gate', '')}`",
        f"- **Updated:** `{run_data.get('updated_at', '')}`",
        "",
        "## Agent Execution Steps",
        "",
        "| Step | Agent | Version | Status | Confidence | Thinking Trace | Deliverables |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in run_data.get("steps", []):
        delivs = ", ".join(s.get("deliverables", []))
        lines.append(
            f"| `{s.get('step', '')}` | `{s.get('agent', '')}` | `v{s.get('version', 1)}` | "
            f"`{s.get('status', '')}` | `{s.get('confidence', '-')}/5` | `{s.get('thinking_path', '')}` | {delivs} |"
        )
    if run_data.get("diff_previews"):
        lines.extend(["", "## Iteration Visual Diffs", ""])
        for d in run_data["diff_previews"]:
            lines.append(f"- `{d}`")
    return "\n".join(lines) + "\n"


def save_run_files(run_dir: Path, run_data: Dict[str, Any]) -> None:
    run_data["updated_at"] = now_iso()
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "RUN.json").write_text(json.dumps(run_data, indent=2), encoding="utf-8")
    (run_dir / "RUN.md").write_text(render_run_md(run_data), encoding="utf-8")


def cmd_add_item(args: argparse.Namespace) -> int:
    focus = (args.focus or "campaign").strip().lower()
    rows = read_csv(BACKLOG_CSV)
    item_id = args.id or next_id(rows, "WI")
    ice = round((args.impact + args.confidence + args.ease) / 3.0, 2)
    row = {
        "id": item_id,
        "created": today_iso(),
        "title": args.title,
        "type": args.type,
        "focus": focus,
        "source_hat": args.hat,
        "pod": args.pod,
        "sku": args.sku,
        "hypothesis": args.hypothesis,
        "impact": str(args.impact),
        "confidence": str(args.confidence),
        "ease": str(args.ease),
        "ice": str(ice),
        "status": args.status,
        "approver_hat": args.approver_hat,
        "run_folder": args.run_folder,
        "notes": args.notes,
    }
    rows.append(row)
    write_csv(BACKLOG_CSV, BACKLOG_FIELDS, rows)
    print(json.dumps({"ok": True, "item": row}, indent=2))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    if args.table == "approvals":
        rows = read_csv(APPROVALS_CSV)
        if args.status:
            rows = [r for r in rows if r.get("status", "").lower() == args.status.lower()]
        if args.hat:
            rows = [r for r in rows if r.get("approver_hat", "").lower() == args.hat.lower()]
    elif args.table == "red_flags":
        rows = read_csv(RED_FLAGS_CSV)
        if args.status:
            rows = [r for r in rows if r.get("status", "").lower() == args.status.lower()]
    else:
        rows = read_csv(BACKLOG_CSV)
        if args.status:
            rows = [r for r in rows if r.get("status", "").lower() == args.status.lower()]
        if args.focus:
            rows = [r for r in rows if r.get("focus", "").lower() == args.focus.lower()]
        if args.pod:
            rows = [r for r in rows if r.get("pod", "").lower() == args.pod.lower()]
        if args.hat:
            rows = [r for r in rows if r.get("approver_hat", "").lower() == args.hat.lower()]
    print(json.dumps({"count": len(rows), "items": rows}, indent=2))
    return 0


def cmd_set_status(args: argparse.Namespace) -> int:
    if args.status not in VALID_STATUSES:
        print(f"ERROR: status must be one of {sorted(VALID_STATUSES)}", file=sys.stderr)
        return 2
    rows = read_csv(BACKLOG_CSV)
    found = False
    for r in rows:
        if r.get("id") == args.id:
            r["status"] = args.status
            if args.run_folder:
                r["run_folder"] = args.run_folder
            if args.notes:
                r["notes"] = args.notes
            found = True
            break
    if not found:
        print(f"ERROR: Work item {args.id} not found", file=sys.stderr)
        return 1
    write_csv(BACKLOG_CSV, BACKLOG_FIELDS, rows)
    print(json.dumps({"ok": True, "id": args.id, "status": args.status}))
    return 0


def cmd_pipeline_summary(_args: argparse.Namespace) -> int:
    rows = [r for r in read_csv(BACKLOG_CSV) if r.get("status") != "Killed"]
    by_pod: Dict[str, int] = {}
    by_focus: Dict[str, int] = {}
    for r in rows:
        pod = r.get("pod") or "unassigned"
        focus = r.get("focus") or "general"
        by_pod[pod] = by_pod.get(pod, 0) + 1
        by_focus[focus] = by_focus.get(focus, 0) + 1
    out = {
        "total_active_items": len(rows),
        "by_pod": by_pod,
        "by_focus": by_focus,
    }
    print(json.dumps(out, indent=2))
    return 0


def cmd_init_run(args: argparse.Namespace) -> int:
    run_dir = resolve_path(args.run_folder)
    if args.steps_file:
        steps = json.loads(resolve_path(args.steps_file).read_text(encoding="utf-8"))
    elif args.steps_json:
        steps = json.loads(args.steps_json)
    else:
        steps = []
    run_data = {
        "run_id": run_dir.name,
        "work_item_id": args.work_item,
        "pod": args.pod,
        "focus": args.focus,
        "sku": args.sku,
        "status": args.status,
        "current_gate": args.gate,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "steps": steps,
        "handoff_dir": str((run_dir / "handoff").relative_to(ROOT)).replace("\\", "/"),
        "diff_previews": [],
    }
    save_run_files(run_dir, run_data)
    print(json.dumps({"ok": True, "run_json": str((run_dir / "RUN.json").relative_to(ROOT)).replace("\\", "/")}))
    return 0


def cmd_update_run(args: argparse.Namespace) -> int:
    run_dir = resolve_path(args.run_folder)
    run_json = run_dir / "RUN.json"
    if not run_json.exists():
        print(f"ERROR: {run_json} not found", file=sys.stderr)
        return 1
    run_data = json.loads(run_json.read_text(encoding="utf-8"))
    if args.run_status:
        run_data["status"] = args.run_status
    if args.gate:
        run_data["current_gate"] = args.gate
    if args.diff_preview:
        diffs = run_data.setdefault("diff_previews", [])
        if args.diff_preview not in diffs:
            diffs.append(args.diff_preview)
    if args.agent:
        steps = run_data.setdefault("steps", [])
        target = next((s for s in steps if s.get("agent") == args.agent), None)
        if target is None:
            target = {
                "step": args.step_name or f"{len(steps)+1:02d}_{args.agent}",
                "agent": args.agent,
                "version": args.version or 1,
                "status": args.step_status or "Completed",
                "confidence": args.confidence or 4,
                "thinking_path": args.thinking_path or "",
                "deliverables": json.loads(args.deliverables_json) if args.deliverables_json else [],
                "summary": args.summary or "",
            }
            steps.append(target)
        else:
            if args.version is not None:
                target["version"] = args.version
            if args.step_status:
                target["status"] = args.step_status
            if args.confidence is not None:
                target["confidence"] = args.confidence
            if args.thinking_path:
                target["thinking_path"] = args.thinking_path
            if args.deliverables_json:
                target["deliverables"] = json.loads(args.deliverables_json)
            if args.summary:
                target["summary"] = args.summary
    save_run_files(run_dir, run_data)
    print(json.dumps({"ok": True, "run_id": run_data["run_id"], "status": run_data["status"]}))
    return 0


def cmd_request_approval(args: argparse.Namespace) -> int:
    if args.tier not in VALID_TIERS:
        print(f"ERROR: tier must be one of {sorted(VALID_TIERS)}", file=sys.stderr)
        return 2
    rows = read_csv(APPROVALS_CSV)
    apr_id = args.id or next_id(rows, "APR")
    row = {
        "id": apr_id,
        "work_item": args.work_item,
        "pod": args.pod,
        "gate": args.gate,
        "tier": args.tier,
        "approver_hat": args.hat,
        "summary_why": args.why,
        "summary_what": args.what,
        "summary_how": args.how,
        "artifacts": args.artifacts,
        "status": "Pending",
        "decided_by": "",
        "decided_at": "",
        "decision_note": "",
    }
    rows.append(row)
    write_csv(APPROVALS_CSV, APPROVAL_FIELDS, rows)
    print(json.dumps({"ok": True, "approval": row}, indent=2))
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    if args.decision not in VALID_DECISIONS:
        print(f"ERROR: decision must be one of {sorted(VALID_DECISIONS)}", file=sys.stderr)
        return 2
    rows = read_csv(APPROVALS_CSV)
    target_wi = None
    found = False
    for r in rows:
        if r.get("id") == args.id:
            by_clean = (args.by or "").strip()
            if not by_clean or by_clean.lower() in {"owner", "ai", "agent", "bot", "system"}:
                print("ERROR: --by must be an explicit human name (generic 'Owner'/'AI'/'Agent' rejected).", file=sys.stderr)
                return 1
            r["status"] = args.decision
            r["decided_by"] = by_clean
            r["decided_at"] = now_iso()
            r["decision_note"] = args.note
            target_wi = r.get("work_item")
            found = True
            break
    if not found:
        print(f"ERROR: Approval {args.id} not found", file=sys.stderr)
        return 1
    write_csv(APPROVALS_CSV, APPROVAL_FIELDS, rows)

    if target_wi:
        b_rows = read_csv(BACKLOG_CSV)
        status_map = {"Approve": "Approved", "Iterate": "In-Progress", "Hold": "Triage", "Kill": "Killed", "Reject": "In-Progress"}
        new_status = status_map.get(args.decision)
        if new_status:
            for b in b_rows:
                if b.get("id") == target_wi:
                    b["status"] = new_status
                    break
            write_csv(BACKLOG_CSV, BACKLOG_FIELDS, b_rows)
    print(json.dumps({"ok": True, "id": args.id, "decision": args.decision, "work_item": target_wi}))
    return 0


def append_feedback_record(record: Dict[str, Any]) -> Dict[str, Any]:
    FEEDBACK_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with FEEDBACK_JSONL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def cmd_submit_feedback(args: argparse.Namespace) -> int:
    existing = []
    if FEEDBACK_JSONL.exists():
        for line in FEEDBACK_JSONL.read_text(encoding="utf-8").splitlines():
            if line.strip():
                existing.append(json.loads(line))
    fb_id = f"FB-{len(existing) + 1:04d}"
    rec = {
        "id": fb_id,
        "created_at": now_iso(),
        "work_item": args.work_item,
        "approval_id": args.approval_id,
        "action": args.action,
        "target_agent": args.target_agent,
        "scope": args.scope,
        "pin_ref": args.pin_ref,
        "comment": args.comment,
        "source": args.source,
        "consumed": False,
    }
    append_feedback_record(rec)
    print(json.dumps({"ok": True, "feedback": rec}, indent=2))
    return 0


def _append_pinned_lesson(target_agent: str, pin_ref: str, comment: str) -> Optional[str]:
    if target_agent and target_agent != "auto":
        for rel in AGENT_HANDBOOKS:
            if rel.endswith("/" + target_agent):
                lessons_path = OPS_DIR / "agents" / rel / "lessons.md"
                if lessons_path.exists():
                    note = f"- [Human Pinned {today_iso()}] ({pin_ref or 'general'}): {comment}\n"
                    with lessons_path.open("a", encoding="utf-8") as f:
                        f.write(note)
                    return str(lessons_path.relative_to(ROOT)).replace("\\", "/")
    return None


def cmd_consume_feedback(args: argparse.Namespace) -> int:
    if not FEEDBACK_JSONL.exists():
        print(json.dumps({"consumed_count": 0, "items": []}))
        return 0
    lines = [json.loads(ln) for ln in FEEDBACK_JSONL.read_text(encoding="utf-8").splitlines() if ln.strip()]
    consumed: List[Dict[str, Any]] = []
    b_rows = read_csv(BACKLOG_CSV)
    backlog_by_id = {b["id"]: b for b in b_rows}

    for rec in lines:
        if rec.get("consumed"):
            continue
        if args.work_item and rec.get("work_item") != args.work_item:
            continue
        wi = rec.get("work_item", "")
        action = rec.get("action", "Iterate")
        target_agent = rec.get("target_agent", "auto")
        if rec.get("scope") == "pinned" and rec.get("comment"):
            pinned_path = _append_pinned_lesson(target_agent, rec.get("pin_ref", ""), rec["comment"])
            rec["pinned_to"] = pinned_path or "brand/memory/human_directives.md"

        b_item = backlog_by_id.get(wi)
        if b_item and b_item.get("run_folder"):
            run_json = resolve_path(b_item["run_folder"]) / "RUN.json"
            if run_json.exists():
                run_data = json.loads(run_json.read_text(encoding="utf-8"))
                if action == "Iterate":
                    run_data["status"] = "Needs-Iteration"
                    resolved_agent = "graphic_designer" if target_agent == "auto" else target_agent
                    for s in run_data.get("steps", []):
                        if s.get("agent") == resolved_agent:
                            s["version"] = int(s.get("version", 1)) + 1
                            s["status"] = "Needs-Iteration"
                            s["human_note"] = rec.get("comment", "")
                    save_run_files(resolve_path(b_item["run_folder"]), run_data)
                elif action in {"Approve", "Hold", "Kill"}:
                    run_data["status"] = "Approved" if action == "Approve" else action
                    save_run_files(resolve_path(b_item["run_folder"]), run_data)

        if rec.get("approval_id") and action in {"Approve", "Iterate", "Hold", "Kill"}:
            a_rows = read_csv(APPROVALS_CSV)
            for a in a_rows:
                if a.get("id") == rec["approval_id"]:
                    a["status"] = action
                    a["decided_by"] = rec.get("source", "HQ Dashboard")
                    a["decided_at"] = now_iso()
                    a["decision_note"] = rec.get("comment", "")
            write_csv(APPROVALS_CSV, APPROVAL_FIELDS, a_rows)

        if b_item and action in {"Approve", "Iterate", "Hold", "Kill"}:
            status_map = {"Approve": "Approved", "Iterate": "In-Progress", "Hold": "Triage", "Kill": "Killed"}
            b_item["status"] = status_map[action]

        rec["consumed"] = True
        rec["consumed_at"] = now_iso()
        consumed.append(rec)

    write_csv(BACKLOG_CSV, BACKLOG_FIELDS, b_rows)
    with FEEDBACK_JSONL.open("w", encoding="utf-8") as f:
        for rec in lines:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(json.dumps({"consumed_count": len(consumed), "items": consumed}, indent=2))
    return 0


def cmd_flag(args: argparse.Namespace) -> int:
    rows = read_csv(RED_FLAGS_CSV)
    if args.close_id:
        for r in rows:
            if r.get("id") == args.close_id:
                r["status"] = "Resolved"
                r["resolved_at"] = now_iso()
        write_csv(RED_FLAGS_CSV, RED_FLAG_FIELDS, rows)
        print(json.dumps({"ok": True, "closed": args.close_id}))
        return 0
    for r in rows:
        if r.get("status") == "Open" and r.get("title") == args.title:
            print(json.dumps({"ok": True, "deduplicated": r["id"]}))
            return 0
    rf_id = next_id(rows, "RF")
    row = {
        "id": rf_id,
        "created_at": now_iso(),
        "category": args.category,
        "severity": args.severity,
        "title": args.title,
        "detail": args.detail,
        "owning_pod": args.owning_pod,
        "owner_hat": args.owner_hat,
        "proposed_fix": args.proposed_fix,
        "status": "Open",
        "resolved_at": "",
    }
    rows.append(row)
    write_csv(RED_FLAGS_CSV, RED_FLAG_FIELDS, rows)
    print(json.dumps({"ok": True, "flag": row}, indent=2))
    return 0


def cmd_check_drive_id(args: argparse.Namespace) -> int:
    if not DRIVE_JSON.exists():
        print("ERROR: ops/drive.json missing", file=sys.stderr)
        return 2
    data = json.loads(DRIVE_JSON.read_text(encoding="utf-8"))
    allowed = set(data.get("allowed_ids", []))
    if data.get("folder_id"):
        allowed.add(data["folder_id"])
    if data.get("tracker_sheet", {}).get("spreadsheet_id"):
        allowed.add(data["tracker_sheet"]["spreadsheet_id"])
    for b in data.get("books", {}).values():
        if b.get("doc_id"):
            allowed.add(b["doc_id"])
    if args.drive_id not in allowed:
        print(f"BLOCKED: Drive ID '{args.drive_id}' is outside ops/drive.json Studio HQ allowlist.", file=sys.stderr)
        return 3
    print(json.dumps({"allowed": True, "drive_id": args.drive_id}))
    return 0


def cmd_validate(_args: argparse.Namespace) -> int:
    errors: List[str] = []
    b_rows = read_csv(BACKLOG_CSV)
    a_rows = read_csv(APPROVALS_CSV)
    r_rows = read_csv(RED_FLAGS_CSV)

    b_ids = set()
    for b in b_rows:
        bid = b.get("id", "")
        b_ids.add(bid)
        if b.get("status") not in VALID_STATUSES:
            errors.append(f"{bid}: invalid status '{b.get('status')}'")
        if b.get("pod") and b.get("pod") not in VALID_PODS:
            errors.append(f"{bid}: invalid pod '{b.get('pod')}'")
        try:
            expected_ice = round((float(b["impact"]) + float(b["confidence"]) + float(b["ease"])) / 3.0, 2)
            if abs(float(b["ice"]) - expected_ice) > 0.05:
                errors.append(f"{bid}: ice={b['ice']} != expected {expected_ice}")
        except (ValueError, KeyError) as exc:
            errors.append(f"{bid}: bad ICE numbers ({exc})")
        if b.get("run_folder"):
            rf = resolve_path(b["run_folder"])
            if not rf.exists():
                errors.append(f"{bid}: run_folder missing ({b['run_folder']})")

    for a in a_rows:
        aid = a.get("id", "")
        if a.get("work_item") not in b_ids:
            errors.append(f"{aid}: references missing work_item '{a.get('work_item')}'")
        if a.get("tier") not in VALID_TIERS:
            errors.append(f"{aid}: invalid tier '{a.get('tier')}'")
        if a.get("status") not in VALID_DECISIONS:
            errors.append(f"{aid}: invalid status '{a.get('status')}'")

    for rel in AGENT_HANDBOOKS:
        agent_dir = OPS_DIR / "agents" / rel
        for fn in ("HANDBOOK.md", "journal.md", "lessons.md"):
            if not (agent_dir / fn).exists():
                errors.append(f"Missing {agent_dir / fn}")

    if not ROSTER_MD.exists():
        errors.append("Missing ops/agents/ROSTER.md")

    result = {
        "ok": len(errors) == 0,
        "backlog_items": len(b_rows),
        "approvals": len(a_rows),
        "red_flags": len(r_rows),
        "handbooks_checked": len(AGENT_HANDBOOKS),
        "errors": errors,
    }
    print(json.dumps(result, indent=2))
    return 0 if not errors else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Brand Marketing Studio Orchestration CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("add-item")
    pa.add_argument("--id", default="")
    pa.add_argument("--title", required=True)
    pa.add_argument("--type", default="campaign")
    pa.add_argument("--focus", "--lane", dest="focus", default="campaign", help="User-chosen focus tag (e.g. acquisition, retention, launch, cro, awareness)")
    pa.add_argument("--hat", default="Strategist")
    pa.add_argument("--pod", default="creative-pod", choices=sorted(VALID_PODS))
    pa.add_argument("--sku", default="")
    pa.add_argument("--hypothesis", default="")
    pa.add_argument("--impact", type=float, default=7)
    pa.add_argument("--confidence", type=float, default=7)
    pa.add_argument("--ease", type=float, default=7)
    pa.add_argument("--status", default="Planned")
    pa.add_argument("--approver-hat", default="Strategist")
    pa.add_argument("--run-folder", default="")
    pa.add_argument("--notes", default="")
    pa.set_defaults(func=cmd_add_item)

    pl = sub.add_parser("list")
    pl.add_argument("--table", default="backlog", choices=["backlog", "approvals", "red_flags"])
    pl.add_argument("--status", default="")
    pl.add_argument("--focus", "--lane", dest="focus", default="")
    pl.add_argument("--pod", default="")
    pl.add_argument("--hat", default="")
    pl.set_defaults(func=cmd_list)

    ps = sub.add_parser("set-status")
    ps.add_argument("id")
    ps.add_argument("status")
    ps.add_argument("--run-folder", default="")
    ps.add_argument("--notes", default="")
    ps.set_defaults(func=cmd_set_status)

    pls = sub.add_parser("pipeline-summary")
    pls.set_defaults(func=cmd_pipeline_summary)

    pir = sub.add_parser("init-run")
    pir.add_argument("--run-folder", required=True)
    pir.add_argument("--work-item", required=True)
    pir.add_argument("--pod", required=True, choices=sorted(VALID_PODS))
    pir.add_argument("--focus", "--lane", dest="focus", default="campaign")
    pir.add_argument("--sku", default="")
    pir.add_argument("--status", default="In-Progress")
    pir.add_argument("--gate", default="G1")
    pir.add_argument("--steps-json", default="")
    pir.add_argument("--steps-file", default="")
    pir.set_defaults(func=cmd_init_run)

    pur = sub.add_parser("update-run")
    pur.add_argument("--run-folder", required=True)
    pur.add_argument("--run-status", default="")
    pur.add_argument("--gate", default="")
    pur.add_argument("--diff-preview", default="")
    pur.add_argument("--agent", default="")
    pur.add_argument("--step-name", default="")
    pur.add_argument("--version", type=int, default=None)
    pur.add_argument("--step-status", default="")
    pur.add_argument("--confidence", type=int, default=None)
    pur.add_argument("--thinking-path", default="")
    pur.add_argument("--deliverables-json", default="")
    pur.add_argument("--summary", default="")
    pur.set_defaults(func=cmd_update_run)

    pra = sub.add_parser("request-approval")
    pra.add_argument("--id", default="")
    pra.add_argument("--work-item", required=True)
    pra.add_argument("--pod", required=True, choices=sorted(VALID_PODS))
    pra.add_argument("--gate", required=True)
    pra.add_argument("--tier", required=True, choices=sorted(VALID_TIERS))
    pra.add_argument("--hat", required=True)
    pra.add_argument("--why", required=True)
    pra.add_argument("--what", required=True)
    pra.add_argument("--how", required=True)
    pra.add_argument("--artifacts", default="")
    pra.set_defaults(func=cmd_request_approval)

    pd = sub.add_parser("decide")
    pd.add_argument("id")
    pd.add_argument("decision", choices=sorted(VALID_DECISIONS))
    pd.add_argument("--by", required=True, help="Explicit human approver name (generic 'Owner'/'AI'/'Agent' rejected)")
    pd.add_argument("--note", default="")
    pd.set_defaults(func=cmd_decide)

    psf = sub.add_parser("submit-feedback")
    psf.add_argument("--work-item", required=True)
    psf.add_argument("--approval-id", default="")
    psf.add_argument("--action", default="Iterate", choices=["Approve", "Iterate", "Hold", "Kill"])
    psf.add_argument("--target-agent", default="auto")
    psf.add_argument("--scope", default="contextual", choices=["contextual", "pinned"])
    psf.add_argument("--pin-ref", default="")
    psf.add_argument("--comment", required=True)
    psf.add_argument("--source", default="HQ Dashboard")
    psf.set_defaults(func=cmd_submit_feedback)

    pcf = sub.add_parser("consume-feedback")
    pcf.add_argument("--work-item", default="")
    pcf.set_defaults(func=cmd_consume_feedback)

    pf = sub.add_parser("flag")
    pf.add_argument("--category", default="studio_ops")
    pf.add_argument("--severity", default="medium", choices=["critical", "high", "medium", "low"])
    pf.add_argument("--title", default="")
    pf.add_argument("--detail", default="")
    pf.add_argument("--owning-pod", default="strategy-pod", choices=sorted(VALID_PODS))
    pf.add_argument("--owner-hat", default="Strategist")
    pf.add_argument("--proposed-fix", default="")
    pf.add_argument("--close-id", default="")
    pf.set_defaults(func=cmd_flag)

    pcd = sub.add_parser("check-drive-id")
    pcd.add_argument("drive_id")
    pcd.set_defaults(func=cmd_check_drive_id)

    pv = sub.add_parser("validate")
    pv.set_defaults(func=cmd_validate)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
