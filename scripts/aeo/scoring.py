"""Turn AI answers into an AI Visibility Score (0-100). Pure functions, no network.

Per answer: 60 points if the business is named, up to 25 for how early it is named among tracked
businesses (1st 25, 2nd 15, 3rd 8), 15 if its own website is cited. An engine's score is the mean of
its answers; the overall score is the mean of the engines. Questions that already contain the
business name are excluded, because naming it back proves nothing.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

POSITION_POINTS = {1: 25, 2: 15, 3: 8}


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").casefold().replace("’", "'").replace("&", " and ")
    return re.sub(r"\s+", " ", text)


def find_name(text: str, names: List[str]) -> int:
    """Index of the earliest whole-word match of any name, or -1."""
    hay = norm(text)
    hits = []
    for name in names:
        words = norm(name).split()
        if words:
            m = re.search(r"(?<!\w)" + r"[\s\-]+".join(map(re.escape, words)) + r"(?!\w)", hay)
            if m:
                hits.append(m.start())
    return min(hits, default=-1)


def domain(url: str) -> str:
    host = urlparse(url if "//" in url else "//" + url).netloc.lower().split("@")[-1].split(":")[0]
    return host[4:] if host.startswith("www.") else host


def same_site(url: str, site: str) -> bool:
    a, b = domain(url), domain(site)
    return bool(b) and (a == b or a.endswith("." + b))


def names_of(entity: Dict[str, Any]) -> List[str]:
    return [entity["name"], *(entity.get("aliases") or [])]


def is_branded(prompt: str, cfg: Dict[str, Any]) -> bool:
    return find_name(prompt, names_of(cfg)) >= 0


def score_answer(row: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    text = row.get("answer") or ""
    places = {c["name"]: find_name(text, names_of(c)) for c in cfg.get("competitors") or []}
    competitors = [n for n, p in sorted(places.items(), key=lambda kv: kv[1]) if p >= 0]
    own = find_name(text, names_of(cfg))
    rank = 1 + sum(1 for p in places.values() if 0 <= p < own) if own >= 0 else None
    cited = any(same_site(u, cfg.get("website") or "") for u in row.get("sources") or [])
    points = (60 + POSITION_POINTS.get(rank, 0) if rank else 0) + (15 if cited else 0)
    return {
        "prompt_id": row["prompt_id"], "prompt": row["prompt"], "engine": row["engine"],
        "mentioned": own >= 0, "rank": rank, "cited": cited, "points": points,
        "competitors": competitors, "sources": row.get("sources") or [],
    }


def _mean(values: List[float]) -> Optional[float]:
    return round(sum(values) / len(values), 1) if values else None


def score_run(rows: List[Dict[str, Any]], cfg: Dict[str, Any]) -> Dict[str, Any]:
    good = [r for r in rows if not r.get("error") and (r.get("answer") or "").strip()]
    scored = [score_answer(r, cfg) for r in good if not is_branded(r["prompt"], cfg)]
    engines = {}
    for name in sorted({r["engine"] for r in rows}):
        mine = [s for s in scored if s["engine"] == name]
        engines[name] = {
            "score": _mean([s["points"] for s in mine]),
            "answers": len(mine),
            "failed": sum(1 for r in rows if r["engine"] == name and (r.get("error") or not (r.get("answer") or "").strip())),
            "mentioned": sum(s["mentioned"] for s in mine),
            "cited": sum(s["cited"] for s in mine),
        }
    total = len(scored)
    share = [{"name": cfg["name"], "is_client": True, "mentions": sum(s["mentioned"] for s in scored)}]
    share += [
        {"name": c["name"], "is_client": False, "mentions": sum(c["name"] in s["competitors"] for s in scored)}
        for c in cfg.get("competitors") or []
    ]
    for s in share:
        s["pct"] = round(100 * s["mentions"] / total) if total else None
    cited = Counter(d for s in scored for d in {domain(u) for u in s["sources"]} if d)
    return {
        "score": _mean([e["score"] for e in engines.values() if e["score"] is not None]),
        "answers_scored": total,
        "engines": engines,
        "share": sorted(share, key=lambda s: -s["mentions"]),
        "top_sources": cited.most_common(10),
        "answers": scored,
        "fact_check": [{"engine": r["engine"], "prompt": r["prompt"], "answer": r["answer"]} for r in good if is_branded(r["prompt"], cfg)],
    }


def compare(current: Dict[str, Any], previous: Dict[str, Any]) -> Dict[str, Any]:
    """Compare only the engine + question pairs present in both runs, so the change is like for like."""
    def index(run: Dict[str, Any]) -> Dict[tuple, Dict[str, Any]]:
        return {(a["engine"], a["prompt"]): a for a in run["answers"]}

    now, before = index(current), index(previous)
    shared = sorted(set(now) & set(before))

    def overall(idx: Dict[tuple, Dict[str, Any]]) -> Optional[float]:
        per = [_mean([idx[k]["points"] for k in shared if k[0] == e]) for e in sorted({k[0] for k in shared})]
        return _mean([p for p in per if p is not None])

    a, b = overall(now), overall(before)
    return {
        "shared_answers": len(shared),
        "change": round(a - b, 1) if a is not None and b is not None else None,
        "gained": [k for k in shared if now[k]["mentioned"] and not before[k]["mentioned"]],
        "lost": [k for k in shared if before[k]["mentioned"] and not now[k]["mentioned"]],
    }
