"""
Tool: 历史对比 + 预测校准 + 结构风险先验提示 + 可选同类型历史类比（纯计算）

v3.0 升级：
  - compare_history(): 兼容 null（未知）维度评分
  - calculate_prediction_accuracy(): 支持 inconclusive、禁止缺失原始置信度时静默补 0.5 进 Brier、修正"命中率"措辞
  - detect_danger_zones(scores, system_type=None): 隔离 relational 与实体系统签名，降级为结构风险先验提示
  - find_analogies(..., same_type_only=True): 默认同类型检索，杜绝跨系统类型假匹配（如 ByteDance ↔ India）
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

from agent.store.db import load_latest


def _parse_ymd(s) -> datetime | None:
    """解析 YYYY-MM-DD 或 YYYYMMDD；失败返回 None。"""
    if not s:
        return None
    digits = str(s).replace('-', '').replace('/', '')
    if len(digits) < 8:
        return None
    try:
        return datetime(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None


_CASES_PATH = Path(__file__).resolve().parent.parent.parent / 'references' / 'analogy-cases.json'
_CASES_CACHE: list[dict] | None = None

DIMENSION_LABELS = {
    'D1': '边界结构',
    'D2': '激励机制',
    'D3': '信息与反馈',
    'D4': '演化能力',
    'D5': '合法性与叙事',
    'D6': '耦合与依赖',
    'D7': '权力结构',
}


def compare_history(system_name: str, current: dict, previous: dict | None = None) -> dict:
    """与上期分析对比，输出维度评分变化（自动跳过任一期为 null 的未知维度）。"""
    if previous is None:
        previous = load_latest(system_name)

    if previous is None:
        return {
            'has_previous':        False,
            'previous_date':       None,
            'score_delta':         {},
            'deteriorating':       [],
            'improving':           [],
            'trajectory_warnings': ['⚠️ 首次分析，趋势数据不可用'],
            'overall_trend':       'stable',
            'overall_score_delta': None,
        }

    current_scores = current.get('dimension_scores') or {}
    previous_scores = previous.get('dimension_scores') or {}

    delta: dict[str, float] = {}
    deteriorating: list[str] = []
    improving: list[str] = []
    warnings: list[str] = []

    for dim, cur_score in current_scores.items():
        prev_score = previous_scores.get(dim)
        if cur_score is None or prev_score is None:
            continue
        d = round(cur_score - prev_score, 2)
        delta[dim] = d
        label = DIMENSION_LABELS.get(dim, dim)
        if d <= -0.5:
            deteriorating.append(dim)
        elif d >= 0.5:
            improving.append(dim)
        if d <= -1.0:
            warnings.append(f'⚠️ {label}（{dim}）急剧恶化 {d:+.1f}，需立即关注')

    cur_overall = current.get('overall_score')
    prev_overall = previous.get('overall_score')
    overall_delta = None
    if cur_overall is not None and prev_overall is not None:
        overall_delta = round(cur_overall - prev_overall, 2)
        if overall_delta <= -0.5:
            warnings.append(f'整体健康评分下滑 {overall_delta:+.1f}（{prev_overall} → {cur_overall}）')

    if len(deteriorating) > len(improving):
        overall_trend = 'deteriorating'
    elif len(improving) > len(deteriorating):
        overall_trend = 'improving'
    else:
        overall_trend = 'stable'

    return {
        'has_previous':        True,
        'previous_date':       previous.get('analysis_date'),
        'score_delta':         delta,
        'deteriorating':       deteriorating,
        'improving':           improving,
        'trajectory_warnings': warnings,
        'overall_trend':       overall_trend,
        'overall_score_delta': overall_delta,
    }


VALID_EVENT_TYPES = {'persistence', 'occurrence'}


def _extract_original_confidence(r: dict) -> float | None:
    """提取原始预测概率（支持顶层 original_confidence 或 original_prediction.confidence）；缺失返回 None。"""
    val = r.get('original_confidence')
    if val is None and isinstance(r.get('original_prediction'), dict):
        val = r['original_prediction'].get('confidence')
    if isinstance(val, (int, float)) and not isinstance(val, bool) and 0.0 <= val <= 1.0:
        return float(val)
    return None


def calculate_prediction_accuracy(verification_results: list[dict], as_of_date: str | None = None) -> dict:
    """
    从预测验证结果计算校准分数——时序对称感知 + 拒绝口径缺失凑数：
      - persistence（持续型）：到期前可提前 falsified；到期前标 confirmed 降级为 on_track
      - occurrence（发生型）：到期前可提前 confirmed；到期前标 falsified 降级为 on_track
      - inconclusive（口径不匹配/落入空白区间/证据不足）：单列统计，不计入 Brier
      - Brier 仅使用带合法原始概率（original_confidence）且已裁定的条目（≥3 条才计算），严禁缺失时静默补 0.5
    """
    as_of = _parse_ymd(as_of_date) or datetime.now()

    confirmed, falsified, on_track, pending, inconclusive = [], [], [], [], []
    reclassified_confirmed = 0
    reclassified_falsified = 0

    for r in verification_results:
        result = str(r.get('verification_result', 'pending')).lower()
        orig = r.get('original_prediction') or {}
        horizon = r.get('time_horizon') or orig.get('time_horizon')
        hz = _parse_ymd(horizon)
        ev_type = str(r.get('event_type') or orig.get('event_type') or 'persistence').lower()
        if ev_type not in VALID_EVENT_TYPES:
            ev_type = 'persistence'

        if result == 'inconclusive':
            inconclusive.append(r)
            continue

        if ev_type == 'occurrence':
            if result == 'confirmed':
                confirmed.append(r)
            elif result == 'falsified':
                if hz is not None and as_of >= hz:
                    falsified.append(r)
                else:
                    reclassified_falsified += 1
                    on_track.append(r)
            elif result == 'on_track':
                on_track.append(r)
            else:
                pending.append(r)
        else:
            if result == 'falsified':
                falsified.append(r)
            elif result == 'confirmed':
                if hz is not None and as_of >= hz:
                    confirmed.append(r)
                else:
                    reclassified_confirmed += 1
                    on_track.append(r)
            elif result == 'on_track':
                on_track.append(r)
            else:
                pending.append(r)

    reclassified = reclassified_confirmed + reclassified_falsified
    resolved = confirmed + falsified

    brier_pairs: list[tuple[float, float]] = []
    missing_confidence_count = 0
    for r in resolved:
        conf = _extract_original_confidence(r)
        if conf is None:
            missing_confidence_count += 1
            continue
        outcome = 1.0 if str(r.get('verification_result', '')).lower() == 'confirmed' else 0.0
        brier_pairs.append((conf, outcome))

    brier_score = None
    if len(brier_pairs) >= 3:
        brier_score = round(sum((c - o) ** 2 for c, o in brier_pairs) / len(brier_pairs), 4)

    high_conf_misses = []
    for r in falsified:
        conf = _extract_original_confidence(r)
        if conf is not None and conf >= 0.7:
            pred_txt = r.get('prediction') or (r.get('original_prediction') or {}).get('prediction', '')
            high_conf_misses.append({'prediction': pred_txt, 'confidence': conf})

    n_conf, n_fals, n_track, n_pend, n_inc = (
        len(confirmed), len(falsified), len(on_track), len(pending), len(inconclusive),
    )
    total = n_conf + n_fals + n_track + n_pend + n_inc

    if total == 0:
        summary = '无历史预测可验证'
    elif len(resolved) == 0:
        parts = ['尚无到期可裁定的预测（Brier 不计算）']
        if n_track:
            parts.append(f'{n_track} 条进行中(on_track)')
        if n_pend:
            parts.append(f'{n_pend} 条待验证')
        if n_inc:
            parts.append(f'{n_inc} 条无法裁定(inconclusive)')
        if reclassified:
            parts.append(f'⚠️ {reclassified} 条"提前裁定"已按未到期降级')
        summary = '，'.join(parts)
    else:
        confirmed_rate = n_conf / len(resolved) * 100
        parts = [f'事件成立率 {confirmed_rate:.0f}%（{n_conf}/{len(resolved)} 已裁定）']
        if brier_score is not None:
            parts.append(f'Brier 分数 {brier_score:.3f}')
        elif missing_confidence_count:
            parts.append(f'Brier 暂不计算（{missing_confidence_count} 条缺原始概率）')
        if high_conf_misses:
            parts.append(f'⚠️ {len(high_conf_misses)} 条高置信预测落空')
        if n_inc:
            parts.append(f'{n_inc} 条无法裁定')
        if n_track:
            parts.append(f'{n_track} 条进行中')
        if n_pend:
            parts.append(f'{n_pend} 条待验证')
        if reclassified:
            parts.append(f'⚠️ {reclassified} 条"提前裁定"已降级')
        summary = '，'.join(parts)

    return {
        'total': total,
        'confirmed_count': n_conf,
        'falsified_count': n_fals,
        'on_track_count': n_track,
        'pending_count': n_pend,
        'inconclusive_count': n_inc,
        'missing_confidence_count': missing_confidence_count,
        'brier_score': brier_score,
        'high_confidence_misses': high_conf_misses,
        'reclassified_early_confirmed': reclassified_confirmed,
        'reclassified_early_falsified': reclassified_falsified,
        'reclassified_early_verdicts': reclassified,
        'summary': summary,
    }


# ── 结构风险先验提示（严格区分实体系统 vs relational 关系系统，非宿命裁决）──

_ENTITY_DANGER_ZONES = [
    ('legitimacy_incentive_collapse', '合法性-激励双失灵（待核查）', {'D5': 2, 'D2': 2},
     '核查方向：是否存在叙事包装掩盖短期激励作弊（参考案例：Enron / FTX）'),
    ('information_boundary_dysfunction', '信息-边界双失灵（待核查）', {'D3': 2, 'D1': 2},
     '核查方向：是否存在边界模糊叠加信息失真导致风险长期隐蔽（参考案例：Wirecard）'),
    ('temporal_coupling_catastrophe', '透支-紧耦合风险（待核查）', {'D4': 2, 'D6': 2},
     '核查方向：是否存在透支未来叠加零缓冲的高脆弱结构（参考案例：重 LBO 零售商）'),
    ('narrative_feedback_death_spiral', '叙事-反馈脱钩（待核查）', {'D5': 2, 'D3': 2},
     '核查方向：是否存在宏大故事替代一线纠错信号（参考案例：WeWork）'),
    ('power_information_doom_loop', '权力-信息过滤风险（待核查）', {'D7': 2, 'D3': 2},
     '核查方向：是否存在权力过度集中过滤坏消息导致决策脱实（参考案例：晚期 GE）'),
    ('succession_crisis_cascade', '继任-视野挤压风险（待核查）', {'D7': 2, 'D4': 2},
     '核查方向：是否存在权力交接不确定性压缩长期投资视野（仅适用实体组织）'),
]

_ENTITY_SURVIVAL_ZONES = [
    ('antifragile_core', '反脆弱内核（先验）', {'D4': 4, 'D6': 4},
     '演化能力强 + 耦合得当：核实其真实缓冲机制'),
    ('trust_information_flywheel', '信任-信息飞轮（先验）', {'D5': 4, 'D3': 4},
     '叙事可信 + 信号保真：核实坏消息是否确能上行'),
    ('incentive_boundary_alignment', '激励-边界对齐（先验）', {'D2': 4, 'D1': 4},
     '奖励与长期生存对齐 + 边界清晰'),
    ('power_accountability_balance', '权责对称（先验）', {'D7': 4, 'D2': 4},
     '权力有制衡 + 决策者承担后果'),
]

_RELATIONAL_DANGER_ZONES = [
    ('rigid_entanglement_first_mover', '刚性纠缠-先发激励风险（待核查）', {'D6': 2, 'D2': 2},
     '核查方向：多方绑定过紧叠加先发优势激励是否形成自动升级机制（参考案例：1914 七月危机）'),
    ('signal_inversion_ratchet', '信号反转-升级棘轮风险（待核查）', {'D3': 2, 'D4': 2},
     '核查方向：沟通通道失真叠加缺乏降级台阶是否推动冲突基线单向上移'),
    ('coexistence_veto_collapse', '共存叙事-否决权双崩塌（待核查）', {'D5': 2, 'D7': 2},
     '核查方向：妥协在各方内部是否成为政治/商业自杀且无人能叫停升级'),
    ('redline_escalation_trap', '红线模糊-升级收益倒挂（待核查）', {'D1': 2, 'D2': 2},
     '核查方向：互动规则/红线被持续试探且克制方反而受损'),
]

_RELATIONAL_SURVIVAL_ZONES = [
    ('managed_deterrence_channel', '可控威慑-有效沟通通道（先验）', {'D1': 4, 'D3': 4},
     '红线清晰且存在活跃危机沟通机制'),
    ('offramp_restraint_alignment', '退路机制-克制激励对齐（先验）', {'D4': 4, 'D2': 4},
     '互动存在可落地的降级台阶且克制不被惩罚'),
]


def detect_danger_zones(scores: dict, system_type: str | None = None) -> dict:
    """
    将维度评分比对结构风险先验提示表（仅输出待核查线索，不替代独立机制证据）。
    - 自动跳过值为 None 的未知维度
    - system_type == 'relational' 时切换至关系系统专属先验表，避免套用实体组织签名（如家族继承危机）
    """
    if not isinstance(scores, dict):
        scores = {}
    valid_scores = {k: v for k, v in scores.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}

    if system_type == 'relational':
        danger_table = _RELATIONAL_DANGER_ZONES
        survival_table = _RELATIONAL_SURVIVAL_ZONES
    else:
        danger_table = _ENTITY_DANGER_ZONES
        survival_table = _ENTITY_SURVIVAL_ZONES

    dangers, survivals = [], []
    for key, label, sig, note in danger_table:
        if all(d in valid_scores and valid_scores[d] <= v for d, v in sig.items()):
            dangers.append({
                'key': key, 'label': label, 'note': note,
                'signature': {d: f'≤{v}' for d, v in sig.items()},
                'actual': {d: valid_scores[d] for d in sig},
            })
    for key, label, sig, note in survival_table:
        if all(d in valid_scores and valid_scores[d] >= v for d, v in sig.items()):
            survivals.append({
                'key': key, 'label': label, 'note': note,
                'signature': {d: f'≥{v}' for d, v in sig.items()},
                'actual': {d: valid_scores[d] for d in sig},
            })

    if dangers:
        summary = f'⚠️ 命中 {len(dangers)} 个结构风险先验提示（须结合独立机制证据核实）：' + '；'.join(d['label'] for d in dangers)
    elif survivals:
        summary = f'✅ 命中 {len(survivals)} 个稳健结构先验提示：' + '；'.join(s['label'] for s in survivals)
    else:
        summary = '未命中预设结构先验提示'
    return {
        'system_type': system_type or 'entity',
        'danger_zones': dangers,
        'survival_zones': survivals,
        'summary': summary,
        'heuristic_note': '结构先验提示仅生成待核查问题，不构成高置信结论；必须由独立机制证据支撑',
    }


def _load_cases() -> list[dict]:
    global _CASES_CACHE
    if _CASES_CACHE is None:
        _CASES_CACHE = json.loads(_CASES_PATH.read_text(encoding='utf-8'))
    return _CASES_CACHE


def _distance_similarity(a: list[float], b: list[float]) -> float:
    """基于欧氏距离的量级敏感相似度，返回 [0, 1]。"""
    n = len(a)
    if n == 0:
        return 0.0
    dist = math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))
    max_dist = math.sqrt(n * 16)
    return 1.0 - dist / max_dist


_SAME_TYPE_BONUS = 0.08


def find_analogies(
    current_scores: dict,
    system_type: str | None = None,
    top_k: int = 3,
    same_type_only: bool = True,
) -> list[dict]:
    """
    可选历史案例启发检索：
    - 默认 same_type_only=True（当提供 system_type 时仅在同系统类型内检索，避免跨类型假类比）
    - 自动忽略值为 None 的未知维度
    """
    valid_scores = {
        k: v for k, v in (current_scores or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    if not valid_scores:
        return []

    cases = _load_cases()
    if system_type and same_type_only:
        cases = [c for c in cases if c.get('system_type') == system_type]
    if not cases:
        return []

    dim_keys = sorted(valid_scores.keys())
    current_vec = [valid_scores[k] for k in dim_keys]

    scored = []
    for case in cases:
        case_vec = [case['scores'].get(k, 3) for k in dim_keys]
        sim = _distance_similarity(current_vec, case_vec)
        if system_type and not same_type_only and case.get('system_type') == system_type:
            sim = min(sim + _SAME_TYPE_BONUS, 1.0)
        sim = max(0.0, min(sim, 1.0))
        scored.append({
            'similarity': round(sim, 4),
            'name': case['name'],
            'system_type': case['system_type'],
            'time_snapshot': case.get('time_snapshot', ''),
            'scores': case['scores'],
            'outcome': case['outcome'],
            'key_lesson': case['key_lesson'],
            'heuristic_note': '可选结构启发参考，须对照利益/权力/边界差异，允许无合适类比',
        })

    scored.sort(key=lambda x: x['similarity'], reverse=True)
    return scored[:top_k]
