"""Manage Meta Shopify-synced Product Catalogs & Product Sets safely via configurable Graph API."""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
from http_client import meta_graph_url, meta_paginate, request_with_retry  # noqa: E402
import paths as studio_paths  # noqa: E402

PRODUCTS_JSON = str(studio_paths.PRODUCTS_JSON)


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


def discover_catalog_id(token: str, env: Dict[str, str], explicit_id: str = "") -> str:
    if explicit_id:
        return explicit_id
    if env.get("META_CATALOG_ID"):
        return env["META_CATALOG_ID"]
    ad_account = env.get("META_AD_ACCOUNT_ID", "act_XXXXXXXXXXXX")
    graph_base = meta_graph_url(env)
    acc = request_with_retry(
        "GET",
        f"{graph_base}/{ad_account}",
        params={"fields": "id,business{id,name}", "access_token": token},
        timeout=20,
    ).json()
    bid = (acc.get("business") or {}).get("id")
    if not bid:
        raise RuntimeError("Could not resolve Business Portfolio ID; pass --catalog-id or set META_CATALOG_ID in .env.")
    cats = request_with_retry(
        "GET",
        f"{graph_base}/{bid}/owned_product_catalogs",
        params={"fields": "id,name,product_count", "access_token": token},
        timeout=20,
    ).json().get("data", [])
    if not cats:
        raise RuntimeError(f"No owned product catalogs found on business {bid}.")
    return cats[0]["id"]


def load_catalog_products_map(path: str = PRODUCTS_JSON) -> Dict[str, Dict[str, str]]:
    """Map SKU handle, lowercase title, and product ID -> {id, handle, title}."""
    if not os.path.exists(path):
        return {}
    prods = json.load(open(path, "r", encoding="utf-8")).get("products", [])
    idx: Dict[str, Dict[str, str]] = {}
    for p in prods:
        pid = str(p.get("id", "")).strip()
        handle = (p.get("handle") or "").strip().lower()
        title = (p.get("title") or "").strip()
        rec = {"id": pid, "handle": handle, "title": title}
        if handle and (handle not in idx or not p.get("is_duplicate_listing")):
            idx[handle] = rec
        if title and (title.lower() not in idx or not p.get("is_duplicate_listing")):
            idx[title.lower()] = rec
        if pid:
            idx[pid] = rec
    return idx


def resolve_sku_group_ids(sku_inputs: str) -> Tuple[List[str], List[Dict[str, str]], List[str]]:
    """Resolve comma-separated handles, titles, or numeric group IDs into Meta retailer_product_group_ids."""
    mapping = load_catalog_products_map()
    group_ids: List[str] = []
    matched: List[Dict[str, str]] = []
    missing: List[str] = []

    for raw in [x.strip() for x in sku_inputs.split(",") if x.strip()]:
        if raw.isdigit():
            group_ids.append(raw)
            matched.append(mapping.get(raw, {"id": raw, "handle": raw, "title": raw}))
            continue
        hit = mapping.get(raw.lower())
        if hit and hit.get("id"):
            if hit["id"] not in group_ids:
                group_ids.append(hit["id"])
                matched.append(hit)
        else:
            missing.append(raw)
    return group_ids, matched, missing


def build_product_set_filter(group_ids: List[str]) -> Dict[str, Any]:
    return {"retailer_product_group_id": {"is_any": group_ids}}


def list_catalogs(token: str, env: Dict[str, str]) -> None:
    ad_account = env.get("META_AD_ACCOUNT_ID", "act_XXXXXXXXXXXX")
    graph_base = meta_graph_url(env)
    acc = request_with_retry("GET", f"{graph_base}/{ad_account}", params={"fields": "business{id,name}", "access_token": token}, timeout=20).json()
    bid = (acc.get("business") or {}).get("id")
    cats = request_with_retry(
        "GET",
        f"{graph_base}/{bid}/owned_product_catalogs",
        params={"fields": "id,name,product_count,vertical", "access_token": token},
        timeout=20,
    ).json()
    for c in cats.get("data", []):
        print(f"Catalog: {c['id']} | {c['name']} | Items: {c.get('product_count')} | Vertical: {c.get('vertical')}")


def list_sets(token: str, catalog_id: str) -> List[Dict[str, Any]]:
    sets = meta_paginate(
        f"{meta_graph_url()}/{catalog_id}/product_sets",
        params={"fields": "id,name,product_count,filter", "limit": 50, "access_token": token},
        timeout=20,
    )
    for s in sets:
        print(f"Set: {s['id']} | {s['name']} | Products: {s.get('product_count')}")
    return sets


def list_products(token: str, catalog_id: str, limit: int = 60) -> None:
    prods = meta_paginate(
        f"{meta_graph_url()}/{catalog_id}/products",
        params={
            "fields": "id,retailer_id,name,price,sale_price,availability,visibility,product_group{retailer_id}",
            "limit": limit,
            "access_token": token,
        },
        max_items=limit,
        timeout=20,
    )
    for p in prods:
        gid = (p.get("product_group") or {}).get("retailer_id", "")
        print(
            f"{p.get('retailer_id',''):16s} | grp:{gid:14s} | {p.get('name',''):34s} | "
            f"{p.get('price','')} | sale:{p.get('sale_price')} | {p.get('availability','')}"
        )


