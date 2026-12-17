"""显式付费验收补充项。使用合成音频和问题，只生成邮件草稿，不发送。"""

import asyncio
import hashlib
import os
import subprocess
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import UploadFile

from app.agent import email_skill, routing
from app.core.config import settings
from app.services import intent, speech

pytestmark = pytest.mark.skipif(os.getenv("LIVE_MODELS") != "1", reason="需显式启用百炼真实调用")


async def test_chat_and_routing():
    assert settings.knowledge_mode == "live" and settings.llm_api_key
    route = await routing._model_route("帮我生成一份数据分析师的职位描述和评分标准", [], None)
    assert route == "jd"
    page = await intent._classify("我想上传一份候选人简历进行筛选和打分")
    assert page == "resume_screening"
    text = "".join([part async for part in routing.chat("请用一句话说明结构化面试的好处。", [])])
    assert "面试" in text and "<think>" not in text
    print(settings.llm_model, route, page, "chat chars", len(text))


async def test_draft_only():
    assert settings.knowledge_mode == "live" and settings.llm_api_key
    draft = await email_skill._generate("请起草一封数据分析师面试邀请邮件，时间待定，请对方回复。")
    assert "面试" in draft.subject + draft.body and "回复" in draft.body
    print(settings.llm_model, "draft chars", len(draft.body))


async def test_sample_audio(tmp_path):
    path = os.getenv("SYNTHETIC_INTERVIEW_MP3")
    if not path:
        pytest.skip("未指定已获授权的合成测试录音")
    original = Path(path).read_bytes()
    assert hashlib.sha256(original).hexdigest() == os.environ["SYNTHETIC_INTERVIEW_SHA256"]
    assert speech.available()
    # 写到可寻址文件，确保 WAV 文件头含准确的音频长度。
    sample = tmp_path / "sample.wav"
    await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-t",
            "15",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(sample),
        ],
        input=original,
        check=True,
    )
    audio = sample.read_bytes()
    _, text = await speech.transcribe(
        UploadFile(BytesIO(audio), filename="sample.wav", size=len(audio))
    )
    assert "数据分析" in text and "指标" in text
    print(settings.dashscope_asr_model, "15s, transcript chars", len(text))
