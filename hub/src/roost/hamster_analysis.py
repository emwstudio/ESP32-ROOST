import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


def _time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _location(visit) -> str:
    location = visit.get("location")
    if not isinstance(location, str) or not location.strip() or location.casefold() in {"unknown", "null", "未知", "不确定"}:
        return "视野内（位置待确认）"
    return location.strip()


def _path(visit) -> list:
    location = _location(visit)
    evidence = visit.get("evidence") if isinstance(visit.get("evidence"), str) else ""
    source = re_search(r"从([^，。]+?)(?:出现|爬向|钻入|进入)", evidence)
    destination = re_search(r"进入([^，。]+?)(?:内部|内)", evidence)
    zones = []
    if source:
        zones.append(source)
    zones.append(location)
    if destination:
        zones.append(destination + "内部")
    return list(dict.fromkeys(zones))


def re_search(pattern: str, value: str):
    match = re.search(pattern, value)
    return match.group(1).strip() if match else None


def _zone_role(zone: str, visit) -> str:
    if "内部" in zone and any(term in visit.get("evidence", "") for term in ("进入", "藏", "躲")):
        return "藏匿候选"
    return {"eating": "进食点", "drinking": "饮水点", "resting": "休息点"}.get(visit.get("activity"), "活动通道")


def _continue_observing(count: int) -> list:
    return [{
        "title": "继续观察",
        "detail": f"当前只有 {count} 次有效记录，暂不判断常用路径或活捉笼位置。",
        "zone": "",
    }]


def summarize_hamster_visits(visits, *, model: Optional[str] = None, summary: Optional[str] = None) -> dict:
    visits = list(visits)
    hours = Counter()
    zones = {}
    paths = {}
    for visit in visits:
        ended = _time(visit.get("ended_at")) or _time(visit.get("started_at"))
        if ended is not None:
            hours[ended.astimezone().hour] += 1
        location = _location(visit)
        seconds = max(0, float(visit.get("duration_seconds") or 0))
        if location not in zones:
            zones[location] = {"name": location, "visits": 0, "seconds": 0.0, "role": _zone_role(location, visit)}
        zones[location]["visits"] += 1
        zones[location]["seconds"] += seconds
        path = _path(visit)
        for zone in path:
            if zone == location:
                continue
            if zone not in zones:
                zones[zone] = {"name": zone, "visits": 0, "seconds": 0.0, "role": _zone_role(zone, visit)}
            zones[zone]["visits"] += 1
        key = tuple(path)
        if key not in paths:
            paths[key] = {"zones": path, "count": 0, "last_seen_at": None}
        paths[key]["count"] += 1
        ended_text = visit.get("ended_at") if isinstance(visit.get("ended_at"), str) else None
        current = _time(paths[key]["last_seen_at"])
        if ended_text and (current is None or (_time(ended_text) or current) >= current):
            paths[key]["last_seen_at"] = ended_text
    insufficient = len(visits) < 3
    common = max(paths.values(), key=lambda item: item["count"], default=None)
    if insufficient:
        recommendations = _continue_observing(len(visits))
    elif common is not None and common["count"] >= 2:
        route_zones = common["zones"][:-1] if common["zones"][-1].endswith("内部") else common["zones"]
        route = " → ".join(route_zones)
        recommendations = [{
            "title": "沿主要通道布置活捉笼",
            "detail": f"可在{route}沿线放置活捉笼；依据{common['count']}次同一路径记录，仍需结合现场复核调整。",
            "zone": route,
        }]
    else:
        recommendations = [{
            "title": "继续观察",
            "detail": "现有路径较为分散，暂不判断常用通道或活捉笼位置。",
            "zone": "",
        }]
    last_seen = max((value for value in (visit.get("ended_at") for visit in visits) if _time(value)), key=_time, default=None)
    if summary is None:
        summary = f"共记录 {len(visits)} 次有效仓鼠活动；主要出现在{zones[next(iter(zones))]['name']}。" if visits else "暂无可分析的仓鼠活动记录。"
    return {
        "source": "real",
        "model": model or next((visit.get("model") for visit in visits if visit.get("model")), "MiniCPM-V-4.7-35B-A3B"),
        "summary": summary,
        "data_note": "真实观察；位置和动作依据模型证据，少量记录不代表稳定习性。" if not insufficient else "真实观察；样本不足，继续积累后再判断常用路径。",
        "total_appearances": len(visits),
        "last_seen_at": last_seen,
        "active_hours": [{"hour": hour, "count": hours[hour]} for hour in sorted(hours)],
        "zones": list(zones.values()),
        "paths": sorted(paths.values(), key=lambda item: (-item["count"], item["zones"])),
        "recommendations": recommendations,
        "insufficient_data": insufficient,
    }


def _nonnegative_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _valid_demo(document) -> bool:
    if not isinstance(document, dict) or document.get("source") != "demo":
        return False
    if not isinstance(document.get("data_note"), str) or "演示" not in document["data_note"]:
        return False
    if not _nonnegative_int(document.get("total_appearances")):
        return False
    if document.get("last_seen_at") is not None and not isinstance(document["last_seen_at"], str):
        return False
    if not isinstance(document.get("summary", ""), str) or not isinstance(document.get("model", ""), str):
        return False
    if not isinstance(document.get("insufficient_data", False), bool):
        return False
    for key in ("active_hours", "zones", "paths", "recommendations"):
        if not isinstance(document.get(key), list):
            return False
    if any(not isinstance(item, dict) or not _nonnegative_int(item.get("hour")) or not 0 <= item["hour"] <= 23 or not _nonnegative_int(item.get("count")) for item in document["active_hours"]):
        return False
    for zone in document["zones"]:
        if not isinstance(zone, dict) or not isinstance(zone.get("name"), str) or not zone["name"].strip():
            return False
        if not _nonnegative_int(zone.get("visits")) or not isinstance(zone.get("seconds"), (int, float)) or zone["seconds"] < 0:
            return False
        if not isinstance(zone.get("role"), str):
            return False
    for path in document["paths"]:
        if not isinstance(path, dict) or not _nonnegative_int(path.get("count")):
            return False
        if not isinstance(path.get("zones"), list) or not path["zones"] or any(not isinstance(zone, str) or not zone.strip() for zone in path["zones"]):
            return False
        if path.get("last_seen_at") is not None and not isinstance(path["last_seen_at"], str):
            return False
    return all(isinstance(item, dict) and all(isinstance(item.get(key), str) for key in ("title", "detail", "zone")) for item in document["recommendations"])


def load_hamster_analysis_override(root: Path) -> Optional[dict]:
    path = Path(root) / "analysis.json"
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not _valid_demo(document):
        return None
    document.setdefault("summary", "")
    document.setdefault("model", "")
    document.setdefault("last_seen_at", None)
    document.setdefault("insufficient_data", False)
    return document
