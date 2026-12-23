---
name: social-publisher
description: Stage, preview, schedule, or publish organic Instagram and Facebook posts, carousels, and Reels with mandatory pre-publish copy audit and explicit user approval.
---

# Social Publisher (`social-publisher`)

Use this skill when the user wants to post, schedule, or stage organic content to Instagram or Facebook.

---

## 1. Load Context
Read:
- `brand/VOICE.md`, `brand/COMPLIANCE.md`
- `brand/questionnaire/QUESTION_BANK.md`
- `outputs/outputs_registry.csv` (to locate recent ready-to-post assets)

---

## 2. Intake (From `QUESTION_BANK.md`)
Ask in one `ask_question` call (skipping any already answered):
`PUB-WHAT`, `PUB-WHERE`, `PUB-WHEN`

---

## 3. Execute
1. **Pre-Flight Connection Check:** Verify Meta connection via `meta_ads:meta_verify_connection` (or `scripts/meta_verify_and_discover.py` in Docker) if pushing a draft or publishing. If expired, direct the user to `docs/META_SETUP_GUIDE.md` (never read `.env`).
2. **Copy Audit:** Run `humanizer` (`--mode audit`) on the selected caption before staging.
3. **Stage Locally First:** Run in Docker:
   ```bash
   docker run --rm -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest \
     python scripts/meta_organic_scheduler.py --action stage --sku-id <handle> \
     --platforms <IG+FB|IG|FB> --media-type <IMAGE|CAROUSEL|REELS> \
     --media-path <path> --caption "<audited_caption>" --schedule-time "<YYYY-MM-DD HH:MM>"
   ```
   This updates `outputs/social_schedule_queue.csv` and `outputs/social_queue_preview.html`.

---

## 4. Review Gate (Mandatory Before Any Live Action)
Show the staged `post_id`, media path, platform(s), schedule time, and final caption (plus `outputs/social_queue_preview.html`).
- **Facebook** accepts local file uploads (`--media-path`) and supports unpublished Drafts (`--action push-fb-draft`) and Scheduling (10 min – 30 days ahead).
- **Instagram** Graph API requires a **public HTTPS URL** (`--public-url`, or pass `--auto-shopify-cdn` to upload into Admin **Content -> Files** CDN without publishing anything on the website storefront) and publishes immediately when `publish-approved` is called (no native IG draft API).
- If `PUB-WHEN` is **Stage only**, stop here (`PENDING_APPROVAL`).
- If **Schedule / Publish**, **wait for explicit user confirmation** in this session, then run:
  1. The user approves it in their own terminal: `docker run -it ... --action approve --post-id <POST-ID> --content-hash <HASH>` (they type the phrase shown; never do this for them)
  2. `--action publish-approved --post-id <POST-ID> --content-hash <HASH> --dry-run` (optional pre-flight validation)
  3. `--action publish-approved --post-id <POST-ID> --content-hash <HASH> --confirm-live` (only after final yes!)

---

## 5. Hand-Off
Report the resulting post/draft ID or queue status, and suggest `campaign-analytics` (`--scope organic`) to track engagement later.
