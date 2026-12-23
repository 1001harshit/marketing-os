#!/usr/bin/env python3
"""Create a separate workspace for one client: `python scripts/new_client.py <slug>`.

Makes clients/<slug>/ with its own brand/, ops/, outputs/ and .env. Run everything for that client
through scripts/client.sh, which shows the container only that client's folders.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADER_ONLY = ["ops/approvals.csv", "ops/backlog.csv", "ops/red_flags.csv", "outputs/outputs_registry.csv"]


def create(slug: str, root: Path = ROOT) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", slug):
        raise SystemExit("Use a short lowercase name with hyphens, such as smile-dental.")
    dest = root / "clients" / slug
    if dest.exists():
        raise SystemExit(f"clients/{slug} already exists. Nothing was changed.")
    # Private customer files, client configs and previous outputs must never be copied across.
    skip = shutil.ignore_patterns("*live*.csv", "*customer*.csv", "opt_out_suppression.csv", "aeo.json", "aeo_prompts.json", "gbp.json", "local", "__pycache__", "hq.html")
    shutil.copytree(root / "brand", dest / "brand", ignore=skip)
    shutil.copytree(root / "ops", dest / "ops", ignore=skip)
    (dest / "outputs").mkdir()
    for rel in HEADER_ONLY:
        header = (root / rel).read_text(encoding="utf-8").splitlines()[0]
        (dest / rel).write_text(header + "\n", encoding="utf-8")
    (dest / "ops" / "feedback_queue.jsonl").write_text("", encoding="utf-8")
    (dest / "brand" / "inputs" / "local").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / ".env.example", dest / ".env")
    for name in ("aeo", "gbp"):
        shutil.copyfile(root / "brand" / f"{name}.example.json", dest / "brand" / f"{name}.json")
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    slug = ap.parse_args().slug
    create(slug)
    print(f"Created clients/{slug}. Next: fill in brand/aeo.json and brand/gbp.json there (they hold example data), and add keys to its .env yourself.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
