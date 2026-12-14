"""
Tool: 跨维度因果拓扑检查器（纯结构分析，可选辅助）

v3.0 瘦身：
  - 保留确定性拓扑能力：简单环路检测（reinforcing / balancing）、回路方向标注、图结构中心性初筛
  - 删去缺乏实证依据的 0.6/0.3 三跳数值衰减传播模拟，处方交叉检查改为纯拓扑一跳方向冲突检测
"""

from __future__ import annotations

VALID_DIMS = {'D1', 'D2', 'D3', 'D4', 'D5', 'D6', 'D7'}
_STRENGTH_ORDER = {'strong': 2, 'weak': 1}

DIMENSION_LABELS = {
    'D1': '边界结构',
    'D2': '激励机制',
    'D3': '信息与反馈',
    'D4': '演化能力',
    'D5': '合法性与叙事',
    'D6': '耦合与依赖',
    'D7': '权力结构',
}


def validate_edges(edges: list[dict]) -> list[str]:
    """校验交互边数组，返回错误列表；空列表 = 通过。"""
    errors: list[str] = []
    if not isinstance(edges, list):
        return [f'edges 必须是数组，实际为 {type(edges).__name__}']
    for i, e in enumerate(edges):
        tag = f'edges[{i}]'
        if not isinstance(e, dict):
            errors.append(f'{tag} 必须是对象')
            continue
        src, dst = e.get('from'), e.get('to')
        if src not in VALID_DIMS:
            errors.append(f'{tag}.from 必须是 D1-D7，实际为 {src!r}')
        if dst not in VALID_DIMS:
            errors.append(f'{tag}.to 必须是 D1-D7，实际为 {dst!r}')
        if src == dst:
            errors.append(f'{tag} 不允许自环（{src}→{dst}）')
        if e.get('sign') not in ('+', '-'):
            errors.append(f'{tag}.sign 必须是 "+" 或 "-"，实际为 {e.get("sign")!r}')
        if e.get('strength') not in _STRENGTH_ORDER:
            errors.append(f'{tag}.strength 必须是 strong/weak，实际为 {e.get("strength")!r}')
    return errors


def find_feedback_loops(edges: list[dict], max_len: int = 4) -> list[dict]:
    """
    检测所有长度 ≤ max_len 的简单环（节点不重复），按边符号乘积分类。
    返回 [{dims, edges, polarity: 'reinforcing'|'balancing', min_strength}]。
    """
    adj: dict[str, list[dict]] = {}
    for e in edges:
        adj.setdefault(e['from'], []).append(e)

    seen: set[tuple] = set()
    loops: list[dict] = []

    def dfs(start: str, node: str, path_nodes: list[str], path_edges: list[dict]):
        for e in adj.get(node, []):
            nxt = e['to']
            if nxt == start and len(path_nodes) >= 2:
                cycle_nodes = path_nodes[:]
                k = cycle_nodes.index(min(cycle_nodes))
                canon = tuple(cycle_nodes[k:] + cycle_nodes[:k])
                if canon in seen:
                    continue
                seen.add(canon)
                cycle_edges = path_edges + [e]
                neg = sum(1 for ce in cycle_edges if ce['sign'] == '-')
                polarity = 'balancing' if neg % 2 else 'reinforcing'
                min_strength = 'weak' if any(
                    ce['strength'] == 'weak' for ce in cycle_edges) else 'strong'
                loops.append({
                    'dims': cycle_nodes,
                    'edges': cycle_edges,
                    'polarity': polarity,
                    'min_strength': min_strength,
                })
            elif nxt not in path_nodes and len(path_nodes) < max_len:
                if nxt > start:
                    dfs(start, nxt, path_nodes + [nxt], path_edges + [e])

    for start in sorted({e['from'] for e in edges}):
        dfs(start, start, [start], [])
    return loops


def classify_loops(loops: list[dict], scores: dict | None = None,
                   trajectories: dict | None = None) -> list[dict]:
    """
    结合维度评分/趋势给回路标注参考方向（跳过值为 None 的未知维度）。
    """
    scores = scores or {}
    trajectories = trajectories or {}
    out = []
    for lp in loops:
        item = dict(lp)
        if lp['polarity'] == 'balancing':
            item['diagnosis'] = 'antagonistic'
        else:
            dims = lp['dims']
            dim_scores = [
                scores[d] for d in dims
                if d in scores and isinstance(scores[d], (int, float)) and not isinstance(scores[d], bool)
            ]
            avg = sum(dim_scores) / len(dim_scores) if dim_scores else None
            any_down = any(trajectories.get(d) == 'down' for d in dims)
            if any_down or (avg is not None and avg <= 2.5):
                item['diagnosis'] = 'vicious'
            elif not any_down and avg is not None and avg >= 3.5:
                item['diagnosis'] = 'virtuous'
            else:
                item['diagnosis'] = 'indeterminate'
        out.append(item)
    return out


