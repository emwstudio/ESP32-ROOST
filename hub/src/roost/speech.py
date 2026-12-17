import argparse
import array
import base64
import io
import json
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import wave
import zlib
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .modelbest import DIRECT_OPENER, ModelBestError, load_api_key

VOX_MODEL = "VoxCPM2"


def build_speech_payload(
    text: str,
    *,
    voice_description: str = "",
    reference_audio: Optional[Path] = None,
    reference_text: Optional[str] = None,
    cfg_value: Optional[float] = None,
    denoise: bool = False,
    do_normalize: bool = True,
) -> Dict:
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("input must not be blank")
    transcript = (reference_text or "").strip()
    if transcript and reference_audio is None:
        raise ValueError("ref_text requires ref_audio")
    description = voice_description.strip()
    payload: Dict = {
        "model": VOX_MODEL,
        "input": f"({description}){clean_text}" if description else clean_text,
        "voice": "default",
        "response_format": "wav",
        "stream": True,
        "denoise": denoise,
        "do_normalize": do_normalize,
    }
    if cfg_value is not None:
        payload["cfg_value"] = cfg_value
    if reference_audio is not None:
        path = Path(reference_audio)
        data = path.read_bytes()
        if len(data) > 5 * 1024 * 1024:
            raise ValueError("Reference WAV exceeds 5 MiB")
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            raise ValueError("Reference audio must be a WAV file")
        payload["ref_audio"] = "data:audio/wav;base64," + base64.b64encode(data).decode("ascii")
        if transcript:
            payload["ref_text"] = transcript
    return payload


def _post_speech(
    api_key: str,
    text: str,
    timeout: float,
    **options,
) -> Tuple[bytes, Dict]:
    payload = json.dumps(build_speech_payload(text, **options)).encode("utf-8")
    request = urllib.request.Request(
        "https://api.modelbest.cn/v1/audio/speech",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        },
        method="POST",
    )
    chunks: List[bytes] = []
    done: Dict = {}
    try:
        with DIRECT_OPENER.open(request, timeout=timeout) as response:
            expired = threading.Event()
            def close_expired_response():
                expired.set()
                raw = getattr(getattr(response, "fp", None), "raw", None)
                connection = getattr(raw, "_sock", None)
                if connection is not None:
                    try:
                        connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                response.close()
            timer = threading.Timer(timeout, close_expired_response)
            timer.daemon = True
            timer.start()
            try:
                for raw_line in response:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line[5:].strip())
                    kind = event.get("type")
                    if kind == "speech.audio.delta":
                        chunks.append(base64.b64decode(event["audio"]))
                    elif kind == "speech.audio.done":
                        done = event
            except Exception as exc:
                if expired.is_set():
                    raise ModelBestError("VoxCPM2 audio stream timed out", kind="connection_error", retryable=True) from exc
                raise
            finally:
                timer.cancel()
            if expired.is_set():
                raise ModelBestError("VoxCPM2 audio stream timed out", kind="connection_error", retryable=True)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:4000]
        raise ModelBestError(
            f"VoxCPM2 returned HTTP {exc.code}",
            kind="http_error",
            status=exc.code,
            retryable=exc.code == 429 or 500 <= exc.code < 600,
            response_body=body,
        ) from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise ModelBestError(f"VoxCPM2 connection failed: {exc}", kind="connection_error", retryable=True) from exc
    if not chunks or not done:
        raise ModelBestError("VoxCPM2 audio stream was incomplete", kind="invalid_response")
    return b"".join(chunks), done


def _extract_wav_pcm(data: bytes) -> bytes:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ModelBestError("VoxCPM2 did not return a WAV stream", kind="invalid_response")
    offset = 12
    while offset + 8 <= len(data):
        chunk_id = data[offset:offset + 4]
        chunk_size = int.from_bytes(data[offset + 4:offset + 8], "little")
        start = offset + 8
        if chunk_id == b"data":
            if chunk_size == 0xFFFFFFFF:
                return data[start:]
            end = start + chunk_size
            if end > len(data):
                raise ModelBestError("WAV data chunk was truncated", kind="invalid_response")
            return data[start:end]
        offset = start + chunk_size + (chunk_size % 2)
    raise ModelBestError("WAV data chunk was not found", kind="invalid_response")


