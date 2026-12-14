"""
Tool: 确定性 Markdown → Brookings/CSIS 智库风格 HTML 报告编译器（零外部依赖）

v3.0 职责边界：
  所有展示层代码（HTML/CSS 模板、SVG 雷达图、信源探活审计折叠块、HTML 落盘与原子打包）
  统一收拢在本模块，彻底解耦 agent/store/db.py。
"""

from __future__ import annotations

import math
import re
from datetime import datetime
from pathlib import Path
from textwrap import dedent

from agent.store.db import (
    OBSIDIAN_DIR,
    _atomic_write_text,
    _tier_num,
    process_warnings,
    save_analysis,
    save_research_materials,
    save_to_obsidian,
    validate_analysis,
)
from agent.tools.collector import normalize_url

_DIMENSION_LABELS = {
    'D1': '边界结构',
    'D2': '激励机制',
    'D3': '信息与反馈',
    'D4': '演化能力',
    'D5': '合法性与叙事',
    'D6': '耦合与依赖',
    'D7': '权力结构',
}

_EXEC_HEADING_RE = re.compile(r'^(执行摘要|决策摘要|核心摘要|executive\s+summary)\b', re.IGNORECASE)
_SCORE_BADGE_RE = re.compile(
    r'(?<!\w)(?:评分[：:]\s*)?(?:\[([1-5])\/5(?:\s*([↑↓→]))?\]|([1-5])\/5)'
)
_LINK_RE = re.compile(r'\[([^\]]+)\]\((https?://[^)\s]+)\)')
_BOLD_RE = re.compile(r'\*\*([^*]+)\*\*')
_ITALIC_RE = re.compile(r'(?<!\*)\*([^*]+)\*(?!\*)')
_CODE_RE = re.compile(r'`([^`]+)`')
_ALERT_MAP = {
    'CAUTION':   ('callout-red',   '警示'),
    'WARNING':   ('callout-red',   '风险提示'),
    'IMPORTANT': ('callout-amber', '关键提示'),
    'TIP':       ('callout-green', '建议'),
    'NOTE':      ('callout-green', '说明'),
}

# ── Brookings/CSIS 智库风格离线自包含 HTML 模板 ──