def rank_leverage(edges: list[dict], loops: list[dict] | None = None) -> list[dict]:
    """
    图结构中心性排序（启发式初筛）：主键 = 回路参与数，次键 = 出入度（strong=2 / weak=1）。
    注：仅衡量拓扑中心性，不等同于 Donella Meadows 杠杆层级本身。
    """
    if loops is None:
        loops = find_feedback_loops(edges)
    loop_count: dict[str, int] = {}
    for lp in loops:
        for d in lp['dims']:
            loop_count[d] = loop_count.get(d, 0) + 1

    degree: dict[str, int] = {}
    for e in edges:
        w = _STRENGTH_ORDER[e['strength']]
        degree[e['from']] = degree.get(e['from'], 0) + w
        degree[e['to']] = degree.get(e['to'], 0) + w

    dims = sorted(set(loop_count) | set(degree))
    ranked = [{
        'dim': d,
        'label': DIMENSION_LABELS.get(d, d),
        'loop_count': loop_count.get(d, 0),
        'structural_degree': degree.get(d, 0),
    } for d in dims]
    ranked.sort(key=lambda x: (x['loop_count'], x['structural_degree']), reverse=True)
    return ranked


def cross_check_prescriptions(prescriptions: list[dict], edges: list[dict]) -> dict:
    """
    纯拓扑一跳处方交叉检查（不虚构多跳小数衰减幅度）：
      - 追踪每条处方对目标维度自身及直接出边（1-hop）的方向影响（'+' 改善 / '-' 恶化）
      - 标出被 ≥2 条处方直接拉向负向的维度（multi_worsened）
      - 标出存在直接正负方向冲突的处方对（conflicts）
    """
    adj: dict[str, list[dict]] = {}
    for e in edges:
        adj.setdefault(e['from'], []).append(e)

    per = []
    dim_pulls: dict[str, list[tuple[str, str]]] = {}

    for p in prescriptions:
        target = p['target_dimension']
        title = p.get('title', target)
        direction = 1 if float(p.get('direction', 1.0)) >= 0 else -1
        self_sign = '+' if direction > 0 else '-'
        direct_effects: list[dict] = [{'dim': target, 'direction': self_sign, 'hop': 0}]
        dim_pulls.setdefault(target, []).append((title, self_sign))

        for e in adj.get(target, []):
            edge_sign = 1 if e['sign'] == '+' else -1
            net_sign = '+' if (direction * edge_sign) > 0 else '-'
            direct_effects.append({
                'dim': e['to'],
                'direction': net_sign,
                'hop': 1,
                'strength': e['strength'],
            })
            dim_pulls.setdefault(e['to'], []).append((title, net_sign))

        per.append({
            'title': title,
            'target_dimension': target,
            'direct_effects': direct_effects,
        })

    multi_worsened = sorted(
        d for d, pairs in dim_pulls.items()
        if len({t for t, sgn in pairs if sgn == '-'}) >= 2
    )

    conflicts = []
    seen_conflicts: set[tuple[str, str, str]] = set()
    for d, pairs in dim_pulls.items():
        pos_titles = sorted({t for t, sgn in pairs if sgn == '+'})
        neg_titles = sorted({t for t, sgn in pairs if sgn == '-'})
        for tp in pos_titles:
            for tn in neg_titles:
                if tp != tn and (d, tp, tn) not in seen_conflicts:
                    seen_conflicts.add((d, tp, tn))
                    conflicts.append({'dim': d, 'prescription_a': tp, 'prescription_b': tn})

    return {
        'per_prescription': per,
        'multi_worsened': multi_worsened,
        'conflicts': conflicts,
    }


def analyze_graph(payload: dict) -> dict:
    """一次性入口（供 CLI）：payload = {edges, scores?, trajectories?, prescriptions?}。"""
    edges = payload.get('edges', [])
    errors = validate_edges(edges)
    if errors:
        return {'errors': errors}

    loops = classify_loops(
        find_feedback_loops(edges),
        scores=payload.get('scores'),
        trajectories=payload.get('trajectories'),
    )
    result = {
        'loops': [{
            'path': ' → '.join(lp['dims'] + [lp['dims'][0]]),
            'dims': lp['dims'],
            'polarity': lp['polarity'],
            'diagnosis': lp['diagnosis'],
            'min_strength': lp['min_strength'],
        } for lp in loops],
        'leverage_ranking': rank_leverage(edges, loops),
        'heuristic_note': '纯拓扑闭环与一跳方向冲突检查（可选启发式辅助），不构成量化预测',
    }
    if payload.get('prescriptions'):
        result['prescription_check'] = cross_check_prescriptions(
            payload['prescriptions'], edges)
    return result
