"""Build ready-to-install files from the facts in brand/aeo.json. Nothing is invented: empty facts are left out."""
from __future__ import annotations

import json
from typing import Any, Dict


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        out = {k: _clean(v) for k, v in value.items()}
        out = {k: v for k, v in out.items() if v not in ("", None, [], {})}
        return out if set(out) - {"@type"} else {}
    if isinstance(value, list):
        return [v for v in map(_clean, value) if v not in ("", None, [], {})]
    return value


def business_schema(cfg: Dict[str, Any]) -> Dict[str, Any]:
    # Ratings are left out on purpose: Google does not allow a business to mark up its own reviews for stars.
    addr = cfg.get("address") or {}
    return _clean({
        "@context": "https://schema.org", "@type": cfg.get("schema_type") or "LocalBusiness",
        "name": cfg["name"], "url": cfg.get("website"), "telephone": cfg.get("phone"), "description": cfg.get("description"),
        "address": {"@type": "PostalAddress", "streetAddress": addr.get("street"), "addressLocality": cfg.get("city"),
                    "addressRegion": cfg.get("region"), "postalCode": addr.get("postal_code"), "addressCountry": cfg.get("country")},
        "openingHours": cfg.get("opening_hours"), "priceRange": cfg.get("price_range"),
        "areaServed": cfg.get("areas"), "sameAs": cfg.get("profiles"),
        "makesOffer": [{"@type": "Offer", "itemOffered": {"@type": "Service", "name": s}} for s in cfg.get("services") or []],
    })


def faq_schema(cfg: Dict[str, Any]) -> Dict[str, Any]:
    faqs = [f for f in cfg.get("faqs") or [] if f.get("q") and f.get("a")]
    return {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": f["q"], "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in faqs]} if faqs else {}


def script_tag(data: Dict[str, Any]) -> str:
    return '<script type="application/ld+json">\n' + json.dumps(data, ensure_ascii=False, indent=2).replace("<", "\\u003c") + "\n</script>\n"


def llms_txt(cfg: Dict[str, Any]) -> str:
    lines = [f"# {cfg['name']}", ""]
    if cfg.get("description"):
        lines += [f"> {cfg['description']}", ""]
    street = (cfg.get("address") or {}).get("street")
    facts = [("Address", ", ".join(x for x in (street, cfg.get("city"), cfg.get("region")) if x)), ("Phone", cfg.get("phone")),
             ("Website", cfg.get("website")), ("Hours", "; ".join(cfg.get("opening_hours") or [])), ("Areas served", ", ".join(cfg.get("areas") or []))]
    lines += [f"- {k}: {v}" for k, v in facts if v]
    if cfg.get("services"):
        lines += ["", "## Services", "", *(f"- {s}" for s in cfg["services"])]
    faqs = [f for f in cfg.get("faqs") or [] if f.get("q") and f.get("a")]
    if faqs:
        lines += ["", "## Common questions", ""]
        for f in faqs:
            lines += [f"### {f['q']}", "", f["a"], ""]
    return "\n".join(lines).rstrip() + "\n"


def build(cfg: Dict[str, Any]) -> Dict[str, str]:
    files = {"llms.txt": llms_txt(cfg), "local-business-schema.html": script_tag(business_schema(cfg))}
    faq = faq_schema(cfg)
    if faq:
        files["faq-schema.html"] = script_tag(faq)
    return files
