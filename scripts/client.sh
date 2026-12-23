#!/usr/bin/env bash
# Run a command for one client, with only that client's files and keys visible.
#   scripts/client.sh <client> python scripts/aeo_audit.py prompts
#   scripts/client.sh <client> hq            # dashboard; PORT=8766 to change the port
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="${STUDIO_IMAGE:-brand-studio-devcontainer:latest}"
SLUG="${1:-}"; shift || true
[[ "$SLUG" =~ ^[a-z0-9][a-z0-9-]{1,40}$ && $# -gt 0 ]] || { echo "Usage: scripts/client.sh <client> <command...>" >&2; exit 2; }
DIR="$ROOT/clients/$SLUG"
for part in brand ops outputs .env; do
  [[ -e "$DIR/$part" ]] || { echo "clients/$SLUG/$part is missing. Create the client with scripts/new_client.py." >&2; exit 2; }
done
[[ -e "$ROOT/.env" ]] || : > "$ROOT/.env"   # Docker needs a file here to mount over
ARGS=(--rm -v "$ROOT:/workspace" -v "$DIR/brand:/workspace/brand" -v "$DIR/ops:/workspace/ops"
      -v "$DIR/outputs:/workspace/outputs" -v "$DIR/.env:/workspace/.env" --tmpfs /workspace/clients -w /workspace)
# Optional agency-wide keys (AI engines), shared by all clients. A client's own .env wins.
[[ -f "$ROOT/.env.agency" ]] && ARGS+=(--env-file "$ROOT/.env.agency")
[[ -t 0 && -t 1 ]] && ARGS+=(-it)
if [[ "$1" == "hq" ]]; then
  PORT="${PORT:-8765}"
  echo "Dashboard for $SLUG: http://localhost:$PORT (Ctrl+C to stop)"
  exec docker run "${ARGS[@]}" --name "studio-hq-$SLUG" -p "127.0.0.1:$PORT:8765" "$IMAGE" python scripts/hq_server.py --host 0.0.0.0
fi
exec docker run "${ARGS[@]}" "$IMAGE" "$@"
