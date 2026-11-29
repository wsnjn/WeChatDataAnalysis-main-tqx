"""可克隆图片清单：直接由 message_resource 的 size + 消息行生成，不依赖图片库索引。"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Optional

from . import wechat_db_write as wdb
from .logging_config import get_logger

logger = get_logger("cloneable_index")

# 微信 .dat 落盘字节数 = 载荷里记录的长度 + 这个固定头部
DAT_HEADER = 31


def _fallback_dat(account_dir: Path, chat: str, text: str) -> Optional[Path]:
    """没有 Detail 记录时，直接去会话目录找这张图的 .dat。

    微信存盘名不是载荷 md5，所以顺序是：文件名命中 → 缩略图长度命中
    （<X>_t.dat 字节数 = cdnthumblength + 31，原图是同名的 <X>.dat）。
    """
    root = Path(account_dir) / "msg" / "attach" / hashlib.md5(str(chat).encode()).hexdigest()
    if not root.is_dir():
        return None
    m = re.search(r'md5="([0-9a-fA-F]{32})"', text or "")
    if m:
        md5 = m.group(1).lower()
        hits = [p for p in root.rglob(f"{md5}*") if p.is_file() and not p.name.endswith("_t.dat")]
        if hits:
            return max(hits, key=lambda p: p.stat().st_size)
    thumb = re.search(r'cdnthumblength="(\d+)"', text or "")
    if not thumb:
        return None
    want = int(thumb.group(1)) + DAT_HEADER
    try:
        for path in root.rglob("*_t.dat"):
            try:
                if path.stat().st_size != want:
                    continue
            except OSError:
                continue
            original = path.with_name(path.name[: -len("_t.dat")] + ".dat")
            if original.is_file():
                return original
    except OSError:
        return None
    return None


def _field3_of(packed: bytes) -> str:
    if not packed:
        return ""
    idx = packed.find(b"\x1a")
    while idx >= 0:
        pos, shift, length = idx + 1, 0, 0
        while pos < len(packed):
            byte = packed[pos]
            length |= (byte & 0x7F) << shift
            pos += 1
            if not byte & 0x80:
                break
            shift += 7
        chunk = packed[pos:pos + length]
        if chunk.startswith(b'" '):
            return chunk[2:].decode("utf-8", "ignore")
        idx = packed.find(b"\x1a", idx + 1)
    return ""


def list_cloneable(account: Optional[str] = None, limit: int = 300) -> list[dict[str, Any]]:
    name, db_path, key_hex = wdb._account_db(account)
    db_path = Path(db_path)
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    msg_plain = work / "_clone_idx_msg.db"
    res_plain = work / "_clone_idx_res.db"
    sess_plain = work / "_clone_idx_sess.db"
    out: list[dict[str, Any]] = []
    try:
        # 会话名
        names: dict[str, str] = {}
        try:
            wdb.decrypt_db(db_path.parent.parent / "session" / "session.db", key_hex, sess_plain)
            con = sqlite3.connect(str(sess_plain))
            for u, in con.execute("select username from SessionTable"):
                names["Msg_" + hashlib.md5(str(u).encode()).hexdigest()] = str(u)
            con.close()
        except Exception:  # noqa: BLE001
            pass

        # 资源索引 size
        ready: dict[tuple[str, int], dict[int, int]] = {}
        try:
            wdb.decrypt_db(db_path.parent / "message_resource.db", key_hex, res_plain)
            con = sqlite3.connect(str(res_plain))
            chats = {int(r[0]): str(r[1]) for r in con.execute("select rowid, user_name from ChatName2Id")}
            for chat_id, local_id, mid in con.execute(
                "select chat_id, message_local_id, message_id from MessageResourceInfo where message_local_type=3"
            ):
                chat = chats.get(int(chat_id))
                if not chat:
                    continue
                sizes = {
                    int(t): int(s)
                    for t, s in con.execute("select type, size from MessageResourceDetail where message_id=?", (int(mid),))
                    if int(s or 0) > 0
                }
                if sizes.get(131073):
                    ready[(chat, int(local_id))] = sizes
            con.close()
        except Exception:  # noqa: BLE001
            return []

        # 消息行：微信把消息分在 message_0/1/2… 多个库里，必须逐个扫
        account_dir = db_path.parent.parent.parent
        db_files = sorted(db_path.parent.glob("message_*.db")) or [db_path]
        for db_file in db_files:
            one_plain = work / f"_clone_idx_{db_file.stem}.db"
            try:
                wdb.decrypt_db(db_file, key_hex, one_plain)
                con = sqlite3.connect(str(one_plain))
                con.row_factory = sqlite3.Row
                tables = [r[0] for r in con.execute(
                    "select name from sqlite_master where type='table' and name like 'Msg_%'")]
                for table in tables:
                    chat = names.get(table, "")
                    if not chat:
                        continue
                    try:
                        rows = con.execute(
                            f'select local_id, create_time, message_content, WCDB_CT_message_content, packed_info_data '
                            f'from "{table}" where local_type=3'
                        ).fetchall()
                    except sqlite3.Error:
                        continue
                    for row in rows:
                        text = wdb._payload_text(row["message_content"], row["WCDB_CT_message_content"]) or ""
                        m = re.search(r'md5="([0-9a-fA-F]{32})"', text)
                        if not m:
                            continue
                        sizes = ready.get((chat, int(row["local_id"])))
                        fallback = None
                        if not sizes:
                            fallback = _fallback_dat(account_dir, chat, text)
                        if not sizes and fallback is None:
                            # 文件名以 packed_info 的 field3 为准（载荷 md5 可能被改过）
                            try:
                                f3 = _field3_of(bytes(row["packed_info_data"] or b""))
                            except Exception:  # noqa: BLE001
                                f3 = ""
                            if f3:
                                candidate = (account_dir / "msg" / "attach"
                                             / hashlib.md5(chat.encode()).hexdigest()).rglob(f"{f3}.dat")
                                for path in candidate:
                                    if path.is_file() and not path.name.endswith(("_t.dat", "_h.dat")):
                                        fallback = path
                                        break
                        if not sizes and fallback is None:
                            continue
                        if not sizes:
                            sizes = {131073: int(fallback.stat().st_size)}
                        out.append({
                            "md5": m.group(1).lower(),
                            "chat": chat,
                            "local_id": int(row["local_id"]),
                            "create_time": int(row["create_time"]),
                            "sizes": sizes,
                            "size": sizes.get(131073, 0),
                            "payload": text,
                            "cloneable": True,
                        })
                con.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[cloneable] 扫描 %s 失败：%s", db_file.name, exc)
            finally:
                one_plain.unlink(missing_ok=True)
    finally:
        for p in (msg_plain, res_plain, sess_plain):
            p.unlink(missing_ok=True)
    # 同一张图（md5 相同）只保留最近一条，避免面板里重复
    seen_md5 = set()
    dedup = []
    for item in sorted(out, key=lambda x: -x["create_time"]):
        if item["md5"] in seen_md5:
            continue
        seen_md5.add(item["md5"])
        dedup.append(item)
    out = dedup
    out.sort(key=lambda x: (-x["create_time"]))
    return out[: max(1, int(limit))]
