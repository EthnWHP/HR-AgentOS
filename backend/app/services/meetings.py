"""腾讯会议只绑定本人已有的面试。先持久化操作意图，远端返回后按本次标识回写。"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.tencent_meeting import TencentMeeting
from app.core.config import settings
from app.core.errors import AppError
from app.models.interview import Interview
from app.services import interviews


def enabled(owner: UUID) -> bool:
    return bool(
        settings.tencent_meeting_token.strip()
    ) and settings.tencent_meeting_owner_id.strip() == str(owner)


def client(owner: UUID) -> TencentMeeting:
    if not enabled(owner):
        raise AppError(503, "MEETING_DISABLED", "当前用户未配置腾讯会议服务")
    return TencentMeeting(settings.tencent_meeting_token)


def _busy() -> AppError:
    return AppError(409, "MEETING_UNRESOLVED", "上次腾讯会议操作尚未确认，请先同步会议状态")


def _stamp(info: dict, operation: str, state: str, error: str | None = None) -> dict:
    return dict(
        info,
        operation=operation,
        state=state,
        error=error,
        updated_at=datetime.now(UTC).isoformat(),
        operation_id=str(uuid4()),
    )


def _merge(info: dict, result: dict) -> dict:
    if not result.get("meeting_id") or (
        info.get("meeting_id") and result["meeting_id"] != info["meeting_id"]
    ):
        raise AppError(502, "MEETING_UNKNOWN", "无法确认会议归属，请同步后核对")
    return {
        **info,
        **{
            k: result[k]
            for k in ("meeting_id", "meeting_code", "join_url", "status")
            if result.get(k)
        },
    }


async def create(db: AsyncSession, owner: UUID, interview_id: UUID, record: bool) -> Interview:
    row = await interviews.get_interview(db, owner, interview_id, lock=True)
    if row.schedule_status != "scheduled":
        raise AppError(409, "SCHEDULE_REQUIRED", "只可为尚未开始的排期创建会议")
    if row.meeting and (row.meeting.get("meeting_id") or row.meeting["state"] != "failed"):
        raise AppError(409, "MEETING_EXISTS", "已有会议或结果待确认，请同步状态")
    # 主题用于断线后精确找回。无需把候选人身份、职位或简历发送给腾讯。
    row.meeting = {
        "meeting_id": None,
        "meeting_code": None,
        "join_url": None,
        "status": "unknown",
        "subject": f"面试预约 {uuid4().hex[:16]}",
        "record": record,
        "consent_at": datetime.now(UTC).isoformat() if record else None,
    }
    return await _write(db, owner, row, "create")


async def update(db: AsyncSession, owner: UUID, interview_id: UUID, changes: dict) -> Interview:
    row = await interviews.get_interview(db, owner, interview_id, lock=True)
    info = row.meeting or {}
    if info.get("state") in {"pending", "unknown"}:
        raise _busy()
    if not info.get("meeting_id") or changes.keys() == {"candidate_name"}:
        return await interviews.update_interview(db, owner, interview_id, changes)
    if row.schedule_status in {"completed", "cancelled"} or info["status"] in {
        "completed",
        "cancelled",
    }:
        raise AppError(409, "INTERVIEW_CLOSED", "面试已结束或取消，不能更改排期")
    if changes.keys() == {"schedule_status"} and changes["schedule_status"] == "cancelled":
        return await _write(db, owner, row, "cancel")
    if "schedule_status" in changes or "candidate_name" in changes:
        raise AppError(422, "INVALID_INPUT", "已绑定会议，请分开提交改名、改期和取消操作")
    start, end = changes.get("start_at", row.start_at), changes.get("end_at", row.end_at)
    if start <= datetime.now(UTC):
        raise AppError(422, "INVALID_INPUT", "腾讯会议的新开始时间需晚于当前时间")
    await interviews._check_slot(db, owner, row.resume_evaluation_id, start, end, row.id)
    # 外部请求未完成时同时保护旧时段和拟改时段。拒绝后释放新时段，超时后保留至同步。
    row.reserved_start, row.reserved_end = start, end
    return await _write(db, owner, row, "reschedule")


def _in_flight(info: dict) -> bool:
    return info.get("state") == "pending" and datetime.now(UTC) - datetime.fromisoformat(
        info["updated_at"]
    ) < timedelta(seconds=60)


async def delete_bound(
    db: AsyncSession, owner: UUID, interview_id: UUID, mode: str, expected_updated_at: datetime
) -> None:
    """两种删除都以用户看见的详情为准。仅本地删除无需令牌，也不触发同步。"""
    row = await interviews.get_interview(db, owner, interview_id, lock=True)
    info = row.meeting or {}
    if row.updated_at != expected_updated_at or not info:
        raise AppError(409, "INTERVIEW_CHANGED", "面试记录已变化，请刷新后重新确认删除")
    if _in_flight(info):
        raise AppError(409, "MEETING_PENDING", "会议操作仍在处理，请在提交满一分钟后重试")
    if mode == "local_only":
        await db.delete(row)
        await db.commit()
        return
    if mode != "cancel_and_delete":
        raise AppError(422, "INVALID_INPUT", "请选择有效的删除方式")
    if (
        not info.get("meeting_id")
        or info["state"] in {"pending", "unknown"}
        or info["status"] not in {"scheduled", "ongoing"}
    ):
        raise _busy()
    await _write(db, owner, row, "cancel", delete_after_cancel=True)


async def _write(
    db: AsyncSession,
    owner: UUID,
    row: Interview,
    operation: str,
    *,
    delete_after_cancel: bool = False,
) -> Interview:
    service = client(owner)
    info = _stamp(row.meeting, operation, "pending")
    row.meeting = info
    key = row.id
    start, end = row.reserved_start or row.start_at, row.reserved_end or row.end_at
    if delete_after_cancel:
        # 记下本次 pending 写入后的版本，以便识别等待腾讯响应时新保存的评价或材料。
        await interviews._save(db, row)
        pending_version = row.updated_at
    else:
        await db.commit()
    # 此时没有数据库锁或事务。远端即使已成功而本进程退出，下一次也只允许同步。
    failure = None
    result = info
    try:
        if operation == "create":
            remote = await service.create(info["subject"], start, end, info["record"])
            result = _merge(info, remote)
            if result["status"] == "unknown":
                result["status"] = "scheduled"
        elif operation == "cancel":
            await service.cancel(info["meeting_id"])
            result = dict(info, status="cancelled", join_url=None)
        else:
            await service.update(info["meeting_id"], start, end)
    except AppError as exc:
        failure = exc
    row = await interviews.get_interview(db, owner, key, lock=True)
    if (row.meeting or {}).get("operation_id") != info["operation_id"]:
        raise _busy()
    if failure:
        unknown = failure.code == "MEETING_UNKNOWN"
        row.meeting = _stamp(info, operation, "unknown" if unknown else "failed", failure.message)
        if not unknown:
            row.reserved_start = row.reserved_end = None
        await db.commit()
        raise failure
    row.meeting = _stamp(result, operation, "succeeded")
    if operation == "cancel":
        row.cancelled = True
        if delete_after_cancel:
            if row.updated_at != pending_version:
                await interviews._save(db, row)
                raise AppError(
                    409,
                    "INTERVIEW_CHANGED",
                    "腾讯会议已取消，面试内容有更新，已保留记录，请重新确认删除",
                )
            await db.delete(row)
            await db.commit()
            return row
    if operation == "reschedule":
        row.start_at, row.end_at = start, end
    row.reserved_start = row.reserved_end = None
    return await interviews._save(db, row)


async def sync(db: AsyncSession, owner: UUID, interview_id: UUID) -> Interview:
    row = await interviews.get_interview(db, owner, interview_id)
    previous = row.meeting
    if not previous or (not previous.get("meeting_id") and previous["state"] == "failed"):
        raise AppError(409, "MEETING_REQUIRED", "未关联腾讯会议")
    if _in_flight(previous):
        raise _busy()
    service = client(owner)
    await db.rollback()
    # 查询失败不覆盖原写操作及占位，避免把创建超时误改成可重复提交的失败。
    if previous["meeting_id"]:
        remote = await service.get(previous["meeting_id"])
    else:
        remote = await service.find(previous["subject"])
        if not remote or remote.get("subject") != previous["subject"]:
            raise _busy()
    info = _merge(previous, remote)
    row = await interviews.get_interview(db, owner, interview_id, lock=True)
    if row.meeting != previous:
        raise _busy()
    if info["status"] == "cancelled":
        info["join_url"] = None
        row.cancelled = True
    elif row.cancelled:
        # 保留本地取消决定，但必须如实显示云端状态，避免删除仍在使用的关联。
        info["join_url"] = None
        if info["status"] != "completed":
            row.meeting = _stamp(
                info, "sync", "unknown", "本地排期已取消，云端未确认取消，请在腾讯会议核对后再同步"
            )
            return await interviews._save(db, row)
    else:
        start, end = remote.get("start_at"), remote.get("end_at")
        if previous["state"] in ("pending", "unknown"):
            if previous["operation"] == "reschedule" and not (start and end):
                raise _busy()
            if previous["operation"] == "cancel" and info["status"] == "unknown":
                raise _busy()
        if start and end and (start, end) != (row.start_at, row.end_at):
            await interviews._check_slot(db, owner, row.resume_evaluation_id, start, end, row.id)
            row.start_at, row.end_at = start, end
    row.reserved_start = row.reserved_end = None
    row.meeting = _stamp(info, "sync", "succeeded")
    return await interviews._save(db, row)
