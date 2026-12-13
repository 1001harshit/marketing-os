#!/usr/bin/env python3
"""
Unified Meta MCP Server (Guarded Local Staging + Read-Only Official Meta Ads MCP Bridge)

Safety Enforcement:
1. Local campaign creation (`meta_create_campaign`) ALWAYS creates in `PAUSED` mode.
2. Local organic staging (`meta_stage_organic_post`) ONLY permits `stage` and
   `push-fb-draft` — AI agents CANNOT call `approve` or `publish-approved` over MCP.
3. Remote passthrough to `https://mcp.facebook.com/ads` enforces a strict
   read-only allowlist (`REMOTE_READONLY_ALLOWLIST_RE`). Any non-read-only
   remote write requires explicit per-call human approval (`_human_item_id` +
   `_human_approval_hash`) — never a blanket `.env` bypass switch.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, Optional

WORKSPACE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(WORKSPACE_DIR)
if os.path.join(WORKSPACE_DIR, "scripts") not in sys.path:
    sys.path.insert(0, os.path.join(WORKSPACE_DIR, "scripts"))

from http_client import request_with_retry  # noqa: E402

OFFICIAL_META_MCP_URL = "https://mcp.facebook.com/ads"
# Strict READ-ONLY allowlist for remote Meta MCP calls (blocklists miss camelCase names like createAdSet).
REMOTE_READONLY_ALLOWLIST_RE = re.compile(
    r"^(?:get|list|read|fetch|search|describe|inspect|query|view|check|insights)[A-Za-z0-9_.\-]*$",
    flags=re.IGNORECASE,
)


def load_env(path: str = ".env") -> Dict[str, str]:
    env: Dict[str, str] = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def is_remote_mutation_blocked(mcp_method: str, mcp_params: Dict[str, Any], env: Dict[str, str]) -> Optional[str]:
    """Allow ONLY explicitly read-only remote MCP calls unless per-call human approval_hash + item_id are supplied."""
    if mcp_method == "tools/list":
        return None
    if mcp_method != "tools/call":
        return f"BLOCKED: Remote MCP method '{mcp_method}' is not on the read-only allowlist."

    tool_name = str((mcp_params or {}).get("name") or "").strip()
    args = (mcp_params or {}).get("arguments") or {}
    status_arg = str(args.get("status") or "").upper()
    if status_arg == "ACTIVE":
        return f"BLOCKED: Remote MCP call attempted to set status=ACTIVE on '{tool_name}'. Live activation requires human sign-off."

    if tool_name and REMOTE_READONLY_ALLOWLIST_RE.match(tool_name):
        return None

    # Non-read-only tool: require explicit per-call human approval (never an .env bypass switch)
    approval_hash = str(args.get("_human_approval_hash") or "").strip()
    item_id = str(args.get("_human_item_id") or "").strip()
    approved_at = str(args.get("_human_approved_at") or "").strip()
    if approval_hash and item_id:
        from human_gate import compute_content_hash, require_single_item_approval
        clean_args = {k: v for k, v in args.items() if not k.startswith("_human_")}
        exp_hash = compute_content_hash({"tool": tool_name, "arguments": clean_args})
        try:
            require_single_item_approval(
                item_id,
                f"Remote Meta MCP write ({tool_name})",
                expected_hash=exp_hash,
                provided_hash=approval_hash,
                approved_at=approved_at,
            )
            return None
        except Exception as exc:
            return f"BLOCKED: {exc}"

    return (
        f"BLOCKED: Remote Meta MCP tool '{tool_name or mcp_method}' is not on the read-only allowlist. "
        f"Use meta_create_campaign (always PAUSED) or supply per-call human approval (_human_item_id + _human_approval_hash)."
    )


LOCAL_TOOLS = [
    {
        "name": "meta_verify_connection",
        "description": "Verify META_ACCESS_TOKEN from .env (without ever printing the token) and auto-discover FB_PAGE_ID, IG_USER_ID, META_AD_ACCOUNT_ID, and META_PIXEL_ID.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "meta_create_campaign",
        "description": "Create or stage an Official Meta Ads campaign in PAUSED review mode for CTWA, RC, VC, LC, or PC.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "campaign_type": {"type": "string", "enum": ["CTWA", "RC", "VC", "LC", "PC"]},
                "ad_format": {"type": "string", "enum": ["static", "video", "carousel", "catalog"]},
                "sku_id": {"type": "string"},
                "product_name": {"type": "string"},
                "daily_budget": {"type": "number", "description": "Daily budget in major currency units decided by CEO/Strategist"},
                "currency": {"type": "string", "description": "Explicit ISO-4217 currency code (e.g. INR, USD, GBP, JPY, KWD)"},
                "countries": {"type": "string", "description": "Comma-separated ISO country codes (e.g. IN, US, GB)"},
                "landing_url": {"type": "string"},
                "media_path": {"type": "string"},
                "carousel_media": {"type": "string"},
                "carousel_headlines": {"type": "string"},
                "headline": {"type": "string"},
                "primary_text": {"type": "string"},
                "catalog_id": {"type": "string"},
                "product_set_id": {"type": "string"},
                "product_set_skus": {"type": "string"},
                "product_set_name": {"type": "string"},
                "catalog_mode": {"type": "string", "enum": ["none", "prospecting", "retargeting"]},
                "retargeting_days": {"type": "integer"},
                "stage_only": {"type": "boolean"},
                "push_adset": {"type": "boolean", "description": "Also create PAUSED Ad Set in Meta when targeting IDs are valid"},
                "age_min": {"type": "integer"},
                "age_max": {"type": "integer"},
                "gender": {"type": "string", "enum": ["all", "women", "men"]},
                "strict_audience": {"type": "boolean"},
            },
            "required": ["campaign_type"],
        },
    },
    {
        "name": "meta_manage_product_sets",
        "description": "Inspect Meta Product Catalogs, list items/sets, or create/modify focused Product Sets from brand/products.json SKUs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list-catalogs", "list-sets", "list-products", "create-set", "update-set"]},
                "catalog_id": {"type": "string"},
                "product_set_id": {"type": "string"},
                "name": {"type": "string"},
                "skus": {"type": "string"},
                "add_skus": {"type": "string"},
                "remove_skus": {"type": "string"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "meta_stage_organic_post",
        "description": "Stage an Instagram/Facebook organic post, carousel, or Reel in the local approval queue or push as an unpublished DRAFT to Facebook Business Suite. (Human approval & live publishing cannot be invoked over MCP.)",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["stage", "push-fb-draft"],
                    "description": "stage = local review queue, push-fb-draft = push unpublished draft to Meta Business Suite",
                },
                "sku_id": {"type": "string"},
                "platforms": {"type": "string"},
                "media_type": {"type": "string", "enum": ["IMAGE", "CAROUSEL", "REELS"]},
                "media_path": {"type": "string"},
                "public_url": {"type": "string"},
                "caption": {"type": "string"},
                "schedule_time": {"type": "string"},
            },
            "required": ["media_type", "caption"],
        },
    },
    {
        "name": "meta_call_official_ads_mcp",
        "description": "Read-only bridge to Meta's Official Hosted Ads MCP Server (https://mcp.facebook.com/ads). Remote write/activate tools are blocked by a strict read-only allowlist unless per-call human approval (_human_item_id + _human_approval_hash) is supplied.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mcp_method": {"type": "string"},
                "mcp_params": {"type": "object"},
            },
            "required": ["mcp_method"],
        },
    },
]


def run_script(cmd_args: list[str]) -> str:
    proc = subprocess.run(
        [sys.executable] + cmd_args,
        cwd=WORKSPACE_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return out.strip()


def call_remote_meta_mcp(method: str, params: Dict[str, Any] | None = None) -> Dict[str, Any]:
    env = load_env()
    block_reason = is_remote_mutation_blocked(method, params or {}, env)
    if block_reason:
        return {"error": block_reason}
    token = env.get("META_ACCESS_TOKEN", "")
    if not token or token.startswith("YOUR_"):
        return {"error": "META_ACCESS_TOKEN not yet set in .env. Once added, this bridges read-only queries to https://mcp.facebook.com/ads."}
    try:
        r = request_with_retry(
            "POST",
            OFFICIAL_META_MCP_URL,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            timeout=25,
        )
        return r.json()
    except Exception as e:
        return {"error": str(e)}


def get_combined_tools() -> list[Dict[str, Any]]:
    tools = list(LOCAL_TOOLS)
    env = load_env()
    token = env.get("META_ACCESS_TOKEN", "")
    if token and not token.startswith("YOUR_"):
        remote = call_remote_meta_mcp("tools/list", {})
        remote_tools = (remote.get("result") or {}).get("tools") or []
        existing_names = {t["name"] for t in tools}
        for rt in remote_tools:
            rname = str(rt.get("name") or "").strip()
            if not rname or rname in existing_names:
                continue
            if not REMOTE_READONLY_ALLOWLIST_RE.match(rname):
                continue
            tools.append(rt)
    return tools


def handle_call_tool(params: Dict[str, Any]) -> Dict[str, Any]:
    name = params.get("name", "")
    args = params.get("arguments") or {}

    if name == "meta_verify_connection":
        return {"content": [{"type": "text", "text": run_script(["scripts/meta_verify_and_discover.py"])}]}

    if name == "meta_create_campaign":
        ctype = str(args.get("campaign_type") or "").strip().upper()
        if ctype not in {"CTWA", "RC", "VC", "LC", "PC"}:
            return {"content": [{"type": "text", "text": "ERROR: campaign_type is required (CTWA, RC, VC, LC, or PC — no silent default)."}]}
        cmd = [
            "scripts/meta_ads_campaign_builder.py",
            "--type", ctype,
            "--format", args.get("ad_format", "static"),
        ]
        for k, flag in [
            ("sku_id", "--sku-id"),
            ("product_name", "--product-name"),
            ("daily_budget", "--daily-budget"),
            ("currency", "--currency"),
            ("countries", "--countries"),
            ("landing_url", "--landing-url"),
            ("media_path", "--media-path"),
            ("carousel_media", "--carousel-media"),
            ("carousel_headlines", "--carousel-headlines"),
            ("headline", "--headline"),
            ("primary_text", "--primary-text"),
            ("catalog_id", "--catalog-id"),
            ("product_set_id", "--product-set-id"),
            ("product_set_skus", "--product-set-skus"),
            ("product_set_name", "--product-set-name"),
            ("catalog_mode", "--catalog-mode"),
            ("retargeting_days", "--retargeting-days"),
            ("age_min", "--age-min"),
            ("age_max", "--age-max"),
            ("gender", "--gender"),
        ]:
            if args.get(k) is not None and args.get(k) != "":
                cmd += [flag, str(args[k])]
        if args.get("strict_audience"):
            cmd.append("--strict-audience")
        if args.get("stage_only"):
            cmd.append("--stage-only")
        if args.get("push_adset"):
            cmd.append("--push-adset")
        return {"content": [{"type": "text", "text": run_script(cmd)}]}

    if name == "meta_manage_product_sets":
        cmd = ["scripts/meta_catalog_manager.py", "--action", args.get("action", "list-sets")]
        for k, flag in [
            ("catalog_id", "--catalog-id"),
            ("product_set_id", "--product-set-id"),
            ("name", "--name"),
            ("skus", "--skus"),
            ("add_skus", "--add-skus"),
            ("remove_skus", "--remove-skus"),
        ]:
            if args.get(k):
                cmd += [flag, str(args[k])]
        if args.get("dry_run"):
            cmd.append("--dry-run")
        return {"content": [{"type": "text", "text": run_script(cmd)}]}

    if name == "meta_stage_organic_post":
        requested_action = args.get("action", "stage")
        if requested_action not in ("stage", "push-fb-draft"):
            return {
                "content": [{
                    "type": "text",
                    "text": f"BLOCKED: action='{requested_action}' is not permitted via MCP. Human approval & live publish require Local HQ or interactive terminal.",
                }]
            }
        cmd = [
            "scripts/meta_organic_scheduler.py",
            "--action", requested_action,
            "--media-type", args.get("media_type", "IMAGE"),
            "--caption", args.get("caption", ""),
        ]
        for k, flag in [
            ("sku_id", "--sku-id"),
            ("platforms", "--platforms"),
            ("media_path", "--media-path"),
            ("public_url", "--public-url"),
            ("schedule_time", "--schedule-time"),
        ]:
            if args.get(k):
                cmd += [flag, str(args[k])]
        return {"content": [{"type": "text", "text": run_script(cmd)}]}

    if name == "meta_call_official_ads_mcp":
        res = call_remote_meta_mcp(args.get("mcp_method", "tools/list"), args.get("mcp_params") or {})
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}

    res = call_remote_meta_mcp("tools/call", {"name": name, "arguments": args})
    if "result" in res:
        return res["result"]
    return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}]}


def main() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue

        method = msg.get("method", "")
        req_id = msg.get("id")

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "meta-ads-mcp", "version": "2.0.0"},
                },
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"tools": get_combined_tools()}}) + "\n")
            sys.stdout.flush()
        elif method == "tools/call":
            result = handle_call_tool(msg.get("params") or {})
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}) + "\n")
            sys.stdout.flush()
        elif req_id is not None:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {}}) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
