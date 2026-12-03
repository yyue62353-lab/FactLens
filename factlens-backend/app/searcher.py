"""搜索源：默认 DuckDuckGo 即时答案接口；可通过环境变量 SEARCH_API / SEARCH_RESULT_BASE
切换为其它 JSON 搜索接口（如百科检索）。免费、无需 key。
负责把一条"待核查断言"变成一组来源（标题 + 链接 + 摘要）。
（PythonAnywhere 服务器上常规搜索引擎均被反爬或不可达，实测仅部分 JSON 接口可用，
因此做成可配置，由服务器 .env 指定可用源。）
"""

import os
import re
import urllib.parse

import requests

from .config import config

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

_API = os.environ.get("SEARCH_API", "https://api.duckduckgo.com/")
_RESULT_BASE = os.environ.get("SEARCH_RESULT_BASE", "")


class Source:
    """一条检索到的来源。"""

    def __init__(self, title: str, url: str, snippet: str, domain: str = ""):
        self.title = title
        self.url = url
        self.snippet = snippet
        self.domain = domain or _domain_of(url)

    def to_dict(self):
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "domain": self.domain,
        }


def _domain_of(url: str) -> str:
    m = re.search(r"https?://([^/]+)", url or "")
    if not m:
        return ""
    return m.group(1).replace("www.", "")


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text or "")
    return re.sub(r"\s+", " ", text).strip()


def _search_list_api(query: str, num: int) -> list:
    """检索式 JSON 接口（如百科 search 接口）：返回 {title, snippet, url} 列表。"""
    params = {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "format": "json",
        "srlimit": str(num),
        "utf8": "1",
    }
    try:
        resp = requests.get(_API, params=params, headers=HEADERS, timeout=15)
    except Exception:
        return []
    if resp.status_code != 200:
        return []
    try:
        data = resp.json()
    except Exception:
        return []
    items = data.get("query", {}).get("search", []) or []
    results: list[Source] = []
    for it in items[:num]:
        title = (it.get("title") or "").strip()
        if not title:
            continue
        snippet = _clean(it.get("snippet", ""))
        url = _RESULT_BASE + urllib.parse.quote(title.replace(" ", "_"))
        results.append(Source(title, url, snippet))
    return results


def _search_instant_api(query: str, num: int) -> list:
    """即时答案 JSON 接口（DuckDuckGo）：返回摘要与相关话题，命中面窄。"""
    params = {"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"}
    try:
        resp = requests.get(_API, params=params, headers=HEADERS, timeout=15)
    except Exception:
        return []
    if resp.status_code != 200:
        return []
    try:
        data = resp.json()
    except Exception:
        return []
    results: list[Source] = []
    abstract = (data.get("AbstractText") or "").strip()
    if data.get("AbstractURL") and abstract:
        results.append(Source(data.get("Heading") or query, data["AbstractURL"], abstract))
    for topic in data.get("RelatedTopics", []) or []:
        if not isinstance(topic, dict) or not topic.get("Text"):
            continue
        u = topic.get("FirstURL") or ""
        t = topic.get("Text") or ""
        results.append(Source(t[:60], u, t))
        if len(results) >= num:
            break
    return results


_SPLIT_HINTS = (
    "与", "和", "及", "对", "向", "导致", "引起", "相冲", "相克", "影响",
    "治疗", "治愈", "缓解", "的", "给", "被", "能", "会", "是",
)


def _sub_queries(query: str) -> list:
    """把查询先按连接词切成较短关键词（如"西柚与85种药物相冲"->"西柚"），
    提升检索相关性；切不出多个候选时退回原句。"""
    q = (query or "").strip()
    if len(q) <= 4:
        return [q]
    parts = re.split("|".join(re.escape(h) for h in _SPLIT_HINTS), q)
    cands = [p.strip() for p in parts
             if 2 <= len(p.strip()) <= 8 and not p.strip().isdigit()]
    cands = list(dict.fromkeys(cands))  # 去重保序
    if len(cands) <= 1:
        return [q]
    return cands[:3] + [q]


def search(query: str, num: int = None) -> list:
    """搜索 query，返回最多 num 条 Source（自动选择已配置的接口类型）。
    查询会先用切出的关键词检索，再以原句兜底，合并去重后返回。"""
    num = num or config.SEARCH_RESULTS_PER_CLAIM
    merged: list[Source] = []
    seen = set()
    for sub in _sub_queries(query):
        if _RESULT_BASE:
            rs = _search_list_api(sub, num)
        else:
            rs = _search_instant_api(sub, num)
        for s in rs:
            if s.url and s.url not in seen:
                seen.add(s.url)
                merged.append(s)
        if len(merged) >= num:
            break
    return merged[:num]


def search_assertion(assertion: str) -> dict:
    """对一条断言检索，返回 {query, sources}。"""
    results = search(assertion)
    return {
        "query": assertion,
        "sources": [r.to_dict() for r in results],
    }
