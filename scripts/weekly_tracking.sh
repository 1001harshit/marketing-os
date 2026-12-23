#!/usr/bin/env bash
# Weekly AI visibility run for every client. Makes PAID API calls, capped per client by MAX_COST (USD).
# Not scheduled by default. Example cron line, Mondays 07:00:
#   0 7 * * 1  cd /path/to/marketing-os && scripts/weekly_tracking.sh >> weekly.log 2>&1
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
failed=0
for dir in "$ROOT"/clients/*/; do
  [[ -f "$dir/brand/aeo_prompts.json" ]] || continue   # only clients whose questions were set up and reviewed
  slug="$(basename "$dir")"
  echo "== $slug"
  "$ROOT/scripts/client.sh" "$slug" python scripts/aeo_audit.py track --yes --max-cost "${MAX_COST:-3}" </dev/null || { echo "FAILED: $slug"; failed=1; }
done
exit $failed
