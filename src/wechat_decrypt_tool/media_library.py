"""素材库：把整个账号里的图片 / 表情 / 语音 / 视频 / 通话记录索引起来。

为什么需要：
  * AI 生成聊天记录时，表情、语音、通话这些消息不能凭空造（载荷是 md5/XML），
    必须复用一条真实存在的同类消息；如果目标会话里恰好没有，就会出现“缺数据”。
  * 建一份全账号索引后，任意会话都能借到别处的素材，生成不会再卡在“这个会话没有表情”。

索引结构（output/media_library.json）：
    {
      "account": "wxid_xxx",
      "built_at": 1795..., 
      "chats": {
         "<username>": {
            "name": "...", "remark": "...", "alias": "...",
            "types": {"image": 3, "sticker": 10, "voice": 2, "call": 5, "video": 0},
            "samples": {"sticker": [{"table": "Msg_...", "local_id": 123}, ...], ...}
         }
      },
      "pools": {"sticker": [{"table": "...", "local_id": 0, "username": "..."}], ...},
      "totals": {"sticker": 1234, ...}
    }

只读：构建过程只解密到临时文件，不改任何微信库文件。
"""

from __future__ import annotations

import hashlib
import re
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

from .app_paths import get_output_dir
from .logging_config import get_logger

# 本工具写入的消息 server_id 落在该区间，建库时要排除，避免「发过的表情又被收进库」
SYNTHETIC_MIN = 1_790_000_000_000_000_000
SYNTHETIC_MAX = 2_100_000_000_000_000_000


def sticker_scope_path():
    from .app_paths import get_output_dir

    return get_output_dir() / "sticker_scope.json"


def load_sticker_scope() -> dict:
    p = sticker_scope_path()
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


def save_sticker_scope(chat: str = "", after_ts: int = 0, include_synthetic: bool = False) -> dict:
    data = {
        "chat": str(chat or ""),
        "after_ts": int(after_ts or 0),
        "include_synthetic": bool(include_synthetic),
    }
    p = sticker_scope_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def load_scope() -> dict[str, Any]:
    """素材库的会话范围：sticker_scope.json 优先，library_scope.json 兜底。

    铁律 6：库 = 指定会话的媒体镜像。范围一旦确定，图片和表情都只认这一个会话，
    别的会话（以及解密资源目录里的全账号明文）都不再进库。
    """
    scope: dict[str, Any] = dict(load_sticker_scope() or {})
    if not scope.get("chat"):
        p = get_output_dir() / "library_scope.json"
        try:
            scope.update(json.loads(p.read_text(encoding="utf-8") or "{}") or {})
        except Exception:  # noqa: BLE001
            scope = scope or {}
    return {
        "chat": str(scope.get("chat") or ""),
        "after_ts": int(scope.get("after_ts") or 0),
        "label": str(scope.get("label") or ""),
        # 铁律 5 的开关：默认仍排除本工具写入的合成消息；
        # 置 true 就按「会话里实际有多少」算（面板数字 = 微信里看到的条数）。
        "include_synthetic": bool(scope.get("include_synthetic") or False),
    }


from . import wechat_db_write as wdb

logger = get_logger(__name__)

LIBRARY_FILENAME = "media_library.json"
TYPE_BY_KIND = {"image": 3, "voice": 34, "video": 43, "sticker": 47, "call": 50}
KIND_BY_TYPE = {value: key for key, value in TYPE_BY_KIND.items()}
SAMPLES_PER_CHAT = 20
POOL_MAX = 3000
# 范围确定后表情要「一个不少」，20 条的上限会把真实表情截掉一半
STICKER_SCOPE_LIMIT = 500
IMAGE_PLAINTEXT_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
# 微信 .dat 文件头：原图/缩略图的落盘字节数 = 载荷里记录的长度 + 这个固定头部
WECHAT_DAT_HEADER = 31


def library_path() -> Path:
    return get_output_dir() / LIBRARY_FILENAME