_HTML_TEMPLATE = dedent("""\
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{
    --blue-900: #0a2540;
    --blue-700: #1a3a5c;
    --blue-500: #2563eb;
    --blue-100: #dbeafe;
    --blue-50:  #eff6ff;
    --red-600:  #dc2626;
    --amber-500:#f59e0b;
    --green-600:#16a34a;
    --gray-50:  #f9fafb;
    --gray-100: #f3f4f6;
    --gray-200: #e5e7eb;
    --gray-300: #d1d5db;
    --gray-600: #4b5563;
    --gray-800: #1f2937;
    --font-serif: 'Source Serif 4', 'Songti SC', 'Noto Serif CJK SC', 'STSong', 'Georgia', serif;
    --font-sans: -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Segoe UI', sans-serif;
  }}

  * {{ margin: 0; padding: 0; box-sizing: border-box; }}

  body {{
    font-family: var(--font-serif);
    color: var(--gray-800);
    background: #fff;
    line-height: 1.7;
    max-width: 900px;
    margin: 0 auto;
    padding: 40px 32px 80px;
  }}

  .header-bar {{
    border-top: 4px solid var(--blue-900);
    padding-top: 24px;
    margin-bottom: 40px;
  }}
  .header-bar .institute {{
    font-family: var(--font-sans);
    font-size: 12px;
    letter-spacing: 2px;
    text-transform: uppercase;
    color: var(--gray-600);
    margin-bottom: 8px;
  }}
  .header-bar h1 {{
    font-size: 28px;
    font-weight: 700;
    color: var(--blue-900);
    line-height: 1.3;
    margin-bottom: 8px;
  }}
  .header-bar .meta {{
    font-family: var(--font-sans);
    font-size: 13px;
    color: var(--gray-600);
  }}

  .exec-summary {{
    background: var(--blue-50);
    border-left: 4px solid var(--blue-500);
    padding: 24px 28px;
    margin: 32px 0;
    border-radius: 0 8px 8px 0;
  }}
  .exec-summary h2 {{
    font-size: 16px;
    font-weight: 700;
    color: var(--blue-700);
    margin-bottom: 12px;
    font-family: var(--font-sans);
    text-transform: uppercase;
    letter-spacing: 1px;
  }}

  h2 {{
    font-size: 20px;
    color: var(--blue-900);
    border-bottom: 2px solid var(--blue-900);
    padding-bottom: 6px;
    margin: 40px 0 16px;
  }}
  h3 {{
    font-size: 17px;
    color: var(--blue-700);
    margin: 24px 0 10px;
  }}
  h4 {{
    font-size: 15px;
    color: var(--gray-600);
    margin: 16px 0 8px;
    font-family: var(--font-sans);
  }}

  p {{ margin: 10px 0; }}
  ul, ol {{ margin: 8px 0 8px 24px; }}
  li {{ margin: 4px 0; }}

  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 16px 0;
    font-size: 14px;
  }}
  thead {{
    background: var(--blue-900);
    color: #fff;
  }}
  th {{
    padding: 10px 14px;
    text-align: left;
    font-family: var(--font-sans);
    font-weight: 600;
    font-size: 13px;
    text-transform: uppercase;
    letter-spacing: 0.5px;
  }}
  td {{
    padding: 10px 14px;
    border-bottom: 1px solid var(--gray-200);
  }}
  tbody tr:nth-child(even) {{
    background: var(--gray-100);
  }}

  .callout {{
    border-radius: 6px;
    padding: 16px 20px;
    margin: 16px 0;
    font-size: 14px;
  }}
  .callout-red {{
    background: #fef2f2;
    border-left: 4px solid var(--red-600);
  }}
  .callout-amber {{
    background: #fffbeb;
    border-left: 4px solid var(--amber-500);
  }}
  .callout-green {{
    background: #f0fdf4;
    border-left: 4px solid var(--green-600);
  }}
  .callout-title {{
    font-weight: 700;
    font-family: var(--font-sans);
    margin-bottom: 6px;
  }}

  .radar-container {{
    text-align: center;
    margin: 24px 0;
  }}
  .radar-container svg {{
    width: 100%;
    max-width: 520px;
    height: auto;
  }}

  details {{
    margin: 16px 0;
    border: 1px solid var(--gray-200);
    border-radius: 6px;
  }}
  summary {{
    padding: 12px 16px;
    background: var(--gray-100);
    cursor: pointer;
    font-family: var(--font-sans);
    font-weight: 600;
    font-size: 14px;
    border-radius: 6px;
  }}
  details[open] summary {{
    border-bottom: 1px solid var(--gray-200);
    border-radius: 6px 6px 0 0;
  }}
  details .content {{
    padding: 16px;
    font-size: 14px;
  }}

  .score-badge {{
    display: inline-block;
    font-family: var(--font-sans);
    font-weight: 700;
    font-size: 13px;
    padding: 2px 10px;
    border-radius: 12px;
    color: #fff;
  }}
  .score-1 {{ background: var(--red-600); }}
  .score-2 {{ background: #ea580c; }}
  .score-3 {{ background: var(--amber-500); color: var(--gray-800); }}
  .score-4 {{ background: var(--blue-500); }}
  .score-5 {{ background: var(--green-600); }}

  .prediction-review,
  .predictions {{
    margin: 32px 0;
  }}
  .prediction-card {{
    border: 1px solid var(--gray-200);
    border-left: 4px solid var(--blue-500);
    border-radius: 6px;
    padding: 16px 20px;
    margin: 12px 0;
    background: var(--gray-50);
  }}
  .prediction-title {{
    font-family: var(--font-sans);
    font-weight: 600;
    font-size: 15px;
    margin-bottom: 8px;
    color: var(--gray-800);
  }}
  .prediction-meta {{
    font-family: var(--font-sans);
    font-size: 13px;
    color: var(--gray-600);
    line-height: 1.6;
  }}
  .prediction-link {{
    font-family: var(--font-sans);
    font-size: 12px;
    color: var(--blue-500);
    margin-top: 6px;
  }}

  .footer {{
    margin-top: 60px;
    padding-top: 20px;
    border-top: 1px solid var(--gray-300);
    font-family: var(--font-sans);
    font-size: 12px;
    color: var(--gray-600);
    text-align: center;
  }}

  @media print {{
    body {{ padding: 20px; font-size: 11pt; }}
    .header-bar {{ border-top-width: 2px; }}
    details {{ page-break-inside: avoid; }}
    table {{ font-size: 10pt; }}
  }}
</style>
</head>
<body>

<div class="header-bar">
  <div class="institute">SYSTEM PATHOLOGY DIAGNOSTIC REPORT</div>
  <h1>{title}</h1>
  <div class="meta">{date} &nbsp;|&nbsp; System Type: {system_type} &nbsp;|&nbsp; Generated by System Pathology Framework</div>
</div>

{body}

<div class="footer">
  <p>System Pathology Framework &mdash; Cross-disciplinary diagnostic analysis</p>
  <p>This report is auto-generated. Source liveness audit attached. Confidence levels noted per section.</p>
</div>

</body>
</html>
""")


