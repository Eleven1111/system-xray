# AGENTS.md — system-xray (v2.0)

## Scope & Architecture
- 7-dimension system pathology diagnostic framework (`geopolitical` / `government_agency` / `public_company` / `private_company` / `market` / `platform` / `relational`).
- Deterministic Python tools live in `agent/tools/` (`collector.py`, `query_generator.py`, `history_compare.py`, `ach_score.py`, `causal_graph.py`, `render_html.py`) and storage in `agent/store/db.py` (`~/.system_pathology/data/`). Full workflow: `SKILL.md`.

## Commands
```bash
# Tests
python3 -m pytest -q

# Key deterministic CLI entrypoints
python3 -m agent.tools.collector --capabilities
python3 -m agent.tools.query_generator --help
python3 -m agent.tools.render_html --help
```

## Hard Boundaries
- Never hardcode local user paths (use `Path.home()`) or model IDs in repo code/configs.
- SSRF guard in `collector.py` must keep blocking loopback/private/link-local while allowing RFC benchmarking Fake-IP ranges (`198.18.0.0/15`, `2001:2::/48`).
- Use `invoke_subagent(TypeName:"self")` (not read-only no-network `research`) for live web collection.
