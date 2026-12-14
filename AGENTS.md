# AGENTS.md — system-xray (v3.0)

## Scope & Architecture
- Complex system diagnostic framework (`geopolitical` / `government_agency` / `public_company` / `private_company` / `market` / `platform` / `relational`) with **thin deterministic sensors + hard evidence/prediction ledger**.
- Unified CLI entrypoint: `agent/agent.py` (all subcommands run via `python3 -m agent.agent ...`).
- Modules: `agent/tools/collector.py` (SSRF-safe HTML/PDF fetch & liveness check), `agent/tools/query_generator.py` (bilingual aliases, rolling date window, primary source directory), `agent/store/db.py` (schema v3 validation, atomic versioned persistence, cross-run prediction ledger), `agent/tools/render_html.py` (all HTML/SVG rendering & atomic `export_bundle`), `agent/tools/history_compare.py`, `agent/tools/ach_score.py`, `agent/tools/causal_graph.py`. Full workflow: `SKILL.md`.

## Commands
```bash
# Tests
python3 -m pytest -q

# Unified deterministic CLI entrypoints
python3 -m agent.agent --capabilities
python3 -m agent.agent --help
python3 -m agent.agent --list-types
```

## Hard Boundaries
- Never hardcode local user paths (use `Path.home()`) or concrete model version IDs in repo code/configs.
- SSRF guard in `collector.py` must keep blocking loopback/private/link-local while allowing RFC benchmarking Fake-IP ranges (`198.18.0.0/15`, `2001:2::/48`).
- Use `invoke_subagent(TypeName:"self")` (not read-only no-network `research`) for live web collection in Antigravity.
- Never silently overwrite historical files in `~/.system_pathology/data/`; keep same-day multi-versioning and backwards-compatible reads.
