import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


# ── collector.py: URL normalization, dedup, SSRF guard, real verify_sources ──

def test_normalize_url_strips_www_tracking_and_trailing_slash():
    from agent.tools.collector import normalize_url
    a = normalize_url('https://www.Reuters.com/world/item/?utm_source=x&fbclid=123&id=7#top')
    b = normalize_url('https://reuters.com/world/item?id=7')
    assert a == b == 'https://reuters.com/world/item?id=7'


def test_deduplicate_sources_keeps_best_tier_and_longest_excerpt():
    from agent.tools.collector import deduplicate_sources
    sources = [
        {'title': 'A', 'url': 'https://www.example.com/p/?utm_medium=rss', 'tier': 2, 'excerpt': '短摘录'},
        {'title': 'A', 'url': 'https://example.com/p', 'tier': 1, 'excerpt': '更长更完整的一手原文核心段落内容'},
    ]
    out = deduplicate_sources(sources)
    assert len(out) == 1
    assert out[0]['tier'] == 1
    assert '一手原文' in out[0]['excerpt']


def test_ssrf_guard_blocks_private_loopback_and_non_http():
    from agent.tools.collector import check_url_safety
    for bad in (
        'http://127.0.0.1:8080/admin',
        'http://localhost/secret',
        'http://169.254.169.254/latest/meta-data/',
        'http://10.0.0.5/internal',
        'file:///etc/passwd',
        'javascript:alert(1)',
    ):
        ok, _ = check_url_safety(bad)
        assert not ok, f'Expected SSRF guard to block {bad}'


def test_ssrf_guard_allows_fake_ip_proxy_and_public_ip():
    from agent.tools.collector import check_url_safety
    assert check_url_safety('https://198.18.0.1/test')[0] is True
    assert check_url_safety('https://[2001:2::101]/test')[0] is True
    assert check_url_safety('https://1.1.1.1/')[0] is True


def test_verify_sources_classifies_confirmed_dead_mismatch_unverifiable():
    from agent.tools.collector import verify_sources
    sources = [
        {'title': 'NVIDIA revenue 35.1B Q3 report', 'url': 'https://ok.test/1', 'tier': 1, 'excerpt': 'revenue hit 35.1 billion'},
        {'title': 'Dead link 404', 'url': 'https://dead.test/2', 'tier': 1, 'excerpt': '100'},
        {'title': 'Wrong numbers 999%', 'url': 'https://mis.test/3', 'tier': 1, 'excerpt': 'growth 999%'},
        {'title': 'Paywalled FT article', 'url': 'https://wall.test/4', 'tier': 2, 'excerpt': '50'},
    ]

    def fake_fetch(url):
        if 'ok.test' in url:
            return {'status': 'ok', 'http_status': 200, 'method': 'defuddle', 'final_url': url,
                    'title': 'NVIDIA revenue 35.1B Q3 report', 'text': 'NVIDIA reported revenue of 35.1 billion in Q3.'}
        if 'dead.test' in url:
            return {'status': 'dead', 'http_status': 404, 'method': 'urllib', 'final_url': url, 'error': 'HTTP 404'}
        if 'mis.test' in url:
            return {'status': 'ok', 'http_status': 200, 'method': 'defuddle', 'final_url': url,
                    'title': 'Completely Unrelated Gardening Blog', 'text': 'Tomatoes grow well in summer.'}
        return {'status': 'paywall_or_blocked', 'http_status': 403, 'method': 'urllib', 'final_url': url, 'error': 'HTTP 403'}

    res = verify_sources(sources, sample_n=4, fetcher=fake_fetch)
    by_url = {r['url']: r['status'] for r in res}
    assert by_url['https://ok.test/1'] == 'confirmed'
    assert by_url['https://dead.test/2'] == 'dead'
    assert by_url['https://mis.test/3'] == 'mismatch'
    assert by_url['https://wall.test/4'] == 'unverifiable'


# ── query_generator.py v2: drop dao, bilingual aliases, rolling month window, D7 labels ──

def test_dao_removed_from_system_types():
    from agent.tools.query_generator import SYSTEM_TYPES, generate_queries
    assert 'dao' not in SYSTEM_TYPES
    with pytest.raises(ValueError):
        generate_queries('MakerDAO', 'dao')


