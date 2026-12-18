import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo


UNKNOWN_LOCATION = "视野内（位置待确认）"
UNKNOWN_LOCATIONS = {"unknown", "null", "未知", "不确定", "无法判断", "位置待确认", "视野内", UNKNOWN_LOCATION}
MAX_INT64 = 2 ** 63 - 1


def _time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _known_location(value) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return None if not value or value.casefold() in UNKNOWN_LOCATIONS else value


def _location_list(value) -> list:
    if not isinstance(value, str):
        return []
    return list(dict.fromkeys(filter(None, (_known_location(item) for item in value.split("；")))))


def _observations(visit) -> list:
    raw = visit.get("observations")
    if isinstance(raw, list):
        result = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            location = _known_location(item.get("location"))
            activity = item.get("activity")
            if location is not None:
                result.append((location, activity if isinstance(activity, str) else ""))
        return result
    locations = _location_list(visit.get("location"))
    activity = visit.get("activity")
    activities = activity.split(",") if isinstance(activity, str) else []
    return list(zip(locations, activities)) if len(locations) == len(activities) else [(location, "") for location in locations]


def _path(visit, locations) -> list:
    evidence = visit.get("evidence") if isinstance(visit.get("evidence"), str) else ""
    source = _known_location(re_search(r"从([^，。\n]+?)(?:出现|爬向|钻入|进入)", evidence))
    destination = _known_location(re_search(r"进入([^，。\n]+?)(?:内部|内)", evidence))
    zones = ([source] if source else []) + locations + ([destination + "内部"] if destination else [])
    zones = list(dict.fromkeys(zones))
    return zones if len(zones) >= 2 else []


def re_search(pattern: str, value: str):
    match = re.search(pattern, value)
    return match.group(1).strip() if match else None


def _duration(visit) -> float:
    try:
        seconds = float(visit.get("duration_seconds") or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return max(0.0, seconds) if math.isfinite(seconds) else 0.0


def _continue_observing(count: int) -> list:
    return [{
        "title": "继续观察",
        "detail": f"当前只有 {count} 次有效记录，暂不判断常用路径或活捉笼位置。",
        "zone": "",
    }]


def _default_summary(count: int, direct_counts) -> str:
    if not count:
        return "暂无可分析的仓鼠活动记录。"
    if direct_counts:
        maximum = max(direct_counts.values())
        leaders = [name for name, value in direct_counts.items() if value == maximum]
        if len(leaders) == 1:
            return f"共记录 {count} 次有效仓鼠活动；记录最多的已知位置是{leaders[0]}（{maximum}次）。"
    return f"共记录 {count} 次有效仓鼠活动；已汇总实际可见位置，不判断主要区域。"


def summarize_hamster_visits(visits, *, model: Optional[str] = None, summary: Optional[str] = None) -> dict:
    visits = list(visits)
    insufficient = len(visits) < 3
    hours = Counter()
    direct_counts = Counter()
    zones = {}
    zone_activities = {}
    hiding_evidence = set()
    paths = {}
    for visit in visits:
        ended = _time(visit.get("ended_at")) or _time(visit.get("started_at"))
        if ended is not None:
            hours[ended.astimezone().hour] += 1
        observations = _observations(visit)
        locations = list(dict.fromkeys(location for location, _ in observations))
        evidence = visit.get("evidence") if isinstance(visit.get("evidence"), str) else ""
        path = [] if insufficient else _path(visit, locations)
        for location, activity in observations:
            zone_activities.setdefault(location, set()).add(activity)
        names = list(dict.fromkeys(locations + path))
        for name in names:
            if name not in zones:
                zones[name] = {"name": name, "visits": 0, "seconds": 0.0, "role": "观察位置"}
            zones[name]["visits"] += 1
            if name in locations:
                direct_counts[name] += 1
                if len(locations) == 1:
                    zones[name]["seconds"] += _duration(visit)
            if name.endswith("内部") and any(term in evidence for term in ("进入", "藏", "躲")):
                hiding_evidence.add(name)
        if not locations:
            if UNKNOWN_LOCATION not in zones:
                zones[UNKNOWN_LOCATION] = {"name": UNKNOWN_LOCATION, "visits": 0, "seconds": 0.0, "role": "位置待确认"}
            zones[UNKNOWN_LOCATION]["visits"] += 1
        if path:
            key = tuple(path)
            if key not in paths:
                paths[key] = {"zones": path, "count": 0, "last_seen_at": None}
            paths[key]["count"] += 1
            ended_text = visit.get("ended_at") if isinstance(visit.get("ended_at"), str) else None
            current = _time(paths[key]["last_seen_at"])
            if ended_text and (current is None or (_time(ended_text) or current) >= current):
                paths[key]["last_seen_at"] = ended_text
    for name, zone in zones.items():
        if name == UNKNOWN_LOCATION:
            continue
        if insufficient:
            zone["role"] = "观察位置"
        elif name in hiding_evidence and zone["visits"] >= 2:
            zone["role"] = "藏匿候选"
        elif name in zone_activities:
            activities = zone_activities[name]
            zone["role"] = {"eating": "进食点", "drinking": "饮水点", "resting": "休息点"}.get(next(iter(activities)), "活动区域") if len(activities) == 1 else "活动区域"
        else:
            zone["role"] = "路径节点"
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
        }] if route else _continue_observing(len(visits))
    else:
        recommendations = [{
            "title": "继续观察",
            "detail": "现有可见路径较为分散或仅有原地停留，暂不判断常用通道或活捉笼位置。",
            "zone": "",
        }]
    last_seen = max((value for value in (visit.get("ended_at") or visit.get("started_at") for visit in visits) if _time(value)), key=_time, default=None)
    return {
        "source": "real",
        "model": model or next((visit.get("model") for visit in visits if visit.get("model")), "MiniCPM-V-4.7-35B-A3B"),
        "summary": _default_summary(len(visits), direct_counts) if summary is None else summary,
        "data_note": "真实观察；位置和动作依据模型证据，少量记录不代表稳定习性。" if not insufficient else "真实观察；样本不足，继续积累后再判断常用路径。",
        "total_appearances": len(visits),
        "last_seen_at": last_seen,
        "active_hours": [{"hour": hour, "count": hours[hour]} for hour in sorted(hours)],
        "zones": sorted(zones.values(), key=lambda zone: (-zone["visits"], zone["name"])),
        "paths": sorted(paths.values(), key=lambda item: (-item["count"], item["zones"])),
        "recommendations": recommendations,
        "insufficient_data": insufficient,
    }


