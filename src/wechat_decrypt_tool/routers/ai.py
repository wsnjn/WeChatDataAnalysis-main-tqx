"""线上模型 API 的配置与对话接口。

只做代理：把前端发来的消息转发到用户自己配置的 OpenAI 兼容端点。
密钥保存在本机，接口永远不会把 Key 明文回传给前端。
"""

from __future__ import annotations

import asyncio

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..path_fix import PathFixRoute
from ..logging_config import get_logger
from .. import ai_agent, media_library, ai_service, wechat_db_write as wdb

router = APIRouter(route_class=PathFixRoute)
logger = get_logger(__name__)


class AiConfigPayload(BaseModel):
    base_url: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = Field(None, description="留空表示保持不变；传 clear_key=true 才会清空")
    system_prompt: Optional[str] = None
    persona: Optional[str] = Field(None, description="我方角色设定（主播/运营的人设）")
    knowledge: Optional[str] = Field(None, description="专业知识库纯文本，生成时拼进提示词")
    personas: Optional[dict[str, Any]] = Field(None, description="按会话保存的「对方形象」")
    temperature: Optional[float] = None
    timeout_seconds: Optional[float] = None
    clear_key: bool = False


class AiMessage(BaseModel):
    role: str
    content: str


class AiChatPayload(BaseModel):
    messages: list[AiMessage] = Field(default_factory=list)
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None


@router.get("/api/ai/config", summary="读取线上模型配置（不回传 Key 明文）")
async def ai_get_config():
    return {"status": "success", **ai_service.public_config()}


@router.post("/api/ai/config", summary="保存线上模型配置")
async def ai_save_config(payload: AiConfigPayload):
    try:
        ai_service.save_settings(payload.model_dump(exclude_none=True))
    except ai_service.AiConfigError as exc:
        raise HTTPException(status_code=400, detail={"code": "ai_config_invalid", "message": str(exc)}) from exc
    return {"status": "success", **ai_service.public_config()}


@router.post("/api/ai/test", summary="用一条最小请求验证配置是否可用")
async def ai_test():
    try:
        result = await ai_service.chat([{"role": "user", "content": "回复两个字：可用"}], max_tokens=16)
    except ai_service.AiConfigError as exc:
        raise HTTPException(status_code=409, detail={"code": "ai_not_configured", "message": str(exc)}) from exc
    except ai_service.AiRequestError as exc:
        raise HTTPException(status_code=502, detail={"code": "ai_request_failed", "message": str(exc)}) from exc
    return {"status": "success", "reply": result.get("reply"), "model": result.get("model")}


@router.post("/api/ai/chat", summary="调用线上模型对话")
async def ai_chat(payload: AiChatPayload):
    try:
        return await ai_service.chat(
            [message.model_dump() for message in payload.messages],
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
        )
    except ai_service.AiConfigError as exc:
        raise HTTPException(status_code=409, detail={"code": "ai_not_configured", "message": str(exc)}) from exc
    except ai_service.AiRequestError as exc:
        raise HTTPException(status_code=502, detail={"code": "ai_request_failed", "message": str(exc)}) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[ai] 对话失败")
        raise HTTPException(status_code=500, detail={"code": "ai_failed", "message": str(exc)}) from exc


# ---------------------------------------------------------------- agent：生成聊天记录
class AiPlanPayload(BaseModel):
    account: str = Field(..., description="账号 wxid")
    username: str = Field(..., description="目标会话 username")
    chat_name: str = ""
    instruction: str = Field(..., description="自然语言描述，例如「约她明晚8点直播，先关心再催开播」")
    start_time: Optional[int] = Field(None, description="开始时间戳（秒），默认现在")
    max_items: Optional[int] = Field(None, description="最多条数，超出范围会被夹到 1..60")


class AiPlanItem(BaseModel):
    # 全部给默认值并允许 null：前端少传或传 null 时不要 422，交给 ai_agent 里兜底
    index: Optional[int] = 0
    sender: Optional[str] = "me"
    type: Optional[str] = "text"
    content: Optional[str] = ""
    create_time: Optional[int] = None
    offset_seconds: Optional[int] = 0


