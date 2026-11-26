"""模拟聊天草稿：把「写出来的聊天记录」存在本地，可以随便改，确认后再导进真实好友会话。

设计要点
- 草稿与微信库完全隔离：编辑、排序、改时间、换媒体都只动 output/sim_chats/<id>.json
- 导入时才走 ai_agent.execute_plan（复用已验证的克隆/写库链路）
- 模板解析支持我们自己的格式：
    ## == 2025-06-06 14:20 ==
    我：今天几点开播
    泡面：[表情包: 翻白眼]
    我：[图片: 封面草稿·黑底金边]
"""

from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path
from typing import Any, Optional

from .app_paths import get_output_dir

DRAFT_SUBDIR = "sim_chats"

# 模板标记 -> 消息类型
MARKER_TYPES = {
    "图片": "image",
    "表情包": "sticker",
    "语音": "voice",
    "通话": "call",
    "视频": "video",
    "链接": "text",
}
TYPE_LABELS = {v: k for k, v in MARKER_TYPES.items()}

MEDIA_RE = re.compile(r"^\[(?P<marker>图片|表情包|语音|通话|视频|链接)\s*[:：]\s*(?P<body>.*?)\]$")
DATE_RE = re.compile(r"^#{0,3}\s*==\s*(?P<date>.*?)\s*==\s*$")
LINE_RE = re.compile(r"^(?P<who>[^：:]{1,12})[：:](?P<body>.*)$")
TIME_IN_DATE = re.compile(r"(?P<y>\d{4})?[-/年]?(?P<m>\d{1,2})[-/月](?P<d>\d{1,2})日?\s*(?P<H>\d{1,2})[:：.](?P<M>\d{2})?")


def draft_dir() -> Path:
    path = get_output_dir() / DRAFT_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def _draft_path(draft_id: str) -> Path:
    safe = re.sub(r"[^0-9a-zA-Z_-]", "", str(draft_id or ""))
    if not safe:
        raise ValueError("draft_id 非法")
    return draft_dir() / f"{safe}.json"


def new_id() -> str:
    return f"sim-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"


# ---------------------------------------------------------------- 模板解析
def _parse_header_time(raw: str, fallback_year: int = 2025) -> Optional[int]:
    """把 '2025-06-06 14:20' / '6月6日 14:20' 解析成时间戳。"""
    text = str(raw or "").strip()
    if not text:
        return None
    m = re.search(
        r"(?:(?P<y>\d{4})\s*[-/年]\s*)?(?P<m>\d{1,2})\s*[-/月]\s*(?P<d>\d{1,2})\s*日?"
        r"(?:\s*(?P<H>\d{1,2})\s*[:：.．]\s*(?P<M>\d{1,2}))?",
        text,
    )
    if not m:
        return None
    year = int(m.group("y") or fallback_year)
    month = int(m.group("m") or 1)
    day = int(m.group("d") or 1)
    hour = int(m.group("H") or 12)
    minute = int(m.group("M") or 0)
    try:
        return int(time.mktime((year, month, day, hour, minute, 0, 0, 0, -1)))
    except (ValueError, OverflowError):
        return None


def parse_template(text: str, *, default_year: int = 2025) -> dict[str, Any]:
    """把模板文本解析成草稿消息列表。

    时间规则：每个「== 日期 时间 ==」段落头重置段内计数，
    段内第 n 条 = 段落头时间 + (n-1)*45 秒。
    早先版本用全局计数，导致后面的段落被推出去几十小时、时间线上挤成一团。
    """
    messages: list[dict[str, Any]] = []
    peer_names: list[str] = []
    cursor: Optional[int] = None
    block_index = 0
    seq = 0

    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        header = DATE_RE.match(line)
        if header:
            parsed = _parse_header_time(header.group("date"), default_year)
            if parsed:
                cursor = parsed
                block_index = 0
            continue

        m = LINE_RE.match(line)
        if not m:
            continue
        who = m.group("who").strip()
        body = m.group("body").strip()
        if not body:
            continue

        sender = "me" if who in {"我", "六六", "运营"} else "peer"
        if sender == "peer":
            peer_names.append(who)

        kind = "text"
        content = body
        media = MEDIA_RE.match(body)
        if media:
            marker = media.group("marker")
            kind = MARKER_TYPES.get(marker, "text")
            content = media.group("body").strip()
            if kind == "call":
                content = content or "03:00"

        seq += 1
        block_index += 1
        if cursor is None:
            create_time = None
        else:
            create_time = cursor + (block_index - 1) * 45
        messages.append(
            {
                "id": f"m{seq}",
                "sender": sender,
                "type": kind,
                "content": content,
                "create_time": create_time,
                "raw": body,
            }
        )

    peer_name = ""
    if peer_names:
        # 取出现最多的那个（过滤掉「我」）
        counts: dict[str, int] = {}
        for name in peer_names:
            counts[name] = counts.get(name, 0) + 1
        peer_name = max(counts.items(), key=lambda kv: kv[1])[0]

    return {
        "messages": messages,
        "peer_name": peer_name,
        "peer_names": sorted(set(peer_names)),
    }


