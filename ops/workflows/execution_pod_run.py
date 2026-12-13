"""Execution & Distribution Pod Workflow (`ops/workflows/execution_pod_run.py`).

Pod 3 of 3: website_cro_ops -> media_planner (T3 PAUSED staging + T4 Owner hard lock)
-> performance_analyst (measure mode after live launch).

Runner note (OPTIONAL):
  Parallel batch workflows are completely optional. This script uses Antigravity's `run_workflow` DSL (`agent`, `phase`, `log`).
  In Claude Code, Codex, or interactive chat, follow `.agents/skills/execution-pod/SKILL.md` directly — no extra workflow runner needed.

Features:
  - Saves step progress & errors to `{run_folder}/RUN.json`, retries a failed step once, and resumes from the last finished step on re-run.
  - Enforces the T4 Owner stop ONLY before high-priority live external actions (Meta campaign activation, live IG/FB posting, or live WhatsApp sends).
"""
from datetime import datetime, timezone
import json
from pathlib import Path

run_folder = args["run_folder"]
wi = args.get("work_item", "WI-0002")
sku = args.get("sku", "")
channels = args.get("channels", "Meta Paid Ads (PAUSED) + Organic IG")
mode = args.get("mode", "stage")

run_dir = Path(run_folder)
run_dir.mkdir(parents=True, exist_ok=True)
run_json_path = run_dir / "RUN.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_run() -> dict:
    if run_json_path.exists():
        try:
            return json.loads(run_json_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "run_id": run_dir.name,
        "work_item_id": wi,
        "pod": "execution-pod",
        "mode": mode,
        "status": "In-Progress",
        "updated_at": _now_iso(),
        "completed_steps": {},
        "steps": [],
    }


def _save_run(state: dict) -> None:
    state["updated_at"] = _now_iso()
    run_json_path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def _record_step(state: dict, step_id: str, status: str, deliverables=None, error: str = "") -> None:
    if status == "completed":
        state.setdefault("completed_steps", {})[step_id] = {"completed_at": _now_iso(), "deliverables": deliverables or []}
    state["steps"] = [s for s in state.get("steps", []) if s.get("id") != step_id] + [
        {"id": step_id, "status": status, "deliverables": deliverables or [], "error": error, "updated_at": _now_iso()}
    ]
    if status == "failed":
        state["status"] = "Failed"
    _save_run(state)


def read_hb(rel: str) -> str:
    return Path(f"ops/agents/{rel}/HANDBOOK.md").read_text(encoding="utf-8")


async def _run_agent_with_retry(prompt: str, role: str):
    try:
        return await agent(prompt, schema={"type": "string"}, role=role)
    except Exception:
        return await agent(prompt, schema={"type": "string"}, role=role)


state = _load_run()
_save_run(state)

if mode == "measure":
    if "step_measure" not in state.get("completed_steps", {}):
        phase("1. Performance Analyst Post-Launch Measurement & Learning Loop")
        try:
            report = await _run_agent_with_retry(
                f"{read_hb('execution/performance_analyst')}\n\n"
                f"Work Item {wi} (SKU: {sku or 'brand-level'}, channels: {channels}).\n"
                f"Pull separated Website vs Messaging/Social metrics (zero raw PII), harvest fresh customer VOC (via untrusted_data sanitization), "
                f"write performance report in outputs/analytics/, append Win/Loss/Inconclusive verdict to ops/learnings.md & brand/memory/content_log.md, "
                f"and save {run_folder}/agents/03_performance_analyst_v1/thinking.md.",
                role="Performance Analyst",
            )
            _record_step(state, "step_measure", "completed", ["outputs/analytics/"])
        except Exception as exc:
            _record_step(state, "step_measure", "failed", error=str(exc))
            raise
    else:
        report = "Already completed in prior run."
    state["status"] = "Completed"
    _save_run(state)
    log(f"Execution Pod measurement complete for {wi}; learnings written back for strategy-pod.")
    {"work_item": wi, "mode": mode, "report_summary": str(report)[:400]}
else:
    if "step_1_cro" not in state.get("completed_steps", {}):
        phase("1. Website & CRO Ops Pre-Flight Check")
        try:
            cro = await _run_agent_with_retry(
                f"{read_hb('execution/website_cro_ops')}\n\n"
                f"Work Item {wi} (SKU: {sku or 'brand-level'}). If a website/Shopify storefront is used, verify pricing_bugs_count == 0 in brand/products.json, "
                f"canonical destination URLs, and mobile 390x844 readiness (skip website checks if this is a social/WhatsApp-only brand). "
                f"Write {run_folder}/cro_readiness.md and save {run_folder}/agents/01_website_cro_ops_v1/thinking.md.",
                role="Website CRO Ops",
            )
            _record_step(state, "step_1_cro", "completed", ["cro_readiness.md"])
        except Exception as exc:
            _record_step(state, "step_1_cro", "failed", error=str(exc))
            raise
    else:
        cro = (run_dir / "cro_readiness.md").read_text(encoding="utf-8") if (run_dir / "cro_readiness.md").exists() else ""

    if "step_2_stage" not in state.get("completed_steps", {}):
        phase("2. Media Planner T3 Staging & T4 Hard Lock (Before Live Spend / Publishing)")
        try:
            staged = await _run_agent_with_retry(
                f"{read_hb('execution/media_planner')}\n\n"
                f"Work Item {wi} (SKU: {sku or 'brand-level'}, requested channels: {channels}).\n"
                f"CRO Readiness:\n{cro}\n\n"
                f"Stage PAUSED Meta blueprints and/or local HTML preview queues (T3 only). "
                f"Register T4 Owner approval via scripts/ops.py request-approval --tier T4 --hat CEO and STOP before any high-priority live action "
                f"(live campaign activation, live IG/FB posting, or live WhatsApp sending). "
                f"Write {run_folder}/media_plan.md and save {run_folder}/agents/02_media_planner_v1/thinking.md.",
                role="Media Planner",
            )
            _record_step(state, "step_2_stage", "completed", ["media_plan.md"])
        except Exception as exc:
            _record_step(state, "step_2_stage", "failed", error=str(exc))
            raise
    else:
        staged = (run_dir / "media_plan.md").read_text(encoding="utf-8") if (run_dir / "media_plan.md").exists() else ""

    state["status"] = "Awaiting-Approval"
    state["current_gate"] = "G3/T4"
    _save_run(state)
    log(f"Execution Pod staged T3 artifacts for {wi}; RUN.json saved and awaiting explicit Owner T4 sign-off.")
    {"work_item": wi, "mode": mode, "cro_summary": str(cro)[:300], "staged_summary": str(staged)[:400]}
