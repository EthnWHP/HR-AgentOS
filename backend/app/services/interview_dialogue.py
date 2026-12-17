"""从有说话人标记的文字中保留原话、轮号与问答边界。"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Turn:
    index: int
    speaker: str
    text: str


_TIME = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?"
_LEADING_TIME = re.compile(rf"^(?:[\[【（(]\s*{_TIME}\s*[\]】）)]\s*|{_TIME}\s+)")
_META = re.compile(
    r"^([#]+ |[-=_*~]{3,}$|[\[(（【](音乐|掌声|笑声|静音|音频测试|无声|空白)[\])）】]$"
    r"|\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?\s+\d{1,2}:\d{2}"
    r"|(?:会议主题|会议时间|会议号|会议密码|主持人|参会人|参会成员|录制文件|转写文件|智能纪要)\s*[：:])"
)
_LABEL = r"[\w·.\- ]{1,32}?(?:[（(][\w·.\- ]{1,20}[）)])?"
_TIMED = re.compile(
    rf"^({_LABEL})(?:\s*[（(]{_TIME}[）)]|\s+(?:\d{{4}}-\d{{1,2}}-\d{{1,2}}\s+)?{_TIME})"
    r"\s*(?:[:：]\s*(.*)|$)"
)
_BRACKET = re.compile(rf"^[\[【]({_LABEL})[\]】]\s*[:：]?\s*(.*)$")
_PLAIN = re.compile(rf"^({_LABEL})\s*[:：]\s*(.*)$")
_CANDIDATE = re.compile(
    r"(?:候选人|面试者|应聘者|求职者|candidate|applicant)(?:[（(].+[）)]|\d+)?|答|回答|answer|a"
)
_ROLE = re.compile(r"^(?:面试官|考官|hr|interviewer|说话人|说话者|speaker|问|问题|question|q)\w*$")


def _key(name: str) -> str:
    return "".join(name.split()).casefold()


def parse_turns(text: str) -> list[Turn]:
    # 腾讯会议导出可能是独立的「姓名 日期 时间」一行，正文在下一行。
    rows = []
    labels = {}
    roster = set()
    timed = set()
    for raw in text.splitlines():
        line = _LEADING_TIME.sub("", raw.strip()).strip()
        if not line or _META.match(line):
            continue
        probe = re.sub(r"^[-*] +", "", line)
        if probe.startswith("**") and "**" in probe[2:]:
            probe = probe[2:].replace("**", "", 1)
        strong = _TIMED.match(probe) or _BRACKET.match(probe)
        header = strong or _PLAIN.match(probe)
        if header and re.search(r"[^\W\d_]", header[1]):
            name = header[1].strip()
            key = _key(name)
            name = labels.setdefault(key, name)
            if strong:
                timed.add(key)
            if strong or _CANDIDATE.fullmatch(key) or _ROLE.fullmatch(key):
                roster.add(key)
            rows.append((name, header[2] or "", line))
        else:
            rows.append(("", line, line))

    turns = []
    speaker = ""
    lines: list[str] = []
    # 仅面试官有角色前缀、候选人使用真实姓名时，不能丢弃候选人标签。
    known = len(timed) >= 2 or any(_CANDIDATE.fullmatch(key) for key in roster)
    for name, body, raw in rows:
        # 已识别双方的强格式时，避免把正文中的「原因：…」当成新说话人。
        if name and known and len(roster) >= 2 and _key(name) not in roster:
            name, body = "", raw
        if name and _key(name) != _key(speaker):
            if lines:
                turns.append(Turn(len(turns) + 1, speaker, "\n".join(lines)))
            speaker, lines = name, []
        if speaker and body:
            lines.append(body)
    if lines:
        turns.append(Turn(len(turns) + 1, speaker, "\n".join(lines)))
    return turns


def resolve_candidate(turns: list[Turn], candidate_name: str) -> str | None:
    """只接受稿中已有且可唯一对应的标签，姓名近似不作为自动配对依据。"""
    labels = {_key(turn.speaker): turn.speaker for turn in turns}
    target = _key(candidate_name or "")
    if target in labels:
        return labels[target]
    if len(target) >= 2:
        named = [label for key, label in labels.items() if target in key]
        if len(named) == 1:
            return named[0]
    roles = [label for key, label in labels.items() if _CANDIDATE.fullmatch(key)]
    return roles[0] if len(roles) == 1 else None


def pair_turns(turns: list[Turn], candidate: str) -> list[dict]:
    """相邻面试官发言合成提问块。忽略候选人开场自述，保留末尾未回应的问题。"""
    if not candidate or not any(turn.speaker == candidate for turn in turns):
        return []
    pairs = []
    pending: list[Turn] = []
    for turn in [*turns, None]:
        if turn is not None and turn.speaker != candidate:
            pending.append(turn)
        elif pending:
            pairs.append(
                {
                    "index": len(pairs) + 1,
                    "question": "\n".join(item.text for item in pending),
                    "answer": turn.text if turn else "",
                    "question_turns": [item.index for item in pending],
                    "answer_turns": [turn.index] if turn else [],
                    "answer_speaker": turn.speaker if turn else "",
                }
            )
            pending = []
    return pairs
