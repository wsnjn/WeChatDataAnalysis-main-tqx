"""模拟聊天草稿接口：建草稿、导入模板、改写、再导入真实好友会话。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import ai_agent, sim_chat, sim_text_fix as text_fix, wechat_db_write as wdb
from ..path_fix import PathFixRoute

logger = logging.getLogger(__name__)
router = APIRouter(route_class=PathFixRoute)


class DraftCreatePayload(BaseModel):
    title: str = ""
    text: str = Field("", description="模板文本（支持 ## == 日期 == / 我： / 对方名： / [图片: …]）")
    peer_name: str = ""


class DraftSavePayload(BaseModel):
    title: Optional[str] = None
    peer_name: Optional[str] = None
    messages: Optional[list[dict[str, Any]]] = None


class DraftParsePayload(BaseModel):
    text: str
    replace: bool = Field(True, description="true=覆盖现有消息，false=追加")


class DraftNormalizePayload(BaseModel):
    scope: str = Field("all", description="all=全部消息；garbled=只修疑似 OCR 乱码的行")
    dry_run: bool = Field(False, description="true=只返回会改哪些，不落盘")


class DraftImportPayload(BaseModel):
    account: str
    username: str = Field(..., description="目标真实会话的 username（wxid）")
    start_time: Optional[int] = Field(None, description="整体时间起点（秒）；不传就按草稿里的时间")
    mode: str = Field("append", description="append=追加到现有记录后面；replace=先清空该会话再写入")
    confirm: bool = False
    restart_wechat: bool = True


@router.get("/api/sim/drafts", summary="列出模拟聊天草稿")
async def sim_list_drafts():
    return {"status": "success", "items": await asyncio.to_thread(sim_chat.list_drafts)}


@router.post("/api/sim/drafts", summary="新建草稿（可直接导入模板文本）")
async def sim_create_draft(payload: DraftCreatePayload):
    draft = sim_chat.build_draft(title=payload.title, text=payload.text, peer_name=payload.peer_name)
    saved = await asyncio.to_thread(sim_chat.save_draft, draft)
    return {"status": "success", "draft": saved}


@router.get("/api/sim/drafts/{draft_id}", summary="读取草稿")
async def sim_get_draft(draft_id: str):
    try:
        return {"status": "success", "draft": await asyncio.to_thread(sim_chat.load_draft, draft_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc


@router.put("/api/sim/drafts/{draft_id}", summary="保存草稿（整体覆盖消息列表）")
async def sim_save_draft(draft_id: str, payload: DraftSavePayload):
    try:
        draft = await asyncio.to_thread(sim_chat.load_draft, draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc
    if payload.title is not None:
        draft["title"] = payload.title
    if payload.peer_name is not None:
        draft["peer_name"] = payload.peer_name
    if payload.messages is not None:
        draft["messages"] = payload.messages
    saved = await asyncio.to_thread(sim_chat.save_draft, draft)
    return {"status": "success", "draft": saved}


@router.delete("/api/sim/drafts/{draft_id}", summary="删除草稿")
async def sim_delete_draft(draft_id: str):
    await asyncio.to_thread(sim_chat.delete_draft, draft_id)
    return {"status": "success"}


@router.post("/api/sim/drafts/{draft_id}/parse", summary="导入模板文本（覆盖或追加）")
async def sim_parse_draft(draft_id: str, payload: DraftParsePayload):
    try:
        draft = await asyncio.to_thread(sim_chat.load_draft, draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc
    parsed = sim_chat.parse_template(payload.text)
    if payload.replace:
        draft["messages"] = parsed["messages"]
    else:
        draft["messages"] = (draft.get("messages") or []) + parsed["messages"]
    if not draft.get("peer_name"):
        draft["peer_name"] = parsed.get("peer_name") or ""
    saved = await asyncio.to_thread(sim_chat.save_draft, draft)
    return {
        "status": "success",
        "parsed": len(parsed["messages"]),
        "peer_names": parsed.get("peer_names") or [],
        "draft": saved,
    }


@router.post("/api/sim/drafts/{draft_id}/normalize", summary="统一修错别字与繁体字（规则）")
async def sim_normalize_draft(draft_id: str, payload: DraftNormalizePayload):
    try:
        draft = await asyncio.to_thread(sim_chat.load_draft, draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc

    only_garbled = str(payload.scope or "").strip().lower() == "garbled"
    changed: list[dict[str, Any]] = []
    for msg in draft.get("messages") or []:
        if str(msg.get("type") or "text") != "text":
            continue
        raw = str(msg.get("content") or "")
        if not raw:
            continue
        if only_garbled and not text_fix.looks_garbled(raw):
            continue
        fixed = text_fix.normalize_text(raw)
        if fixed and fixed != raw:
            changed.append({"id": msg.get("id"), "before": raw, "after": fixed})
            if not payload.dry_run:
                msg["content"] = fixed

    if changed and not payload.dry_run:
        draft = await asyncio.to_thread(sim_chat.save_draft, draft)

    return {
        "status": "success",
        "changed": len(changed),
        "dry_run": bool(payload.dry_run),
        "samples": changed[:20],
        "draft": draft if not payload.dry_run else None,
    }


@router.post("/api/sim/drafts/{draft_id}/import", summary="把草稿导入到一个真实好友会话")
async def sim_import_draft(draft_id: str, payload: DraftImportPayload):
    if not payload.confirm:
        raise HTTPException(status_code=400, detail={"code": "need_confirm", "message": "需要 confirm=true"})
    try:
        draft = await asyncio.to_thread(sim_chat.load_draft, draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc

    items = sim_chat.to_plan_items(draft, start_time=payload.start_time)
    if not items:
        raise HTTPException(status_code=400, detail={"code": "empty_draft", "message": "草稿里没有消息"})

    mode = "replace" if str(payload.mode or "").strip().lower() == "replace" else "append"

    def _run() -> dict[str, Any]:
        cleared: dict[str, Any] = {}
        if mode == "replace":
            # 先把这个会话的历史清空（clear_chat 内部会先备份），再整段写入
            cleared = wdb.clear_chat(payload.account, payload.username, confirm=True)
        result = ai_agent.execute_plan(payload.account, payload.username, items, confirm=True)
        if cleared:
            result["cleared"] = cleared
        result["mode"] = mode
        return result

    try:
        if payload.restart_wechat:
            result = await asyncio.to_thread(wdb.run_with_wechat_closed, _run, restart=True)
        else:
            result = await asyncio.to_thread(_run)
    except wdb.EditBlocked as exc:
        raise HTTPException(status_code=409, detail={"code": "blocked", "message": str(exc)}) from exc
    except ai_agent.AgentError as exc:
        raise HTTPException(status_code=409, detail={"code": "import_failed", "message": str(exc)}) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[sim] 导入失败")
        raise HTTPException(status_code=500, detail={"code": "import_failed", "message": str(exc)}) from exc

    return {"status": "success", "attempted": len(items), "mode": mode, **(result or {})}
