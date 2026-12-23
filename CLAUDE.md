# CLAUDE.md

Read and follow **[AGENTS.md](AGENTS.md)** — the single source of truth for this repository.

@AGENTS.md
@.agents/rules/docker-only-execution.md
@.agents/rules/brand-guardrails.md

## Claude Code Specifics
- **Single Skills Folder (Zero Duplication):** All 23 skills live canonically in `.agents/skills/<skill-name>/SKILL.md` (routing table: `docs/SKILL_MAP.md`). Read the matching `.agents/skills/<name>/SKILL.md` directly before executing a task.
- *(Optional)* If you also want native `/skill` slash-command autocomplete in Claude Code, run `scripts/sync_agent_skills.ps1` (Windows) or `./scripts/sync_agent_skills.sh` (macOS/Linux) once to mirror `.agents/skills/` into `.claude/skills/` (gitignored).
- Execute all scripts through Docker (`docker run --rm -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest ...`). Never install packages on the host.
- Never ask for API keys in chat and never read or print `.env`. MCP setup: `docs/MCP_AND_CONNECTORS.md`.
