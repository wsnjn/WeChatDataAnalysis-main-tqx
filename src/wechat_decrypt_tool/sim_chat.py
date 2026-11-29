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
        # 绑定的具体素材（/sim 里显示的那张图），必须保留，否则保存即丢
        media = raw.get("media")
        if isinstance(media, dict) and media.get("md5"):
            keep = {"kind": str(media.get("kind") or kind), "md5": str(media["md5"]),
                    "mode": str(media.get("mode") or "")}
            if media.get("src_chat"):
                keep["src_chat"] = str(media["src_chat"])
            if media.get("src_local_id"):
                keep["src_local_id"] = int(media["src_local_id"])
            item["media"] = keep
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


def sort_messages(draft: dict[str, Any]) -> dict[str, Any]:
    """按 create_time 稳定排序草稿消息（同一秒保持原顺序）。

    保存时调用，保证「界面顺序 / 文件顺序 / 写入微信顺序」三者一致。
    """
    messages = draft.get("messages")
    if not isinstance(messages, list) or len(messages) < 2:
        return draft
    indexed = list(enumerate(messages))

    def key(item: tuple[int, dict[str, Any]]) -> tuple[int, int]:
        order, msg = item
        try:
            ts = int(msg.get("create_time") or 0)
        except (TypeError, ValueError):
            ts = 0
        return (ts, order)

    indexed.sort(key=key)
    draft["messages"] = [msg for _order, msg in indexed]
    return draft


def save_draft(draft: dict[str, Any]) -> dict[str, Any]:
    messages = normalize_messages(draft.get("messages") or [])
    draft["messages"] = messages
    # 保存即排序：保证文件顺序 = 导入顺序，避免「界面改了时间但写入还是老顺序」
    sort_messages(draft)
    messages = draft["messages"]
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


# ---------------------------------------------------------------- 自动补媒体
STICKER_AFTER = (
    "好的", "好", "明白", "行", "对", "谢谢", "哈哈", "笑死", "知道了", "可以", "收到",
    "嗯", "没问题", "懂了", "是吗", "真的", "也是", "太好了", "厉害", "牛", "稳", "晚安",
)
PRAISE_WORDS = ("不错", "厉害", "漂亮", "稳住", "挺好的", "可以啊", "涨了", "高了", "牛", "顶")
IMAGE_WORDS = (
    "封面", "标题", "歌单", "截图", "排班", "海报", "预告", "作品", "视频",
    "数据", "榜单", "流水", "人气", "段位", "后台", "报名", "活动", "直播间",
    "合同", "协议", "签约", "提现", "税", "机票", "酒店", "灯光", "设备",
)
VOICE_WORDS = ("累", "辛苦", "睡了", "晚安", "下播", "难受", "烦", "想哭", "崩溃", "气死")
CALL_WORDS = (
    "电话", "急", "赶紧", "说不清", "打给你", "打电话", "语音说", "方便电话",
    "接一下", "打给我", "当面说",
)

STICKER_POOL = (
    "点头", "捂脸笑", "鼓掌", "比心", "看戏", "猫猫叹气", "加油", "无语", "笑哭",
    "震惊", "吃瓜", "竖大拇指", "拍桌笑", "委屈巴巴", "晚安", "抱抱",
)
IMAGE_POOL = (
    "直播间封面草稿", "今日榜单截图", "排班表截图", "歌单整理", "后台数据截图",
    "活动报名页截图", "合同截图", "结算明细截图", "机票截图", "灯光设备照片",
)
VOICE_POOL = ("8s", "12s", "18s", "25s", "31s")
CALL_POOL = ("01:24", "02:18", "03:40", "05:49", "08:12", "12:06")


