import base64
import io
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, call, patch

from roost.speech import build_speech_payload, send_audio_udp, send_wav_to_display, synthesize_studio


def wav_bytes(*, frames=480, rate=48000):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x01\x00" * frames)
    return output.getvalue()


class SpeechPayloadTests(unittest.TestCase):
    def test_default_payload_preserves_existing_request(self):
        payload = build_speech_payload("小鸟来了")
        self.assertEqual(payload["model"], "VoxCPM2")
        self.assertEqual(payload["input"], "小鸟来了")
        self.assertEqual(payload["voice"], "default")
        self.assertEqual(payload["response_format"], "wav")
        self.assertTrue(payload["stream"])
        self.assertTrue(payload["do_normalize"])
        self.assertFalse(payload["denoise"])
        self.assertNotIn("cfg_value", payload)
        self.assertNotIn("ref_audio", payload)

    def test_voice_design_uses_official_text_prefix(self):
        payload = build_speech_payload("小鸟来了", voice_description="清亮、亲切、语速平缓")
        self.assertEqual(payload["input"], "(清亮、亲切、语速平缓)小鸟来了")

    def test_reference_audio_and_transcript_use_official_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            reference = Path(temporary) / "voice.wav"
            content = wav_bytes()
            reference.write_bytes(content)
            payload = build_speech_payload(
                "欢迎来到阳台",
                reference_audio=reference,
                reference_text="这是参考录音。",
                cfg_value=2.0,
                denoise=True,
            )
        self.assertEqual(
            payload["ref_audio"],
            "data:audio/wav;base64," + base64.b64encode(content).decode("ascii"),
        )
        self.assertEqual(payload["ref_text"], "这是参考录音。")
        self.assertEqual(payload["cfg_value"], 2.0)
        self.assertTrue(payload["denoise"])

    def test_blank_transcript_is_omitted_for_normal_cloning(self):
        with tempfile.TemporaryDirectory() as temporary:
            reference = Path(temporary) / "voice.wav"
            reference.write_bytes(wav_bytes())
            payload = build_speech_payload("你好", reference_audio=reference, reference_text="  ")
        self.assertIn("ref_audio", payload)
        self.assertNotIn("ref_text", payload)

    def test_transcript_without_reference_audio_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "ref_text"):
            build_speech_payload("你好", reference_text="文字稿")

    def test_blank_input_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "input"):
            build_speech_payload("  ")

    def test_non_wav_reference_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            reference = Path(temporary) / "voice.mp3"
            reference.write_bytes(b"not a wav")
            with self.assertRaisesRegex(ValueError, "WAV"):
                build_speech_payload("你好", reference_audio=reference)

    def test_reference_over_five_mib_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            reference = Path(temporary) / "voice.wav"
            reference.write_bytes(b"RIFF" + b"\0" * (5 * 1024 * 1024 + 1))
            with self.assertRaisesRegex(ValueError, "5 MiB"):
                build_speech_payload("你好", reference_audio=reference)


class SpeechStudioTests(unittest.TestCase):
    def test_studio_writes_original_wav_and_reports_metadata(self):
        content = wav_bytes(frames=4800)
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "preview.wav"
            with patch("roost.speech._post_speech", return_value=(content, {"usage": {"x": 1}})) as post:
                result = synthesize_studio("测试", output, api_key="test-key")
            self.assertEqual(output.read_bytes(), content)
            self.assertEqual(result["sample_rate"], 48000)
            self.assertAlmostEqual(result["seconds"], 0.1)
            self.assertEqual(result["usage"], {"x": 1})
            self.assertEqual(post.call_args.args[1], "测试")

    def test_streaming_wav_placeholders_are_finalized_using_actual_pcm(self):
        content = bytearray(wav_bytes(frames=4800))
        content[4:8] = b"\xff\xff\xff\xff"
        content[40:44] = b"\xff\xff\xff\xff"
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "preview.wav"
            with patch("roost.speech._post_speech", return_value=(bytes(content), {})):
                result = synthesize_studio("测试", output, api_key="test-key")
            self.assertAlmostEqual(result["seconds"], 0.1)
            with wave.open(str(output), "rb") as wav:
                self.assertEqual(wav.getnframes(), 4800)
            saved = output.read_bytes()
            self.assertNotEqual(int.from_bytes(saved[4:8], "little"), 0xFFFFFFFF)
            self.assertNotEqual(int.from_bytes(saved[40:44], "little"), 0xFFFFFFFF)

    def test_send_existing_wav_does_not_call_synthesis(self):
        content = wav_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "preview.wav"
            source.write_bytes(content)
            with patch("roost.speech._post_speech") as post, \
                 patch("roost.speech._resample_16k", return_value=b"pcm") as resample, \
                 patch("roost.speech.send_audio_udp", return_value=3) as send:
                result = send_wav_to_display(source, "192.168.2.34", audio_id=42)
        post.assert_not_called()
        resample.assert_called_once()
        self.assertEqual(send.call_args.kwargs["audio_id"], 42)
        self.assertEqual(result["udp_packets"], 3)


class SpeechNetworkTests(unittest.TestCase):
    def test_final_audio_packet_settles_before_end_message(self):
        control = Mock()
        media = Mock()
        control.recvfrom.side_effect = [
            (b'{"type":"audio_ready","audio_id":42}', ("192.168.2.34", 5008)),
            (b'{"type":"audio_ack","audio_id":42,"received":1,"played":1,"dropped":0,"errors":0}', ("192.168.2.34", 5008)),
        ]
        with patch("roost.speech.socket.socket", side_effect=[control, media]), \
             patch("roost.speech.time.monotonic", return_value=0.0), \
             patch("roost.speech.time.sleep") as sleep:
            packets = send_audio_udp(b"\x00\x00" * 600, "192.168.2.34", audio_id=42)
        self.assertEqual(packets, 1)
        self.assertEqual(sleep.call_args_list, [call(0.035), call(0.15)])


if __name__ == "__main__":
    unittest.main()
