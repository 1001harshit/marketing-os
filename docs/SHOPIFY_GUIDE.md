# Shopify Store, Website Faults & Funnel Intelligence Guide (`docs/SHOPIFY_GUIDE.md`)

This guide explains how to use the **`shopify-store`** skill ([`.agents/skills/shopify-store/SKILL.md`](../.agents/skills/shopify-store/SKILL.md)) and [`scripts/shopify_connector.py`](../scripts/shopify_connector.py) to:
1. **Catch and fix website faults** before spending money on Meta Ads.
2. **Audit orders and checkout funnel drop-offs** (including cart-value threshold tests like `< \$50` vs `>= \$50`, configured via `FREE_SHIPPING_THRESHOLD` and `BRAND_CURRENCY_SYMBOL` in `.env`).
3. **Understand what can be tracked from Shopify vs. what requires complementary tools**.

---

## 1. Architecture & Privacy Guardrails

```mermaid
flowchart LR
    subgraph Meta_Layer["1. Meta Ads (meta_analytics.py)"]
        M1["Ad Views (Impressions), Reach, Frequency"]
        M2["Placement Spend: FB/IG Feed, Reels, Stories"]
        M3["Web Link Clicks, LPV & WhatsApp Chats"]
    end
    subgraph Shopify_Layer["2. Shopify Connector (shopify_connector.py)"]
        S1["Website Faults Audit: Inverted Pricing Bugs, Duplicates, OOS"]
        S2["ShopifyQL Funnel (30d/90d/365d): Sessions -> Cart -> Checkout -> Paid"]
        S3["Cart Value Drop-Offs: < $50 vs >= $50 Threshold"]
        S4["Checkout Infra: Shipping Profiles, Taxes Included, Pixel Setup"]
        S5["Order Ad Attribution: utm_content={{ad.id}} & fbclid counts"]
    end
    subgraph WA_CRM_Layer["3. WhatsApp + CRM Attribution"]
        V1["WhatsApp [Ref: WA-C1] Chat Orders"]
        V2["Optional: Configure Meta Conversions API (CAPI) separately in Shopify/Meta Events Manager"]
    end
    Meta_Layer -->|"Website Clicks (?utm_content={{ad.id}})"| Shopify_Layer
    Meta_Layer -->|"WhatsApp Clicks ([Ref: WA-C1])"| WA_CRM_Layer
```

### Strict Studio Guardrails
- **100% Docker-Isolated Execution:** Always run `scripts/shopify_connector.py` inside `brand-studio-devcontainer:latest`.
- **Zero `.env` Visibility:** Never read or print `.env`. The script exchanges `SHOPIFY_CLIENT_ID` and `SHOPIFY_CLIENT_SECRET` (Path B Dev Dashboard Client Credentials OAuth) or `SHOPIFY_ADMIN_TOKEN` (Path A) silently in memory.
- **Zero Individual Customer PII:** We never fetch, display, or export individual customer names, phone numbers, email addresses, or physical addresses in audit reports. All order and checkout diagnostics operate on aggregate financial, SKU, shipping, and URL attribution fields.

---

## 2. Website Faults Checklist (What to Audit Before Launching Any Ad)

Whenever website clicks (`LPV`) fail to convert into orders, run `--action audit-store` to check these **5 common website faults**:

| Fault Category | What Goes Wrong on the Storefront | How `shopify_connector.py` Detects It | How to Fix It |
| :--- | :--- | :--- | :--- |
| **1. Inverted `compare_at_price` (`selling_price > compare_at`)** | If `compare_at_price` (`\$32`) is set **lower** than `price` (`\$45`), Shopify hides the discount badge and Meta Catalog feeds can flag or suppress the item. | Lists every offending SKU + variant under **Section 2 (`Inverted Compare-At Pricing Bugs`)** and sets `pricing_bugs_count` in `brand/products.json`. | In **Shopify Admin → Products**, set `Compare-at price` = true retail/list price (`>= Selling Price`), then run `--action sync-products`. |
| **2. Checkout Shipping Price-Shock (`< \$50` Carts)** | Ads or banners promise *"Free Shipping"*, but an active Delivery Profile adds surprise shipping charges on carts below the threshold (e.g., `\$50`). Single-item buyers abandon checkout at the shipping step. | Queries GraphQL `deliveryProfiles` + runs **Checkout Drop-Off Comparison (`< \$50` vs `>= \$50`)** using `FREE_SHIPPING_THRESHOLD`. | Clarify Free Shipping terms in ads, standardize **Free Shipping** in **Shopify Admin → Settings → Shipping and delivery**, or promote bundle routines (`>= \$50`). |
| **3. Unexpected Tax Added at Checkout (`taxes_included: False`)** | When `taxes_included` is `False` in tax-inclusive markets, unexpected taxes + shipping increase the final total on the payment screen. | Inspects `shop.json -> taxes_included` in **Section 1 (`Store Configuration`)**. | Configure **Shopify Admin → Settings → Taxes and duties** to match your regional expectation cleanly. |
| **4. Duplicate Standalone Size Listings** | Having separate products for `Hero Product A` and `Hero Product A - 500 ml` splits reviews, confuses shoppers, and fragments Meta Catalog items. | Flags duplicate size-suffix standalone listings (`duplicates_count`) in `brand/products.json`. | Consolidate size options under one parent product handle as Shopify Variants when possible. |
| **5. Missing Tracking Tags or Out-of-Stock Variants** | Sending paid traffic to an out-of-stock variant or a theme missing Meta/Google pixel tags wastes ad budget. | Checks `inventory_quantity <= 0`, `serverPixel`, and `layout/theme.liquid` (`fbq` and `G-/GTM-/AW-` tags). | Keep tracked inventory updated and verify pixel + GA4/Clarity tags before scaling traffic. |