def load_library(account: Optional[str] = None) -> dict[str, Any]:
    path = library_path()
    if not path.is_file():
        return {"account": "", "built_at": 0, "chats": {}, "pools": {}, "totals": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[media] 读取素材库失败：%s", exc)
        return {"account": "", "built_at": 0, "chats": {}, "pools": {}, "totals": {}}
    if account and data.get("account") and str(data["account"]) != str(account):
        # 账号不匹配就当没有，等重建
        return {"account": str(account), "built_at": 0, "chats": {}, "pools": {}, "totals": {}}
    data.setdefault("chats", {})
    data.setdefault("pools", {})
    data.setdefault("totals", {})
    return data


def _table_for(username: str) -> str:
    return "Msg_" + hashlib.md5(str(username).encode("utf-8")).hexdigest()


MIN_IMAGE_BYTES = 4 * 1024  # 4KB：只要不是空壳就收进库（图片已不用于克隆，只做预览/标注）


def _image_files(db_path: Path, chat: str, payload_text: str) -> list[Path]:
    match = re.search(r'md5="([0-9a-fA-F]{32})"', payload_text or "")
    if not match:
        return []
    media_id = match.group(1).lower()
    account_dir = Path(db_path).parent.parent.parent
    src_dir = account_dir / "msg" / "attach" / hashlib.md5(str(chat).encode("utf-8")).hexdigest()
    if not src_dir.is_dir():
        return []
    return list(src_dir.glob(f"*/Img/{media_id}*"))


def _image_asset_exists(db_path: Path, chat: str, payload_text: str) -> bool:
    """图片文件是否真的在源会话目录里，而且**够完整**（不是 10KB 的缩略图）。

    实测：只有缩略图时（13KB），微信放进别的会话会显示蓝色「图片」占位框。
    """
    files = _image_files(db_path, chat, payload_text)
    if not files:
        return False
    biggest = max(files, key=lambda p: p.stat().st_size if p.exists() else 0)
    try:
        return biggest.stat().st_size >= MIN_IMAGE_BYTES
    except OSError:
        return False



def _resource_plaintext(account: Optional[str], md5: str) -> bool:
    """解密资源目录里有没有这张图的明文（有就能预览，但能不能发送另说）。"""
    return _resource_file(account, md5) is not None


def _save_library_raw(data: dict[str, Any]) -> None:
    path = library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

def remove_item(account, kind: str, md5: str) -> dict:
    """从素材库删除指定 md5 的素材（递归清理所有嵌套结构，只删索引）。"""
    import hashlib as _hl

    md5 = str(md5 or "").strip().lower()
    data = load_library(account)
    table = "Msg_" + _hl.md5(md5.encode()).hexdigest()
    removed = {"items": 0}

    def match(node) -> bool:
        if isinstance(node, dict):
            for key in ("md5", "media_id", "mediaId", "id"):
                if str(node.get(key) or "").lower() == md5:
                    return True
            if str(node.get("file") or "").lower().endswith(md5):
                return True
            if str(node.get("table") or "") == table:
                return True
        return False

    def walk(node, key=None):
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if isinstance(v, list):
                    kept = [x for x in v if not match(x)]
                    removed["items"] += len(v) - len(kept)
                    out[k] = [walk(x) for x in kept]
                else:
                    out[k] = walk(v, k)
            return out
        if isinstance(node, list):
            kept = [x for x in node if not match(x)]
            removed["items"] += len(node) - len(kept)
            return [walk(x) for x in kept]
        return node

    data = walk(data)
    # 同步 totals
    pools = data.get("pools") or {}
    if isinstance(pools, dict):
        data["totals"] = {k: (len(v) if isinstance(v, list) else 0) for k, v in pools.items()}
    _save_library_raw(data)
    return {"removed": removed["items"], "md5": md5, "kind": kind}


def build_library(account: Optional[str] = None) -> dict[str, Any]:
    """扫描所有会话的消息表，收集媒体类消息与联系人身份。只读。"""
    name, db_path, key_hex = wdb._account_db(account)
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_media_index.db"
    chats: dict[str, Any] = {}
    pools: dict[str, list[dict[str, Any]]] = {kind: [] for kind in TYPE_BY_KIND}
    totals: dict[str, int] = {kind: 0 for kind in TYPE_BY_KIND}
    scope = load_scope()
    scope_chat = scope.get("chat") or ""
    scope_after = int(scope.get("after_ts") or 0)
    include_synthetic = bool(scope.get("include_synthetic"))
    # 图片原图存盘名不是载荷 md5（铁律 2），只能靠 Detail 的 size 反查；
    # 这份映射同时决定「这张图能不能真的发出去」。
    image_dat_sizes: dict[tuple[str, int], int] = {}
    try:
        from . import cloneable_index as _ci

        for _it in _ci.list_cloneable(account, limit=2000):
            image_dat_sizes[(str(_it.get("chat") or ""), int(_it.get("local_id") or 0))] = int(_it.get("size") or 0)
    except Exception:  # noqa: BLE001
        image_dat_sizes = {}
    wal_dropped = False
    try:
        wdb._release_native_core()
        info = wdb.decrypt_db(db_path, key_hex, plain)
        wal_dropped = bool((info or {}).get("wal_dropped"))
        con = sqlite3.connect(str(plain))
        con.row_factory = sqlite3.Row
        try:
            # 会话清单：从 SessionTable 里拿 username / 备注名
            session_db = wdb._session_db_path(db_path)
            session_names: dict[str, str] = {}
            session_plain = work / "_media_sessions.db"
            try:
                wdb.decrypt_db(session_db, key_hex, session_plain)
                scon = sqlite3.connect(str(session_plain))
                try:
                    for row in scon.execute("select username, summary from SessionTable"):
                        session_names[str(row[0])] = str(row[1] or "")
                finally:
                    scon.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[media] 读会话表失败：%s", exc)
            finally:
                session_plain.unlink(missing_ok=True)

            tables = {
                str(row[0])
                for row in con.execute(
                    "select name from sqlite_master where type='table' and name like 'Msg_%'"
                )
            }
            for username in session_names:
                table = _table_for(username)
                if table not in tables:
                    continue
                entry = {"name": "", "remark": "", "alias": "", "types": {}, "samples": {}}
                for kind, local_type in TYPE_BY_KIND.items():
                    # 铁律 6：范围确定后，图片和表情只认范围会话，整类跳过别的会话
                    if scope_chat and kind in ("sticker", "image") and str(username) != scope_chat:
                        continue
                    # 范围内的表情要一个不少：不做 60 条截断，也不按 20 条封顶
                    scan_limit = STICKER_SCOPE_LIMIT * 4 if (scope_chat and kind == "sticker") else 60
                    try:
                        candidates = con.execute(
                            f'select local_id, message_content, WCDB_CT_message_content, server_id, create_time from "{table}" '
                            f"where local_type=? order by local_id desc limit {int(scan_limit)}",
                            (local_type,),
                        ).fetchall()
                    except Exception:  # noqa: BLE001
                        candidates = []
                    # 只要载荷是真货的行（占位表情克隆过去显示不出来）；
                    # 图片还要确认文件真的在源会话目录里，否则克隆过去只会显示占位圈。
                    rows = []
                    seen_md5: set[str] = set()
                    cap = STICKER_SCOPE_LIMIT if (scope_chat and kind == "sticker") else SAMPLES_PER_CHAT
                    for row in candidates:
                        _sendable = False
                        if not wdb.media_payload_ok(kind, row[1], row[2]):
                            continue
                        if (
                            not include_synthetic
                            and len(row) > 3
                            and row[3]
                            and SYNTHETIC_MIN <= int(row[3]) < SYNTHETIC_MAX
                        ):
                            continue  # 我们自己写入的消息，不进素材库（铁律 5，可用 include_synthetic 打开）
                        text_form = wdb._payload_text(row[1], row[2])
                        if kind == "sticker":
                            _ct = int(row[4] or 0) if len(row) > 4 else 0
                            if scope_after and _ct and _ct <= scope_after:
                                continue
                            _m = re.search(r'md5="([0-9a-fA-F]{32})"', text_form or "")
                            if not _m:
                                continue
                            _md5 = _m.group(1).lower()
                            try:
                                _name, _db, _k = wdb._account_db(account)
                                _f = Path(_db).parent.parent.parent / "business" / "emoticon" / "Persist" / _md5[:2] / _md5
                            except Exception:  # noqa: BLE001
                                continue
                            if not _f.is_file():
                                continue  # 本机没有表情文件，直接不收进库
                        if kind == "image":
                            # 关键：载荷必须带真实 aeskey，否则微信判定「图片已过期」
                            if not re.search(r'aeskey="[0-9a-fA-F]{8,}"', text_form or ""):
                                continue
                            _mm = re.search(r'md5="([0-9a-fA-F]{32})"', text_form or "")
                            _md5_img = _mm.group(1).lower() if _mm else ""
                            _sz = image_dat_sizes.get((str(username), int(row[0])), 0)
                            # 文件名命中 → Detail size 命中 → 缩略图长度命中
                            _sendable = _resolve_image_dat(account, str(username), text_form, _sz) is not None
                            # 有 .dat 才能发送；没 .dat 但有解密明文，至少还能预览
                            if not _sendable and not _resource_plaintext(account, _md5_img):
                                continue
                        md5_match = re.search(r'md5="([0-9a-fA-F]{32})"', text_form or "")
                        _md5_row = md5_match.group(1).lower() if md5_match else ""
                        if _md5_row and _md5_row in seen_md5:
                            continue  # 同一条图片/表情只收一次，重复发送不重复计数
                        if _md5_row:
                            seen_md5.add(_md5_row)
                        item = {
                            "table": table,
                            "local_id": int(row[0]),
                            "md5": _md5_row,
                        }
                        if kind == "image":
                            item["sendable"] = bool(_sendable)
                        rows.append(item)
                        if len(rows) >= cap:
                            break
                    count = len(rows)
                    if not count:
                        continue
                    entry["types"][kind] = count
                    entry["samples"][kind] = rows
                    totals[kind] += count
                    if len(pools[kind]) < POOL_MAX:
                        pools[kind].extend(
                            {
                                "table": row["table"],
                                "local_id": row["local_id"],
                                "md5": row["md5"],
                                "username": username,
                            }
                            for row in rows
                        )
                if entry["types"]:
                    chats[username] = entry
        finally:
            con.close()
    finally:
        plain.unlink(missing_ok=True)
        try:
            (work / "_media_sessions.db").unlink(missing_ok=True)
        except OSError:
            pass
        wdb._release_native_core()

    # 补身份信息（备注/昵称/微信号）
    try:
        import httpx

        port = __import__("os").environ.get("WECHAT_TOOL_PORT") or "10392"
        with httpx.Client(timeout=60) as client:
            resp = client.get(
                f"http://127.0.0.1:{port}/api/chat/contacts",
                params={"account": name, "limit": 2000},
            )
            if resp.status_code < 400:
                for item in (resp.json().get("contacts") or []):
                    username = str(item.get("username") or "")
                    if username in chats:
                        chats[username]["name"] = str(item.get("displayName") or "")
                        chats[username]["remark"] = str(item.get("remark") or "")
                        chats[username]["alias"] = str(item.get("alias") or "")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[media] 补联系人信息失败：%s", exc)

    # 微信在运行或 WAL 没能完整合并时，扫到的可能是旧快照，要如实标出来
    stale_reasons = []
    try:
        if wdb._wechat_pids():
            stale_reasons.append("微信正在运行")
    except Exception:  # noqa: BLE001
        pass
    if wal_dropped:
        stale_reasons.append("WAL 未完整合并")
    data = {
        "account": name,
        "built_at": int(time.time()),
        "chats": chats,
        "pools": pools,
        "totals": totals,
        "stale": bool(stale_reasons),
        "stale_reason": "；".join(stale_reasons),
    }
    path = library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    logger.info("[media] 素材库已建立：%s 个会话，统计=%s", len(chats), totals)
    return data


MEDIA_CATEGORIES = ["工作", "日常", "搞笑", "吃饭", "天气", "直播", "关心", "其他"]


def meta_path() -> Path:
    return get_output_dir() / "media_meta.json"


def load_meta() -> dict[str, dict[str, Any]]:
    path = meta_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_meta(data: dict[str, dict[str, Any]]) -> None:
    path = meta_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def item_key(kind: str, md5: str, table: str = "", local_id: int = 0) -> str:
    """素材的稳定标识：有 md5 用 md5（重建素材库不变），否则退回 table#local_id。"""
    md5 = str(md5 or "").strip().lower()
    if md5:
        return f"{kind}:{md5}"
    return f"{kind}:{table}#{local_id}"


def set_item_favorite(key: str, favorite: bool) -> dict:
    """给素材（表情/通话等）打收藏标记。"""
    meta = load_meta()
    entry = meta.get(item_key(key)) or {}
    entry["favorite"] = bool(favorite)
    entry["updated_at"] = int(time.time())
    meta[item_key(key)] = entry
    save_meta(meta)
    return entry


def set_item_meta(kind: str, key: str, *, category: str = "", description: str = "", tags: list[str] | None = None) -> dict[str, Any]:
    data = load_meta()
    entry = {
        "kind": str(kind),
        "category": str(category or ""),
        "description": str(description or ""),
        "tags": [str(t) for t in (tags or []) if str(t).strip()],
        "updated_at": int(time.time()),
    }
    data[str(key)] = entry
    save_meta(data)
    return entry


def resource_dir(account: Optional[str] = None) -> Path:
    """一键解密生成的图片/表情明文目录（每张图一个 md5 文件名）。"""
    name, _db_path, _key = wdb._account_db(account)
    return get_output_dir() / "databases" / name / "resource"


def _session_image_dir(account: Optional[str], chat: str) -> Optional[Path]:
    """会话的图片目录：msg/attach/<md5(会话)>/。"""
    if not chat:
        return None
    try:
        _name, db_path, _key = wdb._account_db(account)
    except Exception:  # noqa: BLE001
        return None
    root = Path(db_path).parent.parent.parent / "msg" / "attach" / hashlib.md5(str(chat).encode()).hexdigest()
    return root if root.is_dir() else None


def _dat_by_size(account: Optional[str], chat: str, size: int) -> Optional[Path]:
    """按真实字节数反查图片 .dat。

    铁律 2：微信存盘的文件名不是载荷里的 md5（实测 <md5(载荷)> 在磁盘上根本不存在），
    唯一可靠的桥梁是 message_resource Detail 里记录的原始 size。
    """
    size = int(size or 0)
    if size <= 0:
        return None
    root = _session_image_dir(account, chat)
    if not root:
        return None
    try:
        for path in root.rglob("*.dat"):
            if path.name.endswith("_t.dat"):
                continue  # 缩略图不是原图
            try:
                if path.stat().st_size == size:
                    return path
            except OSError:
                continue
    except OSError:
        return None
    return None


def _resource_file(account: Optional[str], md5: str) -> Optional[Path]:
    md5 = str(md5 or "").lower()
    if len(md5) != 32:
        return None
    try:
        root = resource_dir(account)
    except Exception:  # noqa: BLE001
        return None
    if not root.is_dir():
        return None
    for ext in IMAGE_PLAINTEXT_EXTS:
        p = root / md5[:2] / f"{md5}{ext}"
        if p.is_file():
            return p
    for ext in IMAGE_PLAINTEXT_EXTS:
        p = root / f"{md5}{ext}"
        if p.is_file():
            return p
    return None


def _thumb_dat_sibling(account: Optional[str], chat: str, thumb_len: int) -> Optional[Path]:
    """按缩略图长度反查原图：<X>_t.dat 实际字节 = cdnthumblength + 31 字节头部，原图是同名的 <X>.dat。

    为什么需要：刚发出的/刚收到的图片，message_resource 里还没有 Detail 记录
    （size=0），按 size 反查就落空；但缩略图长度在载荷里一直有，可以兜底。
    """
    size = int(thumb_len or 0) + WECHAT_DAT_HEADER
    if int(thumb_len or 0) <= 0:
        return None
    root = _session_image_dir(account, chat)
    if not root:
        return None
    try:
        for path in root.rglob("*_t.dat"):
            try:
                if path.stat().st_size != size:
                    continue
            except OSError:
                continue
            original = path.with_name(path.name[: -len("_t.dat")] + ".dat")
            if original.is_file():
                return original
    except OSError:
        return None
    return None


def _resolve_image_dat(
    account: Optional[str],
    chat: str,
    payload_text: str,
    detail_size: int = 0,
) -> Optional[Path]:
    """找到这张图片真正的 .dat：文件名命中 → Detail size 命中 → 缩略图长度命中。"""
    text = payload_text or ""
    root = _session_image_dir(account, chat)
    match = re.search(r'md5="([0-9a-fA-F]{32})"', text)
    md5 = match.group(1).lower() if match else ""
    if root and md5:
        hits = [p for p in root.rglob(f"{md5}*") if p.is_file() and not p.name.endswith("_t.dat")]
        if hits:
            biggest = max(hits, key=lambda p: p.stat().st_size)
            if biggest.stat().st_size >= MIN_IMAGE_BYTES:
                return biggest
    by_size = _dat_by_size(account, chat, detail_size)
    if by_size:
        return by_size
    thumb = re.search(r'cdnthumblength="(\d+)"', text)
    if thumb:
        return _thumb_dat_sibling(account, chat, int(thumb.group(1)))
    return None


def fill_image_plaintext(account: Optional[str] = None) -> dict[str, Any]:
    """把「磁盘上有 .dat、但资源目录里还没有明文」的图片补出来。

    为什么需要：预览链路全部按载荷 md5 去资源目录找明文，而微信的 .dat 文件名
    并不是载荷 md5，所以这类图片会 404（任务 3 的那几张就是这个原因，图其实一直都在）。
    这里按 Detail 的真实 size 反查 .dat、解密后按 md5 落到资源目录，预览就全通了。
    """
    from .media_helpers import _read_and_maybe_decrypt_media

    result: dict[str, Any] = {"filled": 0, "existing": 0, "missing": 0, "failed": 0, "items": []}
    try:
        name, db_path, key_hex = wdb._account_db(account)
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)
        return result
    db_path = Path(db_path)
    account_dir = db_path.parent.parent.parent
    root = resource_dir(account)
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    msg_plain = work / "_fill_msg.db"
    res_plain = work / "_fill_res.db"
    sess_plain = work / "_fill_sess.db"
    scope_chat = load_scope().get("chat") or ""
    ext_by_type = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}
    try:
        # 会话名 → 表名
        names: dict[str, str] = {}
        try:
            wdb.decrypt_db(db_path.parent.parent / "session" / "session.db", key_hex, sess_plain)
            scon = sqlite3.connect(str(sess_plain))
            try:
                for u, in scon.execute("select username from SessionTable"):
                    names["Msg_" + hashlib.md5(str(u).encode()).hexdigest()] = str(u)
            finally:
                scon.close()
        except Exception:  # noqa: BLE001
            pass

        # Detail 里记录的原图 size（新发图片往往还没有这条记录）
        detail_sizes: dict[tuple[str, int], int] = {}
        try:
            wdb.decrypt_db(db_path.parent / "message_resource.db", key_hex, res_plain)
            rcon = sqlite3.connect(str(res_plain))
            try:
                chats = {int(r[0]): str(r[1]) for r in rcon.execute("select rowid, user_name from ChatName2Id")}
                for chat_id, local_id, mid in rcon.execute(
                    "select chat_id, message_local_id, message_id from MessageResourceInfo where message_local_type=3"
                ):
                    chat_name = chats.get(int(chat_id))
                    if not chat_name:
                        continue
                    for ty, sz in rcon.execute(
                        "select type, size from MessageResourceDetail where message_id=?", (int(mid),)
                    ):
                        if int(ty) == 131073 and int(sz or 0) > 0:
                            detail_sizes[(chat_name, int(local_id))] = int(sz)
            finally:
                rcon.close()
        except Exception:  # noqa: BLE001
            detail_sizes = {}

        wdb.decrypt_db(db_path, key_hex, msg_plain)
        con = sqlite3.connect(str(msg_plain))
        try:
            tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")]
            for table in tables:
                chat = names.get(table, "")
                if scope_chat and chat != scope_chat:
                    continue
                try:
                    rows = con.execute(
                        f'select local_id, message_content, WCDB_CT_message_content from "{table}" where local_type=3'
                    ).fetchall()
                except sqlite3.Error:
                    continue
                for local_id, payload, ctype in rows:
                    text = wdb._payload_text(payload, ctype) or ""
                    match = re.search(r'md5="([0-9a-fA-F]{32})"', text)
                    md5 = match.group(1).lower() if match else ""
                    if len(md5) != 32:
                        continue
                    if _resource_file(account, md5):
                        result["existing"] += 1
                        continue
                    size = detail_sizes.get((chat, int(local_id)), 0)
                    src = _resolve_image_dat(account, chat, text, size)
                    if not src:
                        result["missing"] += 1
                        result["items"].append(
                            {"md5": md5, "local_id": int(local_id), "state": "no_dat", "size": size}
                        )
                        continue
                    try:
                        data, media_type = _read_and_maybe_decrypt_media(
                            src, account_dir=account_dir, weixin_root=account_dir
                        )
                    except Exception as exc:  # noqa: BLE001
                        result["failed"] += 1
                        result["items"].append(
                            {"md5": md5, "local_id": int(local_id), "state": "decrypt_error", "error": str(exc)[:120]}
                        )
                        continue
                    if not data or not str(media_type).startswith("image/"):
                        result["failed"] += 1
                        result["items"].append(
                            {"md5": md5, "local_id": int(local_id), "state": "not_image", "media_type": media_type}
                        )
                        continue
                    sub = root / md5[:2]
                    try:
                        sub.mkdir(parents=True, exist_ok=True)
                        (sub / f"{md5}{ext_by_type.get(str(media_type), '.jpg')}").write_bytes(data)
                    except OSError as exc:
                        result["failed"] += 1
                        result["items"].append(
                            {"md5": md5, "local_id": int(local_id), "state": "write_error", "error": str(exc)[:120]}
                        )
                        continue
                    result["filled"] += 1
                    result["items"].append(
                        {
                            "md5": md5,
                            "local_id": int(local_id),
                            "state": "filled",
                            "bytes": len(data),
                            "source": src.name,
                        }
                    )
        finally:
            con.close()
    finally:
        for p in (msg_plain, res_plain, sess_plain):
            p.unlink(missing_ok=True)
    if result["filled"]:
        logger.info(
            "[media] 补齐图片明文：新增 %s 张（已有 %s，缺 .dat %s，失败 %s）",
            result["filled"],
            result["existing"],
            result["missing"],
            result["failed"],
        )
    return result


