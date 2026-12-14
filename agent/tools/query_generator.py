"""
Tool: 轻量多语种实体别名、时间窗与一手信源目录规划器（v3.0 瘦身版）

设计原则：
  - 确定性脚本负责：日期滚动窗（月初 1–10 日自动扩展为上月+当月）、双语实体别名解析、
    高价值一手信源目录与多语种触发提醒
  - 种子查询仅作轻量起点，允许高自主调查员根据具体研究问题动态生成检索式，不再用
    几十条刚性句式框死模型
"""

from __future__ import annotations

import re
from datetime import datetime

SYSTEM_TYPES = (
    'geopolitical',
    'government_agency',
    'public_company',
    'private_company',
    'market',
    'platform',
    'relational',
)

TIER_LABELS = {
    1: 'T1 官方/一手',
    2: 'T2 机构媒体/分析',
    3: 'T3 社区/间接',
}

# ── 轻量种子视角（每类仅保留核心对立轴 + 权力/激励线索，其余由调查员动态展开）──

SEED_PERSPECTIVES: dict[str, list[tuple[str, str, int, int, str]]] = {
    'geopolitical': [
        ('official_domestic',    '官方/公报',     1, 1, '{name} official statement OR communiqué OR policy {prev_year} OR {year}'),
        ('opposition_dissident', '独立/批评视角', 2, 1, '{name} criticism OR opposition OR independent analysis {prev_year} OR {year}'),
        ('economic_indicators',  '经济与财政',    2, 1, '{name} economy OR fiscal OR IMF OR World Bank {prev_year} OR {year}'),
        ('leadership_power',     '权力与人事',    2, 1, '{name} leadership OR succession OR reshuffle OR faction {prev_year} OR {year}'),
        ('think_tank',           '智库深度评估',  2, 2, '{name} site:brookings.edu OR site:carnegieendowment.org OR site:chathamhouse.org OR site:csis.org {prev_year} OR {year}'),
    ],
    'government_agency': [
        ('official_docs',   '官方文件与预算', 1, 1, '{name} official directive OR budget OR annual report {prev_year} OR {year}'),
        ('accountability',  '审计与问责',     1, 1, '{name} audit OR inspector general OR oversight OR enforcement {prev_year} OR {year}'),
        ('power_dynamics',  '权限与独立性',   2, 1, '{name} leadership OR jurisdiction OR regulatory capture {prev_year} OR {year}'),
        ('public_trust',    '公众与对象反馈', 3, 2, '{name} backlash OR complaint OR reform debate {prev_year} OR {year}'),
    ],
    'public_company': [
        ('financial',        '财报与监管披露', 1, 1, '{name} earnings OR 10-K OR 20-F OR annual report OR guidance {prev_year} OR {year}'),
        ('competitive',      '竞争与空头质疑', 2, 1, '{name} competition OR market share loss OR short seller OR risk {prev_year} OR {year}'),
        ('governance_power', '治理与控制权',   2, 1, '{name} governance OR board OR succession OR shareholder {prev_year} OR {year}'),
        ('employee',         '内部运营信号',   3, 2, '{name} layoffs OR restructuring OR culture OR Glassdoor {prev_year} OR {year}'),
    ],
    'private_company': [
        ('funding_business', '融资与商业真相', 2, 1, '{name} funding OR revenue OR valuation OR burn rate {prev_year} OR {year}'),
        ('founder_power',    '创始人与治理权', 2, 1, '{name} founder OR board OR executive departure OR governance {prev_year} OR {year}'),
        ('regulatory_legal', '监管与诉讼',     1, 1, '{name} lawsuit OR regulatory OR investigation OR compliance {prev_year} OR {year}'),
        ('insider_signal',   '员工与客户信号', 3, 2, '{name} layoffs OR employee review OR customer churn {prev_year} OR {year}'),
    ],
    'market': [
        ('structural_data', '行业数据与集中度', 2, 1, '{name} market share OR pricing power OR supply chain {prev_year} OR {year}'),
        ('policy_reg',      '政策与监管边界',   1, 1, '{name} regulation OR antitrust OR tariff OR subsidy {prev_year} OR {year}'),
        ('contrarian',      '周期与反面观点',   2, 2, '{name} overcapacity OR bubble OR bottleneck OR downturn {prev_year} OR {year}'),
    ],
    'platform': [
        ('platform_power',  '平台规则与抽佣权', 2, 1, '{name} take rate OR policy change OR governance OR antitrust {prev_year} OR {year}'),
        ('ecosystem_voice', '商家/开发者摩擦',  3, 1, '{name} developer OR merchant OR creator complaint OR exit {prev_year} OR {year}'),
        ('financial_scale', '规模与留存数据',   1, 1, '{name} GMV OR MAU OR retention OR financial report {prev_year} OR {year}'),
    ],
    # 关系系统：通用多行为体互动（同时覆盖商业/平台/治理博弈与地缘对抗，不硬绑定军事冲突）
    'relational': [
        ('interaction_friction', '摩擦与升级信号', 2, 1, '{name} dispute OR friction OR escalation OR retaliation OR standoff {prev_year} OR {year}'),
        ('coordination_offramp', '谈判与缓和机制', 2, 1, '{name} negotiation OR settlement OR agreement OR dialogue OR compromise {prev_year} OR {year}'),
        ('parties_official',     '各方公开立场',   1, 1, '{name} official statement OR red line OR terms OR filing {prev_year} OR {year}'),
        ('leverage_dependency',  '筹码与相互依赖', 2, 1, '{name} leverage OR dependency OR deterrence OR chokepoint OR switching cost {prev_year} OR {year}'),
        ('third_party_context',  '第三方与外部约束', 2, 2, '{name} regulator OR mediator OR third party OR spillover {prev_year} OR {year}'),
    ],
}

