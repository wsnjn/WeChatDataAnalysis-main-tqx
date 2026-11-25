"""把聊天消息的修改真正写回微信数据库（不是只读演示）。

设计上分成「预检 / 写入 / 回滚 / 备份列表」四个端点：
  * 预检永远安全，只读；
  * 写入必须 `confirm=true`，且微信必须已完全退出；
  * 写入前自动备份、写入后自动复查，复查不过自动回滚；
  * 回滚按钮用最近一次备份把库恢复回去。
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..path_fix import PathFixRoute
from ..logging_config import get_logger
from .. import wechat_db_write as wdb

router = APIRouter(route_class=PathFixRoute)
logger = get_logger(__name__)


class EditItem(BaseModel):
    table: str = Field(..., description="消息表名，形如 Msg_<32位十六进制>")
    local_id: int = Field(..., description="消息在该表里的 local_id")
    content: Optional[str] = Field(
        None,
        description="新的消息文本；传 null 表示只改时间、原样保留载荷（表情/图片/通话用这个）",
    )
    create_time: Optional[int] = Field(None, description="新的时间戳（秒）；不传则用当前时间")
    adjust_sort: bool = Field(False, description="是否同步把 sort_seq 改成 create_time*1000+local_id")
    call_duration: Optional[int] = Field(
        None,
        description="通话时长（秒）；只对通话消息有效，传入会重写载荷里的 <duration> 和气泡文案",
    )


class ApplyRequest(BaseModel):
    account: Optional[str] = None
    edits: list[EditItem] = Field(default_factory=list)
    confirm: bool = Field(False, description="必须为 true，表示用户已确认退微信并允许写回")


class AutoApplyRequest(ApplyRequest):
    restart_wechat: bool = Field(
        True,
        description="写完后自动把微信重新启动（写之前会自动关掉微信）",
    )


@router.post(
    "/api/chat/edit/auto_apply",
    summary="一键写库：自动退出微信 → 写回 → 自动重新启动微信",
)
async def edit_auto_apply(payload: AutoApplyRequest):
    if not payload.confirm:
        raise HTTPException(status_code=400, detail={"code": "need_confirm", "message": "需要 confirm=true"})
    try:
        return await asyncio.to_thread(
            wdb.run_with_wechat_closed,
            wdb.apply_edits,
            payload.account,
            [item.model_dump() for item in payload.edits],
            restart=payload.restart_wechat,
            confirm=True,
            allow_wechat_running=True,
        )
    except wdb.EditBlocked as exc:
        raise _blocked(exc) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[edit] 一键写库失败")
        raise HTTPException(status_code=500, detail={"code": "auto_apply_failed", "message": str(exc)}) from exc


class RollbackRequest(BaseModel):
    account: Optional[str] = None


class SendRequest(BaseModel):
    account: Optional[str] = None
    username: str = Field(..., description="会话 username（好友 wxid / 群 id / filehelper 等）")
    content: str = Field(..., description="要补录的文本")
    as_sender: str = Field("me", description="me=记成我发的；peer=记成对方发的")
    sender_username: str = Field("", description="群聊里「对方发的」要指定是哪个群成员")
    confirm: bool = Field(False, description="必须为 true，表示用户已确认退微信并允许写入")


def _blocked(exc: Exception) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": "edit_blocked", "message": str(exc)})


@router.get("/api/chat/edit/preflight", summary="写回微信数据库前的预检（只读）")
async def edit_preflight(account: Optional[str] = Query(None)):
    try:
        return await asyncio.to_thread(wdb.preflight, account)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[edit] preflight 失败: %s", exc)
        return {"ok": False, "reason": str(exc)}


@router.post("/api/chat/edit/apply", summary="把消息修改写回微信数据库")
async def edit_apply(payload: ApplyRequest):
    try:
        return await asyncio.to_thread(
            wdb.apply_edits,
            payload.account,
            [item.model_dump() for item in payload.edits],
            confirm=payload.confirm,
        )
    except wdb.EditBlocked as exc:
        raise _blocked(exc) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[edit] 写入失败")
        raise HTTPException(status_code=500, detail={"code": "edit_failed", "message": str(exc)}) from exc


@router.post("/api/chat/edit/send", summary="往会话里补录一条本地文本消息（不会真的发给对方）")
async def edit_send(payload: SendRequest):
    try:
        return await asyncio.to_thread(
            wdb.send_text_message,
            payload.account,
            payload.username,
            payload.content,
            confirm=payload.confirm,
            as_sender=payload.as_sender,
            sender_username=payload.sender_username,
        )
    except wdb.EditBlocked as exc:
        raise _blocked(exc) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[send] 补录失败")
        raise HTTPException(status_code=500, detail={"code": "send_failed", "message": str(exc)}) from exc


class CloneRequest(BaseModel):
    account: Optional[str] = None
    table: str = Field(..., description="源消息所在的表（Msg_<32位十六进制>）")
    local_id: int = Field(..., description="源消息的 local_id")
    username: str = Field("", description="会话 username，用于同步会话表预览")
    as_sender: str = Field("me", description="me=记成我发的；peer=记成对方发的")
    sender_username: str = Field("", description="「对方发的」时的发送者 wxid")
    create_time: Optional[int] = Field(None, description="新消息时间戳（秒）")
    confirm: bool = Field(False, description="必须为 true")


@router.post("/api/chat/edit/clone", summary="把已有消息复制成一条新消息（语音/表情/图片/通话记录等）")
async def edit_clone(payload: CloneRequest):
    try:
        return await asyncio.to_thread(
            wdb.clone_message,
            payload.account,
            payload.table,
            payload.local_id,
            confirm=payload.confirm,
            username=payload.username,
            as_sender=payload.as_sender,
            sender_username=payload.sender_username,
            create_time=payload.create_time,
        )
    except wdb.EditBlocked as exc:
        raise _blocked(exc) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[clone] 复制失败")
        raise HTTPException(status_code=500, detail={"code": "clone_failed", "message": str(exc)}) from exc



@router.get("/api/chat/edit/backups", summary="列出写回备份")
async def edit_backups(account: Optional[str] = Query(None)):
    try:
        items = await asyncio.to_thread(wdb.list_backups, account)
        return {"status": "success", "backups": items}
    except wdb.EditBlocked as exc:
        raise _blocked(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "edit_failed", "message": str(exc)}) from exc


@router.post("/api/chat/edit/rollback", summary="用最近一次备份回滚微信数据库")
async def edit_rollback(payload: RollbackRequest):
    try:
        return await asyncio.to_thread(wdb.rollback_latest, payload.account)
    except wdb.EditBlocked as exc:
        raise _blocked(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "edit_failed", "message": str(exc)}) from exc


class ClearChatRequest(BaseModel):
    account: Optional[str] = None
    username: str = Field(..., description="要清空的会话 username")
    confirm: bool = Field(False, description="必须为 true")


@router.post("/api/chat/edit/clear", summary="清空某个会话的全部消息（写前自动备份）")
async def edit_clear(payload: ClearChatRequest):
    try:
        return await asyncio.to_thread(
            wdb.clear_chat, payload.account, payload.username, confirm=payload.confirm
        )
    except wdb.EditBlocked as exc:
        raise _blocked(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "clear_failed", "message": str(exc)}) from exc


@router.post("/api/chat/edit/release", summary="释放本进程对微信库的占用（写回前可手动调用）")
async def edit_release():
    """停掉实时同步 + 关掉 native core，并探测两个库能否独占。

    为什么要这个接口：后台自动同步会不断重连，写库时 -wal 就被自己人占住了。
    写库路径现在会自动释放并重试；这个接口用于手动排查/兜底。
    """

    def _run() -> dict:
        wdb._release_native_core()
        locks: dict[str, str] = {}
        try:
            _name, db_path, _key = wdb._account_db(None)
            session_db = wdb._session_db_path(db_path)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)[:200], "locks": locks}
        for label, folder, db_name in (
            ("message", db_path.parent, db_path.name),
            ("session", session_db.parent, session_db.name),
        ):
            try:
                wdb._probe_unlocked(folder, db_name, attempts=3)
                locks[label] = "free"
            except Exception as exc:  # noqa: BLE001
                locks[label] = f"locked: {str(exc)[:120]}"
        return {"ok": all(value == "free" for value in locks.values()), "locks": locks}

    return await asyncio.to_thread(_run)
