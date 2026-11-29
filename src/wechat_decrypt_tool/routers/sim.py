"""模拟聊天草稿接口：建草稿、导入模板、改写、再导入真实好友会话。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import threading
import time
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import ai_agent, ai_service, sim_chat, sim_text_fix as text_fix, wechat_db_write as wdb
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


class DraftAiRewritePayload(BaseModel):
    batch_size: int = Field(30, description="每批送给模型多少条")
    max_lines: int = Field(300, description="本次最多处理多少条")
    only_garbled: bool = Field(False, description="true=只送疑似乱码的行")
    dry_run: bool = Field(False, description="true=只预览改写结果，不落盘")


class DraftFillMediaPayload(BaseModel):
    max_media: int = Field(120, description="最多插入多少条媒体")
    min_gap: int = Field(6, description="两条媒体之间至少隔多少条普通消息")
    replace_existing: bool = Field(True, description="true=先清掉上次自动插入的媒体再插")


@router.post("/api/sim/drafts/{draft_id}/fill_media", summary="按上下文自动补表情包/图片/语音/通话")
async def sim_fill_media(draft_id: str, payload: DraftFillMediaPayload):
    try:
        draft = await asyncio.to_thread(sim_chat.load_draft, draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc

    result = sim_chat.fill_media(
        draft,
        max_media=max(1, min(400, int(payload.max_media))),
        min_gap=max(1, min(50, int(payload.min_gap))),
        replace_existing=bool(payload.replace_existing),
    )
    draft = await asyncio.to_thread(sim_chat.save_draft, draft)
    return {"status": "success", "draft": draft, **result}


REWRITE_SYSTEM = """你是中文编辑，负责修复直播运营和主播之间的微信聊天记录里被 OCR 弄坏的字句。

规则：
1. 只修「明显读不通」的：错字、缺字、串行、多出来的符号、把词拆开的空格。
2. 读得通的句子**原样返回**，一个字都不要改，包括口语、错别字、标点习惯。
3. 不能改变说话人的意思、立场、话题；不能扩写、不能加内容、不能变长很多。
4. 保持口语，短句，不要书面语。
5. 行业词按这些写法：PK、连线、连麦、上票、音浪、榜单、粉丝团、段位、无上限、暴击卡、
   开播、下播、封面、标题、歌单、公会对赌、违规、限流、嘉年华、展馆、房管。
6. 实在推不出原意的，把原句原样返回，不要编。
7. 只输出改写后的那一句，不要带「我：」「对方：」前缀，不要加引号、不要复制上下文里的其他行。

