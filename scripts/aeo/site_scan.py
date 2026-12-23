"""Read-only check of a business website: can AI crawlers reach it, and can they read the basics?"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from typing import Any, Dict, List
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

from http_client import request_with_retry

USER_AGENT = "Mozilla/5.0 (compatible; VisibilityAudit/1.0)"
# Crawlers that decide whether a site can appear in AI answers. Training-only bots are not scored.
SEARCH_BOTS = {
    "OAI-SearchBot": "ChatGPT search", "ChatGPT-User": "ChatGPT browsing", "PerplexityBot": "Perplexity",
    "Claude-SearchBot": "Claude search", "Googlebot": "Google Search and AI Overviews", "Bingbot": "Bing and Copilot",
}
NOT_BUSINESS = {"WebSite", "WebPage", "Organization", "BreadcrumbList", "ImageObject", "SearchAction", "FAQPage"}


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = self.description = self.robots = ""
        self.h1 = 0
        self.text: List[str] = []
        self.jsonld: List[str] = []
        self._stack: List[str] = []
        self._ld = False

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "meta":
            name = a.get("name", "").lower()
            if name == "description":
                self.description = a.get("content", "")
            elif name == "robots":
                self.robots = a.get("content", "").lower()
        elif tag == "h1":
            self.h1 += 1
        if tag in ("script", "style", "noscript", "title"):
            self._stack.append(tag)
            self._ld = tag == "script" and a.get("type", "").lower() == "application/ld+json"
            if self._ld:
                self.jsonld.append("")

    def handle_endtag(self, tag):
        if self._stack and self._stack[-1] == tag:
            self._stack.pop()
            self._ld = False

    def handle_data(self, data):
        inside = self._stack[-1] if self._stack else ""
        if self._ld:
            self.jsonld[-1] += data
        elif inside == "title":
            self.title += data
        elif not inside and data.strip():
            self.text.append(data.strip())


def _nodes(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, list):
        return [n for v in value for n in _nodes(v)]
    if isinstance(value, dict):
        return [value, *(n for v in value.values() for n in _nodes(v))]
    return []


def schema_nodes(blocks: List[str]) -> List[Dict[str, Any]]:
    out = []
    for raw in blocks:
        try:
            out += _nodes(json.loads(raw))
        except ValueError:
            continue
    return out


def _types(node: Dict[str, Any]) -> List[str]:
    t = node.get("@type") or []
    return [str(x) for x in (t if isinstance(t, list) else [t])]


def digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def _get(url: str):
    return request_with_retry("GET", url, headers={"User-Agent": USER_AGENT}, timeout=20, max_attempts=2)


def scan(cfg: Dict[str, Any], fetch=_get) -> Dict[str, Any]:
    site = (cfg.get("website") or "").strip()
    if not site:
        return {"ok": False, "error": "No website in brand/aeo.json", "checks": []}
    site = site if "://" in site else "https://" + site
    try:
        home = fetch(site)
    except Exception as exc:  # noqa: BLE001 - any fetch failure means the scan could not run
        return {"ok": False, "error": f"Could not open {site}: {type(exc).__name__}", "checks": []}
    if home.status_code >= 400:
        return {"ok": False, "error": f"{site} returned HTTP {home.status_code} to the audit. Check it by hand; it may block bots.", "checks": []}

    page = _Page()
    page.feed(home.text)
    checks: List[Dict[str, Any]] = []

    def add(name: str, passed: Any, fix: str, detail: str = "") -> None:
        checks.append({"name": name, "status": "unknown" if passed is None else "pass" if passed else "fail", "fix": fix, "detail": detail})

    blocked: Any = None
    robots_text = ""
    try:
        r = fetch(urljoin(home.url, "/robots.txt"))
        if r.status_code < 400:
            robots_text = r.text
            rp = RobotFileParser()
            rp.parse(robots_text.splitlines())
            blocked = [f"{b} ({why})" for b, why in SEARCH_BOTS.items() if not rp.can_fetch(b, home.url)]
        elif r.status_code in (404, 410):
            blocked = []
    except Exception:  # noqa: BLE001
        pass
    add("AI search crawlers are allowed", None if blocked is None else not blocked, "Allow these crawlers in robots.txt.", ", ".join(blocked or []))
    add("Page can be indexed", "noindex" not in page.robots, "Remove the noindex tag from the home page.")
    add("Uses HTTPS", home.url.startswith("https://"), "Move the site to HTTPS.")

    text = " ".join(page.text)
    words = len(text.split())
    add("Text is readable without JavaScript", words >= 150, "Serve the main text in the page's HTML.", f"{words} words in the raw HTML")
    add("Title and description set", bool(page.title.strip() and page.description.strip()), "Write a title and description naming the service and city.")
    add("One main heading", page.h1 == 1, "Use a single H1 that names the service and city.", f"{page.h1} found")
    city = cfg.get("city") or ""
    add("City is mentioned", bool(city) and city.casefold() in text.casefold() if city else None, "Name the city and areas served on the home page.")

    nodes = schema_nodes(page.jsonld)
    all_types = {t for n in nodes for t in _types(n)}
    has_local = any((n.get("address") or n.get("telephone")) and set(_types(n)) - NOT_BUSINESS - {"PostalAddress", "ContactPoint"} for n in nodes)
    add("Local business schema", has_local, "Add the generated local-business JSON-LD to the site.", ", ".join(sorted(all_types))[:160])
    phone = digits(cfg.get("phone") or "")[-9:]
    phones = digits(home.text)
    add("Phone number matches our records", (phone in phones) if phone else None, "Show the same phone number as the Google Business Profile.")
    sitemap: Any = "sitemap:" in robots_text.lower()
    if not sitemap:
        try:
            sitemap = fetch(urljoin(home.url, "/sitemap.xml")).status_code < 400
        except Exception:  # noqa: BLE001
            sitemap = None
    add("Sitemap found", sitemap, "Publish a sitemap and list it in robots.txt.")
    known = [c for c in checks if c["status"] != "unknown"]
    return {"ok": True, "url": home.url, "checks": checks, "passed": sum(c["status"] == "pass" for c in known), "total": len(known)}
