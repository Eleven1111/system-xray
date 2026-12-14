"""
System-Xray v3.0 — 统一确定性 CLI 入口

用法：
  python3 -m agent.agent --capabilities
  python3 -m agent.agent -s "字节跳动" -t private_company --name-en "ByteDance" --queries-only
  python3 -m agent.agent --fetch "https://example.com" --max-chars 6000 --offset 0
  python3 -m agent.agent --read-pdf path/to/report.pdf --start-page 1 --end-page 5
  python3 -m agent.agent --verify-sources --input tmp/sx_brief.json --sample 4
  python3 -m agent.agent -s "腾讯" --load-predictions
  python3 -m agent.agent -s "字节跳动" -t private_company --export-bundle --input report.md --analysis-file analysis.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.store.db import (
    list_analyses,
    load_latest,
    load_predictions,
    process_warnings,
    register_alias,
    save_analysis,
    save_research_materials,
    save_to_obsidian,
    triage_claims_for_factcheck,
    validate_analysis,
)
from agent.tools.ach_score import score_hypotheses
from agent.tools.causal_graph import analyze_graph
from agent.tools.collector import (
    detect_capabilities,
    extract_pdf,
    fetch_page,
    select_verification_sample,
    verify_sources,
)
from agent.tools.history_compare import detect_danger_zones
from agent.tools.query_generator import SYSTEM_TYPES, format_query_plan, generate_queries
from agent.tools.render_html import (
    build_radar_svg,
    build_source_audit_html,
    compile_report_body,
    export_bundle,
    save_html_report,
)


def _read_payload(path: str | None) -> str:
    """从文件读取 payload；path 为 '-' 或 None 时从 stdin 读。"""
    if path and path != '-':
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    return sys.stdin.read()


def _parse_aliases(args) -> dict[str, str] | None:
    aliases: dict[str, str] = {}
    if getattr(args, 'aliases_json', None):
        aliases.update(json.loads(args.aliases_json))
    if getattr(args, 'name_en', None):
        aliases['en'] = args.name_en
    if getattr(args, 'name_zh', None):
        aliases['zh'] = args.name_zh
    return aliases or None


def cmd_list_types():
    print('可用系统类型：')
    descriptions = {
        'geopolitical':      '地缘政治/国家政权',
        'government_agency': '政府机构/监管机构',
        'public_company':    '上市公司',
        'private_company':   '私营企业',
        'market':            '行业/市场',
        'platform':          '平台生态',
        'relational':        '关系系统（多行为体互动格局：商业博弈/平台摩擦/战略对抗）',
    }
    for t, desc in descriptions.items():
        print(f'  {t:<20} {desc}')


def cmd_queries_only(args):
    result = generate_queries(args.system, args.type, args.date, aliases=_parse_aliases(args))
    print(format_query_plan(result))
    print('\n--- JSON ---')
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_history(args):
    records = list_analyses(args.system)
    if not records:
        print(f'未找到 [{args.system}] 的历史分析记录')
        return
    print(f'\n{args.system} 的历史分析记录：\n')
    for r in records:
        score_str = f'总分 {r["overall_score"]}' if r.get('overall_score') else '评分未记录'
        mode_str = f'[{r["output_mode"]}]' if r.get('output_mode') else ''
        print(f'  {r["date"]}  {r["system_type"]:<20}  {score_str}  {mode_str}')


def cmd_full_analysis(args):
    """生成轻量研究起点规划与历史摘要，输出给 Orchestrator 执行。"""
    mode = args.mode or ('brief' if args.brief else 'full')
    result = generate_queries(args.system, args.type, args.date, aliases=_parse_aliases(args))

    print('=' * 60)
    print(f'SYSTEM-XRAY v3.0 — 研究起点规划（模式：{mode.upper()}）')
    print('=' * 60)
    print(format_query_plan(result))

    latest = load_latest(args.system)
    open_preds = load_predictions(args.system)
    if latest:
        print(f'\n历史记录：找到上期分析（{latest["analysis_date"]}），未决历史预测 {len(open_preds)} 条。')
    else:
        print('\n历史记录：首次分析，无历史对比数据。')

    print('\n```json')
    print(json.dumps({
        'command':                 'analysis_plan',
        'system_name':             args.system,
        'system_type':             args.type,
        'output_mode':             mode,
        'query_set':               result,
        'has_history':             latest is not None,
        'previous_date':           latest['analysis_date'] if latest else None,
        'unresolved_predictions':  len(open_preds),
    }, ensure_ascii=False, indent=2))
    print('```')


def cmd_validate(args):
    """仅校验 analysis JSON 结构，不落盘。退出码 0=通过(可含告警)，1=有硬错误。"""
    analysis = json.loads(_read_payload(args.input))
    errors = validate_analysis(analysis)
    warnings = process_warnings(analysis)
    for w in warnings:
        print(w)
    if errors:
        print('❌ 校验失败：')
        for e in errors:
            print(f'  - {e}')
        sys.exit(1)
    print('✅ 校验通过' + ('（含上述非阻塞告警）' if warnings else ''))


def cmd_save_analysis(args):
    """从文件/stdin 读取 analysis JSON 并原子持久化（落盘前硬校验；默认同日多版本不覆盖）。"""
    analysis = json.loads(_read_payload(args.input))
    try:
        path = save_analysis(
            args.system, args.type, analysis,
            date_str=args.date, overwrite=args.overwrite,
        )
    except ValueError as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
    for w in process_warnings(analysis):
        print(w, file=sys.stderr)
    print(f'已保存到：{path}')


def cmd_build_audit(args):
    brief = json.loads(_read_payload(args.input))
    sources = brief.get('sources', brief) if isinstance(brief, dict) else brief
    verifications = brief.get('source_verification') if isinstance(brief, dict) else None
    print(build_source_audit_html(sources, verifications=verifications))


def cmd_triage_claims(args):
    analysis = json.loads(_read_payload(args.input))
    kc = analysis.get('key_claims') if isinstance(analysis, dict) else analysis
    n = args.sample if args.sample else 5
    triaged = triage_claims_for_factcheck(kc or [], max_n=n)
    if not triaged:
        print('# 无需独立复核的载荷性薄佐证断言（或无 key_claims 账本）')
        return
    print(f'# 待独立复核断言（{len(triaged)} 条）——对每条派独立 fact_check 子代理重新求证：')
    for i, c in enumerate(triaged, 1):
        print(f'{i}. 「{c["claim"]}」\n   支撑：{c["loads"]} ｜ {c["reason"]}（{c["n_sources"]}源/最高T{c["best_tier"]}）')


def cmd_verify_plan(args):
    brief = json.loads(_read_payload(args.input))
    sources = brief.get('sources', brief) if isinstance(brief, dict) else brief
    n = args.sample if args.sample else 3
    sample = select_verification_sample(sources, n=n)
    print(f'# 信源探活清单（{len(sample)} 条；建议直接运行 --verify-sources 执行真实联网探活）')
    for i, s in enumerate(sample, 1):
        print(f'{i}. [T{s["tier"]}] {s["title"]}\n   {s["url"]}\n   原因：{s["reason"]}')


def cmd_causal(args):
    payload = json.loads(_read_payload(args.input))
    result = analyze_graph(payload)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get('errors'):
        sys.exit(1)


def cmd_ach_score(args):
    payload = json.loads(_read_payload(args.input))
    result = score_hypotheses(payload.get('hypotheses', []), payload.get('evidence', []))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get('errors'):
        sys.exit(1)


def cmd_danger_zones(args):
    scores = json.loads(_read_payload(args.input))
    print(json.dumps(detect_danger_zones(scores, system_type=args.type), ensure_ascii=False, indent=2))


def cmd_save_materials(args):
    brief = json.loads(_read_payload(args.input))
    path = save_research_materials(args.system, args.type, brief, date_str=args.date)
    print(f'素材已保存到：{path}')


def cmd_save_html(args):
    body_html = _read_payload(args.input)
    path = save_html_report(
        args.system, args.type, body_html, date_str=args.date, title=args.title,
    )
    print(f'HTML 报告已保存到：{path}')


def cmd_save_md(args):
    report = _read_payload(args.input)
    path = save_to_obsidian(args.system, args.type, report, date_str=args.date)
    print(f'MD 报告已保存到：{path}')


def cmd_radar(args):
    scores = json.loads(_read_payload(args.input))
    print(build_radar_svg(scores))


def cmd_load_predictions(args):
    print(json.dumps(
        load_predictions(args.system, include_resolved=args.all_predictions),
        ensure_ascii=False, indent=2,
    ))


def cmd_load_latest(args):
    data = load_latest(args.system)
    print(json.dumps(data, ensure_ascii=False, indent=2) if data else 'null')


def cmd_capabilities():
    print(json.dumps(detect_capabilities(), ensure_ascii=False, indent=2))


def cmd_fetch(args):
    res = fetch_page(
        args.fetch,
        timeout=args.timeout or 15,
        max_chars=args.max_chars or 4000,
        offset=args.offset or 0,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_read_pdf(args):
    res = extract_pdf(
        args.read_pdf,
        start_page=args.start_page or 1,
        end_page=args.end_page,
        max_chars=args.max_chars or 8000,
        offset=args.offset or 0,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_verify_sources(args):
    brief = json.loads(_read_payload(args.input))
    sources = brief.get('sources', brief) if isinstance(brief, dict) else brief
    n = args.sample if args.sample else 4
    results = verify_sources(sources, sample_n=n, timeout=args.timeout or 12)
    print(json.dumps(results, ensure_ascii=False, indent=2))


def cmd_render_html(args):
    report_md = _read_payload(args.input)
    analysis = json.loads(open(args.analysis_file, encoding='utf-8').read()) if args.analysis_file else None
    brief = json.loads(open(args.brief_file, encoding='utf-8').read()) if args.brief_file else None
    print(compile_report_body(report_md, analysis=analysis, brief=brief))


def cmd_export_bundle(args):
    report_md = _read_payload(args.input)
    analysis = json.loads(open(args.analysis_file, encoding='utf-8').read())
    brief = json.loads(open(args.brief_file, encoding='utf-8').read()) if args.brief_file else None
    try:
        res = export_bundle(
            args.system, args.type, report_md, analysis,
            brief=brief, title=args.title, date_str=args.date,
            overwrite=args.overwrite,
        )
    except ValueError as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
    for w in res['warnings']:
        print(w, file=sys.stderr)
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_register_alias(args):
    path = register_alias(args.alias, args.canonical)
    print(f'已登记别名 "{args.alias}" → "{args.canonical}" ({path})')


def main():
    parser = argparse.ArgumentParser(
        description='System-Xray v3.0 — 薄传感器 + 硬证据账本系统诊断工具链',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--system',      '-s', help='系统名称')
    parser.add_argument('--type',        '-t', choices=SYSTEM_TYPES, help='系统类型')
    parser.add_argument('--date',        '-d', help='分析日期（YYYYMMDD 或 YYYY-MM-DD；默认今天）')
    parser.add_argument('--mode',        choices=('full', 'brief', 'focused', 'update'), help='分析模式')
    parser.add_argument('--brief',       action='store_true', help='等同 --mode brief')
    parser.add_argument('--queries-only',action='store_true', help='仅生成轻量研究起点规划')
    parser.add_argument('--history',     action='store_true', help='查看历史分析记录')
    parser.add_argument('--list-types',  action='store_true', help='列出所有可用系统类型')
    parser.add_argument('--input',       '-i', help='payload 文件路径；省略或 "-" 则从 stdin 读取')
    parser.add_argument('--title',       help='HTML 报告标题')
    parser.add_argument('--overwrite',   action='store_true', help='同日再次保存时覆盖原文件（默认递增 _v2）')
    parser.add_argument('--save-analysis',  action='store_true', help='读取 analysis JSON 并持久化（落盘前硬校验）')
    parser.add_argument('--save-html',      action='store_true', help='读取报告正文 HTML 并保存为离线智库报告')
    parser.add_argument('--save-materials', action='store_true', help='读取 Research Brief JSON 并保存为 MD 素材')
    parser.add_argument('--save-md',        action='store_true', help='读取报告 Markdown 并保存为 Obsidian 备份')
    parser.add_argument('--validate',       action='store_true', help='仅校验 analysis JSON 结构，不落盘')
    parser.add_argument('--radar',          action='store_true', help='读取维度评分 JSON，输出雷达图 SVG')
    parser.add_argument('--causal',         action='store_true', help='可选启发式：拓扑反馈回路与一跳处方冲突检查')
    parser.add_argument('--ach-score',      action='store_true', help='可选启发式：ACH 竞争假说加权排序')
    parser.add_argument('--danger-zones',   action='store_true', help='可选启发式：结构风险先验提示（建议传 --type）')
    parser.add_argument('--build-audit',    action='store_true', help='输出逐条 URL 信源探活审计 HTML 片段')
    parser.add_argument('--verify-plan',    action='store_true', help='从 Brief JSON 选出最该探活的信源清单')
    parser.add_argument('--verify-sources', action='store_true', help='对 Brief JSON 抽样执行真实联网探活与标题/数字粗筛')
    parser.add_argument('--fetch',          help='提取单个公开 URL（HTML/在线 PDF）的干净正文')
    parser.add_argument('--read-pdf',       help='提取本地 PDF 文件的带页码文本')
    parser.add_argument('--start-page',     type=int, help='--read-pdf 起始页码（默认 1）')
    parser.add_argument('--end-page',       type=int, help='--read-pdf 结束页码')
    parser.add_argument('--max-chars',      type=int, help='--fetch/--read-pdf 最大返回字符数')
    parser.add_argument('--offset',         type=int, help='--fetch/--read-pdf 字符偏移量（分段读取）')
    parser.add_argument('--capabilities',   action='store_true', help='探测本机采集 CLI 与 PDF 解析能力')
    parser.add_argument('--timeout',        type=int, help='--fetch/--verify-sources 网络超时（秒）')
    parser.add_argument('--name-en',        help='实体英文名')
    parser.add_argument('--name-zh',        help='实体中文名（传入即自动激活中文信源目录与检索）')
    parser.add_argument('--aliases-json',   help='多语言实体名 JSON，如 \'{"en":"Iran","fa":"ایران"}\'')
    parser.add_argument('--render-html',    action='store_true', help='将 Markdown 报告确定性编译为 HTML 片段')
    parser.add_argument('--export-bundle',  action='store_true', help='一键原子导出 JSON + MD + HTML + 素材 MD')
    parser.add_argument('--analysis-file',  help='--render-html/--export-bundle 使用的 analysis JSON 路径')
    parser.add_argument('--brief-file',     help='--render-html/--export-bundle 使用的 brief JSON 路径')
    parser.add_argument('--alias',          help='登记实体别名（须配合 --canonical）')
    parser.add_argument('--canonical',      help='--alias 对应的规范实体名')
    parser.add_argument('--triage-claims',  action='store_true', help='分诊载荷性薄佐证断言')
    parser.add_argument('--sample',         type=int, help='--verify-plan/--verify-sources/--triage-claims 条数')
    parser.add_argument('--load-predictions', action='store_true', help='跨期聚合所有未决历史预测 JSON')
    parser.add_argument('--all-predictions',  action='store_true', help='配合 --load-predictions 返回含已裁定的全部历史预测')
    parser.add_argument('--load-latest',    action='store_true', help='输出上次分析的完整记录 JSON')

    args = parser.parse_args()

    if args.list_types:
        cmd_list_types()
        return
    if args.capabilities:
        cmd_capabilities()
        return
    if args.fetch:
        cmd_fetch(args)
        return
    if args.read_pdf:
        cmd_read_pdf(args)
        return
    if args.alias:
        if not args.canonical:
            parser.error('--alias 需要 --canonical 参数')
        cmd_register_alias(args)
        return
    if args.validate:
        cmd_validate(args)
        return
    if args.radar:
        cmd_radar(args)
        return
    if args.causal:
        cmd_causal(args)
        return
    if args.ach_score:
        cmd_ach_score(args)
        return
    if args.danger_zones:
        cmd_danger_zones(args)
        return
    if args.build_audit:
        cmd_build_audit(args)
        return
    if args.verify_plan:
        cmd_verify_plan(args)
        return
    if args.verify_sources:
        cmd_verify_sources(args)
        return
    if args.render_html:
        cmd_render_html(args)
        return
    if args.export_bundle:
        if not args.system or not args.type or not args.analysis_file:
            parser.error('--export-bundle 需要 --system、--type 与 --analysis-file 参数')
        cmd_export_bundle(args)
        return
    if args.triage_claims:
        cmd_triage_claims(args)
        return
    if args.history:
        if not args.system:
            parser.error('--history 需要 --system 参数')
        cmd_history(args)
        return
    if args.load_predictions:
        if not args.system:
            parser.error('--load-predictions 需要 --system 参数')
        cmd_load_predictions(args)
        return
    if args.load_latest:
        if not args.system:
            parser.error('--load-latest 需要 --system 参数')
        cmd_load_latest(args)
        return
    if args.save_analysis or args.save_html or args.save_materials or args.save_md:
        if not args.system or not args.type:
            parser.error('持久化子命令需要 --system 和 --type 参数')
        if args.save_analysis:
            cmd_save_analysis(args)
        elif args.save_html:
            cmd_save_html(args)
        elif args.save_materials:
            cmd_save_materials(args)
        elif args.save_md:
            cmd_save_md(args)
        return

    if not args.system or not args.type:
        parser.error('需要 --system 和 --type 参数（或使用 --list-types 查看可用类型）')

    if args.queries_only:
        cmd_queries_only(args)
    else:
        cmd_full_analysis(args)


if __name__ == '__main__':
    main()