# ── 高价值一手信源目录与多语种检测注册表 ──

LANGUAGE_REGISTRY: dict[str, dict] = {
    'zh': {
        'label': '中文',
        'unicode_pattern': re.compile(r'[\u4e00-\u9fff\u3400-\u4dbf]'),
        'topic_keywords': re.compile(
            r'\b(china|chinese|beijing|shanghai|shenzhen|guangzhou|hong\s*kong|taiwan|'
            r'sino|huawei|alibaba|tencent|bytedance|baidu|xiaomi|byd|catl|'
            r'ccp|prc|pla|belt\s*and\s*road|xi\s*jinping|'
            r'us.china|china.us|sino.american|cross.strait)\b',
            re.IGNORECASE,
        ),
        'primary_sources': {
            'T1': ['gov.cn', 'pbc.gov.cn', 'csrc.gov.cn', 'cninfo.com.cn', '裁判文书网', '交易所公告'],
            'T2': ['caixin.com', 'thepaper.cn', 'ftchinese.com', 'yicai.com', 'cls.cn', 'latepost.com'],
            'T3': ['weibo.com', 'zhihu.com', 'maimai.cn', '36kr.com'],
        },
        'recent_seed': '{name} 最新进展 OR 公告 OR 财报 {month_window_zh}',
        'structural_seed': '{name} site:gov.cn OR site:caixin.com OR site:thepaper.cn OR site:latepost.com {prev_year} OR {year}',
    },
    'ar': {
        'label': '阿拉伯语',
        'unicode_pattern': re.compile(r'[\u0600-\u06ff]'),
        'exonym_pattern': re.compile(r'沙特|阿联酋|卡塔尔|科威特|阿曼|巴林|也门|伊拉克|叙利亚|约旦|黎巴嫩|埃及|利比亚|海湾|胡塞|真主党|哈马斯|中东'),
        'topic_keywords': re.compile(
            r'\b(saudi|arabia|uae|emirates|qatar|bahrain|kuwait|oman|yemen|iraq|syria|'
            r'jordan|lebanon|egypt|libya|arab|arabic|riyadh|dubai|abu\s*dhabi|doha|cairo|'
            r'opec|gcc|houthi|hezbollah|hamas|mbs|red\s*sea|strait\s*of\s*hormuz)\b',
            re.IGNORECASE,
        ),
        'primary_sources': {
            'T1': ['spa.gov.sa', 'wam.ae', 'GCC 官方公报'],
            'T2': ['aljazeera.net', 'alarabiya.net', 'asharqalawsat.com'],
            'T3': ['Twitter/X 阿拉伯语'],
        },
        'recent_seed': '{name} آخر الأخبار OR بيان رسمي {month_window_en}',
        'structural_seed': '{name} site:spa.gov.sa OR site:aljazeera.net OR site:alarabiya.net {year}',
    },
    'fa': {
        'label': '波斯语',
        'unicode_pattern': re.compile(r'[\u0600-\u06ff](?:.*[پچژگی])'),
        'exonym_pattern': re.compile(r'伊朗|德黑兰|哈梅内伊|革命卫队|伊核|佩泽希齐扬'),
        'topic_keywords': re.compile(
            r'\b(iran|iranian|tehran|persian|khamenei|pezeshkian|araghchi|irgc|quds\s*force|'
            r'strait\s*of\s*hormuz|iran.saudi|iran.israel)\b',
            re.IGNORECASE,
        ),
        'primary_sources': {
            'T1': ['irna.ir', 'leader.ir', 'dolat.ir'],
            'T2': ['isna.ir', 'farsnews.ir', 'entekhab.ir', 'Bourse & Bazaar'],
            'T3': ['Telegram 频道', 'Twitter/X 波斯语'],
        },
        'recent_seed': '{name} آخرین اخبار OR بیانیه رسمی {month_window_en}',
        'structural_seed': '{name} site:irna.ir OR site:isna.ir OR site:entekhab.ir {year}',
    },
    'ru': {
        'label': '俄语',
        'unicode_pattern': re.compile(r'[\u0400-\u04ff]'),
        'exonym_pattern': re.compile(r'俄罗斯|俄乌|莫斯科|克里姆林|普京|顿巴斯|克里米亚'),
        'topic_keywords': re.compile(
            r'\b(russia|russian|moscow|kremlin|putin|ukraine|donbas|crimea|'
            r'gazprom|rosneft|sberbank|rosatom|lavrov|belousov)\b',
            re.IGNORECASE,
        ),
        'primary_sources': {
            'T1': ['kremlin.ru', 'government.ru', 'cbr.ru'],
            'T2': ['kommersant.ru', 'rbc.ru', 'meduza.io', 'carnegiepolitika.org'],
            'T3': ['Telegram 频道'],
        },
        'recent_seed': '{name} последние новости OR заявление {month_window_en}',
        'structural_seed': '{name} site:kommersant.ru OR site:rbc.ru OR site:cbr.ru {year}',
    },
    'ja': {
        'label': '日语',
        'unicode_pattern': re.compile(r'[\u3040-\u30ff]'),
        'exonym_pattern': re.compile(r'日本|东京|日元|日银|日美|中日|日韩'),
        'topic_keywords': re.compile(
            r'\b(japan|japanese|tokyo|ishiba|takaichi|ldp|toyota|sony|softbank|nintendo|boj|nikkei)\b',
            re.IGNORECASE,
        ),
        'primary_sources': {
            'T1': ['kantei.go.jp', 'mof.go.jp', 'boj.or.jp', 'EDINET'],
            'T2': ['nikkei.com', 'asahi.com', 'nhk.or.jp', 'toyokeizai.net'],
            'T3': ['Twitter/X 日语'],
        },
        'recent_seed': '{name} 最新ニュース OR 発表 {month_window_en}',
        'structural_seed': '{name} site:nikkei.com OR site:boj.or.jp OR site:toyokeizai.net {year}',
    },
    'ko': {
        'label': '韩语',
        'unicode_pattern': re.compile(r'[\uac00-\ud7af\u1100-\u11ff]'),
        'exonym_pattern': re.compile(r'韩国|朝鲜|首尔|平壤|半岛|韩美|中韩|日韩'),
        'topic_keywords': re.compile(
            r'\b(korea|korean|seoul|pyongyang|dprk|rok|samsung|hyundai|sk\s*hynix|chaebol)\b',
            re.IGNORECASE,
        ),
        'primary_sources': {
            'T1': ['president.go.kr', 'mofa.go.kr', 'bok.or.kr', 'DART'],
            'T2': ['chosun.com', 'hani.co.kr', 'mk.co.kr'],
            'T3': ['Naver 评论'],
        },
        'recent_seed': '{name} 최신 뉴스 OR 발표 {month_window_en}',
        'structural_seed': '{name} site:chosun.com OR site:hani.co.kr OR site:mk.co.kr {year}',
    },
}