---

## 3. What We CAN Track vs. What Needs Complementary Tools

| Dimension | ✅ What `shopify_connector.py` Tracks | ❌ What Requires Complementary Tools |
| :--- | :--- | :--- |
| **Catalog & Pricing Hygiene** | • Live active vs. draft/archived products<br>• Exact `price` vs. `compare_at_price` bugs<br>• Duplicate standalone size-variant listings<br>• Missing images & out-of-stock tracked variants<br>• 1-command sync to `brand/products.json` & `brand/whatsapp_repurchase_rules.json` | • Print-ready `.cdr` / high-res packaging source files *(managed in local `brand/assets/packaging_hd/` or read-only Drive)* |
| **Storefront Conversion Funnel** | • **ShopifyQL Funnel (30d / 90d / 365d):** `Sessions → Added to Cart → Reached Checkout → Completed Checkout`<br>• **Top Landing Pages** by sessions & conversion rate<br>• **Traffic Sources** (`Social`, `Direct`, `Search`)<br>• **Top-Selling Products** by units sold & net revenue | • **In-page scroll depth heatmaps, rage clicks, or session recordings** *(via Microsoft Clarity snippet in `layout/theme.liquid`)*<br>• **Pre-click ad metrics** (Impressions, Reach, Frequency, CPM, Placement spend) *(tracked via `scripts/meta_analytics.py`)* |
| **Order & Checkout Drop-Offs** | • **Cart-Value Drop-Off Comparison (`--action compare-dropoff --threshold 50`):** Checkout abandonment % below vs. above any cart threshold<br>• **Payment Mix:** Paid vs. Pending/COD vs. Cancelled<br>• **Shipping Fee Incidence:** How many orders/checkouts had non-zero shipping fees | • **Pre-cart bounce reasons** *(diagnosed via landing-page clarity + Clarity heatmaps)* |
| **Ad Attribution & Buyer Mapping** | • **Non-PII URL Attribution on Orders:** Counts of orders carrying `utm_content={{ad.id}}`, `fbclid`, and `utm_source` in `landing_site` | • **Individual Customer PII in Chat/Reports:** Blocked by studio privacy rule<br>• **Offline / WhatsApp Chat Orders & Server-Side CAPI:** Tracked via embedded `[Ref: WA-C1]` chat codes; server-side CAPI is configured separately in Shopify/Meta Events Manager |

---

## 4. All CLI Commands (Run Inside Docker)

### 1. Verify Shopify Connection & Granted Scopes
```powershell
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/shopify_connector.py --action verify
```

### 2. Run Full Website Faults, Order & Funnel Diagnostic Audit
Generates `outputs/shopify_store_audit.md` with store config, pricing bugs, drop-off table, non-PII UTM/Ad-ID order attribution, ShopifyQL 30d/90d/365d funnels, and delivery profiles:
```powershell
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/shopify_connector.py --action audit-store
```

### 3. Compare Checkout Abandonment by Cart Value Threshold (`FREE_SHIPPING_THRESHOLD` Default)
Generates `outputs/shopify_dropoff_comparison.md`:
```powershell
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/shopify_connector.py --action compare-dropoff --threshold 50
```

### 4. Sync Live Shopify Products to `brand/products.json` & WhatsApp Rules
Run this right after fixing prices or adding products in Shopify Admin:
```powershell
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/shopify_connector.py --action sync-products
```

### 5. Stage or Upload a Creative File to Shopify Files CDN
Test upload authorization first with `--dry-run` (creates zero files on Shopify):
```powershell
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/shopify_connector.py --action upload-file --file-path outputs/example_campaign/design_1_standard.png --dry-run
```