def build_from_files(account: Optional[str] = None) -> dict[str, Any]:
    """扫描解密资源目录，把图片/表情作为素材（不需要消息行）。

    为什么要它：微信常常只把收到的图片落到 attach 目录、不写消息行，或者消息行
    还没 checkpoint 进库；按「消息行 + 文件」匹配的素材库就会一直是 0/几条。
    这里直接按文件建卡，图片和表情都能预览、能标注。
    """
    data = load_library(account)
    chats = data.setdefault("chats", {})
    pools = data.setdefault("pools", {})
    totals = data.setdefault("totals", {})
    root = resource_dir(account)
    if not root.is_dir():
        return data

    entry = chats.setdefault("__resource__", {"name": "解密资源", "types": {}, "samples": {}})
    samples = entry.setdefault("samples", {})
    entry.setdefault("types", {})
    scope_chat = load_scope().get("chat") or ""
    found = {"image": 0, "sticker": 0}
    seen: dict[str, set[str]] = {"image": set(), "sticker": set()}
    # 资源目录是全账号解密结果，范围一旦确定就只拿来回填预览路径，不再单独建条目
    file_map: dict[str, str] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        if ext not in IMAGE_PLAINTEXT_EXTS:
            continue
        md5 = path.stem.lower()
        if len(md5) != 32:
            continue
        kind = "sticker" if ext == ".gif" else "image"
        file_map.setdefault(f"{kind}:{md5}", str(path.relative_to(root)))
        if scope_chat:
            continue
        if md5 in seen[kind]:
            continue
        seen[kind].add(md5)
        samples.setdefault(kind, []).append({
            "table": "",
            "local_id": 0,
            "md5": md5,
            "file": str(path.relative_to(root)),
            "size": path.stat().st_size,
        })

        found[kind] += 1

    # 把文件路径回填给已有条目（消息驱动来的 sample 也就能直接预览）
    for _username, chat in chats.items():
        for kind, sample_list in (chat.get("samples") or {}).items():
            for sample in sample_list or []:
                md5 = str(sample.get("md5") or "").lower()
                if not md5 or sample.get("file"):
                    continue
                rel = file_map.get(f"{kind}:{md5}") or file_map.get(f"image:{md5}") or file_map.get(f"sticker:{md5}")
                if rel:
                    sample["file"] = rel

    entry["types"]["image"] = len(seen["image"])
    entry["types"]["sticker"] = len(seen["sticker"])
    if scope_chat and not any(samples.values()):
        chats.pop("__resource__", None)  # 范围模式下资源目录不单独成卡
    if not scope_chat:
        totals["image"] = int(totals.get("image") or 0) + found["image"]
        totals["sticker"] = int(totals.get("sticker") or 0) + found["sticker"]
    data["totals"] = totals
    data["built_at"] = int(time.time())
    data["stale"] = False
    data["stale_reason"] = ""
    path = library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    logger.info("[media] 解密资源补入素材库：图片 %s、表情 %s", found["image"], found["sticker"])
    return data


