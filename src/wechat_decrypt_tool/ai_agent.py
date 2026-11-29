"""聊天记录生成/改写的 agent 层。

分工：
  * `plan_chat()` 只让模型「出方案」（JSON 列表），不碰数据库；
  * `execute_plan()` 才落到 wechat_db_write 的既有写入口（备份 + 复查 + 回滚）；
  * `learn_persona()` 从真实聊天里提炼对方的说话风格，存进配置供下次生成参考。

两个硬边界（写在代码里，不是提示词里）：
  * 转账 / 红包记录不生成、不复制（资金凭证不可伪造）；
  * 执行必须带 confirm=true，且微信必须已退出——由 wechat_db_write 自己再拦一次。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, Callable, Optional

import httpx

from . import ai_service
from . import wechat_db_write as wdb
from .logging_config import get_logger

logger = get_logger(__name__)


class _BoundSource(Exception):
    """内部用：表示已从草稿绑定素材，跳过默认挑选。"""

ALLOWED_TYPES = {"text", "sticker", "voice", "call", "image", "video"}
MEDIA_KINDS = {"sticker", "voice", "call", "image", "video"}
MAX_PLAN_ITEMS = 60
TRUTH_BLOCK = (
    "【不可伪造的资金记录】转账、红包、收款、退款这类消息不生成、不复制，"
    "如果用户要求，直接说明做不到。"
)


class AgentError(RuntimeError):
    """生成或执行失败，消息可直接展示给用户。"""


def _http_base() -> str:
    port = str(os.environ.get("WECHAT_TOOL_PORT") or "10392").strip() or "10392"
    return f"http://127.0.0.1:{port}"


async def _get(path: str, params: dict[str, Any], timeout: float = 90.0) -> Any:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(_http_base() + path, params=params)
    except httpx.HTTPError as exc:
        raise AgentError(f"读取本地接口失败：{exc}") from exc
    if response.status_code >= 400:
        raise AgentError(f"读取本地接口失败（{response.status_code}）：{response.text[:200]}")
    return response.json()


async def fetch_sessions(account: str, limit: int = 500) -> list[dict[str, Any]]:
    data = await _get("/api/chat/sessions", {"account": account, "limit": limit})
    return data.get("sessions") or []


async def fetch_messages(account: str, username: str, limit: int = 80) -> list[dict[str, Any]]:
    data = await _get(
        "/api/chat/messages",
        {"account": account, "username": username, "limit": limit, "order": "desc"},
    )
    return list(reversed(data.get("messages") or []))


def _who(message: dict[str, Any]) -> str:
    return "我" if message.get("isSent") else str(message.get("senderDisplayName") or "对方")


def _line(message: dict[str, Any]) -> str:
    text = str(message.get("content") or "").replace("\n", " ").strip()
    if not text:
        text = f"[{message.get('renderType') or '非文本'}]"
    # 用真实显示名标注谁在说话，否则模型分不清「我」和「对方」各是谁
    who = "我" if message.get("isSent") else str(
        message.get("senderDisplayName") or message.get("senderUsername") or "对方"
    )
    return f"{who}：{text}"


def _transcript(messages: list[dict[str, Any]], max_chars: int = 8000) -> str:
    text = "\n".join(_line(item) for item in messages)
    return text[-max_chars:] if len(text) > max_chars else text


def _peer_persona(settings: dict[str, Any], username: str, chat_name: str) -> str:
    personas = settings.get("personas") or {}
    entry = personas.get(username) if isinstance(personas, dict) else None
    if isinstance(entry, dict):
        return str(entry.get("text") or "").strip()
    return ""


def _compose_system(settings: dict[str, Any], persona_note: str, chat_name: str = "") -> str:
    parts = [
        "你是微信聊天记录生成器，输出必须自然、口语化，像真实聊天。",
        str(settings.get("system_prompt") or "").strip(),
    ]
    persona = str(settings.get("persona") or "").strip()
    if persona:
        # 允许在人设里写 {对方} / {主播} 占位，生成时替换成当前会话对象的名字，
        # 否则同一份人设换个会话就会把对方叫成上一个人的名字。
        if chat_name:
            for token in ("{对方}", "{主播}", "{对方名字}"):
                persona = persona.replace(token, chat_name)
        parts.append(f"我方角色设定：{persona}")
    if persona_note:
        parts.append(f"对方形象（从真实聊天学习）：{persona_note}")
    knowledge = str(settings.get("knowledge") or "").strip()
    if knowledge:
        parts.append(f"专业知识库（避免编造事实）：\n{knowledge[:6000]}")
    parts.append(
        "【语气基线】默认保持同事/朋友关系，不写暧昧、恋爱、表白、身体接触类内容，"
        "除非用户在这条要求里明确提出。关心可以，但要落在具体动作上（作息、吃饭、开播安排），"
        "不要写成撒娇或情话。"
    )
    parts.append(TRUTH_BLOCK)
    return "\n\n".join(part for part in parts if part)


def _extract_json(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json)?", "", raw).strip()
    raw = re.sub(r"```$", "", raw).strip()
    start = raw.find("{")
    if start < 0:
        raise AgentError("模型没有返回 JSON，请重试或换个模型。")
    # 模型偶尔会连着返回两个 JSON 对象（或在 JSON 后面再跟一段说明）。
    # raw_decode 只解析第一个完整对象，忽略后面的垃圾，比 rfind('}') 稳。
    decoder = json.JSONDecoder()
    try:
        data, _end = decoder.raw_decode(raw[start:])
    except json.JSONDecodeError as exc:
        end = raw.rfind("}")
        if end <= start:
            raise AgentError(f"模型返回的 JSON 解析失败：{exc}") from exc
        try:
            data = json.loads(raw[start:end + 1])
        except json.JSONDecodeError:
            raise AgentError(f"模型返回的 JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise AgentError('模型返回结构不对，需要 {"messages": [...]}。')
    return data


def _normalize_plan(data: dict[str, Any], start_time: int, max_items: int) -> dict[str, Any]:
    raw_items = data.get("messages")
    if not isinstance(raw_items, list) or not raw_items:
        raise AgentError("模型没有生成任何消息，换个描述试试。")
    items: list[dict[str, Any]] = []
    offset = 0
    for index, raw in enumerate(raw_items[:max_items], start=1):
        if not isinstance(raw, dict):
            continue
        sender = "peer" if str(raw.get("sender") or "").strip().lower() in {"peer", "对方", "对面", "ta"} else "me"
        kind = str(raw.get("type") or "text").strip().lower()
        if kind not in ALLOWED_TYPES:
            kind = "text"
        content = str(raw.get("content") or "").strip()
        if kind == "text" and not content:
            continue
        if len(content) > 500:
            content = content[:500]
        try:
            offset = max(offset, int(raw.get("offset_seconds") or 0))
        except (TypeError, ValueError):
            pass
        if index > 1:
            offset = max(offset, 1)
        items.append(
            {
                "index": index,
                "sender": sender,
                "type": kind,
                "content": content,
                "offset_seconds": offset,
                "create_time": int(start_time + offset),
            }
        )
    if not items:
        raise AgentError("生成结果里没有可写入的消息。")
    return {"messages": items, "notes": str(data.get("notes") or "").strip()}



async def chat_min_ts(account: str, username: str) -> int:
    """这个会话里消息最早能到什么时候：优先用加好友时间。

    实测：账号 11-01 才注册、苏小 11-18 才加好友，如果生成的时间在 10-25，
    记录本身就自相矛盾（加了之前就聊上了），所以要夹住下限。
    """
    try:
        data = await _get("/api/chat/contacts", {"account": account, "limit": 2000})
        for item in data.get("contacts") or []:
            if str(item.get("username") or "") == username:
                value = int(item.get("addTime") or 0)
                if value > 0:
                    return value
    except Exception:  # noqa: BLE001
        pass
    try:
        messages = await fetch_messages(account, username, limit=1)
        if messages:
            earliest = min(int(m.get("createTime") or 0) for m in messages)
            if earliest > 0:
                return earliest
    except Exception:  # noqa: BLE001
        pass
    return int(time.time()) - 7 * 86400


async def plan_chat(
    account: str,
    username: str,
    instruction: str,
    *,
    start_time: Optional[int] = None,
    max_items: int = 20,
    chat_name: str = "",
) -> dict[str, Any]:
    settings = ai_service.load_settings()
    start = int(start_time or time.time())
    if os.environ.get("WECHAT_TOOL_IGNORE_ADD_TIME") == "1":
        min_ts = 0
    else:
        min_ts = await chat_min_ts(account, username)
    if start < min_ts + 300:
        start = min_ts + 300
    max_items = max(1, min(int(max_items or 20), MAX_PLAN_ITEMS))
    recent = await fetch_messages(account, username, limit=40)
    persona_note = _peer_persona(settings, username, chat_name)
    display = chat_name or username

    try:
        from . import media_library

        identity = media_library.peer_identity(account, username)
    except Exception:  # noqa: BLE001
        identity = {}
    identity_bits = [
        f"备注「{identity.get('remark')}」" if identity.get("remark") else "",
        f"微信昵称「{identity.get('nick_name') or identity.get('name')}」"
        if (identity.get("nick_name") or identity.get("name")) else "",
        f"微信号 {identity.get('alias')}" if identity.get("alias") else "",
    ]
    identity_line = "；".join(bit for bit in identity_bits if bit)

    # 素材可用性：不可用的类型明确禁止生成，避免写完才发现缺素材
    # 实测：微信启动时会直接删除它无法验证的图片/语音消息（我们写的 6 图 + 1 语音
    # 在重启后被清掉，119 行变 112 行），所以这两类不能生成，除非以后破解。
    PURGED_BY_WECHAT = {"voice"}  # 图片已验证可行（必须带 aeskey），语音仍不支持
    try:
        from . import media_library

        kinds = media_library.available_kinds(account, username)
    except Exception:  # noqa: BLE001
        kinds = {}
    usable = [kind for kind, info in kinds.items() if info.get("usable")]
    unusable = [kind for kind, info in kinds.items() if not info.get("usable")]
    allow_images_env = os.environ.get("WECHAT_TOOL_ALLOW_IMAGES") == "1"
    for kind in PURGED_BY_WECHAT:
        if kind == "image" and allow_images_env:
            continue
        if kind in usable:
            usable.remove(kind)
        if kind not in unusable:
            unusable.append(kind)
    media_line = ""
    if usable or unusable:
        media_line = (
            "可用媒体类型：" + ("、".join(usable) if usable else "无")
            + ("；不可用（不要生成）：" + "、".join(unusable) if unusable else "")
            + "\n"
        )

    prompt = (
        f"目标会话：{display}\n"
        + (f"对方身份信息：{identity_line}\n" if identity_line else "")
        + media_line
        + "角色对应（务必遵守）：\n"
        "  - 「我」= 本机用户本人（这个会话的账号主人）\n"
        f"  - 「对方」= {display}{'（形象见上）' if persona_note else '（没有提供形象，按真实聊天语气模仿）'}\n"
        "  - 「对方形象」只描述「对方」这个人；「我」的台词按用户要求写\n"
        f"开始时间戳：{start}（北京时间 {time.strftime('%Y-%m-%d %H:%M', time.localtime(start))}）\n"
        f"用户要求：{instruction}\n\n"
        f"参考真实聊天（最近 {len(recent)} 条，模仿语气和节奏，不要照抄内容）：\n{_transcript(recent)}\n\n"
        f"请生成不超过 {max_items} 条消息，只输出 JSON，不要解释，不要代码围栏：\n"
        '{"messages":[{"sender":"me"或"peer","type":"text|sticker|voice|call|image",'
        '"content":"文本内容（非文本可留空或写[表情]/[语音]）","offset_seconds":相对开始的秒数}],'
        '"notes":"一句话说明你做了什么"}'
    )
    result = await ai_service.chat(
        [
            {"role": "system", "content": _compose_system(settings, persona_note, display)},
            {"role": "user", "content": prompt},
        ],
        temperature=0.8,
    )
    plan = _normalize_plan(_extract_json(result["reply"]), start, max_items)
    for item in plan["messages"]:
        if int(item["create_time"]) < min_ts + 60:
            item["create_time"] = min_ts + 60 + int(item.get("offset_seconds") or 0)
        if int(item["create_time"]) > int(time.time()) + 3600:
            item["create_time"] = int(time.time())
    plan.update(
        {
            "ok": True,
            "account": account,
            "username": username,
            "chat_name": display,
            "start_time": start,
            "context": {
                "recent_messages": len(recent),
                "persona_used": bool(persona_note),
                "knowledge_chars": len(str(settings.get("knowledge") or "")),
                "model": result.get("model"),
            },
        }
    )
    return plan


async def learn_persona(account: str, username: str, chat_name: str = "", sample: int = 120) -> dict[str, Any]:
    messages = await fetch_messages(account, username, limit=max(20, min(sample, 200)))
    if not messages:
        raise AgentError("这个会话没有读到消息，无法学习。")
    settings = ai_service.load_settings()
    prompt = (
        f"下面是「{chat_name or username}」这个人的真实发言（我方已标为“我”，忽略“我”的部分）。\n"
        "请提炼这个人的说话风格，供以后模仿。要求：300 字以内，用要点写：\n"
        "- 称呼与口头禅\n- 句长与标点习惯\n- 表情/语气词使用\n- 常聊话题与关心点\n"
        "- 情绪与催促方式\n- 明确不要学的特征\n\n"
        f"聊天记录：\n{_transcript(messages, 9000)}"
    )
    result = await ai_service.chat(
        [
            {"role": "system", "content": _compose_system(settings, "")},
            {"role": "user", "content": prompt},
        ],
        temperature=0.4,
    )
    text = str(result.get("reply") or "").strip()
    if not text:
        raise AgentError("模型返回空内容。")
    text = text[:2000]
    settings["personas"] = dict(settings.get("personas") or {})
    settings["personas"][username] = {"text": text, "updated_at": int(time.time()), "chat_name": chat_name}
    ai_service.save_settings({"personas": settings["personas"]})
    return {"ok": True, "username": username, "persona": text, "sample": len(messages)}


def _split_runs(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """把方案切成连续的文本段和单个媒体条目。

    文本连续段用 append_text_messages 一次写（一次备份），媒体仍逐条克隆
    （每条都必须复用一条真实存在的同类消息）。
    """
    runs: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for item in items:
        kind = str(item.get("type") or "text").strip().lower()
        if kind == "text":
            current.append(item)
            continue
        if current:
            runs.append(current)
            current = []
        runs.append([item])
    if current:
        runs.append(current)
    return runs


def _probe_work_dir(account: Optional[str]) -> Any:
    """图片文件探测用的临时目录（与 wechat_db_write 的工作目录一致）。"""
    name, _db, _key = wdb._account_db(account)
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    return work


def _duration_seconds(text: str) -> int:
    """从「04:20」或「260s」「260」里取通话秒数；取不到返回 0。"""
    raw = str(text or "").strip()
    if not raw:
        return 0
    m = re.search(r"(\d{1,3})\s*[:：]\s*(\d{1,2})", raw)
    if m:
        minutes, seconds = int(m.group(1)), int(m.group(2))
        total = minutes * 60 + seconds
    else:
        m = re.search(r"(\d{1,5})", raw)
        if not m:
            return 0
        total = int(m.group(1))
    return total if 1 <= total <= 7200 else 0


def execute_plan(
    account: str,
    username: str,
    items: list[dict[str, Any]],
    *,
    confirm: bool,
    progress: "Optional[Callable[[int, int, str], None]]" = None,
) -> dict[str, Any]:
    """按方案写入。连续文本合并成一次写库（一次备份），媒体逐条克隆。"""
    if not confirm:
        raise AgentError("缺少 confirm=true，拒绝写入。")
    if not items:
        raise AgentError("没有要写入的消息。")
    if len(items) > 10000:
        raise AgentError("一次最多写 10000 条，请分批。")

    results: list[dict[str, Any]] = []
    written = 0
    normalized: list[dict[str, Any]] = []
    purged_user_media = 0
    for raw in items:
        sender = "peer" if str(raw.get("sender") or "").lower() == "peer" else "me"
        kind = str(raw.get("type") or "text").strip().lower()
        content = str(raw.get("content") or "").strip()
        lowered = content.lower()
        if kind == "voice":
            # 语音仍不支持（需要真实 SILK 音频 + 服务端引用）；
            # 图片已验证可行：只要载荷带真实 aeskey，就能正常显示。
            purged_user_media += 1
            continue
        if kind in {"transfer", "redpacket"} or "wcpayinfo" in lowered or "<type>2000" in lowered:
            results.append({"ok": False, "error": "转账/红包记录不生成"})
            return {"ok": False, "written": written, "attempted": len(items), "results": results, "stopped": True}
        try:
            create_time = int(raw.get("create_time")) if raw.get("create_time") else None
        except (TypeError, ValueError):
            create_time = None
        _norm = {"sender": sender, "type": kind, "content": content, "create_time": create_time,
                 "sender_username": str(raw.get("sender_username") or "")}
        # 草稿里绑定的具体素材（/sim 里展示给用户的那张）必须带过来
        _media = raw.get("media")
        if isinstance(_media, dict) and _media.get("md5"):
            _norm["media"] = dict(_media)
        normalized.append(_norm)

    # 生成前先用最新库状态重扫一遍素材（微信删聊天记录会连带删图片文件，
    # 旧索引可能指向已不存在的文件），再挑源。
    if any(str(x.get("type")) in MEDIA_KINDS for x in normalized):
        try:
            from . import media_library

            media_library.build_library(account)      # execute_plan 是同步函数
            media_library.build_from_files(account)
            logger.info("[agent] 写入前已刷新素材库")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[agent] 刷新素材库失败（继续用旧索引）：%s", exc)

    # 先预检所有媒体条目能不能找到可复用的源消息。
    # 借不到的就跳过（记进 skipped），其余照写——避免「有一条没素材就整批白写」。
    media_sources: dict[int, dict[str, Any]] = {}  # id(item) -> 源消息
    skipped: list[dict[str, Any]] = []
    if purged_user_media:
        skipped.append({
            "type": "image/voice",
            "reason": f"语音共 {purged_user_media} 条未写入：语音消息暂不支持",
        })
    skip_ids: set[int] = set()
    # 每类素材记住最后一次成功的源：池子选不出时复用它，绝不因为选不到而丢消息
    last_good_source: dict[str, dict[str, Any]] = {}
    used_sources: set[tuple[str, int]] = set()  # 已经用过的素材，避免重复
    # 这两类微信会在启动时清理（无法验证的媒体），写了也白写
    PURGED_TYPES = {"image", "voice"}
    for item in normalized:
        if item["type"] == "text":
            continue
        try:
            try:
                # 草稿里已经绑定了具体素材（/sim 里看到并确认过的那张），就用它
                bound = item.get("media") or {}
                if bound.get("md5") and item["type"] in ("image", "sticker"):
                    if bound.get("src_chat") and bound.get("src_local_id"):
                        media_sources[id(item)] = {
                            "table": wdb._chat_table_for(str(bound["src_chat"])),
                            "local_id": int(bound["src_local_id"]),
                            "kind": item["type"],
                            "source_username": str(bound["src_chat"]),
                            "from": "bound",
                        }
                        raise _BoundSource()
                picked = wdb.resolve_media_source(account, username, item["type"])
                media_sources[id(item)] = picked
            except Exception:  # noqa: BLE001 - 会话里没有（或没有表）：退回素材库
                # 这个会话没有同类消息：从全账号素材库里借一条。
                # 语音/视频的媒体文件命名规则不同（图片已经会连文件一起搬），跨会话借用会显示成
                # 占位（加载圈），所以只有表情和通话记录允许跨会话。
                if item["type"] not in {"sticker", "call", "image"}:
                    raise
                from . import media_library

                try:
                    media_sources[id(item)] = media_library.pick_source(
                        account, username, item["type"], exclude=used_sources
                    )
                except wdb.EditBlocked:
                    media_library.build_library(account)  # execute_plan 是同步函数，直接调用
                    try:
                        media_sources[id(item)] = media_library.pick_source(
                            account, username, item["type"], exclude=used_sources
                        )
                    except wdb.EditBlocked:
                        # 素材数量少于消息条数时允许重复借用：宁可同一张图出现两次，
                        # 也不要把后面几十条图片整批跳过（之前就是这样丢图的）
                        try:
                            media_sources[id(item)] = media_library.pick_source(
                                account, username, item["type"], exclude=set()
                            )
                        except wdb.EditBlocked:
                            reuse = last_good_source.get(item["type"])
                            if reuse is None:
                                raise
                            logger.info("[agent] 素材池取尽，复用上一次成功的 %s 源", item["type"])
                            media_sources[id(item)] = reuse
        except _BoundSource:
            pass
        except Exception as exc:  # noqa: BLE001
            # 实在借不到：跳过这一条（不整批失败），写入其他条目并报告跳过项
            skip_ids.add(id(item))
            skipped.append({"type": item["type"], "reason": str(exc)[:160]})
            logger.warning("[agent] 跳过缺少素材的条目 type=%s: %s", item["type"], exc)
        picked_now = media_sources.get(id(item))
        if picked_now:
            last_good_source[item["type"]] = picked_now
        # 图片源必须同时有主图和缩略图，缺一个写进去必然显示异常 → 直接跳过
        # 注意：_image_files_by_index 的第一参是**会话 wxid**，不是 Msg_ 表名
        if picked_now and item["type"] == "image":
            _src_chat = str(picked_now.get("source_username") or username)
            try:
                _files = wdb._image_files_by_index(
                    account, _src_chat, int(picked_now.get("local_id") or 0), _probe_work_dir(account)
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[agent] 图片源文件探测失败（不跳过，照常尝试克隆）：%s", str(exc)[:80])
                _files = {}
            # 只有明确查到文件清单、且缺主图/缩略图时才跳过；查不到就不拦
            if _files and not (_files.get(131073) and _files.get(262145)):
                skip_ids.add(id(item))
                skipped.append({"type": "image", "reason": "源图缺主图或缩略图，放进去也显示不出来"})
                picked_now = None
        if picked_now:
            used_sources.add((str(picked_now.get("table")), int(picked_now.get("local_id") or 0)))

    image_local_ids: list[int] = []
    stopped_reason = ""
    total_items = len(items)
    done_items = 0
    index = 0
    for raw_run in _split_runs(normalized):
        if progress is not None:
            try:
                progress(done_items, total_items, "writing")
            except Exception:  # noqa: BLE001
                pass
        done_items += len(raw_run)
        run = [entry for entry in raw_run if id(entry) not in skip_ids]
        if not run:
            continue
        index += 1
        try:
            if run and run[0]["type"] == "text":
                payload = [
                    {
                        "content": item["content"],
                        "as_sender": item["sender"],
                        "create_time": item["create_time"],
                        "sender_username": item["sender_username"],
                    }
                    for item in run
                    if item["content"]
                ]
                if not payload:
                    continue
                out = wdb.append_text_messages(account, username, payload, confirm=True)
                written += int(out.get("count") or len(payload))
                results.append({"batch": index, "ok": True, "type": "text", "count": len(payload),
                                "first_local_id": out.get("first_local_id"), "last_local_id": out.get("last_local_id")})
            else:
                item = run[0]
                # 单条媒体失败不能拖垮整批：记进 skipped 继续写后面的
                try:
                    source = media_sources.get(id(item)) or wdb.resolve_media_source(account, username, item["type"])
                    out = wdb.clone_message(
                        account, source["table"], source["local_id"],
                        confirm=True, username=username,
                        source_username=str(source.get("source_username") or username),
                        as_sender=item["sender"],
                        create_time=item["create_time"],
                    )
                    written += 1
                    results.append({"batch": index, "ok": True, "type": item["type"],
                                    "local_id": out.get("local_id"), "source_local_id": source["local_id"]})
                    # 图片先记 local_id，循环结束后一次性登记 hardlink（单条写会互相覆盖）
                    if item["type"] == "image" and out.get("local_id"):
                        image_local_ids.append(int(out["local_id"]))
                    # 通话的时长要按草稿里写的来（克隆只复制了源消息的时长）
                    if item["type"] == "call":
                        seconds = _duration_seconds(item.get("content") or "")
                        if seconds and out.get("table") and out.get("local_id"):
                            try:
                                wdb.apply_edits(
                                    account,
                                    [{"table": out["table"], "local_id": int(out["local_id"]),
                                      "call_duration": int(seconds),
                                      "create_time": item.get("create_time")}],
                                    confirm=True,
                                    allow_wechat_running=True,
                                )
                                results[-1]["call_duration"] = int(seconds)
                            except Exception as dur_exc:  # noqa: BLE001
                                results[-1]["call_duration_error"] = str(dur_exc)[:120]
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[agent] 单条写库失败被跳过 type=%s sender=%s time=%s: %s",
                                   item["type"], item["sender"], item["create_time"], str(exc)[:200])
                    skipped.append({"type": item["type"], "reason": str(exc)[:160]})
                    results.append({"batch": index, "ok": False, "type": item["type"],
                                    "error": str(exc)[:160], "skipped_item": True})
                    continue
        except Exception as exc:  # noqa: BLE001
            # 这条以前静默 break，导致「导入只写了一半却看不到原因」
            logger.error("[agent] 第 %s 批写库失败，中止后续写入：%s", index, str(exc)[:300])
            results.append({"batch": index, "ok": False, "error": str(exc)[:300]})
            stopped_reason = str(exc)[:300]
            break

    # 会话预览对齐到真实最后一条（追加+克隆混合写时容易停在中间）
    try:
        wdb.sync_session_summary(account, username)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[agent] 会话预览同步失败：%s", exc)

    # 缩略图必须重建：源图的 _t.dat 有的本身就是坏的（末尾不是 FFD9），
    # 直接复制过去微信不画（气泡空白）。这里统一从主图重新生成完整 JPEG。
    if image_local_ids:
        try:
            thumb_res = wdb.rebuild_thumbnails(account, username, image_local_ids)
            logger.info("[agent] 缩略图重建：%s 张（跳过 %s）", thumb_res.get("rebuilt"), thumb_res.get("skipped"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[agent] 缩略图重建失败：%s", exc)

    # 图片 hardlink 一次性登记：不登记微信就按 md5 找不到文件（App 有、微信空白）
    if image_local_ids:
        try:
            bulk = wdb.register_images_bulk(account, username, image_local_ids)
            logger.info("[agent] 图片 hardlink 已登记：%s 条", bulk.get("count"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[agent] 图片 hardlink 登记失败：%s", exc)

    # 逐条自检：图片要能显示必须五项全过，不合格的明确报出来
    image_problems: list[dict[str, Any]] = []
    for _lid in image_local_ids:
        try:
            _check = wdb.verify_image_message(account, username, _lid)
        except Exception as exc:  # noqa: BLE001
            image_problems.append({"local_id": _lid, "problems": [f"校验异常：{str(exc)[:60]}"]})
            continue
        if not _check.get("ok"):
            image_problems.append({"local_id": _lid, "problems": _check.get("problems") or []})
    if image_problems:
        logger.warning("[agent] 图片自检不通过 %s 条：%s", len(image_problems), image_problems[:3])

    return {
        "ok": written >= len(items) - len(skipped),
        "written": written,
        "attempted": len(items),
        "batches": len(results),
        "results": results,
        "skipped": skipped,
        "stopped": written < len(items) - len(skipped),
        "image_problems": image_problems,
        "stopped_reason": stopped_reason,
    }


def _spread_times(items: list[dict[str, Any]], start_ts: int, end_ts: int) -> None:
    """把消息铺满 [start_ts, end_ts]：按月/周分段，而不是全挤在几天里。

    之前按「段间隔 2-20 小时」排，9 个月的跨度实际只铺了十几天。现在改成：
    先按 8-14 条一段估出段数，再把段起点均匀分布在整段时间上，段内 20-180 秒。
    """
    import math
    import random

    if not items:
        return
    span = max(3600, int(end_ts) - int(start_ts))
    rng = random.Random(len(items) * 131 + int(start_ts) % 97)
    per_seg = rng.randint(8, 14)
    segment_count = max(1, math.ceil(len(items) / per_seg))
    slot = span / segment_count
    index = 0
    for seg in range(segment_count):
        if index >= len(items):
            break
        seg_start = int(start_ts + slot * seg + rng.uniform(0, slot * 0.45))
        offset = 0
        count = min(per_seg, len(items) - index)
        for _ in range(count):
            item = items[index]
            offset += rng.randint(20, 180)
            item["create_time"] = min(seg_start + offset, int(end_ts))
            item["offset_seconds"] = max(0, item["create_time"] - int(start_ts))
            index += 1


async def bulk_generate(
    account: str,
    username: str,
    instruction: str,
    *,
    total: int,
    batch_size: int = 200,
    start_time: Optional[int] = None,
    chat_name: str = "",
) -> dict[str, Any]:
    """分批生成（每批 ≤batch_size 条），返回全部条目。

    单次模型调用写不出上千条，所以这里循环：每轮带上"已有多少条、不要重复"，
    直到凑够 total 或模型连续两轮没有新增。
    """
    total = max(1, min(int(total or 60), 10000))
    batch_size = max(10, min(int(batch_size or 200), 500))
    start = int(start_time or time.time())
    if os.environ.get("WECHAT_TOOL_IGNORE_ADD_TIME") == "1":
        min_ts = 0
    else:
        min_ts = await chat_min_ts(account, username)
    if start < min_ts + 600:
        start = min_ts + 600
    all_items: list[dict[str, Any]] = []
    rounds: list[dict[str, Any]] = []
    cursor = start
    stale_rounds = 0
    while len(all_items) < total:
        want = min(batch_size, total - len(all_items))
        hint = instruction
        if all_items:
            tail = " / ".join(item["content"] for item in all_items[-6:] if item.get("content"))[:400]
            hint = (
                f"{instruction}\n（继续写，已写过 {len(all_items)} 条，不要重复。前几条是：{tail}）"
            )
        try:
            plan = await plan_chat(
                account, username, hint,
                start_time=cursor, max_items=want, chat_name=chat_name,
            )
        except Exception as exc:  # noqa: BLE001
            rounds.append({"ok": False, "error": str(exc)[:300], "generated": 0})
            break
        got = plan.get("messages") or []
        if not got:
            stale_rounds += 1
            if stale_rounds >= 2:
                break
            continue
        stale_rounds = 0
        all_items.extend(got)
        cursor = int(got[-1]["create_time"]) + 30
        rounds.append({"ok": True, "generated": len(got)})
        if len(all_items) >= total:
            break
    # 把时间铺到 [start, 现在] 上：800 条要覆盖一个月，不能都挤在一小时里。
    end_ts = min(int(time.time()) - 300, int(start) + 400 * 86400)
    if end_ts <= int(start) + 3600:
        end_ts = int(start) + 3600
    _spread_times(all_items, int(start), int(end_ts))
    for item in all_items:
        if int(item["create_time"]) < min_ts + 60:
            item["create_time"] = min_ts + 60
            item["offset_seconds"] = max(0, item["create_time"] - int(start))

    return {
        "ok": bool(all_items),
        "generated": len(all_items),
        "target": total,
        "rounds": rounds,
        "messages": all_items,
        "context": {"start_time": start, "end_time": end_ts, "batch_size": batch_size},
    }


async def plan_and_preview(**kwargs: Any) -> dict[str, Any]:
    return await plan_chat(**kwargs)


__all__ = [
    "AgentError",
    "bulk_generate",
    "execute_plan",
    "fetch_messages",
    "fetch_sessions",
    "learn_persona",
    "plan_chat",
]