def test_bilingual_entity_name_injection_and_warning():
    from agent.tools.query_generator import generate_queries
    # Known entity ByteDance auto-maps to 字节跳动 in zh queries
    r1 = generate_queries('ByteDance', 'private_company', date_str='20261201')
    zh_qs = [p['query'] for p in r1['perspectives'] if p['lang'] == 'zh']
    en_qs = [p['query'] for p in r1['perspectives'] if p['lang'] == 'en']
    assert zh_qs and all('字节跳动' in q for q in zh_qs)
    assert en_qs and all('ByteDance' in q for q in en_qs)
    assert r1['translation_warnings'] == []

    # Custom Chinese name without --name-en emits translation warning
    r2 = generate_queries('某未知中国监管体系', 'government_agency', date_str='20261201')
    assert any('--name-en' in w for w in r2['translation_warnings'])

    # Supplying aliases['en'] resolves English queries cleanly with zero warnings
    r3 = generate_queries('某未知中国监管体系', 'government_agency', date_str='20261201',
                          aliases={'en': 'Unknown China Regulator'})
    en_qs3 = [p['query'] for p in r3['perspectives'] if p['lang'] == 'en']
    assert all('Unknown China Regulator' in q for q in en_qs3)
    assert r3['translation_warnings'] == []


def test_early_month_rolling_30_day_window_and_january_rollover():
    from agent.tools.query_generator import generate_queries
    r_dec1 = generate_queries('ByteDance', 'private_company', date_str='20261201')
    assert r_dec1['early_month_rolling'] is True
    p0_en = [p['query'] for p in r_dec1['perspectives'] if p['priority'] == 0 and p['lang'] == 'en']
    p0_zh = [p['query'] for p in r_dec1['perspectives'] if p['priority'] == 0 and p['lang'] == 'zh']
    assert all('November OR December 2026' in q for q in p0_en)
    assert all('2026年11月 OR 2026年12月' in q for q in p0_zh)

    r_jan2 = generate_queries('ByteDance', 'private_company', date_str='20260102')
    p0_en_jan = [p['query'] for p in r_jan2['perspectives'] if p['priority'] == 0 and p['lang'] == 'en']
    p0_zh_jan = [p['query'] for p in r_jan2['perspectives'] if p['priority'] == 0 and p['lang'] == 'zh']
    assert all('December 2025 OR January 2026' in q for q in p0_en_jan)
    assert all('2025年12月 OR 2026年1月' in q for q in p0_zh_jan)

    r_mid = generate_queries('ByteDance', 'private_company', date_str='20260615')
    assert r_mid['early_month_rolling'] is False
    breaking = next(p['query'] for p in r_mid['perspectives'] if p['perspective'] == 'recent_breaking')
    assert 'June 2026' in breaking and 'May' not in breaking


def test_d7_perspective_labels_all_localized_and_modern_keywords():
    from agent.tools.query_generator import PERSPECTIVE_LABELS, PERSPECTIVE_MATRIX, detect_languages
    for stype, items in PERSPECTIVE_MATRIX.items():
        for key, _, _, tpl in items:
            assert key in PERSPECTIVE_LABELS, f'Missing Chinese label for {stype}.{key}'
            assert 'G2 OR Capterra' not in tpl
    assert 'fa' in detect_languages('Pezeshkian nuclear policy')
    assert 'ja' in detect_languages('Ishiba cabinet BOJ policy')


# ── S0 Atoms: claim-type staleness, occurrence/persistence, URL dedup, aliases ──

def test_claim_type_staleness_distinguishes_officeholder_vs_charter():
    from agent.store.db import check_claim_staleness
    office = check_claim_staleness({'claim_type': 'officeholder', 'event_time': '2026-11-10'}, as_of_date='2026-12-01')
    charter = check_claim_staleness({'claim_type': 'charter_rule', 'event_time': '2025-11-10'}, as_of_date='2026-12-01')
    hist = check_claim_staleness({'claim_type': 'historical_fact', 'event_time': '1999-01-01'}, as_of_date='2026-12-01')
    assert office['stale'] is True
    assert charter['stale'] is False
    assert hist['stale'] is False


def test_cadence_aware_staleness_in_process_warnings():
    from agent.store.db import process_warnings
    base = {
        'dimension_scores': {'D1': 3, 'D2': 3, 'D3': 3, 'D4': 3, 'D5': 3, 'D6': 3, 'D7': 3},
        'dimension_evidence': {f'D{i}': [{'title': 't', 'url': f'https://e/{i}'}] for i in range(1, 8)},
        'source_verification': [{'url': 'https://e/1', 'status': 'confirmed'}],
        'key_claims': [],
        'process_metadata': {
            'ach_run': True, 'source_verification_done': True, 'breaking_event_sweep_done': True,
            'latest_source_date': '2026-11-20', 'as_of_date': '2026-12-01',
        },
    }
    slow_co = {**base, 'system_type': 'public_company'}
    fast_geo = {**base, 'system_type': 'geopolitical'}
    assert not any('信息滞后' in w for w in process_warnings(slow_co))
    assert any('信息滞后' in w for w in process_warnings(fast_geo))


