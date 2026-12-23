# Start Here — Brand Marketing Studio

Welcome! This studio gives your team **3 collaborating AI Pods** (with blind critics, glass-box `thinking.md` traces, and `T1–T4` human safety gates) **plus 15 standalone specialist tools** — all running inside Docker with zero host installs.

---

## 1. First Time Here? Just Say `"start"`

Type **`start`** in **Google Antigravity / Gemini**, **Claude Code**, or **OpenAI Codex**. The **`studio-start`** skill automatically:
1. Boots **Interactive Local HQ** at **`http://localhost:8765`** (offline fallback: [`ops/hq.html`](ops/hq.html)).
2. Checks your **6-Pillar Brand Readiness** (`scripts/onboard_brand.py --status`) and runs a read-only health check (`red-flag-watch`).
3. Offers **3 clean entry paths**:
   - **Onboard Your Brand** (`brand-setup` — 6-Pillar Discovery & Design-System Synthesis Wizard)
   - **Inspect the Live Demo Run** (pre-loaded fictional `Acme Care` run inside Local HQ)
   - **Run a Pod or Any Standalone Tool Directly**

> **Zero-Secret Promise:** Agents will **never** ask you to paste API keys in chat. Copy `.env.example` → `.env` locally whenever you're ready to connect Meta, Shopify, Apify, or WhatsApp.

---

## 2. Two Ways to Work (Choose Per Task)

### Mode A — Run the 3-Pod Orchestration Pipeline (End-to-End Campaigns)
| Pod | What It Does | Example Prompt | Hands Off To |
|---|---|---|---|
| **Pod 1: `strategy-pod`** | Live trends, competitor spy, VOC win/pain points, Meta/Shopify baseline, ICE plan + blind Red-Team review | *"Run Strategy Pod for Hero Product A launch"* | `research_dossier.md` + `WI-xxxx` → **`creative-pod`** |
| **Pod 2: `creative-pod`** | Shared strategist → Copywriter (`humanizer`) → Graphic Designer ∥ Video Maker → blind Brand Critic + `v1 ↔ v2` diffs & `handoff/` kits | *"Run Creative Pod on WI-0001"* | Gate-G2 `Approved` renders & kits → **`execution-pod`** |
| **Pod 3: `execution-pod`** | Storefront CRO check → stages `PAUSED` Meta Ads, organic IG/FB, or optional WhatsApp (`T3`) → Owner `T4` sign-off → live measurement | *"Run Execution Pod for WI-0001 on Meta + IG"* | `ops/learnings.md` verdicts → **`strategy-pod`** |

*Visual map:* Open [`docs/orchestration_map.html`](docs/orchestration_map.html) in any browser to click through every agent, handoff, and feedback loop.

### Mode B — Invoke Any of the 13 Lower-Level Tool Skills Directly
| What You Want | Example Prompt | Tool Skill |
|---|---|---|
| **Static Images / Carousels** | *"Create 4:5 Instagram images for Hero Product A"* | `image-creator` |
| **Reels / Short Videos** | *"Make a 9:16 Reel for Hero Product A"* | `video-creator` |
| **51 Talking-Head Video Effects** | *"Add `glitter-spotlight` and `checklist` to my founder clip"* | `video-effects` |
| **Anti-Slop Landing Page / PDP** | *"Build a clean storefront PDP prototype for Hero Product A"* | `hallmark` |
| **Captions & Copy Audit** | *"Write 3 Instagram captions and run a humanizer audit"* | `caption-writer` / `humanizer` |
| **Viral Hooks & Ad Matrix** | *"Extract viral hooks and build a 3×2 Meta ad matrix"* | `trend-hook-extractor` / `paid-ads-creative` |
| **Stage PAUSED Meta Ads** | *"Stage a $40/day Purchase campaign for Hero Product A"* | `paid-ads-campaign` |
| **Stage IG/FB or WhatsApp** | *"Stage today's post preview"* / *"Preview Day-45 restock WA"* | `social-publisher` / `whatsapp-broadcaster` |
| **Analytics & Shopify Audit** | *"Audit last 30 days Meta Ads"* / *"Check Shopify pricing bugs"* | `campaign-analytics` / `shopify-store` |

Full table: [`docs/SKILL_MAP.md`](docs/SKILL_MAP.md).

---

## 3. Zero-Code Drop Folders for Creative Teams (`brand/inputs/`)

Designers, video editors, social managers, and founders never edit code — drop files and speak in plain English (`team-intake` / `brand-setup`):

| Hat / Role | Drop Folder (`brand/inputs/`) |
|---|---|
| **Owner / CEO** | `brand/inputs/ceo/` (offers, budget notes, standing rules) |
| **Strategist / Media Buyer** | `brand/inputs/strategist/`, `brand/inputs/paid_ads/` (`sku_price_sheets/`, `winning_ad_refs/`) |
| **Graphic Designer** | `brand/inputs/graphic_designer/` (`new_packaging/`, `new_cutouts_or_photos/`, `new_fonts/`, `reference_designs/`) |
| **Video Editor** | `brand/inputs/video_editor/` (`b_roll_clips/`, `reference_reels/`, `audio_tracks/`, `overlays_or_transitions/`) |
| **Social / VOC / Reviews** | `brand/inputs/social_and_copy/` (`customer_reviews/`, `past_captions/`, `competitor_screenshots/`) |
