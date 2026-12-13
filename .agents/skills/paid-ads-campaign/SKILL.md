---
name: paid-ads-campaign
description: Plan, structure, and stage Meta Paid Ads campaigns (CTWA Messaging Conversations, LC Website Traffic, PC Purchases, VC Views, RC Reach) in PAUSED review mode with pre-launch storefront readiness gates, Unified 3-Ad Packs, audience targeting, and past-buyer exclusions.
---

# Paid Ads Campaign (`paid-ads-campaign`)

Use this skill when the user wants to plan, structure, or stage a Meta Ads campaign (`CTWA` Click-to-WhatsApp/Messaging, `LC` Website Landing Page Views, `PC` Website Conversions, `VC` Views, or `RC` Reach).

---

## 1. Load Context & Pre-Launch Readiness Gate (Step 0)
Read:
- `brand/products.json` (inspect `pricing_bugs_count` and target SKU pricing/URLs)
- `brand/NEXT_SESSION_REMINDERS.md` (check active pre-launch blockers and strategy notes)
- `brand/brand_tokens.json`, `brand/AUDIENCE.md`, `brand/COMPLIANCE.md`
- `brand/questionnaire/QUESTION_BANK.md`
- `ops/learnings.md` & `brand/memory/human_directives.md`

> **Step 0 — Mandatory Pre-Launch Store & Blocker Check:**
> Before creating any campaign on Meta Ads Manager, check `brand/products.json` (`pricing_bugs_count`) and `brand/NEXT_SESSION_REMINDERS.md`:
> 1. If any target SKU has `is_pricing_bug: true` (inverted `compare_at_price` where `selling_price > compare_at_price`), **warn the user immediately** and default to `--stage-only` until `shopify-store` (`--action sync-products`) confirms prices are fixed.
> 2. Enforce the **Zero Price Mention Rule** on ad creatives whenever the user's strategy specifies no price tags on visuals/headlines.

---

## 2. Guided Strategy Intake (From `QUESTION_BANK.md`)

Whenever launching a new Meta campaign, ask the structured 2-screen decision sequence (skipping any questions the user already answered):

### Screen 1 — Core Campaign & Creative Pack Setup (One `ask_question` call)
Ask:
1. `Q-SKU` — Product portfolio or single SKU from `brand/products.json`.
2. `ADS-TYPE` — Objective:
   - `CTWA` (`OUTCOME_ENGAGEMENT` -> `destination_type: WHATSAPP` -> `optimization_goal: CONVERSATIONS`)
   - `LC` (`OUTCOME_TRAFFIC` -> `destination_type: WEBSITE` -> `optimization_goal: LANDING_PAGE_VIEWS`)
   - `Both` (`2-Campaign Split: Messaging CTWA + Website LC`)
   - `PC` (`OUTCOME_SALES` -> `OFFSITE_CONVERSIONS` -> `PURCHASE` or `VIEW_CONTENT`)
3. `ADS-PACK` — Creative structure inside 1 Focused Ad Set:
   - `(Recommended) Unified 3-Ad Pack in 1 Focused Ad Set` (`Multi-Product Carousel + 1 Video Reel + 1 Hero Static [4:5]`, keeping budgets focused inside a single ad set)
   - `Use existing approved creatives only`
   - `Single Format Only` (if chosen, follow up with `ADS-FORMAT`)
4. `ADS-BUDGET` — Daily budget in `BRAND_CURRENCY_CODE` (default currency from `.env` / `brand/brand_tokens.json`).
5. `Q-MODE` — `Quick (Recommended)` or `Customize`.

### Screen 2 — Audience, Geography, Placements & Exclusions (`Customize` Mode or Strategy Setup)
If `Q-MODE == Customize` (or when defining targeting for a new campaign), ask in one `ask_question` call:
1. `ADS-AUDIENCE` — Target demographic from `brand/AUDIENCE.md` (or Advantage+ Broad).
2. `ADS-GEO` — Core Target Regions from `brand/AUDIENCE.md` or Nationwide / Broad (`--countries` / `--regions`).
3. `ADS-PLACEMENTS` — Default `Open to All including Stories` (FB + IG Feed, Reels & Stories; exclude Audience Network).
4. `ADS-EXCLUSION` — Default `Acquisition Mode: Exclude Website Purchasers (180d)` (pass live `--excluded-audience-ids` for custom audiences configured in Meta Events Manager).
5. *(Optional)* `ADS-CATALOG` — Only if running a Dynamic Catalog / Product Set campaign.

---

## 3. Execute (100% Inside Docker)

1. **Pre-Flight Connection Check:** Run `scripts/meta_verify_and_discover.py` in Docker (or call `meta_ads:meta_verify_connection`). If token is missing/expired, point the user to `docs/META_SETUP_GUIDE.md` (never read `.env`).
2. **Ad Copy, URL Tags & Messaging Greeting Matrix:**
   - Run `paid-ads-creative` and `humanizer` (`--mode audit`) on all primary text (`<= 125` chars before fold), headlines (`<= 40` chars), and descriptions (`<= 25` chars).
   - **Zero Price Mention Check:** Strip any currency/price tags from creative copy when `--no-price-mention` is active.
   - **For `CTWA` (Messaging) Campaigns:** Configure pre-filled greeting + 3 one-tap icebreakers + embedded `[Ref: ...]` ad code (`--wa-ref-code`) so chats trace back to the exact Ad.
   - **For `LC` / `PC` (Website) Campaigns:** Append `--url-tags "utm_source=meta&utm_medium=paid&utm_campaign={{campaign.id}}&utm_content={{ad.id}}"` and map each Carousel card to its `/products/<handle>` URL from `brand/products.json`.
3. **Stage Campaign Blueprint (`--stage-only` First):**
   ```bash
   docker run --rm -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest \
     python scripts/meta_ads_campaign_builder.py \
     --type <CTWA|LC|PC|VC|RC> \
     --ad-pack <unified_3ad|single> \
     --daily-budget <amount> \
     --gender <women|men|all> --age-min 25 --age-max 55 \
     --regions "<Region1,Region2>" \
     --placements open_all_with_stories \
     --exclude-purchasers-180d \
     --no-price-mention \
     --stage-only
   ```

---

## 4. Review Gate (Mandatory Before Live API Push)
Display the complete staged blueprint table:
- **Campaign Objective, Destination & Optimization Goal** (`CONVERSATIONS` vs `LANDING_PAGE_VIEWS` vs `OFFSITE_CONVERSIONS`)
- **Daily Budget & Single Focused Ad Set Structure**
- **Targeting:** Gender, Age bracket, Regions/Countries, Placements (`Open including Stories`), and Past-Buyer Exclusions (`180d Website Purchasers` via `--excluded-audience-ids`)
- **Creative Pack & Attribution Tags:** Carousel cards + Video Reel + Hero Static, `[Ref: ...]` messaging greeting or `utm_content={{ad.id}}` URL tags
- **Pre-Launch Blocker Status:** Confirm whether `brand/products.json` has `0` pricing bugs before asking for explicit approval to push the `PAUSED` campaign to Meta Ads Manager.

---

## 5. Hand-Off
1. Only after the user confirms all pre-launch blockers are cleared and approves the blueprint, run `scripts/meta_ads_campaign_builder.py` without `--stage-only` to create the campaign in **`PAUSED`** mode and log it to `outputs/meta_campaigns_registry.csv`.
2. Hand off to **`campaign-analytics`** (`--cohort current`) to monitor post-launch performance and Frequency (`> 2.4–2.5` threshold).
