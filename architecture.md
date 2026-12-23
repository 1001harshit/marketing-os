# Architecture Specification (`architecture.md`)

Technical specification of **Brand Marketing Studio** — a local-first, Docker-isolated, 3-Pod multi-agent marketing and creative studio with 13 directly callable specialist tools.

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
    POC["Founder / Marketing Team (4 Zero-Code Hats: Owner · Strategist · Graphic Designer · Video Editor)"]

    subgraph Surfaces["Human Review Surfaces"]
        HQ["Interactive Local HQ (http://localhost:8765 & ops/hq.html)"]
        DRV["Optional Google Drive Studio HQ Sync (Allowlisted in ops/drive.json)"]
    end

    subgraph Tier1["Tier 1 — Front Door & Operations (.agents/skills/)"]
        CMD["studio-start · brand-setup (6-Pillar Onboarding) · team-intake · red-flag-watch · studio-hq-sync"]
    end

    subgraph Tier2["Tier 2 — 3 Independent Agent Pods (ops/agents/)"]
        P1["Pod 1: strategy-pod\n(Researcher · Analyst · Shared AI Creative Strategist · Planner · Blind Red-Team)"]
        P2["Pod 2: creative-pod\n(Shared AI Creative Strategist → Copywriter → Designer ∥ Video → Blind Brand Critic)"]
        P3["Pod 3: execution-pod\n(Website/CRO Ops → Media Planner · PAUSED T3 / Owner T4 → Performance Analyst)"]
    end

    subgraph Tier3["Tier 3 — 15 Standalone Specialist Tools & Docker Engines"]
        ENG["Docker Engines (engines/ & scripts/)\nPillow · FFmpeg · 51 ONNX Video FX · Kokoro · Faster-Whisper · Chromium · Hallmark"]
        BRAIN["Brand Brain & Persistent Memory\nbrand/ (tokens, DESIGN.md, VOICE.md, reviews.md, inputs/) · brand/memory/ · ops/"]
    end

    POC <--> Surfaces
    Surfaces <--> Tier1
    Tier1 --> Tier2
    P1 --> P2 --> P3 --> P1
    Tier2 --> ENG
    POC -. "Direct Tool Invocation" .-> ENG
    Tier2 <--> BRAIN
```

---

## 2. Repository Directory Map

```text
brand-marketing-studio/
├── AGENTS.md                         # Single source of truth for Gemini, Claude Code & Codex
├── GEMINI.md / CLAUDE.md / AGENT.md  # Agent entry pointers
├── README.md                         # Visual GitHub homepage & quickstart
├── START_HERE.md & ONBOARDING.md     # 1-page quickstart & 6-pillar onboarding guide
├── THIRD_PARTY_NOTICES.md            # Full MIT/Apache/OFL upstream attributions
├── .env.example                      # Local credential template (NEVER commit .env)
├── .devcontainer/Dockerfile          # All Python, FFmpeg, Chromium & Node 22 dependencies
│
├── ops/                              # ORCHESTRATION BRAIN & 13 SUBAGENT HOMES
│   ├── PROTOCOL.md                   # 3-Pod handoffs, 6-stage lifecycle, T1–T4 gates, v1→v2 rules
│   ├── goals.md & team.md            # Brand goals & 4 zero-code hats
│   ├── backlog.csv & approvals.csv   # ICE pipeline queue & G1/G2/G3-T4 gate ledger
│   ├── feedback_queue.jsonl          # Surgical @Agent iteration queue from Local HQ
│   ├── red_flags.csv & red_flag_rules.json
│   ├── learnings.md                  # Validated experiment verdicts (Handoff 3 -> Pod 1)
│   ├── drive.json                    # Optional allowlisted Drive Studio HQ config (empty default)
│   ├── hq.html                       # Built Interactive/Offline Local HQ dashboard
│   ├── workflows/creative_pod_run.py # Parallelizable Creative Pod workflow script
│   └── agents/                       # ROSTER.md + 13 subagent homes (HANDBOOK, journal, lessons)
│
├── brand/                            # BRAND TRUTH & PERSISTENT MEMORY
│   ├── brand_tokens.json & DESIGN.md # Dynamic palettes, typography, 10-Lever Playbook & Loop 4 Log
│   ├── VOICE.md, AUDIENCE.md, COMPLIANCE.md, products.json, sku_assets.json, reviews.md
│   ├── memory/                       # human_directives.md, content_log.md, benchmarks.md, critique_log.md
│   ├── questionnaire/                # BRAND_ONBOARDING_INTAKE.md, QUESTION_BANK.md, CREATIVE_BRIEF_TEMPLATE.md
│   ├── assets/                       # logo/, fonts/, packaging_hd/, products/<sku>/
│   └── inputs/                       # Zero-code drop folders (ceo/, strategist/, graphic_designer/, video_editor/, social_and_copy/, paid_ads/, whatsapp/)
│
├── .agents/skills/                   # Single canonical folder for all 23 skills (Gemini, Claude Code & Codex)
├── engines/                          # Docker Pillow, FFmpeg, 51 ONNX Video FX, Kokoro/Whisper audio & visual_diff
├── scripts/                          # ops.py, hq_server.py, build_hq.py, onboard_brand.py, red_flag_watch.py, Meta/Shopify/WA/VOC/CRO CLIs & tests/
├── docs/                             # SKILL_MAP.md, ORCHESTRATION_GUIDE.md, orchestration_map.html, assets/, setup guides
└── outputs/                          # outputs_registry.csv + demo_pod_hero_product_a/ + generated runs
```

---

## 3. Core Technical Guarantees

1. **Docker-Isolated Reproducibility:** Every render, audio synthesis, video-effect pass, Chromium capture, and test suite executes inside `brand-studio-devcontainer:latest` mounting `"$PWD:/workspace"`.
2. **Mathematical Centering & Safe Zones:** All static layouts anchor text with `anchor="mm"` on dynamic canvas coordinates `(CX = W // 2)`. All `9:16` Reels enforce `y: 185–1530px` and `x < 940px` clear zones, verifiable via `engines/common/visual_diff.py safezone`.
3. **Interactive Local HQ Security:** `scripts/hq_server.py` serves strictly from `ops/`, `outputs/`, `docs/`, and `brand/assets/`, hard-blocking path traversal, dotfiles, and `.env` with `403`.
4. **Zero-Secret Isolation:** `.env` is ignored by `.gitignore` and `.geminiignore`. Scripts read `.env` silently in memory inside Docker and never echo secrets.
