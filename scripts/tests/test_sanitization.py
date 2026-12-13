#!/usr/bin/env python3
"""Generic Secret & Personal-Data Audit (`scripts/tests/test_sanitization.py`).

Verifies that:
1. `.env` is listed in `.gitignore` and is NOT tracked by Git (while allowing a local untracked `.env` on user machines).
2. No personal OS user paths, real email addresses, or live API keys/tokens exist in repository files.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent.parent

TEXT_EXTS = {
    ".md", ".py", ".json", ".jsonl", ".csv", ".txt", ".html", ".svg",
    ".yml", ".yaml", ".ps1", ".sh", ".mjs", ".js", ".css", ".example",
}

FORBIDDEN_PATTERNS = [
    (r"C:[\\/]Users[\\/][A-Za-z0-9._\-]+", "Personal Windows user path"),
    (r"/Users/[A-Za-z0-9._\-]+", "Personal macOS user path"),
    (r"EAAG[A-Za-z0-9]{20,}", "Possible live Meta access token"),
    (r"shpat_[A-Za-z0-9]{20,}", "Possible live Shopify Admin token"),
    (r"apify_api_[A-Za-z0-9]{25,}", "Possible live Apify API token"),
    (r"AIza[0-9A-Za-z\-_]{35}", "Possible live Google API key"),
    (r"sk-[A-Za-z0-9]{20,}", "Possible live OpenAI/Anthropic key"),
    (r"ghp_[A-Za-z0-9]{20,}", "Possible live GitHub PAT"),
    (r"\+91[\s\-]?[6-9]\d{9}", "Possible real mobile number"),
]

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
ALLOWED_EMAIL_DOMAINS = (
    "example.com", "example-brand.com", "yourbrand.com", "your-brand.com",
    "acme.example", "domain.com", "company.com", "users.noreply.github.com",
)


def is_env_git_tracked(root: Path) -> bool:
    """Return True ONLY if .env is tracked in the Git index."""
    if not (root / ".git").exists():
        return False
    try:
        res = subprocess.run(
            ["git", "ls-files", "--error-unmatch", ".env"],
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
        )
        return res.returncode == 0
    except FileNotFoundError:
        return False


def list_scannable_files(root: Path) -> List[Path]:
    """List tracked + non-ignored files via Git when available, else walk while skipping gitignored local files."""
    if (root / ".git").exists():
        try:
            res = subprocess.run(
                ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                cwd=str(root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10,
            )
            if res.returncode == 0:
                paths = []
                for line in res.stdout.splitlines():
                    rel = line.strip()
                    if rel:
                        p = root / rel
                        if p.is_file():
                            paths.append(p)
                return paths
        except FileNotFoundError:
            pass

    out: List[Path] = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = str(p.relative_to(root)).replace("\\", "/")
        if (
            rel == ".env"
            or rel.startswith((".git/", "scratch/", ".claude/", "__pycache__/"))
            or "/__pycache__/" in rel
            or rel == ".agents/mcp_config.json"
        ):
            continue
        out.append(p)
    return out


def main() -> int:
    failures = []

    gitignore_path = ROOT / ".gitignore"
    if not gitignore_path.exists() or ".env" not in gitignore_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        failures.append("CRITICAL: .env is missing from .gitignore!")

    if is_env_git_tracked(ROOT):
        failures.append("CRITICAL: .env is tracked by Git! Run 'git rm --cached .env' before pushing.")

    scanned = 0
    for p in list_scannable_files(ROOT):
        rel = str(p.relative_to(ROOT)).replace("\\", "/")
        if rel in {"scripts/tests/test_sanitization.py", "scripts/tests/test_money_and_safety.py"}:
            continue
        if p.suffix.lower() not in TEXT_EXTS and p.name not in {"Dockerfile", "LICENSE"}:
            continue
        scanned += 1
        text = p.read_text(encoding="utf-8", errors="ignore")
        for pat, label in FORBIDDEN_PATTERNS:
            if re.search(pat, text, flags=re.IGNORECASE):
                failures.append(f"{rel}: matched [{label}] ({pat})")
        if not rel.startswith((".agents/skills/hallmark/", "engines/video/effects/fonts/")):
            for em in EMAIL_RE.findall(text):
                dom = em.split("@", 1)[1].lower()
                if not any(dom == a or dom.endswith("." + a) for a in ALLOWED_EMAIL_DOMAINS):
                    failures.append(f"{rel}: unexpected email address '{em}'")

    if failures:
        print("SECRET & PII AUDIT FAILED:")
        for f in failures:
            print("  -", f)
        return 1
    print(f"[OK] Secret & PII audit passed across {scanned} non-ignored repository files.")
    return 0


def test_sanitization_and_zero_secrets() -> None:
    """Pytest-collectable entry point verifying zero secrets, PII, or git-tracked .env (#13)."""
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
