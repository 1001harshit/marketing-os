---
name: whatsapp-broadcaster
description: Configure per-SKU repurchase frequencies, stage opt-in buyer repurchase reminders, inspect previews, run offline mock/dry-run validation, and send approved template messages via Meta WhatsApp Cloud API.
---

# WhatsApp Repurchase & Broadcaster (`whatsapp-broadcaster`)

Use this skill when the user wants to set per-product repurchase frequencies, identify due past buyers, preview WhatsApp repurchase reminders, run mock/stub tests, or send approved Cloud API template messages.

---

## 1. Load Context
Read:
- `brand/VOICE.md`, `brand/COMPLIANCE.md`
- `brand/products.json`, `brand/whatsapp_repurchase_rules.json`
- `brand/questionnaire/QUESTION_BANK.md`

---

## 2. Intake (From `QUESTION_BANK.md`)
Ask in one `ask_question` call (skipping any already answered):
`WA-TASK`, `WA-FREQ`, `WA-SEND`

---

## 3. Execute Inside Docker

1. **Configure Frequency Rules (Per SKU):**
   Update `brand/whatsapp_repurchase_rules.json` via Docker or inspect existing settings:
   ```bash
   docker run --rm -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest \
     python scripts/whatsapp_repurchase.py --action set-rule --sku-id <handle> --repurchase-days <days>
   ```
   Use `--action list-rules` to view all SKU frequencies, template names, and quantity-scaling settings.

2. **Copy Compliance Check:**
   Run `humanizer` (`--mode audit`) on any customized `offer_hook` or template copy before staging.

3. **Plan & Stage Due Repurchase Reminders (`PENDING_APPROVAL`):**
   ```bash
   docker run --rm -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest \
     python scripts/whatsapp_repurchase.py --action plan-repurchase \
     --input-csv <csv_path> --mode <mock|live>
   ```
   Automatically enforces:
   - Explicit `opt_in=true` requirement
   - E.164 phone normalization
   - Cycle calculation (`repurchase_days * qty` when `scale_by_qty` is enabled)
   - Exclusion of buyers who already repurchased that SKU more recently
   - Cooldown protection (`min_days_between_reminders`) and duplicate-order suppression

---

## 4. Review & Delivery Gate (Mandatory)

Show the user:
- Breakdown counts (`outputs/whatsapp_plan_report.md`)
- Rendered messages & receiver list (`outputs/whatsapp_queue_preview.html`)
- Staged `reminder_id`(s) (`outputs/whatsapp_repurchase_queue.csv`, status `PENDING_APPROVAL`)

Never send live messages without explicit approval:
1. The user approves one item at a time in their own terminal: `docker run -it ... --action approve --reminder-id <ID> --content-hash <HASH>` (they type the phrase shown; never do this for them)
2. Validate safely:
   - Offline mock send: `--action send-approved --reminder-id <ID> --mock`
3. **Live Cloud API send (explicit confirmation required + `.env` configured):**
   - Only after explicit final confirmation in chat: `--action send-approved --reminder-id <ID> --content-hash <HASH> --confirm-live`

---

## 5. Hand-Off
Report staged, mocked, dry-run, or live sent IDs (`wamid.*`) and highlight any skipped rows (`OPTED_OUT`, `ALREADY_REPURCHASED`, `INVALID_PHONE`, `COOLDOWN_ACTIVE`).