def test_occurrence_prediction_allows_early_confirm_blocks_early_falsify():
    from agent.tools.history_compare import calculate_prediction_accuracy
    occ_confirmed = [
        {'verification_result': 'confirmed', 'event_type': 'occurrence', 'time_horizon': '2026-12-31',
         'original_prediction': {'confidence': 0.8, 'prediction': f'p{i}'}}
        for i in range(3)
    ]
    r1 = calculate_prediction_accuracy(occ_confirmed, as_of_date='2026-06-01')
    assert r1['confirmed_count'] == 3
    assert r1['reclassified_early_confirmed'] == 0
    assert r1['brier_score'] is not None

    occ_early_false = [
        {'verification_result': 'falsified', 'event_type': 'occurrence', 'time_horizon': '2026-12-31',
         'original_prediction': {'confidence': 0.7, 'prediction': 'p1'}},
    ]
    r2 = calculate_prediction_accuracy(occ_early_false, as_of_date='2026-06-01')
    assert r2['falsified_count'] == 0
    assert r2['on_track_count'] == 1
    assert r2['reclassified_early_falsified'] == 1


def test_url_dedup_collapses_tracking_variants_in_db_and_triage():
    from agent.store.db import _distinct_source_count, build_source_audit_html
    sources = [
        {'title': 'A', 'url': 'https://www.reuters.com/news/1?utm_source=tw', 'tier': 2, 'date': '2026-11-01'},
        {'title': 'A', 'url': 'https://reuters.com/news/1/', 'tier': 2, 'date': '2026-11-01'},
    ]
    assert _distinct_source_count(sources) == 1
    html = build_source_audit_html(sources, verifications=[{'url': 'https://reuters.com/news/1', 'status': 'confirmed'}])
    assert '信源审计（1 条' in html
    assert '✓核实' in html


def test_entity_alias_merges_split_directories_and_confidence_fallback(tmp_path, monkeypatch):
    import agent.store.db as db
    monkeypatch.setattr(db, 'DATA_DIR', tmp_path / 'data')
    monkeypatch.setattr(db, 'ALIASES_PATH', tmp_path / 'aliases.json')

    valid = {'dimension_scores': {'D1': 3, 'D2': 3, 'D3': 3, 'D4': 3, 'D5': 3, 'D6': 3, 'D7': 3}, 'overall_score': 3.0}
    db.save_analysis('中美_AI_领域竞争', 'relational', valid, date_str='20260913')
    db.save_analysis('中美AI竞争格局', 'relational', {**valid, 'overall_score': 2.8}, date_str='20260914')
    db.register_alias('中美AI竞争格局', '中美_AI_领域竞争')

    records = db.list_analyses('中美AI竞争格局')
    assert len(records) == 2
    assert db.load_latest('中美_AI_领域竞争')['overall_score'] == 2.8

    mat_path = db.save_research_materials(
        'TestSys', 'public_company',
        {'sources': [], 'process_metadata': {'confidence_label': 'partial'}},
        date_str='2026-12-01', output_dir=tmp_path / 'obs',
    )
    assert '**等级：** partial' in Path(mat_path).read_text(encoding='utf-8')


def test_ach_single_source_elimination_warns_and_causal_has_heuristic_note():
    from agent.tools.ach_score import score_hypotheses
    from agent.tools.causal_graph import analyze_graph

    ach = score_hypotheses(
        [{'id': 'H1', 'statement': 'A'}, {'id': 'H2', 'statement': 'B'}],
        [{'description': '官方单方声明', 'tier': 1, 'ratings': {'H1': 'I', 'H2': 'C'}}],
    )
    assert any('单条反证' in f for f in ach['flags'])
    assert '启发式' in ach['heuristic_note']

    cg = analyze_graph({'edges': [{'from': 'D2', 'to': 'D3', 'sign': '+', 'strength': 'strong'}]})
    assert '启发式' in cg['heuristic_note']


# ── render_html.py & export_bundle & prompt hygiene guards ──