def _is_usable(sample: dict[str, Any]) -> bool:
    """能不能拿去克隆发送：必须是真消息行，且图片在会话目录里真有 .dat。"""
    if not re.fullmatch(r"Msg_[0-9a-f]{32}", str(sample.get("table") or "")):
        return False
    if int(sample.get("local_id") or 0) <= 0:
        return False
    if sample.get("sendable") is False:
        return False
    return True


def list_items(account: Optional[str], kind: str = "", limit: int = 60) -> list[dict[str, Any]]:
    """列出素材条目，带上用户写的分类/描述，供前端标注和 AI 选素材。"""
    data = load_library(account)
    meta = load_meta()
    items: list[dict[str, Any]] = []
    want = str(kind or "").strip().lower()
    for username, chat in (data.get("chats") or {}).items():
        for one_kind, samples in (chat.get("samples") or {}).items():
            if want and one_kind != want:
                continue
            for sample in samples or []:
                key = item_key(one_kind, sample.get("md5", ""), sample.get("table", ""), sample.get("local_id", 0))
                info = meta.get(key) or {}
                items.append({
                    "key": key,
                    "kind": one_kind,
                    "file": sample.get("file", ""),
                    "usable": _is_usable(sample),
                    "sendable": _is_usable(sample),
                    "md5": sample.get("md5", ""),
                    "table": sample.get("table", ""),
                    "local_id": sample.get("local_id", 0),
                    "username": username,
                    "chat_name": chat.get("name") or "",
                    "category": info.get("category", ""),
                    "description": info.get("description", ""),
                    "tags": info.get("tags", []),
                })
                if len(items) >= max(1, int(limit)):
                    return items
    return items


