---
name: local-presence
description: Improve a local business's Google Business Profile and reviews. Use to check profile completeness, ask customers for Google reviews over WhatsApp, or draft replies to reviews.
---

# Local Presence (`local-presence`)

Run every command for one client through `scripts/client.sh <client> ...`. Full guide: `docs/LOCAL_CLIENTS.md`.

1. **Profile.** Fill in `clients/<client>/brand/gbp.json` from the client's profile (manager access). Use `null` for anything not checked. Run `python scripts/local_presence.py profile`.
2. **Review requests.** Put the customer list in `clients/<client>/brand/inputs/local/customers.csv` with `name,phone,opted_in,opt_in_source,opt_in_timestamp`. Run `review-requests --file brand/inputs/local/customers.csv`. A person opens each link and presses send.
3. **Review replies.** Put reviews in a CSV with `author,rating,text,replied`. Run `review-replies --file <csv>`. Rewrite each draft in the owner's voice. The owner reads every reply to a review of 3 stars or less.

Rules:
- Ask every customer the same way. Never pick only happy customers, offer rewards, or write reviews.
- Never confirm in a public reply that someone was a patient or client, and never mention their treatment.
- Only message people with recorded WhatsApp consent. Record every STOP with `scripts/whatsapp_repurchase.py --action record-opt-out --phone <number>`.