def _resample_16k(pcm48k: bytes) -> bytes:
    process = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "s16le", "-ar", "48000", "-ac", "1", "-i", "pipe:0",
            "-f", "s16le", "-ar", "16000", "-ac", "1", "pipe:1",
        ],
        input=pcm48k,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        raise ModelBestError(
            f"FFmpeg audio conversion failed: {process.stderr.decode('utf-8', 'replace')[:1000]}",
            kind="audio_conversion_error",
        )
    return process.stdout


def synthesize_alert(
    text: str,
    output: Path,
    *,
    timeout: Optional[float] = None,
    reference_audio: Optional[Path] = None,
    reference_text: Optional[str] = None,
) -> bytes:
    if reference_audio is not None and not reference_audio.is_file():
        raise FileNotFoundError(f"Reference audio does not exist: {reference_audio}")
    if reference_audio is not None:
        synthesize_studio(
            text, output, timeout=timeout,
            reference_audio=reference_audio, reference_text=reference_text,
        )
        audio = output.read_bytes()
    else:
        audio, _ = _post_speech(load_api_key(), text, timeout if timeout is not None else 120)
    pcm16k = _resample_16k(_extract_wav_pcm(audio))
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm16k)
    return pcm16k


def synthesize_studio(
    text: str,
    output: Path,
    *,
    api_key: Optional[str] = None,
    timeout: Optional[float] = None,
    voice_description: str = "",
    reference_audio: Optional[Path] = None,
    reference_text: Optional[str] = None,
    cfg_value: Optional[float] = 2.0,
    denoise: bool = False,
    do_normalize: bool = True,
) -> Dict:
    audio, done = _post_speech(
        api_key if api_key is not None else load_api_key(),
        text,
        timeout if timeout is not None else 600 if reference_audio is not None else 120,
        voice_description=voice_description,
        reference_audio=reference_audio,
        reference_text=reference_text,
        cfg_value=cfg_value,
        denoise=denoise,
        do_normalize=do_normalize,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(io.BytesIO(audio), "rb") as source:
        channels = source.getnchannels()
        sample_width = source.getsampwidth()
        sample_rate = source.getframerate()
    pcm = _extract_wav_pcm(audio)
    with wave.open(str(output), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(sample_width)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return {
        "output": str(output),
        "seconds": len(pcm) / (channels * sample_width * sample_rate),
        "sample_rate": sample_rate,
        "channels": channels,
        "usage": done.get("usage", {}),
    }


def send_wav_to_display(source: Path, display_ip: str, *, audio_id: int) -> Dict:
    pcm = _resample_16k(_extract_wav_pcm(source.read_bytes()))
    packets = send_audio_udp(pcm, display_ip, audio_id=audio_id)
    return {"output": str(source), "pcm_bytes": len(pcm), "seconds": len(pcm) / 32000, "udp_packets": packets}


def pcm_to_rtp_packets(pcm: bytes, *, ssrc: int, sequence: int = 0, timestamp: int = 0) -> List[bytes]:
    if len(pcm) % 2:
        raise ModelBestError("PCM payload must contain whole 16-bit samples", kind="invalid_audio")
    samples = array.array("h")
    samples.frombytes(pcm)
    if sys.byteorder == "little":
        samples.byteswap()
    network_pcm = samples.tobytes()
    packets: List[bytes] = []
    offset = 0
    while offset < len(network_pcm):
        chunk = network_pcm[offset:offset + 1200]
        header = bytearray(12)
        header[0] = 0x80
        header[1] = 96
        if offset + 1200 >= len(pcm):
            header[1] |= 0x80
        header[2:4] = struct.pack("!H", sequence & 0xFFFF)
        header[4:8] = struct.pack("!I", timestamp & 0xFFFFFFFF)
        header[8:12] = struct.pack("!I", ssrc & 0xFFFFFFFF)
        packet = bytes(header) + chunk
        packets.append(packet)
        sequence = (sequence + 1) & 0xFFFF
        timestamp = (timestamp + len(chunk) // 2) & 0xFFFFFFFF
        offset += len(chunk)
    return packets


def send_audio_udp(pcm: bytes, display_ip: str, *, audio_id: int) -> int:
    ssrc = audio_id & 0xFFFFFFFF
    packets = pcm_to_rtp_packets(pcm, ssrc=ssrc, sequence=audio_id & 0xFFFF)
    control = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    start = {
        "type": "audio_start",
        "message_id": audio_id,
        "audio_id": audio_id,
        "ssrc": ssrc,
        "total_packets": len(packets),
        "crc32": zlib.crc32(pcm) & 0xFFFFFFFF,
    }
    media = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        control.sendto(json.dumps(start).encode("utf-8"), (display_ip, 5008))
        control.settimeout(0.2)
        ready = False
        ready_deadline = time.monotonic() + 3
        while time.monotonic() < ready_deadline:
            try:
                data, _ = control.recvfrom(65535)
                message = json.loads(data)
            except socket.timeout:
                continue
            except (ValueError, UnicodeDecodeError):
                continue
            if message.get("type") == "audio_ready" and message.get("audio_id") == audio_id:
                ready = True
                break
        if not ready:
            raise TimeoutError("Display audio readiness timed out")
        for packet in packets:
            media.sendto(packet, (display_ip, 5006))
            time.sleep(0.035)
        time.sleep(0.15)
        end = {"type": "audio_end", "message_id": audio_id + 1, "audio_id": audio_id, "total_packets": len(packets)}
        control.sendto(json.dumps(end).encode("utf-8"), (display_ip, 5008))
        deadline = time.monotonic() + max(15, len(pcm) / 32000 + 5)
        control.settimeout(1)
        while time.monotonic() < deadline:
            try:
                data, _ = control.recvfrom(65535)
                message = json.loads(data)
            except socket.timeout:
                continue
            except (ValueError, UnicodeDecodeError):
                continue
            if message.get("type") == "audio_ack" and message.get("audio_id") == audio_id:
                print(json.dumps({"audio_ack": message}, ensure_ascii=False), flush=True)
                if message.get("dropped") or message.get("errors") or message.get("played") != len(packets):
                    raise RuntimeError(f"Display audio playback failed: {message}")
                return len(packets)
        raise TimeoutError("Display audio acknowledgement timed out")
    finally:
        control.close()
        media.close()


def main() -> int:
    parser = argparse.ArgumentParser(prog="roost-speech")
    parser.add_argument("--text", default="(自然、语速平缓)小鸟来了，快来看看吧。")
    parser.add_argument("--output", type=Path, default=Path("data/audio/alert.wav"))
    parser.add_argument("--display-ip")
    parser.add_argument("--audio-id", type=int, default=int(time.time()) & 0x7FFFFFFF)
    parser.add_argument("--studio", action="store_true")
    parser.add_argument("--send-wav", type=Path)
    parser.add_argument("--voice-description", default="")
    parser.add_argument("--reference-audio", type=Path)
    parser.add_argument("--reference-text")
    parser.add_argument("--cfg-value", type=float)
    parser.add_argument("--denoise", action="store_true")
    parser.add_argument("--no-normalize", action="store_true")
    args = parser.parse_args()
    if args.send_wav:
        if not args.display_ip:
            parser.error("--send-wav requires --display-ip")
        result = send_wav_to_display(args.send_wav, args.display_ip, audio_id=args.audio_id)
    elif args.studio:
        result = synthesize_studio(
            args.text,
            args.output,
            voice_description=args.voice_description,
            reference_audio=args.reference_audio,
            reference_text=args.reference_text,
            cfg_value=args.cfg_value,
            denoise=args.denoise,
            do_normalize=not args.no_normalize,
        )
    else:
        pcm = synthesize_alert(args.text, args.output)
        packet_count = send_audio_udp(pcm, args.display_ip, audio_id=args.audio_id) if args.display_ip else 0
        result = {
            "output": str(args.output),
            "pcm_bytes": len(pcm),
            "seconds": len(pcm) / 2 / 16000,
            "udp_packets": packet_count,
        }
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
