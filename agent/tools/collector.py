"""
Tool: 薄传感器采集器与链接探活器（stdlib + 按需调用本机 PDF/CLI 工具）

职责：
  1. detect_capabilities() — 探测本机 defuddle / agent-reach / xreach / gh / yt-dlp / pdftotext / pypdf
  2. normalize_url() / deduplicate_sources() / select_verification_sample() — URL 规范去重与抽样
  3. fetch_page() — 经 SSRF 护栏提取公开网页或在线 PDF 正文，支持 offset/max_chars 分段读取
  4. extract_pdf() — 本地 PDF 逐页文本提取（带 [Page N] 页码锚点，支持 start_page/end_page）
  5. verify_sources() — 对高权重/定量信源执行真实联网探活与标题/非年份数字粗筛（明确标注非语义事实核实）
"""

from __future__ import annotations

import io
import ipaddress
import json
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

_TRACKING_PREFIXES = ('utm_', 'fbclid', 'gclid', 'ref', 'ref_src', 'spm', 'si', 'igshid')
_DEFAULT_UA = (
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)
_NUMBER_TOKEN_RE = re.compile(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|\d+(?:\.\d+)?%?')
_WORD_RE = re.compile(r'[A-Za-z0-9\u4e00-\u9fff]{2,}')
_HAS_NUMBER = re.compile(r'\d')
_YEAR_RE = re.compile(r'^(?:19|20)\d{2}$')
_MAX_BODY_BYTES = 2 * 1024 * 1024       # 2 MiB HTML cap
_MAX_PDF_BYTES = 10 * 1024 * 1024       # 10 MiB PDF cap


def _has_pypdf() -> bool:
    try:
        import pypdf  # noqa: F401
        return True
    except ImportError:
        return False


def detect_capabilities() -> dict[str, dict]:
    """探测本机可用采集 CLI 与 PDF 解析能力，不猜测、不隐式假装可用。"""
    tools = ('defuddle', 'agent-reach', 'xreach', 'gh', 'yt-dlp', 'curl', 'pdftotext')
    caps: dict[str, dict] = {}
    for name in tools:
        path = shutil.which(name)
        caps[name] = {'available': path is not None, 'path': path}
    caps['pypdf'] = {'available': _has_pypdf(), 'path': 'python:pypdf' if _has_pypdf() else None}
    return caps


def normalize_url(url: str | None) -> str:
    """
    规范化 URL 供去重：统一 scheme/host 小写、去 www.、去追踪参数、去末尾斜杠与锚点。
    """
    if not isinstance(url, str) or not url.strip():
        return ''
    raw = url.strip()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw.lower()
    if not parts.netloc:
        return raw.lower()
    host = parts.netloc.lower()
    if host.startswith('www.'):
        host = host[4:]
    kept_query = '&'.join(
        q for q in (parts.query or '').split('&')
        if q and not any(q.lower().startswith(p) for p in _TRACKING_PREFIXES)
    )
    path = (parts.path or '').rstrip('/')
    scheme = (parts.scheme or 'https').lower()
    return urlunsplit((scheme, host, path, kept_query, ''))


def _tier_rank(tier) -> int:
    if isinstance(tier, int) and tier in (1, 2, 3):
        return tier
    m = re.search(r'[123]', str(tier or ''))
    return int(m.group()) if m else 9


def deduplicate_sources(sources: list[dict]) -> list[dict]:
    """
    按规范化 URL（无 URL 时按标题）合并重复信源；冲突时保留更高权重层级与更完整摘录。
    """
    by_key: dict[str, dict] = {}
    order: list[str] = []
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        norm = normalize_url(s.get('url'))
        key = norm or (s.get('title') or '').strip().lower()
        if not key:
            continue
        if key not in by_key:
            item = dict(s)
            if norm:
                item['canonical_url'] = norm
            by_key[key] = item
            order.append(key)
        else:
            prev = by_key[key]
            better_tier = min(_tier_rank(prev.get('tier')), _tier_rank(s.get('tier')))
            prev_excerpt = prev.get('excerpt') or ''
            new_excerpt = s.get('excerpt') or ''
            merged = dict(prev)
            merged['tier'] = better_tier if better_tier in (1, 2, 3) else prev.get('tier')
            if len(new_excerpt) > len(prev_excerpt):
                merged['excerpt'] = new_excerpt
            if not merged.get('date') and s.get('date'):
                merged['date'] = s['date']
            by_key[key] = merged
    return [by_key[k] for k in order]


def select_verification_sample(sources: list[dict], n: int = 3) -> list[dict]:
    """
    从信源池中挑出最该联网探活的 n 条信源。

    优先级：信源层级越高越优先（T1>T2>T3）；承载定量声明（标题/摘录含数字）的信源额外加权。
    去重（按规范化 URL），仅取带 url 的。返回 [{title, url, tier, reason}]。
    """
    seen: set[str] = set()
    scored: list[tuple[int, dict]] = []
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        url = (s.get('url') or '').strip()
        norm = normalize_url(url)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        tier = _tier_rank(s.get('tier'))
        tier_score = {1: 3, 2: 2, 3: 1}.get(tier, 0)
        has_num = bool(_HAS_NUMBER.search((s.get('title') or '') + ' ' + (s.get('excerpt') or '')))
        score = tier_score + (2 if has_num else 0)
        reason = []
        if tier in (1, 2):
            reason.append(f'T{tier} 高权重信源')
        if has_num:
            reason.append('含定量声明，需追一手核验')
        scored.append((score, {
            'title': s.get('title', ''),
            'url': url,
            'tier': tier,
            'reason': '；'.join(reason) or '一般抽查',
        }))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:max(0, n)]]


