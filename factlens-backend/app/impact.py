"""现实影响与相关事件模块。

把大模型给出的 impact_analysis 做严格清洗后再返回前端，原则：
1. 历史事件必须能对上本次真实检索到的来源，对不上就丢弃（防编造）；
2. 潜在影响属于推测，允许不带来源，但统一标注 kind=推测；
3. 没有任何可用内容时返回空数组 + notice，绝不影响原有核查字段。
"""

import re

MAX_EVENTS = 3
MAX_IMPACTS = 3
_MAX_TEXT = 200

EMPTY_NOTICE = (
    "本次核查未检索到与该说法直接相关的历史事件或权威影响分析，"
    "因此暂不展示现实影响内容。"
)

_URL_RE = re.compile(r"https?://[^\s\"'<>）)]+")


def _norm(url: str) -> str:
    """链接归一化，用于把模型给的链接对齐到真实检索来源。"""
    url = (url or "").strip().rstrip("/")
    url = re.sub(r"^https?://", "", url, flags=re.I)
    url = re.sub(r"^www\.", "", url, flags=re.I)
    return url.split("#")[0].split("?")[0].lower()


def _cut(value, limit: int = _MAX_TEXT) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _source_map(sources) -> dict:
    mapping = {}
    for src in sources or []:
        key = _norm(src.get("url"))
        if key:
            mapping.setdefault(key, src)
    return mapping


def _allowed_url(url, source_map: dict):
    """把链接对齐到本次检索到的来源；对不上返回 None。"""
    key = _norm(url)
    if not key:
        return None
    if key in source_map:
        return source_map[key]
    for k, src in source_map.items():
        if key.startswith(k) or k.startswith(key):
            return src
    return None


def _clean_event(item, source_map: dict):
    if not isinstance(item, dict):
        return None
    name = _cut(item.get("name") or item.get("title"), 60)
    if not name:
        return None
    src = _allowed_url(item.get("source_url") or item.get("url"), source_map)
    if not src:
        # 没有可核对的来源就不展示，避免编造历史事件
        return None
    when = _cut(item.get("time"), 40)
    process = _cut(item.get("process"))
    impact_text = _cut(item.get("impact"))
    relevance = _cut(item.get("relevance") or item.get("relation"))
    source_title = _cut(src.get("title"), 60)
    source_url = src.get("url", "")
    # 同时给两套字段名：前端读 title/date/description/relation/sources，
    # 接口约定里用的是 name/time/process/relevance/source_url，两套都保留。
    return {
        "name": name,
        "title": name,
        "time": when,
        "date": when,
        "process": process,
        "description": process,
        "impact": impact_text,
        "relevance": relevance,
        "relation": relevance,
        "source_title": source_title,
        "source_url": source_url,
        "sources": [{"title": source_title, "url": source_url}],
    }


def _clean_impact(item, source_map: dict):
    if not isinstance(item, dict):
        return None
    title = _cut(item.get("title") or item.get("name"), 60)
    detail = _cut(item.get("detail") or item.get("description"))
    if not title or not detail:
        return None
    src = _allowed_url(item.get("source_url") or item.get("url"), source_map)
    # detail 是接口约定字段，description 是前端当前读取的字段，两个都给。
    out = {"title": title, "detail": detail, "description": detail, "kind": "推测"}
    if src:
        out["source_title"] = _cut(src.get("title"), 60)
        out["source_url"] = src.get("url", "")
        out["sources"] = [{"title": out["source_title"], "url": out["source_url"]}]
    return out


def build(text: str, judgment, sources, used_llm: bool = True) -> dict:
    """生成 impact_analysis 字段。judgment 为 None 或缺少该键时返回空数组 + notice。"""
    raw = judgment.get("impact_analysis") if isinstance(judgment, dict) else None
    source_map = _source_map(sources)

    events = []
    impacts = []
    notice = ""

    if isinstance(raw, dict):
        for item in (raw.get("historical_events") or [])[: MAX_EVENTS * 2]:
            cleaned = _clean_event(item, source_map)
            if cleaned:
                events.append(cleaned)
            if len(events) >= MAX_EVENTS:
                break
        for item in (raw.get("potential_impacts") or [])[: MAX_IMPACTS * 2]:
            cleaned = _clean_impact(item, source_map)
            if cleaned:
                impacts.append(cleaned)
            if len(impacts) >= MAX_IMPACTS:
                break
        notice = _cut(raw.get("notice"), 160)

    if not events and not impacts:
        return {
            "historical_events": [],
            "potential_impacts": [],
            "notice": notice or EMPTY_NOTICE,
        }

    if not used_llm:
        notice = "当前未启用大模型，现实影响分析仅作提示，请以官方信息为准。"
    elif not notice:
        if events:
            notice = "历史事件均引用本次核查检索到的来源，可点开原链接进一步核对。"
        else:
            notice = "未检索到可确认的历史事件，以下仅为基于该说法的推测性影响，供参考。"

    return {
        "historical_events": events,
        "potential_impacts": impacts,
        "notice": notice,
    }
