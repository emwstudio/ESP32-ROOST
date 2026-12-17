import http.server
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.request
import wave
from pathlib import Path
from unittest.mock import patch

from roost.hamster import analyze_hamster, hamster_alert_text, hamster_observation_from_response
from roost.modelbest import ModelBestError, ModelResponse
from roost.speech import _post_speech, synthesize_alert


def response(**changes):
    value = {
        "present": True,
        "location": "绿色垃圾桶边缘",
        "activity": "climbing",
        "evidence": "黄白相间的仓鼠前爪攀在绿色垃圾桶边缘",
        "uncertainty": "",
    }
    value.update(changes)
    return ModelResponse("MiniCPM-V-4.7-35B-A3B", 1.0, {"choices": [{"message": {"content": json.dumps(value, ensure_ascii=False)}}]})


class HamsterObservationTests(unittest.TestCase):
    def test_actual_climbing_sample_produces_location_and_action(self):
        observation = hamster_observation_from_response(response())
        self.assertTrue(observation.bird_present)
        self.assertEqual(observation.species_zh, "仓鼠")
        self.assertEqual(observation.location, "绿色垃圾桶边缘")
        self.assertEqual(observation.activity, "climbing")
        self.assertEqual(
            hamster_alert_text(observation),
            "电磁波中校，观测到仓鼠在绿色垃圾桶边缘攀爬。目标活动已确认，请留意观察。",
        )

    def test_missing_evidence_and_invalid_activity_do_not_alert(self):
        for changes in (
            {"present": False},
            {"present": None},
            {"evidence": ""},
            {"activity": "dancing"},
        ):
            with self.subTest(changes=changes):
                observation = hamster_observation_from_response(response(**changes))
                self.assertIsNone(hamster_alert_text(observation))

    def test_unknown_activity_does_not_block_presence_alert(self):
        observation = hamster_observation_from_response(response(activity="unknown"))
        self.assertIn("具体动作待确认", hamster_alert_text(observation))

    def test_unknown_location_is_not_invented(self):
        observation = hamster_observation_from_response(response(location="unknown"))
        self.assertIn("视野内攀爬", hamster_alert_text(observation))

    def test_analyze_hamster_uses_actual_video(self):
        client = unittest.mock.Mock()
        client.chat_with_video.return_value = response()
        source = Path("jerry-test.mp4")
        observation = analyze_hamster(client, source)
        self.assertTrue(observation.bird_present)
        prompt = client.chat_with_video.call_args.args[0]
        self.assertIn("仓鼠", prompt)
        self.assertIn("容器边缘", prompt)
        self.assertEqual(client.chat_with_video.call_args.args[1], source)


class HamsterSpeechTests(unittest.TestCase):
    def test_reference_audio_and_transcript_are_used_for_moss(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference = root / "MOSS.wav"
            reference.write_bytes(b"RIFF-test-WAVE")
            with patch("roost.speech.synthesize_studio", side_effect=lambda text, output, **kwargs: output.write_bytes(b"stub")) as studio, patch("roost.speech._extract_wav_pcm", return_value=b"\x01\x00" * 16), patch("roost.speech._resample_16k", return_value=b"\x01\x00" * 16):
                pcm = synthesize_alert("测试仓鼠提示", root / "alert.wav", reference_audio=reference, reference_text="参考逐字稿")
            self.assertEqual(pcm, b"\x01\x00" * 16)
            self.assertEqual(studio.call_args.kwargs["reference_audio"], reference)
            self.assertEqual(studio.call_args.kwargs["reference_text"], "参考逐字稿")
            with wave.open(str(root / "alert.wav"), "rb") as wav:
                self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getsampwidth()), (1, 16000, 2))

    def test_moss_default_timeout_covers_observed_generation_latency(self):
        content = io.BytesIO()
        with wave.open(content, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(48000)
            wav.writeframes(b"\x01\x00" * 4800)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference = root / "MOSS.wav"
            reference.write_bytes(b"RIFF-test-WAVE")
            with patch("roost.speech._post_speech", return_value=(content.getvalue(), {})) as post:
                synthesize_alert(
                    "测试仓鼠提示", root / "alert.wav",
                    reference_audio=reference, reference_text="参考逐字稿",
                )
        self.assertEqual(post.call_args.args[2], 600)

    def test_missing_moss_reference_fails_before_api(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch("roost.speech.synthesize_studio") as studio:
                with self.assertRaises(FileNotFoundError):
                    synthesize_alert(
                        "测试", Path(temporary) / "alert.wav",
                        reference_audio=Path(temporary) / "missing.wav", reference_text="参考",
                    )
            studio.assert_not_called()

    def test_default_alert_keeps_original_voice_path(self):
        with tempfile.TemporaryDirectory() as temporary, patch("roost.speech._post_speech", return_value=(b"", {})) as post, patch("roost.speech.synthesize_studio") as studio, patch("roost.speech._extract_wav_pcm", return_value=b"\x00\x00"), patch("roost.speech._resample_16k", return_value=b"\x00\x00"): 
            synthesize_alert("普通提示", Path(temporary) / "alert.wav")
        post.assert_called_once()
        studio.assert_not_called()


class SpeechTimeoutTests(unittest.TestCase):
    def test_audio_stream_cannot_wait_indefinitely(self):
        closed = threading.Event()

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def close(self):
                closed.set()

            def __iter__(self):
                def blocked():
                    if closed.wait(0.2):
                        raise OSError("closed")
                    return
                    yield b""
                return blocked()

        with patch("roost.speech.DIRECT_OPENER.open", return_value=Response()):
            with self.assertRaises(ModelBestError) as error:
                _post_speech("test-key", "测试", 0.05)
        self.assertIn("timed out", str(error.exception))

    def test_timeout_interrupts_a_real_stalled_socket(self):
        class StalledResponse(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", "100")
                self.end_headers()
                self.wfile.flush()
                time.sleep(2)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), StalledResponse)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            response = urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}", timeout=3)
            response.fp.raw._sock.settimeout(None)
            started = time.monotonic()
            with patch("roost.speech.DIRECT_OPENER.open", return_value=response):
                with self.assertRaises(ModelBestError) as error:
                    _post_speech("test-key", "测试", 0.1)
            self.assertEqual(error.exception.kind, "connection_error")
            self.assertLess(time.monotonic() - started, 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
