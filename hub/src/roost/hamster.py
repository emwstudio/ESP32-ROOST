from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence, Union

from .behavior import Behavior, BehaviorObservation, FoodAmountLevel, _extract_json, _optional_text, _text
from .modelbest import ModelBestClient, ModelResponse


HAMSTER_PROMPT = """你是仓鼠观察器。只依据实际可见内容，不要根据文件名、来源或常识补写事实。
输出严格 JSON，不要 Markdown，字段如下：
{
  "present": true、false 或 null,
  "location": "仓鼠实际所在的物体或区域；用位置名词短语，不写动作，无法判断时为 unknown",
  "activity": "running|climbing|exploring|eating|drinking|grooming|resting|other|unknown",
  "evidence": "支持仓鼠出现、位置和动作的可见依据",
  "uncertainty": "遮挡、相似动物、运动模糊等限制；没有时为空字符串"
}
位置示例：跑轮、窝、食盆、容器边缘、笼内角落。不要限定成示例中的物体。
只有实际看见仓鼠才 present=true；玩具、其他动物、光影或运动本身不能证明仓鼠出现。
动作必须有可见依据：running=跑动，climbing=攀爬，exploring=探索，eating=进食，drinking=饮水，
grooming=梳理，resting=休息，other=其他明确活动，unknown=动作无法确认。
不要把仓鼠靠近食盆一律说成进食，不要把靠近水一律说成饮水，不要猜位置或品种。"""

ACTIVITY_BEHAVIOR = {
    "running": Behavior.OTHER,
    "climbing": Behavior.OTHER,
    "exploring": Behavior.OTHER,
    "eating": Behavior.EATING,
    "drinking": Behavior.DRINKING,
    "grooming": Behavior.PREENING,
    "resting": Behavior.PERCHING,
    "other": Behavior.OTHER,
    "unknown": Behavior.UNKNOWN,
}
ACTIVITY_TEXT = {
    "running": "跑动",
    "climbing": "攀爬",
    "exploring": "探索",
    "eating": "进食",
    "drinking": "饮水",
    "grooming": "梳理",
    "resting": "休息",
    "other": "活动",
}


@dataclass
class HamsterObservation(BehaviorObservation):
    location: str = "unknown"
    activity: Optional[str] = "unknown"


def hamster_observation_from_response(response: ModelResponse) -> HamsterObservation:
    value = _extract_json(response.content)
    present = value.get("present")
    present = present if isinstance(present, bool) else None
    activity = value.get("activity")
    if activity not in ACTIVITY_BEHAVIOR:
        activity = None
    return HamsterObservation(
        behavior=ACTIVITY_BEHAVIOR.get(activity, Behavior.UNKNOWN),
        bird_present=present,
        bird_count=1 if present is True else 0 if present is False else None,
        species_zh="仓鼠" if present is True else None,
        species_latin=None,
        evidence=_text(value.get("evidence")),
        uncertainty=_text(value.get("uncertainty")),
        food_change="unknown",
        estimated_food_g=None,
        food_amount_level=FoodAmountLevel.UNKNOWN,
        estimate_basis="仅描述可见位置和动作，不估计摄入量。",
        model=response.model,
        latency_seconds=response.latency_seconds,
        usage=response.usage,
        raw_response=response.raw,
        location=_optional_text(value.get("location")) or "unknown",
        activity=activity,
    )


def analyze_hamster(client: ModelBestClient, source: Union[Path, Sequence[Path]]) -> HamsterObservation:
    if isinstance(source, (str, Path)):
        path = Path(source)
        response = client.chat_with_video(HAMSTER_PROMPT, path, max_tokens=500) if path.suffix.lower() in {".mp4", ".mov"} else client.chat_with_images(HAMSTER_PROMPT, [path], max_tokens=500)
    else:
        response = client.chat_with_images(HAMSTER_PROMPT, [Path(path) for path in source], max_tokens=500)
    return hamster_observation_from_response(response)


def hamster_alert_text(observation: BehaviorObservation) -> Optional[str]:
    if observation.bird_present is not True or not observation.evidence.strip():
        return None
    activity = getattr(observation, "activity", None)
    if activity is None:
        return None
    location = _optional_text(getattr(observation, "location", None))
    if location is None or location.casefold() in {"unknown", "null", "未知", "不确定"}:
        location = "视野内"
    if location.startswith("位于"):
        location = location[2:]
    if activity == "unknown":
        return f"电磁波中校，观测到仓鼠在{location}活动。具体动作待确认，请留意观察。"
    action = ACTIVITY_TEXT.get(activity)
    if action is None:
        return None
    return f"电磁波中校，观测到仓鼠在{location}{action}。目标活动已确认，请留意观察。"
