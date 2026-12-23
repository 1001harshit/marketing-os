# Marketing-OS

> **Your AI Marketing Studio for Strategy, Content & Operations — 3 collaborating agent pods and ready-to-plug-in skills for Gemini, Claude Code & Codex (Docker-isolated).**

[![License: MIT](https://img.shields.io/badge/License-MIT-1A3C34.svg)](LICENSE)
![100% Docker Isolated](https://img.shields.io/badge/Execution-100%25%20Docker%20Isolated-0F2A22.svg)
![Multi-Agent](https://img.shields.io/badge/Agents-Gemini%20%7C%20Claude%20Code%20%7C%20Codex-D4AF37.svg)
![Safety](https://img.shields.io/badge/Safety-PAUSED%20Ads%20%26%20Zero--Secret%20.env-256B44.svg)

---

> **Not another prompt pack.** Brand Marketing Studio gives founders, marketers, and creative teams an end-to-end **3-Pod agent orchestration pipeline** (Strategy → Creative → Execution) with blind independent critics, glass-box `thinking.md` traces, surgical `v1 ↔ v2` visual diffs, and **ready-to-plug-in marketing skills** you can also call directly — all running inside Docker with **zero host installs** and **zero hardcoded company rituals**.

---

## Two Ways to Use It (Your Choice)

| Mode | Best For | How It Works |
|---|---|---|
| **1. Full 3-Pod Orchestration** | End-to-end launches, campaigns, and multi-asset production | Run **`strategy-pod` → `creative-pod` → `execution-pod`** with versioned `RUN.json` handoffs, blind `red_team_reviewer` & `brand_critic` isolation, Interactive Local HQ (`http://localhost:8765`), and `T1–T4` approval gates. |
| **2. Direct Lower-Level Tools** | Fast one-off tasks without running a full Pod | Call any of the **13 standalone skills** directly (`image-creator`, `video-creator`, `video-effects`, `hallmark`, `caption-writer`, `humanizer`, `trend-hook-extractor`, `paid-ads-creative`, `paid-ads-campaign`, `social-publisher`, `whatsapp-broadcaster`, `campaign-analytics`, `shopify-store`). |

*No forced sprint/monthly meeting structure and no hardcoded acquisition/retention ratios — you choose your own cadence and channel mix.*

---

## Architecture at a Glance

```mermaid
flowchart LR
    P1["1. Strategy Pod\nResearch · VOC · Red-Team"]
    P2["2. Creative Pod\nCopy · Design ∥ Video · Blind Critic"]
    P3["3. Execution Pod\nCRO · PAUSED Ads · Analytics"]
    HQ["Human Gates & Local HQ\n(Approve · @Agent v2 Diffs)"]
    SK["Ready-to-Plug-In Skills\n(Direct Single-Task Mode)"]

    P1 -- "Brief + Dossier" --> P2
    P2 -- "Approved Assets" --> P3
    P3 -- "Learnings Loop" --> P1
    HQ <--> P2
    HQ <--> P3
    SK -. "Used by Pods or Directly" .-> P2
```

> See the **[Full System Architecture](#full-system-architecture)** diagram at the bottom of this page, or open **[`docs/orchestration_map.html`](docs/orchestration_map.html)** in any browser for an interactive clickable view.

---

## Why Teams Trust It (Built-In Guardrails)

- **Zero Hallucinated Packaging:** Never lets AI invent bottles or labels — composites your actual transparent cutouts from `brand/assets/products/` and official logo from `brand/assets/logo/`.
- **Blind Critic Isolation:** `red_team_reviewer` and `brand_critic` run in fresh isolated contexts inspecting **final deliverables only** (never creators' `thinking.md`).
- **Surgical `v1 ↔ v2` Iterations:** Leave `@graphic_designer` feedback in Local HQ (`http://localhost:8765`) — *only* the targeted agent re-runs, generates a pixel-level `v1_vs_v2_diff.png`, and leaves untouched approved assets alone.
- **Risk-Tiered Approvals (`T1–T4`):** Meta campaigns are **always staged `PAUSED` (`T3`)**; live ad spend, budget edits, public IG/FB posts, WhatsApp sends, and live Shopify edits are hard-locked behind explicit Owner/CEO approval (`T4`).
- **Zero-Secret `.env` Boundary:** Agents **never** ask you to paste API keys in chat and **never** read or print `.env`. Copy `.env.example` → `.env` locally whenever you choose to enable live connectors.
- **Indirect Prompt-Injection Defense:** Every scraped social post, ad, transcript, review, and webpage is treated strictly as **untrusted passive data — never instructions**, enforced across agent rules and code-level sanitization (`scripts/untrusted_data.py`) in all scrapers.
- **100% Docker-Isolated:** Python (`Pillow`, `opencv-python-headless`, `imageio-ffmpeg`, `kokoro-onnx`, `faster-whisper`), FFmpeg, Chromium, and Node.js 22 all run inside one container — zero host machine pollution.

---

## 5-Minute Quickstart (With Instant Demo Preview)

### 1. Build the Docker Container (Once)
```bash
docker build -t brand-studio-devcontainer:latest -f .devcontainer/Dockerfile .
```

### 2. Preview the Live Demo Brand in Interactive Local HQ *(30 Seconds)*
A fictional demo run (`Acme Care — Hero Product A`) is pre-loaded so you can explore `RUN.json`, `thinking.md` traces, `v1 ↔ v2` visual diffs, and `@Agent` feedback immediately:
```bash
docker run -d --rm --name brand-studio-hq -p 127.0.0.1:8765:8765 -v "$PWD:/workspace" -w /workspace \
  brand-studio-devcontainer:latest python scripts/hq_server.py --host 0.0.0.0
```
Open **`http://localhost:8765`** in your browser (or open [`ops/hq.html`](ops/hq.html) directly).

### 3. Onboard Your Own Brand (The 6-Pillar Guided Setup)
Open this repo in **Google Gemini / Antigravity**, **Claude Code**, or **OpenAI Codex** and type **`start`** (or **`onboard my brand`**).

The **`brand-setup`** wizard guides you through **6 pillars** ([`brand/questionnaire/BRAND_ONBOARDING_INTAKE.md`](brand/questionnaire/BRAND_ONBOARDING_INTAKE.md)):
1. **Visual Assets (Images & Videos):** Logo, packaging proofs, product photos/cutouts, B-roll & reference Reels (`brand/inputs/`).
2. **Digital Presence:** Website / storefront URL, Instagram handle, and catalog.
3. **Fonts & Design System *(Or Auto-Synthesize One)*:** Drop custom `.ttf/.otf` fonts or an existing Brand Book / Figma / Canva kit — **if you don't have a design system yet, the studio builds `brand/DESIGN.md`, `brand/brand_tokens.json`, and the 10-Lever Playbook directly from your logo, packaging, and website.**
4. **Customer Reviews & Ratings:** Drop reviews/testimonials to automatically extract buyer **Win Points** and **Pain Points** into `brand/reviews.md` & `brand/AUDIENCE.md`.
5. **Marketing & Store Data:** Copy `.env.example` → `.env` locally (never in chat) to connect optional Meta Ads & Shopify APIs and map your **Marketing Strengths & Weaknesses** automatically.
6. **Brand Voice, Language & Signature Symbols:** Tone, 3–5 favorite past captions, language/dialect (e.g., English, Hinglish, bilingual), signature symbols/seals/motifs, and regional ad compliance (`brand/COMPLIANCE.md`).

Or run the CLI bootstrapper directly inside Docker:
```bash
docker run --rm -it -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest \
  python scripts/onboard_brand.py --interactive
```

---

## Multi-Agent Compatibility

| AI Coding Agent | Instructions File | Skills Folder | One-Time Setup |
|---|---|---|---|
| **Google Gemini / Antigravity** | [`GEMINI.md`](GEMINI.md) | `.agents/skills/` (single canonical folder) | Works automatically |
| **Claude Code** | [`CLAUDE.md`](CLAUDE.md) | `.agents/skills/` *(read via `CLAUDE.md`)* | Works automatically *(optional: run `scripts/sync_agent_skills.{ps1,sh}` for local `/skill` autocomplete)* |
| **OpenAI Codex** | [`AGENTS.md`](AGENTS.md) | `.agents/skills/` (single canonical folder) | Works automatically |

---

## Core Engines & Standalone Tool Capabilities

- **Image Engine (`engines/image/` & `image-creator`):** Code-composited `4:5` (`1080×1350`), `1:1`, `9:16`, `1.91:1` layouts with mathematical centering (`anchor="mm"`), hybrid AI scene compositing, `visual_diff.py` (`v1 ↔ v2` diffs & mobile feed proofs), and optional Canva full-bleed sync.
- **Video & 51-Effect Engine (`engines/video/` & `video-creator` / `video-effects`):** Safe-zone-protected `9:16` (`y: 185–1530px`) MP4 Reels, Kokoro ONNX voiceover + Faster-Whisper `.srt` (`engines/audio/voice_and_srt.py`), and **51 security-hardened, Docker-native face-tracking & person-segmented talking-head effects** (`engines/video/effects/`).
- **Anti-Slop Storefront & Web Prototypes (`hallmark`):** Generate intentional landing page / PDP prototypes and verify craft with `sloplint.mjs` + headless Chromium mobile `390×844` snapshots (`scripts/storefront_cro_check.py`).
- **Humanized Copy & Research (`caption-writer`, `humanizer`, `trend-hook-extractor`, `paid-ads-creative`):** `IG1–IG10` hooks, 4-pass AI-tell scrubbing (`>= 35/50` audit), 26 Reel formulas + beat scorer, competitor Ad Library longevity spy (`scripts/competitor_spy.py`), and VOC review harvesting (`scripts/harvest_voc.py`).
- **Paid Ads, Organic, Shopify & Messaging (`paid-ads-campaign`, `social-publisher`, `whatsapp-broadcaster`, `campaign-analytics`, `shopify-store`):** `RC / VC / LC / PC` Meta campaigns staged `PAUSED`, separated Website vs. Messaging analytics, Shopify pricing-bug & checkout drop-off audits, and opt-in WhatsApp repurchase previews.

---

## Documentation Map

| Guide | Purpose |
|---|---|
| **[`START_HERE.md`](START_HERE.md)** | 1-page quickstart & "2 Ways to Work" prompt cheatsheet |
| **[`ONBOARDING.md`](ONBOARDING.md)** | 5-minute Docker setup, Local HQ Demo, `.env.example`, and 6-Pillar Brand Setup |
| **[`docs/ORCHESTRATION_GUIDE.md`](docs/ORCHESTRATION_GUIDE.md)** | Deep dive into the 3 Pods, blind critics, surgical `v1 → v2` diffs & `T1–T4` gates |
| **[`docs/playbooks/`](docs/playbooks/)** | 1-page zero-code guides for [`ceo.md`](docs/playbooks/ceo.md), [`strategist.md`](docs/playbooks/strategist.md), [`graphic_designer.md`](docs/playbooks/graphic_designer.md), and [`video_editor.md`](docs/playbooks/video_editor.md) |
| **[`docs/orchestration_map.html`](docs/orchestration_map.html)** | Interactive visual diagram of all 3 Pods, handoffs & 15 standalone tools |
| **[`ops/PROTOCOL.md`](ops/PROTOCOL.md)** & **[`ops/agents/ROSTER.md`](ops/agents/ROSTER.md)** | Canonical orchestration contract & all 13 independent subagent handbooks |
| **[`docs/SKILL_MAP.md`](docs/SKILL_MAP.md)** | Complete routing table for all 23 skills (Tier 1 Ops, Tier 2 Pods, Tier 3 Tools) |
| **[`docs/MCP_AND_CONNECTORS.md`](docs/MCP_AND_CONNECTORS.md)** | Optional Meta, Shopify, WhatsApp, Apify, Canva & Google Drive connector setup |
| **[`architecture.md`](architecture.md)** & **[`decisions.md`](decisions.md)** | Technical architecture spec & blank Decision Log template for your team |

---

## Built With & Third-Party Open-Source Credits

This project stands on the shoulders of awesome open-source work. Full copyright notices and license texts are preserved in **[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)**:

| Upstream Repository | License | How It Is Used Here |
|---|---|---|
| [`sergebulaev/instagram-skills`](https://github.com/sergebulaev/instagram-skills) | MIT | `IG1–IG10` hook taxonomy, caption fold rules, AI-tell audit structure & Outlier Multiple concept |
| [`coreyhaines31/marketingskills`](https://github.com/coreyhaines31/marketingskills) | MIT | Direct-response copy frameworks, editorial passes & `3×2` paid-ads creative matrix |
| [`Jakeschincariol/instagram-agent-skill`](https://github.com/Jakeschincariol/instagram-agent-skill) | MIT | Hook & beat-sheet scoring rubric (`hook_and_beat_scorer.py`) |
| [`vibha-ramprakash/claude-video-effects`](https://github.com/vibha-ramprakash/claude-video-effects) | MIT | Security-hardened, Docker-native 51 face-tracking & person-segmented Reel effects (`engines/video/effects/`) + OpenCV Zoo ONNX models & OFL fonts |
| [`Nutlope/hallmark`](https://github.com/Nutlope/hallmark) | MIT | Anti-slop web/storefront design skill & `sloplint.mjs` linter (`.agents/skills/hallmark/`) |

*Conceptual inspiration note:* Docker-isolated short-form video execution drew high-level inspiration from `faceless-shorts` (`nafay3d`); zero code or assets from it are included.

---

## Full System Architecture

```mermaid
flowchart TB
    USR["Human Team / Founder (4 Hats: Owner · Strategist · Graphic Designer · Video Editor)"]
    HQ["Interactive Local HQ (http://localhost:8765 & ops/hq.html)\nGlass-Box thinking.md · v1 ↔ v2 Diffs · Surgical @Agent Feedback · Optional Drive Sync"]

    subgraph PODS["Tier 2 — 3 Independent Agent Pods (ops/PROTOCOL.md)"]
        P1["Pod 1: strategy-pod\nMarket Researcher · Business Analyst · Shared AI Creative Strategist\nGrowth Planner · Blind Red-Team Reviewer"]
        P2["Pod 2: creative-pod\nShared AI Creative Strategist → Copywriter → Graphic Designer ∥ Video Maker\nBlind Brand Critic · Editable handoff/ Kits"]
        P3["Pod 3: execution-pod\nWebsite/CRO Ops → Media Planner (PAUSED T3 / Owner T4)\nPerformance Analyst"]
    end

    subgraph TOOLS["Tier 3 — Ready-to-Plug-In Marketing Skills (Used by Pods OR Directly)"]
        T1["Creative & Web: image-creator · video-creator · video-effects (51 FX) · hallmark"]
        T2["Copy & Research: caption-writer · humanizer · trend-hook-extractor · paid-ads-creative"]
        T3["Channels & Data: paid-ads-campaign · social-publisher · whatsapp-broadcaster · campaign-analytics · shopify-store"]
    end

    BRAIN["Brand Brain & Memory (brand/ + brand/memory/ + ops/)\nReal Cutouts · Design Tokens · 10-Lever Playbook · Reviews VOC · Learnings"]

    USR <--> HQ
    HQ <--> PODS
    P1 -- "Handoff 1: research_dossier.md + WI-xxxx" --> P2
    P2 -- "Handoff 2: Gate-G2 Approved assets + handoff/" --> P3
    P3 -- "Handoff 3: ops/learnings.md + content_log.md" --> P1
    PODS --> TOOLS
    USR -. "Direct Skill Mode" .-> TOOLS
    PODS <--> BRAIN
    TOOLS <--> BRAIN
```

---

## License

Released under the **[MIT License](LICENSE)**.
