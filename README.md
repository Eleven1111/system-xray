# System-Xray v2.0

*[中文 README](README.zh-CN.md)*

A **seven-dimensional** structural diagnostic framework for complex systems — corporations, government and state-capital institutions, markets, platform ecosystems, geopolitical entities, and **relational systems** (multi-actor interactions such as rivalries, conflicts, alliances, and export-control regimes). Rebuilt natively for **Google Antigravity** (and compatible skill hosts) around **Thick Sensing → Sharp Lens → Thin Deterministic Plumbing**.

> **Design Philosophy**: Turn surface narratives into verifiable structural mechanics without burying judgment under pseudo-quantitative arithmetic. Collect verbatim primary excerpts across heterogeneous/multilingual sources, anchor scores to calibrated reference cases, focus narrative depth on the 2–3 core structural fault lines, and surface key unknowns honestly.

## Highlights (v2.0)

- **Seven-Dimensional Topology + Relational Reinterpretation**: Boundary (D1), Incentives (D2), Information & Feedback (D3), Temporal Metabolism (D4), Legitimacy & Narrative (D5), Coupling & Dependencies (D6), and Power Topology (D7). On `relational` systems, health measures **interaction manageability**, not friendliness.
- **Multi-Source Extraction & Real Network Verification (`agent/tools/collector.py`)**:
  - Auto-detects local CLIs (`defuddle`, `agent-reach`, `xreach`, `gh`, `yt-dlp`) and extracts clean primary text behind an SSRF guard, giving the analyst verbatim 800–1,200 char excerpts instead of lossy 200-char snippets.
  - `--verify-sources` runs real HTTP/content reachability and title/number checks rather than trusting self-reported flags.
  - `normalize_url` strips `www.` and tracking parameters (`utm_*`, `fbclid`, `spm`, etc.) for truthful source deduplication.
- **Bilingual Query Planner (`agent/tools/query_generator.py`)**: Covers 7 active system types and 6 local languages (`zh`/`ar`/`fa`/`ru`/`ja`/`ko`), injects language-matched entity aliases (`--name-en` / `--name-zh` / `--aliases-json`), and uses a rolling 30-day two-month window during days 1–10 of each month.
- **Lightweight Correctness Atoms**:
  - Claim-type staleness thresholds (`officeholder` 7d vs `charter_rule` 730d) + cadence-aware lag checks (`fast` 2d vs `normal` 30d).
  - Symmetric temporal adjudication for `occurrence` vs `persistence` predictions.
  - 55 calibrated analogy cases including 2024–2026 AI compute, frontier-lab governance, export-control rivalry, and state-capital transition cases.
- **One-Shot Deterministic Bundle Export (`agent/tools/render_html.py`)**: The model writes **1 editorial Markdown report + 1 lean JSON record**; Python deterministically compiles an offline self-contained Brookings-style HTML report (inline SVG radar chart, score badges, prediction cards, collapsible URL source audit) and research materials archive.

## Installation & Usage

### Prerequisites
- Python 3.10+ (standard library only; zero `pip install` required)
- Optional local extraction CLIs (auto-detected when installed): `defuddle`, `agent-reach`, `xreach`, `gh`, `yt-dlp`

### Mount as Single-Source Antigravity Skill

```bash
git clone https://github.com/Eleven1111/system-xray.git ~/Claudecode/system-xray
cd ~/Claudecode/system-xray
./scripts/sync_skill.sh
```

`scripts/sync_skill.sh` backs up any existing non-symlink directory and links `~/.gemini/config/plugins/user-skills/skills/system-xray` directly to this repo root. Override the report output directory via `SYSTEM_XRAY_OUTPUT_DIR` (falls back to local Obsidian `System Pathology` vault when unset).

### CLI Reference

```bash
python3 -m agent.agent --capabilities
python3 -m agent.agent --list-types
python3 -m agent.agent -s "ByteDance" -t private_company --name-zh "字节跳动" --queries-only

python3 -m agent.agent --fetch "https://example.com/article"
python3 -m agent.agent --verify-sources --input tmp/sx_brief.json --sample 4

python3 -m agent.agent --danger-zones --input tmp/sx_scores.json
python3 -m agent.agent --ach-score --input tmp/sx_ach.json
python3 -m agent.agent --causal --input tmp/sx_causal.json
python3 -m agent.agent --triage-claims --input tmp/sx_analysis.json
python3 -m agent.agent --alias "中美AI竞争格局" --canonical "中美AI竞争"

python3 -m agent.agent -s "ByteDance" -t private_company --export-bundle \
  --input tmp/sx_report.md --analysis-file tmp/sx_analysis.json \
  --brief-file tmp/sx_brief.json --title "Headline: Subtitle"
```

## Output Structure

| Artifact | Format | Purpose |
|---|---|---|
| `~/.system_pathology/data/{system}/{YYYYMMDD}.json` | JSON | Validated longitudinal record (alias-aware across runs) |
| `{date} {name} 系统诊断.md` | Markdown | Primary editorial diagnostic narrative |
| `{date} {name} 诊断报告.html` | HTML | Offline Brookings-style report compiled deterministically by `render_html.py` |
| `{date} {name} 研究素材.md` | Markdown | Raw source archive, contradictions, and coverage gaps |

## Directory Tree

```text
system-xray/
├── SKILL.md
├── scripts/sync_skill.sh
├── agent/
│   ├── agent.py
│   ├── prompts/           # system.md, researcher-base.md, researcher-sources.md, researcher-modes.md
│   ├── store/db.py
│   └── tools/             # collector.py, query_generator.py, render_html.py, history_compare.py, ach_score.py, causal_graph.py
├── references/            # workflow-and-templates.md, scoring-calibration.md, research-protocol.md, question-banks.md, analogy-cases.json, diagnostic-schema.json
└── tests/
```

## License

MIT
