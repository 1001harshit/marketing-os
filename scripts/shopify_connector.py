#!/usr/bin/env python3
"""
Shopify Admin API connector (Path A Admin token or Path B Dev Dashboard OAuth),
store auditor, paginated catalog syncer & CDN file uploader.

Hardened Capabilities:
- Configurable SHOPIFY_API_VERSION + exponential-backoff retries + Link-header cursor pagination via scripts/http_client.py.
- Uses real live store primary domain (never example-brand.com) when syncing product_url into brand/products.json.
- Preserves existing store_unit_economics and per-product/variant COGS/unit_economics across catalog re-syncs.
- Brand-neutral UTC timestamps (no hardcoded IST).
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from http_client import request_with_retry, shopify_api_version, shopify_paginate, upload_file_bytes  # noqa: E402
import paths as studio_paths  # noqa: E402


def load_env(path: str = ".env") -> Dict[str, str]:
    """Read key-value pairs silently in memory without ever printing secrets."""
    env: Dict[str, str] = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def _api_ver(env: Optional[Dict[str, str]] = None) -> str:
    return shopify_api_version(env if env is not None else load_env())


def _currency_cfg(env: Optional[Dict[str, str]] = None) -> Tuple[str, Optional[float]]:
    e = env if env is not None else load_env()
    tok: Dict[str, Any] = {}
    if studio_paths.BRAND_TOKENS_JSON.exists():
        try:
            tok = json.loads(studio_paths.BRAND_TOKENS_JSON.read_text(encoding="utf-8"))
        except Exception:
            pass
    market = tok.get("market") or {}
    cur = (
        str(market.get("currency_symbol") or tok.get("currency_symbol") or "").strip()
        or e.get("BRAND_CURRENCY_SYMBOL")
        or os.getenv("BRAND_CURRENCY_SYMBOL")
        or ""
    )
    raw_thresh = e.get("FREE_SHIPPING_THRESHOLD") or os.getenv("FREE_SHIPPING_THRESHOLD") or tok.get("free_shipping_threshold")
    if raw_thresh in (None, "", "0", 0, 0.0):
        return cur, None
    try:
        val = float(raw_thresh)
        return cur, (val if val > 0 else None)
    except (ValueError, TypeError):
        return cur, None


def resolve_shopify_credentials(env: Dict[str, str]) -> Tuple[str, str, List[str]]:
    """Return (store_domain, access_token, granted_scopes) without printing secrets."""
    domain = (
        env.get("SHOPIFY_STORE_DOMAIN")
        or env.get("SHOPIFY_DOMAIN")
        or env.get("MYSHOPIFY_DOMAIN")
        or "your-store.myshopify.com"
    ).strip().replace("https://", "").replace("http://", "").rstrip("/")

    direct_token = env.get("SHOPIFY_ADMIN_TOKEN") or env.get("SHOPIFY_ACCESS_TOKEN") or ""
    if direct_token:
        scopes_res = request_with_retry(
            "GET",
            f"https://{domain}/admin/oauth/access_scopes.json",
            headers={"X-Shopify-Access-Token": direct_token},
            timeout=20,
        )
        scopes = [s.get("handle", "") for s in scopes_res.json().get("access_scopes", [])] if scopes_res.ok else []
        return domain, direct_token, scopes

    client_id = env.get("SHOPIFY_CLIENT_ID") or env.get("SHOPIFY_API_KEY") or ""
    client_secret = env.get("SHOPIFY_CLIENT_SECRET") or env.get("SHOPIFY_API_SECRET") or ""
    if not client_id or not client_secret:
        found_keys = sorted(k for k in env if "SHOPIFY" in k.upper())
        raise RuntimeError(
            f"Shopify credentials missing or unrecognized in .env (keys present: {found_keys}). "
            "Expected SHOPIFY_STORE_DOMAIN plus SHOPIFY_CLIENT_ID & SHOPIFY_CLIENT_SECRET (or SHOPIFY_ADMIN_TOKEN)."
        )

    tok_res = request_with_retry(
        "POST",
        f"https://{domain}/admin/oauth/access_token",
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "client_credentials",
        },
        timeout=25,
    )
    if not tok_res.ok:
        raise RuntimeError(f"Shopify OAuth token exchange failed ({tok_res.status_code}): {tok_res.text[:300]}")
    data = tok_res.json()
    token = data.get("access_token", "")
    if not token:
        raise RuntimeError(f"Shopify OAuth response missing access_token: {list(data.keys())}")
    scopes = [s.strip() for s in (data.get("scope") or "").split(",") if s.strip()]
    return domain, token, scopes


def rest_get(domain: str, token: str, endpoint: str, params: Optional[Dict[str, Any]] = None) -> Tuple[int, Any]:
    ver = _api_ver()
    r = request_with_retry(
        "GET",
        f"https://{domain}/admin/api/{ver}/{endpoint.lstrip('/')}",
        headers={"X-Shopify-Access-Token": token},
        params=params or {},
        timeout=25,
    )
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {"raw_status": r.status_code}


def rest_paginate(
    domain: str,
    token: str,
    endpoint: str,
    result_key: str,
    params: Optional[Dict[str, Any]] = None,
    max_pages: int = 20,
) -> List[Dict[str, Any]]:
    ver = _api_ver()
    return shopify_paginate(
        f"https://{domain}/admin/api/{ver}/{endpoint.lstrip('/')}",
        headers={"X-Shopify-Access-Token": token},
        result_key=result_key,
        params=params or {"limit": 250},
        max_pages=max_pages,
    )


def graphql_query(domain: str, token: str, query: str, variables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    ver = _api_ver()
    try:
        r = request_with_retry(
            "POST",
            f"https://{domain}/admin/api/{ver}/graphql.json",
            headers={"X-Shopify-Access-Token": token, "Content-Type": "application/json"},
            json={"query": query, "variables": variables or {}},
            timeout=30,
        )
        return r.json()
    except Exception as exc:
        return {"errors": [{"message": str(exc)}]}


def action_verify(domain: str, token: str, scopes: List[str]) -> None:
    code, shop_data = rest_get(domain, token, "shop.json")
    shop = shop_data.get("shop", {}) if isinstance(shop_data, dict) else {}
    print(f"[OK] Connected Shopify Store: {shop.get('name', domain)} ({domain}) | HTTP {code} | API {_api_ver()}")
    print(f"     Primary Domain: {shop.get('domain')} | Currency: {shop.get('currency')} | Plan: {shop.get('plan_display_name')}")
    print(f"     Granted Scopes ({len(scopes)}): {scopes}")


def fetch_all_checkouts_and_orders_non_pii(domain: str, token: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Fetch paginated non-PII orders and abandoned checkouts across REST + ShopifyQL."""
    since_iso = (datetime.now(timezone.utc) - timedelta(days=180)).strftime("%Y-%m-%dT00:00:00Z")
    orders = rest_paginate(
        domain,
        token,
        "orders.json",
        result_key="orders",
        params={
            "status": "any",
            "created_at_min": since_iso,
            "limit": 250,
            "fields": "id,created_at,total_price,subtotal_price,financial_status,cancelled_at,shipping_lines,line_items,landing_site,referring_site",
        },
        max_pages=50,
    )

    existing_ids = {str(o.get("id")) for o in orders if o.get("id")}

    sq_res = graphql_query(
        domain,
        token,
        '{ shopifyqlQuery(query: "FROM sales SHOW total_sales, net_sales, orders GROUP BY order_id SINCE -90d UNTIL today LIMIT 250") { tableData { rows } } }',
    )
    rows = (((sq_res.get("data") or {}).get("shopifyqlQuery") or {}).get("tableData") or {}).get("rows") or []
    for r in rows:
        oid = str(r.get("order_id") or "")
        ts = float(r.get("total_sales") or r.get("net_sales") or 0)
        if oid and oid not in existing_ids and ts > 0:
            # Never fabricate financial_status="paid" on ShopifyQL aggregates (grant read_all_orders for >60d REST details)
            orders.append({"id": oid, "total_price": ts, "subtotal_price": ts, "financial_status": "shopifyql_unverified", "cancelled_at": None, "shipping_lines": [], "line_items": []})
            existing_ids.add(oid)

    checkouts = rest_paginate(
        domain,
        token,
        "checkouts.json",
        result_key="checkouts",
        params={"created_at_min": since_iso, "limit": 250, "fields": "id,created_at,total_price,subtotal_price,shipping_line,landing_site"},
        max_pages=50,
    )

    return orders, checkouts


