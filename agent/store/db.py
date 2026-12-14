"""
分析结果持久化、硬校验与跨期预测账本（v3.0：剥离 HTML/SVG 展示层至 render_html.py）

存储路径：~/.system_pathology/data/{safe_system_name}/{YYYYMMDD}[_vN].json
Obsidian 导出（MD 报告 + 研究素材）：
  ~/Library/Mobile Documents/iCloud~md~obsidian/Documents/System Pathology/ (或 SYSTEM_XRAY_OUTPUT_DIR)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from agent.tools.collector import normalize_url, select_verification_sample  # noqa: F401

DATA_DIR = Path.home() / '.system_pathology' / 'data'
ALIASES_PATH = DATA_DIR.parent / 'aliases.json'

_VALID_DIMS = {'D1', 'D2', 'D3', 'D4', 'D5', 'D6', 'D7'}
_VALID_SOURCE_STEPS = {'dimension_analysis', 'cross_dimensional'}
_VALID_EVENT_TYPES = {'persistence', 'occurrence'}
_VALID_OUTPUT_MODES = {'full', 'brief', 'focused', 'update'}
_VALID_VERIFICATION_RESULTS = {'confirmed', 'falsified', 'on_track', 'pending', 'inconclusive'}
_RESOLVED_VERIFICATION_RESULTS = {'confirmed', 'falsified', 'inconclusive'}
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_STEM_VERSION_RE = re.compile(r'^(\d{8})(?:_v(\d+))?$')

# S0 原子：按断言类型设定过期阈值（天），取代一刀切固定阈值；None = 不按时间过期
CLAIM_TYPE_STALENESS: dict[str, int | None] = {
    'market_price':       1,
    'crisis_status':      2,
    'officeholder':       7,
    'operational_status': 7,
    'policy_in_force':    90,
    'financial_period':   120,
    'statistical_series': 180,
    'structural_fact':    365,
    'charter_rule':       730,
    'historical_fact':    None,
}

_FAST_CADENCE_TYPES = {'geopolitical', 'relational'}


def _parse_date(s):
    """解析 YYYY-MM-DD / YYYYMMDD 为 datetime；失败返回 None。"""
    if not s:
        return None
    digits = str(s).replace('-', '').replace('/', '')
    if len(digits) < 8:
        return None
    try:
        return datetime(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None


def check_claim_staleness(claim: dict, as_of_date: str | None = None) -> dict:
    """
    按断言类型检查单条断言是否过期。
    返回 {claim_type, threshold_days, age_days, stale, status, note}，
    status ∈ {'fresh', 'stale', 'unknown'}，显式区分"无法判断时效"与"已确认新鲜"。
    """
    ctype = str(claim.get('claim_type') or 'structural_fact').lower()
    if ctype not in CLAIM_TYPE_STALENESS:
        return {
            'claim_type': ctype, 'threshold_days': None, 'age_days': None,
            'stale': False, 'status': 'unknown',
            'note': f'未知 claim_type "{ctype}"，无法判断时效',
        }
    threshold = CLAIM_TYPE_STALENESS[ctype]
    if threshold is None:
        return {
            'claim_type': ctype, 'threshold_days': None, 'age_days': None,
            'stale': False, 'status': 'fresh', 'note': '历史事实不按时间过期',
        }
    as_of = _parse_date(as_of_date) or datetime.now()
    anchor_raw = claim.get('event_time') or claim.get('date')
    if not anchor_raw and isinstance(claim.get('sources'), list):
        dates = [s.get('date') for s in claim['sources'] if isinstance(s, dict) and s.get('date')]
        anchor_raw = max(dates) if dates else None
    anchor = _parse_date(anchor_raw)
    if anchor is None:
        return {
            'claim_type': ctype, 'threshold_days': threshold, 'age_days': None,
            'stale': False, 'status': 'unknown', 'note': '缺少时间锚点，无法判断时效',
        }
    age = (as_of - anchor).days
    stale = age > threshold
    note = f'{ctype} 已过 {age} 天（阈值 {threshold} 天）' if stale else f'在 {threshold} 天有效窗内（{age} 天）'
    return {
        'claim_type': ctype, 'threshold_days': threshold, 'age_days': age,
        'stale': stale, 'status': 'stale' if stale else 'fresh', 'note': note,
    }


def _norm_claim_text(text: str) -> str:
    return re.sub(r'\s+', '', (text or '').strip()).lower()


def make_prediction_id(prediction: str, time_horizon: str = '') -> str:
    """为预测生成稳定短 ID（用于跨期复核与去重，避免仅靠文本模糊匹配）。"""
    raw = f'{_norm_claim_text(prediction)}|{str(time_horizon or "").strip()}'
    return 'pred_' + hashlib.sha1(raw.encode('utf-8')).hexdigest()[:10]


def _ensure_prediction_ids(analysis: dict) -> dict:
    """浅拷贝 analysis 并为 predictions 补齐稳定 id（不原地篡改调用方字典）。"""
    out = dict(analysis)
    for field in ('predictions', 'candidate_predictions'):
        items = out.get(field)
        if isinstance(items, list):
            patched = []
            for p in items:
                if isinstance(p, dict):
                    cp = dict(p)
                    if not cp.get('id') and cp.get('prediction'):
                        cp['id'] = make_prediction_id(cp['prediction'], cp.get('time_horizon', ''))
                    patched.append(cp)
                else:
                    patched.append(p)
            out[field] = patched
    return out


def _validate_predictions(preds, field_name: str) -> list[str]:
    """校验预测数组的字段完整性与取值合法性，返回错误列表。"""
    errors: list[str] = []
    if not isinstance(preds, list):
        return [f'{field_name} 必须是数组，实际为 {type(preds).__name__}']

    required = ['prediction', 'falsification_condition', 'time_horizon',
                'confidence', 'dimension_link', 'source_step']
    for i, p in enumerate(preds):
        tag = f'{field_name}[{i}]'
        if not isinstance(p, dict):
            errors.append(f'{tag} 必须是对象')
            continue
        for key in required:
            if key not in p or p[key] in (None, ''):
                errors.append(f'{tag} 缺少必填字段 `{key}`')

        th = p.get('time_horizon')
        if th is not None and not _DATE_RE.match(str(th)):
            errors.append(f'{tag}.time_horizon 必须为绝对日期 YYYY-MM-DD，实际为 "{th}"')
        elif th is not None:
            try:
                datetime.strptime(str(th), '%Y-%m-%d')
            except ValueError:
                errors.append(f'{tag}.time_horizon 不是合法日期："{th}"')

        conf = p.get('confidence')
        if conf is not None:
            if not isinstance(conf, (int, float)) or isinstance(conf, bool):
                errors.append(f'{tag}.confidence 必须是数字，实际为 {conf!r}')
            elif not (0.0 <= conf <= 1.0):
                errors.append(f'{tag}.confidence 必须在 [0,1] 区间，实际为 {conf}')

        dl = p.get('dimension_link')
        if dl is not None and dl not in _VALID_DIMS:
            errors.append(f'{tag}.dimension_link 必须是 D1-D7，实际为 "{dl}"')

        ss = p.get('source_step')
        if ss is not None and ss not in _VALID_SOURCE_STEPS:
            errors.append(
                f'{tag}.source_step 必须是 {sorted(_VALID_SOURCE_STEPS)} 之一，实际为 "{ss}"'
            )

        et = p.get('event_type')
        if et is not None and str(et).lower() not in _VALID_EVENT_TYPES:
            errors.append(
                f'{tag}.event_type 必须是 {sorted(_VALID_EVENT_TYPES)} 之一，实际为 "{et}"'
            )
    return errors


def _validate_previous_verifications(items) -> list[str]:
    errors: list[str] = []
    if not isinstance(items, list):
        return [f'previous_prediction_verifications 必须是数组，实际为 {type(items).__name__}']
    for i, r in enumerate(items):
        tag = f'previous_prediction_verifications[{i}]'
        if not isinstance(r, dict):
            errors.append(f'{tag} 必须是对象')
            continue
        res = r.get('verification_result')
        if res is not None and str(res).lower() not in _VALID_VERIFICATION_RESULTS:
            errors.append(
                f'{tag}.verification_result 必须是 {sorted(_VALID_VERIFICATION_RESULTS)} 之一，实际为 "{res}"'
            )
    return errors


def validate_analysis(analysis: dict) -> list[str]:
    """
    v3.0 持久化前硬校验（与 references/diagnostic-schema.json 严格对齐）：
      - output_mode ∈ {full, brief, focused, update}（默认 full）
      - focused / update 模式：key_claims 必填且非空，dimension_scores 可选
      - full / brief 模式：dimension_scores 必填且非空；单维允许 null（外部不可观测）
      - 任何模式下，若载荷性断言被独立复核判 contradicted，一律硬阻断持久化与导出
      - predictions / candidate_predictions / previous_prediction_verifications 字段合法性
      - dimension_evidence（如有）：仅对非 null 的已评分维度强制要求 ≥1 条带 url 的信源
    """
    errors: list[str] = []
    if not isinstance(analysis, dict):
        return [f'analysis 必须是对象，实际为 {type(analysis).__name__}']

    mode = str(analysis.get('output_mode', 'full')).lower()
    if mode not in _VALID_OUTPUT_MODES:
        errors.append(f'output_mode 必须是 {sorted(_VALID_OUTPUT_MODES)} 之一，实际为 {analysis.get("output_mode")!r}')

    scores = analysis.get('dimension_scores')
    if mode in ('full', 'brief'):
        if scores is None:
            errors.append('缺少必填字段 `dimension_scores`（full/brief 模式必填；focused/update 模式可省略）')
        elif not isinstance(scores, dict):
            errors.append(f'dimension_scores 必须是对象，实际为 {type(scores).__name__}')
        elif not scores:
            errors.append('dimension_scores 不能为空（单维未知可填 null，勿留空对象）')
    elif scores is not None and not isinstance(scores, dict):
        errors.append(f'dimension_scores 必须是对象，实际为 {type(scores).__name__}')

    if isinstance(scores, dict) and scores:
        unknown = set(scores) - _VALID_DIMS
        if unknown:
            errors.append(
                f'dimension_scores 含非法维度键：{sorted(unknown)}'
                f'（仅允许 D1-D7 短键；描述性键如 D1_boundary_topology 会让雷达图工具失效）'
            )
        for dim, val in scores.items():
            if dim not in _VALID_DIMS or val is None:
                continue
            if not isinstance(val, (int, float)) or isinstance(val, bool):
                errors.append(f'dimension_scores.{dim} 必须是 1-5 数字或 null，实际为 {val!r}')
            elif not (1 <= val <= 5):
                errors.append(f'dimension_scores.{dim} 必须在 1-5 区间，实际为 {val}')

    overall = analysis.get('overall_score')
    if overall is not None:
        if not isinstance(overall, (int, float)) or isinstance(overall, bool):
            errors.append(f'overall_score 必须是数字，实际为 {overall!r}')
        elif not (1 <= overall <= 5):
            errors.append(f'overall_score 必须在 1-5 区间，实际为 {overall}')

    # key_claims 账本校验 + contradicted 载荷断言硬阻断
    kc = analysis.get('key_claims')
    if mode in ('focused', 'update'):
        if not isinstance(kc, list) or not kc:
            errors.append(f'{mode} 模式必须提供非空 `key_claims` 证据断言账本')
    if kc is not None:
        if not isinstance(kc, list):
            errors.append(f'key_claims 必须是数组，实际为 {type(kc).__name__}')
        else:
            for i, c in enumerate(kc):
                if not isinstance(c, dict):
                    errors.append(f'key_claims[{i}] 必须是对象')
                    continue
                if not c.get('claim'):
                    errors.append(f'key_claims[{i}] 缺少非空 `claim`')
                ic = c.get('independent_check')
                status = str(ic.get('status', '')).lower() if isinstance(ic, dict) else ''
                if c.get('loads') and status == 'contradicted':
                    short = (c.get('claim', '') or '')[:32]
                    errors.append(
                        f'🛑 独立复核已推翻载荷性断言「{short}」——须先修订依赖它的 {c.get("loads")} 再落盘导出'
                    )

    if 'predictions' in analysis:
        errors.extend(_validate_predictions(analysis['predictions'], 'predictions'))
    if 'candidate_predictions' in analysis:
        errors.extend(_validate_predictions(analysis['candidate_predictions'], 'candidate_predictions'))
    if 'previous_prediction_verifications' in analysis:
        errors.extend(_validate_previous_verifications(analysis['previous_prediction_verifications']))

    # dimension_evidence：仅对有具体数值评分（非 null）的维度要求 ≥1 条带 url 信源
    dim_ev = analysis.get('dimension_evidence')
    if dim_ev is not None:
        if not isinstance(dim_ev, dict):
            errors.append(f'dimension_evidence 必须是对象，实际为 {type(dim_ev).__name__}')
        elif isinstance(scores, dict) and scores:
            for dim, val in scores.items():
                if dim not in _VALID_DIMS or val is None:
                    continue
                items = dim_ev.get(dim)
                if not items or not isinstance(items, list):
                    errors.append(f'dimension_evidence.{dim} 缺失或非数组（该维度有评分却无证据）')
                    continue
                if not any(isinstance(it, dict) and it.get('url') for it in items):
                    errors.append(f'dimension_evidence.{dim} 无任何带 url 的信源（评分须可追溯）')

    return errors


def _tier_num(t) -> int:
    if isinstance(t, int):
        return t if t in (1, 2, 3) else 9
    m = re.search(r'[123]', str(t))
    return int(m.group()) if m else 9


def _distinct_source_count(sources) -> int:
    if not isinstance(sources, list):
        return 0
    return len({normalize_url(s.get('url')) for s in sources
                if isinstance(s, dict) and normalize_url(s.get('url'))})


def _best_tier(sources) -> int:
    """返回支撑信源里最高的层级（数字最小=最高）；无则 9。"""
    tiers = [_tier_num(s.get('tier')) for s in sources if isinstance(s, dict)] if isinstance(sources, list) else []
    return min(tiers) if tiers else 9


def triage_claims_for_factcheck(key_claims: list[dict], max_n: int = 5) -> list[dict]:
    """
    从关键断言账本里挑出最该派独立 fact_check 子代理复核的载荷性薄佐证断言。
    ⚠️ 局限：账本由主流程自报——信源计数是下限而非同源独立性证明；真正的独立性判定由独立 fact_check 完成。
    """
    triaged = []
    for c in key_claims or []:
        if not isinstance(c, dict):
            continue
        loads = c.get('loads')
        if not loads:
            continue
        ic = c.get('independent_check')
        if isinstance(ic, dict) and str(ic.get('status', '')).lower() in ('confirmed', 'contradicted'):
            continue
        srcs = c.get('sources')
        n_src = _distinct_source_count(srcs)
        best_t = _best_tier(srcs)
        thin = n_src < 2 or best_t == 3
        if not thin:
            continue
        reason = []
        if n_src < 2:
            reason.append('单一信源')
        if best_t == 3:
            reason.append('仅 T3 支撑')
        triaged.append({
            'claim': c.get('claim', ''),
            'loads': loads,
            'n_sources': n_src,
            'best_tier': best_t,
            'reason': '；'.join(reason),
            'stakes': len(loads) if isinstance(loads, list) else 1,
        })
    triaged.sort(key=lambda x: x['stakes'], reverse=True)
    return triaged[:max(0, max_n)]


def process_warnings(analysis: dict) -> list[str]:
    """
    非阻塞流程告警（提醒可能被静默跳过的流程步骤）。
    注：contradicted 载荷断言已在 validate_analysis() 升级为硬阻断错误，此处仍保留提示以兼容直接调用。
    """
    warnings: list[str] = []
    if not isinstance(analysis, dict):
        return warnings

    scores = analysis.get('dimension_scores')
    scored_dims = {k: v for k, v in (scores or {}).items() if v is not None} if isinstance(scores, dict) else {}
    if 'dimension_evidence' not in analysis and scored_dims:
        warnings.append('⚠️ 缺 dimension_evidence：已评分维度未挂可追溯信源（建议补记以保证可审计）')

    mode = str(analysis.get('output_mode', 'full')).lower()
    kc = analysis.get('key_claims')
    if kc is None and scored_dims and mode == 'full':
        warnings.append('⚠️ 缺 key_claims 账本：未登记载荷性事实断言，无法分诊薄佐证断言做独立复核')
    elif isinstance(kc, list):
        for c in kc:
            if not isinstance(c, dict) or not c.get('loads'):
                continue
            ic = c.get('independent_check')
            status = str(ic.get('status', '')).lower() if isinstance(ic, dict) else ''
            thin = _distinct_source_count(c.get('sources')) < 2 or _best_tier(c.get('sources')) == 3
            short = (c.get('claim', '') or '')[:24]
            if status == 'contradicted':
                warnings.append(
                    f'🛑 独立复核推翻了载荷性断言「{short}…」——依赖它的 {c.get("loads")} 须修订或撤下'
                )
            elif thin and status != 'confirmed':
                warnings.append(
                    f'⚠️ 载荷性断言「{short}…」佐证单薄（{_distinct_source_count(c.get("sources"))}源/最高T{_best_tier(c.get("sources"))}）且未独立复核——'
                    f'支撑 {c.get("loads")}，建议派 fact_check 独立求证'
                )
            if c.get('claim_type'):
                as_of_raw = (analysis.get('process_metadata') or {}).get('as_of_date') or analysis.get('analysis_date')
                st = check_claim_staleness(c, as_of_date=as_of_raw)
                if st['stale']:
                    warnings.append(
                        f'⚠️ 断言过期「{short}…」：{st["note"]}（支撑 {c.get("loads")}）'
                    )

    pm = analysis.get('process_metadata')
    if pm is None:
        warnings.append('⚠️ 缺 process_metadata：无法核查 Round2/ACH/信源探活是否被跳过（建议补记）')
        return warnings
    if not isinstance(pm, dict):
        warnings.append(f'⚠️ process_metadata 必须是对象，实际为 {type(pm).__name__}')
        return warnings

    if mode == 'full' and pm.get('ach_run') is False:
        warnings.append('⚠️ full 模式但竞争假说检验未运行——可能锚定首个叙事，存在确认偏差')
    if pm.get('round2_triggered') and not pm.get('round2_run'):
        warnings.append('⚠️ Round2 深度研究已触发但未运行——HIGH 矛盾/缺 T1 定量声明可能未求证')
    if not pm.get('source_verification_done'):
        warnings.append('⚠️ 信源探活抽查（--verify-sources）未执行——存在死链/标题不符风险')
    else:
        sv = analysis.get('source_verification')
        if not sv or not isinstance(sv, list):
            warnings.append('⚠️ 声称已做信源探活，但缺 source_verification 记录——无法证明真核验过')
        else:
            bad = [v for v in sv if isinstance(v, dict) and str(v.get('status', '')).lower() in ('dead', 'mismatch')]
            if bad:
                warnings.append(
                    f'⚠️ 信源探活发现 {len(bad)} 条失效/不符（dead/mismatch）——依赖这些信源的结论须复核或撤下'
                )

    unresolved = pm.get('unresolved_high_contradictions')
    n_unresolved = unresolved if isinstance(unresolved, int) else (len(unresolved) if isinstance(unresolved, list) else 0)
    if n_unresolved > 0 and str(pm.get('confidence_label', '')).lower() == 'high':
        warnings.append(
            f'⚠️ 存在 {n_unresolved} 条未解决的 HIGH 矛盾，但置信度标为 high——置信度应封顶至 partial'
        )

    latest = _parse_date(pm.get('latest_source_date'))
    as_of = _parse_date(pm.get('as_of_date')) or _parse_date(analysis.get('analysis_date'))
    cadence = str(pm.get('cadence', '')).lower()
    sys_type = analysis.get('system_type')
    is_fast = (
        cadence == 'fast'
        or (cadence != 'normal' and (sys_type is None or sys_type in _FAST_CADENCE_TYPES))
    )
    lag_threshold = 2 if is_fast else 30
    if latest and as_of:
        gap = (as_of - latest).days
        if gap >= lag_threshold:
            warnings.append(
                f'⚠️ 信息滞后：最新信源({pm.get("latest_source_date")})距分析基准({pm.get("as_of_date") or analysis.get("analysis_date")}) {gap} 天'
                f'（当前节奏阈值 {lag_threshold} 天）——建议补查最新进展再定稿'
            )
    if pm.get('breaking_event_sweep_done') is False:
        warnings.append('⚠️ 未做突发事件扫描（定稿前未查"今天/过去 24-48 小时"重大事件）——可能漏掉改写诊断的最新进展')

    return warnings


_DEFAULT_OBSIDIAN_DIR = Path.home() / 'Library' / 'Mobile Documents' / 'iCloud~md~obsidian' / 'Documents' / 'System Pathology'
OBSIDIAN_DIR = Path(os.environ['SYSTEM_XRAY_OUTPUT_DIR']) if os.environ.get('SYSTEM_XRAY_OUTPUT_DIR') else _DEFAULT_OBSIDIAN_DIR


def _norm_alias_key(name: str) -> str:
    return re.sub(r'[\s_\-/:\\]+', '', (name or '').strip()).lower()


def load_aliases() -> dict[str, str]:
    """读取实体别名映射表 {alias: canonical_name}；缺失或损坏时安全返回空表。"""
    if not ALIASES_PATH.exists():
        return {}
    try:
        data = json.loads(ALIASES_PATH.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def register_alias(alias: str, canonical: str) -> str:
    """登记一条实体别名映射并持久化到 aliases.json。"""
    aliases = load_aliases()
    aliases[alias.strip()] = canonical.strip()
    ALIASES_PATH.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(ALIASES_PATH, json.dumps(aliases, ensure_ascii=False, indent=2))
    return str(ALIASES_PATH)


def resolve_system_name(system_name: str) -> str:
    """通过 aliases.json 及宽松空格/下划线归一解析规范实体名。"""
    aliases = load_aliases()
    if system_name in aliases:
        return aliases[system_name]
    target_norm = _norm_alias_key(system_name)
    for k, v in aliases.items():
        if _norm_alias_key(k) == target_norm:
            return v
    return system_name


def _safe_dir_name(system_name: str) -> str:
    return system_name.replace('/', '_').replace(' ', '_').replace(':', '_').replace('\\', '_')


def _system_dir(system_name: str) -> Path:
    canonical = resolve_system_name(system_name)
    return DATA_DIR / _safe_dir_name(canonical)


def _matching_system_dirs(system_name: str) -> list[Path]:
    """查找规范目录、原名目录以及所有映射到同一规范名的别名/去空格同义目录（只读不改旧文件）。"""
    if not DATA_DIR.exists():
        return []
    canonical = resolve_system_name(system_name)
    aliases = load_aliases()
    target_norms = {_norm_alias_key(system_name), _norm_alias_key(canonical)}
    for k, v in aliases.items():
        if _norm_alias_key(v) in target_norms or _norm_alias_key(k) in target_norms:
            target_norms.add(_norm_alias_key(k))
            target_norms.add(_norm_alias_key(v))

    dirs: list[Path] = []
    seen: set[Path] = set()
    for candidate in (DATA_DIR / _safe_dir_name(canonical), DATA_DIR / _safe_dir_name(system_name)):
        if candidate.exists() and candidate.is_dir() and candidate not in seen:
            dirs.append(candidate)
            seen.add(candidate)
    for child in sorted(DATA_DIR.iterdir()):
        if child.is_dir() and child not in seen and _norm_alias_key(child.name) in target_norms:
            dirs.append(child)
            seen.add(child)
    return dirs


def _atomic_write_text(filepath: Path, text: str) -> None:
    """先写入同目录临时文件再原子替换，避免半写入污染历史档案。"""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(filepath.parent), prefix=f'.{filepath.name}.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, filepath)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _next_versioned_path(system_dir: Path, date_str: str, overwrite: bool = False) -> Path:
    base = system_dir / f'{date_str}.json'
    if overwrite or not base.exists():
        return base
    v = 2
    while True:
        cand = system_dir / f'{date_str}_v{v}.json'
        if not cand.exists():
            return cand
        v += 1


def save_analysis(
    system_name: str, system_type: str, analysis: dict,
    date_str: str | None = None, validate: bool = True,
    overwrite: bool = False,
) -> str:
    """
    保存分析结果，返回文件路径。
    - validate=True 时先做硬校验（含 contradicted 载荷断言阻断）
    - 检查 payload 自带 system_name / analysis_date 是否与入参冲突，冲突则报错
    - 入参元数据永远覆盖 payload 同名键，避免目录/文件名与内容不一致
    - 默认同日多跑不静默覆盖，自动递增 `{YYYYMMDD}_v2.json` 并原子落盘
    """
    if validate:
        errors = validate_analysis(analysis)
        if errors:
            raise ValueError(
                'analysis 结构校验失败，已拒绝持久化：\n  - ' + '\n  - '.join(errors)
            )

    if date_str is None:
        date_str = datetime.now().strftime('%Y%m%d')
    norm_date = date_str.replace('-', '')

    # 元数据冲突显式报错
    payload_sys = analysis.get('system_name')
    if payload_sys:
        expected_norms = {
            _norm_alias_key(system_name),
            _norm_alias_key(resolve_system_name(system_name)),
        }
        payload_norms = {
            _norm_alias_key(str(payload_sys)),
            _norm_alias_key(resolve_system_name(str(payload_sys))),
        }
        if not (expected_norms & payload_norms):
            raise ValueError(
                f'元数据冲突：payload.system_name="{payload_sys}" 与入参 system_name="{system_name}" 不一致'
            )

    payload_date = analysis.get('analysis_date')
    if payload_date and str(payload_date).replace('-', '') != norm_date:
        raise ValueError(
            f'元数据冲突：payload.analysis_date="{payload_date}" 与入参 date="{date_str}" 不一致'
        )

    system_dir = _system_dir(system_name)
    system_dir.mkdir(parents=True, exist_ok=True)
    filepath = _next_versioned_path(system_dir, norm_date, overwrite=overwrite)

    prepared = _ensure_prediction_ids(analysis)
    record = {
        **prepared,
        'system_name':   system_name,
        'system_type':   system_type,
        'analysis_date': norm_date,
        'saved_at':      datetime.now().isoformat(),
    }
    _atomic_write_text(filepath, json.dumps(record, ensure_ascii=False, indent=2))
    return str(filepath)


def _file_sort_key(p: Path) -> tuple[str, int, str]:
    stem_clean = p.stem.replace('-', '')
    m = _STEM_VERSION_RE.match(stem_clean)
    if m:
        return (m.group(1), int(m.group(2) or 1), p.name)
    return (stem_clean, 1, p.name)


def _collect_analysis_files(system_name: str) -> list[Path]:
    files: list[Path] = []
    for d in _matching_system_dirs(system_name):
        for f in d.glob('*.json'):
            if f.name == 'index.json':
                continue
            files.append(f)
    files.sort(key=_file_sort_key, reverse=True)
    return files


def load_latest(system_name: str) -> dict | None:
    """加载最近一次分析结果（自动跨规范名与别名目录聚合，同日取最新版本）。"""
    files = _collect_analysis_files(system_name)
    if not files:
        return None
    return json.loads(files[0].read_text(encoding='utf-8'))


def load_analysis(system_name: str, date_str: str) -> dict | None:
    """加载指定日期的最新版本分析结果。"""
    norm_date = date_str.replace('-', '')
    for f in _collect_analysis_files(system_name):
        if f.stem == date_str or f.stem.replace('-', '').startswith(norm_date):
            return json.loads(f.read_text(encoding='utf-8'))
    return None


def load_predictions(system_name: str, include_resolved: bool = False) -> list[dict]:
    """
    跨期聚合该系统所有历史分析中的未决预测（默认返回 pending / on_track）。

    按时间从旧到新回放每期 `predictions` 与 `previous_prediction_verifications`：
      - 为每条预测保留稳定 `id`、`origin_date` 与 `original_confidence`
      - 后续复核标为 confirmed / falsified / inconclusive 的退出未决池
      - 仍为 pending / on_track 的跨期保留，杜绝旧期未决预测在下期静默丢失
    """
    files = list(reversed(_collect_analysis_files(system_name)))
    if not files:
        return []

    by_id: dict[str, dict] = {}
    text_to_id: dict[str, str] = {}
    order: list[str] = []

    for f in files:
        try:
            data = json.loads(f.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            continue
        run_date = str(data.get('analysis_date') or f.stem)

        # 1. 先应用本期的上期预测复核结果
        for v in data.get('previous_prediction_verifications') or []:
            if not isinstance(v, dict):
                continue
            raw_orig = v.get('original_prediction')
            orig = raw_orig if isinstance(raw_orig, dict) else {}
            pred_text = v.get('prediction') or orig.get('prediction') or (raw_orig if isinstance(raw_orig, str) else '')
            horizon = v.get('time_horizon') or orig.get('time_horizon') or ''
            pid = v.get('id') or orig.get('id') or text_to_id.get(_norm_claim_text(pred_text))
            if not pid and pred_text:
                pid = make_prediction_id(pred_text, horizon)
            if not pid:
                continue
            status = str(v.get('verification_result') or 'pending').lower()
            if pid in by_id:
                by_id[pid]['status'] = status
                by_id[pid]['last_checked_date'] = run_date
                if v.get('updated_probability') is not None:
                    by_id[pid]['updated_probability'] = v['updated_probability']
                if v.get('note'):
                    by_id[pid]['last_note'] = v['note']
            elif pred_text:
                # 若旧期原始文件不在目录中，也从复核记录兜底重建未决条目
                orig_conf = v.get('original_confidence')
                if orig_conf is None:
                    orig_conf = orig.get('confidence')
                entry = {
                    'id': pid,
                    'prediction': pred_text,
                    'time_horizon': horizon,
                    'event_type': v.get('event_type') or orig.get('event_type') or 'persistence',
                    'confidence': orig_conf,
                    'original_confidence': orig_conf,
                    'origin_date': orig.get('origin_date') or run_date,
                    'status': status,
                    'last_checked_date': run_date,
                }
                if v.get('updated_probability') is not None:
                    entry['updated_probability'] = v['updated_probability']
                if v.get('note'):
                    entry['last_note'] = v['note']
                by_id[pid] = entry
                text_to_id[_norm_claim_text(pred_text)] = pid
                order.append(pid)

        # 2. 登记本期新提出的预测
        for p in data.get('predictions') or []:
            if not isinstance(p, dict) or not p.get('prediction'):
                continue
            pid = p.get('id') or make_prediction_id(p['prediction'], p.get('time_horizon', ''))
            norm_txt = _norm_claim_text(p['prediction'])
            if pid not in by_id:
                entry = dict(p)
                entry['id'] = pid
                entry.setdefault('original_confidence', p.get('confidence'))
                entry.setdefault('origin_date', run_date)
                entry.setdefault('status', 'pending')
                by_id[pid] = entry
                text_to_id[norm_txt] = pid
                order.append(pid)
            else:
                # 同一预测重复登记时，保留原始置信度与起点日期
                by_id[pid].setdefault('original_confidence', p.get('confidence'))
                by_id[pid].setdefault('origin_date', run_date)

    results = [by_id[pid] for pid in order]
    if include_resolved:
        return results
    return [p for p in results if str(p.get('status', 'pending')).lower() not in _RESOLVED_VERIFICATION_RESULTS]


def save_to_obsidian(
    system_name: str, system_type: str, report_markdown: str,
    date_str: str | None = None, output_dir: Path | None = None,
) -> str:
    """将诊断报告 Markdown 保存到 Obsidian 仓库。"""
    if date_str is None:
        date_str = datetime.now().strftime('%Y-%m-%d')

    target_dir = output_dir or OBSIDIAN_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    safe = system_name.replace('/', '-').replace('\\', '-').replace(':', '-')
    filename = f'{date_str} {safe} 系统诊断.md'
    filepath = target_dir / filename

    frontmatter = f"""---