def _esc(s) -> str:
    """最小 HTML 转义（含双引号防属性注入）。"""
    return (
        str(s).replace('&', '&amp;').replace('<', '&lt;')
        .replace('>', '&gt;').replace('"', '&quot;')
    )


def build_source_audit_html(sources: list[dict], verifications: list[dict] | None = None) -> str:
    """
    从合并后的 sources[] 生成逐条 URL 的信源审计 HTML 折叠片段。
    ⚠️ 核验徽章明确区分链接探活与语义事实核实：confirmed → [✓链接可达]。
    """
    vmap = {}
    for v in verifications or []:
        if isinstance(v, dict) and v.get('url'):
            vmap[normalize_url(v['url'])] = str(v.get('status', '')).lower()
    badge = {
        'confirmed': '✓链接可达',
        'dead': '✗失效',
        'mismatch': '⚠标题/数字不符',
        'unverifiable': '？未达',
    }

    buckets: dict[int, list[dict]] = {1: [], 2: [], 3: [], 9: []}
    seen: set[str] = set()
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        url = (s.get('url') or '').strip()
        key = normalize_url(url) or (s.get('title') or '').strip()
        if not key or key in seen:
            continue
        seen.add(key)
        buckets[_tier_num(s.get('tier'))].append(s)

    total = sum(len(v) for v in buckets.values())
    n_verified = sum(1 for s in sum(buckets.values(), []) if normalize_url(s.get('url')) in vmap)
    summary_extra = f'，已探活抽查 {n_verified} 条' if vmap else ''
    lines = ['<details>', f'<summary>信源审计（{total} 条{summary_extra}，点击展开）</summary>', '<div class="content">']
    tier_titles = {1: 'T1 · 官方/一手', 2: 'T2 · 机构媒体/分析', 3: 'T3 · 社区/间接', 9: '未分级'}
    for tier in (1, 2, 3, 9):
        items = buckets[tier]
        if not items:
            continue
        lines.append(f'<h4>{tier_titles[tier]}（{len(items)}）</h4>')
        lines.append('<ul>')
        for s in items:
            title = _esc(s.get('title') or '无标题')
            date = _esc(s.get('date') or '日期未知')
            url = (s.get('url') or '').strip()
            norm = normalize_url(url)
            mark = ''
            if norm in vmap:
                mark = f' <strong>[{badge.get(vmap[norm], vmap[norm])}]</strong>'
            if url and url.lower().startswith(('http://', 'https://')):
                lines.append(f'<li><a href="{_esc(url)}">{title}</a> — {date}{mark}</li>')
            elif url:
                lines.append(f'<li>{title} — {date}{mark}（已拦截非 HTTP 链接）</li>')
            else:
                lines.append(f'<li>{title} — {date}（无 URL）</li>')
        lines.append('</ul>')
    lines.append('</div></details>')
    return '\n'.join(lines)