def _is_blocked_ip(ip_str: str) -> bool:
    """拦截内网/回环/链路本地地址；放行本机 fake-IP 代理常用基准段（198.18.0.0/15 与 2001:2::/48）。"""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network('198.18.0.0/15'):
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip in ipaddress.ip_network('2001:2::/48'):
        return False
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def check_url_safety(url: str) -> tuple[bool, str]:
    """SSRF 边界校验：仅允许公开 http/https 目标。"""
    if not isinstance(url, str) or not url.strip():
        return False, 'empty URL'
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ('http', 'https'):
        return False, f'disallowed scheme: {parts.scheme!r}'
    host = (parts.hostname or '').lower()
    if not host or host in ('localhost', 'localhost.localdomain') or host.endswith('.local'):
        return False, f'disallowed host: {host!r}'
    try:
        ipaddress.ip_address(host)
        if _is_blocked_ip(host):
            return False, f'blocked IP: {host}'
        return True, ''
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == 'https' else 80))
    except socket.gaierror as exc:
        return False, f'DNS resolution failed: {exc}'
    for info in infos:
        addr = info[4][0]
        if _is_blocked_ip(addr):
            return False, f'resolved to blocked IP: {addr}'
    return True, ''


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok, reason = check_url_safety(newurl)
        if not ok:
            raise urllib.error.URLError(f'blocked redirect target ({reason})')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _SimpleHTMLText(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ('script', 'style', 'noscript', 'svg'):
            self._skip += 1
        elif t == 'title':
            self._in_title = True

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ('script', 'style', 'noscript', 'svg') and self._skip > 0:
            self._skip -= 1
        elif t == 'title':
            self._in_title = False

    def handle_data(self, data):
        if self._skip > 0:
            return
        cleaned = ' '.join(data.split())
        if not cleaned:
            return
        if self._in_title:
            self.title_parts.append(cleaned)
        else:
            self.text_parts.append(cleaned)


def _extract_pdf_bytes(
    raw: bytes,
    start_page: int = 1,
    end_page: int | None = None,
    timeout: int = 15,
) -> dict | None:
    """从 PDF 二进制流中提取带 [Page N] 页码锚点的正文（优先 pypdf，降级 pdftotext）。"""
    if not raw or not raw.lstrip().startswith(b'%PDF-'):
        return None
    start_idx = max(1, int(start_page or 1))
    # 1. 优先使用 pypdf（可精确按页码切片并读取标题）
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        total_pages = len(reader.pages)
        last_idx = min(total_pages, int(end_page)) if end_page else total_pages
        title = ''
        if reader.metadata and getattr(reader.metadata, 'title', None):
            title = str(reader.metadata.title).strip()
        chunks: list[str] = []
        for pno in range(start_idx, last_idx + 1):
            page_txt = (reader.pages[pno - 1].extract_text() or '').strip()
            if page_txt:
                chunks.append(f'[Page {pno}]\n{page_txt}')
        return {
            'title': title,
            'text': '\n\n'.join(chunks),
            'page_count': total_pages,
            'pages_extracted': [start_idx, last_idx] if last_idx >= start_idx else [],
            'method': 'pypdf',
        }
    except Exception:
        pass

    # 2. 降级使用系统 pdftotext（poppler）
    if shutil.which('pdftotext'):
        cmd = ['pdftotext']
        if start_idx > 1:
            cmd.extend(['-f', str(start_idx)])
        if end_page:
            cmd.extend(['-l', str(int(end_page))])
        cmd.extend(['-', '-'])
        try:
            proc = subprocess.run(
                cmd, input=raw, capture_output=True, timeout=timeout, check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                decoded = proc.stdout.decode('utf-8', errors='replace')
                pages = decoded.split('\f')
                chunks = []
                for offset_i, pg in enumerate(pages):
                    txt = pg.strip()
                    if txt:
                        chunks.append(f'[Page {start_idx + offset_i}]\n{txt}')
                return {
                    'title': '',
                    'text': '\n\n'.join(chunks),
                    'page_count': len([p for p in pages if p.strip()]) or len(pages),
                    'pages_extracted': [start_idx, start_idx + max(0, len(chunks) - 1)],
                    'method': 'pdftotext',
                }
        except (subprocess.TimeoutExpired, OSError):
            pass
    return None


def extract_pdf(
    path: str | Path,
    start_page: int = 1,
    end_page: int | None = None,
    max_chars: int = 8000,
    offset: int = 0,
) -> dict:
    """读取本地 PDF 文件并提取带页码锚点的文本，支持页码与字符双维度分段定位。"""
    p = Path(path).expanduser()
    if not p.exists() or not p.is_file():
        return {
            'path': str(p), 'status': 'error', 'method': 'pdf',
            'title': '', 'text': '', 'char_count': 0, 'total_chars': 0,
            'offset': max(0, offset), 'has_more': False, 'page_count': 0,
            'error': f'file not found: {p}',
        }
    raw = p.read_bytes()
    if len(raw) > _MAX_PDF_BYTES:
        return {
            'path': str(p), 'status': 'error', 'method': 'pdf',
            'title': '', 'text': '', 'char_count': 0, 'total_chars': 0,
            'offset': max(0, offset), 'has_more': False, 'page_count': 0,
            'error': f'PDF exceeds {_MAX_PDF_BYTES} bytes limit',
        }
    parsed = _extract_pdf_bytes(raw, start_page=start_page, end_page=end_page)
    if parsed is None:
        return {
            'path': str(p), 'status': 'unverifiable', 'method': 'pdf',
            'title': '', 'text': '', 'char_count': 0, 'total_chars': 0,
            'offset': max(0, offset), 'has_more': False, 'page_count': 0,
            'error': 'not a valid PDF or no PDF parser (pypdf/pdftotext) available',
        }
    full_text = parsed['text']
    off = max(0, int(offset or 0))
    limit = max(1, int(max_chars or 8000))
    sliced = full_text[off:off + limit]
    return {
        'path': str(p),
        'status': 'ok' if full_text else 'unverifiable',
        'method': parsed['method'],
        'title': parsed['title'] or p.stem,
        'text': sliced,
        'char_count': len(sliced),
        'total_chars': len(full_text),
        'offset': off,
        'has_more': (off + len(sliced)) < len(full_text),
        'page_count': parsed['page_count'],
        'pages_extracted': parsed['pages_extracted'],
        'error': '' if full_text else 'no extractable text (possibly scanned PDF)',
    }


def _parse_html_via_defuddle(html_text: str, timeout: int) -> dict | None:
    """将已过 SSRF 重定向校验的 HTML 通过 stdin 喂给 defuddle，杜绝外部进程绕过 3xx 校验。"""
    if not shutil.which('defuddle') or not html_text:
        return None
    try:
        proc = subprocess.run(
            ['defuddle', 'parse', '-', '--json', '--md'],
            input=html_text, capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    content = (data.get('content') or data.get('markdown') or '').strip()
    title = (data.get('title') or '').strip()
    if not content and not title:
        return None
    return {'title': title, 'text': content, 'method': 'defuddle'}


def _fetch_via_urllib(url: str, timeout: int) -> dict:
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(url, headers={'User-Agent': _DEFAULT_UA})
    try:
        with opener.open(req, timeout=timeout) as resp:
            http_status = getattr(resp, 'status', 200)
            final_url = resp.geturl()
            ctype = (resp.headers.get('Content-Type') or '').lower()
            cap = _MAX_PDF_BYTES if ('pdf' in ctype or final_url.lower().endswith('.pdf')) else _MAX_BODY_BYTES
            raw = resp.read(cap)
    except urllib.error.HTTPError as exc:
        status = 'dead' if exc.code in (404, 410) else 'paywall_or_blocked'
        return {
            'status': status, 'http_status': exc.code, 'final_url': url,
            'method': 'urllib', 'title': '', 'text': '', 'raw_html': '', 'error': f'HTTP {exc.code}',
        }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {
            'status': 'unverifiable', 'http_status': None, 'final_url': url,
            'method': 'urllib', 'title': '', 'text': '', 'raw_html': '', 'error': str(exc),
        }

    is_pdf = ('pdf' in ctype) or raw.lstrip().startswith(b'%PDF-')
    if is_pdf:
        parsed = _extract_pdf_bytes(raw, timeout=timeout)
        if parsed and parsed.get('text'):
            return {
                'status': 'ok', 'http_status': http_status, 'final_url': final_url,
                'method': parsed['method'], 'title': parsed.get('title', ''),
                'text': parsed['text'], 'raw_html': '', 'page_count': parsed.get('page_count', 0),
                'error': '',
            }
        return {
            'status': 'unverifiable', 'http_status': http_status, 'final_url': final_url,
            'method': 'urllib', 'title': '', 'text': '', 'raw_html': '',
            'error': f'unextractable PDF ({ctype})',
        }

    if 'octet-stream' in ctype:
        return {
            'status': 'unverifiable', 'http_status': http_status, 'final_url': final_url,
            'method': 'urllib', 'title': '', 'text': '', 'raw_html': '', 'error': f'binary content ({ctype})',
        }

    decoded = raw.decode('utf-8', errors='replace')
    parser = _SimpleHTMLText()
    parser.feed(decoded)
    title = ' '.join(parser.title_parts).strip()
    text = '\n'.join(parser.text_parts).strip()
    return {
        'status': 'ok' if (title or text) else 'unverifiable',
        'http_status': http_status, 'final_url': final_url,
        'method': 'urllib', 'title': title, 'text': text, 'raw_html': decoded, 'error': '',
    }


def fetch_page(
    url: str,
    timeout: int = 15,
    max_chars: int = 4000,
    offset: int = 0,
) -> dict:
    """
    安全抓取单个公开 URL 的干净正文（支持 HTML 与在线 PDF）：
    先经 SSRF + 3xx 重定向校验拉取原文，HTML 优先走 defuddle（stdin 模式）提纯 Markdown，
    在线 PDF 走 pypdf/pdftotext 按页提取。支持 offset/max_chars 分段定位原文。
    """
    canonical = normalize_url(url)
    off = max(0, int(offset or 0))
    limit = max(1, int(max_chars or 4000))
    ok, reason = check_url_safety(url)
    if not ok:
        return {
            'url': url, 'canonical_url': canonical, 'final_url': url,
            'status': 'dead' if 'DNS' in reason else 'unverifiable',
            'http_status': None, 'method': 'blocked', 'title': '', 'text': '',
            'char_count': 0, 'total_chars': 0, 'offset': off, 'has_more': False,
            'error': reason,
        }

    ur = _fetch_via_urllib(url, timeout=timeout)
    if ur['status'] == 'ok' and ur.get('raw_html'):
        defuddle_res = _parse_html_via_defuddle(ur['raw_html'], timeout=timeout)
        if defuddle_res is not None:
            full_text = defuddle_res['text']
            sliced = full_text[off:off + limit]
            return {
                'url': url, 'canonical_url': canonical,
                'final_url': ur.get('final_url', url),
                'status': 'ok', 'http_status': ur.get('http_status'),
                'method': 'defuddle', 'title': defuddle_res['title'] or ur.get('title', ''),
                'text': sliced, 'char_count': len(sliced), 'total_chars': len(full_text),
                'offset': off, 'has_more': (off + len(sliced)) < len(full_text),
                'error': '',
            }

    full_text = ur.get('text') or ''
    sliced = full_text[off:off + limit]
    out = {
        'url': url, 'canonical_url': canonical,
        'final_url': ur.get('final_url', url),
        'status': ur['status'], 'http_status': ur.get('http_status'),
        'method': ur['method'], 'title': ur.get('title', ''),
        'text': sliced, 'char_count': len(sliced), 'total_chars': len(full_text),
        'offset': off, 'has_more': (off + len(sliced)) < len(full_text),
        'error': ur.get('error', ''),
    }
    if ur.get('page_count'):
        out['page_count'] = ur['page_count']
    return out


def _tokens(text: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(text or '')}


def _numbers(text: str) -> set[str]:
    return {n.replace(',', '') for n in _NUMBER_TOKEN_RE.findall(text or '') if len(n) >= 2}


def _non_year_numbers(nums: set[str]) -> set[str]:
    """剥离 1900-2099 的纯四位年份，防止仅命中年份导致真实定量指标（如 80% vs 12%）被假放行。"""
    return {n for n in nums if not _YEAR_RE.match(n)}


def verify_sources(
    sources: list[dict],
    sample_n: int = 4,
    timeout: int = 12,
    fetcher=None,
) -> list[dict]:
    """
    对高权重/定量信源抽样执行真实联网探活与标题/数字粗筛。
    ⚠️ 本工具只验证链接可达性与标题/数字出现（liveness_only=True），不替代语义事实核实。
    fetcher 可注入（用于离线单测与变异检查）。
    """
    fetch_fn = fetcher or (lambda u: fetch_page(u, timeout=timeout))
    deduped = deduplicate_sources(sources)
    sample = select_verification_sample(deduped, n=sample_n)
    excerpt_by_url = {normalize_url(s.get('url')): (s.get('excerpt') or '') for s in deduped}

    results: list[dict] = []
    for item in sample:
        url = item['url']
        claimed_title = item.get('title') or ''
        claimed_excerpt = excerpt_by_url.get(normalize_url(url), '')
        fetched = fetch_fn(url)
        st = fetched.get('status', 'unverifiable')

        if st == 'dead':
            results.append({
                'url': url, 'final_url': fetched.get('final_url', url),
                'status': 'dead', 'http_status': fetched.get('http_status'),
                'method': fetched.get('method', ''), 'liveness_only': True,
                'note': f'不可达：{fetched.get("error") or "HTTP error"}',
            })
            continue
        if st != 'ok':
            results.append({
                'url': url, 'final_url': fetched.get('final_url', url),
                'status': 'unverifiable', 'http_status': fetched.get('http_status'),
                'method': fetched.get('method', ''), 'liveness_only': True,
                'note': f'受限/无法解析：{fetched.get("error") or st}',
            })
            continue

        page_blob = f"{fetched.get('title', '')}\n{fetched.get('text', '')}"
        page_tokens = _tokens(page_blob)
        title_tokens = _tokens(claimed_title)
        title_overlap = (
            len(title_tokens & page_tokens) / len(title_tokens)
            if title_tokens else 1.0
        )
        claimed_nums = _numbers(claimed_title + ' ' + claimed_excerpt)
        page_nums = _numbers(page_blob)
        missing_nums = sorted(claimed_nums - page_nums) if claimed_nums else []

        # 若存在非年份的定量数字，必须至少命中其一，不能仅靠年份（如 2025）蒙混过关
        quant_nums = _non_year_numbers(claimed_nums)
        missing_quant = sorted(quant_nums - page_nums) if quant_nums else []

        if title_overlap < 0.25 and claimed_title:
            verdict = 'mismatch'
            note = f'页面标题/正文与声明标题重合度过低 ({title_overlap:.0%})，实测标题：{fetched.get("title", "")[:60]}'
        elif quant_nums and len(missing_quant) == len(quant_nums):
            verdict = 'mismatch'
            note = f'声明定量数字 {sorted(quant_nums)[:4]} 未在页面正文中出现'
        elif claimed_nums and len(missing_nums) == len(claimed_nums):
            verdict = 'mismatch'
            note = f'声明数字 {sorted(claimed_nums)[:4]} 未在页面正文中出现'
        else:
            verdict = 'confirmed'
            note = f'链接可达 ({fetched.get("method")})，标题重合 {title_overlap:.0%}（仅探活与粗筛，非语义事实核实）'
            if missing_nums:
                note += f'（部分数字未在当前窗口命中：{missing_nums[:3]}）'

        results.append({
            'url': url, 'final_url': fetched.get('final_url', url),
            'status': verdict, 'http_status': fetched.get('http_status'),
            'method': fetched.get('method', ''), 'liveness_only': True,
            'note': note,
        })
    return results