def build_dropoff_markdown_table(
    orders: List[Dict[str, Any]],
    checkouts: List[Dict[str, Any]],
    threshold: Optional[float] = None,
    cur: Optional[str] = None,
) -> List[str]:
    """Compare completed orders vs. abandoned checkouts below vs. at/above a cart value threshold (non-PII)."""
    env_cur, env_thresh = _currency_cfg()
    cur = cur or env_cur
    threshold = threshold if threshold is not None else env_thresh

    valid_orders = [o for o in orders if not o.get("cancelled_at") and float(o.get("total_price") or 0) > 0]
    ord_under = [o for o in valid_orders if float(o.get("subtotal_price") or o.get("total_price") or 0) < threshold]
    ord_over = [o for o in valid_orders if float(o.get("subtotal_price") or o.get("total_price") or 0) >= threshold]

    chk_under = [c for c in checkouts if float(c.get("subtotal_price") or c.get("total_price") or 0) < threshold]
    chk_over = [c for c in checkouts if float(c.get("subtotal_price") or c.get("total_price") or 0) >= threshold]

    def _stats(ords: List[Dict[str, Any]], chks: List[Dict[str, Any]]) -> Tuple[int, int, int, str, str, str]:
        o_cnt = len(ords)
        c_cnt = len(chks)
        tot = o_cnt + c_cnt
        drop_pct = f"{(c_cnt / tot * 100.0):.1f}%" if tot > 0 else "0.0%"
        comp_pct = f"{(o_cnt / tot * 100.0):.1f}%" if tot > 0 else "0.0%"
        avg_val = (sum(float(o.get("total_price") or 0) for o in ords) / o_cnt) if o_cnt > 0 else 0.0
        return o_cnt, c_cnt, tot, drop_pct, comp_pct, f"{cur}{avg_val:,.0f}"

    u_o, u_c, u_tot, u_drop, u_comp, u_aov = _stats(ord_under, chk_under)
    o_o, o_c, o_tot, o_drop, o_comp, o_aov = _stats(ord_over, chk_over)

    return [
        f"### Checkout Drop-Off Comparison by Cart Value Threshold (`{cur}{threshold:.0f}`)",
        "| Cart Value Bucket | Completed Orders | Abandoned Checkouts | Total Checkout Attempts | Checkout Abandonment % | Checkout Completion % | Avg Completed Order Value |",
        "|---|---:|---:|---:|---:|---:|---:|",
        f"| **Below `{cur}{threshold:.0f}`** (`< {cur}{threshold:.0f}`) | {u_o} | {u_c} | {u_tot} | **{u_drop}** | {u_comp} | {u_aov} |",
        f"| **At / Above `{cur}{threshold:.0f}`** (`>= {cur}{threshold:.0f}`) | {o_o} | {o_c} | {o_tot} | **{o_drop}** | {o_comp} | {o_aov} |",
    ]


