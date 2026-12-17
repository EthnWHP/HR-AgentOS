"""服务端生成唯一的确认卡，页面只能修改已声明的字段。"""

import json
from hashlib import sha256
from uuid import UUID

from app.core.errors import AppError


def field(name, label, kind="text", *, required=True, options=None, placeholder=""):
    data = {"name": name, "label": label, "kind": kind, "required": required}
    if options is not None:
        data["options"] = options
    if placeholder:
        data["placeholder"] = placeholder
    return data


def make_card(intent, title, description, fields, values, private=None):
    return {
        "type": intent,
        "title": title,
        "description": description,
        "fields": fields,
        "values": values,
        "missing_fields": missing(fields, values),
        "_private": private or {},
    }


def identify(card: dict, message_id: UUID) -> dict:
    # 对签发时的内容与轮次求摘要。补填沿用同一份确认，另起同样需求属于新的一份。
    body = json.dumps(card, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return {**card, "digest": sha256(message_id.bytes + body.encode()).hexdigest()}


def public(card: dict) -> dict:
    return {
        k: card[k]
        for k in ("type", "digest", "title", "description", "fields", "values", "missing_fields")
    }


def missing(fields, values):
    return [f["name"] for f in fields if f["required"] and not values.get(f["name"])]


def merge(card: dict, changes: dict, *, submit=False, file=None) -> dict:
    fields = {f["name"]: f for f in card["fields"]}
    if changes.keys() - fields.keys() or ("file" not in fields and file is not None):
        raise AppError(422, "INVALID_INPUT", "确认内容包含未声明的字段")
    values = card["values"].copy()
    for name, value in changes.items():
        f = fields[name]
        kind = f["kind"]
        choices = {o["value"] for o in f.get("options", [])}
        valid = False
        if kind == "file":
            if value in (None, ""):
                continue
        elif kind == "multiselect":
            valid = (
                isinstance(value, list)
                and len(value) <= len(choices)
                and all(isinstance(v, str) and v in choices for v in value)
                and len(set(value)) == len(value)
            )
        elif kind == "number":
            valid = value in (None, "") or type(value) is int and abs(value) <= 1000000
        elif value is None:
            valid = True
        elif isinstance(value, str):
            value = value.strip()
            valid = len(value) <= (10000 if kind == "textarea" else 200) and "\x00" not in value
            if kind == "select":
                valid = valid and (not value or value in choices)
        if not valid:
            raise AppError(
                422, "INVALID_INPUT", f"请检查「{f['label']}」的格式", {"fields": [name]}
            )
        values[name] = value
    blanks = missing(card["fields"], values)
    if submit:
        if file is not None and "file" in blanks:
            blanks.remove("file")
        if blanks:
            labels = "、".join(fields[k]["label"] for k in blanks)
            raise AppError(422, "MISSING_FIELDS", f"请补全{labels}", {"fields": blanks})
    return {**card, "values": values, "missing_fields": blanks}
