"""FFmpeg 提取音轨，DashScope 语音转写。仅向上层返回可校对的文本，不持久化音视频。"""

import asyncio
import os
import shutil
import sys
import wave
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from uuid import UUID

from fastapi import UploadFile

from app.core.config import settings
from app.core.errors import AppError
from app.services.resume_files import MAX_CHARS, _safe_name

MAX_BYTES = 100 * 1024 * 1024
MAX_SECONDS = 60 * 60
_EXTENSIONS = {
    ".wav",
    ".mp3",
    ".m4a",
    ".aac",
    ".flac",
    ".ogg",
    ".opus",
    ".amr",
    ".wma",
    ".mp4",
    ".mov",
    ".avi",
    ".mkv",
    ".webm",
    ".flv",
    ".m4v",
}
# 禁用网络协议与播放列表、拼接等会打开其他文件的解复用器。
_FORMATS = "wav,mp3,mov,mp4,m4a,3gp,3g2,mj2,aac,flac,ogg,amr,asf,avi,matroska,webm,flv"
_BUSY = asyncio.Lock()
_WORKER = Path(__file__).with_name("_speech_worker.py")


def authorized(owner: UUID) -> bool:
    allowed = settings.dashscope_asr_owner_id.strip()
    return not allowed or allowed == str(owner)


def available() -> bool:
    return bool(
        settings.dashscope_asr_api_key
        and settings.dashscope_asr_model.strip()
        and shutil.which("ffmpeg")
    )


def enabled(owner: UUID) -> bool:
    return authorized(owner) and available()


async def _run(command: list[str], seconds: int, *, key: bytes | None = None) -> tuple[int, bytes]:
    # 限制子进程环境，避免把登录密钥、会议令牌和第三方凭据带到转写进程。
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TMPDIR") if k in os.environ}
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE if key else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=env,
    )
    try:
        async with asyncio.timeout(seconds):
            output, _ = await process.communicate(key)
        return process.returncode, output
    except TimeoutError:
        raise AppError(504, "ASR_TIMEOUT", "音频处理或云端识别超时，请拆分音视频再试") from None
    finally:
        # 超时或请求任务被取消时，结束实际推理，防止旧进程继续消耗资源。
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            # 同时耗尽管道缓冲区，避免在子进程已写入大段文本后阻塞。
            await process.communicate()


def _too_large() -> AppError:
    return AppError(413, "UPLOAD_TOO_LARGE", "音视频不能超过 100 MiB")


def _unreadable() -> AppError:
    return AppError(422, "MEDIA_UNREADABLE", "无法读取音轨，请上传包含清晰语音的音视频文件")


async def _decode(file: UploadFile, ffmpeg: str, wav: Path):
    # 保留可寻址的本地输入，兼容索引在文件尾部的 MP4。路径不采用上传文件名。
    source = wav.with_name("source")
    with source.open("xb") as dest:
        while chunk := await file.read(1024 * 1024):
            if dest.tell() + len(chunk) > MAX_BYTES:
                raise _too_large()
            dest.write(chunk)
        if dest.tell() == 0:
            raise _unreadable()
    # 多取一秒用于判定超限，不把截断的录音误报为完整逐字稿。
    code, _ = await _run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            _FORMATS,
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            "-t",
            str(MAX_SECONDS + 1),
            "-fs",
            str((MAX_SECONDS + 2) * 32000),
            str(wav),
        ],
        120,
    )
    source.unlink()
    if code:
        raise _unreadable()
    try:
        with wave.open(str(wav)) as audio:
            frames = audio.getnframes()
    except (wave.Error, EOFError, FileNotFoundError):
        raise _unreadable() from None
    if not frames:
        raise _unreadable()
    if frames > MAX_SECONDS * 16000:
        raise AppError(422, "MEDIA_TOO_LONG", "音轨超过 60 分钟，请拆分后上传")


async def transcribe(file: UploadFile) -> tuple[str, str]:
    """每进程只处理一份转写。FFmpeg 和云端 SDK 均在有时间限制的独立进程内运行。"""
    filename = file.filename or ""
    if PureWindowsPath(filename).suffix.lower() not in _EXTENSIONS:
        raise AppError(422, "UNSUPPORTED_FILE_TYPE", "请选择支持的音视频格式")
    if file.size is not None and file.size > MAX_BYTES:
        raise _too_large()
    if _BUSY.locked():
        raise AppError(429, "ASR_BUSY", "正在处理另一份录音，请稍后再试")
    async with _BUSY:
        ffmpeg = shutil.which("ffmpeg")
        model = settings.dashscope_asr_model.strip()
        key = settings.dashscope_asr_api_key
        if not key:
            raise AppError(503, "ASR_UNAVAILABLE", "请配置 DASHSCOPE_ASR_API_KEY")
        if not ffmpeg or not model:
            raise AppError(
                503, "ASR_UNAVAILABLE", "请先安装 FFmpeg 并配置阿里云 DashScope 语音识别"
            )
        try:
            with TemporaryDirectory(prefix="hr-speech-") as folder:
                wav = Path(folder) / "voice.wav"
                await _decode(file, ffmpeg, wav)
                code, output = await _run(
                    [
                        sys.executable,
                        "-I",
                        "-X",
                        "utf8",
                        str(_WORKER),
                        model,
                        str(wav),
                        str(MAX_CHARS),
                    ],
                    1800,
                    key=key.encode(),
                )
                text = output.decode().strip()
        except (OSError, UnicodeError):
            raise AppError(503, "ASR_UNAVAILABLE", "音频转写服务暂时不可用，请稍后重试") from None
    if code == 3 or len(text) > MAX_CHARS:
        raise AppError(422, "MATERIAL_TOO_LONG", "转写正文超过 50,000 字，请拆分后上传")
    if code == 4:
        raise AppError(
            502, "ASR_AUTH", "DashScope 鉴权失败，请检查 DASHSCOPE_ASR_API_KEY 和语音模型权限"
        )
    if code == 5:
        raise AppError(429, "ASR_LIMIT", "DashScope 请求受限，请检查额度或稍后重试")
    if code:
        raise AppError(502, "ASR_FAILED", "DashScope 转写失败，请检查网络和模型，或上传文字稿")
    if not text or "\x00" in text:
        raise AppError(422, "NO_SPEECH", "未识别到有效语音，请检查录音内容")
    return _safe_name(filename), text
