import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
from http_client import meta_graph_url, request_with_retry  # noqa: E402
from meta_ads_campaign_builder import get_currency_offset  # noqa: E402

ENV_PATH = ".env"

STATUS_MAP = {
    1: "ACTIVE",
    2: "DISABLED",
    3: "UNSETTLED",
    7: "PENDING_RISK_REVIEW",
    8: "PENDING_SETTLEMENT",
    9: "IN_GRACE_PERIOD",
    100: "PENDING_CLOSURE",
    101: "CLOSED"
}


def load_env(path):
    env = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def main():
    # Strictly load in memory only — NEVER print or log any token or secret value
    env = load_env(ENV_PATH)
    token = env.get("META_ACCESS_TOKEN", "")
    if not token or token.startswith("YOUR_"):
        print("[!] META_ACCESS_TOKEN is not set in .env yet.")
        print("    Please paste your token into .env (see docs/META_SETUP_GUIDE.md), then re-run.")
        return

    graph_base = meta_graph_url(env)
    print("1. Verifying META_ACCESS_TOKEN (hidden) & discovering linked Pages + Instagram accounts...")
    r_pages = request_with_retry(
        "GET",
        f"{graph_base}/me/accounts",
        params={"fields": "id,name,instagram_business_account{id,username}", "access_token": token},
        timeout=30,
    ).json()

    if "error" in r_pages:
        print("[ERROR] Meta API returned an authentication error. Please verify your token permissions in .env.")
        return

    for p in r_pages.get("data", []):
        ig = p.get("instagram_business_account", {})
        print(f"  -> Found Facebook Page: {p.get('name')} (FB_PAGE_ID={p.get('id')})")
        if ig:
            print(f"     Linked Instagram Business Account: @{ig.get('username')} (IG_USER_ID={ig.get('id')})")

    print("\n2. Auditing linked Meta Ad Accounts (Status, Payment Method, Pixels & Recent Campaigns)...")
    r_ads = request_with_retry(
        "GET",
        f"{graph_base}/me/adaccounts",
        params={
            "fields": "id,name,currency,account_status,amount_spent,balance,funding_source_details,adspixels{id,name,last_fired_time},campaigns.limit(5){id,name,status,objective,created_time}",
            "access_token": token
        },
        timeout=30,
    ).json()

    for acc in r_ads.get("data", []):
        st = STATUS_MAP.get(acc.get("account_status"), str(acc.get("account_status")))
        acc_cur = str(acc.get("currency") or "").strip().upper()
        try:
            offset = float(get_currency_offset(acc_cur)) if acc_cur else 100.0
        except ValueError:
            offset = 100.0
        spent = int(acc.get("amount_spent", "0")) / offset
        bal = int(acc.get("balance", "0")) / offset
        fs = acc.get("funding_source_details") or {}
        pm_str = fs.get("display_string", "NONE (No Payment Method Set)")
        pixels = (acc.get("adspixels") or {}).get("data", [])
        camps = (acc.get("campaigns") or {}).get("data", [])

        print(f"\n  ============================================================")
        print(f"  Ad Account: {acc.get('name')} ({acc.get('id')})")
        print(f"  Status    : {st} | Currency: {acc.get('currency')} | Lifetime Spend: {spent:,.2f} | Balance: {bal:,.2f}")
        print(f"  Payment   : {pm_str}")
        if pixels:
            for px in pixels:
                print(f"  Pixel     : {px.get('name')} (META_PIXEL_ID={px.get('id')}, Last Fired: {px.get('last_fired_time', 'Never')})")
        else:
            print(f"  Pixel     : None")
        print(f"  Campaigns : {len(camps)} recent campaign(s) found")
        for c in camps:
            c_date = (c.get("created_time") or "")[:10]
            print(f"    - [{c.get('status')}] {c.get('name')} | Objective: {c.get('objective')} | Created: {c_date}")


if __name__ == "__main__":
    main()
