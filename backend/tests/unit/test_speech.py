"""音频处理与 DashScope 转写契约，常规回归不调用云端。"""

import sys
import wave
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import UploadFile

from app.core.errors import AppError
from app.services import _speech_worker as worker
from app.services import speech


def upload(name="录音.webm", data=b"media", size=None):
    return UploadFile(BytesIO(data), filename=name, size=size)


def wav_bytes(frames):
    fp = BytesIO()
    with wave.open(fp, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x01\x00" * frames)
    return fp.getvalue()


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(speech.shutil, "which", lambda _: "ffmpeg")
    monkeypatch.setattr(speech.settings, "dashscope_asr_model", "paraformer-realtime-v2")
    monkeypatch.setattr(speech.settings, "dashscope_asr_api_key", "fake-asr-key")
    return speech.settings.dashscope_asr_model


async def test_configuration(monkeypatch, model):
    assert speech.available()
    assert "fake-asr-key" not in repr(speech.settings)
    monkeypatch.setattr(speech.settings, "dashscope_asr_api_key", "")
    assert not speech.available()
    with pytest.raises(AppError) as exc:
        await speech.transcribe(upload())
    assert exc.value.status == 503 and exc.value.code == "ASR_UNAVAILABLE"
    monkeypatch.setattr(speech.settings, "dashscope_asr_api_key", "fake-asr-key")
    monkeypatch.setattr(speech.settings, "dashscope_asr_model", "")
    assert not speech.available()
    monkeypatch.setattr(speech.settings, "dashscope_asr_model", model)
    monkeypatch.setattr(speech.shutil, "which", lambda _: None)
    assert not speech.available()


@pytest.mark.parametrize(
    "file,reason",
    [
        (upload(name="报告.txt"), "UNSUPPORTED_FILE_TYPE"),
        (upload(size=speech.MAX_BYTES + 1), "UPLOAD_TOO_LARGE"),
        (upload(data=b"x" * 9), "UPLOAD_TOO_LARGE"),
        (upload(data=b""), "MEDIA_UNREADABLE"),
    ],
)
async def test_bad_upload(model, monkeypatch, file, reason):
    monkeypatch.setattr(speech, "MAX_BYTES", 8)
    with pytest.raises(AppError) as exc:
        await speech.transcribe(file)
    assert exc.value.code == reason


async def test_transcription_only_sends_wav_and_cleans_media(monkeypatch, model):
    calls = []
    wav = wav_bytes(16000)
    text = "如何定义退款率\n我先汇总退款金额"

    async def run(cmd, seconds, *, key=None):
        calls.append(seconds)
        if cmd[0] == "ffmpeg":
            assert key is None
            assert cmd[cmd.index("-protocol_whitelist") + 1] == "file"
            assert "hls" not in cmd[cmd.index("-format_whitelist") + 1]
            assert cmd[cmd.index("-ar") + 1] == "16000"
            assert cmd[cmd.index("-ac") + 1] == "1"
            assert "原件" not in " ".join(cmd)
            assert Path(cmd[cmd.index("-i") + 1]).read_bytes() == b"media"
            Path(cmd[-1]).write_bytes(wav)
            return 0, b""
        assert cmd[0] == sys.executable and "-I" in cmd
        assert model in cmd and key == b"fake-asr-key"
        assert "fake-asr-key" not in " ".join(cmd)
        path = Path(cmd[-2])
        assert path.read_bytes() == wav and not path.with_name("source").exists()
        calls.append(path.parent)
        return 0, text.encode()

    monkeypatch.setattr(speech, "_run", run)
    name, result = await speech.transcribe(upload(name=r"..\原件?.MP4"))
    assert name == "原件_.MP4" and result == text
    assert calls[:2] == [120, 1800]
    assert not calls[-1].exists()


@pytest.mark.parametrize(
    "frames,returncode,output,error",
    [
        (None, 1, b"private decoder failure", "MEDIA_UNREADABLE"),
        (None, 0, b"", "MEDIA_UNREADABLE"),
        (0, 0, b"", "MEDIA_UNREADABLE"),
        (16001, 0, b"", "MEDIA_TOO_LONG"),
        (1, 0, b"  ", "NO_SPEECH"),
        (1, 1, b"private model failure", "ASR_FAILED"),
        (1, 3, b"private result", "MATERIAL_TOO_LONG"),
        (1, 4, b"private result", "ASR_AUTH"),
        (1, 5, b"private result", "ASR_LIMIT"),
        (1, 0, b"\xff", "ASR_UNAVAILABLE"),
    ],
)
async def test_failures_are_sanitized_and_purged(
    monkeypatch, model, frames, returncode, output, error
):
    dirs = []

    async def run(command, seconds, *, key=None):
        if command[0] == "ffmpeg":
            path = Path(command[-1])
            dirs.append(path.parent)
            if frames is not None:
                path.write_bytes(wav_bytes(frames))
                return 0, b""
        return returncode, output

    monkeypatch.setattr(speech, "_run", run)
    monkeypatch.setattr(speech, "MAX_SECONDS", 1)
    with pytest.raises(AppError) as exc:
        await speech.transcribe(upload())
    assert exc.value.code == error and "private" not in str(exc.value)
    assert not dirs[0].exists() and not speech._BUSY.locked()


async def test_busy_does_not_launch_another_asr():
    async with speech._BUSY:
        with pytest.raises(AppError) as exc:
            await speech.transcribe(upload())
        assert exc.value.status == 429 and exc.value.code == "ASR_BUSY"


async def test_worker_key_only_in_stdin(monkeypatch):
    monkeypatch.setenv("TEST_ONLY_CREDENTIAL", "private")
    monkeypatch.setenv("TENCENT_MEETING_TOKEN", "unrelated")
    cmd = [
        sys.executable,
        "-I",
        "-c",
        "import os,sys;print(os.getenv('TENCENT_MEETING_TOKEN'),os.getenv('TEST_ONLY_CREDENTIAL'),sys.stdin.read())",
    ]
    status, output = await speech._run(cmd, 5, key=b"fake")
    assert status == 0 and output.strip() == b"None None fake"


async def test_timeout_terminates_process():
    with pytest.raises(AppError) as exc:
        await speech._run([sys.executable, "-I", "-c", "import time;time.sleep(10)"], 0.02)
    assert exc.value.status == 504 and exc.value.code == "ASR_TIMEOUT"


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (
            200,
            [
                {"speaker_id": 0, "text": " 复购率 "},
                {"speaker_id": 1, "text": "回答"},
                {"text": "中间结果", "sentence_end": False},
                {"text": ""},
                None,
            ],
            (0, "[说话人0] 复购率\n[说话人1] 回答"),
        ),
        (200, {"speaker_name": "A", "text": "你好"}, (0, "[说话人A] 你好")),
        (200, {"text": "未分角色"}, (0, "未分角色")),
        (200, {"text": "x" * 100}, (3, "")),
        (200, None, (0, "")),
        (200, "error", (1, "")),
        (401, None, (4, "")),
        (403, None, (4, "")),
        (429, None, (5, "")),
        (500, "PRIVATE", (1, "")),
    ],
)
def test_synchronous_recognition(monkeypatch, status, body, expected):
    class Recognition:
        def __init__(self, **kwargs):
            assert kwargs["api_key"] == "fake-key"
            assert kwargs["model"] == "paraformer-realtime-v2"
            assert kwargs["format"] == "wav" and kwargs["sample_rate"] == 16000

        def call(self, path, **kwargs):
            assert path == "test.wav" and kwargs == {"diarization_enabled": True}
            return SimpleNamespace(status_code=status, code="unknown", get_sentence=lambda: body)

    monkeypatch.setattr(worker, "Recognition", Recognition)
    assert worker.recognize("paraformer-realtime-v2", "test.wav", "fake-key", 40) == expected