_COMMON_ENTITY_ALIASES: list[dict[str, str]] = [
    {'en': 'ByteDance', 'zh': '字节跳动'},
    {'en': 'Tencent', 'zh': '腾讯'},
    {'en': 'Alibaba', 'zh': '阿里巴巴'},
    {'en': 'Huawei', 'zh': '华为'},
    {'en': 'NVIDIA', 'zh': '英伟达'},
    {'en': 'Apple', 'zh': '苹果'},
    {'en': 'Google Alphabet', 'zh': '谷歌 Alphabet'},
    {'en': 'OpenAI', 'zh': 'OpenAI'},
    {'en': 'Tesla', 'zh': '特斯拉'},
    {'en': 'BYD', 'zh': '比亚迪'},
    {'en': 'Xiaomi', 'zh': '小米'},
    {'en': 'Iran', 'zh': '伊朗', 'fa': 'ایران'},
    {'en': 'Saudi Arabia', 'zh': '沙特', 'ar': 'السعودية'},
    {'en': 'Russia', 'zh': '俄罗斯', 'ru': 'Россия'},
    {'en': 'Japan', 'zh': '日本', 'ja': '日本'},
    {'en': 'South Korea', 'zh': '韩国', 'ko': '한국'},
    {'en': 'US-China', 'zh': '中美'},
]

