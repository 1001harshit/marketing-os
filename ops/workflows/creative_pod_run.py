"""Creative Pod Parallelized Execution Workflow (`ops/workflows/creative_pod_run.py`).

Runner note (OPTIONAL):
  Parallel batch workflows are completely optional. This script uses Antigravity's `run_workflow` DSL (`agent`, `parallel`, `phase`, `log`).
  In Claude Code, Codex, or interactive chat, follow `.agents/skills/creative-pod/SKILL.md` directly — no extra workflow runner needed.

Features:
  - Saves step progress & errors to `{run_folder}/RUN.json`, retries a failed step once, and resumes from the last finished step on re-run.
  - Parallel makers (`Graphic Designer` || `Video Maker`) write to separate asset folders/handoff files with zero overwrite risk.
  - Runs 1 automatic Critic feedback/revision pass (`max_revisions=1` default, pass `0` to disable) routing Critic defects back to the owning maker(s) for v2 + v2 Critic check.
"""
from datetime import datetime, timezone
import json
from pathlib import Path

run_folder = args["run_folder"]
wi = args.get("work_item", "WI-0001")
dossier = args.get("dossier", "")
brief = args.get("brief", "")
max_revisions = max(0, int(args.get("max_revisions", 1)))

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
        "pod": "creative-pod",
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

if "step_1_blueprint" not in state.get("completed_steps", {}):
    phase("1. AI Creative Strategist Blueprint")
    try:
        blueprint = await _run_agent_with_retry(
            f"{read_hb('shared/ai_creative_strategist')}\n\n"
            f"Work Item {wi} ({run_folder}). Research dossier: {dossier or 'inline brief'}.\n"
            f"Brief: {brief}\n"
            f"Write {run_folder}/creative_blueprint.md + agents/01_ai_creative_strategist_v1/thinking.md.",
            role="AI Creative Strategist",
        )
        _record_step(state, "step_1_blueprint", "completed", ["creative_blueprint.md"])
    except Exception as exc:
        _record_step(state, "step_1_blueprint", "failed", error=str(exc))
        raise
else:
    blueprint = (run_dir / "creative_blueprint.md").read_text(encoding="utf-8") if (run_dir / "creative_blueprint.md").exists() else ""

if "step_2_copy" not in state.get("completed_steps", {}):
    phase("2. Copywriter")
    try:
        copy_pkg = await _run_agent_with_retry(
            f"{read_hb('creative/copywriter')}\n\n"
            f"Work Item {wi}. Blueprint:\n{blueprint}\n"
            f"Write {run_folder}/copy_package.md + creative_copy.json + agents/02_copywriter_v1/thinking.md "
            f"(must pass humanizer audit >= 35/50 and brand/COMPLIANCE.md).",
            role="Copywriter",
        )
        _record_step(state, "step_2_copy", "completed", ["copy_package.md", "creative_copy.json"])
    except Exception as exc:
        _record_step(state, "step_2_copy", "failed", error=str(exc))
        raise

if "step_3_makers" not in state.get("completed_steps", {}):
    phase("3. Parallel Makers (Graphic Designer || Video Maker)")
    try:
        makers = await parallel(
            [
                (
                    "Graphic Designer",
                    "creative/graphic_designer",
                    f"Render statics/carousels + handoff/design_handoff.md in {run_folder} using real product cutouts only. "
                    f"Save thinking ONLY to {run_folder}/agents/03_graphic_designer_v1/thinking.md.",
                ),
                (
                    "Video Maker",
                    "creative/video_maker",
                    f"Render 9:16 Reel + keyframes sheet + handoff/video_handoff.md (.wav, .srt, script.md, shot_list.md) in {run_folder}. "
                    f"Save thinking ONLY to {run_folder}/agents/04_video_maker_v1/thinking.md.",
                ),
            ],
            lambda m: _run_agent_with_retry(
                f"{read_hb(m[1])}\n\nWork Item {wi}. Copy & Blueprint ready in {run_folder}.\n{m[2]}",
                role=m[0],
            ),
        )
        _record_step(state, "step_3_makers", "completed", ["handoff/design_handoff.md", "handoff/video_handoff.md"])
    except Exception as exc:
        _record_step(state, "step_3_makers", "failed", error=str(exc))
        raise

if "step_4_critic" not in state.get("completed_steps", {}):
    phase("4. Isolated Brand Critic (Blind Review)")
    try:
        critique = await _run_agent_with_retry(
            f"{read_hb('creative/brand_critic')}\n\n"
            f"STRICT ISOLATION: Inspect final renders & copy_package.md in {run_folder} via read_file ONLY "
            f"(NEVER read creators' thinking.md). Output {run_folder}/critic_scorecard.md.",
            role="Brand Critic",
        )
        _record_step(state, "step_4_critic", "completed", ["critic_scorecard.md"])
    except Exception as exc:
        _record_step(state, "step_4_critic", "failed", error=str(exc))
        raise
