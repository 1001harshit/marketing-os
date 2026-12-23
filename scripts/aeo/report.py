"""Client-ready one-page scorecard (self-contained HTML). All outside text is escaped."""
from __future__ import annotations

from html import escape
from typing import Any, Dict, Optional

CSS = """
:root{--ink:#17212b;--mute:#5b6875;--line:#dfe4e8;--bg:#fff;--accent:#0b6e69;--bad:#a33327}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:820px;margin:0 auto;padding:40px 20px}h1{font-size:28px;line-height:1.2;margin:0 0 4px}
h2{font-size:19px;margin:36px 0 10px}p{margin:0 0 10px}.mute{color:var(--mute);font-size:14px}
.score{display:flex;gap:20px;align-items:center;margin:28px 0;padding:20px 0;border-block:1px solid var(--line)}
.score b{font-size:60px;line-height:1;color:var(--accent);font-variant-numeric:tabular-nums}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:15px}
th,td{text-align:left;padding:9px 10px 9px 0;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:13px;color:var(--mute);font-weight:600}td.n{font-variant-numeric:tabular-nums;white-space:nowrap}
.me td{font-weight:700;color:var(--accent)}.fail{color:var(--bad);font-weight:600}
@media print{main{padding:0}h2{break-after:avoid}tr{break-inside:avoid}}
"""
LABELS = {"chatgpt": "ChatGPT", "gemini": "Gemini", "perplexity": "Perplexity", "claude": "Claude", "ai_overview": "Google AI Overview", "copilot": "Copilot"}


def label(engine: str) -> str:
    return LABELS.get(engine, engine)


def _table(head: list, rows: list) -> str:
    return '<div class="wrap"><table><tr>' + "".join(f"<th>{escape(h)}</th>" for h in head) + "</tr>" + "".join(rows) + "</table></div>"


def render(cfg: Dict[str, Any], result: Dict[str, Any], scan: Dict[str, Any], trend: Optional[Dict[str, Any]], date: str, *, internal: bool = False) -> str:
    e = lambda v: escape(str(v))  # noqa: E731
    name, n = e(cfg["name"]), result["answers_scored"]
    own = next(s for s in result["share"] if s["is_client"])
    rivals = [s for s in result["share"] if not s["is_client"] and s["mentions"]]
    parts = [f"<h1>AI visibility report: {name}</h1><p class='mute'>{e(cfg.get('city', ''))} · {e(date)}</p>"]
    if result["score"] is None:
        parts.append("<div class='score'><p><strong>Not scored yet.</strong> No AI answers have been collected.</p></div>")
    else:
        line = f"AI assistants named {name} in {own['mentions']} of {n} answers."
        if rivals:
            line += f" {e(rivals[0]['name'])} was named in {rivals[0]['mentions']}."
        delta = ""
        if trend and trend["change"] is not None:
            c = trend["change"]
            delta = f"<p class='mute'>{'No change' if c == 0 else f'{c:+g} points'} since the last run, on the same {trend['shared_answers']} answers.</p>"
        parts.append(f"<div class='score'><b>{result['score']:.0f}</b><div><p>out of 100</p><p><strong>{line}</strong></p>{delta}</div></div>")
        parts.append("<h2>Who AI recommends</h2>" + _table(["Business", "Named in", "Share of answers"], [
            f"<tr class='{'me' if s['is_client'] else ''}'><td>{e(s['name'])}</td><td class='n'>{s['mentions']} of {n}</td><td class='n'>{s['pct']}%</td></tr>" for s in result["share"]]))
        parts.append("<h2>Results by assistant</h2>" + _table(["Assistant", "Score", "Named you", "Cited your site", "Failed"], [
            f"<tr><td>{e(label(k))}</td><td class='n'>{'-' if v['score'] is None else round(v['score'])}</td><td class='n'>{v['mentioned']} of {v['answers']}</td><td class='n'>{v['cited']}</td><td class='n'>{v['failed']}</td></tr>"
            for k, v in result["engines"].items()]))
        missed = sorted((a for a in result["answers"] if not a["mentioned"]), key=lambda a: -len(a["competitors"]))[:10]
        if missed:
            parts.append("<h2>Questions where you were missing</h2>" + _table(["Customer question", "Assistant", "Named instead"], [
                f"<tr><td>{e(a['prompt'])}</td><td>{e(label(a['engine']))}</td><td>{e(', '.join(a['competitors']) or 'None of the tracked businesses')}</td></tr>" for a in missed]))
        if result["top_sources"]:
            parts.append("<h2>Websites the assistants relied on</h2><p>Being listed accurately on these sites is a good place to start.</p>" + _table(["Website", "Answers citing it"], [
                f"<tr><td>{e(d)}</td><td class='n'>{c}</td></tr>" for d, c in result["top_sources"]]))
    parts.append("<h2>Your website</h2>")
    if not scan.get("ok"):
        parts.append(f"<p>{e(scan.get('error', 'Not checked.'))}</p>")
    else:
        parts.append(f"<p>{scan['passed']} of {scan['total']} home page checks passed.</p>" + _table(["Check", "Result", "What to do"], [
            f"<tr><td>{e(c['name'])}</td><td class='{e(c['status'])}'>{ {'pass': 'Pass', 'fail': 'Needs work', 'unknown': 'Could not check'}[c['status']]}</td><td>{e(c['fix'] if c['status'] == 'fail' else '')}{' <span class=mute>(' + e(c['detail']) + ')</span>' if c['status'] == 'fail' and c['detail'] else ''}</td></tr>"
            for c in scan["checks"]]))
    if internal and result["fact_check"]:
        parts.append("<h2>Internal: check these facts by hand</h2>" + "".join(f"<p><strong>{e(label(f['engine']))}: {e(f['prompt'])}</strong><br>{e(f['answer'][:900])}</p>" for f in result["fact_check"]))
    parts.append(
        "<h2>How this was measured</h2><p class='mute'>We asked each assistant the same customer questions with web search on. "
        "Each answer earns 60 points for naming the business, up to 25 for being named first, second or third among the businesses tracked, and 15 for citing its website. "
        "The score is the average across assistants. AI answers change from day to day and can differ from what one person sees in an app, so treat small changes as noise. "
        "Nobody can guarantee a position in AI answers.</p>")
    return f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>AI visibility report: {name}</title><style>{CSS}</style></head><body><main>{''.join(parts)}</main></body></html>"
