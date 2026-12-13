import os
import json
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
from http_client import meta_graph_url, meta_paginate, request_with_retry  # noqa: E402
import paths as studio_paths  # noqa: E402

AD_ACCOUNT_ID = "act_XXXXXXXXXXXX"  # Strictly ONLY this ad account as instructed


def load_env(path=".env"):
    env = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def extract_action(actions_list, action_types):
    if not actions_list:
        return 0.0
    if isinstance(action_types, str):
        action_types = [action_types]
    for a in actions_list:
        if a.get("action_type") in action_types:
            return float(a.get("value", 0))
    return 0.0


def fetch_insights(token, level="campaign", breakdowns=None, time_increment=None, limit=100, ad_account_id=AD_ACCOUNT_ID):
    params = {
        "level": level,
        "date_preset": "maximum",
        "fields": (
            "campaign_id,campaign_name,adset_id,adset_name,ad_id,ad_name,objective,"
            "spend,impressions,reach,frequency,clicks,unique_clicks,ctr,unique_ctr,cpc,cpm,"
            "inline_link_clicks,inline_link_click_ctr,cost_per_inline_link_click,"
            "actions,action_values,cost_per_action_type,purchase_roas,website_purchase_roas,"
            "video_play_actions,video_p25_watched_actions,video_p50_watched_actions,video_p75_watched_actions,video_p100_watched_actions"
        ),
        "limit": limit,
        "access_token": token
    }
    if breakdowns:
        params["breakdowns"] = breakdowns
    if time_increment:
        params["time_increment"] = time_increment

    return meta_paginate(f"{meta_graph_url()}/{ad_account_id}/insights", params=params, timeout=30)


def resolve_currency_prefix(env, token="", ad_account_id="", graph_base=""):
    """Resolve display currency with zero silent '$' default."""
    tokens = {}
    if studio_paths.BRAND_TOKENS_JSON.exists():
        try:
            with open(studio_paths.BRAND_TOKENS_JSON, "r", encoding="utf-8") as f:
                tokens = json.load(f)
        except Exception:
            tokens = {}
    market = tokens.get("market") or {}
    sym = (
        str(market.get("currency_symbol") or tokens.get("currency_symbol") or "").strip()
        or str(env.get("BRAND_CURRENCY_SYMBOL") or os.getenv("BRAND_CURRENCY_SYMBOL") or "").strip()
    )
    if sym:
        return sym
    code = (
        str(market.get("currency_code") or tokens.get("currency_code") or "").strip().upper()
        or str(env.get("BRAND_CURRENCY_CODE") or os.getenv("BRAND_CURRENCY_CODE") or "").strip().upper()
    )
    if not code and token and ad_account_id and "XXXX" not in ad_account_id and graph_base:
        try:
            res = request_with_retry(
                "GET",
                f"{graph_base}/{ad_account_id}",
                params={"fields": "currency", "access_token": token},
                timeout=20,
            ).json()
            code = str(res.get("currency") or "").strip().upper()
        except Exception:
            code = ""
    return f"{code} " if code else ""