title: "{system_name} 系统诊断报告"
date: {date_str}
type: system-xray
system: "{system_name}"
system_type: "{system_type}"
tags:
  - system-xray
  - {system_type}
---

"""
    _atomic_write_text(filepath, frontmatter + report_markdown)
    return str(filepath)


def save_research_materials(
    system_name: str,
    system_type: str,
    research_brief: dict,
    date_str: str | None = None,
    output_dir: Path | None = None,
) -> str:
    """保存 Research Brief 原始素材为 MD 格式到 Obsidian。"""
    if date_str is None:
        date_str = datetime.now().strftime('%Y-%m-%d')

    target_dir = output_dir or OBSIDIAN_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    safe = system_name.replace('/', '-').replace('\\', '-').replace(':', '-')
    filename = f'{date_str} {safe} 研究素材.md'
    filepath = target_dir / filename

    lines = [
        '---',
        f'title: "{system_name} 研究素材"',
        f'date: {date_str}',
        'type: research-materials',
        f'system: "{system_name}"',
        f'system_type: "{system_type}"',
        'tags:',
        '  - system-xray',
        '  - research-materials',
        f'  - {system_type}',
        '---',
        '',
        f'# {system_name} — 研究素材',
        f'**采集日期：** {date_str}',
        '',
    ]

    sources = research_brief.get('sources', [])
    if sources:
        lines += ['## 信源清单', '']
        for s in sources:
            tier_tag = f'T{s.get("tier", "?")}'
            date_tag = s.get('date', '日期未知')
            lines.append(f'### [{tier_tag}] {s.get("title", "无标题")}')
            lines.append(f'- **查询：** `{s.get("query", "")}`')
            if s.get('url'):
                lines.append(f'- **URL：** {s["url"]}')
            lines.append(f'- **日期：** {date_tag}')
            if s.get('excerpt'):
                lines.append(f'- **摘录：** {s["excerpt"]}')
            lines.append('')

    contradictions = research_brief.get('contradictions', [])
    if contradictions:
        lines += ['## 矛盾信号', '']
        for c in contradictions:
            sig = c.get('significance', 'medium').upper()
            lines.append(f'### [{sig}] {c.get("description", "")}')
            lines.append(f'- 来源 A: {c.get("source_a", "")}')
            lines.append(f'- 来源 B: {c.get("source_b", "")}')
            lines.append('')

    no_src = research_brief.get('no_source_perspectives', [])
    if no_src:
        lines += ['## 未覆盖视角', '']
        for p in no_src:
            lines.append(f'- {p}')
        lines.append('')

    stale = research_brief.get('stale_perspectives', [])
    if stale:
        lines += ['## 过期视角', '']
        for p in stale:
            lines.append(f'- {p}')
        lines.append('')

    pm = research_brief.get('process_metadata') if isinstance(research_brief.get('process_metadata'), dict) else {}
    conf = (
        research_brief.get('confidence')
        or pm.get('confidence_label')
        or 'unspecified'
    )
    rationale = (
        research_brief.get('confidence_rationale')
        or pm.get('confidence_rationale')
        or ''
    )
    lines += [
        '## 置信度评估',
        f'**等级：** {conf}',
        f'**理由：** {rationale}',
    ]

    _atomic_write_text(filepath, '\n'.join(lines))
    return str(filepath)


def list_analyses(system_name: str) -> list[dict]:
    """列出该系统的所有历史分析记录摘要（按日期与版本倒序，自动覆盖别名目录）。"""
    records = []
    for f in _collect_analysis_files(system_name):
        try:
            data = json.loads(f.read_text(encoding='utf-8'))
            records.append({
                'date':          data.get('analysis_date'),
                'system_type':   data.get('system_type'),
                'overall_score': data.get('overall_score'),
                'output_mode':   data.get('output_mode', 'full'),
                'file':          str(f),
            })
        except json.JSONDecodeError:
            continue
    return records