else:
    critique = (run_dir / "critic_scorecard.md").read_text(encoding="utf-8") if (run_dir / "critic_scorecard.md").exists() else ""

# Step 5: 1-pass automatic feedback loop if Brand Critic flagged defects (capped strictly at 1 pass!)
critic_text = (run_dir / "critic_scorecard.md").read_text(encoding="utf-8") if (run_dir / "critic_scorecard.md").exists() else str(critique)
needs_revision = max_revisions >= 1 and ("APPROVE FOR G2" not in critic_text.upper() or "REJECT" in critic_text.upper())
if needs_revision:
    if "step_5_revision_v2" not in state.get("completed_steps", {}):
        phase("5. Feedback Loop (1-Pass Targeted Revision from Brand Critic Scorecard)")
        try:
            low_c = critic_text.lower()
            rev_tasks = []
            if any(k in low_c for k in ("@copywriter", "copywriter", "caption", "headline", "hook", "compliance", "humanizer")):
                rev_tasks.append((
                    "Copywriter (v2)",
                    "creative/copywriter",
                    f"Apply ONLY the copy fixes flagged in {run_folder}/critic_scorecard.md to update {run_folder}/copy_package.md & creative_copy.json. "
                    f"Save thinking to {run_folder}/agents/02_copywriter_v2/thinking.md.",
                ))
            if any(k in low_c for k in ("@graphic_designer", "graphic_designer", "visual", "layout", "contrast", "typography", "static", "carousel")):
                rev_tasks.append((
                    "Graphic Designer (v2)",
                    "creative/graphic_designer",
                    f"Apply ONLY the visual/design fixes flagged in {run_folder}/critic_scorecard.md, save v2 renders + v1_vs_v2_diff.png in {run_folder}, "
                    f"and save thinking to {run_folder}/agents/03_graphic_designer_v2/thinking.md.",
                ))
            if any(k in low_c for k in ("@video_maker", "video_maker", "reel", "video", "safe-zone", "safe zone", "pacing", "audio")):
                rev_tasks.append((
                    "Video Maker (v2)",
                    "creative/video_maker",
                    f"Apply ONLY the video/pacing/safe-zone fixes flagged in {run_folder}/critic_scorecard.md, save v2 Reel + keyframes in {run_folder}, "
                    f"and save thinking to {run_folder}/agents/04_video_maker_v2/thinking.md.",
                ))
            if not rev_tasks:
                rev_tasks.append((
                    "AI Creative Strategist (v2)",
                    "shared/ai_creative_strategist",
                    f"Review {run_folder}/critic_scorecard.md and write a surgical v2 revision delta in {run_folder}/creative_blueprint_v2.md + "
                    f"{run_folder}/agents/01_ai_creative_strategist_v2/thinking.md.",
                ))
            await parallel(
                rev_tasks,
                lambda item: _run_agent_with_retry(
                    f"{read_hb(item[1])}\n\nWork Item {wi} — REVISION PASS (1/1).\n{item[2]}",
                    role=item[0],
                ),
            )
            _record_step(state, "step_5_revision_v2", "completed", [t[0] for t in rev_tasks])
        except Exception as exc:
            _record_step(state, "step_5_revision_v2", "failed", error=str(exc))
            raise

    if "step_6_critic_v2" not in state.get("completed_steps", {}):
        phase("6. Blind Brand Critic Re-Check (v2 Final Scorecard)")
        try:
            critique = await _run_agent_with_retry(
                f"{read_hb('creative/brand_critic')}\n\n"
                f"STRICT ISOLATION (v2 Re-Check): Inspect ONLY the updated final renders, v1_vs_v2_diff.png, and copy_package.md in {run_folder} "
                f"(NEVER read creators' thinking.md). Output {run_folder}/critic_scorecard_v2.md and hand off to the founder for review.",
                role="Brand Critic (v2)",
            )
            _record_step(state, "step_6_critic_v2", "completed", ["critic_scorecard_v2.md"])
        except Exception as exc:
            _record_step(state, "step_6_critic_v2", "failed", error=str(exc))
            raise
    else:
        critique = (run_dir / "critic_scorecard_v2.md").read_text(encoding="utf-8") if (run_dir / "critic_scorecard_v2.md").exists() else critique

state["status"] = "Completed"
_save_run(state)
log(f"Creative Pod finished for {wi} (1-pass feedback loop enabled); RUN.json saved.")
{"work_item": wi, "run_folder": run_folder, "revised": needs_revision, "critique": str(critique)[:400]}
