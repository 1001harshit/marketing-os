# MCP Servers, API Connectors & `.env` Reference (`docs/MCP_AND_CONNECTORS.md`)

This studio connects to **6 external marketing platforms** via local Docker-isolated Python connectors (`scripts/`) and optional Model Context Protocol (MCP) servers.

> [!IMPORTANT]
> **Security & Docker Isolation Rules:**
> - **Never commit `.env`** (`.gitignore` and `.geminiignore` block `.env`, `*.pem`, `*.key`, and WhatsApp recipient queues).
> - **Never install Python/Node packages on the host OS.** Run scripts and stdio MCP servers inside `brand-studio-devcontainer:latest`.
> - **Zero token printing:** All connectors load credentials silently in memory and never echo raw keys to stdout, logs, or generated reports.

---

## 1. Connector Overview (All 6 Integrations)

| # | Connector / Platform | Role in Studio | Transport | Primary Scripts / Files |
|---|---|---|---|---|
| **1** | **Meta Ads & Graph API + Hosted MCP Proxy** | PAUSED campaign staging (`CTWA`/`LC`/`PC`/`VC`/`RC`), Product Sets, IG/FB organic queues & drafts, read-only analytics | Configurable Graph API (`v22.0` default) + Local Stdio MCP Server (`scripts/meta_mcp_server.py`) with strict read-only allowlist bridge to `https://mcp.facebook.com/ads` | `scripts/meta_mcp_server.py`, `scripts/meta_verify_and_discover.py`, `scripts/meta_ads_campaign_builder.py`, `scripts/meta_catalog_manager.py`, `scripts/meta_organic_scheduler.py`, `scripts/meta_analytics.py`, `scripts/meta_ad_account_analytics.py` |
| **2** | **Shopify Admin API (REST + GraphQL + ShopifyQL)** | Non-PII store & funnel audits, cart-threshold drop-off comparisons, catalog sync to `brand/products.json`, CDN file uploads | Admin REST & GraphQL (`2025-10`) via Client Credentials OAuth (`SHOPIFY_CLIENT_ID`/`SECRET`) or static token (`SHOPIFY_ADMIN_TOKEN`) | `scripts/shopify_connector.py` |
| **3** | **WhatsApp Cloud API (`META_GRAPH_VERSION`, default `v22.0`)** | Per-SKU repurchase cadence rules, opt-in reminder staging (`PREVIEW` / `--mock`), approved template messaging | Graph API `/{WHATSAPP_PHONE_NUMBER_ID}/messages` | `scripts/whatsapp_repurchase.py`, `brand/whatsapp_repurchase_rules.json` |
| **4** | **Apify Trend Scraper** | Scrape Instagram Reels/hashtags/profiles & compute Viral Outlier Multiples (`views / median`) | Apify REST Sync API + browser fallback | `.agents/skills/trend-hook-extractor/scripts/trend_scraper.py`, `hook_and_beat_scorer.py` |
| **5** | **Canva MCP** | Create full-bleed designs, sync cutouts/brand kits, resize social formats, manage folders | Official Hosted Canva MCP (`https://mcp.canva.com/mcp`) via client OAuth | `brand/canva.json`, `brand/DESIGN.md` |
| **6** | **Google Drive MCP (Read-Only)** | Browse & inspect shared brand packaging proofs, raw shoots, and briefs without mutating Drive folders | Google Drive MCP / plugin integration (read-only rule enforced by studio guardrails) | Stored locally after inspection in `brand/assets/` |

---

## 2. Exact `.env` Keys Verified Across Scripts

Copy `.env.example` to `.env` and fill in only the connectors you use:

### Brand Defaults & Reporting Localization
- `BRAND_CURRENCY_SYMBOL` — Currency symbol used in audit reports and drop-off tables (default: `$`)
- `BRAND_CURRENCY_CODE` — ISO 4217 currency code (default: `USD`)
- `FREE_SHIPPING_THRESHOLD` — Default cart-value threshold for `shopify_connector.py --action compare-dropoff` (default: `50`)
- `BRAND_IG_USERNAME` — Brand Instagram handle (without `@`) read by `trend_scraper.py` (default: `your_brand`)
- `DEFAULT_TREND_HASHTAGS` — Comma-separated fallback hashtags for `trend_scraper.py` (default: `d2cbrands,skincareroutine,producttok,cleandailycare`)
- `CAMPAIGN_PREFIX` *(optional)* — Campaign naming prefix used by `meta_ads_campaign_builder.py` (default: `BMS`)
- `ANALYTICS_CUTOFF_DATE` *(optional)* — Default `YYYY-MM-DD` cutoff for `meta_analytics.py --cohort current` (default: `2026-01-01`)

