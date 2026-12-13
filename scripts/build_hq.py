#!/usr/bin/env python3
"""Static + Interactive HQ Dashboard Builder (`scripts/build_hq.py`).

Generates `ops/hq.html` dynamically themed from `brand/brand_tokens.json`.
Relative paths (`../outputs/...`) resolve cleanly both over
`http://localhost:8765/ops/hq.html` and offline via `file://`.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import ops  # noqa: E402
import paths as studio_paths  # noqa: E402

HQ_HTML = studio_paths.HQ_HTML


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _load_brand_tokens() -> Dict[str, Any]:
    tp = ROOT / "brand" / "brand_tokens.json"
    if tp.exists():
        try:
            return json.loads(tp.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _load_runs() -> List[Dict[str, Any]]:
    runs: List[Dict[str, Any]] = []
    for rfile in sorted((ROOT / "outputs").glob("*/RUN.json"), reverse=True):
        try:
            data = json.loads(rfile.read_text(encoding="utf-8"))
            data["_folder"] = str(rfile.parent.relative_to(ROOT)).replace("\\", "/")
            for s in data.get("steps", []):
                tp = rfile.parent / s.get("thinking_path", "")
                if s.get("thinking_path") and tp.exists():
                    s["_thinking_preview"] = "\n".join(tp.read_text(encoding="utf-8").splitlines()[:20])
                else:
                    s["_thinking_preview"] = ""
            runs.append(data)
        except Exception:
            continue
    return runs


def _load_drive() -> Dict[str, Any]:
    if ops.DRIVE_JSON.exists():
        try:
            return json.loads(ops.DRIVE_JSON.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _load_recent_feedback() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    if ops.FEEDBACK_JSONL.exists():
        for ln in ops.FEEDBACK_JSONL.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    items.append(json.loads(ln))
                except Exception:
                    pass
    return list(reversed(items[-25:]))


def _read_text_snippet(path: Path, max_lines: int = 80) -> str:
    if not path.exists():
        return "_Not created yet._"
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(lines[:max_lines])


def _artifact_preview_html(rel_paths: str) -> str:
    parts = [p.strip() for p in rel_paths.split(";") if p.strip()]
    out = []
    for p in parts:
        href = "../" + p.lstrip("/")
        low = p.lower()
        if low.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg")):
            extra_cls = " thumb-wide" if "diff" in low else ""
            out.append(
                f'<a class="thumb-card{extra_cls}" href="{_esc(href)}" target="_blank">'
                f'<img src="{_esc(href)}" alt="{_esc(p)}" loading="lazy"/>'
                f'<span>{_esc(Path(p).name)}</span></a>'
            )
        elif low.endswith(".mp4"):
            out.append(
                f'<div class="thumb-card">'
                f'<video src="{_esc(href)}" controls preload="metadata"></video>'
                f'<span>{_esc(Path(p).name)}</span></div>'
            )
        else:
            out.append(f'<a class="file-pill" href="{_esc(href)}" target="_blank">{_esc(Path(p).name)}</a>')
    return "".join(out)


def build_html() -> str:
    tokens = _load_brand_tokens()
    raw_bname = str(tokens.get("brand_name") or "").strip()
    brand_name = raw_bname if (raw_bname and raw_bname.lower() != "your brand") else "Studio HQ (Onboarding Pending)"
    colors = tokens.get("colors", {})
    primary = colors.get("primary_dark") or "#1A3C34"
    card_dark = colors.get("card_surface") or "#245247"
    accent = colors.get("brand_accent_gold") or "#D4AF37"
    warm = colors.get("secondary_packaging_warm") or "#D8C3A5"
    espresso = colors.get("seal_black") or "#12100E"

    backlog = ops.read_csv(ops.BACKLOG_CSV)
    approvals = ops.read_csv(ops.APPROVALS_CSV)
    red_flags = ops.read_csv(ops.RED_FLAGS_CSV)
    runs = _load_runs()
    drive = _load_drive()
    feedback = _load_recent_feedback()

    pending_aprs = [a for a in approvals if a.get("status") == "Pending"]
    open_flags = [f for f in red_flags if f.get("status") == "Open"]
    active_b = [b for b in backlog if b.get("status") != "Killed"]

    # Optional Drive links bar
    drive_links = [
        '<a class="drive-btn primary" href="../docs/orchestration_map.html" target="_blank">🗺️ 3-Pod Orchestration Map</a>'
    ]
    if drive.get("folder_url"):
        drive_links.append(f'<a class="drive-btn" href="{_esc(drive["folder_url"])}" target="_blank">📁 Drive Studio HQ</a>')
    if drive.get("tracker_sheet", {}).get("url"):
        drive_links.append(f'<a class="drive-btn" href="{_esc(drive["tracker_sheet"]["url"])}" target="_blank">📊 Tracker Sheet</a>')
    for key, label in [
        ("01_strategy_pod", "🔎 Strategy Book"),
        ("02_creative_pod", "🎨 Creative Book"),
        ("03_execution_pod", "📣 Execution Book"),
        ("04_red_flag_watch", "🚨 Red Flags Book"),
    ]:
        u = drive.get("books", {}).get(key, {}).get("url", "")
        if u:
            drive_links.append(f'<a class="drive-btn" href="{_esc(u)}" target="_blank">{label}</a>')
    if len(drive_links) == 1:
        drive_links.append('<span class="muted" style="color:#E6D2B5">Local-first mode (Google Drive Studio HQ sync is optional — see studio-hq-sync)</span>')

    rf_html = ""
    if open_flags:
        items_html = "".join(
            f'<div class="rf-row rf-{_esc(r.get("severity","medium"))}">'
            f'<strong>{_esc(r.get("id"))} · {_esc(r.get("severity","").upper())} · {_esc(r.get("title"))}</strong> '
            f'<span class="tag">{_esc(r.get("owning_pod"))} ({_esc(r.get("owner_hat"))})</span>'
            f'<div class="muted">{_esc(r.get("detail"))} — <em>Fix:</em> {_esc(r.get("proposed_fix"))}</div></div>'
            for r in open_flags
        )
        rf_html = f'<section class="rf-banner"><h3>🚨 Open Red Flags ({len(open_flags)})</h3>{items_html}</section>'

    # Queued Instagram posts waiting for publish-due-ig (#23)
    queued_ig_rows = []
    if studio_paths.SOCIAL_QUEUE_CSV.exists():
        for srow in ops.read_csv(studio_paths.SOCIAL_QUEUE_CSV):
            if str(srow.get("approval_status") or "").strip() == "IG_QUEUED_FOR_SCHEDULED_TIME" and not str(srow.get("ig_post_id") or "").strip():
                queued_ig_rows.append(srow)
    if queued_ig_rows:
        ig_items = "".join(
            f'<div class="rf-row rf-medium"><strong>{_esc(q.get("post_id"))} · Scheduled: {_esc(q.get("scheduled_time"))}</strong> '
            f'<div class="muted">{_esc((q.get("caption") or "")[:120])} — <em>Action:</em> Run <code>publish-due-ig</code> when due.</div></div>'
            for q in queued_ig_rows
        )
        rf_html += f'<section class="rf-banner"><h3>⏰ Queued Instagram Posts ({len(queued_ig_rows)})</h3>{ig_items}</section>'

    inbox_cards = []
    for a in pending_aprs:
        wi = a.get("work_item", "")
        aid = a.get("id", "")
        inbox_cards.append(f"""
        <article class="card">
          <div class="card-head">
            <div>
              <span class="pill">{_esc(aid)}</span>
              <span class="pill pill-dark">{_esc(a.get('pod'))} · Gate {_esc(a.get('gate'))}</span>
              <span class="pill pill-gold">Tier {_esc(a.get('tier'))} · Hat: {_esc(a.get('approver_hat'))}</span>
            </div>
            <span class="pill">{_esc(wi)}</span>
          </div>
          <h3>{_esc(a.get('summary_what'))}</h3>
          <div class="why-grid">
            <div><strong>WHY:</strong> {_esc(a.get('summary_why'))}</div>
            <div><strong>HOW:</strong> {_esc(a.get('summary_how'))}</div>
          </div>
          <div class="thumb-strip">{_artifact_preview_html(a.get('artifacts',''))}</div>
          <form class="fb-form" onsubmit="return submitFeedback(event, this)">
            <input type="hidden" name="work_item" value="{_esc(wi)}"/>
            <input type="hidden" name="approval_id" value="{_esc(aid)}"/>
            <div class="form-row">
              <label>Decision
                <select name="action">
                  <option value="Approve">✅ Approve</option>
                  <option value="Iterate" selected>🔄 Iterate (Manual Tweak)</option>
                  <option value="Hold">⏸️ Hold</option>
                  <option value="Kill">❌ Kill</option>
                </select>
              </label>
              <label>Route To (@Agent)
                <select name="target_agent">
                  <option value="auto">Auto (AI Creative Strategist)</option>
                  <option value="graphic_designer">@Graphic Designer</option>
                  <option value="video_maker">@Video Maker</option>
                  <option value="copywriter">@Copywriter</option>
                  <option value="ai_creative_strategist">@AI Creative Strategist</option>
                  <option value="media_planner">@Media Planner</option>
                  <option value="website_cro_ops">@Website CRO Ops</option>
                  <option value="performance_analyst">@Performance Analyst</option>
                </select>
              </label>
              <label>Rule Scope
                <select name="scope">
                  <option value="contextual">This Ticket Only (Contextual)</option>
                  <option value="pinned">📌 Pin as Permanent Rule</option>
                </select>
              </label>
              <label>Slide / Time Pin
                <input type="text" name="pin_ref" placeholder="e.g. Slide 2 or 00:08"/>
              </label>
            </div>
            <textarea name="comment" rows="2" placeholder="Write surgical feedback or approval note here..." required></textarea>
            <div class="form-actions">
              <button type="submit" class="btn-primary">Save Decision / Feedback</button>
              <span class="fb-status"></span>
            </div>
          </form>
        </article>
        """)
    if not inbox_cards:
        inbox_cards.append('<div class="card"><p>✅ Inbox clear — zero items awaiting human approval right now.</p></div>')

    run_cards = []
    for r in runs:
        steps_html = []
        for s in r.get("steps", []):
            delivs = "".join(
                f'<a class="file-pill" href="../{_esc(r["_folder"])}/{_esc(d)}" target="_blank">{_esc(d)}</a>'
                for d in s.get("deliverables", [])
            )
            steps_html.append(f"""
            <details class="step-box">
              <summary>
                <span><strong>{_esc(s.get('step'))}</strong> · <code>v{_esc(s.get('version',1))}</code></span>
                <span><span class="pill">{_esc(s.get('status'))}</span> Conf: {_esc(s.get('confidence','-'))}/5</span>
              </summary>
              <p>{_esc(s.get('summary'))}</p>
              <div class="file-row">{delivs}</div>
              <pre class="thinking">{_esc(s.get('_thinking_preview') or 'No thinking.md yet')}</pre>
            </details>
            """)
        diffs_html = "".join(
            f'<a class="thumb-card" href="../{_esc(dp)}" target="_blank"><img src="../{_esc(dp)}" alt="v1 vs v2 diff"/><span>{_esc(Path(dp).name)}</span></a>'
            for dp in r.get("diff_previews", [])
        )
        run_cards.append(f"""
        <article class="card">
          <div class="card-head">
            <h3>{_esc(r.get('work_item_id'))} · {_esc(r.get('run_id'))}</h3>
            <div><span class="pill pill-dark">{_esc(r.get('pod'))}</span> <span class="pill">{_esc(r.get('focus', r.get('lane', 'campaign')))}</span> <span class="pill pill-gold">{_esc(r.get('status'))}</span></div>
          </div>
          <div class="steps-list">{"".join(steps_html)}</div>
          {f'<div class="thumb-strip">{diffs_html}</div>' if diffs_html else ''}
        </article>
        """)
    if not run_cards:
        run_cards.append('<div class="card"><p>No active pod runs logged yet. Run <code>strategy-pod</code>, <code>creative-pod</code>, or <code>execution-pod</code> to populate Glass-Box traces.</p></div>')

    backlog_rows_html = "".join(
        f'<tr><td><code>{_esc(b.get("id"))}</code></td><td>{_esc(b.get("title"))}</td>'
        f'<td><span class="pill">{_esc(b.get("focus"))}</span></td><td>{_esc(b.get("pod"))}</td>'
        f'<td><strong>{_esc(b.get("ice"))}</strong></td><td>{_esc(b.get("status"))}</td>'
        f'<td>{_esc(b.get("approver_hat"))}</td></tr>'
        for b in backlog
    ) or '<tr><td colspan="7" class="muted">No work items queued yet.</td></tr>'

    feedback_rows_html = "".join(
        f'<li><code>{_esc(fb.get("id"))}</code> [{_esc(fb.get("action"))} → <strong>@{_esc(fb.get("target_agent"))}</strong> · {_esc(fb.get("scope"))}] '
        f'on <code>{_esc(fb.get("work_item"))}</code> ({_esc(fb.get("pin_ref") or "general")}): {_esc(fb.get("comment"))} '
        f'<span class="pill">{"Applied" if fb.get("consumed") else "Queued for next start"}</span></li>'
        for fb in feedback
    ) or '<li class="muted">No feedback comments submitted yet.</li>'

    goals_md = _esc(_read_text_snippet(ROOT / "ops" / "goals.md", 80))
    learnings_md = _esc(_read_text_snippet(ROOT / "ops" / "learnings.md", 80))
    directives_md = _esc(_read_text_snippet(ROOT / "brand" / "memory" / "human_directives.md", 80))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<meta name="hq-csrf" content=""/>
<title>{_esc(brand_name)} — Studio HQ</title>
<style>
  :root {{
    --ivory: #FAF6F0; --oat: #F5EDE0; --sand: #EADBC6; --kraft: {_esc(warm)};
    --primary: {_esc(primary)}; --primary-hover: {_esc(card_dark)}; --espresso: {_esc(espresso)}; --accent: {_esc(accent)};
    --ink: #231811; --muted: #6A5949;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: 'Inter', 'Poppins', 'Segoe UI', sans-serif; background: var(--ivory); color: var(--ink); }}
  header {{ background: var(--primary); color: #fff; padding: 18px 28px; border-bottom: 3px solid var(--accent); }}
  .brand-row {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
  .brand-title {{ font-family: Georgia, serif; font-size: 26px; letter-spacing: .3px; margin: 0; color: var(--accent); }}
  .sub {{ font-size: 12px; color: #E6D2B5; }}
  .drive-bar {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; align-items: center; }}
  .drive-btn {{ text-decoration: none; font-size: 12px; padding: 6px 12px; border-radius: 999px; background: rgba(255,255,255,.1); color: #fff; border: 1px solid rgba(212,175,55,.45); }}
  .drive-btn.primary {{ background: var(--accent); color: var(--espresso); font-weight: 600; }}
  .stats-bar {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; padding: 16px 28px; background: var(--oat); border-bottom: 1px solid var(--sand); }}
  .stat {{ background: #fff; border: 1px solid var(--sand); border-radius: 10px; padding: 10px 14px; }}
  .stat .num {{ font-size: 22px; font-weight: 700; color: var(--primary); }}
  .stat .lbl {{ font-size: 12px; color: var(--muted); }}
  nav.tabs {{ display: flex; gap: 8px; padding: 12px 28px; background: #fff; border-bottom: 1px solid var(--sand); flex-wrap: wrap; }}
  nav.tabs button {{ border: 1px solid var(--kraft); background: var(--ivory); color: var(--ink); padding: 8px 16px; border-radius: 8px; cursor: pointer; font-weight: 600; }}
  nav.tabs button.active {{ background: var(--primary); color: #fff; border-color: var(--primary); }}
  main {{ padding: 20px 28px; max-width: 1320px; margin: 0 auto; }}
  .tab-panel {{ display: none; }} .tab-panel.active {{ display: block; }}
  .rf-banner {{ background: #FFF5F5; border: 1px solid #E57373; border-left: 5px solid #C62828; border-radius: 10px; padding: 14px 18px; margin-bottom: 18px; }}
  .rf-row {{ padding: 6px 0; border-bottom: 1px dashed #F3C2C2; }} .rf-row:last-child {{ border-bottom: none; }}
  .card {{ background: #fff; border: 1px solid var(--sand); border-radius: 14px; padding: 18px; margin-bottom: 18px; box-shadow: 0 2px 8px rgba(18,16,14,.04); }}
  .card-head {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }}
  .pill {{ display: inline-block; font-size: 11px; padding: 3px 9px; border-radius: 999px; background: var(--oat); color: var(--ink); border: 1px solid var(--kraft); }}
  .pill-dark {{ background: var(--primary); color: #fff; border-color: var(--primary); }}
  .pill-gold {{ background: #FFF8E1; color: #7A5432; border-color: var(--accent); font-weight: 600; }}
  .tag {{ font-size: 11px; background: #eee; padding: 2px 7px; border-radius: 6px; margin-left: 6px; }}
  .why-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 10px; background: var(--ivory); padding: 10px 14px; border-radius: 8px; font-size: 13px; margin: 10px 0; }}
  .thumb-strip {{ display: flex; gap: 12px; flex-wrap: wrap; align-items: flex-start; margin: 12px 0; }}
  .thumb-card {{ display: flex; flex-direction: column; width: 170px; text-decoration: none; color: var(--ink); background: var(--ivory); border: 1px solid var(--sand); border-radius: 10px; overflow: hidden; font-size: 11px; }}
  .thumb-card.thumb-wide {{ width: 390px; }}
  .thumb-card img, .thumb-card video {{ width: 100%; height: 190px; object-fit: contain; background: #1A3C34; }}
  .thumb-card.thumb-wide img {{ background: #FAF6F0; }}
  .thumb-card span {{ padding: 6px 8px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .file-pill {{ display: inline-block; padding: 5px 10px; border-radius: 8px; background: var(--oat); color: var(--primary); text-decoration: none; font-size: 12px; border: 1px solid var(--kraft); margin: 2px; }}
  .fb-form {{ margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--sand); }}
  .form-row {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 10px; margin-bottom: 8px; }}
  .form-row label {{ display: flex; flex-direction: column; font-size: 11px; color: var(--muted); gap: 4px; }}
  select, input[type=text], textarea {{ padding: 8px; border: 1px solid var(--kraft); border-radius: 8px; font-family: inherit; font-size: 13px; background: #fff; }}
  textarea {{ width: 100%; }}
  .form-actions {{ display: flex; align-items: center; gap: 12px; margin-top: 8px; }}
  .btn-primary {{ background: var(--primary); color: #fff; border: none; padding: 9px 18px; border-radius: 8px; font-weight: 600; cursor: pointer; }}
  .btn-primary:hover {{ background: var(--primary-hover); }}
  .step-box {{ border: 1px solid var(--sand); border-radius: 10px; padding: 10px 12px; margin-bottom: 8px; background: var(--ivory); }}
  .step-box summary {{ display: flex; justify-content: space-between; cursor: pointer; font-size: 13px; }}
  pre.thinking, pre.doc-pre {{ background: #1A1715; color: #F5EDE0; padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 12px; white-space: pre-wrap; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--sand); }}
  th {{ background: var(--oat); }}
  .muted {{ color: var(--muted); font-size: 12px; }}
</style>
</head>
<body>
<header>
  <div class="brand-row">
    <div>
      <h1 class="brand-title">{_esc(brand_name)} · Studio HQ</h1>
      <div class="sub">3-Pod AI Marketing Studio (Strategy → Creative → Execution) · Live Mode: <span id="modeBadge">Checking…</span></div>
    </div>
    <div class="sub">Last built: {_esc(ops.now_iso())}</div>
  </div>
  <div class="drive-bar">{"".join(drive_links)}</div>
</header>

<section class="stats-bar">
  <div class="stat"><div class="num">{len(pending_aprs)}</div><div class="lbl">Pending Approvals / Iterations</div></div>
  <div class="stat"><div class="num">{len(open_flags)}</div><div class="lbl">Open Red Flags</div></div>
  <div class="stat"><div class="num">{len(active_b)}</div><div class="lbl">Active Pipeline Items</div></div>
  <div class="stat"><div class="num">{len(runs)}</div><div class="lbl">Tracked Pod Runs</div></div>
</section>

<nav class="tabs">
  <button class="active" onclick="showTab('inbox', this)">1. Inbox &amp; Iterations ({len(pending_aprs)})</button>
  <button onclick="showTab('monitor', this)">2. Live Pod Monitor ({len(runs)})</button>
  <button onclick="showTab('backlog', this)">3. Pipeline Backlog ({len(backlog)})</button>
  <button onclick="showTab('brain', this)">4. Brand Brain &amp; Learnings</button>
</nav>

<main>
  {rf_html}

  <section id="tab-inbox" class="tab-panel active">
    <h2>Approvals &amp; Surgical <code>@Agent</code> Iterations</h2>
    {"".join(inbox_cards)}
    <div class="card">
      <h3>Submitted Feedback Queue (<code>ops/feedback_queue.jsonl</code>)</h3>
      <ul>{feedback_rows_html}</ul>
      <div id="offlineQueueBox" style="display:none">
        <p class="muted">Offline <code>file://</code> mode detected — copy or download queued JSON and say <code>apply feedback</code> in chat:</p>
        <button class="btn-primary" onclick="downloadOfflineQueue()">Download Offline Feedback JSON</button>
      </div>
    </div>
  </section>

  <section id="tab-monitor" class="tab-panel">
    <h2>Glass-Box Pod Run Monitor (Inspect <code>thinking.md</code>, Deliverables &amp; <code>v1 ↔ v2</code> Diffs)</h2>
    {"".join(run_cards)}
  </section>

  <section id="tab-backlog" class="tab-panel">
    <div class="card">
      <h2>3-Pod Pipeline Backlog (ICE Ranked)</h2>
      <table>
        <thead><tr><th>ID</th><th>Title</th><th>Focus</th><th>Pod</th><th>ICE</th><th>Status</th><th>Approver Hat</th></tr></thead>
        <tbody>{backlog_rows_html}</tbody>
      </table>
    </div>
  </section>

  <section id="tab-brain" class="tab-panel">
    <div class="card"><h3>Goals &amp; Guardrails (<code>ops/goals.md</code>)</h3><pre class="doc-pre">{goals_md}</pre></div>
    <div class="card"><h3>Human Directives &amp; Standing Rules (<code>brand/memory/human_directives.md</code>)</h3><pre class="doc-pre">{directives_md}</pre></div>
    <div class="card"><h3>Validated Learnings Ledger (<code>ops/learnings.md</code>)</h3><pre class="doc-pre">{learnings_md}</pre></div>
  </section>
</main>

<script>
const isHttp = location.protocol.startsWith('http');
document.getElementById('modeBadge').textContent = isHttp ? 'Connected (Docker localhost:8765)' : 'Offline Snapshot (file://)';
if (!isHttp) document.getElementById('offlineQueueBox').style.display = 'block';

function showTab(name, btn) {{
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('nav.tabs button').forEach(b => b.classList.remove('active'));
  document.getElementById('tab-' + name).classList.add('active');
  btn.classList.add('active');
}}

async function submitFeedback(ev, form) {{
  ev.preventDefault();
  const statusEl = form.querySelector('.fb-status');
  const data = Object.fromEntries(new FormData(form).entries());
  data.source = isHttp ? 'HQ Dashboard (localhost:8765)' : 'HQ Dashboard (Offline)';
  if (isHttp) {{
    statusEl.textContent = 'Saving…';
    try {{
      const csrf = (document.querySelector('meta[name="hq-csrf"]') || {{}}).content || '';
      const res = await fetch('/api/feedback', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json', 'X-HQ-CSRF': csrf}},
        body: JSON.stringify(data)
      }});
      const json = await res.json();
      if (json.ok) {{
        statusEl.textContent = '✅ Saved! Say "start" or "apply feedback" in chat to wake @' + data.target_agent + '.';
        setTimeout(() => location.reload(), 900);
      }} else {{
        statusEl.textContent = '❌ Error: ' + (json.error || 'unknown');
      }}
    }} catch (err) {{
      statusEl.textContent = '❌ Server error: ' + err;
    }}
  }} else {{
    const q = JSON.parse(localStorage.getItem('brand_studio_offline_fb') || '[]');
    q.push(data);
    localStorage.setItem('brand_studio_offline_fb', JSON.stringify(q));
    statusEl.textContent = '✅ Queued locally (' + q.length + '). Use "Download Offline Feedback JSON" below.';
  }}
  return false;
}}

function downloadOfflineQueue() {{
  const raw = localStorage.getItem('brand_studio_offline_fb') || '[]';
  const blob = new Blob([raw], {{type: 'application/json'}});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'hq_offline_feedback.json';
  a.click();
}}
</script>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Brand Marketing Studio HQ HTML dashboard")
    parser.add_argument("--check", action="store_true", help="Verify HTML renders cleanly and contains core sections")
    args = parser.parse_args()

    html_str = build_html()
    HQ_HTML.parent.mkdir(parents=True, exist_ok=True)
    HQ_HTML.write_text(html_str, encoding="utf-8")
    if args.check:
        required = ["Studio HQ", "tab-inbox", "tab-monitor", "tab-backlog", "tab-brain", "/api/feedback"]
        missing = [r for r in required if r not in html_str]
        if missing:
            print(json.dumps({"ok": False, "missing": missing}))
            return 1
    print(json.dumps({"ok": True, "path": str(HQ_HTML), "bytes": len(html_str)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
