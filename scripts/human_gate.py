#!/usr/bin/env python3
"""Chat-Native Single-Item Human Approval Gate (`scripts/human_gate.py`).

Allows founders to approve live actions directly from chat via their AI tool's
own permission prompt ("always ask" on live commands — see `.claude/settings.json`),
while preventing bait-and-switch edits, stale approvals, or bulk accidental sends:

1. Every live action (`send-approved`, `publish-approved`, `--confirm-live`, remote MCP writes)
   must target ONE exact item ID (no `--all-pending` batch bypass).
2. Caller must supply `--content-hash <12-char sha256>` matching the staged item's
   exact current payload (computed by `compute_content_hash()`).
3. Staged/approved timestamp must be fresh (`<= 30 minutes` by default).
4. Also supports verified Local HQ browser approval (`127.0.0.1:8765/api/verify-approval`)
   or interactive TTY confirmation (`APPROVE <item_id>`).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, Optional

DEFAULT_APPROVAL_TTL_MINUTES = 20


class HumanApprovalRequiredError(PermissionError):
    """Raised when a live T4 action lacks valid single-item approval, matching hash, or fresh timestamp."""


def compute_content_hash(payload: Any) -> str:
    """Return deterministic 12-char SHA-256 fingerprint of a message, post, or ad payload."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _parse_iso_utc(ts_str: str) -> Optional[datetime]:
    raw = (ts_str or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S UTC", "%Y-%m-%d %H:%M UTC", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def verify_via_live_hq(target_id: str, hq_url: str = "") -> bool:
    """Ask the running Local HQ server (`127.0.0.1:8765`) whether a human approved `target_id` in browser.

    Refuses non-loopback URLs (never honors untrusted BRAND_HQ_URL overrides).
    """
    base = (hq_url or "http://127.0.0.1:8765").rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return False
    url = f"{base}/api/verify-approval?target={urllib.parse.quote(target_id)}"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                return bool(data.get("verified") is True and data.get("target") == target_id)
    except Exception:
        return False
    return False


def require_single_item_approval(
    target_id: str,
    action_label: str,
    *,
    expected_hash: str,
    provided_hash: str = "",
    approved_at: str = "",
    staged_or_approved_at: str = "",
    max_age_minutes: int = DEFAULT_APPROVAL_TTL_MINUTES,
    hq_url: str = "",
) -> str:
    """Enforce single-item, hash-locked, time-bounded human approval (chat-native, HQ browser, or TTY).

    - Rejects comma-separated multi-item IDs.
    - Requires `provided_hash == expected_hash` (NEVER prints expected_hash in error messages).
    - Always requires a valid, non-expired `approved_at` (or `staged_or_approved_at`) timestamp within `max_age_minutes`.
    """
    target_clean = (target_id or "").strip()
    if not target_clean or "," in target_clean:
        raise HumanApprovalRequiredError(
            f"Single-item approval required for {action_label}: pass exactly ONE item ID (got '{target_id}')."
        )

    prov = (provided_hash or "").strip().lower()
    exp = (expected_hash or "").strip().lower()
    if not exp:
        raise HumanApprovalRequiredError(f"Internal error: missing expected content hash for '{target_clean}'.")
    if not prov or prov != exp:
        raise HumanApprovalRequiredError(
            f"Content hash mismatch for '{target_clean}' ({action_label}). "
            f"Preview the exact staged item in chat first and pass the matching --content-hash."
        )

    ts_raw = (approved_at or staged_or_approved_at or "").strip()
    if not ts_raw:
        raise HumanApprovalRequiredError(
            f"Missing approval/staging timestamp for '{target_clean}' ({action_label}). Re-stage or re-approve before executing live."
        )
    ts_dt = _parse_iso_utc(ts_raw)
    if ts_dt is None:
        raise HumanApprovalRequiredError(
            f"Unparseable approval/staging timestamp '{ts_raw}' for '{target_clean}'. Re-stage or re-approve."
        )
    age_min = (datetime.now(timezone.utc) - ts_dt).total_seconds() / 60.0
    if age_min > max_age_minutes:
        raise HumanApprovalRequiredError(
            f"Approval expired for '{target_clean}' ({age_min:.1f} min old > {max_age_minutes} min TTL). "
            f"Re-preview and re-approve before executing live."
        )

    if verify_via_live_hq(target_clean, hq_url=hq_url):
        return "HQ_BROWSER_VERIFIED"

    if sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty():
        expected_phrase = f"APPROVE {target_clean}"
        sys.stdout.write(
            f"\n[HUMAN T4 GATE] Confirm {action_label} for '{target_clean}'.\n"
            f"Type '{expected_phrase}' to proceed (anything else aborts): "
        )
        sys.stdout.flush()
        typed = sys.stdin.readline().strip()
        if typed != expected_phrase:
            raise HumanApprovalRequiredError(f"Aborted: confirmation did not match '{expected_phrase}'.")
        return "TTY_INTERACTIVE_VERIFIED"

    # Chat-native approval path: AI tool permission prompt ("always ask" in .claude/settings.json / Antigravity / Codex)
    # gated the command execution itself, and exact item ID + content hash + TTL verified above.
    return "CHAT_HASH_VERIFIED"


def require_human_approval(target_id: str, action_label: str, hq_url: str = "") -> str:
    """Legacy out-of-band check (requires HQ browser or TTY; use require_single_item_approval for chat-native flows)."""
    target_clean = (target_id or "").strip()
    if not target_clean or "," in target_clean:
        raise HumanApprovalRequiredError(f"Single target ID required for {action_label} (got '{target_id}').")

    if verify_via_live_hq(target_clean, hq_url=hq_url):
        return "HQ_BROWSER_VERIFIED"

    if not (sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty()):
        raise HumanApprovalRequiredError(
            f"HUMAN GATE BLOCKED ({action_label} for '{target_clean}'): "
            f"Pass --content-hash for chat-native approval, approve in Local HQ (http://127.0.0.1:8765), "
            f"or run in an interactive terminal (`docker run -it ...`)."
        )

    expected = f"APPROVE {target_clean}"
    sys.stdout.write(
        f"\n[HUMAN T4 GATE] Confirm {action_label} for '{target_clean}'.\n"
        f"Type '{expected}' to proceed (anything else aborts): "
    )
    sys.stdout.flush()
    typed = sys.stdin.readline().strip()
    if typed != expected:
        raise HumanApprovalRequiredError(f"Aborted: confirmation did not match '{expected}'.")
    return "TTY_INTERACTIVE_VERIFIED"