def main():
    env = load_env()
    token = env.get("META_ACCESS_TOKEN", "")
    ad_account_id = env.get("META_AD_ACCOUNT_ID") or os.getenv("META_AD_ACCOUNT_ID", AD_ACCOUNT_ID)
    graph_base = meta_graph_url(env)
    cur = resolve_currency_prefix(env, token=token, ad_account_id=ad_account_id, graph_base=graph_base)

    print(f"Fetching full read-only analytics for {ad_account_id}...")
    # 1. Fetch all Campaigns metadata
    r_camps = meta_paginate(
        f"{graph_base}/{ad_account_id}/campaigns",
        params={
            "fields": "id,name,status,effective_status,objective,created_time,start_time,stop_time,daily_budget,lifetime_budget",
            "limit": 100,
            "access_token": token
        },
        timeout=30,
    )

    # 2. Fetch all Ads + Creative metadata (to classify Static vs Video vs Carousel/Catalog)
    r_ads = meta_paginate(
        f"{graph_base}/{ad_account_id}/ads",
        params={
            "fields": "id,name,status,campaign_id,adset_id,creative{id,name,object_type,object_story_spec,asset_feed_spec,effective_instagram_media_id,video_id,image_hash,thumbnail_url}",
            "limit": 100,
            "access_token": token
        },
        timeout=30,
    )

    # 3. Fetch Insights across all dimensions
    account_insights = fetch_insights(token, level="account", ad_account_id=ad_account_id)
    campaign_insights = fetch_insights(token, level="campaign", ad_account_id=ad_account_id)
    adset_insights = fetch_insights(token, level="adset", ad_account_id=ad_account_id)
    ad_insights = fetch_insights(token, level="ad", ad_account_id=ad_account_id)
    age_gender_insights = fetch_insights(token, level="account", breakdowns="age,gender", limit=200, ad_account_id=ad_account_id)
    region_insights = fetch_insights(token, level="account", breakdowns="region", limit=200, ad_account_id=ad_account_id)
    placement_insights = fetch_insights(token, level="account", breakdowns="publisher_platform,platform_position", limit=200, ad_account_id=ad_account_id)
    monthly_insights = fetch_insights(token, level="account", time_increment="monthly", limit=100, ad_account_id=ad_account_id)

    # Also fetch campaign-level age/gender and region for Sales vs Engagement comparison
    camp_region_insights = fetch_insights(token, level="campaign", breakdowns="region", limit=300, ad_account_id=ad_account_id)

    full_report = {
        "ad_account_id": ad_account_id,
        "campaigns_meta": r_camps,
        "ads_meta": r_ads,
        "account_summary": account_insights,
        "campaign_insights": campaign_insights,
        "adset_insights": adset_insights,
        "ad_insights": ad_insights,
        "age_gender_breakdown": age_gender_insights,
        "region_breakdown": region_insights,
        "placement_breakdown": placement_insights,
        "monthly_trend": monthly_insights,
        "campaign_region_breakdown": camp_region_insights
    }

    studio_paths.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    out_json = str(studio_paths.OUTPUTS_DIR / f"{ad_account_id}_full_analytics.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(full_report, f, indent=2, ensure_ascii=False)
    print(f"[OK] Saved raw analytics JSON -> {out_json}")

    # Print structured digest
    if account_insights:
        acc = account_insights[0]
        actions = acc.get("actions", [])
        vals = acc.get("action_values", [])
        purchases = extract_action(actions, ["purchase", "omni_purchase", "offsite_conversion.fb_pixel_purchase"])
        pur_val = extract_action(vals, ["purchase", "omni_purchase", "offsite_conversion.fb_pixel_purchase"])
        atc = extract_action(actions, ["add_to_cart", "omni_add_to_cart", "offsite_conversion.fb_pixel_add_to_cart"])
        ic = extract_action(actions, ["initiate_checkout", "omni_initiated_checkout", "offsite_conversion.fb_pixel_initiate_checkout"])
        lpv = extract_action(actions, ["landing_page_view"])
        link_clicks = float(acc.get("inline_link_clicks", 0))
        msgs = extract_action(actions, ["onsite_conversion.messaging_conversation_started_7d", "onsite_conversion.total_messaging_connection"])
        spend = float(acc.get("spend", 0))
        print("\n================ ACCOUNT OVERALL SUMMARY ================")
        print(f"Total Spend: {cur}{spend:,.2f} | Impressions: {int(acc.get('impressions',0)):,} | Reach: {int(acc.get('reach',0)):,} | Frequency: {float(acc.get('frequency',0)):.2f}")
        print(f"Total Clicks (All): {int(acc.get('clicks',0)):,} (CTR: {float(acc.get('ctr',0)):.2f}%, CPC: {cur}{float(acc.get('cpc',0)):.2f}, CPM: {cur}{float(acc.get('cpm',0)):.2f})")
        print(f"Inline Link Clicks: {int(link_clicks):,} (Link CTR: {float(acc.get('inline_link_click_ctr',0)):.2f}%) | Landing Page Views: {int(lpv):,}")
        print(f"Funnel: LPV={int(lpv):,} -> AddToCart={int(atc):,} -> InitiateCheckout={int(ic):,} -> Purchases={int(purchases):,}")
        print(f"Purchase Revenue: {cur}{pur_val:,.2f} | Overall Account ROAS: {(pur_val/spend if spend else 0):.2f}x | WhatsApp/Msg Conversations: {int(msgs):,}")

    print("\n================ CAMPAIGNS BREAKDOWN (RC / VC / LC / PC) ================")
    for c in sorted(campaign_insights, key=lambda x: float(x.get("spend", 0)), reverse=True):
        spend = float(c.get("spend", 0))
        actions = c.get("actions", [])
        vals = c.get("action_values", [])
        purchases = extract_action(actions, ["purchase", "omni_purchase", "offsite_conversion.fb_pixel_purchase"])
        pur_val = extract_action(vals, ["purchase", "omni_purchase", "offsite_conversion.fb_pixel_purchase"])
        atc = extract_action(actions, ["add_to_cart", "omni_add_to_cart", "offsite_conversion.fb_pixel_add_to_cart"])
        ic = extract_action(actions, ["initiate_checkout", "omni_initiated_checkout", "offsite_conversion.fb_pixel_initiate_checkout"])
        lpv = extract_action(actions, ["landing_page_view"])
        msgs = extract_action(actions, ["onsite_conversion.messaging_conversation_started_7d"])
        post_eng = extract_action(actions, ["post_engagement"])
        vid_views = extract_action(actions, ["video_view"])
        roas = pur_val / spend if spend > 0 else 0
        cpp = spend / purchases if purchases > 0 else 0
        obj = c.get("objective", "")
        c_type = "PC (Sales)" if obj == "OUTCOME_SALES" else ("VC (Engagement/Views)" if obj in ("OUTCOME_ENGAGEMENT", "POST_ENGAGEMENT", "MESSAGES") else ("LC (Traffic/Leads)" if obj in ("OUTCOME_TRAFFIC", "OUTCOME_LEADS", "LINK_CLICKS") else f"RC ({obj})"))
        print(f"\n* [{c_type}] {c.get('campaign_name')} (ID: {c.get('campaign_id')})")
        print(f"  Spend: {cur}{spend:,.2f} | Impr: {int(c.get('impressions',0)):,} | Reach: {int(c.get('reach',0)):,} | Freq: {float(c.get('frequency',0)):.2f} | CPM: {cur}{float(c.get('cpm',0)):.2f}")
        print(f"  CTR (All): {float(c.get('ctr',0)):.2f}% | Link Clicks: {int(c.get('inline_link_clicks',0)):,} (Link CTR: {float(c.get('inline_link_click_ctr',0)):.2f}%, Link CPC: {cur}{float(c.get('cost_per_inline_link_click',0)):.2f})")
        print(f"  LPV: {int(lpv):,} | ATC: {int(atc):,} | IC: {int(ic):,} | Purchases: {int(purchases):,} (CPP: {cur}{cpp:,.2f}) | Revenue: {cur}{pur_val:,.2f} | ROAS: {roas:.2f}x")
        print(f"  Post Engagements: {int(post_eng):,} | Video Views: {int(vid_views):,} | WhatsApp Conversations: {int(msgs):,}")


if __name__ == "__main__":
    main()
