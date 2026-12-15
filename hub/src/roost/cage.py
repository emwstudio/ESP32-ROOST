from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Union

from .behavior import (
    Behavior,
    BehaviorObservation,
    FoodAmountLevel,
    _enum_value,
    _extract_json,
    _optional_text,
    _text,
)
from .modelbest import ModelBestClient, ModelResponse


CAGE_PROMPT = """你是鸟笼内两只宠物鸟的视觉分析器。多图或视频均按时间顺序理解。
笼中左侧是水碗，右侧是小米碗。白色鸟叫小白，黑色鸟叫小黑；名字不等于品种。
只依据实际可见内容，不因知道笼中有两只鸟而补全被遮挡或不在画面中的鸟。
输出严格 JSON，不要 Markdown，字段如下：
{
  "birds": [
    {
      "color": "white|black|unknown",
      "visible": true、false 或 null,
      "behavior": "drinking|eating|preening|perching|alert|other|unknown",
      "species_zh": "有可见依据的中文物种候选或 null",
      "species_latin": "有可靠依据的拉丁学名候选或 null",
      "confidence": "low|medium|high|unknown",
      "evidence": "这只鸟的羽色、位置以及支持行为的可见依据",
      "uncertainty": "遮挡、运动模糊、光照和相似种等限制"
    }
  ],
  "uncertainty": "整段画面的不确定性"
}
drinking 只用于喙接触水或随后有明确吞咽证据；eating 只用于啄取小米或明确吞咽。
靠近碗、低头、张嘴、食物减少或水面变化不能单独算饮水或进食，使用 other 或 unknown。
visible 不为 true 时不要归到小白或小黑；羽色不确定时 color=unknown，不要猜。
品种与羽色身份分开判断，细节不足时品种为 null，confidence 不得为 high。
species_zh 和 species_latin 不知道时必须使用 JSON null，不能输出字符串 unknown。
不估计饮水毫升数、小米克数，不诊断健康或疾病。"""


def _optional_species(value: Any) -> Optional[str]:
    text = _optional_text(value)
    if text is None or text.casefold() in {"unknown", "null", "n/a", "未知", "不确定"}:
        return None
    return text


class SpeciesConfidence(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    UNKNOWN = "unknown"


@dataclass
class CageBirdObservation:
    visible: bool
    color: str
    behavior: Behavior
    species_zh: Optional[str]
    species_latin: Optional[str]
    confidence: SpeciesConfidence
    evidence: str
    uncertainty: str

    @property
    def subject_id(self) -> Optional[str]:
        if not self.visible:
            return None
        return {"white": "xiaobai", "black": "xiaohei"}.get(self.color)

    @property
    def actionable(self) -> bool:
        return self.visible and self.behavior in {Behavior.DRINKING, Behavior.EATING} and bool(self.evidence)

    def to_dict(self) -> Dict[str, Any]:
        result = asdict(self)
        result["behavior"] = self.behavior.value
        result["confidence"] = self.confidence.value
        result["subject_id"] = self.subject_id
        return result


@dataclass
class CageObservation:
    birds: list
    uncertainty: str
    model: str
    latency_seconds: float
    usage: Optional[Dict[str, Any]] = None
    raw_response: Dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def actionable_birds(self) -> list:
        return [bird for bird in self.birds if bird.actionable]

    def to_dict(self, *, include_raw: bool = False) -> Dict[str, Any]:
        result = {
            "birds": [bird.to_dict() for bird in self.birds],
            "uncertainty": self.uncertainty,
            "model": self.model,
            "latency_seconds": self.latency_seconds,
            "usage": self.usage,
        }
        if include_raw:
            result["raw_response"] = self.raw_response
        return result


def cage_observation_from_response(response: ModelResponse) -> CageObservation:
    value = _extract_json(response.content)
    raw_birds = value.get("birds")
    birds = []
    if isinstance(raw_birds, list):
        for item in raw_birds:
            if not isinstance(item, dict) or item.get("visible") is not True:
                continue
            color = item.get("color")
            birds.append(CageBirdObservation(
                visible=True,
                color=color if color in {"white", "black", "unknown"} else "unknown",
                behavior=_enum_value(Behavior, item.get("behavior")),
                species_zh=_optional_species(item.get("species_zh")),
                species_latin=_optional_species(item.get("species_latin")),
                confidence=_enum_value(SpeciesConfidence, item.get("confidence")),
                evidence=_text(item.get("evidence")),
                uncertainty=_text(item.get("uncertainty")),
            ))
    return CageObservation(
        birds=birds,
        uncertainty=_text(value.get("uncertainty")),
        model=response.model,
        latency_seconds=response.latency_seconds,
        usage=response.usage,
        raw_response=response.raw,
    )


def analyze_cage(client: ModelBestClient, frames_or_clip: Union[Path, Sequence[Path]]) -> CageObservation:
    if isinstance(frames_or_clip, (str, Path)):
        source = Path(frames_or_clip)
        response = client.chat_with_video(CAGE_PROMPT, source, max_tokens=1400) if source.suffix.lower() == ".mp4" else client.chat_with_images(CAGE_PROMPT, [source], max_tokens=1400)
    else:
        response = client.chat_with_images(CAGE_PROMPT, [Path(path) for path in frames_or_clip], max_tokens=1400)
    return cage_observation_from_response(response)


def _actionable_birds(observations: Sequence[Optional[CageObservation]]) -> list:
    return [bird for observation in observations if observation is not None for bird in observation.birds if bird.actionable]


def has_reviewable_behavior(observations: Sequence[Optional[CageObservation]]) -> bool:
    return bool(_actionable_birds(observations))


def primary_cage_observation(observations: Sequence[Optional[CageObservation]]) -> Optional[BehaviorObservation]:
    birds = _actionable_birds(observations)
    if not birds:
        return None
    subjects = {bird.subject_id for bird in birds if bird.subject_id}
    evidence = list(dict.fromkeys(bird.evidence for bird in birds))
    uncertainties = list(dict.fromkeys(
        [observation.uncertainty for observation in observations if observation is not None and observation.uncertainty]
        + [bird.uncertainty for bird in birds if bird.uncertainty]
        + ([] if subjects else ["无法从羽色确认是小白还是小黑；此录像不计入个体统计。"])
    ))
    if any(bird.species_zh and bird.confidence != SpeciesConfidence.HIGH for bird in birds):
        uncertainties.append("品种是模型候选，需结合原录像复核。")
    primary = birds[0]
    return BehaviorObservation(
        behavior=primary.behavior,
        bird_present=True,
        bird_count=len(subjects) if subjects else None,
        species_zh=next((bird.species_zh for bird in birds if bird.species_zh), None),
        species_latin=next((bird.species_latin for bird in birds if bird.species_latin), None),
        evidence="\n".join(evidence),
        uncertainty="\n".join(dict.fromkeys(uncertainties)),
        food_change="unknown",
        estimated_food_g=None,
        food_amount_level=FoodAmountLevel.UNKNOWN,
        estimate_basis="只统计可见饮水和进食事件，不估算摄入量。",
        model=next(observation.model for observation in observations if observation is not None),
        latency_seconds=sum(observation.latency_seconds for observation in observations if observation is not None),
        usage=None,
        raw_response={"segments": [observation.to_dict(include_raw=True) if observation is not None else None for observation in observations]},
    )
