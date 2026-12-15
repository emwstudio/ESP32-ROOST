import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Union

from .modelbest import ModelBestClient, ModelBestError, ModelResponse


class Behavior(str, Enum):
    EATING = "eating"
    DRINKING = "drinking"
    PREENING = "preening"
    PERCHING = "perching"
    ALERT = "alert"
    OTHER = "other"
    UNKNOWN = "unknown"


class FoodAmountLevel(str, Enum):
    NONE = "none"
    LITTLE = "little"
    MEDIUM = "medium"
    MUCH = "much"
    UNKNOWN = "unknown"


BEHAVIOR_PROMPT = """你是阳台喂鸟器的视觉分析器。多图按时间顺序排列，视频按时间顺序理解。
只依据实际可见内容，不得根据文件名、来源或常识补写事实。单张图片不能证明连续动作；证据不足时使用 unknown。
输出严格 JSON，不要 Markdown，字段如下：
{
  "bird_present": true、false 或 null,
  "bird_count": 非负整数或 null,
  "behavior": "eating|preening|perching|alert|other|unknown",
  "species_zh": "最可能的中文物种名或 null",
  "species_latin": "最可能的拉丁学名或 null",
  "evidence": "支持物种、行为和食物判断的可见依据",
  "uncertainty": "遮挡、光照、相似种、单帧限制等不确定性",
  "food_change": "decreased|increased|unchanged|unknown",
  "estimated_food_g": "仅在有可靠视觉标定和明确依据时给非负数字，否则为 null",
  "food_amount_level": "none|little|medium|much|unknown",
  "estimate_basis": "克数或定性量级依据；无法估计时说明原因"
}
行为定义：eating=啄食或吞咽食物，preening=用喙整理羽毛，perching=停留休息，alert=抬头警戒。
本喂食器只提供谷物，不提供水，也不检测饮水；behavior 不得输出 drinking。
禁止把鸟张嘴一律当成进食，禁止把食物减少一律当成被鸟吃掉，禁止根据谷粒数量或画面面积自行换算克数。
食物被遮挡、撒落、被其他动物取食或没有可靠标定时，estimated_food_g 必须为 null。相似种无法区分时给较粗分类或 null。"""


@dataclass
class BehaviorObservation:
    behavior: Behavior
    bird_present: Optional[bool]
    bird_count: Optional[int]
    species_zh: Optional[str]
    species_latin: Optional[str]
    evidence: str
    uncertainty: str
    food_change: str
    estimated_food_g: Optional[float]
    food_amount_level: FoodAmountLevel
    estimate_basis: str
    model: str
    latency_seconds: float
    usage: Optional[Dict[str, Any]] = None
    gram_estimation_enabled: bool = False
    raw_response: Dict[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self, *, include_raw: bool = False) -> Dict[str, Any]:
        result = asdict(self)
        result["behavior"] = self.behavior.value
        result["food_amount_level"] = self.food_amount_level.value
        if not include_raw:
            result.pop("raw_response", None)
        return result


def _extract_json(content: str) -> Dict[str, Any]:
    text = content.strip()
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1]).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise ModelBestError("Model did not return a JSON object", kind="invalid_model_output")
        try:
            value = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ModelBestError("Model returned invalid JSON", kind="invalid_model_output") from exc
    if not isinstance(value, dict):
        raise ModelBestError("Model JSON output is not an object", kind="invalid_model_output")
    return value


def _optional_bool(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def _optional_count(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) and value >= 0 else None


def _optional_text(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _text(value: Any) -> str:
    return _optional_text(value) or ""


def _optional_grams(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number >= 0 else None


def _enum_value(enum_class: Any, value: Any) -> Any:
    try:
        return enum_class(value)
    except (ValueError, TypeError):
        return enum_class.UNKNOWN


def observation_from_response(response: ModelResponse) -> BehaviorObservation:
    value = _extract_json(response.content)
    food_change = value.get("food_change")
    if food_change not in {"decreased", "increased", "unchanged", "unknown"}:
        food_change = "unknown"
    return BehaviorObservation(
        behavior=_enum_value(Behavior, value.get("behavior")),
        bird_present=_optional_bool(value.get("bird_present")),
        bird_count=_optional_count(value.get("bird_count")),
        species_zh=_optional_text(value.get("species_zh")),
        species_latin=_optional_text(value.get("species_latin")),
        evidence=_text(value.get("evidence")),
        uncertainty=_text(value.get("uncertainty")),
        food_change=food_change,
        estimated_food_g=_optional_grams(value.get("estimated_food_g")),
        food_amount_level=_enum_value(FoodAmountLevel, value.get("food_amount_level")),
        estimate_basis=_text(value.get("estimate_basis")),
        model=response.model,
        latency_seconds=response.latency_seconds,
        usage=response.usage,
        raw_response=response.raw,
    )


def analyze_behavior(
    client: ModelBestClient,
    frames_or_clip: Union[Path, Sequence[Path]],
    *,
    allow_gram_estimate: bool = False,
) -> BehaviorObservation:
    if isinstance(frames_or_clip, (str, Path)):
        source = Path(frames_or_clip)
        if source.suffix.lower() == ".mp4":
            response = client.chat_with_video(BEHAVIOR_PROMPT, source)
        else:
            response = client.chat_with_images(BEHAVIOR_PROMPT, [source])
    else:
        paths = [Path(path) for path in frames_or_clip]
        response = client.chat_with_images(BEHAVIOR_PROMPT, paths)
    observation = observation_from_response(response)
    observation.gram_estimation_enabled = allow_gram_estimate
    if not allow_gram_estimate:
        observation.estimated_food_g = None
    return observation