class AiPlanExecutePayload(BaseModel):
    account: str
    username: str
    items: list[AiPlanItem] = Field(default_factory=list)
    confirm: bool = False


class AiPersonaPayload(BaseModel):
    account: str
    username: str
    chat_name: str = ""
    sample: Optional[int] = Field(None, description="取样条数，超出范围会被夹到 20..200")


class AiBulkPayload(BaseModel):
    account: str
    username: str
    chat_name: str = ""
    instruction: str
    total: Optional[int] = Field(None, description="总条数 1..10000，超出会被夹紧")
    batch_size: Optional[int] = Field(None, description="每批条数 10..500")
    start_time: Optional[int] = None
    write: bool = Field(False, description="true=生成后直接写库（按批备份）")


def _agent_error(exc: Exception, code: str = "agent_failed") -> HTTPException:
    return HTTPException(status_code=400, detail={"code": code, "message": str(exc)})


@router.post("/api/ai/plan", summary="按自然语言生成一段聊天记录的方案（不写库）")
async def ai_plan(payload: AiPlanPayload):
    try:
        return await ai_agent.plan_chat(
            payload.account,
            payload.username,
            payload.instruction,
            start_time=payload.start_time,
            max_items=payload.max_items or 20,
            chat_name=payload.chat_name,
        )
    except ai_service.AiConfigError as exc:
        raise HTTPException(status_code=409, detail={"code": "ai_not_configured", "message": str(exc)}) from exc
    except ai_agent.AgentError as exc:
        raise _agent_error(exc, "ai_plan_failed") from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[ai] 生成方案失败")
        raise HTTPException(status_code=500, detail={"code": "ai_plan_failed", "message": str(exc)}) from exc


@router.post("/api/ai/plan/execute", summary="执行方案：把生成的消息写进微信库（需要 confirm）")
async def ai_plan_execute(payload: AiPlanExecutePayload):
    try:
        return await asyncio.to_thread(
            ai_agent.execute_plan,
            payload.account,
            payload.username,
            [item.model_dump() for item in payload.items],
            confirm=payload.confirm,
        )
    except ai_agent.AgentError as exc:
        raise _agent_error(exc, "ai_execute_failed") from exc
    except wdb.EditBlocked as exc:
        raise HTTPException(status_code=409, detail={"code": "edit_blocked", "message": str(exc)}) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[ai] 执行方案失败")
        raise HTTPException(status_code=500, detail={"code": "ai_execute_failed", "message": str(exc)}) from exc



@router.post("/api/ai/bulk", summary="分批生成（可选直接写库），支持上千条")
async def ai_bulk(payload: AiBulkPayload):
    total = max(1, min(int(payload.total or 60), 10000))
    batch = max(10, min(int(payload.batch_size or 200), 500))
    try:
        result = await ai_agent.bulk_generate(
            payload.account,
            payload.username,
            payload.instruction,
            total=total,
            batch_size=batch,
            start_time=payload.start_time,
            chat_name=payload.chat_name,
        )
    except ai_service.AiConfigError as exc:
        raise HTTPException(status_code=409, detail={"code": "ai_not_configured", "message": str(exc)}) from exc
    except ai_agent.AgentError as exc:
        raise _agent_error(exc, "ai_bulk_failed") from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[ai] 分批生成失败")
        raise HTTPException(status_code=500, detail={"code": "ai_bulk_failed", "message": str(exc)}) from exc

    message_list = result.get("messages") or []
    result["target"] = total
    result["preview"] = message_list[:300]
    result["preview_truncated"] = len(message_list) > 300
    result["messages"] = None

    if payload.write and message_list:
        try:
            result["write"] = await asyncio.to_thread(
                ai_agent.execute_plan, payload.account, payload.username, message_list, confirm=True
            )
        except Exception as exc:  # noqa: BLE001
            result["write"] = {"ok": False, "error": str(exc)[:300]}
    return result



@router.get("/api/ai/media", summary="素材库状态（图片/表情/语音/视频/通话索引）")
async def ai_media_stats(account: Optional[str] = None):
    from .. import media_library

    return {"status": "success", **media_library.stats(account)}