def _pick_media_for(
    msg: dict[str, Any],
    prev: Optional[dict[str, Any]],
    used: dict[str, int],
    caps: dict[str, int],
) -> Optional[dict[str, Any]]:
    """按上下文挑一条该插的媒体；不需要就返回 None。"""
    sender = str(msg.get("sender") or "me")
    text = str(msg.get("content") or "")
    hour = 0
    if msg.get("create_time"):
        try:
            hour = int(time.localtime(int(msg["create_time"])).tm_hour)
        except (ValueError, OSError, OverflowError):
            hour = 0

    def _make(kind: str, content: str, who: str, gap: int) -> Optional[dict[str, Any]]:
        if used.get(kind, 0) >= caps.get(kind, 999):
            return None
        used[kind] = used.get(kind, 0) + 1
        return {
            "id": f"auto-{kind}-{used[kind]}-{msg.get('id')}",
            "sender": who,
            "type": kind,
            "content": content,
            "create_time": int(msg.get("create_time") or int(time.time())) + gap,
            "auto": True,
        }

    # 图片：聊到封面/数据/合同/结算这类需要看图的话题
    if len(text) >= 6 and any(w in text for w in IMAGE_WORDS):
        desc = next((w for w in IMAGE_WORDS if w in text), "资料")
        who = "peer" if (sender == "peer" and desc in ("歌单", "作品", "视频", "机票", "酒店")) else "me"
        made = _make("image", f"{desc}相关截图", who, 20)
        if made:
            return made

    # 通话：说急了 / 说不清 / 深夜还在纠结
    if any(w in text for w in CALL_WORDS) or (
        hour >= 23 and any(w in text for w in ("怎么办", "咋办", "说不清"))
    ):
        made = _make("call", CALL_POOL[used.get("call", 0) % len(CALL_POOL)], "peer", 40)
        if made:
            return made

    # 语音：深夜或情绪化的时候，对方发
    if sender == "peer" and len(text) >= 4 and (
        any(w in text for w in VOICE_WORDS) or (hour >= 23 and any(w in text for w in ("我", "你")))
    ):
        made = _make("voice", VOICE_POOL[used.get("voice", 0) % len(VOICE_POOL)], "peer", 15)
        if made:
            return made

    # 表情包：对方应答之后 / 我夸完之后
    if sender == "peer" and len(text) <= 14 and any(text.startswith(w) or w in text for w in STICKER_AFTER):
        made = _make("sticker", STICKER_POOL[used.get("sticker", 0) % len(STICKER_POOL)], "peer", 12)
        if made:
            return made
    if sender == "me" and len(text) <= 18 and any(w in text for w in PRAISE_WORDS):
        made = _make("sticker", STICKER_POOL[used.get("sticker", 0) % len(STICKER_POOL)], "me", 12)
        if made:
            return made

    return None


def fill_media(
    draft: dict[str, Any],
    *,
    max_media: int = 240,
    min_gap: int = 4,
    replace_existing: bool = False,
    caps: Optional[dict[str, int]] = None,
) -> dict[str, Any]:
    """按上下文规则给草稿插入表情包/图片/语音/通话。

    min_gap：两条媒体之间至少隔多少条普通消息，避免刷屏。
    caps：每种媒体的数量上限（默认 表情 60 / 图片 20 / 语音 20 / 通话 8）。
    replace_existing=true 时先清掉以前自动插入的媒体，避免重复叠加。
    """
    caps = caps or {"sticker": 130, "image": 45, "voice": 40, "call": 22}
    messages = [
        m for m in (draft.get("messages") or [])
        if not (replace_existing and m.get("auto"))
    ]
    used: dict[str, int] = {}
    out: list[dict[str, Any]] = []
    since_media = 10_000
    added = {"image": 0, "sticker": 0, "voice": 0, "call": 0}
    total_added = 0

    for index, msg in enumerate(messages):
        out.append(msg)
        since_media += 1
        if total_added >= max_media:
            continue
        if str(msg.get("type") or "text") != "text":
            continue
        if since_media < min_gap:
            continue
        prev = messages[index - 1] if index else None
        media = _pick_media_for(msg, prev, used, caps)
        if not media:
            continue
        out.append(media)
        added[media["type"]] = added.get(media["type"], 0) + 1
        total_added += 1
        since_media = 0

    draft["messages"] = out
    draft["message_count"] = len(out)
    return {"added": added, "total": total_added, "message_count": len(out)}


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
        entry = {
            "index": index,
            "sender": msg.get("sender") or "me",
            "type": msg.get("type") or "text",
            "content": msg.get("content") or "",
            "create_time": int(ct),
        }
        # 草稿里绑定的素材（/sim 显示的那张）要带进写入计划，否则导入会随机挑
        media = msg.get("media")
        if isinstance(media, dict) and media.get("md5"):
            entry["media"] = dict(media)
        items.append(entry)
    return items
