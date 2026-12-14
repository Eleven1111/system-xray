"""
System-Xray v3.0 升级与审计修复专项测试套件（RED→GREEN 回归与边界守卫）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


# ── 1. 跨期未决预测账本 + 稳定 ID + 校准口径修复 ──

def test_load_predictions_preserves_older_unresolved_across_runs(tmp_path, monkeypatch):
    import agent.store.db as db
    monkeypatch.setattr(db, 'DATA_DIR', tmp_path / 'data')

    run1 = {
        'dimension_scores': {'D1': 3, 'D4': 3},
        'predictions': [
            {
                'prediction': '到 2026-12-31，微信 AI 智能体正式全量上线',
                'falsification_condition': '到期未官宣全量上线',
                'time_horizon': '2026-12-31',
                'event_type': 'occurrence',
                'confidence': 0.55,
                'dimension_link': 'D1',
                'source_step': 'dimension_analysis',
            },
            {
                'prediction': '到 2026-12-31，元宝 MAU 仍不及豆包一半',
                'falsification_condition': '元宝 MAU 达豆包一半以上',
                'time_horizon': '2026-12-31',
                'event_type': 'persistence',
                'confidence': 0.7,
                'dimension_link': 'D5',
                'source_step': 'cross_dimensional',
            },
            {
                'prediction': '到 2026-12-31，某云业务达成特定目标',
                'falsification_condition': '未达成',
                'time_horizon': '2026-12-31',
                'event_type': 'occurrence',
                'confidence': 0.8,
                'dimension_link': 'D4',
                'source_step': 'dimension_analysis',
            },
        ],
    }
    db.save_analysis('Tencent', 'public_company', run1, date_str='20260601')

    # 第二期：1 条 confirmed、1 条 pending、1 条 on_track，同时提出 1 条新预测
    run2 = {
        'dimension_scores': {'D1': 3, 'D4': 4},
        'previous_prediction_verifications': [
            {
                'prediction': '到 2026-12-31，微信 AI 智能体正式全量上线',
                'verification_result': 'pending',
                'updated_probability': 0.3,
            },
            {
                'prediction': '到 2026-12-31，元宝 MAU 仍不及豆包一半',
                'verification_result': 'on_track',
                'updated_probability': 0.95,
            },
            {
                'prediction': '到 2026-12-31，某云业务达成特定目标',
                'verification_result': 'confirmed',
            },
        ],
        'predictions': [
            {
                'prediction': '2027-06-30 前单季 FCF 转正',
                'falsification_condition': '连续两季为负',
                'time_horizon': '2027-06-30',
                'event_type': 'occurrence',
                'confidence': 0.72,
                'dimension_link': 'D4',
                'source_step': 'dimension_analysis',
            }
        ],
    }
    db.save_analysis('Tencent', 'public_company', run2, date_str='20261201')

    # 默认加载：应包含 2 条 6 月未决预测 + 1 条 12 月新预测，剔除已 confirmed 的那条
    open_preds = db.load_predictions('Tencent')
    texts = {p['prediction'] for p in open_preds}
    assert '到 2026-12-31，微信 AI 智能体正式全量上线' in texts
    assert '到 2026-12-31，元宝 MAU 仍不及豆包一半' in texts
    assert '2027-06-30 前单季 FCF 转正' in texts
    assert '到 2026-12-31，某云业务达成特定目标' not in texts

    # 原始置信度与稳定 ID 均被完整保留
    wechat = next(p for p in open_preds if '微信 AI 智能体' in p['prediction'])
    assert wechat['id'].startswith('pred_')
    assert wechat['original_confidence'] == 0.55
    assert wechat['updated_probability'] == 0.3
    assert wechat['origin_date'] == '20260601'

    # include_resolved=True 返回全部 4 条
    assert len(db.load_predictions('Tencent', include_resolved=True)) == 4


def test_prediction_accuracy_supports_inconclusive_and_rejects_fabricated_half_brier():
    from agent.tools.history_compare import calculate_prediction_accuracy

    records = [
        # 3 条已裁定但缺 original_confidence → 绝不能静默补 0.5 进 Brier
        {'prediction': 'A', 'event_type': 'occurrence', 'time_horizon': '2026-01-01', 'verification_result': 'confirmed'},
        {'prediction': 'B', 'event_type': 'occurrence', 'time_horizon': '2026-01-01', 'verification_result': 'confirmed'},
        {'prediction': 'C', 'event_type': 'persistence', 'time_horizon': '2026-01-01', 'verification_result': 'falsified'},
        # 1 条口径不匹配/落入空白区间 → inconclusive
        {'prediction': 'D', 'event_type': 'occurrence', 'time_horizon': '2026-01-01', 'verification_result': 'inconclusive'},
    ]
    res = calculate_prediction_accuracy(records, as_of_date='2026-12-01')
    assert res['inconclusive_count'] == 1
    assert res['missing_confidence_count'] == 3
    assert res['brier_score'] is None
    assert '事件成立率' in res['summary']
    assert '命中率' not in res['summary']

    # 提供顶层 original_confidence 后正常计算 Brier
    for r, conf in zip(records[:3], [0.8, 0.9, 0.2]):
        r['original_confidence'] = conf
    res2 = calculate_prediction_accuracy(records, as_of_date='2026-12-01')
    assert res2['missing_confidence_count'] == 0
    assert res2['brier_score'] is not None


# ── 2. 同日多版本保护、元数据冲突拦截、contradicted 硬阻断与原子导出 ──

def test_same_day_versioning_and_metadata_conflict_guard(tmp_path, monkeypatch):
    import agent.store.db as db
    monkeypatch.setattr(db, 'DATA_DIR', tmp_path / 'data')

    base = {'dimension_scores': {'D1': 3}}
    p1 = Path(db.save_analysis('Alpha', 'platform', base, date_str='20261214'))
    p2 = Path(db.save_analysis('Alpha', 'platform', {'dimension_scores': {'D1': 4}}, date_str='20261214'))
    assert p1.name == '20261214.json'
    assert p2.name == '20261214_v2.json'
    assert db.load_latest('Alpha')['dimension_scores']['D1'] == 4

    # payload 自带冲突 system_name 或 analysis_date 必须硬报错
    with pytest.raises(ValueError, match='元数据冲突'):
        db.save_analysis('Alpha', 'platform', {'system_name': 'Beta', 'dimension_scores': {'D1': 3}}, date_str='20261214')
    with pytest.raises(ValueError, match='元数据冲突'):
        db.save_analysis('Alpha', 'platform', {'analysis_date': '20260101', 'dimension_scores': {'D1': 3}}, date_str='20261214')


def test_contradicted_load_bearing_claim_hard_blocks_validation_and_export(tmp_path, monkeypatch):
    import agent.store.db as db
    from agent.tools.render_html import export_bundle
    monkeypatch.setattr(db, 'DATA_DIR', tmp_path / 'data')

    bad = {
        'dimension_scores': {'D7': 2},
        'key_claims': [{
            'claim': '某高管已被免职',
            'loads': ['D7'],
            'sources': [{'url': 'https://example.com/1', 'tier': 3}],
            'independent_check': {'status': 'contradicted', 'note': '官方公告证实仍在任'},
        }],
    }
    errors = db.validate_analysis(bad)
    assert any('推翻载荷性断言' in e for e in errors)

    with pytest.raises(ValueError, match='推翻载荷性断言'):
        export_bundle('BlockedSys', 'private_company', '# Report\nBody', bad, output_dir=tmp_path / 'obs')
    # 原子性：被拒后不得留下任何 JSON 或 HTML 文件
    assert not list((tmp_path / 'data').glob('**/*.json'))
    assert not list((tmp_path / 'obs').glob('*'))


# ── 3. Schema v3 模式分流 + null 未知维度 ──

def test_focused_update_modes_and_null_unknown_dimensions(tmp_path):
    from agent.store.db import validate_analysis
    from agent.tools.history_compare import compare_history
    from agent.tools.render_html import build_radar_svg, compile_report_body

    # focused 模式：无需 dimension_scores，但 key_claims 必填
    assert validate_analysis({'output_mode': 'focused'})
    assert validate_analysis({
        'output_mode': 'focused',
        'key_claims': [{'claim': '核心事实', 'loads': ['core'], 'sources': [{'url': 'https://e/1', 'tier': 1}]}],
    }) == []

    # full 模式允许单维填 null（未知），dimension_evidence 不强迫为 null 维度编造信源
    partial_scores = {'D1': 3, 'D2': None, 'D3': 4, 'D4': 3, 'D5': 3, 'D6': 3, 'D7': None}
    assert validate_analysis({
        'output_mode': 'full',
        'dimension_scores': partial_scores,
        'dimension_evidence': {
            d: [{'title': 't', 'url': f'https://e/{d}'}]
            for d in ('D1', 'D3', 'D4', 'D5', 'D6')
        },
    }) == []

    svg = build_radar_svg(partial_scores)
    assert '未知' in svg
    body = compile_report_body('## 执行摘要\n\n摘要。', analysis={'dimension_scores': partial_scores})
    assert '<svg' in body

    diff = compare_history('X', {'dimension_scores': partial_scores}, previous={'dimension_scores': {'D1': 4, 'D2': 3}})
    assert diff['score_delta'] == {'D1': -1}


# ── 4. 探活非年份数字严格检查 + PDF 页码提取 + 分段读取 ──

def test_verify_sources_catches_non_year_number_mismatch_and_marks_liveness_only():
    from agent.tools.collector import verify_sources

    sources = [{
        'title': 'Company 2025 revenue grew 80%',
        'url': 'https://example.com/rev',
        'tier': 2,
        'excerpt': '2025年增长80%',
    }]
    # 页面同样含 2025，但实际增长 12%（无 80%）：v3 必须判 mismatch
    fake_fetch = lambda u: {
        'status': 'ok', 'http_status': 200, 'final_url': u, 'method': 'urllib',
        'title': 'Company 2025 revenue grew 12%', 'text': 'In 2025 revenue rose 12 percent.',
    }
    res = verify_sources(sources, sample_n=1, fetcher=fake_fetch)
    assert res[0]['status'] == 'mismatch'
    assert res[0]['liveness_only'] is True

    # 多千分位数字（1,200,000 vs 1200000）不应因正则拆段误判 mismatch
    from agent.tools.collector import _numbers
    assert '1200000' in _numbers('Revenue reached 1,200,000 USD')


def test_extract_pdf_with_page_anchors_and_chunking(tmp_path):
    from agent.tools.collector import extract_pdf

    # 用原生最小 PDF 构造 2 页测试文档（含可提取 ASCII 文本）
    pdf_path = tmp_path / 'sample.pdf'
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    for idx, msg in enumerate(('Page One Revenue 450B', 'Page Two CapEx 166B'), 1):
        page = writer.add_blank_page(width=300, height=300)
        font = DictionaryObject({
            NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Helvetica'),
        })
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 12 Tf 20 200 Td ({msg}) Tj ET'.encode('ascii'))
        page[NameObject('/Contents')] = writer._add_object(stream)
    with open(pdf_path, 'wb') as f:
        writer.write(f)

    res = extract_pdf(pdf_path, start_page=1, end_page=2)
    assert res['status'] == 'ok'
    assert res['page_count'] == 2
    assert '[Page 1]' in res['text'] and '450B' in res['text']
    assert '[Page 2]' in res['text'] and '166B' in res['text']

    # 单页切片 + offset 分段
    p2 = extract_pdf(pdf_path, start_page=2, end_page=2)
    assert '[Page 1]' not in p2['text'] and '[Page 2]' in p2['text']
    chunk = extract_pdf(pdf_path, start_page=1, end_page=2, max_chars=20, offset=0)
    assert chunk['char_count'] == 20 and chunk['has_more'] is True


# ── 5. relational 危险区隔离 + 同类型类比隔离 + ACH 双 bug 修复 + 别名触发中文 ──

def test_relational_danger_zone_isolated_and_same_type_analogies():
    from agent.tools.history_compare import detect_danger_zones, find_analogies

    # 1914 七月危机向量（D4=2, D7=2）在 relational 下绝不命中家族企业 succession_crisis_cascade
    r = detect_danger_zones({'D1': 1, 'D2': 1, 'D3': 1, 'D4': 2, 'D5': 2, 'D6': 1, 'D7': 2}, system_type='relational')
    keys = {d['key'] for d in r['danger_zones']}
    assert 'succession_crisis_cascade' not in keys
    assert 'rigid_entanglement_first_mover' in keys
    assert 'signal_inversion_ratchet' in keys

    # ByteDance (private_company) 向量 [3,3,3,4,3,3,3] 默认只检索同类型，绝不匹配 India (geopolitical)
    analogies = find_analogies(
        {'D1': 3, 'D2': 3, 'D3': 3, 'D4': 4, 'D5': 3, 'D6': 3, 'D7': 3},
        system_type='private_company',
        top_k=3,
    )
    assert all(a['system_type'] == 'private_company' for a in analogies)
    assert all('India' not in a['name'] for a in analogies)


def test_ach_omitted_neutral_consistency_and_untestable_ranked_last():
    from agent.tools.ach_score import score_hypotheses

    hyps = [{'id': 'H1'}, {'id': 'H2'}, {'id': 'H3'}]
    # 省略 H3 与显式写 H3='N' 必须产出完全一致的分数
    r_omitted = score_hypotheses(hyps, [{'tier': 2, 'ratings': {'H1': 'C', 'H2': 'C'}}])
    r_explicit = score_hypotheses(hyps, [{'tier': 2, 'ratings': {'H1': 'C', 'H2': 'C', 'H3': 'N'}}])
    assert r_omitted['ranking'] == r_explicit['ranking']

    # untestable (0 支持 0 反证) 必须排在有支持但含 1 条弱反证的 stressed 假说之后
    r_order = score_hypotheses(
        [{'id': 'H_supported'}, {'id': 'H_untestable'}],
        [
            {'tier': 1, 'ratings': {'H_supported': 'C', 'H_untestable': 'N'}},
            {'tier': 3, 'ratings': {'H_supported': 'I', 'H_untestable': 'N'}},
        ],
    )
    assert r_order['ranking'][0]['id'] == 'H_supported'
    assert r_order['ranking'][1]['id'] == 'H_untestable'
    assert r_order['ranking'][1]['status'] == 'untestable'


def test_query_generator_alias_triggers_chinese_and_no_circular_imports():
    from agent.tools.query_generator import generate_queries

    # "MiniMax" 不在静态关键词表里，但显式传入 aliases={'zh': '稀宇科技'} 必须激活中文检索
    r = generate_queries('MiniMax', 'private_company', date_str='20261214', aliases={'zh': '稀宇科技'})
    assert 'zh' in r['detected_languages']
    assert r['chinese_enabled'] is True
    assert any(p['lang'] == 'zh' and '稀宇科技' in p['query'] for p in r['perspectives'])

    # 模块依赖无环：AST 检查 collector.py 不导入 db，db.py 不导入 render_html
    import ast
    def _imports(path: Path) -> set[str]:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        mods: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module)
            elif isinstance(node, ast.Import):
                mods.update(a.name for a in node.names)
        return mods
    assert not any('store.db' in m for m in _imports(ROOT / 'agent' / 'tools' / 'collector.py'))
    assert not any('render_html' in m for m in _imports(ROOT / 'agent' / 'store' / 'db.py'))


def test_unified_cli_smoke_commands():
    for flag in ('--capabilities', '--list-types'):
        proc = subprocess.run(
            [sys.executable, '-m', 'agent.agent', flag],
            cwd=str(ROOT), capture_output=True, text=True, check=False,
        )
        assert proc.returncode == 0, proc.stderr
