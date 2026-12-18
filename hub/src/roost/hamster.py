import argparse
import json
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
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


def has_confirmed_hamster(observation) -> bool:
    return (
        observation is not None
        and observation.bird_present is True
        and bool(observation.evidence.strip())
        and getattr(observation, "activity", None) in ACTIVITY_BEHAVIOR
    )


def hamster_details_from_raw(raw_json: str) -> dict:
    try:
        raw = json.loads(raw_json)
    except (TypeError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    segments = raw.get("segments")
    if isinstance(segments, list):
        observations = []
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            segment = dict(segment)
            segment["present"] = segment.get("bird_present")
            response = ModelResponse("stored", 0, {"choices": [{"message": {"content": json.dumps(segment, ensure_ascii=False)}}]})
            observation = hamster_observation_from_response(response)
            if has_confirmed_hamster(observation):
                observations.append(observation)
    else:
        if not raw.get("choices"):
            raw = dict(raw)
            raw["present"] = raw.get("bird_present", raw.get("present"))
        response = ModelResponse("stored", 0, raw if raw.get("choices") else {"choices": [{"message": {"content": json.dumps(raw, ensure_ascii=False)}}]})
        observation = hamster_observation_from_response(response)
        observations = [observation] if has_confirmed_hamster(observation) else []
    if not observations:
        return {}
    return {
        "location": "；".join(dict.fromkeys(observation.location for observation in observations)),
        "observations": [{"location": observation.location, "activity": observation.activity} for observation in observations],
        "activity": ",".join(dict.fromkeys(observation.activity for observation in observations)),
        "evidence": "\n".join(dict.fromkeys(observation.evidence for observation in observations)),
        "uncertainty": "\n".join(dict.fromkeys(observation.uncertainty for observation in observations if observation.uncertainty)),
    }


def validate_offline_paths(record_dir: Path, database: Path) -> Path:
    record_dir = Path(record_dir)
    database = Path(database)
    root = record_dir.parent.resolve()
    if root.name == "data":
        raise ValueError("Offline hamster verification cannot use the formal data directory")
    if record_dir.is_symlink() or database.is_symlink():
        raise ValueError("Offline hamster paths cannot be symbolic links")
    try:
        database.resolve().relative_to(root)
    except ValueError as exc:
        raise ValueError("Offline database must stay inside the recording root") from exc
    if not database.exists():
        return root
    try:
        with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "bird_observations" in tables and connection.execute("SELECT COUNT(*) FROM bird_observations").fetchone()[0]:
                raise ValueError("Offline database contains bird observations")
            for table in ("visits", "daily_summaries"):
                if table not in tables:
                    continue
                columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                if "scene" not in columns:
                    if connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]:
                        raise ValueError("Offline database contains records without a hamster scene")
                    continue
                scenes = {row[0] for row in connection.execute(f"SELECT DISTINCT scene FROM {table}")}
                if scenes - {"hamster"}:
                    raise ValueError("Offline database contains another observation scene")
    except sqlite3.Error as exc:
        raise ValueError(f"Cannot verify the offline database: {exc}") from exc
    return root


def hamster_alert_text(observation: BehaviorObservation) -> Optional[str]:
    if not has_confirmed_hamster(observation):
        return None
    activity = observation.activity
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


def run_hamster_file(service, video: Path, *, reference_audio: Optional[Path] = None, alert: bool = True, serve: bool = False, port: int = 8770) -> dict:
    validate_offline_paths(service.record_dir, service.database)
    video = Path(video)
    if not video.is_file():
        raise FileNotFoundError(f"Video does not exist: {video}")
    if reference_audio is not None:
        if not reference_audio.is_file():
            raise FileNotFoundError(f"Reference audio does not exist: {reference_audio}")
        target = service.record_dir.parent / "audio" / "MOSS.wav"
        target.parent.mkdir(parents=True, exist_ok=True)
        if reference_audio.resolve() != target.resolve():
            shutil.copyfile(reference_audio, target)
    try:
        observation = analyze_hamster(service.client, video)
        service.record("offline_hamster_analysis", observation=observation.to_dict())
        visit_id = None
        clip_path = None
        if has_confirmed_hamster(observation):
            visit_id = uuid.uuid4().hex
            clip_path = service.record_dir / f"{visit_id}.mp4"
            shutil.copyfile(video, clip_path)
            duration = float(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(clip_path),
            ], text=True).strip())
            ended_at = datetime.now(timezone.utc)
            started_at = ended_at - timedelta(seconds=duration)
            service.storage.record_visit(
                visit_id, clip_path, started_at.isoformat(), ended_at.isoformat(),
                duration, observation, scene="hamster",
            )
            if alert:
                service.audio_thread = threading.Thread(target=service.audio_loop, name="roost-offline-hamster-speech", daemon=True)
                service.audio_thread.start()
                service.send_bird_alert(visit_id, observation)
                service.speech_queue.join()
        actual_port = None
        if serve:
            service.mobile_api.host = "127.0.0.1"
            service.mobile_api.port = port
            actual_port = service.mobile_api.start()
        return {
            "observation": observation,
            "visit_id": visit_id,
            "clip_path": clip_path,
            "database": service.database,
            "port": actual_port,
        }
        if not serve:
            service.stop()
    except Exception:
        service.stop()
        raise


def main() -> None:
    from .service import RoostService

    parser = argparse.ArgumentParser(prog="roost-hamster")
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--record-dir", type=Path, default=Path(".ios-build/hamster-runtime/live"))
    parser.add_argument("--database", type=Path, default=Path(".ios-build/hamster-runtime/roost.db"))
    parser.add_argument("--display-ip", default="192.168.2.34")
    parser.add_argument("--reference-audio", type=Path, default=Path("data/audio/MOSS.wav"))
    parser.add_argument("--no-alert", action="store_true")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--seconds", type=float, default=0)
    args = parser.parse_args()
    validate_offline_paths(args.record_dir, args.database)
    service = RoostService(args.display_ip, args.record_dir, database=args.database, scene="hamster", source=args.video)
    try:
        result = run_hamster_file(
            service, args.video,
            reference_audio=args.reference_audio,
            alert=not args.no_alert,
            serve=args.serve, port=args.port,
        )
        print(json.dumps({**result, "observation": result["observation"].to_dict()}, ensure_ascii=False, default=str))
        if args.serve:
            if args.seconds:
                service.stop_event.wait(args.seconds)
            else:
                while not service.stop_event.wait(1):
                    pass
    except KeyboardInterrupt:
        pass
    finally:
        service.stop()


if __name__ == "__main__":
    main()
