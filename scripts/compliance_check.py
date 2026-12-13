#!/usr/bin/env python3
"""Deterministic Ad/Copy Compliance & Placeholder URL Guard (`scripts/compliance_check.py`).

Round-2 Guarantees (#6, #7):
- Category-aware rule packs (`allowed` / `needs_evidence` / `banned`) with safer alternatives.
- Blocks unsubstantiated claims like 'clinical-grade' and 'Dermatologically Tested' unless a
  human-signed Approved waiver exists in `ops/approvals.csv` (AI agents cannot self-waive!).
- Optional SKU cross-check against `brand/products.json` (`check_sku_claims`).
- Blocks placeholder URLs (`example-brand.com`, `your-store.myshopify.com`, etc.) and tokens.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RULES_PATH = ROOT / "brand" / "compliance_rules.json"
DEFAULT_APPROVALS_CSV = ROOT / "ops" / "approvals.csv"
DEFAULT_PRODUCTS_JSON = ROOT / "brand" / "products.json"
DEFAULT_TOKENS_JSON = ROOT / "brand" / "brand_tokens.json"


class ComplianceError(ValueError):
    """Raised when copy or URLs violate deterministic compliance or placeholder guards."""


def _as_str_list(items: Union[str, Iterable[str], None]) -> List[str]:
    if items is None:
        return []
    if isinstance(items, str):
        return [items]
    return [str(x) for x in items if x is not None]


def load_compliance_rules(rules_path: Path = DEFAULT_RULES_PATH) -> Dict[str, Any]:
    if rules_path.exists():
        return json.loads(rules_path.read_text(encoding="utf-8"))
    return {
        "default_category": "",
        "universal_needs_evidence": [],
        "categories": {},
        "forbidden_regexes": [],
        "banned_phrases": [],
        "placeholder_domains": ["example-brand.com", "example.com", "your-store.myshopify.com", "localhost", "127.0.0.1"],
        "placeholder_tokens": ["Hero Product A", "Daily Essential B", "Your Brand"],
    }


def resolve_brand_category(rules: Dict[str, Any], category: str = "") -> str:
    """Resolve explicit compliance category from CLI -> brand_tokens.json. NEVER silently defaults to skincare."""
    if (category or "").strip():
        return category.strip()
    if DEFAULT_TOKENS_JSON.exists():
        try:
            tok = json.loads(DEFAULT_TOKENS_JSON.read_text(encoding="utf-8"))
            comp = tok.get("compliance") or {}
            cat = str(comp.get("category") or tok.get("compliance_category") or "").strip()
            if cat:
                return cat
        except Exception:
            pass
    return str(rules.get("default_category") or "").strip()


def verify_human_waiver(waiver_approval_id: str, approvals_csv: Path = DEFAULT_APPROVALS_CSV) -> bool:
    """Return True ONLY if `waiver_approval_id` has an explicit human-signed `Approve` row in `ops/approvals.csv`."""
    aid = (waiver_approval_id or "").strip()
    if not aid or not approvals_csv.exists():
        return False
    with approvals_csv.open("r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("id", "").strip() == aid:
                status = (row.get("status") or "").strip().lower()
                decided_by = (row.get("decided_by") or "").strip().lower()
                if status in {"approve", "approved"} and decided_by and decided_by not in {"owner", "ai", "agent", "bot", "system"}:
                    return True
    return False


def check_copy_compliance(
    texts: Union[str, Iterable[str]],
    rules_path: Path = DEFAULT_RULES_PATH,
    category: str = "",
) -> List[Dict[str, str]]:
    """Return violations across universal banned rules, universal needs_evidence rules, and explicit category pack (no silent skincare default)."""
    rules = load_compliance_rules(rules_path)
    cat_key = resolve_brand_category(rules, category)
    cat_pack = (rules.get("categories") or {}).get(cat_key) or {} if cat_key else {}
    verified_claims = {c.strip().lower() for c in (rules.get("brand_verified_claims") or []) if c.strip()}
    needs_evidence_rules = list(rules.get("universal_needs_evidence", [])) + list(cat_pack.get("needs_evidence", []))
    violations: List[Dict[str, str]] = []

    for raw in _as_str_list(texts):
        txt = (raw or "").strip()
        if not txt:
            continue
        for item in rules.get("forbidden_regexes", []):
            pat = item.get("pattern", "")
            if pat and re.search(pat, txt, flags=re.IGNORECASE):
                violations.append(
                    {
                        "tier": "banned",
                        "id": item.get("id", "REGEX_RULE"),
                        "reason": item.get("reason", "Matched forbidden compliance pattern"),
                        "safer_alternative": item.get("safer_alternative", ""),
                        "snippet": txt[:140],
                    }
                )
        for item in needs_evidence_rules:
            pat = item.get("pattern", "")
            if pat:
                m = re.search(pat, txt, flags=re.IGNORECASE)
                if m and m.group(0).strip().lower() not in verified_claims:
                    violations.append(
                        {
                            "tier": "needs_evidence",
                            "id": item.get("id", "NEEDS_EVIDENCE"),
                            "reason": item.get("reason", "Claim requires documented evidence"),
                            "safer_alternative": item.get("safer_alternative", ""),
                            "snippet": txt[:140],
                        }
                    )
        low = txt.lower()
        for phrase in rules.get("banned_phrases", []):
            p_clean = (phrase or "").strip()
            if p_clean and p_clean.lower() in low:
                violations.append(
                    {
                        "tier": "banned",
                        "id": "BANNED_PHRASE",
                        "reason": f"Contains banned phrase: '{p_clean}'",
                        "safer_alternative": "",
                        "snippet": txt[:140],
                    }
                )
    return violations


def check_sku_claims(
    texts: Union[str, Iterable[str]],
    sku_id: str,
    products_path: Path = DEFAULT_PRODUCTS_JSON,
) -> List[Dict[str, str]]:
    """Cross-check specific ingredient/attribute claims against the SKU's actual description & tags."""
    if not sku_id or not products_path.exists():
        return []
    try:
        pdata = json.loads(products_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    sku = next((p for p in pdata.get("products", []) if str(p.get("handle") or "") == sku_id or str(p.get("id") or "") == sku_id), None)
    if not sku:
        return []
    sku_blob = (str(sku.get("title") or "") + " " + str(sku.get("description") or "") + " " + " ".join(sku.get("tags") or [])).lower()
    checks = [
        ("vegan", r"\b100%\s+vegan\b|\bcertified\s+vegan\b", "needs_evidence"),
        ("organic", r"\bcertified\s+organic\b|\b100%\s+organic\b", "needs_evidence"),
        ("spf", r"\bspf\s*\d+\b", "needs_evidence"),
        ("sulfate-free", r"\bsulph?ate[\s\-]+free\b", "advisory"),
        ("paraben-free", r"\bparaben[\s\-]+free\b", "advisory"),
        ("cruelty-free", r"\bcruelty[\s\-]+free\b", "advisory"),
        ("gluten-free", r"\bgluten[\s\-]+free\b", "advisory"),
        ("fragrance-free", r"\bfragrance[\s\-]+free\b", "advisory"),
    ]
    issues: List[Dict[str, str]] = []
    for raw in _as_str_list(texts):
        for attr, pat, tier in checks:
            if re.search(pat, raw or "", flags=re.IGNORECASE) and attr not in sku_blob and attr.replace("-", " ") not in sku_blob:
                issues.append(
                    {
                        "tier": tier,
                        "id": f"SKU_MISMATCH_{attr.upper().replace('-', '_')}",
                        "reason": f"Copy claims '{attr}' but SKU '{sku_id}' description/tags in brand/products.json do not mention '{attr}'.",
                        "safer_alternative": f"Verify '{attr}' on SKU packaging before claiming it.",
                        "snippet": (raw or "")[:140],
                    }
                )
    return issues


def assert_copy_compliant(
    texts: Union[str, Iterable[str]],
    context: str = "content",
    *,
    category: str = "",
    sku_id: str = "",
    require_category: bool = False,
    waiver_approval_id: str = "",
    approvals_csv: Path = DEFAULT_APPROVALS_CSV,
) -> Dict[str, Any]:
    """Enforce deterministic compliance. Waivers require a human-signed approval ID in ops/approvals.csv."""
    rules = load_compliance_rules()
    resolved_cat = resolve_brand_category(rules, category)
    if require_category and not resolved_cat:
        raise ComplianceError(
            f"Compliance category is required for {context} (no silent 'skincare_haircare' default). "
            "Set your industry category during onboarding (onboard_brand.py --compliance-category <cat>) or pass --category."
        )
    all_issues = check_copy_compliance(texts, category=resolved_cat)
    if sku_id and sku_id.lower() not in {"brand-awareness", "general", "brand"}:
        all_issues.extend(check_sku_claims(texts, sku_id))
    advisories = [v for v in all_issues if v.get("tier") == "advisory"]
    violations = [v for v in all_issues if v.get("tier") != "advisory"]
    if not violations:
        return {"ok": True, "waived": False, "violations": [], "advisories": advisories}

    has_banned = any(v.get("tier") == "banned" for v in violations)
    if not has_banned and waiver_approval_id and verify_human_waiver(waiver_approval_id, approvals_csv=approvals_csv):
        print(f"[HUMAN COMPLIANCE WAIVER] Proceeding on {context} under human-approved record '{waiver_approval_id}'.")
        return {"ok": True, "waived": True, "waiver_approval_id": waiver_approval_id, "violations": violations, "advisories": advisories}

    details = "; ".join(
        f"[{v['tier'].upper()}:{v['id']}] {v['reason']}"
        + (f" (try: '{v['safer_alternative']}')" if v.get("safer_alternative") else "")
        for v in violations
    )
    raise ComplianceError(
        f"Compliance check failed for {context}: {details}. "
        "Edit the copy to comply with brand/COMPLIANCE.md, or log a human-approved waiver in ops/approvals.csv for needs_evidence claims."
    )


def check_urls_not_placeholder(
    urls: Union[str, Iterable[str]],
    rules_path: Path = DEFAULT_RULES_PATH,
    require_https: bool = True,
) -> List[str]:
    rules = load_compliance_rules(rules_path)
    bad_domains = tuple(d.lower() for d in rules.get("placeholder_domains", []))
    errors: List[str] = []
    for raw in _as_str_list(urls):
        u = (raw or "").strip()
        if not u:
            continue
        if "<" in u or ">" in u or "YOUR_" in u.upper():
            errors.append(f"Unresolved template placeholder in URL: '{u}'")
            continue
        parsed = urlparse(u)
        if require_https and parsed.scheme.lower() != "https":
            errors.append(f"URL must use https:// for live campaigns/messages: '{u}'")
            continue
        host = (parsed.hostname or "").lower()
        if not host or "." not in host:
            errors.append(f"Invalid hostname in URL: '{u}'")
            continue
        if any(host == bd or host.endswith("." + bd) for bd in bad_domains):
            errors.append(
                f"Placeholder domain '{host}' in URL '{u}' — update brand/products.json or pass your real store URL."
            )
    return errors


def check_placeholder_tokens(texts: Union[str, Iterable[str]], rules_path: Path = DEFAULT_RULES_PATH) -> List[str]:
    rules = load_compliance_rules(rules_path)
    errors: List[str] = []
    tokens = [t for t in rules.get("placeholder_tokens", []) if t]
    for raw in _as_str_list(texts):
        txt = raw or ""
        for tok in tokens:
            if tok.lower() in txt.lower():
                errors.append(f"Placeholder text '{tok}' detected in live payload: '{txt[:100]}'")
    return errors


def check_placeholder_value(
    value: str,
    *,
    field_name: str = "value",
    expect_url: bool = False,
    require_https: bool = True,
) -> List[str]:
    if expect_url:
        return [f"{field_name}: {e}" for e in check_urls_not_placeholder([value], require_https=require_https)]
    return [f"{field_name}: {e}" for e in check_placeholder_tokens([value])]


def assert_not_placeholder(
    value: Union[str, Iterable[str], None] = None,
    *,
    urls: Union[str, Iterable[str]] = (),
    texts: Union[str, Iterable[str]] = (),
    field_name: str = "",
    expect_url: bool = False,
    context: str = "live payload",
    require_https: bool = True,
) -> None:
    url_list = _as_str_list(urls)
    txt_list = _as_str_list(texts)
    if value is not None:
        if expect_url:
            url_list.extend(_as_str_list(value))
        else:
            txt_list.extend(_as_str_list(value))
    ctx = f"{context} ({field_name})" if field_name else context
    errs = check_urls_not_placeholder(url_list, require_https=require_https) + check_placeholder_tokens(txt_list)
    if errs:
        raise ComplianceError(f"Placeholder guard blocked {ctx}: " + " | ".join(errs))


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate copy compliance and URLs against brand/compliance_rules.json")
    parser.add_argument("--text", action="append", default=[])
    parser.add_argument("--url", action="append", default=[])
    parser.add_argument("--category", default="")
    parser.add_argument("--sku-id", default="")
    parser.add_argument("--check-placeholders", action="store_true")
    args = parser.parse_args()

    violations = check_copy_compliance(args.text, category=args.category)
    if args.sku_id:
        violations.extend(check_sku_claims(args.text, args.sku_id))
    url_errors = check_urls_not_placeholder(args.url)
    tok_errors = check_placeholder_tokens(args.text) if args.check_placeholders else []
    ok = not (violations or url_errors or tok_errors)
    print(json.dumps({"ok": ok, "compliance_violations": violations, "url_errors": url_errors, "placeholder_errors": tok_errors}, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
