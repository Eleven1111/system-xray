"""
Tool: 多源内容采集与真实联网信源核验器（stdlib + 按需调用本机 CLI）

职责：
  1. detect_capabilities() — 探测本机 defuddle / xreach / agent-reach / gh / yt-dlp
  2. normalize_url() / deduplicate_sources() — 剥离追踪参数与 www 前缀并按规范 URL 去重
  3. fetch_page() — 经 SSRF 护栏提取网页干净正文（优先 defuddle / 专有 CLI，降级 stdlib urllib）
  4. verify_sources() — 对高权重/定量信源执行真实联网探活与标题/数字核对，
     输出可直接写入 brief.source_verification 的结构化核验记录（取代口头自报）
"""

from __future__ import annotations

import ipaddress
import json
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit

_TRACKING_PREFIXES = ('utm_', 'fbclid', 'gclid', 'ref', 'ref_src', 'spm', 'si', 'igshid')
_DEFAULT_UA = (
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)
_NUMBER_TOKEN_RE = re.compile(r'\d+(?:[.,]\d+)?%?')
_WORD_RE = re.compile(r'[A-Za-z0-9\u4e00-\u9fff]{2,}')
_MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap


def detect_capabilities() -> dict[str, dict]:
    """探测本机可用采集 CLI，不猜测、不隐式假装可用。"""
    tools = ('defuddle', 'agent-reach', 'xreach', 'gh', 'yt-dlp', 'curl')
    caps: dict[str, dict] = {}
    for name in tools:
        path = shutil.which(name)
        caps[name] = {'available': path is not None, 'path': path}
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
            raw = resp.read(_MAX_BODY_BYTES)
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

    if 'pdf' in ctype or 'octet-stream' in ctype:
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


def fetch_page(url: str, timeout: int = 15, max_chars: int = 4000) -> dict:
    """
    安全抓取单个公开 URL 的干净正文：先经 SSRF + 3xx 重定向校验拉取 HTML，
    再用 defuddle（stdin 模式）提纯 Markdown，失败则回退到内置 HTML 文本提取器。
    """
    canonical = normalize_url(url)
    ok, reason = check_url_safety(url)
    if not ok:
        return {
            'url': url, 'canonical_url': canonical, 'final_url': url,
            'status': 'dead' if 'DNS' in reason else 'unverifiable',
            'http_status': None, 'method': 'blocked', 'title': '', 'text': '',
            'char_count': 0, 'error': reason,
        }

    ur = _fetch_via_urllib(url, timeout=timeout)
    if ur['status'] == 'ok' and ur.get('raw_html'):
        defuddle_res = _parse_html_via_defuddle(ur['raw_html'], timeout=timeout)
        if defuddle_res is not None:
            text = defuddle_res['text'][:max_chars]
            return {
                'url': url, 'canonical_url': canonical,
                'final_url': ur.get('final_url', url),
                'status': 'ok', 'http_status': ur.get('http_status'),
                'method': 'defuddle', 'title': defuddle_res['title'] or ur.get('title', ''),
                'text': text, 'char_count': len(text), 'error': '',
            }

    text = (ur.get('text') or '')[:max_chars]
    return {
        'url': url, 'canonical_url': canonical,
        'final_url': ur.get('final_url', url),
        'status': ur['status'], 'http_status': ur.get('http_status'),
        'method': ur['method'], 'title': ur.get('title', ''),
        'text': text, 'char_count': len(text), 'error': ur.get('error', ''),
    }


def _tokens(text: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(text or '')}


def _numbers(text: str) -> set[str]:
    return {n.replace(',', '') for n in _NUMBER_TOKEN_RE.findall(text or '') if len(n) >= 2}


def verify_sources(
    sources: list[dict],
    sample_n: int = 4,
    timeout: int = 12,
    fetcher=None,
) -> list[dict]:
    """
    对高权重/定量信源抽样执行真实联网核验，返回可直接写入 brief.source_verification 的列表。
    fetcher 可注入（用于离线单测与变异检查）。
    """
    from agent.store.db import select_verification_sample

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
                'method': fetched.get('method', ''),
                'note': f'不可达：{fetched.get("error") or "HTTP error"}',
            })
            continue
        if st != 'ok':
            results.append({
                'url': url, 'final_url': fetched.get('final_url', url),
                'status': 'unverifiable', 'http_status': fetched.get('http_status'),
                'method': fetched.get('method', ''),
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

        if title_overlap < 0.25 and claimed_title:
            verdict = 'mismatch'
            note = f'页面标题/正文与声明标题重合度过低 ({title_overlap:.0%})，实测标题：{fetched.get("title", "")[:60]}'
        elif claimed_nums and len(missing_nums) == len(claimed_nums):
            verdict = 'mismatch'
            note = f'声明数字 {sorted(claimed_nums)[:4]} 未在页面正文中出现'
        else:
            verdict = 'confirmed'
            note = f'已核验可达 ({fetched.get("method")})，标题重合 {title_overlap:.0%}'
            if missing_nums:
                note += f'（部分数字未在前4000字命中：{missing_nums[:3]}）'

        results.append({
            'url': url, 'final_url': fetched.get('final_url', url),
            'status': verdict, 'http_status': fetched.get('http_status'),
            'method': fetched.get('method', ''), 'note': note,
        })
    return results