def build_radar_svg(scores: dict[str, int | float | None], size: int = 380) -> str:
    """
    从 n 维评分生成内联 SVG 雷达图（支持任意维度数量，兼容 null 未知维度）。
    null 维度在雷达图轴上标为"未知"并以 0 半径占位，不强制虚构分数。
    """
    if not scores:
        return ''
    cx, cy = size / 2, size / 2
    r_max = size / 2 - 50
    dim_keys = sorted(scores.keys())
    n = len(dim_keys)
    angle_offset = -math.pi / 2

    def polar(level: float, i: int) -> tuple[float, float]:
        theta = angle_offset + 2 * math.pi * i / n
        r = r_max * level / 5
        return cx + r * math.cos(theta), cy + r * math.sin(theta)

    pad_x, pad_y = 110, 28
    vb_w, vb_h = size + 2 * pad_x, size + 2 * pad_y
    lines: list[str] = []
    lines.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="{-pad_x} {-pad_y} {vb_w} {vb_h}" '
        f'width="{vb_w}" height="{vb_h}">'
    )

    for level in range(1, 6):
        pts = ' '.join(f'{polar(level, i)[0]:.1f},{polar(level, i)[1]:.1f}' for i in range(n))
        opacity = '0.15' if level < 5 else '0.3'
        lines.append(
            f'  <polygon points="{pts}" fill="none" stroke="#94a3b8" '
            f'stroke-width="0.8" opacity="{opacity}" />'
        )

    for i in range(n):
        x, y = polar(5, i)
        lines.append(
            f'  <line x1="{cx:.1f}" y1="{cy:.1f}" x2="{x:.1f}" y2="{y:.1f}" '
            f'stroke="#94a3b8" stroke-width="0.5" opacity="0.3" />'
        )

    data_pts = []
    for i, key in enumerate(dim_keys):
        raw_val = scores.get(key)
        val = 0 if raw_val is None else max(0, min(5, raw_val))
        data_pts.append((polar(val, i), raw_val is not None))

    pts_str = ' '.join(f'{pt[0]:.1f},{pt[1]:.1f}' for pt, _ in data_pts)
    lines.append(
        f'  <polygon points="{pts_str}" fill="rgba(37,99,235,0.2)" '
        f'stroke="#2563eb" stroke-width="2" />'
    )

    for (x, y), is_known in data_pts:
        fill = '#2563eb' if is_known else '#94a3b8'
        lines.append(f'  <circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{fill}" />')

    for i, key in enumerate(dim_keys):
        lx, ly = polar(5.8, i)
        raw_val = scores.get(key)
        val_txt = '未知' if raw_val is None else f'{raw_val}/5'
        label = _DIMENSION_LABELS.get(key, key)
        anchor = 'middle'
        if lx < cx - 10:
            anchor = 'end'
        elif lx > cx + 10:
            anchor = 'start'
        lines.append(
            f'  <text x="{lx:.1f}" y="{ly:.1f}" text-anchor="{anchor}" '
            f'dominant-baseline="central" '
            f'font-family="-apple-system,BlinkMacSystemFont,sans-serif" '
            f'font-size="12" fill="#1f2937">'
            f'{label} {val_txt}</text>'
        )

    lines.append('</svg>')
    return '\n'.join(lines)


def save_html_report(
    system_name: str,
    system_type: str,
    report_body_html: str,
    date_str: str | None = None,
    output_dir: Path | None = None,
    title: str | None = None,
) -> str:
    """保存 Brookings/CSIS 智库风格离线 HTML 报告到 Obsidian 仓库。"""
    if date_str is None:
        date_str = datetime.now().strftime('%Y-%m-%d')

    target_dir = output_dir or OBSIDIAN_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    safe = system_name.replace('/', '-').replace('\\', '-').replace(':', '-')
    filename = f'{date_str} {safe} 诊断报告.html'
    filepath = target_dir / filename

    display_title = title or f'{system_name} — 系统诊断报告'
    html = _HTML_TEMPLATE.format(
        title=_esc(display_title),
        date=_esc(date_str),
        system_type=_esc(system_type),
        body=report_body_html,
    )
    _atomic_write_text(filepath, html)
    return str(filepath)