### Meta Ads, Page & Instagram (`scripts/meta_*.py`)
- `META_ACCESS_TOKEN` — Graph API / System User token (used by all `meta_*.py` scripts and proxied to `https://mcp.facebook.com/ads`)
- `META_APP_ID`, `META_APP_SECRET` — Meta Developer App credentials (for token management)
- `FB_PAGE_ID` — Facebook Page ID (auto-discovered by `scripts/meta_verify_and_discover.py`)
- `FB_PAGE_ACCESS_TOKEN` *(optional)* — Explicit Page token override in `meta_organic_scheduler.py` (auto-fetched from `/me/accounts` if omitted)
- `IG_USER_ID` — Instagram Business Account ID
- `META_AD_ACCOUNT_ID` — Ad Account ID with `act_` prefix (e.g., `act_<YOUR_AD_ACCOUNT_ID>`)
- `META_PIXEL_ID` — Meta Pixel / Dataset ID for `PC` conversion campaigns & exclusions
- `META_CATALOG_ID` — Shopify-synced Meta Commerce Catalog ID for `catalog_mode` / Product Sets

### WhatsApp Cloud API (`scripts/whatsapp_repurchase.py`)
- `WHATSAPP_CLOUD_TOKEN` — Permanent System User token with `whatsapp_business_messaging`
- `WHATSAPP_PHONE_NUMBER_ID` — Sending WhatsApp Business phone number ID
- `WHATSAPP_BUSINESS_ACCOUNT_ID` — WABA ID for `--action verify` and template inspection

### Shopify Admin API (`scripts/shopify_connector.py`)
- `SHOPIFY_STORE_DOMAIN` *(aliases accepted: `SHOPIFY_DOMAIN`, `MYSHOPIFY_DOMAIN`)* — Your `*.myshopify.com` store domain
- **Path A (Classic Custom App):** `SHOPIFY_ADMIN_TOKEN` *(alias: `SHOPIFY_ACCESS_TOKEN`)*
- **Path B (Dev Dashboard App OAuth Client Credentials):** `SHOPIFY_CLIENT_ID` *(alias: `SHOPIFY_API_KEY`)* and `SHOPIFY_CLIENT_SECRET` *(alias: `SHOPIFY_API_SECRET`)*

### Apify Trend Scraper & Google Ads
- `APIFY_TOKEN` — Optional API token for `trend_scraper.py` (falls back to manual/browser extraction if absent)
- `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CLIENT_ID`, `GOOGLE_ADS_CLIENT_SECRET`, `GOOGLE_ADS_REFRESH_TOKEN`, `GOOGLE_ADS_CUSTOMER_ID` — Optional placeholders for future Google Ads API integration

---

## 3. MCP Configuration Snippets (Gemini, Claude Code & Codex)

Our unified Meta MCP server ([`scripts/meta_mcp_server.py`](../scripts/meta_mcp_server.py)) speaks standard JSON-RPC `2024-11-05` over `stdio` and combines local Docker tools (`meta_verify_connection`, `meta_create_campaign`, `meta_manage_product_sets`, `meta_stage_organic_post`, `meta_call_official_ads_mcp`) with dynamic remote passthrough to `https://mcp.facebook.com/ads`.

Replace `/ABS/PATH/TO/brand-marketing-studio` with your workspace path (on Windows Docker Desktop, e.g., `C:/path/to/brand-marketing-studio`).

### A. Google Gemini / Antigravity (`mcp_config.json`)
Add to your Antigravity / Gemini MCP config:
```json
{
  "mcpServers": {
    "meta-ads": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "-v", "/ABS/PATH/TO/brand-marketing-studio:/workspace",
        "-w", "/workspace",
        "brand-studio-devcontainer:latest",
        "python", "-u", "scripts/meta_mcp_server.py"
      ]
    },
    "canva": {
      "serverUrl": "https://mcp.canva.com/mcp"
    }
  }
}
```
> Install official Google Drive / Workspace plugins from your Antigravity / Gemini marketplace UI if you want read-only Google Drive inspection.

### B. Claude Code (`.mcp.json` in repo root or user config)
```json
{
  "mcpServers": {
    "meta-ads": {
      "type": "stdio",
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "-v", "${PWD}:/workspace",
        "-w", "/workspace",
        "brand-studio-devcontainer:latest",
        "python", "-u", "scripts/meta_mcp_server.py"
      ]
    },
    "canva": {
      "type": "http",
      "url": "https://mcp.canva.com/mcp"
    }
  }
}
```

### C. OpenAI Codex (`~/.codex/config.toml`)
```toml
[mcp_servers.meta-ads]
command = "docker"
args = [
  "run", "--rm", "-i",
  "-v", "/ABS/PATH/TO/brand-marketing-studio:/workspace",
  "-w", "/workspace",
  "brand-studio-devcontainer:latest",
  "python", "-u", "scripts/meta_mcp_server.py"
]

[mcp_servers.canva]
url = "https://mcp.canva.com/mcp"
```

---

## 4. Quick Health Check Commands

Run these inside Docker after populating `.env` (see [`docs/META_SETUP_GUIDE.md`](META_SETUP_GUIDE.md) and [`docs/SHOPIFY_GUIDE.md`](SHOPIFY_GUIDE.md)):

```powershell
# Meta connection + Page / IG / Ad Account / Pixel auto-discovery
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/meta_verify_and_discover.py

# Shopify connection + granted OAuth scopes
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/shopify_connector.py --action verify

# WhatsApp Cloud API phone & template readiness
docker run --rm -v "${PWD}:/workspace" -w /workspace brand-studio-devcontainer:latest `
  python scripts/whatsapp_repurchase.py --action verify
```
