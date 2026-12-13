import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from .behavior import analyze_behavior
from .modelbest import ModelBestClient, ModelBestError


def _digest(path: Path) -> str:
    sha256 = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def _input_record(paths: List[Path]) -> List[Dict[str, Any]]:
    return [
        {
            "path": str(path.resolve()),
            "bytes": path.stat().st_size,
            "sha256": _digest(path),
        }
        for path in paths
    ]


def _write_record(path: Path, record: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as output:
        output.write(json.dumps(record, ensure_ascii=False) + "\n")


def _vision_behavior(args: argparse.Namespace) -> int:
    if bool(args.video) == bool(args.images):
        raise ModelBestError("Choose exactly one of --video or --images", kind="invalid_arguments")
    paths = [args.video] if args.video else args.images
    for path in paths:
        if not path.is_file():
            raise ModelBestError(f"Input does not exist: {path}", kind="missing_input")
    record: Dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "label": args.label,
        "inputs": _input_record(paths),
    }
    try:
        client = ModelBestClient(
            timeout_seconds=args.timeout,
            max_retries=args.max_retries,
        )
        source = paths[0] if args.video else paths
        observation = analyze_behavior(
            client,
            source,
            allow_gram_estimate=args.allow_gram_estimate,
        )
        record["status"] = "success"
        record["observation"] = observation.to_dict()
        record["raw_response"] = observation.raw_response
    except ModelBestError as exc:
        record["status"] = "error"
        record["error"] = exc.to_dict()
    _write_record(args.output, record)
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0 if record["status"] == "success" else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="roost")
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor = subparsers.add_parser("doctor")
    doctor.add_argument("--vision-behavior", action="store_true")
    doctor.add_argument("--video", type=Path)
    doctor.add_argument("--images", type=Path, nargs="+")
    doctor.add_argument("--label", default="unlabeled")
    doctor.add_argument("--allow-gram-estimate", action="store_true")
    doctor.add_argument("--output", type=Path, default=Path("data/evaluation/results.jsonl"))
    doctor.add_argument("--timeout", type=float, default=120)
    doctor.add_argument("--max-retries", type=int, default=2)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.command == "doctor" and args.vision_behavior:
            return _vision_behavior(args)
        raise ModelBestError("Choose --vision-behavior", kind="invalid_arguments")
    except ModelBestError as exc:
        print(json.dumps({"status": "error", "error": exc.to_dict()}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
