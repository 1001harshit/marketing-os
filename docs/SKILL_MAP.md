# Skill Map (`docs/SKILL_MAP.md`)

Brand Marketing Studio is organized into **3 clear tiers** ([`ops/PROTOCOL.md`](../ops/PROTOCOL.md)). Run the full **3-Pod Pipeline** when you want end-to-end research, production, blind critic review, and safe launch — or call any **Tier 3 Specialist Tool** directly for single tasks.

---

## Tier 1 — Front Door & Operations (On-Demand)

| Skill | When to Use | Example Prompt | Key Outputs |
|---|---|---|---|
| **`studio-start`** | First session, check HQ, inspect Demo Mode, or route any request | *"start"* / *"what needs my approval?"* | Boots `http://localhost:8765`, checks brand readiness, runs health check, routes user |
| **`brand-setup`** | Onboard a new company (6-Pillar Wizard), synthesize a design system, or ingest files in `brand/inputs/` | *"Onboard my brand"* / *"I dropped new photos & reviews"* | `brand/brand_tokens.json`, `brand/DESIGN.md`, `brand/VOICE.md`, `brand/reviews.md`, cutouts |
| **`team-intake`** | Share offers, budgets, vetoes, competitor notes, or drop assets under any role hat | *"Here is our holiday offer..."* / *"Pin this voice rule"* | Routes by `CEO / Strategist / Designer / Video` hat into `ops/` & `brand/` |
| **`red-flag-watch`** | On-demand read-only anomaly check (pricing bugs, missing cutouts, queue errors, stale approvals) | *"Check red flags"* | `ops/red_flags.csv`, `ops/hq.html` banner |
| **`studio-hq-sync`** | Consume Local HQ feedback (`ops/feedback_queue.jsonl`) & optionally sync allowlisted Google Drive HQ | *"Apply HQ feedback"* / *"Sync Drive HQ"* | Updates `RUN.json` (`Needs-Iteration`), optional allowlisted Drive Docs/Sheet |

---

## Tier 2 — The 3 Independent Agent Pods (`ops/agents/ROSTER.md`)

| Pod | Role in Pipeline | Independent Subagents | File-Baton Handoff Output |
|---|---|---|---|
| **`strategy-pod`** *(Pod 1)* | Market research, VOC win/pain synthesis, Meta/Shopify diagnostics, ICE campaign plan | `market_researcher`, `business_analyst`, `ai_creative_strategist` *(shared)*, `growth_planner`, `red_team_reviewer` *(blind)* | `research_dossier.md`, `strategy_plan.md`, `red_team_review.md`, `WI-xxxx` tickets → **`creative-pod`** |
| **`creative-pod`** *(Pod 2)* | Scroll-stopping statics, carousels, Reels, voiceover/SRT, `v1 ↔ v2` diffs, editable handoff kits | `ai_creative_strategist` *(shared)*, `copywriter`, `graphic_designer` ∥ `video_maker`, `brand_critic` *(blind)* | Gate-G2 `Approved` renders, `handoff/`, `critic_scorecard.md`, `outputs_registry.csv` → **`execution-pod`** |
| **`execution-pod`** *(Pod 3)* | Storefront CRO readiness, channel staging (`PAUSED` Meta Ads, organic IG/FB, optional WhatsApp), live measurement | `website_cro_ops`, `media_planner`, `performance_analyst` | `cro_readiness.md`, `PAUSED` blueprints (`T3`), `T4` launch gate, `ops/learnings.md` → **`strategy-pod`** |

---

## Tier 3 — 15 Standalone Specialist Tool Skills (Used by Pods OR Directly by You)

| Skill | Role | Direct Prompt Example | Primary Outputs |
|---|---|---|---|
| **`ai-visibility`** | AI visibility audits, tracking and website fixes for local businesses | *"Run an AI visibility audit for Smile Dental"* | `outputs/aeo/runs/*/report.html`, `llms.txt`, schema |
| **`local-presence`** | Google Business Profile checks, review requests and reply drafts | *"Check Smile Dental's Google profile"* | `outputs/local/*` |
| **`image-creator`** | Static posts & carousels (`4:5`, `1:1`, `9:16`, `1.91:1`) using real cutouts | *"Create 4:5 Instagram images for Hero Product A"* | `design_*.png`, `hybrid_hero.png`, optional Canva sync |
| **`video-creator`** | Reels, Shorts & video ads (`9:16`, `4:5`, `1:1`, `16:9`) inside safe zones | *"Make a 9:16 Reel for Hero Product A"* | `reel_option_1/2.mp4` + `gemini_video_prompt.md` |
| **`video-effects`** | Add any of **51 face-tracking & person-segmented effects** in Docker | *"Add glitter-spotlight and checklist effects to my founder clip"* | `--still` QA frames + `*_effects.mp4` |
| **`hallmark`** | Anti-slop website / landing page / storefront prototypes & `sloplint.mjs` | *"Build a clean PDP redesign prototype for Hero Product A"* | Interactive HTML/CSS prototype + lint report |
| **`caption-writer`** | `IG1–IG10` hooks, first-125-char fold, carousels, FB & WhatsApp copy | *"Write 3 Instagram captions for Hero Product A"* | Channel-native copy package |
| **`humanizer`** | 4-pass AI-tell & compliance scrubber + 50-point pre-publish audit (`>= 35/50`) | *"Audit and humanize this ad copy"* | Audited copy + 50-pt score |
| **`trend-hook-extractor`** | Viral IG/Pinterest hooks + 26 Reel formulas + hook/beat scorer | *"Extract top hooks for clean skincare Reels"* | `trends_report.json` + scored beat sheets |
| **`paid-ads-creative`** | `3 Hooks × 2 Visual Angles` testing matrices & char-validated ad copy | *"Build a 3×2 Meta ad creative matrix for Hero Product A"* | Character-validated ad matrices |
| **`paid-ads-campaign`** | Plan & stage Meta Paid Ads (`RC / VC / LC / PC` / messaging) in `PAUSED` mode | *"Stage a $40/day Purchase Meta campaign paused"* | `outputs/paid_ads/meta_*_blueprint.json` (`T3`) |
| **`social-publisher`** | Stage, preview HTML, schedule, or publish IG & FB posts (`T4` gated) | *"Stage today's carousel for Instagram preview"* | `outputs/social/social_queue_preview.html` |
| **`whatsapp-broadcaster`** | Opt-in repurchase cadence, HTML preview & `--mock-send` (`T4` gated) | *"Stage Day-45 opt-in restock preview for Hero Product A"* | `outputs/whatsapp/whatsapp_queue_preview.html` |
| **`campaign-analytics`** | Audit Meta Ads (separated Website vs. Messaging tables, fatigue, demographics) | *"Audit our last 30 days of Meta Ads performance"* | `outputs/analytics/*.md` |
| **`shopify-store`** | Pricing bug audit, checkout drop-offs, UTM attribution, catalog sync & CDN upload | *"Audit my Shopify store for pricing bugs and checkout drop-offs"* | `outputs/shopify/shopify_store_audit.md`, `brand/products.json` |