def _nonnegative_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_INT64


def _nonnegative_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return value >= 0 and math.isfinite(value)
    except OverflowError:
        return False


def _valid_demo_observations(document) -> bool:
    observations = document.get("observations")
    if observations is None:
        return True
    if not isinstance(observations, list) or len(observations) != document["total_appearances"]:
        return False
    try:
        day = datetime.fromisoformat(document["demo_date"]).date()
        zone = ZoneInfo(document["timezone"])
    except (KeyError, TypeError, ValueError):
        return False
    hours = Counter()
    zones = {}
    paths = {}
    previous_end = None
    last_seen = None
    for observation in observations:
        if not isinstance(observation, dict):
            return False
        started = _time(observation.get("started_at"))
        ended = _time(observation.get("ended_at"))
        duration = observation.get("duration_seconds")
        if started is None or ended is None or not _nonnegative_number(duration) or duration <= 0:
            return False
        if started > ended or started.astimezone(zone).date() != day or ended.astimezone(zone).date() != day:
            return False
        if previous_end is not None and started < previous_end:
            return False
        if abs((ended - started).total_seconds() - duration) > 0.001:
            return False
        path = observation.get("path")
        dwell = observation.get("zone_dwell_seconds")
        if not isinstance(path, list) or not path or any(not isinstance(name, str) or not name.strip() for name in path):
            return False
        if not isinstance(dwell, dict) or not dwell or any(name not in path or not _nonnegative_number(seconds) for name, seconds in dwell.items()):
            return False
        if abs(sum(dwell.values()) - duration) > 0.001:
            return False
        hours[started.astimezone(zone).hour] += 1
        for name in dict.fromkeys(path):
            if name not in zones:
                zones[name] = {"name": name, "visits": 0, "seconds": 0.0}
            zones[name]["visits"] += 1
            zones[name]["seconds"] += dwell.get(name, 0)
        route = tuple(path)
        if route not in paths:
            paths[route] = {"zones": path, "count": 0, "last_seen_at": None}
        paths[route]["count"] += 1
        paths[route]["last_seen_at"] = observation["ended_at"]
        previous_end = ended
        last_seen = observation["ended_at"]
    expected_hours = [{"hour": hour, "count": hours[hour]} for hour in sorted(hours)]
    expected_zones = sorted(zones.values(), key=lambda item: item["name"])
    actual_zones = sorted(({"name": zone["name"], "visits": zone["visits"], "seconds": zone["seconds"]} for zone in document["zones"]), key=lambda item: item["name"])
    expected_paths = sorted(paths.values(), key=lambda item: (-item["count"], item["zones"]))
    return (
        document["active_hours"] == expected_hours
        and len(actual_zones) == len(expected_zones)
        and all(actual["name"] == expected["name"] and actual["visits"] == expected["visits"] and abs(actual["seconds"] - expected["seconds"]) <= 0.001 for actual, expected in zip(actual_zones, expected_zones))
        and document["paths"] == expected_paths
        and document["last_seen_at"] == last_seen
    )


def _valid_demo(document) -> bool:
    if not isinstance(document, dict) or document.get("source") != "demo":
        return False
    if not isinstance(document.get("data_note"), str) or "演示" not in document["data_note"]:
        return False
    if not _nonnegative_int(document.get("total_appearances")):
        return False
    if document.get("last_seen_at") is not None and not isinstance(document["last_seen_at"], str):
        return False
    if not isinstance(document.get("summary"), str) or not isinstance(document.get("model"), str):
        return False
    if not isinstance(document.get("insufficient_data"), bool):
        return False
    for key in ("active_hours", "zones", "paths", "recommendations"):
        if not isinstance(document.get(key), list):
            return False
    if any(not isinstance(item, dict) or not _nonnegative_int(item.get("hour")) or not 0 <= item["hour"] <= 23 or not _nonnegative_int(item.get("count")) for item in document["active_hours"]):
        return False
    for zone in document["zones"]:
        if not isinstance(zone, dict) or not isinstance(zone.get("name"), str) or not zone["name"].strip():
            return False
        if not _nonnegative_int(zone.get("visits")) or not _nonnegative_number(zone.get("seconds")):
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
    return _valid_demo_observations(document) and all(isinstance(item, dict) and all(isinstance(item.get(key), str) for key in ("title", "detail", "zone")) for item in document["recommendations"])


def load_hamster_analysis_override(root: Path) -> Optional[dict]:
    path = Path(root) / "analysis.json"
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return document if _valid_demo(document) else None