@router.post("/api/ai/media/rebuild", summary="重建素材库（只读扫描，不改微信库）")
async def ai_media_rebuild(account: Optional[str] = None):
    from .. import media_library

    try:
        data = await asyncio.to_thread(media_library.build_library, account)
        # 先把「有 .dat 但没有明文」的原图解出来（微信存盘名不是载荷 md5，只能按 size 反查）
        await asyncio.to_thread(media_library.fill_image_plaintext, account)
        # 再把「一键解密」产出的图片/表情明文补进素材库（很多图只有文件、没有消息行）
        data = await asyncio.to_thread(media_library.build_from_files, account)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[media] 重建素材库失败")
        raise HTTPException(status_code=500, detail={"code": "media_build_failed", "message": str(exc)}) from exc
    return {
        "status": "success",
        "account": data.get("account"),
        "chats": len(data.get("chats") or {}),
        "totals": data.get("totals") or {},
        "built_at": data.get("built_at"),
    }


class MediaMetaRequest(BaseModel):
    kind: str = Field(..., description="素材类型：image / sticker / call / voice / video")
    key: str = Field(..., description="素材标识（kind:md5 或 kind:table#local_id）")
    category: str = Field("", description="分类")
    description: str = Field("", description="自定义描述：这张图/表情适合怎么用")
    tags: list[str] = Field(default_factory=list, description="标签")


@router.get("/api/ai/media/items", summary="列出素材条目（带分类与自定义描述）")
async def ai_media_items(account: Optional[str] = None, kind: str = "", limit: int = 60):
    from .. import media_library

    try:
        items = await asyncio.to_thread(media_library.list_items, account, kind, limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "media_items_failed", "message": str(exc)}) from exc
    return {
        "status": "success",
        "categories": media_library.MEDIA_CATEGORIES,
        "items": items,
    }


@router.post("/api/ai/media/meta", summary="保存素材的分类与描述")
async def ai_media_meta(payload: MediaMetaRequest):
    from .. import media_library

    entry = await asyncio.to_thread(
        media_library.set_item_meta,
        payload.kind,
        payload.key,
        category=payload.category,
        description=payload.description,
        tags=payload.tags,
    )
    return {"status": "success", "key": payload.key, "entry": entry}


@router.get("/api/ai/media/preview", summary="预览素材（从解密资源目录按 md5 取文件）")
async def ai_media_preview(account: Optional[str] = None, md5: str = ""):
    from fastapi.responses import FileResponse
    from .. import media_library

    value = str(md5 or "").strip().lower()
    if len(value) != 32:
        raise HTTPException(status_code=400, detail={"code": "bad_md5", "message": "md5 不合法"})
    root = media_library.resource_dir(account)
    if not root.is_dir():
        raise HTTPException(status_code=404, detail={"code": "resource_missing", "message": "没有解密资源目录"})
    subdir = root / value[:2]
    candidates = list(subdir.glob(value + ".*")) if subdir.is_dir() else []
    if not candidates:
        candidates = list(root.rglob(value + ".*"))
    for path in candidates:
        if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
            return FileResponse(str(path), headers={"Cache-Control": "public, max-age=300"})
    raise HTTPException(status_code=404, detail={"code": "not_found", "message": "资源目录里没有这张素材"})


@router.post("/api/ai/persona/learn", summary="学习某个会话里对方的说话风格")
async def ai_persona_learn(payload: AiPersonaPayload):
    try:
        return await ai_agent.learn_persona(
            payload.account, payload.username, chat_name=payload.chat_name, sample=payload.sample or 120
        )
    except ai_service.AiConfigError as exc:
        raise HTTPException(status_code=409, detail={"code": "ai_not_configured", "message": str(exc)}) from exc
    except ai_agent.AgentError as exc:
        raise _agent_error(exc, "ai_persona_failed") from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[ai] 学习形象失败")
        raise HTTPException(status_code=500, detail={"code": "ai_persona_failed", "message": str(exc)}) from exc


__all__: list[Any] = ["router"]

@router.delete("/api/ai/media/item", summary="删除素材库里的一个表情/素材（只删索引）")
async def ai_media_delete(account: Optional[str] = None, kind: str = "sticker", md5: str = ""):
    from .. import media_library as _ml

    result = await asyncio.to_thread(_ml.remove_item, account, kind, md5)
    return {"status": "success", **result}
