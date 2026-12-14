"""
Tool: ACH 竞争假说启发式评分（纯计算，可选辅助）

v3.0 修复：
  - _diagnosticity() 统一按声明的全部假说集合展开（缺省假说补 'N'），消除省略 'N' 与显式写 'N' 权重不一致的 bug
  - 排序将 untestable（零支持零反证）置底，避免不可检验假说排在有大量支持但含弱反证的假说之前
  - 保持单源反证防误杀提示与显式启发式声明
"""

from __future__ import annotations

_TIER_WEIGHT = {1: 3.0, 2: 2.0, 3: 1.0}
_NON_DIAGNOSTIC_FACTOR = 0.25   # 全 C / 全 I（对所有假说同关系）降权
_ELIMINATION_THRESHOLD = 3.0    # 加权不一致分 ≥ 此值 → eliminated

VALID_RATINGS = {'C', 'I', 'N'}


def validate_matrix(hypotheses: list[dict], evidence: list[dict]) -> list[str]:
    """校验假说清单与证据矩阵，返回错误列表；空列表 = 通过。"""
    errors: list[str] = []
    if not isinstance(hypotheses, list) or not hypotheses:
        return ['hypotheses 必须是非空数组']
    ids = []
    for i, h in enumerate(hypotheses):
        if not isinstance(h, dict) or not h.get('id'):
            errors.append(f'hypotheses[{i}] 缺少 id')
        else:
            ids.append(h['id'])
    if len(set(ids)) != len(ids):
        errors.append('hypotheses id 重复')

    if not isinstance(evidence, list) or not evidence:
        errors.append('evidence 必须是非空数组')
        return errors
    id_set = set(ids)
    for i, e in enumerate(evidence):
        tag = f'evidence[{i}]'
        if not isinstance(e, dict):
            errors.append(f'{tag} 必须是对象')
            continue
        tier = e.get('tier')
        if tier not in _TIER_WEIGHT:
            errors.append(f'{tag}.tier 必须是 1/2/3，实际为 {tier!r}')
        ratings = e.get('ratings')
        if not isinstance(ratings, dict) or not ratings:
            errors.append(f'{tag}.ratings 缺失或为空')
            continue
        for hid, r in ratings.items():
            if hid not in id_set:
                errors.append(f'{tag}.ratings 引用了未声明的假说 {hid!r}')
            if r not in VALID_RATINGS:
                errors.append(f'{tag}.ratings[{hid}] 必须是 C/I/N，实际为 {r!r}')
    return errors


def _diagnosticity(ratings: dict, hypothesis_ids: list[str] | None = None) -> float:
    """
    证据的鉴别力：按完整假说集合计算（未列出的假说统一视作 'N'）。
    - 全 N → 0.0（无信息量）
    - 对所有声明假说打出完全相同的非 N 标记（全 C 或全 I）→ 0.25（无区分力）
    - 否则 → 1.0（具备区分力）
    """
    if hypothesis_ids:
        full_vals = [ratings.get(hid, 'N') for hid in hypothesis_ids]
    else:
        full_vals = list(ratings.values())
    non_neutral = [r for r in full_vals if r in ('C', 'I')]
    if not non_neutral:
        return 0.0
    if len(set(full_vals)) == 1:
        return _NON_DIAGNOSTIC_FACTOR
    return 1.0


def score_hypotheses(hypotheses: list[dict], evidence: list[dict]) -> dict:
    """计算每个假说的加权一致/不一致分并输出启发式排序与结构信号。"""
    errors = validate_matrix(hypotheses, evidence)
    if errors:
        return {'errors': errors}

    hypothesis_ids = [h['id'] for h in hypotheses]
    ranking = []
    for h in hypotheses:
        hid = h['id']
        w_i = w_c = 0.0
        i_count = c_count = n_count = 0
        strongest_i = None
        strongest_i_w = 0.0
        for e in evidence:
            r = e.get('ratings', {}).get(hid, 'N')
            if r == 'N':
                n_count += 1
                continue
            w = _TIER_WEIGHT[e['tier']] * _diagnosticity(e['ratings'], hypothesis_ids)
            if r == 'I':
                i_count += 1
                w_i += w
                if w > strongest_i_w:
                    strongest_i_w = w
                    strongest_i = {'description': e.get('description', ''), 'tier': e['tier']}
            else:
                c_count += 1
                w_c += w

        if w_i >= _ELIMINATION_THRESHOLD:
            status = 'eliminated'
        elif w_i > 0:
            status = 'stressed'
        elif i_count + c_count == 0:
            status = 'untestable'
        else:
            status = 'active'

        ranking.append({
            'id': hid,
            'statement': h.get('statement', ''),
            'status': status,
            'weighted_inconsistency': round(w_i, 2),
            'weighted_consistency': round(w_c, 2),
            'i_count': i_count,
            'c_count': c_count,
            'n_count': n_count,
            'strongest_i': strongest_i,
        })

    # 可检验假说优先于 untestable；其内部按加权不一致分升序、一致分降序排列
    ranking.sort(key=lambda x: (
        x['status'] == 'untestable',
        x['weighted_inconsistency'],
        -x['weighted_consistency'],
    ))

    flags: list[str] = []
    statuses = [r['status'] for r in ranking]
    survivors = [r for r in ranking if r['status'] in ('active', 'stressed')]
    if 'eliminated' not in statuses and len(survivors) >= 2:
        flags.append('全部假说存活——系统处于高不确定状态，多个解释模型同时可行（这本身是关键发现）')
    if all(s == 'eliminated' for s in statuses):
        flags.append('全部假说被排除——须复查证据矩阵是否有误，或补充新假说')
    for r in ranking:
        if r['status'] == 'untestable':
            flags.append(f'{r["id"]} 不可检验（全部证据为 N）——标注"不可检验"而非"成立"')
        if r['status'] == 'stressed' and r['strongest_i'] and r['strongest_i']['tier'] == 3:
            flags.append(f'{r["id"]} 的不一致证据最高仅 T3——排除信心有限，建议 Round 2 求证')
        if r['status'] == 'eliminated' and r['i_count'] == 1:
            flags.append(
                f'{r["id"]} 仅因单条反证被判 eliminated——若该反证为官方否认或单源声明，'
                f'请人工复核其独立性，避免单源误杀'
            )

    return {
        'ranking': ranking,
        'flags': flags,
        'heuristic_note': 'ACH 加权排序是可选启发式辅助，不替代分析师对信源独立性与官方战略模糊的判断',
        'errors': [],
    }