输出：只输出 JSON 数组，形如 [{"i":1,"t":"修改后的句子"}]，不要解释、不要代码块。"""


@router.post("/api/sim/drafts/{draft_id}/ai_rewrite", summary="用 AI 按上下文重写乱码行")
async def sim_ai_rewrite(draft_id: str, payload: DraftAiRewritePayload):
    try:
        draft = await asyncio.to_thread(sim_chat.load_draft, draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc

    messages = draft.get("messages") or []
    targets: list[int] = []
    for index, msg in enumerate(messages):
        if str(msg.get("type") or "text") != "text":
            continue
        content = str(msg.get("content") or "").strip()
        if len(content) < 4:
            continue
        if payload.only_garbled and not text_fix.looks_garbled(content):
            continue
        targets.append(index)
        if len(targets) >= max(1, int(payload.max_lines)):
            break
    if not targets:
        return {"status": "success", "changed": 0, "note": "没有需要处理的消息"}

    def _context_lines(index: int) -> list[str]:
        out = []
        for offset in (-2, -1, 0, 1, 2):
            j = index + offset
            if 0 <= j < len(messages):
                msg = messages[j]
                who = "我" if str(msg.get("sender")) == "me" else "对方"
                mark = " ← 待修" if offset == 0 else ""
                out.append(f"{who}：{msg.get('content')}{mark}")
        return out

    batch_size = max(5, min(60, int(payload.batch_size)))
    changed_samples: list[dict[str, Any]] = []
    total_changed = 0

    for start in range(0, len(targets), batch_size):
        chunk = targets[start:start + batch_size]
        blocks = []
        for order, index in enumerate(chunk, start=1):
            blocks.append(f"[{order}]\n" + "\n".join(_context_lines(index)))
        prompt = (
            f"下面是 {len(chunk)} 段聊天片段，每段第 3 行是「← 待修」的那句。\n"
            "请按规则修好它，并按编号返回。\n\n" + "\n\n".join(blocks)
        )
        try:
            resp = await ai_service.chat(
                [
                    {"role": "system", "content": REWRITE_SYSTEM},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.2,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[sim] AI 改写失败（第 %s 批）：%s", start // batch_size + 1, exc)
            break

        raw = str(resp.get("reply") or resp.get("content") or "")
        rows: list[Any] = []

        def _parse_rows(text: str) -> list[Any]:
            body = text.strip()
            body = re.sub(r"^```[a-zA-Z]*\s*", "", body)
            body = re.sub(r"\s*```$", "", body).strip()
            try:
                data = json.loads(body)
            except Exception:  # noqa: BLE001
                try:
                    data = ai_agent._extract_json(text)
                except Exception:  # noqa: BLE001
                    return []
            if isinstance(data, dict):
                data = data.get("items") or data.get("messages") or data.get("data") or []
            return data if isinstance(data, list) else []

        rows = _parse_rows(raw)
        by_index = {int(r.get("i")): str(r.get("t") or "").strip() for r in rows if isinstance(r, dict) and r.get("i")}
        for order, index in enumerate(chunk, start=1):
            new_text = by_index.get(order)
            if not new_text:
                continue
            # 模型偶尔会把上下文里的「我：」「对方：」前缀带回来，去掉
            new_text = re.sub(r"^(?:我|对方|主播)\s*[：:]\s*", "", new_text).strip()
            old_text = str(messages[index].get("content") or "").strip()
            if new_text == old_text:
                continue
            total_changed += 1
            if len(changed_samples) < 20:
                changed_samples.append({"before": old_text, "after": new_text})
            if not payload.dry_run:
                messages[index]["content"] = new_text

    if total_changed and not payload.dry_run:
        draft["messages"] = messages
        draft = await asyncio.to_thread(sim_chat.save_draft, draft)

    return {
        "status": "success",
        "candidates": len(targets),
        "changed": total_changed,
        "dry_run": bool(payload.dry_run),
        "samples": changed_samples,
        "draft": draft if not payload.dry_run else None,
    }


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



# ---------------------------------------------------------------- 后台导入任务
_IMPORT_JOBS: dict[str, dict[str, Any]] = {}
_IMPORT_LOCK = threading.Lock()
_IMPORT_EXE: dict[str, str] = {}


def _job_update(job_id: str, **kwargs: Any) -> None:
    with _IMPORT_LOCK:
        job = _IMPORT_JOBS.get(job_id)
        if job is not None:
            job.update(kwargs)
            job["updated_at"] = int(time.time())


def _run_then_launch(job_id: str, runner) -> None:
    try:
        runner()
    finally:
        exe = str(_IMPORT_EXE.get("exe") or "")
        if exe:
            try:
                wdb.launch_wechat(exe)
            except Exception:  # noqa: BLE001
                logger.warning("[sim] 导入后重启微信失败")
        _job_update(job_id, finished_at=int(time.time()))




@router.get("/api/sim/media/candidates", summary="可选素材列表（图片/表情，带预览地址）")
async def sim_media_candidates(kind: str = "image"):
    kind = "sticker" if str(kind).lower().startswith("sticker") else "image"
    items = await asyncio.to_thread(_media_candidates, kind)
    out = []
    for item in items:
        md5 = str(item.get("md5") or "")
        if not md5:
            continue
        if kind == "sticker":
            preview = f"/api/chat/media/emoji?md5={md5}"
        elif item.get("mode") == "clone" and item.get("src_chat"):
            preview = ("/api/chat/media/image?username=%s&local_id=%s&md5=%s"
                       % (item["src_chat"], item.get("src_local_id"), md5))
        else:
            preview = f"/api/images/preview?md5={md5}"
        out.append({**item, "preview": preview})
    return {"status": "success", "kind": kind, "count": len(out), "items": out}


@router.post("/api/sim/drafts/{draft_id}/media/set", summary="把某条消息的素材指定成选中的那张")
async def sim_media_set(draft_id: str, payload: dict):
    message_id = str(payload.get("message_id") or "")
    md5 = str(payload.get("md5") or "").lower()
    kind = "sticker" if str(payload.get("kind") or "").lower().startswith("sticker") else "image"
    try:
        draft = await asyncio.to_thread(sim_chat.load_draft, draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc
    msgs = draft.get("messages") or []
    target = next((m for m in msgs if str(m.get("id")) == message_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail={"code": "no_message", "message": "消息不存在"})
    pool = await asyncio.to_thread(_media_candidates, kind)
    pick = next((c for c in pool if str(c.get("md5")).lower() == md5), None)
    if pick is None:
        raise HTTPException(status_code=404, detail={"code": "no_media", "message": "素材里没有这张"})
    target["media"] = pick
    sim_chat.save_draft(draft)
    return {"status": "success", "media": pick}


@router.post("/api/sim/drafts/{draft_id}/media/next", summary="把某条媒体消息换成下一张素材")
async def sim_media_next(draft_id: str, payload: dict):
    message_id = str(payload.get("message_id") or "")
    step = int(payload.get("step") or 1)
    try:
        draft = await asyncio.to_thread(sim_chat.load_draft, draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc

    msgs = draft.get("messages") or []
    target = next((m for m in msgs if str(m.get("id")) == message_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail={"code": "no_message", "message": "消息不存在"})

    kind = str(target.get("type") or "")
    if kind not in ("image", "sticker"):
        raise HTTPException(status_code=400, detail={"code": "bad_type", "message": "只能换图片/表情"})

    pool = await asyncio.to_thread(_media_candidates, kind)
    if not pool:
        raise HTTPException(status_code=409, detail={"code": "no_pool", "message": "素材库是空的，先重建图片库/素材库"})

    cur = target.get("media") or {}
    cur_md5 = str(cur.get("md5") or "")
    idx = next((i for i, c in enumerate(pool) if str(c.get("md5")) == cur_md5), -1)
    nxt = pool[(idx + step) % len(pool)]
    target["media"] = nxt
    sim_chat.save_draft(draft)
    return {"status": "success", "media": nxt, "index": pool.index(nxt), "total": len(pool)}


def _media_candidates(kind: str) -> list[dict[str, Any]]:
    if kind == "image":
        out: list[dict[str, Any]] = []
        try:
            from .. import cloneable_index

            for item in cloneable_index.list_cloneable(None, 500):
                if item.get("chat") and item.get("local_id"):
                    out.append({
                        "kind": "image",
                        "md5": item.get("md5"),
                        "src_chat": item.get("chat"),
                        "src_local_id": int(item.get("local_id")),
                        "mode": "clone",
                    })
        except Exception:  # noqa: BLE001
            pass
        try:
            from .. import image_library

            for item in image_library.list_images(limit=500):
                if item.get("sendable") and item.get("md5"):
                    out.append({"kind": "image", "md5": item.get("md5"), "mode": "library"})
        except Exception:  # noqa: BLE001
            pass
        return out
    try:
        from .. import media_library

        # 1) 优先：本地表情文件（Persist）→ 有文件就能渲染、能发送
        items = media_library.build_sticker_pool_from_files(None)
        if items:
            return [
                {"kind": "sticker", "md5": s["md5"], "mode": "sticker",
                 "caption": s.get("caption") or ""}
                for s in items
            ]
        # 2) 退回素材库里的表情消息
        data = media_library.load_library(None)
        return [
            {"kind": "sticker", "md5": s.get("md5"), "mode": "sticker"}
            for s in (data.get("pools") or {}).get("sticker") or []
            if s.get("md5")
        ]
    except Exception:  # noqa: BLE001
        return []


@router.post("/api/sim/drafts/{draft_id}/import_job", summary="后台导入（长草稿也不会超时）")
async def sim_import_job(draft_id: str, payload: DraftImportPayload):
    if not payload.confirm:
        raise HTTPException(status_code=400, detail={"code": "need_confirm", "message": "需要 confirm=true"})
    try:
        draft = await asyncio.to_thread(sim_chat.load_draft, draft_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)}) from exc

    items = sim_chat.to_plan_items(draft, start_time=payload.start_time)
    if not items:
        raise HTTPException(status_code=400, detail={"code": "empty_draft", "message": "草稿里没有消息"})

    job_id = f"imp-{int(time.time())}-{secrets.token_hex(3)}"
    mode = "replace" if str(payload.mode or "").strip().lower() == "replace" else "append"
    with _IMPORT_LOCK:
        _IMPORT_JOBS[job_id] = {
            "id": job_id,
            "draft_id": draft_id,
            "username": payload.username,
            "mode": mode,
            "status": "running",
            "total": len(items),
            "done": 0,
            "written": 0,
            "error": "",
            "started_at": int(time.time()),
            "updated_at": int(time.time()),
        }

    def _progress(done: int, total: int, note: str) -> None:
        _job_update(job_id, done=max(0, min(int(done), int(total))), total=int(total), note=note)

    def _run() -> None:
        try:
            if mode == "replace":
                _job_update(job_id, status="clearing")
                wdb.clear_chat(payload.account, payload.username, confirm=True)
                _job_update(job_id, status="running")
            result = ai_agent.execute_plan(
                payload.account, payload.username, items, confirm=True, progress=_progress
            )
            _job_update(
                job_id,
                status="done",
                written=int(result.get("written") or 0),
                done=len(items),
                result={"skipped": len(result.get("skipped") or []), "stopped": bool(result.get("stopped")), "image_problems": result.get("image_problems") or []},
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("[sim] 后台导入失败")
            _job_update(job_id, status="failed", error=str(exc)[:300])

    loop = asyncio.get_running_loop()
    if payload.restart_wechat:
        try:
            _IMPORT_EXE["exe"] = wdb.wechat_exe_path() or ""
            _job_update(job_id, status="closing_wechat")
            await asyncio.to_thread(wdb.close_wechat)
        except Exception as exc:  # noqa: BLE001
            _job_update(job_id, status="failed", error=f"关闭微信失败：{exc}")
            return {"status": "success", "job_id": job_id, "total": len(items), "mode": mode}
        _job_update(job_id, status="running")
        loop.run_in_executor(None, _run_then_launch, job_id, _run)
    else:
        loop.run_in_executor(None, _run)

    return {"status": "success", "job_id": job_id, "total": len(items), "mode": mode}


@router.get("/api/sim/imports/{job_id}", summary="查询后台导入进度")
async def sim_import_status(job_id: str):
    with _IMPORT_LOCK:
        job = dict(_IMPORT_JOBS.get(job_id) or {})
    if not job:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "任务不存在"})
    total = int(job.get("total") or 0)
    done = int(job.get("done") or 0)
    job["percent"] = int(done * 100 / total) if total else 0
    return {"status": "success", "job": job}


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