def test_render_html_escapes_xss_and_embeds_radar_predictions_audit(tmp_path, monkeypatch):
    import agent.store.db as db
    from agent.tools.render_html import export_bundle

    monkeypatch.setattr(db, 'DATA_DIR', tmp_path / 'data')
    md = """# 失速的护城河：测试系统评估

冷开场段落，含 <script>alert(1)</script> 与 [恶意链接](javascript:alert(1))。

## 执行摘要

核心判断一：耦合与依赖 [2/5 ↓] 已成最大短板，治理边界 [3/5 →] 承压。

## 关键风险

> [!WARNING] 单点供应商额度收紧将直接冲击研发预算。

| 维度 | 评分 |
|---|---|
| D6 | 2/5 |
"""
    analysis = {
        'dimension_scores': {'D1': 4, 'D2': 3, 'D3': 3, 'D4': 4, 'D5': 4, 'D6': 2, 'D7': 4},
        'overall_score': 3.4,
        'predictions': [{
            'prediction': '年底前出台带宽限流政策',
            'falsification_condition': '至年底仍无公开政策',
            'time_horizon': '2026-12-31',
            'event_type': 'occurrence',
            'confidence': 0.65,
            'dimension_link': 'D6',
            'source_step': 'dimension_analysis',
        }],
        'process_metadata': {'ach_run': True, 'source_verification_done': True},
        'source_verification': [{'url': 'https://example.com/a', 'status': 'confirmed'}],
    }
    brief = {
        'sources': [{'title': 'Board Minutes', 'url': 'https://example.com/a?utm_source=x', 'tier': 1, 'date': '2026-11-20'}],
        'confidence': 'partial',
        'confidence_rationale': '单一财务口径未披露',
    }
    res = export_bundle(
        'TestBundle', 'platform', md, analysis, brief=brief,
        title='失速的护城河：测试系统评估', date_str='20261201', output_dir=tmp_path / 'obs',
    )
    html = Path(res['html_path']).read_text(encoding='utf-8')
    assert '<script>alert(1)</script>' not in html
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html
    assert 'href="javascript:' not in html
    assert '<div class="exec-summary">' in html
    assert '<svg' in html and '耦合与依赖 2/5' in html
    assert 'score-badge score-2">2/5 ↓</span>' in html
    assert 'score-badge score-3">3/5 →</span>' in html
    assert '↓]' not in html and '→]' not in html
    assert 'callout-red' in html
    assert '发生型' in html and 'prediction-card' in html
    assert '✓核实' in html and '<details>' in html
    assert 'fonts.googleapis.com' not in html
    assert Path(res['md_path']).exists()
    assert Path(res['materials_path']).exists()
    assert Path(res['analysis_path']).exists()


def test_prompts_have_zero_retired_claude_hardcoding():
    targets = [ROOT / 'SKILL.md'] + list((ROOT / 'agent' / 'prompts').glob('*.md'))
    assert len(targets) >= 5
    for path in targets:
        text = path.read_text(encoding='utf-8')
        assert '/Users/na/.claude/skills/system-xray' not in text, f'Hardcoded .claude path in {path}'
        assert 'model="haiku"' not in text, f'Hardcoded haiku in {path}'
        assert 'model="sonnet"' not in text, f'Hardcoded sonnet in {path}'
        assert 'WebFetch' not in text, f'Legacy WebFetch in {path}'
    assert len((ROOT / 'SKILL.md').read_text(encoding='utf-8').splitlines()) <= 180


def test_analogy_cases_has_55_cases_including_modern_2024_2026_anchors():
    cases = json.loads((ROOT / 'references' / 'analogy-cases.json').read_text(encoding='utf-8'))
    assert len(cases) == 55
    names = {c['name'] for c in cases}
    assert 'NVIDIA AI Compute Ecosystem (2024-2026)' in names
    assert 'OpenAI Governance Restructuring (2023-2025)' in names
    assert 'US-China AI & Semiconductor Export Control Rivalry (2023-2026)' in names


def test_security_and_nested_callout_in_exec_summary(tmp_path):
    from agent.store.db import build_source_audit_html, save_html_report
    from agent.tools.render_html import compile_report_body

    # 1. Nested callout inside exec-summary must NOT pull radar chart inside exec-summary
    md = "## 执行摘要\n\n> [!WARNING] 关键警示\n\n摘要正文。\n\n## 下一章\n\n正文。\n"
    body = compile_report_body(md, analysis={'dimension_scores': {'D1': 3, 'D2': 3, 'D3': 3, 'D4': 3, 'D5': 3, 'D6': 3, 'D7': 3}})
    assert body.index('</div><!-- /exec-summary -->') < body.index('<div class="radar-container">')

    # 2. Non-http href blocked in source audit & title escaped in save_html_report
    audit = build_source_audit_html([{'title': 'Bad', 'url': 'javascript:alert(1)', 'tier': 3}])
    assert 'href="javascript:' not in audit
    out = save_html_report('Sys', 'platform', '<p>ok</p>', date_str='2026-12-01',
                           output_dir=tmp_path, title='<script>x</script>')
    html = Path(out).read_text(encoding='utf-8')
    assert '<script>x</script>' not in html
    assert '&lt;script&gt;x&lt;/script&gt;' in html