def _strip_frontmatter(md_text: str) -> str:
    lines = md_text.splitlines()
    if lines and lines[0].strip() == '---':
        for i in range(1, len(lines)):
            if lines[i].strip() == '---':
                return '\n'.join(lines[i + 1:]).lstrip('\n')
    return md_text


def _render_inline(text: str) -> str:
    """先全量 HTML 转义防注入，再做行内 Markdown 与评分徽章替换。"""
    code_spans: list[str] = []

    def _stash_code(m):
        code_spans.append(f'<code>{_esc(m.group(1))}</code>')
        return f'\x00CODE{len(code_spans) - 1}\x00'

    s = _CODE_RE.sub(_stash_code, text)
    s = _esc(s)
    s = _LINK_RE.sub(lambda m: f'<a href="{m.group(2)}" target="_blank" rel="noopener">{m.group(1)}</a>', s)
    s = _BOLD_RE.sub(r'<strong>\1</strong>', s)
    s = _ITALIC_RE.sub(r'<em>\1</em>', s)

    def _score_badge(m):
        score = m.group(1) or m.group(3)
        trend = m.group(2)
        suffix = f' {trend}' if trend else ''
        return f'<span class="score-badge score-{score}">{score}/5{suffix}</span>'

    s = _SCORE_BADGE_RE.sub(_score_badge, s)
    for idx, html_code in enumerate(code_spans):
        s = s.replace(f'\x00CODE{idx}\x00', html_code)
    return s


def _is_table_sep(line: str) -> bool:
    stripped = line.strip().strip('|')
    if not stripped or '-' not in stripped:
        return False
    return all(re.match(r'^:?-{3,}:?$', cell.strip()) for cell in stripped.split('|'))


def _split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip('|').split('|')]


def _render_table(lines: list[str], start: int) -> tuple[str, int]:
    headers = _split_row(lines[start])
    i = start + 2
    rows: list[list[str]] = []
    while i < len(lines) and '|' in lines[i] and lines[i].strip():
        rows.append(_split_row(lines[i]))
        i += 1
    out = ['<table><thead><tr>']
    out.extend(f'<th>{_render_inline(h)}</th>' for h in headers)
    out.append('</tr></thead><tbody>')
    for row in rows:
        out.append('<tr>' + ''.join(f'<td>{_render_inline(c)}</td>' for c in row) + '</tr>')
    out.append('</tbody></table>')
    return '\n'.join(out), i


def _render_blockquote(lines: list[str], start: int) -> tuple[str, int]:
    buf: list[str] = []
    i = start
    while i < len(lines) and lines[i].lstrip().startswith('>'):
        content = lines[i].lstrip()[1:]
        if content.startswith(' '):
            content = content[1:]
        buf.append(content)
        i += 1
    first = buf[0].strip() if buf else ''
    m = re.match(r'^\[!(CAUTION|WARNING|IMPORTANT|TIP|NOTE)\]\s*(.*)$', first, re.IGNORECASE)
    if m:
        kind = m.group(1).upper()
        cls, default_title = _ALERT_MAP[kind]
        rest_first = m.group(2).strip()
        body_lines = ([rest_first] if rest_first else []) + buf[1:]
        body_html = ''.join(f'<p>{_render_inline(ln)}</p>' for ln in body_lines if ln.strip())
        return (
            f'<div class="callout {cls}"><div class="callout-title">{default_title}</div>'
            f'{body_html}</div>',
            i,
        )
    body_html = ''.join(f'<p>{_render_inline(ln)}</p>' for ln in buf if ln.strip())
    return f'<blockquote>{body_html}</blockquote>', i


