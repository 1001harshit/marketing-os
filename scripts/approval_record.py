#!/usr/bin/env python3
"""Recorded human approval for live sends and posts (`scripts/approval_record.py`).

A live action needs an approval that a person actually gave, saved on the queue row and tied to
the exact content. Staging an item is not approval. `record_approval` only succeeds through
`human_gate.require_human_approval` (typed phrase in an interactive terminal, or Local HQ).

Limit: this is a workflow control, not a security boundary. A process with write access to the
queue file could forge a row, so keep the AI tool's own permission prompts switched on.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict

import human_gate

APPROVAL_FIELDS = ["approved_at", "approved_hash", "approved_via"]


def record_approval(row: Dict[str, str], item_id: str, action_label: str, *, expected_hash: str, provided_hash: str) -> str:
    """Ask a human to approve this exact content, then stamp the approval on `row`."""
    if not provided_hash or provided_hash.strip().lower() != expected_hash.lower():
        raise human_gate.HumanApprovalRequiredError(
            f"Content hash mismatch for '{item_id}'. Preview the item again and pass its current --content-hash."
        )
    # The hash is part of the approved ID, so an approval can never carry over to edited content.
    via = human_gate.require_human_approval(f"{item_id}:{expected_hash}", action_label)
    row["approved_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    row["approved_hash"] = expected_hash
    row["approved_via"] = via
    row["approval_status"] = "APPROVED"
    return via


def require_recorded_approval(row: Dict[str, str], item_id: str, *, expected_hash: str) -> str:
    """Return the approval time, or raise if no human approved this exact content."""
    if not row.get("approved_at") or (row.get("approved_hash") or "").lower() != expected_hash.lower():
        raise human_gate.HumanApprovalRequiredError(
            f"'{item_id}' has no recorded human approval for its current content. "
            "A person must run --action approve in an interactive terminal first."
        )
    return row["approved_at"]