def action_audit_store(domain: str, token: str, scopes: List[str]) -> None:
    cur, thresh = _currency_cfg()
    lines: List[str] = [
        "# Shopify Store, Analytics & Funnel Diagnostic Audit",
        f"- **Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- **Store:** `{domain}` (API `{_api_ver()}`)",
        f"- **Granted Scopes ({len(scopes)}):** `{', '.join(scopes) or 'none'}`",
        "",
    ]

    _, shop_raw = rest_get(domain, token, "shop.json")
    shop = shop_raw.get("shop", {}) if isinstance(shop_raw, dict) else {}
    lines.extend(
        [
            "## 1. Store Configuration",
            f"- **Name:** {shop.get('name')} (`{shop.get('domain')}`)",
            f"- **Plan:** {shop.get('plan_display_name')} | **Currency:** {shop.get('currency')} | **IANA TZ:** {shop.get('iana_timezone')}",
            f"- **Checkout API:** {shop.get('checkout_api_supported')} | **Taxes Included:** {shop.get('taxes_included')}",
            "",
        ]
    )

    lines.append("## 2. Live Shopify Product & Pricing Audit")
    try:
        prods = rest_paginate(domain, token, "products.json", result_key="products", params={"limit": 250})
        active = [p for p in prods if p.get("status") == "active"]
        draft_or_arch = [p for p in prods if p.get("status") != "active"]
        pricing_bugs = []
        oos_variants = []
        no_image = []
        for p in active:
            if not p.get("images"):
                no_image.append(p.get("title"))
            for v in p.get("variants", []):
                price = float(v.get("price") or 0)
                cap = float(v.get("compare_at_price") or 0) if v.get("compare_at_price") else 0.0
                if cap and cap < price:
                    pricing_bugs.append(f"{p.get('title')} / {v.get('title')}: sell {cur}{price:.0f} > compare_at {cur}{cap:.0f}")
                inv = v.get("inventory_quantity")
                if v.get("inventory_management") and inv is not None and inv <= 0:
                    oos_variants.append(f"{p.get('title')} / {v.get('title')} (qty={inv})")
        lines.append(f"- **Products:** `{len(prods)}` total (`{len(active)}` active, `{len(draft_or_arch)}` draft/archived)")
        lines.append(f"- **Missing Images:** `{len(no_image)}`")
        lines.append(f"- **Out-of-Stock Tracked Variants:** `{len(oos_variants)}`")
        lines.append(f"- **Inverted Compare-At Pricing Bugs (`sell > compare_at`):** `{len(pricing_bugs)}`")
        for bug in pricing_bugs[:15]:
            lines.append(f"  - `{bug}`")
    except Exception as exc:
        lines.append(f"- Products check skipped/denied (`{str(exc)[:180]}`)")
    lines.append("")

    orders, chk = fetch_all_checkouts_and_orders_non_pii(domain, token)
    lines.append("## 3. Orders, Checkout Drop-Off & Non-PII Ad Attribution (Live Shopify Data)")

    if orders:
        total_rev = sum(float(o.get("total_price") or 0) for o in orders)
        paid = [o for o in orders if o.get("financial_status") in ("paid", "partially_paid")]
        pending_cod = [o for o in orders if o.get("financial_status") == "pending"]
        cancelled = [o for o in orders if o.get("cancelled_at")]
        sku_counts: Dict[str, int] = {}
        ship_charges: List[float] = []
        utm_content_cnt = 0
        fbclid_cnt = 0
        utm_source_cnt = 0
        for o in orders:
            ls = (o.get("landing_site") or "") + " " + (o.get("referring_site") or "")
            if "utm_content=" in ls:
                utm_content_cnt += 1
            if "fbclid=" in ls:
                fbclid_cnt += 1
            if "utm_source=" in ls:
                utm_source_cnt += 1
            for sline in o.get("shipping_lines", []):
                ship_charges.append(float(sline.get("price") or 0))
            for li in o.get("line_items", []):
                title = li.get("title", "Unknown")
                sku_counts[title] = sku_counts.get(title, 0) + int(li.get("quantity") or 1)
        top_skus = sorted(sku_counts.items(), key=lambda x: -x[1])[:8]
        nonzero_ship = [s for s in ship_charges if s > 0]
        avg_aov = (total_rev / len(orders)) if orders else 0.0
        lines.append(f"- **Orders Inspected (Paginated Non-PII):** `{len(orders)}` | **Gross Value:** `{cur}{total_rev:,.2f}` | **AOV:** `{cur}{avg_aov:,.2f}`")
        lines.append(f"- **Payment Mix:** `{len(paid)}` paid, `{len(pending_cod)}` pending/COD, `{len(cancelled)}` cancelled")
        lines.append(f"- **Shipping Lines Observed:** `{len(ship_charges)}` total (`{len(nonzero_ship)}` with fee > {cur}0; max {cur}{max(ship_charges) if ship_charges else 0:.0f})")
        lines.append(f"- **Non-PII URL Ad Attribution on Orders:** `utm_content={{ad.id}}` on `{utm_content_cnt}` orders | `fbclid` on `{fbclid_cnt}` orders | `utm_source` on `{utm_source_cnt}` orders")
        lines.append("- **Top Ordered Products (Recent Batch):** " + (", ".join(f"{k} ({v})" for k, v in top_skus) or "See ShopifyQL 365d_top_products below"))
    else:
        lines.append("- Orders check returned 0 orders.")

    lines.append(f"- **Abandoned Checkouts Inspected:** `{len(chk)}`")

    if orders or chk:
        lines.append("")
        lines.extend(build_dropoff_markdown_table(orders, chk, thresh, cur))
    lines.append("")

    lines.append("## 4. Funnel Analytics, Shipping Profiles, Discounts & Tracking")
    sql_queries = {
        "30d_sessions_by_source": "FROM sessions SHOW sessions GROUP BY referrer_source SINCE -30d UNTIL today ORDER BY sessions DESC LIMIT 10",
        "30d_sessions_funnel": "FROM sessions SHOW sessions, sessions_with_cart_additions, sessions_that_reached_checkout, sessions_that_completed_checkout, conversion_rate SINCE -30d UNTIL today",
        "90d_sessions_funnel": "FROM sessions SHOW sessions, sessions_with_cart_additions, sessions_that_reached_checkout, sessions_that_completed_checkout, conversion_rate SINCE -90d UNTIL today",
        "365d_sales_summary": "FROM sales SHOW total_sales, net_sales, gross_sales, discounts, shipping_charges, orders SINCE -365d UNTIL today",
        "30d_top_landing_pages": "FROM sessions SHOW sessions, conversion_rate GROUP BY landing_page_path SINCE -30d UNTIL today ORDER BY sessions DESC LIMIT 10",
        "365d_top_products": "FROM sales SHOW net_items_sold, net_sales GROUP BY product_title SINCE -365d UNTIL today ORDER BY net_sales DESC LIMIT 10",
    }
    for label, q in sql_queries.items():
        res = graphql_query(domain, token, f'{{ shopifyqlQuery(query: "{q}") {{ parseErrors tableData {{ columns {{ name }} rows }} }} }}')
        sq = (res.get("data") or {}).get("shopifyqlQuery") or {}
        if sq.get("tableData") and not sq.get("parseErrors"):
            lines.append(f"- **ShopifyQL `{label}`:** `{json.dumps(sq['tableData']['rows'])}`")
        else:
            lines.append(f"- **ShopifyQL `{label}` error/empty:** `{json.dumps(sq or res.get('errors'))[:300]}`")

    infra_gql = graphql_query(
        domain,
        token,
        """
    {
      deliveryProfiles(first: 10) {
        edges {
          node {
            name
            default
            profileLocationGroups {
              locationGroupZones(first: 10) {
                edges {
                  node {
                    zone { name }
                    methodDefinitions(first: 10) {
                      edges {
                        node {
                          name
                          active
                          rateProvider {
                            __typename
                            ... on DeliveryRateDefinition { price { amount currencyCode } }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
      channels(first: 20) { edges { node { id name handle } } }
      discountNodes(first: 20) {
        edges {
          node {
            discount {
              __typename
              ... on DiscountCodeBasic { title status codesCount { count } }
              ... on DiscountAutomaticBasic { title status }
            }
          }
        }
      }
    }
    """,
    )
    gdata = infra_gql.get("data") or {}
    if infra_gql.get("errors"):
        lines.append(f"- **Store Infra GraphQL Warnings:** `{json.dumps(infra_gql['errors'])[:350]}`")
    if gdata.get("channels"):
        ch_names = [e["node"].get("name") for e in gdata["channels"].get("edges", [])]
        lines.append(f"- **Installed Sales Channels:** `{', '.join(ch_names)}`")
    if gdata.get("discountNodes"):
        discs = [e["node"].get("discount") for e in gdata["discountNodes"].get("edges", [])]
        lines.append(f"- **Discounts ({len(discs)}):** `{json.dumps(discs)[:350]}`")
    if gdata.get("deliveryProfiles"):
        lines.append("- **Delivery / Shipping Rates:**")
        for dp in gdata["deliveryProfiles"].get("edges", []):
            pname = dp["node"].get("name")
            for lg in dp["node"].get("profileLocationGroups", []):
                for z in lg.get("locationGroupZones", {}).get("edges", []):
                    zname = (z["node"].get("zone") or {}).get("name")
                    for m in z["node"].get("methodDefinitions", {}).get("edges", []):
                        mn = m["node"]
                        rp = mn.get("rateProvider") or {}
                        amt = (rp.get("price") or {}).get("amount", rp.get("__typename", "?"))
                        curr = (rp.get("price") or {}).get("currencyCode", "")
                        svc = (rp.get("participantService") or {}).get("name", "")
                        lines.append(f"  - [{pname} / {zname}] {mn.get('name')} (active={mn.get('active')}): `{amt} {curr} {svc}`")

    tc, th_raw = rest_get(domain, token, "themes.json", {"fields": "id,name,role"})
    if tc == 200 and isinstance(th_raw, dict):
        main_theme = next((t for t in th_raw.get("themes", []) if t.get("role") == "main"), None)
        if main_theme:
            ac, asset = rest_get(domain, token, f"themes/{main_theme['id']}/assets.json", {"asset[key]": "layout/theme.liquid"})
            if ac == 200:
                import re as _re

                liq = (asset.get("asset") or {}).get("value", "")
                fbq_hits = _re.findall(r"fbq\([^)]*\)", liq)
                ga_hits = sorted(set(_re.findall(r"(?:G|GTM|AW)-[A-Z0-9]+", liq)))
                lines.append(f"- **Active Theme (`{main_theme.get('name')}`):** `fbq` manual calls=`{len(fbq_hits)}` | Google tags=`{ga_hits}`")

    out_path = str(studio_paths.SHOPIFY_AUDIT_MD)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[OK] Saved Shopify diagnostic audit -> {out_path} (Note: grant 'read_all_orders' scope for >60d REST order history)")