def _render_list(lines: list[str], start: int, ordered: bool) -> tuple[str, int]:
    tag = 'ol' if ordered else 'ul'
    pat = re.compile(r'^\s*\d+\.\s+(.*)$') if ordered else re.compile(r'^\s*[-*+]\s+(.*)$')
    items: list[str] = []
    i = start
    while i < len(lines):
        m = pat.match(lines[i])
        if not m:
            break
        items.append(f'<li>{_render_inline(m.group(1).strip())}</li>')
        i += 1
    return f'<{tag}>\n' + '\n'.join(items) + f'\n</{tag}>', i


def markdown_to_html(md_text: str, drop_first_h1: bool = True) -> str:
    """将标准 Markdown 确定性转换为智库报告 HTML 片段。"""
    text = _strip_frontmatter(md_text or '')
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    seen_h1 = False
    in_exec_summary = False

    def _close_exec():
        nonlocal in_exec_summary
        if in_exec_summary:
            out.append('</div><!-- /exec-summary -->')
            in_exec_summary = False

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue

        if stripped.startswith('```'):
            code_lines: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith('```'):
                code_lines.append(lines[i])
                i += 1
            i += 1
            out.append(f'<pre><code>{_esc(chr(10).join(code_lines))}</code></pre>')
            continue

        if re.match(r'^(-{3,}|\*{3,}|_{3,})$', stripped):
            _close_exec()
            out.append('<hr />')
            i += 1
            continue

        hm = re.match(r'^(#{1,4})\s+(.*)$', stripped)
        if hm:
            level = len(hm.group(1))
            title_raw = hm.group(2).strip()
            if level == 1 and drop_first_h1 and not seen_h1:
                seen_h1 = True
                i += 1
                continue
            if level <= 2:
                _close_exec()
            if level == 2 and _EXEC_HEADING_RE.match(title_raw):
                in_exec_summary = True
                out.append(f'<div class="exec-summary"><h2>{_render_inline(title_raw)}</h2>')
            else:
                out.append(f'<h{level}>{_render_inline(title_raw)}</h{level}>')
            i += 1
            continue

        if '|' in stripped and i + 1 < len(lines) and _is_table_sep(lines[i + 1]):
            tbl, i = _render_table(lines, i)
            out.append(tbl)
            continue

        if stripped.startswith('>'):
            bq, i = _render_blockquote(lines, i)
            out.append(bq)
            continue

        if re.match(r'^\s*[-*+]\s+', line):
            lst, i = _render_list(lines, i, ordered=False)
            out.append(lst)
            continue

        if re.match(r'^\s*\d+\.\s+', line):
            lst, i = _render_list(lines, i, ordered=True)
            out.append(lst)
            continue

        para_lines = [stripped]
        i += 1
        while i < len(lines):
            nxt = lines[i].strip()
            if (
                not nxt
                or nxt.startswith(('#', '>', '```'))
                or re.match(r'^(-{3,}|\*{3,}|_{3,})$', nxt)
                or re.match(r'^([-*+]|\d+\.)\s+', nxt)
                or ('|' in nxt and i + 1 < len(lines) and _is_table_sep(lines[i + 1]))
            ):
                break
            para_lines.append(nxt)
            i += 1
        out.append(f'<p>{_render_inline(" ".join(para_lines))}</p>')

    _close_exec()
    return '\n'.join(out)


