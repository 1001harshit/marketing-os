# Official Meta API Setup & Review Guide (`docs/META_SETUP_GUIDE.md`)

This guide shows you **where to get your free Official Meta API keys in 5 minutes**, how our **Auto-Discovery Script** finds your Account/Page/Instagram IDs automatically, and **how to review every post and ad before it goes live**.

---

## 1. Where Can You Review Automated Posts & Ads Before They Go Live?

| Content Type | Can You Review on Meta Before It Goes Live? | Where & How You Review It |
|---|---|---|
| **1. Paid Meta Campaigns (`RC / VC / LC / PC` + Catalog/DPA on IG & FB)**<br>*(RC = Reach, VC = Views, LC = Link Clicks, PC = Purchase Conversions, including Advantage+ Catalog Prospecting & Dynamic Retargeting via Product Sets)* | **YES — 100% Native inside Meta Ads Manager** | Stages blueprints locally (`--stage-only`) or creates Campaign, Ad Set, Creative, and Ad in **`PAUSED` status** (`--push-full-paused`, capped by `ops/goals.md` / `brand/brand_tokens.json`). Open [Meta Ads Manager](https://adsmanager.facebook.com) (or the generated preview HTML) to inspect how the ad renders. **\$0 is spent** until you toggle it to **Active**. |
| **2. Facebook Page Organic Posts & Reels** | **YES — 100% Native inside Meta Business Suite** | The Facebook Page API natively supports `published=false` (`DRAFT` or `SCHEDULED`). When our script pushes a Facebook post in Draft/Scheduled mode, it appears directly inside **[Meta Business Suite → Content → Drafts / Planner](https://business.facebook.com/latest/content_calendar)** where you can inspect, edit, or approve it before it goes public. |
| **3. Instagram Organic Posts, Carousels & Reels** | **YES — Local Visual Review Queue** *(Note: Meta's Instagram Graph API does not offer a native IG App "Drafts" tab or future scheduling)* | Posts are staged in `outputs/social_schedule_queue.csv` with `status = PENDING_APPROVAL` and rendered in `outputs/social_queue_preview.html` with a per-item `content_hash`. Nothing publishes to Instagram until you approve that exact item & hash in chat or Local HQ. For mixed `IG+FB` future schedules, Facebook is scheduled natively while Instagram is queued (`IG_QUEUED_FOR_SCHEDULED_TIME`). |

---

## 2. How to Get Your Official Meta API Keys (One-Time 5-Minute Setup)

You only need **1 App + 1 Token** from Meta. Our auto-discovery script (`scripts/meta_verify_and_discover.py`) will automatically fetch your `FB_PAGE_ID`, `IG_USER_ID`, `META_AD_ACCOUNT_ID`, and `META_PIXEL_ID` for you.

### Step 1: Create a Free App in Meta for Developers (2 Minutes)
1. Go to **[https://developers.facebook.com/apps/](https://developers.facebook.com/apps/)** and log in with the Facebook account that manages **Your Brand** (`@your_brand`).
2. Click **Create App** → Select **Other** → Select **Business** type.
3. Name the app `Brand Marketing Studio`, select your **Business Portfolio (Business Manager)**, and click **Create App**.
4. In your App Dashboard (`Settings → Basic`), copy your **`App ID`** and **`App Secret`**.

### Step 2: Generate Your Access Token (2 Minutes)
You have two ways to generate your token:

#### Option A: Quick Token via Graph API Explorer (Fastest for Testing)
1. Open **[https://developers.facebook.com/tools/explorer/](https://developers.facebook.com/tools/explorer/)**.
2. In the top-right **Meta App** dropdown, select `Brand Marketing Studio`.
3. Under **Permissions**, add these permissions:
   - `ads_management` & `ads_read` *(for `CTWA/RC/VC/LC/PC` Paid Campaigns)*
   - `pages_manage_posts`, `pages_read_engagement`, `pages_show_list` *(for Facebook Page drafts & scheduling)*
   - `instagram_basic` & `instagram_content_publish` *(for Instagram Posts, Carousels & Reels)*
   - `business_management`
4. Click **Generate Access Token**, select your **Brand Facebook Page** and **Instagram Account** (`@your_brand`), and paste the token into `.env` as `META_ACCESS_TOKEN=...`.

#### Option B: Long-Lived System User Token via Business Settings (Recommended for Production)
*(Note: System User tokens can be configured for 60-day expiry or long-lived rotation in Business Settings; review permissions and rotate periodically.)*
1. Go to **[https://business.facebook.com/settings/system-users](https://business.facebook.com/settings/system-users)**.
2. Click **Add** to create a System User (Role: `Admin`), click **Assign Assets** (assign your Brand Page, Ad Account, and Instagram Account), and click **Generate New Token** with the same permissions above. System User tokens are **long-lived** (note: Meta can still expire or revoke tokens on security/policy changes).

### Step 3: Run the Auto-Discovery Script
Once you paste `META_ACCESS_TOKEN` into `.env`, run:
```powershell
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest python scripts/meta_verify_and_discover.py
```
This script connects to Meta, discovers your **`FB_PAGE_ID`**, **`IG_USER_ID`**, **`META_AD_ACCOUNT_ID` (`act_...`)**, and **`META_PIXEL_ID`**, and prints them so you can add them to `.env`.

---

## 3. How to Structure & Launch a New Meta Campaign (`paid-ads-campaign` Framework)

Whenever you launch a new Meta campaign, the **`paid-ads-campaign`** skill ([`.agents/skills/paid-ads-campaign/SKILL.md`](../.agents/skills/paid-ads-campaign/SKILL.md)) walks through a 2-screen decision sequence (`brand/questionnaire/QUESTION_BANK.md`):

### Step 0: Pre-Launch Shopify Readiness Gate
Before pushing any campaign to Meta Ads Manager, `scripts/meta_ads_campaign_builder.py` automatically checks `brand/products.json` (`pricing_bugs_count`). If any SKU has an inverted `compare_at_price` (`selling_price > MRP`), it blocks live creation and stages locally (`--stage-only`) until you fix the prices in Shopify Admin and run `shopify_connector.py --action sync-products`.

### Screen 1: Core Setup (`Q-SKU`, `ADS-TYPE`, `ADS-PACK`, `ADS-BUDGET`, `Q-MODE`)
| Decision | Standard Options | When to Use Each |
| :--- | :--- | :--- |
| **1. Portfolio / SKU (`Q-SKU`)** | • **Core Multi-Product Routine Pack** (`Hero Product A + Daily Essential B + Add-Ons`)<br>• **New SKU Discovery Pack**<br>• **Single Flagship SKU** | Use the **Multi-Product Routine Pack** for scaled acquisition (`\$30–\$50/day`); use a **Discovery Pack** for `\$20/day` product testing. |
| **2. Objective (`ADS-TYPE`)** | • **`CTWA` (WhatsApp Conversations):** `OUTCOME_ENGAGEMENT` → `WHATSAPP` → `CONVERSATIONS`<br>• **`LC` (Website Traffic):** `OUTCOME_TRAFFIC` → `WEBSITE` → `LANDING_PAGE_VIEWS`<br>• **`PC` (Website Conversions):** `OUTCOME_SALES` → `PURCHASE` or `VIEW_CONTENT` | Use **`CTWA`** when you want Meta to optimize for actual **WhatsApp Chats Started**, **`LC`** for qualified Website Landing Page Views, and **`PC`** once your Meta Pixel has sufficient Purchase / ViewContent event volume (note: server-side CAPI is configured separately in Shopify/Meta Events Manager). |
| **3. Creative Pack (`ADS-PACK`)** | • **Unified 3-Ad Pack in 1 Focused Ad Set:** `1 Multi-Product Carousel + 1 Video Reel + 1 Hero Static (4:5)` with optional **Zero Price Mention (`--no-price-mention`)** | Keeps daily budgets consolidated inside **1 Ad Set** while letting Meta's auction test Carousel vs. Video vs. Static automatically. |
| **4. Daily Budget (`ADS-BUDGET`)** | • Configure per your currency (`BRAND_CURRENCY_SYMBOL` in `.env`, e.g., `\$50/day` WhatsApp `CTWA`, `\$30/day` Website `LC`, `\$20/day` Discovery Test) | Matches your configured currency minor-unit conversion (`daily_budget * 100`). |

### Screen 2: Audience, Geography, Placements & Exclusions (`Customize` Mode)
| Decision | Standard Options | Default Guardrail |
| :--- | :--- | :--- |
| **5. Audience (`ADS-AUDIENCE`)** | • Custom age/gender segment defined in `brand/AUDIENCE.md` (e.g., `25–55`, all or core demographic) | Focuses spend on your highest-intent buyer demographic. |
| **6. Geography (`ADS-GEO`)** | • **Priority Regions/States:** e.g., `California, New York, Texas`<br>• **Nationwide / Multi-Country** | Use `--regions` for regional targeting and `--countries` (e.g., `US`) for nationwide campaigns. |
| **7. Placements (`ADS-PLACEMENTS`)** | • **Open to All including Stories (`open_all_with_stories`):** FB + IG Feed, Reels & Stories (Audience Network excluded) | Clean placement coverage across FB/IG Feed, Reels, and Stories. |
| **8. Buyer Exclusions (`ADS-EXCLUSION`)** | • **Acquisition Mode (`--exclude-purchasers-180d`):** Exclude `Website Purchasers (Last 180 Days)` + `SHA-256 Buyers` | Ensures acquisition budget is spent on new prospects, plus embeds `[Ref: WA-C1]` (WhatsApp) or `utm_content={{ad.id}}` (Website) for Ad-ID attribution. |

### Example CLI Commands (Staged in `PAUSED` Mode Inside Docker)
```powershell
# 1. Stage Campaign 1: Core Routine WhatsApp CTWA ($50/day)
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/meta_ads_campaign_builder.py --type CTWA --ad-pack unified_3ad --sku-id core-routine-wa `
  --product-name "Core Routine Pack" --daily-budget 50 --gender all --age-min 25 --age-max 55 `
  --countries <YOUR_ISO2_COUNTRY> --regions "<STATE_1>,<STATE_2>" --daily-budget <YOUR_DAILY_BUDGET> --placements open_all_with_stories `
  --exclude-purchasers-180d --no-price-mention --wa-ref-code WA --stage-only

# 2. Stage Campaign 2: Core Routine Website LC ($30/day)
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/meta_ads_campaign_builder.py --type LC --ad-pack unified_3ad --sku-id core-routine-web `
  --product-name "Core Routine Pack" --daily-budget 30 --gender all --age-min 25 --age-max 55 `
  --countries <YOUR_ISO2_COUNTRY> --daily-budget <YOUR_DAILY_BUDGET> --placements open_all_with_stories `
  --exclude-purchasers-180d --no-price-mention --stage-only
```

---

## 4. Post-Cutoff Meta Analytics (`--cohort current` Default)

[`scripts/meta_analytics.py`](../scripts/meta_analytics.py) defaults to **`--cohort current`**, which ignores historical legacy campaigns prior to `--cutoff-date` (default from `ANALYTICS_CUTOFF_DATE` in `.env`) and reports strictly on new campaigns launched from your cutoff onward (or prefixed `BMS_` / logged in `outputs/meta_campaigns_registry.csv`).

```powershell
# Default: Audit ONLY current post-cutoff campaigns (ignores legacy campaigns)
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/meta_analytics.py --scope account --cohort current --date-preset last_7d --depth full

# Optional: Include historical legacy campaigns for benchmark comparisons
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/meta_analytics.py --scope account --cohort all --date-preset maximum --depth full
```
When `--depth full` is used, the report automatically generates **Separated Website (`LC`/`PC`) vs. WhatsApp (`CTWA`) Placement Tables** (`Table 2A` & `Table 2B`) so Website Link Clicks (`LPV`, `Cost/LPV`) and WhatsApp Link Clicks (`Chats Started`, `Cost/Chat`) are never mixed together.
