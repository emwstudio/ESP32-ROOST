import argparse
import json
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .behavior import analyze_behavior
from .modelbest import ModelBestClient, TEXT_MODEL
from .storage import Storage


def clip_duration(path: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(result.stdout.strip())


def analyze_clip(
    client: ModelBestClient,
    storage: Storage,
    video_path: Path,
    *,
    allow_gram_estimate: bool = False,
) -> str:
    duration = clip_duration(video_path)
    ended_at = datetime.now(timezone.utc)
    started_at = ended_at - timedelta(seconds=duration)
    observation = analyze_behavior(
        client,
        video_path,
        allow_gram_estimate=allow_gram_estimate,
    )
    visit_id = uuid.uuid4().hex
    storage.record_visit(
        visit_id,
        video_path,
        started_at.isoformat(),
        ended_at.isoformat(),
        duration,
        observation,
    )
    return visit_id


def generate_daily_summary(client: ModelBestClient, storage: Storage, *, scene: str = "balcony") -> str:
    if scene == "cage":
        records = storage.cage_behavior_records()
        if not records:
            content = "今天还没有确认小白或小黑的饮水、进食事件。现有数据不足以判断身体状况，继续观察。"
            storage.record_summary(datetime.now().date().isoformat(), content, "local-empty", scene=scene)
            return content
        snapshot = storage.cage_snapshot()
        statistics = [{
            "display_name": subject["display_name"],
            "today_counts": subject["today_counts"],
            "total_counts": subject["total_counts"],
            "last_seen_at": subject["last_seen_at"],
            "last_behavior": subject["last_behavior"],
        } for subject in snapshot["cage_subjects"]]
        prompt = (
            "根据这些鸟笼内两只宠物鸟的真实行为记录生成不超过120字的中文日报。"
            "分别说明小白和小黑的可见饮水、进食事件；一次是一趟活动中的一种行为，属于保守下限，"
            "不是每一口水或每一粒小米。不得补充摄入量、医疗诊断或记录之外的行为。"
            "数据不足或遮挡必须保留。记录：" + json.dumps(records, ensure_ascii=False)
            + "；统计：" + json.dumps(statistics, ensure_ascii=False)
        )
        response = client.chat_text(prompt, max_tokens=300)
        storage.record_summary(datetime.now().date().isoformat(), response.content, TEXT_MODEL, scene=scene)
        return response.content
    records = storage.visits(scene=scene)
    subject = "仓鼠观察" if scene == "hamster" else "喂鸟器观察"
    prompt = (
        f"根据这些结构化{subject}记录生成不超过100字的中文日报。"
        "只使用记录中的物种、行为、位置和时长，不补充克数或未发生的行为；不确定的内容要保留不确定性。记录："
        + json.dumps(records, ensure_ascii=False)
    )
    response = client.chat_text(prompt, max_tokens=300)
    summary_date = datetime.now().date().isoformat()
    storage.record_summary(summary_date, response.content, TEXT_MODEL, scene=scene)
    return response.content


def main() -> int:
    parser = argparse.ArgumentParser(prog="roost-visits")
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--database", type=Path, default=Path("data/roost.db"))
    parser.add_argument("--allow-gram-estimate", action="store_true")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    client = ModelBestClient()
    storage = Storage(args.database)
    try:
        visit_id = analyze_clip(
            client,
            storage,
            args.video,
            allow_gram_estimate=args.allow_gram_estimate,
        )
        summary = generate_daily_summary(client, storage) if args.summary else None
        print(json.dumps({"visit_id": visit_id, "summary": summary}, ensure_ascii=False))
    finally:
        storage.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