def stats(account: Optional[str] = None) -> dict[str, Any]:
    data = load_library(account)
    return {
        "account": data.get("account") or "",
        "built_at": data.get("built_at") or 0,
        "built_at_text": time.strftime("%Y-%m-%d %H:%M", time.localtime(data["built_at"]))
        if data.get("built_at")
        else "",
        "chats": len(data.get("chats") or {}),
        "totals": data.get("totals") or {},
        "stale": bool(data.get("stale")),
        "stale_reason": data.get("stale_reason") or "",
    }


def load_emoticon_captions(account: Optional[str] = None) -> dict[str, str]:
    """从 emoticon.db 读表情真实名称（md5 -> caption）。"""
    import sqlite3

    out: dict[str, str] = {}
    try:
        name, db_path, key_hex = wdb._account_db(account)
    except Exception:  # noqa: BLE001
        return out
    acc = Path(db_path).parent.parent.parent
    src = acc / "db_storage" / "emoticon" / "emoticon.db"
    if not src.is_file():
        return out
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_emo_cap.db"
    try:
        wdb.decrypt_db(src, key_hex, plain)
        con = sqlite3.connect(str(plain))
        try:
            for table, md5_col, cap_col in (
                ("kStoreEmoticonCaptionsTable", "md5_", "caption_"),
                ("kNonStoreEmoticonTable", "md5", "caption"),
            ):
                try:
                    for md5, cap in con.execute(f"select {md5_col}, {cap_col} from {table}"):
                        if md5 and cap:
                            out[str(md5).lower()] = str(cap)
                except sqlite3.Error:
                    continue
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return out
    finally:
        plain.unlink(missing_ok=True)
    return out