MONTH_NAMES_EN = [
    '', 'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
]
MONTH_NAMES_ZH = [
    '', '1月', '2月', '3月', '4月', '5月', '6月',
    '7月', '8月', '9月', '10月', '11月', '12月',
]


def _has_cjk(text: str) -> bool:
    return bool(re.search(r'[\u4e00-\u9fff]', text or ''))


def detect_languages(
    system_name: str,
    force_langs: set[str] | None = None,
    aliases: dict[str, str] | None = None,
) -> set[str]:
    """
    检测系统涉及的本地语言：同时扫描 system_name 与显式传入的 aliases 键/值。
    例如传入 system_name="MiniMax", aliases={"zh": "稀宇科技"} 时自动激活 'zh'。
    """
    if force_langs is not None:
        return set(force_langs)

    matched: set[str] = set()
    # 1. 显式 aliases 键直接触发对应已注册本地语言
    if isinstance(aliases, dict):
        for lc, val in aliases.items():
            if lc in LANGUAGE_REGISTRY and str(val or '').strip():
                matched.add(lc)

    # 2. 对 system_name 及全部别名文本做脚本/关键词/中文外名扫描
    texts = [system_name or '']
    if isinstance(aliases, dict):
        texts.extend(str(v) for v in aliases.values() if v)
    blob = ' '.join(texts)

    for lang_code, config in LANGUAGE_REGISTRY.items():
        if config['unicode_pattern'].search(blob):
            matched.add(lang_code)
        elif config['topic_keywords'].search(blob):
            matched.add(lang_code)
        elif 'exonym_pattern' in config and config['exonym_pattern'].search(blob):
            matched.add(lang_code)
    return matched


def _resolve_entity_name(
    system_name: str,
    target_lang: str,
    aliases: dict[str, str] | None = None,
) -> tuple[str, bool]:
    if aliases and aliases.get(target_lang):
        return aliases[target_lang].strip(), True
    low = (system_name or '').strip().lower()
    for row in _COMMON_ENTITY_ALIASES:
        if any(v.lower() == low for v in row.values()):
            if target_lang in row:
                return row[target_lang], True
    return system_name, False