def create_set(token: str, catalog_id: str, name: str, skus: str, dry_run: bool = False) -> Dict[str, Any]:
    if not name or not skus:
        raise ValueError("--name and --skus are required for --action create-set.")
    group_ids, matched, missing = resolve_sku_group_ids(skus)
    if missing:
        raise KeyError(f"Unrecognized SKUs in {PRODUCTS_JSON}: {missing}")
    flt = build_product_set_filter(group_ids)
    if dry_run:
        out = {"dry_run": True, "catalog_id": catalog_id, "name": name, "matched": matched, "filter": flt}
        print(json.dumps(out, indent=2))
        return out
    res = request_with_retry(
        "POST",
        f"{meta_graph_url()}/{catalog_id}/product_sets",
        data={"name": name, "filter": json.dumps(flt), "access_token": token},
        timeout=20,
    ).json()
    if "error" in res:
        raise RuntimeError(f"Create Product Set failed: {res['error'].get('message')}")
    print(f"[OK] Created Product Set '{name}' -> ID: {res.get('id')} ({len(group_ids)} SKU groups)")
    return res


def update_set(
    token: str,
    product_set_id: str,
    name: str = "",
    skus: str = "",
    add_skus: str = "",
    remove_skus: str = "",
    dry_run: bool = False,
) -> Dict[str, Any]:
    if not product_set_id:
        raise ValueError("--product-set-id is required for --action update-set.")
    cur = request_with_retry(
        "GET",
        f"{meta_graph_url()}/{product_set_id}",
        params={"fields": "id,name,filter", "access_token": token},
        timeout=20,
    ).json()
    if "error" in cur:
        raise RuntimeError(f"Fetch Product Set failed: {cur['error'].get('message')}")

    cur_filter = json.loads(cur["filter"]) if cur.get("filter") else {}
    cur_groups: List[str] = list((cur_filter.get("retailer_product_group_id") or {}).get("is_any", []))

    if skus:
        gids, _, missing = resolve_sku_group_ids(skus)
        if missing:
            raise KeyError(f"Unrecognized SKUs: {missing}")
        new_groups = gids
    else:
        new_groups = cur_groups
        if add_skus:
            add_gids, _, missing = resolve_sku_group_ids(add_skus)
            if missing:
                raise KeyError(f"Unrecognized SKUs in --add-skus: {missing}")
            for g in add_gids:
                if g not in new_groups:
                    new_groups.append(g)
        if remove_skus:
            rem_gids, _, missing = resolve_sku_group_ids(remove_skus)
            if missing:
                raise KeyError(f"Unrecognized SKUs in --remove-skus: {missing}")
            new_groups = [g for g in new_groups if g not in rem_gids]

    payload: Dict[str, Any] = {"access_token": token}
    if name:
        payload["name"] = name
    if new_groups:
        payload["filter"] = json.dumps(build_product_set_filter(new_groups))

    if dry_run:
        out = {"dry_run": True, "product_set_id": product_set_id, "name": name or cur.get("name"), "group_ids": new_groups}
        print(json.dumps(out, indent=2))
        return out

    res = request_with_retry("POST", f"{meta_graph_url()}/{product_set_id}", data=payload, timeout=20).json()
    if "error" in res:
        raise RuntimeError(f"Update Product Set failed: {res['error'].get('message')}")
    print(f"[OK] Updated Product Set {product_set_id} ({len(new_groups)} SKU groups) -> {res}")
    return res


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect and manage Meta Shopify Product Catalogs & Product Sets.")
    parser.add_argument("--action", required=True, choices=["list-catalogs", "list-sets", "list-products", "create-set", "update-set"])
    parser.add_argument("--catalog-id", default="")
    parser.add_argument("--product-set-id", default="")
    parser.add_argument("--name", default="")
    parser.add_argument("--skus", default="", help="Comma-separated SKU handles, titles, or product group IDs")
    parser.add_argument("--add-skus", default="", help="SKUs to add to existing Product Set")
    parser.add_argument("--remove-skus", default="", help="SKUs to remove from existing Product Set")
    parser.add_argument("--dry-run", action="store_true", help="Resolve IDs and print payload without mutating Meta Catalog")
    args = parser.parse_args()

    env = load_env()
    token = env.get("META_ACCESS_TOKEN", "")
    if not token and not (args.dry_run and args.action == "create-set"):
        raise RuntimeError("META_ACCESS_TOKEN not set in .env.")

    if args.action == "list-catalogs":
        list_catalogs(token, env)
    elif args.action == "list-sets":
        cid = discover_catalog_id(token, env, args.catalog_id)
        list_sets(token, cid)
    elif args.action == "list-products":
        cid = discover_catalog_id(token, env, args.catalog_id)
        list_products(token, cid)
    elif args.action == "create-set":
        cid = args.catalog_id or (discover_catalog_id(token, env, "") if token else "<META_CATALOG_ID>")
        create_set(token, cid, args.name, args.skus, dry_run=args.dry_run)
    elif args.action == "update-set":
        update_set(token, args.product_set_id, args.name, args.skus, args.add_skus, args.remove_skus, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
