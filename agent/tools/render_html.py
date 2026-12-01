"""
Tool: 确定性 Markdown → Brookings/CSIS 智库风格 HTML 报告编译器（零外部依赖）

设计目的（v2.0 选项 1）：
  大模型只负责写好 1 篇高质量 Markdown 主报告 + 精简 JSON 底稿，不再手工拼接
  <div>/<span> HTML 标签。本模块确定性地完成：
    - 安全 HTML 转义 + 常见 Markdown 块/行内元素渲染（含表格、callout、评分徽章）
    - 自动插入内联 SVG 七维雷达图（复用 db.build_radar_svg）
    - 自动渲染结构化可证伪预测卡片（含 event_type）
    - 自动嵌入逐条 URL 折叠信源审计（复用 db.build_source_audit_html）
    - 提供 export_bundle() 一次性落盘 JSON + MD 主稿 + HTML 智库报告 + 研究素材 MD
"""

from __future__ import annotations

import re
from pathlib import Path

from agent.store.db import (
    _esc,
    build_radar_svg,
    build_source_audit_html,
    process_warnings,
    save_analysis,
    save_html_report,
    save_research_materials,
    save_to_obsidian,
)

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
      - 自动在执行摘要后插入七维 SVG 雷达图
      - 自动追加可证伪预测卡片（若正文未自含 prediction-card）
      - 自动追加逐条 URL 信源审计折叠块
    """
    body = markdown_to_html(report_md, drop_first_h1=True)
    analysis = analysis or {}
    brief = brief or {}

    scores = analysis.get('dimension_scores')
    if isinstance(scores, dict) and scores:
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
) -> dict:
    """
    选项 1 一键确定性打包交付：
      JSON 底稿 + MD 叙事主稿 + 确定性编译 HTML 报告 +（如有 brief）研究素材 MD。
    """
    json_date = date_str.replace('-', '') if date_str else None
    obs_date = (
        f'{json_date[:4]}-{json_date[4:6]}-{json_date[6:8]}'
        if json_date and len(json_date) == 8 else date_str
    )

    analysis_path = save_analysis(
        system_name, system_type, analysis, date_str=json_date, validate=validate,
    )
    md_path = save_to_obsidian(
        system_name, system_type, report_md, date_str=obs_date, output_dir=output_dir,
    )
    body_html = compile_report_body(report_md, analysis=analysis, brief=brief)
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
        'warnings': process_warnings(analysis),
    }