def _resolve_date_parts(date_str: str | None = None) -> dict:
    if date_str:
        clean = str(date_str).replace('-', '')
        dt = datetime(int(clean[:4]), int(clean[4:6]), int(clean[6:8]))
    else:
        dt = datetime.now()
    month = dt.month
    prev_month = month - 1 if month > 1 else 12
    prev_month_year = dt.year if month > 1 else dt.year - 1
    early_month = dt.day <= 10
    mn = MONTH_NAMES_EN[month]
    pmn = MONTH_NAMES_EN[prev_month]
    mz = MONTH_NAMES_ZH[month]
    pmz = MONTH_NAMES_ZH[prev_month]

    if early_month:
        if prev_month_year == dt.year:
            month_window_en = f'{pmn} OR {mn} {dt.year}'
            month_window_zh = f'{dt.year}年{pmz} OR {dt.year}年{mz}'
        else:
            month_window_en = f'{pmn} {prev_month_year} OR {mn} {dt.year}'
            month_window_zh = f'{prev_month_year}年{pmz} OR {dt.year}年{mz}'
    else:
        month_window_en = f'{mn} {dt.year}'
        month_window_zh = f'{dt.year}年{mz}'

    return {
        'year': dt.year,
        'prev_year': dt.year - 1,
        'month': month,
        'day': dt.day,
        'early_month': early_month,
        'month_window_en': month_window_en,
        'month_window_zh': month_window_zh,
    }