def action_upload_file(domain: str, token: str, file_path: str, dry_run: bool = False) -> str:
    """Upload a local PNG/JPG/MP4 to Shopify Admin Content -> Files CDN (never modifies storefront/theme/products)."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File not found: {file_path}")
    mime, _ = mimetypes.guess_type(file_path)
    mime = mime or "image/png"
    resource = "VIDEO" if mime.startswith("video/") else "IMAGE"
    fsize = str(os.path.getsize(file_path))
    fname = os.path.basename(file_path)

    stage_q = """
    mutation stagedUploadsCreate($input: [StagedUploadInput!]!) {
      stagedUploadsCreate(input: $input) {
        stagedTargets { url resourceUrl parameters { name value } }
        userErrors { field message }
      }
    }
    """
    st_res = graphql_query(
        domain,
        token,
        stage_q,
        {"input": [{"filename": fname, "mimeType": mime, "fileSize": fsize, "resource": resource, "httpMethod": "POST"}]},
    )
    staged = (st_res.get("data") or {}).get("stagedUploadsCreate") or {}
    if staged.get("userErrors"):
        raise RuntimeError(f"Shopify stagedUploadsCreate error: {staged['userErrors']}")
    targets = staged.get("stagedTargets") or []
    if not targets:
        raise RuntimeError(f"No stagedTargets returned: {st_res}")
    target = targets[0]
    if dry_run:
        print(f"[DRY-RUN OK] Shopify stagedUploadsCreate authorized for {fname} ({resource}, {fsize} bytes) — zero files created on Shopify.")
        return target["resourceUrl"]

    form_data = {p["name"]: p["value"] for p in target.get("parameters", [])}
    up = upload_file_bytes(target["url"], file_path, field_name="file", mime_type=mime, data=form_data, timeout=60)
    if up.status_code >= 400:
        raise RuntimeError(f"Staged binary upload failed ({up.status_code}): {up.text[:200]}")

    create_q = """
    mutation fileCreate($files: [FileCreateInput!]!) {
      fileCreate(files: $files) {
        files {
          id
          fileStatus
          ... on MediaImage { image { url } }
          ... on Video { sources { url } }
          ... on GenericFile { url }
        }
        userErrors { field message }
      }
    }
    """
    fc_res = graphql_query(domain, token, create_q, {"files": [{"originalSource": target["resourceUrl"], "contentType": resource}]})
    fc = (fc_res.get("data") or {}).get("fileCreate") or {}
    if fc.get("userErrors"):
        raise RuntimeError(f"Shopify fileCreate error: {fc['userErrors']}")
    file_obj = (fc.get("files") or [{}])[0]
    file_id = file_obj.get("id", "")

    poll_q = """
    query getFile($id: ID!) {
      node(id: $id) {
        ... on MediaImage { fileStatus image { url } }
        ... on Video { fileStatus sources { url } }
        ... on GenericFile { fileStatus url }
      }
    }
    """
    cdn_url = ""
    for _ in range(15):
        node = (graphql_query(domain, token, poll_q, {"id": file_id}).get("data") or {}).get("node") or {}
        if node.get("fileStatus") == "READY":
            if node.get("image"):
                cdn_url = node["image"].get("url", "")
            elif node.get("sources"):
                cdn_url = node["sources"][0].get("url", "")
            else:
                cdn_url = node.get("url", "")
            break
        time.sleep(2)
    if not cdn_url:
        raise RuntimeError(f"Shopify file {file_id} did not become READY in time.")
    print(f"[OK] Shopify CDN URL -> {cdn_url}")
    return cdn_url


def _strip_html(raw: str) -> str:
    import html as _html
    import re as _re

    txt = _re.sub(r"<[^>]+>", " ", raw or "")
    return _re.sub(r"\s+", " ", _html.unescape(txt)).strip()


def action_sync_products(domain: str, token: str) -> None:
    """Sync paginated live Shopify active product catalog into brand/products.json (using real store domain & preserving unit_economics)."""
    _, shop_raw = rest_get(domain, token, "shop.json")
    shop = shop_raw.get("shop", {}) if isinstance(shop_raw, dict) else {}
    public_domain = (str(shop.get("domain") or "").strip() or domain).replace("https://", "").replace("http://", "").rstrip("/")

    all_prods = rest_paginate(domain, token, "products.json", result_key="products", params={"limit": 250})
    live_prods = [p for p in all_prods if p.get("status") == "active"]

    prev_handles = set()
    prev_store_ue: Dict[str, Any] = {}
    prev_prod_ue: Dict[str, Dict[str, Any]] = {}
    prev_var_cogs: Dict[str, float] = {}
    if studio_paths.PRODUCTS_JSON.exists():
        with open(studio_paths.PRODUCTS_JSON, "r", encoding="utf-8") as f:
            prev = json.load(f)
        # Never carry fake placeholder template unit economics over into a real Shopify sync (#5)!
        if not prev.get("_example_notice"):
            prev_store_ue = prev.get("store_unit_economics") or {}
            for p in prev.get("products", []):
                h = p.get("handle")
                if h:
                    prev_handles.add(h)
                    if p.get("unit_economics"):
                        prev_prod_ue[h] = p["unit_economics"]
                for v in p.get("variants", []):
                    if v.get("id") and v.get("cogs") is not None:
                        prev_var_cogs[str(v["id"])] = float(v["cogs"])

    pricing_bugs: List[Dict[str, Any]] = []
    duplicates: List[Dict[str, str]] = []
    out_products: List[Dict[str, Any]] = []

    handles_all = {p.get("handle", "") for p in live_prods}
    for p in live_prods:
        handle = p.get("handle", "")
        title = (p.get("title") or "").strip()
        is_dup = False
        if handle.endswith("-500-ml") and handle.replace("-500-ml", "") in handles_all:
            is_dup = True
            duplicates.append({"product": title, "reason": "Separate standalone listing for 500 ml variant instead of unified product variant option"})

        variants_out = []
        prod_has_bug = False
        for v in p.get("variants", []):
            price = float(v.get("price") or 0)
            cap = float(v.get("compare_at_price")) if v.get("compare_at_price") else None
            is_bug = bool(cap is not None and cap < price)
            if is_bug:
                prod_has_bug = True
                pricing_bugs.append(
                    {
                        "product": title,
                        "variant": v.get("title", "Default Title"),
                        "selling_price": price,
                        "compare_at_price": cap,
                        "issue": "Compare at price (MRP) is LOWER than selling price (inverted discount)",
                    }
                )
            v_entry: Dict[str, Any] = {
                "id": v["id"],
                "title": v.get("title", "Default Title"),
                "sku": v.get("sku") or None,
                "price": price,
                "compare_at_price": cap,
                "is_pricing_bug": is_bug,
            }
            if str(v["id"]) in prev_var_cogs:
                v_entry["cogs"] = prev_var_cogs[str(v["id"])]
            variants_out.append(v_entry)

        tags_raw = p.get("tags") or ""
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()] if isinstance(tags_raw, str) else list(tags_raw)
        prod_obj: Dict[str, Any] = {
            "id": p["id"],
            "title": title,
            "handle": handle,
            "product_type": (p.get("product_type") or "").strip(),
            "product_url": f"https://{public_domain}/products/{handle}",
            "tags": tags,
            "description": _strip_html(p.get("body_html") or ""),
            "variants": variants_out,
            "images": [img.get("src") for img in p.get("images", []) if img.get("src")],
            "is_duplicate_listing": is_dup,
            "has_pricing_bug": prod_has_bug,
        }
        if handle in prev_prod_ue:
            prod_obj["unit_economics"] = prev_prod_ue[handle]
        out_products.append(prod_obj)

    out_payload: Dict[str, Any] = {
        "total_products": len(out_products),
        "pricing_bugs_count": len(pricing_bugs),
        "duplicates_count": len(duplicates),
        "pricing_bugs": pricing_bugs,
        "duplicate_groups": duplicates,
        "store_unit_economics": prev_store_ue
        or {
            "gross_margin_pct": 65.0,
            "default_shipping_cost": 5.0,
            "target_rto_pct": 10.0,
            "target_cost_per_chat": 2.5,
            "min_purchases_for_win": 3,
            "min_clicks_for_leak": 30,
        },
        "products": out_products,
    }
    with open(studio_paths.PRODUCTS_JSON, "w", encoding="utf-8") as f:
        json.dump(out_payload, f, indent=2, ensure_ascii=False)

    new_handles = sorted(h for h in handles_all if h not in prev_handles)
    print(f"[OK] Synced {studio_paths.PRODUCTS_JSON} from {public_domain}: {len(out_products)} products ({len(pricing_bugs)} pricing bugs, {len(duplicates)} duplicates).")
    print(f"     Newly added SKUs: {new_handles or 'none'}")

    wa_path = str(studio_paths.WA_RULES_JSON)
    if os.path.exists(wa_path):
        with open(wa_path, "r", encoding="utf-8") as f:
            wa_cfg = json.load(f)
        wa_rules = wa_cfg.setdefault("rules", {})
        added_wa = []
        for p in out_products:
            h = p["handle"]
            if h not in wa_rules:
                days = 90 if "500 ml" in p["title"].lower() else 45
                wa_rules[h] = {
                    "enabled": False,
                    "product_name": p["title"],
                    "product_type": p["product_type"],
                    "repurchase_days": days,
                    "window_days": 14,
                    "min_days_between_reminders": 14,
                    "scale_by_qty": True,
                    "template_name": "",
                    "language_code": "",
                    "offer_hook": "",
                    "product_url": p["product_url"],
                }
                added_wa.append(h)
            elif "example-brand.com" in str(wa_rules[h].get("product_url") or ""):
                wa_rules[h]["product_url"] = p["product_url"]
                added_wa.append(h)
        if added_wa:
            with open(wa_path, "w", encoding="utf-8") as f:
                json.dump(wa_cfg, f, indent=2, ensure_ascii=False)
            print(f"[OK] Synced SKUs/URLs in {wa_path}: {added_wa}")


def action_compare_dropoff(domain: str, token: str, threshold_inr: Optional[float] = None) -> None:
    """Compare checkout abandonment below vs. at/above threshold cart value (strictly non-PII)."""
    cur, default_thresh = _currency_cfg()
    thresh = threshold_inr if threshold_inr is not None else default_thresh
    if thresh is None or thresh <= 0:
        raise ValueError(
            "Free-shipping / cart-value threshold is required for compare-dropoff (no silent 0 default). "
            "Pass --threshold <amount> or set FREE_SHIPPING_THRESHOLD in .env / brand_tokens.json."
        )
    orders, checkouts = fetch_all_checkouts_and_orders_non_pii(domain, token)

    lines = [
        f"# Shopify Checkout Drop-Off Comparison (`Threshold: {cur}{thresh:.0f}`)",
        f"- **Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- **Store:** `{domain}`",
        "",
    ]
    lines.extend(build_dropoff_markdown_table(orders, checkouts, thresh, cur))
    lines.append("")

    studio_paths.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = str(studio_paths.SHOPIFY_DROPOFF_MD)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    for line in lines:
        print(line)
    print(f"[OK] Saved checkout drop-off comparison -> {out_path}")


def main() -> None:
    _, default_thresh = _currency_cfg()
    parser = argparse.ArgumentParser(description="Shopify Admin API connector, auditor, paginated product syncer, and CDN uploader.")
    parser.add_argument(
        "--action",
        required=True,
        choices=["verify", "audit-store", "compare-dropoff", "sync-products", "sync-catalog", "upload-file"],
    )
    parser.add_argument("--threshold", "--threshold-inr", dest="threshold_inr", type=float, default=default_thresh)
    parser.add_argument("--file-path", default="", help="Local media file path for --action upload-file")
    parser.add_argument("--dry-run", action="store_true", help="Check Shopify upload authorization without creating permanent Files")
    args = parser.parse_args()

    env = load_env()
    domain, token, scopes = resolve_shopify_credentials(env)
    if args.action == "verify":
        action_verify(domain, token, scopes)
    elif args.action == "audit-store":
        action_audit_store(domain, token, scopes)
    elif args.action == "compare-dropoff":
        action_compare_dropoff(domain, token, threshold_inr=args.threshold_inr)
    elif args.action in ("sync-products", "sync-catalog"):
        action_sync_products(domain, token)
    elif args.action == "upload-file":
        if not args.file_path:
            raise ValueError("--file-path is required for --action upload-file.")
        action_upload_file(domain, token, args.file_path, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
