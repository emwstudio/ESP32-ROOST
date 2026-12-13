import base64
import json
import os
import random
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

API_BASE_URL = "https://api.modelbest.cn/v1"
VISION_MODEL = "MiniCPM-V-4.7-35B-A3B"
TEXT_MODEL = "MiniCPM5-15B-A2.5B"
DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ModelBestError(Exception):
    def __init__(
        self,
        message: str,
        *,
        kind: str = "modelbest_error",
        status: Optional[int] = None,
        retryable: bool = False,
        response_body: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.retryable = retryable
        self.response_body = response_body

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "message": str(self),
            "status": self.status,
            "retryable": self.retryable,
            "response_body": self.response_body,
        }


@dataclass
class ModelResponse:
    model: str
    latency_seconds: float
    raw: Dict[str, Any]

    @property
    def content(self) -> str:
        try:
            content = self.raw["choices"][0]["message"].get("content")
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelBestError("Model response has no message content", kind="invalid_response") from exc
        if not isinstance(content, str) or not content.strip():
            raise ModelBestError("Model response content is empty", kind="empty_content")
        return content

    @property
    def usage(self) -> Optional[Dict[str, Any]]:
        usage = self.raw.get("usage")
        return usage if isinstance(usage, dict) else None


def load_api_key() -> str:
    key = os.environ.get("MODELBEST_API_KEY", "").strip()
    if key:
        return key
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", "roost.modelbest", "-w"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ModelBestError(
            "Set MODELBEST_API_KEY or add a macOS Keychain item named roost.modelbest",
            kind="missing_api_key",
        ) from exc
    key = result.stdout.strip()
    if not key:
        raise ModelBestError("The roost.modelbest Keychain item is empty", kind="missing_api_key")
    return key


def _image_mime(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    raise ModelBestError("Only JPEG, PNG, and WebP images are supported", kind="unsupported_image")


def _read_image(path: Path, max_bytes: int) -> str:
    data = path.read_bytes()
    if not data:
        raise ModelBestError(f"Image is empty: {path}", kind="empty_image")
    if len(data) > max_bytes:
        raise ModelBestError(f"Image exceeds {max_bytes} bytes: {path}", kind="image_too_large")
    mime = _image_mime(data)
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _read_video(path: Path, max_bytes: int) -> str:
    data = path.read_bytes()
    if not data:
        raise ModelBestError(f"Video is empty: {path}", kind="empty_video")
    if len(data) > max_bytes:
        raise ModelBestError(f"Video exceeds {max_bytes} bytes: {path}", kind="video_too_large")
    if len(data) < 16 or data[4:8] != b"ftyp":
        raise ModelBestError("Video must be an MP4 file", kind="unsupported_video")
    return f"data:video/mp4;base64,{base64.b64encode(data).decode('ascii')}"


class ModelBestClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: str = API_BASE_URL,
        timeout_seconds: float = 120,
        max_retries: int = 2,
        retry_delay_seconds: float = 1,
        max_image_bytes: int = 8 * 1024 * 1024,
        max_video_bytes: int = 25 * 1024 * 1024,
    ) -> None:
        self.api_key = api_key if api_key is not None else load_api_key()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)
        self.retry_delay_seconds = max(0, retry_delay_seconds)
        self.max_image_bytes = max_image_bytes
        self.max_video_bytes = max_video_bytes

    def chat_with_images(
        self,
        prompt: str,
        image_paths: Sequence[Path],
        *,
        model: str = VISION_MODEL,
        max_tokens: int = 700,
    ) -> ModelResponse:
        if not image_paths:
            raise ModelBestError("At least one image is required", kind="missing_input")
        content: list = [{"type": "text", "text": prompt}]
        for path in image_paths:
            data_url = _read_image(Path(path), self.max_image_bytes)
            content.append({"type": "image_url", "image_url": {"url": data_url}})
        return self._chat(model, content, max_tokens)

    def chat_with_video(
        self,
        prompt: str,
        video_path: Path,
        *,
        model: str = VISION_MODEL,
        max_tokens: int = 700,
    ) -> ModelResponse:
        data_url = _read_video(Path(video_path), self.max_video_bytes)
        content = [
            {"type": "text", "text": prompt},
            {"type": "video_url", "video_url": {"url": data_url}},
        ]
        return self._chat(model, content, max_tokens)

    def chat_text(self, prompt: str, *, max_tokens: int = 400) -> ModelResponse:
        return self._chat(
            TEXT_MODEL,
            prompt,
            max_tokens,
            options={
                "temperature": 0.7,
                "top_p": 0.8,
                "presence_penalty": 1.5,
                "top_k": 20,
                "min_p": 0.0,
                "repetition_penalty": 1,
                "chat_template_kwargs": {"enable_thinking": False},
            },
        )

    def _chat(
        self,
        model: str,
        content: Any,
        max_tokens: int,
        *,
        options: Optional[Dict[str, Any]] = None,
    ) -> ModelResponse:
        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": content}],
        }
        if options:
            payload.update(options)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        started = time.monotonic()
        for attempt in range(self.max_retries + 1):
            try:
                raw = self._post_once(body)
                return ModelResponse(model, round(time.monotonic() - started, 3), raw)
            except ModelBestError as exc:
                if not exc.retryable or attempt >= self.max_retries:
                    exc.response_body = self._safe_response_text(exc.response_body)
                    raise
                delay = self.retry_delay_seconds * (2 ** attempt) + random.uniform(0, 0.25)
                time.sleep(delay)
        raise ModelBestError("Request failed without a response", kind="request_failed")

    def _post_once(self, body: bytes) -> Dict[str, Any]:
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with DIRECT_OPENER.open(request, timeout=self.timeout_seconds) as response:
                response_body = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            response_body = exc.read().decode("utf-8", "replace")
            retryable = exc.code == 429 or 500 <= exc.code < 600
            raise ModelBestError(
                f"ModelBest returned HTTP {exc.code}",
                kind="http_error",
                status=exc.code,
                retryable=retryable,
                response_body=response_body,
            ) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise ModelBestError(
                f"ModelBest connection failed: {exc}",
                kind="connection_error",
                retryable=True,
            ) from exc
        try:
            parsed = json.loads(response_body)
        except json.JSONDecodeError as exc:
            raise ModelBestError(
                "ModelBest returned invalid JSON",
                kind="invalid_response",
                response_body=response_body[:2000],
            ) from exc
        if not isinstance(parsed, dict):
            raise ModelBestError("ModelBest returned a non-object response", kind="invalid_response")
        return parsed

    @staticmethod
    def _safe_response_text(value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return value[:4000]