def build_predictions_html(predictions: list[dict]) -> str:
    """将结构化 predictions 数组渲染为可证伪预测卡片块。"""
    if not predictions:
        return ''
    cards = ['<div class="predictions"><h2>可证伪预测</h2>']
    for p in predictions:
        if not isinstance(p, dict) or not p.get('prediction'):
            continue
        ev_type = p.get('event_type') or 'persistence'
        ev_label = '发生型' if ev_type == 'occurrence' else '持续型'
        cards.append(
            '<div class="prediction-card">'
            f'<div class="prediction-title">{_esc(p["prediction"])}</div>'
            f'<div class="prediction-meta">类型：{ev_label} ｜ 证伪条件：{_esc(p.get("falsification_condition", ""))} '
            f'｜ 时间窗口：{_esc(p.get("time_horizon", ""))} ｜ 置信度：{_esc(p.get("confidence", ""))}</div>'
            f'<div class="prediction-link">关联维度：{_esc(p.get("dimension_link", ""))}</div>'
            '</div>'
        )
    cards.append('</div>')
    return '\n'.join(cards)


def compile_report_body(
    report_md: str,
    analysis: dict | None = None,
    brief: dict | None = None,
) -> str:
    """
    从 Markdown 主报告 + 结构化 analysis/brief 确定性组装 HTML 报告正文：
      - 若存在有效维度评分，自动在执行摘要后插入 SVG 雷达图（支持 null 未知维度）
      - 自动追加可证伪预测卡片（若正文未自含 prediction-card）
      - 自动追加逐条 URL 信源审计折叠块
    """
    body = markdown_to_html(report_md, drop_first_h1=True)
    analysis = analysis or {}
    brief = brief or {}

    scores = analysis.get('dimension_scores')
    if isinstance(scores, dict) and any(v is not None for v in scores.values()):
        radar_block = f'<div class="radar-container">\n{build_radar_svg(scores)}\n</div>'
        sentinel = '</div><!-- /exec-summary -->'
        end_idx = body.find(sentinel)
        if end_idx != -1:
            insert_at = end_idx + len(sentinel)
            body = body[:insert_at] + '\n' + radar_block + '\n' + body[insert_at:]
        else:
            body = radar_block + '\n' + body

    preds = analysis.get('predictions')
    if isinstance(preds, list) and preds and 'prediction-card' not in body:
        body += '\n' + build_predictions_html(preds)

    sources = brief.get('sources') if isinstance(brief, dict) else None
    verifications = (
        (brief.get('source_verification') if isinstance(brief, dict) else None)
        or analysis.get('source_verification')
    )
    if sources:
        body += '\n' + build_source_audit_html(sources, verifications=verifications)

    return body


def export_bundle(
    system_name: str,
    system_type: str,
    report_md: str,
    analysis: dict,
    brief: dict | None = None,
    title: str | None = None,
    date_str: str | None = None,
    output_dir: Path | None = None,
    validate: bool = True,
    overwrite: bool = False,
) -> dict:
    """
    一键确定性打包交付：先在内存中完成全量校验与 HTML 编译，全部通过后再依次原子写盘，
    杜绝中途失败污染历史 JSON。
    """
    if validate:
        errors = validate_analysis(analysis)
        if errors:
            raise ValueError(
                'analysis 结构校验失败，已拒绝导出：\n  - ' + '\n  - '.join(errors)
            )

    # 先在内存中编译 HTML，避免编译异常留下半套持久化产物
    body_html = compile_report_body(report_md, analysis=analysis, brief=brief)
    warnings = process_warnings(analysis)

    json_date = date_str.replace('-', '') if date_str else None
    obs_date = (
        f'{json_date[:4]}-{json_date[4:6]}-{json_date[6:8]}'
        if json_date and len(json_date) == 8 else date_str
    )

    analysis_path = save_analysis(
        system_name, system_type, analysis,
        date_str=json_date, validate=False, overwrite=overwrite,
    )
    md_path = save_to_obsidian(
        system_name, system_type, report_md, date_str=obs_date, output_dir=output_dir,
    )
    html_path = save_html_report(
        system_name, system_type, body_html,
        date_str=obs_date, output_dir=output_dir, title=title,
    )
    materials_path = None
    if brief:
        materials_path = save_research_materials(
            system_name, system_type, brief, date_str=obs_date, output_dir=output_dir,
        )

    return {
        'analysis_path': analysis_path,
        'md_path': md_path,
        'html_path': html_path,
        'materials_path': materials_path,
        'warnings': warnings,
    }
