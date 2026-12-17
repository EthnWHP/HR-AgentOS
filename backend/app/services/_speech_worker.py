"""以独立进程运行 DashScope 同步识别。密钥只从管道接收，标准输出只写逐字稿。"""

import sys
from contextlib import redirect_stdout

from dashscope.audio.asr import Recognition, RecognitionCallback


def recognize(model: str, path: str, key: str, limit: int) -> tuple[int, str]:
    # DashScope 1.25.0 的 Recognition.call 同步模式在返回值中
    # 汇总最终句子，流式中间文本不参与计分，也不把 SDK 的原始错误回传给页面。
    recognition = Recognition(
        model=model, callback=RecognitionCallback(), format="wav", sample_rate=16000, api_key=key
    )
    result = recognition.call(path, diarization_enabled=True)
    if result.status_code != 200:
        if result.status_code in (401, 403) or result.code in ("InvalidApiKey", "AccessDenied"):
            return 4, ""
        if result.status_code == 429:
            return 5, ""
        return 1, ""

    sentences = result.get_sentence()
    if isinstance(sentences, dict):
        sentences = [sentences]
    if not sentences:
        return 0, ""
    if not isinstance(sentences, list):
        return 1, ""

    lines = []
    size = 0
    for item in sentences:
        if not isinstance(item, dict) or item.get("sentence_end") is False:
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        speaker = item.get("speaker_name") or item.get("speaker_id")
        # 说话人 0 也有效。没有标签时保留原句交给面试官校对。
        prefix = f"[说话人{speaker}] " if speaker not in (None, "") else ""
        line = prefix + text.strip()
        size += len(line) + int(bool(lines))
        if size > limit:
            return 3, ""
        lines.append(line)
    return 0, "\n".join(lines)


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        status, transcript = recognize(
            sys.argv[1], sys.argv[2], sys.stdin.read().strip(), int(sys.argv[3])
        )
    if not status:
        sys.stdout.write(transcript)
    sys.exit(status)
