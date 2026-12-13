# GEMINI.md — Workspace Guardrails (Gemini / Google Antigravity)

Read and follow **[AGENTS.md](AGENTS.md)** — the single source of truth for this repository.

@[Universal Docker-Only Execution Rule](.agents/rules/docker-only-execution.md)
@[Brand Guardrails](.agents/rules/brand-guardrails.md)

Skills are discovered natively from `.agents/skills/`. MCP setup: `docs/MCP_AND_CONNECTORS.md`.


## Tool-Permission & Governance Protection (Antigravity / Gemini / Codex / Claude Code)
- **Protected Governance Files (NEVER self-modify):** AI agents must NEVER edit or overwrite `.claude/settings.json`, `.codex/config.toml`, `ops/approvals.csv`, or `scripts/human_gate.py`.
- **No Inline Bypass:** NEVER use `python -c`, `bash -c`, or ad-hoc inline scripts to invoke `whatsapp_repurchase`, `meta_organic_scheduler`, `meta_ads_campaign_builder`, or `meta_mcp_server` write functions. Always run the documented CLI commands so the host AI tool's human confirmation prompt fires.
- **20-Minute Single-Item Approval TTL:** Every live send/publish/spend command requires ONE exact item ID, matching `--content-hash`, and a fresh timestamp (`<= 20 minutes`).