def build_draft(
    *,
    title: str = "",
    text: str = "",
    peer_name: str = "",
    messages: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    parsed = parse_template(text) if text else {"messages": [], "peer_name": "", "peer_names": []}
    final_messages = messages if messages is not None else parsed["messages"]
    now = int(time.time())
    draft = {
        "id": new_id(),
        "title": title or (parsed.get("peer_name") or "未命名") + " 的聊天",
        "peer_name": peer_name or parsed.get("peer_name") or "",
        "peer_placeholder": "{{主播}}",
        "messages": final_messages,
        "message_count": len(final_messages),
        "created_at": now,
        "updated_at": now,
    }
    return draft


def normalize_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index, raw in enumerate(messages or [], start=1):
        if not isinstance(raw, dict):
            continue
        sender = "peer" if str(raw.get("sender") or "").lower() == "peer" else "me"
        kind = str(raw.get("type") or "text").strip().lower()
        if kind not in {"text", "image", "sticker", "voice", "call", "video"}:
            kind = "text"
        content = str(raw.get("content") or "").strip()
        if kind == "text" and not content:
            continue
        try:
            create_time = int(raw["create_time"]) if raw.get("create_time") else None
        except (TypeError, ValueError):
            create_time = None
        item = {
            "id": str(raw.get("id") or f"m{index}"),
            "sender": sender,
            "type": kind,
            "content": content,
            "create_time": create_time,
        }
        if raw.get("media_md5"):
            item["media_md5"] = str(raw["media_md5"])
        out.append(item)
    return out


# ---------------------------------------------------------------- 存取
def list_drafts() -> list[dict[str, Any]]:
    items = []
    for path in sorted(draft_dir().glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        items.append(
            {
                "id": data.get("id"),
                "title": data.get("title"),
                "peer_name": data.get("peer_name"),
                "message_count": data.get("message_count", len(data.get("messages") or [])),
                "updated_at": data.get("updated_at"),
            }
        )
    items.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    return items


def load_draft(draft_id: str) -> dict[str, Any]:
    path = _draft_path(draft_id)
    if not path.is_file():
        raise FileNotFoundError(f"草稿不存在：{draft_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_draft(draft: dict[str, Any]) -> dict[str, Any]:
    messages = normalize_messages(draft.get("messages") or [])
    draft["messages"] = messages
    draft["message_count"] = len(messages)
    draft["updated_at"] = int(time.time())
    _draft_path(draft["id"]).write_text(
        json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return draft


def delete_draft(draft_id: str) -> None:
    path = _draft_path(draft_id)
    if path.is_file():
        path.unlink()


# ---------------------------------------------------------------- 导入真实会话
def to_plan_items(draft: dict[str, Any], *, start_time: Optional[int] = None) -> list[dict[str, Any]]:
    """草稿消息 -> execute_plan 认识的 items。

    关键：**不能强行把时间改成单调递增**。
    模板本身不一定是按时间排的（OCR 出来的段落顺序是乱的），
    早先版本用 `max(ct, cursor+1)` 兜底，结果所有消息被压成一秒一条、挤在最后一天。
    现在：保留每条自己的时间；只有真正没时间的才按上一条 +30 秒补；
    最后按时间稳定排序后再写，微信按 sort_seq 展示，顺序自然是对的。
    """
    messages = draft.get("messages") or []
    base = int(start_time) if start_time else None
    if base is None:
        first = next((m.get("create_time") for m in messages if m.get("create_time")), None)
        base = int(first) if first else int(time.time())

    prepared: list[tuple[int, int, dict[str, Any]]] = []
    last_known = base
    for order, msg in enumerate(messages):
        ct = msg.get("create_time")
        try:
            ct = int(ct) if ct else None
        except (TypeError, ValueError):
            ct = None
        if ct is None:
            ct = last_known + 30
        last_known = max(last_known, ct) if ct >= last_known else last_known
        prepared.append((ct, order, msg))

    # 按时间排序（同一时间保持原顺序）
    prepared.sort(key=lambda item: (item[0], item[1]))

    items = []
    for index, (ct, _order, msg) in enumerate(prepared, start=1):
        items.append(
            {
                "index": index,
                "sender": msg.get("sender") or "me",
                "type": msg.get("type") or "text",
                "content": msg.get("content") or "",
                "create_time": int(ct),
            }
        )
    return items