def generate_queries(
    system_name: str,
    system_type: str,
    date_str: str | None = None,
    force_zh: bool | None = None,
    force_langs: set[str] | None = None,
    aliases: dict[str, str] | None = None,
) -> dict:
    """
    生成轻量研究规划包：时间滚动窗、跨语种实体名、高价值一手源目录与可选种子查询。
    """
    if system_type not in SEED_PERSPECTIVES:
        raise ValueError(f'未知系统类型: {system_type}，可用：{SYSTEM_TYPES}')

    date_parts = _resolve_date_parts(date_str)
    year, prev_year = date_parts['year'], date_parts['prev_year']

    if force_langs is not None:
        detected = set(force_langs)
    elif force_zh is not None:
        detected = detect_languages(system_name, aliases=aliases)
        detected = (detected | {'zh'}) if force_zh else (detected - {'zh'})
    else:
        detected = detect_languages(system_name, aliases=aliases)

    en_name, en_matched = _resolve_entity_name(system_name, 'en', aliases)
    resolved_entities: dict[str, str] = {'en': en_name}
    translation_warnings: list[str] = []
    if _has_cjk(en_name) and not en_matched:
        translation_warnings.append(
            f'英文查询仍使用中文系统名 "{system_name}"——建议通过 --name-en 或 --aliases-json 传入英文实体名'
        )

    for lc in sorted(detected):
        res_lc, matched_lc = _resolve_entity_name(system_name, lc, aliases)
        resolved_entities[lc] = res_lc
        if lc == 'zh' and not _has_cjk(res_lc) and not matched_lc:
            translation_warnings.append(
                f'中文查询仍使用非中文名 "{system_name}"——建议通过 --name-zh 传入中文实体名'
            )
        elif lc != 'zh' and _has_cjk(res_lc) and not matched_lc:
            translation_warnings.append(
                f'{lc} 查询仍使用中文名 "{system_name}"——建议通过 --aliases-json 传入本地语言实体名'
            )

    perspectives: list[dict] = [
        {
            'perspective': 'recent_breaking',
            'perspective_label': '近期突发与最新动态（英文）',
            'tier': 1,
            'tier_label': TIER_LABELS[1],
            'priority': 0,
            'query': f'{en_name} latest news OR filing OR announcement {date_parts["month_window_en"]}',
            'lang': 'en',
        },
    ]

    for key, label, tier, priority, tmpl in SEED_PERSPECTIVES[system_type]:
        perspectives.append({
            'perspective': key,
            'perspective_label': label,
            'tier': tier,
            'tier_label': TIER_LABELS[tier],
            'priority': priority,
            'query': tmpl.format(name=en_name, year=year, prev_year=prev_year),
            'lang': 'en',
        })

    primary_source_directory: dict[str, dict] = {}
    for lc in sorted(detected):
        cfg = LANGUAGE_REGISTRY.get(lc)
        if not cfg:
            continue
        lname = resolved_entities[lc]
        primary_source_directory[lc] = cfg['primary_sources']
        perspectives.append({
            'perspective': f'{lc}_recent',
            'perspective_label': f'近期动态（{cfg["label"]}）',
            'tier': 1,
            'tier_label': TIER_LABELS[1],
            'priority': 0,
            'query': cfg['recent_seed'].format(
                name=lname,
                year=year,
                month_window_en=date_parts['month_window_en'],
                month_window_zh=date_parts['month_window_zh'],
            ),
            'lang': lc,
        })
        perspectives.append({
            'perspective': f'{lc}_primary',
            'perspective_label': f'本地一手与深度媒体（{cfg["label"]}）',
            'tier': 2,
            'tier_label': TIER_LABELS[2],
            'priority': 1,
            'query': cfg['structural_seed'].format(name=lname, year=year, prev_year=prev_year),
            'lang': lc,
        })

    perspectives.sort(key=lambda x: x['priority'])
    lang_counts: dict[str, int] = {}
    for p in perspectives:
        lc = p.get('lang', 'en')
        if lc != 'en':
            lang_counts[lc] = lang_counts.get(lc, 0) + 1

    return {
        'system_name':           system_name,
        'system_type':           system_type,
        'analysis_date':         date_str or datetime.now().strftime('%Y%m%d'),
        'year_filter':           f'{prev_year} OR {year}',
        'month_filter':          date_parts['month_window_en'],
        'early_month_rolling':   date_parts['early_month'],
        'resolved_entities':     resolved_entities,
        'detected_languages':    sorted(detected),
        'chinese_enabled':       'zh' in detected,
        'local_language_counts': lang_counts,
        'primary_sources':       primary_source_directory,
        'translation_warnings':  translation_warnings,
        'total_queries':         len(perspectives),
        'perspectives':          perspectives,
        'note': '种子查询仅作起点；调查员应根据核心研究问题与顺藤摸瓜线索动态构造检索式',
    }


def format_query_plan(query_result: dict) -> str:
    """将轻量研究规划格式化为可读清单。"""
    detected = query_result.get('detected_languages', [])
    lang_flag = (
        '🌐 多语言: ' + '/'.join(LANGUAGE_REGISTRY.get(l, {}).get('label', l) for l in detected)
        if detected else '🔤 英文模式'
    )
    lines = [
        f'## 研究起点规划：{query_result["system_name"]}',
        f'系统类型：{query_result["system_type"]} ｜ 种子查询：{query_result["total_queries"]} ｜ {lang_flag}',
        f'时间窗：{query_result["month_filter"]}（滚动30天={"是" if query_result.get("early_month_rolling") else "否"}）',
        '',
    ]
    for warn in query_result.get('translation_warnings') or []:
        lines.append(f'⚠️ {warn}')
    if query_result.get('translation_warnings'):
        lines.append('')

    for p in query_result.get('perspectives', []):
        lines.append(f'- [P{p["priority"]} | {p["lang"]} | T{p["tier"]}] {p["perspective_label"]}: `{p["query"]}`')

    if query_result.get('primary_sources'):
        lines.append('\n### 本地高价值一手源目录')
        for lc, tiers in query_result['primary_sources'].items():
            label = LANGUAGE_REGISTRY.get(lc, {}).get('label', lc)
            lines.append(f'- **{label} ({lc})**: T1={", ".join(tiers.get("T1", []))} ｜ T2={", ".join(tiers.get("T2", []))}')
    return '\n'.join(lines)