def build_sticker_pool_from_files(account: Optional[str] = None) -> list[dict[str, Any]]:
    """把 business/emoticon/Persist 里的表情文件做成可用的素材池。"""
    try:
        name, db_path, _key = wdb._account_db(account)
    except Exception:  # noqa: BLE001
        return []
    acc = Path(db_path).parent.parent.parent
    persist = acc / "business" / "emoticon" / "Persist"
    if not persist.is_dir():
        return []
    captions = load_emoticon_captions(account)
    items: list[dict[str, Any]] = []
    for sub in sorted(persist.iterdir()):
        if not sub.is_dir():
            continue
        for f in sorted(sub.iterdir()):
            if not f.is_file() or len(f.name) != 32:
                continue
            md5 = f.name.lower()
            items.append({
                "md5": md5,
                "type": "sticker",
                "caption": captions.get(md5, ""),
                "path": str(f),
                "size": f.stat().st_size,
                "sendable": True,
            })
    return items


def pick_source(
    account: Optional[str],
    username: str,
    kind: str,
    exclude: Optional[set[tuple[str, int]]] = None,
) -> dict[str, Any]:
    """挑一条可克隆的同类消息：优先目标会话，其次全账号素材池。

    exclude 用来避开已经用过/本轮已挑过的素材，保证同一次生成里表情、图片不重复。
    """
    import random

    kind = str(kind or "").strip().lower()
    if kind not in TYPE_BY_KIND:
        raise wdb.EditBlocked(f"不支持的素材类型：{kind}")
    used = exclude or set()
    data = load_library(account)
    chat = (data.get("chats") or {}).get(str(username)) or {}
    def _cloneable(item: dict[str, Any]) -> bool:
        # 只有「真消息行」能克隆；解密资源目录来的素材只有 md5，没有表/行号
        if item.get("sendable") is False:
            return False
        return bool(re.fullmatch(r"Msg_[0-9a-f]{32}", str(item.get("table") or ""))) and int(item.get("local_id") or 0) > 0

    samples = [
        item
        for item in ((chat.get("samples") or {}).get(kind) or [])
        if (str(item["table"]), int(item["local_id"])) not in used and _cloneable(item)
    ]
    if samples:
        pick = random.choice(samples)
        return {"table": pick["table"], "local_id": int(pick["local_id"]), "kind": kind, "from": "chat"}
    pool = [
        item
        for item in ((data.get("pools") or {}).get(kind) or [])
        if (str(item["table"]), int(item["local_id"])) not in used and _cloneable(item)
    ]
    if pool:
        pick = random.choice(pool)
        return {
            "table": pick["table"],
            "local_id": int(pick["local_id"]),
            "kind": kind,
            "from": "library",
            "source_username": pick.get("username", ""),
        }
    if used:
        # 都用过了：允许重复，但重新洗一遍牌
        return pick_source(account, username, kind, exclude=None)
    raise wdb.EditBlocked(f"素材库里也没有 {kind} 消息，先重建素材库或先在微信里收一条。")


