# Brand Marketing Goals & Guardrails (`ops/goals.md`)

> Fill this out during onboarding (or let `brand-setup` scaffold it). Unlike opinionated agency templates, **you decide your own channel split, budget, and cadence**.

## 1. North Star Objectives
- **Primary Goal:** _e.g. Profitable first-time customer orders + repeat purchases_
- **Target Channels:** _e.g. Meta Paid Ads (Website / Messaging), Instagram & Facebook Organic, Shopify CRO, Optional WhatsApp Retention_
- **Daily Budget Cap:** _Unset — CEO/Strategist sets per brand/campaign with explicit ISO-4217 currency (e.g., `Daily Budget Cap: 1500 INR` or `Daily Budget Cap: 50 USD`). All campaigns are staged `PAUSED` until explicit sign-off._

## 2. Storefront & Funnel Guardrails
- **Pricing Accuracy Gate:** `pricing_bugs_count == 0` in `brand/products.json` before sending paid traffic.
- **Offer / Free-Shipping Rule:** _e.g. Free shipping above $50; welcome code `WELCOME10`._
- **Target Hero SKUs:** _List your 1–3 priority SKUs from `brand/products.json`._

## 3. Unit Economics & Spend Safety Thresholds (`brand/products.json` & `ops/red_flag_rules.json`)
- **Average Gross Margin % (after COGS & Fulfillment):** _e.g. `65%` -> Break-Even ROAS = `1.54x`_
- **Expected RTO / Return / Refund Rate %:** _e.g. `10%` -> RTO-Adjusted Break-Even ROAS = `1.71x` (Target Scale Win ROAS `>= 2.14x` across `>= 3` purchases)_
- **Target First-Order CPA / CAC:** _e.g. `$18.00` (Budget Leak flagged at `2x Target CPA` with `0` conversions & `>= 30` link clicks)_
- **Target Cost per Messaging / WhatsApp Chat:** _e.g. `$2.50`_
- **Daily Paid Spend Alert Cap:** _Configured in `ops/red_flag_rules.json` (`thresholds.paid_media.max_daily_spend`)_

## 4. Marketing Strengths & Weaknesses (Auto-Filled When Meta / Shopify APIs Connected)
- **Top Strengths:** _Pending live Meta/Shopify audit (or paste baseline notes here)._
- **Top Weaknesses / Bottlenecks:** _Pending live Meta/Shopify audit (e.g. high cart-to-checkout drop-off, ad fatigue on top creative)._
