---
name: studio-start
description: Front-door guide and setup health check for Brand Marketing Studio. Detects unconfigured brands to launch the 6-Pillar Brand Onboarding Wizard (or Demo Mode), boots Interactive Local HQ (http://localhost:8765), syncs feedback, runs read-only health checks, and routes users to either the 3-Pod pipeline or any standalone lower-level tool skill.
---

# Studio Start (`studio-start`)

Use this skill whenever the user says `"start"`, `"help"`, `"I'm new"`, `"onboard my brand"`, or opens a fresh session.

> **ZERO-SECRET RULE:** NEVER ask the user for API keys in chat and NEVER read or print `.env`. If optional connectors (Meta, Shopify, WhatsApp, Apify) are unset, point the user to `.env.example` to configure `.env` locally.

---

## 1. Check Brand Readiness, Boot Local HQ & Run Read-Only Health Check
Run one consolidated Docker check:
```bash
# Start Docker Interactive HQ Server if not already running on port 8765
docker ps --filter "name=brand-studio-hq" --format "{{.Names}}" | grep -q brand-studio-hq || \
  docker run -d --rm --name brand-studio-hq -p 127.0.0.1:8765:8765 -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest python scripts/hq_server.py --host 0.0.0.0

# Consume Local HQ feedback, run read-only health check, rebuild HQ HTML & check brand readiness
docker run --rm -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest bash -c "
  python scripts/ops.py consume-feedback &&
  python scripts/red_flag_watch.py --mode check &&
  python scripts/build_hq.py &&
  python scripts/onboard_brand.py --status &&
  python scripts/ops.py list --table approvals --status Pending
"
```

---

## 2. Smart First-Run Detection (New Company vs. Active Brand)

Check the output of `python scripts/onboard_brand.py --status`:

### A. If Brand Is Still on Default Template / Demo Mode (`is_configured == false`)
Welcome the user in 4 crisp lines and show:
- **Interactive Local HQ:** `http://localhost:8765` (offline fallback: `ops/hq.html`)
- **Interactive 3-Pod Map:** `docs/orchestration_map.html`
- **Connectors Check (Boolean Only):** List which connectors are currently configured vs. unset (Meta Ads/IG, Shopify, Apify, WhatsApp). Ask which connectors they want enabled and direct them to copy `.env.example` → `.env` and enter those keys **only in their local `.env` file** (never in chat).

Then offer **1 clear choice**:
1. `(Recommended) Onboard My Brand (6-Pillar Guided Setup)` → invokes **`brand-setup`** to collect images, videos, IG, website, fonts, design system *(or synthesize one)*, reviews/ratings (win & pain points), marketing/store baseline, and voice/language/symbols.
2. `Explore the Live Demo Run First` → walk through the pre-loaded Demo Brand run (`RUN.json`, `thinking.md`, `v1 ↔ v2` visual diff, and Local HQ `@Agent` feedback).
3. `Jump Straight Into a Single Tool Skill` → route directly to any lower-level tool (`image-creator`, `video-creator`, `video-effects`, `hallmark`, `caption-writer`, `humanizer`, `trend-hook-extractor`, `paid-ads-campaign`, `shopify-store`, `campaign-analytics`, etc.).

### B. If Brand Is Already Configured (`is_configured == true`)
Show a crisp 8-line briefing:
1. **Local Interactive HQ:** `http://localhost:8765` (plus optional Drive Studio HQ URLs if `ops/drive.json` is configured)
2. **Open Red Flags** (from `red_flag_watch.py`)
3. **Pending Approvals & `@Agent` Iterations** (from `ops/approvals.csv` + `ops/feedback_queue.jsonl`)
4. **Connector Reminder (Boolean Only):** If Meta (`META_ACCESS_TOKEN`) or Shopify (`SHOPIFY_ADMIN_TOKEN` / OAuth) is still unset in `.env` (or listed in `brand/NEXT_SESSION_REMINDERS.md`), show a 1-line reminder that adding them to local `.env` (via `.env.example`, never in chat) unlocks live ad audits, `PAUSED` Meta campaign staging, and Shopify sync.
5. **Route Choice:**
   - `Review Pending Approvals / Apply HQ Iterations`
   - `Run Pod 1: Strategy Pod` (Research dossier, win/pain synthesis, campaign plan & briefs)
   - `Run Pod 2: Creative Pod` (End-to-end statics, carousels, Reels, voiceover/SRT, blind critic & handoff kits)
   - `Run Pod 3: Execution Pod` (Storefront CRO check, PAUSED Meta Ads staging, organic social / optional WhatsApp & measurement)
   - `Use a Standalone Specialist Tool Directly` (see `docs/SKILL_MAP.md`)
   - `Drop Assets or Update Brand Rules` (`team-intake` / `brand-setup`)