def available_kinds(account: Optional[str], username: str) -> dict[str, dict[str, int]]:
    """这个会话能用哪些媒体类型：会话内有多少、素材库总共能借多少。"""
    data = load_library(account)
    chat = (data.get("chats") or {}).get(str(username)) or {}
    chat_samples = chat.get("samples") or {}
    pools = data.get("pools") or {}
    result: dict[str, dict[str, int]] = {}
    for kind in TYPE_BY_KIND:
        local = len(chat_samples.get(kind) or [])
        pool = len(pools.get(kind) or [])
        result[kind] = {"chat": local, "library": pool, "usable": local + pool}
    return result


def peer_identity(account: Optional[str], username: str) -> dict[str, str]:
    """对方身份：以 contact.db 为准，素材库只做兜底。

    以前只读素材库 JSON，没收录的会话（比如苏小）就返回空名字，AI 拿不到
    「对方叫什么」，生成的内容自然对不上号。
    """
    profile = wdb.contact_profile(account, str(username))
    if profile.get("name"):
        return {
            "name": profile.get("name") or "",
            "remark": profile.get("remark") or "",
            "nick_name": profile.get("nick_name") or "",
            "alias": profile.get("alias") or "",
        }
    data = load_library(account)
    chat = (data.get("chats") or {}).get(str(username)) or {}
    return {
        "name": str(chat.get("name") or ""),
        "remark": str(chat.get("remark") or ""),
        "alias": str(chat.get("alias") or ""),
    }


__all__ = [
    "MEDIA_CATEGORIES",
    "available_kinds",
    "build_from_files",
    "build_library",
    "resource_dir",
    "item_key",
    "list_items",
    "load_meta",
    "save_meta",
    "set_item_meta",
    "library_path",
    "load_library",
    "peer_identity",
    "pick_source",
    "stats",
]
