"""图片库：按 md5 聚合全账号的图片，附带 aeskey / 备注 / 同图分组。

设计要点：
- 一张图可能在多个会话里出现（md5 相同），聚合为一个条目，用「同图分组」告诉 AI 它们不是重复使用。
- 每条记录保存完整载荷（带 aeskey），换图时直接复用，保证微信能正常显示。
- 备注（name）由用户自己起，例如「复盘1」；生成时可以用这个名字指定用哪张图。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

from .app_paths import get_output_dir
from .logging_config import get_logger
from . import wechat_db_write as wdb

logger = get_logger("image_library")

_MD5_RE = re.compile(r'md5="([0-9a-fA-F]{32})"')
_AES_RE = re.compile(r'aeskey="([0-9a-fA-F]{8,})"')


def image_index_path() -> Path:
    return get_output_dir() / "image_library.json"


def _account_paths(account: Optional[str]) -> tuple[str, Path, str, str]:
    name, db_path, key_hex = wdb._account_db(account)
    account_dir = Path(db_path).parent.parent.parent
    attach = account_dir / "msg" / "attach"
    return name, Path(db_path), key_hex, str(attach)


def _session_names(account_dir: Path, key_hex: str, work: Path) -> dict[str, str]:
    import hashlib

    plain = work / "_sess_names.db"
    names: dict[str, str] = {}
    try:
        session_db = account_dir / "db_storage" / "session" / "session.db"
        if not session_db.is_file():
            return names
        wdb.decrypt_db(session_db, key_hex, plain)
        con = sqlite3.connect(str(plain))
        try:
            for (username,) in con.execute("select username from SessionTable"):
                names["Msg_" + hashlib.md5(str(username).encode()).hexdigest()] = str(username)
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[img-lib] 读取会话名失败：%s", exc)
    finally:
        plain.unlink(missing_ok=True)
    return names



def _resource_ready_map(account, work: Path) -> dict[tuple[str, int], dict[int, int]]:
    """(chat, local_id) -> {type: size}，来自 message_resource.db；size>0 才能克隆。"""
    import sqlite3 as _sq

    out: dict[tuple[str, int], dict[int, int]] = {}
    try:
        name, db_path, key_hex = wdb._account_db(account)
        res_db = Path(db_path).parent / "message_resource.db"
        if not res_db.is_file():
            return out
        plain = work / "_lib_res.db"
        wdb.decrypt_db(res_db, key_hex, plain)
        con = _sq.connect(str(plain))
        try:
            chats = {int(r[0]): str(r[1]) for r in con.execute("select rowid, user_name from ChatName2Id")}
            rows = con.execute(
                "select chat_id, message_local_id, message_id from MessageResourceInfo where message_local_type=3"
            ).fetchall()
            for chat_id, local_id, mid in rows:
                chat = chats.get(int(chat_id))
                if not chat:
                    continue
                sizes = {}
                for rtype, size in con.execute("select type, size from MessageResourceDetail where message_id=?", (int(mid),)):
                    if int(size or 0) > 0:
                        sizes[int(rtype)] = int(size)
                if sizes:
                    out[(chat, int(local_id))] = sizes
        finally:
            con.close()
        plain.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        return out
    return out


def _scope_chat() -> str:
    p = get_output_dir() / "library_scope.json"
    try:
        return str(json.loads(p.read_text(encoding="utf-8")).get("chat") or "")
    except Exception:  # noqa: BLE001
        return ""



def _ensure_preview_copy(chat_dir: Path, local_id: int, create_time: int, md5: str) -> bool:
    """若缺少 <md5>.dat 预览文件，从微信自己命名的 <local_id>_<create_time>.dat 复制一份。"""
    import shutil

    if not chat_dir.is_dir():
        return False
    target = chat_dir / f"{md5}.dat"
    if target.is_file():
        return True
    month = time.strftime("%Y-%m", time.localtime(int(create_time or 0)))
    for folder in (chat_dir / month / "Img", chat_dir / "Img"):
        if not folder.is_dir():
            continue
        src = folder / f"{local_id}_{create_time}.dat"
        if src.is_file():
            try:
                shutil.copyfile(src, target)
                thumb = folder / f"{local_id}_{create_time}_t.dat"
                if thumb.is_file():
                    shutil.copyfile(thumb, chat_dir / f"{md5}_t.dat")
                return True
            except OSError:
                return False
    return False

def _field3_of(packed: bytes) -> str:
    """从 packed_info_data 里取 field3（图片文件名）。"""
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


def _collect_table_rows(
    con: sqlite3.Connection,
    table: str,
    chat: str,
    entries: dict[str, dict[str, Any]],
    ready: dict[tuple[str, int], dict[int, int]],
    attach: str,
) -> None:
    """把一个会话表里的图片消息并进 entries（按 md5 聚合）。"""
    import hashlib as _hl

    try:
        rows = con.execute(
            f'select local_id, message_content, WCDB_CT_message_content, create_time, packed_info_data '
            f'from "{table}" where local_type=3'
        ).fetchall()
    except sqlite3.Error:
        return
    chat_dir = Path(attach) / _hl.md5(chat.encode()).hexdigest() if chat else None
    for row in rows:
        text = wdb._payload_text(row["message_content"], row["WCDB_CT_message_content"])
        m = _MD5_RE.search(text or "")
        a = _AES_RE.search(text or "")
        if not m or not a:
            continue
        md5 = m.group(1).lower()
        sizes = ready.get((chat, int(row["local_id"]))) or {}
        entry = entries.get(md5)
        if entry is None:
            entry = {
                "md5": md5,
                "aeskey": a.group(1),
                "cloneable": bool(sizes.get(131073)),
                "src_chat": chat,
                "src_local_id": int(row["local_id"]),
                "sizes": sizes,
                "payload": text,
                "chats": [],
                "samples": [],
                "months": [],
                "size": 0,
            }
            entries[md5] = entry
        if chat and chat not in entry["chats"]:
            entry["chats"].append(chat)
        if len(entry["samples"]) < 5:
            entry["samples"].append({"table": table, "local_id": int(row["local_id"]), "chat": chat})
        month = time.strftime("%Y-%m", time.localtime(int(row["create_time"] or 0)))
        try:
            _ensure_preview_copy(chat_dir, int(row["local_id"]), int(row["create_time"] or 0), md5)
        except Exception:  # noqa: BLE001
            pass
        if month and month not in entry["months"]:
            entry["months"].append(month)
        # 文件名以 field3 为准（用户用别的工具改过 md5，文件名没变）
        try:
            f3 = _field3_of(bytes(row["packed_info_data"] or b""))
        except Exception:  # noqa: BLE001
            f3 = ""
        if f3:
            entry.setdefault("file_name", f3)
        if chat_dir and chat_dir.is_dir():
            for prefix in ([f3] if f3 else []) + [md5]:
                if not prefix:
                    continue
                for path in chat_dir.rglob(f"{prefix}.dat"):
                    if not path.is_file() or path.stem.lower().endswith(("_t", "_h")):
                        continue
                    try:
                        entry["size"] = max(int(entry.get("size") or 0), path.stat().st_size)
                        entry["file_path"] = str(path)
                    except OSError:
                        pass


def build_index(account: Optional[str] = None) -> dict[str, Any]:
    """扫描全账号所有 message_*.db 的图片消息，按 md5 聚合。只读。"""
    name, db_path, key_hex, attach = _account_paths(account)
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    entries: dict[str, dict[str, Any]] = {}
    ready = _resource_ready_map(account, work)
    try:
        names = _session_names(Path(attach).parent.parent, key_hex, work)
    except Exception:  # noqa: BLE001
        names = {}

    db_files = sorted(Path(db_path).parent.glob("message_*.db"))
    if not db_files:
        db_files = [Path(db_path)]

    scope = _scope_chat()
    scanned_dbs = 0
    scanned_tables = 0
    for db_file in db_files:
        plain = work / f"_img_index_{db_file.stem}.db"
        try:
            wdb._release_native_core()
            wdb.decrypt_db(db_file, key_hex, plain)
            con = sqlite3.connect(str(plain))
            con.row_factory = sqlite3.Row
            tables = [r[0] for r in con.execute(
                "select name from sqlite_master where type='table' and name like 'Msg_%'")]
            for table in tables:
                chat = names.get(table, "")
                if scope and chat and chat != scope:
                    continue
                scanned_tables += 1
                _collect_table_rows(con, table, chat, entries, ready, attach)
            con.close()
            scanned_dbs += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("[img-lib] 扫描 %s 失败：%s", db_file.name, exc)
        finally:
            plain.unlink(missing_ok=True)
            wdb._release_native_core()

    # 范围会话里没有图片 → 回退成全账号（用户清空历史后常见）
    if scope and not entries:
        logger.warning("[img-lib] 范围会话 %s 里没有可用的图片消息，改为扫描全部会话", scope)
        for db_file in db_files:
            plain = work / f"_img_index_{db_file.stem}.db"
            try:
                wdb._release_native_core()
                wdb.decrypt_db(db_file, key_hex, plain)
                con = sqlite3.connect(str(plain))
                con.row_factory = sqlite3.Row
                tables = [r[0] for r in con.execute(
                    "select name from sqlite_master where type='table' and name like 'Msg_%'")]
                for table in tables:
                    _collect_table_rows(con, table, names.get(table, ""), entries, ready, attach)
                con.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[img-lib] 回退扫描 %s 失败：%s", db_file.name, exc)
            finally:
                plain.unlink(missing_ok=True)
                wdb._release_native_core()

    # 补全/过滤：没找到任何文件的图片也保留（用户要求不漏）
    attach_root = Path(attach)
    hash_dirs = [d for d in attach_root.iterdir() if d.is_dir()] if attach_root.is_dir() else []
    for md5, entry in list(entries.items()):
        if int(entry.get("size") or 0) <= 0:
            for hd in hash_dirs:
                found = False
                for path in hd.rglob(f"{md5}*"):
                    if path.is_file() and not path.stem.lower().endswith(("_t", "_h")):
                        entry["size"] = path.stat().st_size
                        found = True
                        break
                if found:
                    break

    try:
        # 一键解密产出的明文图、attach 里没有消息行的 .dat、文件夹导入的图，都要并入
        if os.environ.get("WECHAT_TOOL_SKIP_RESOURCE_IMAGES") != "1":
            _merge_resource_images(entries, account)
        _merge_attach_images(entries, account)
        _merge_imported_images(entries, account)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[img-lib] 合并外部图片失败：%s", exc)

    try:
        _dedupe_by_content(entries, account)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[img-lib] 画面去重失败：%s", exc)

    # 默认只保留「聊天消息里的图」和「手动导入的图」；
    # 解密资源目录里的零散照片/重复项默认不进图片库（否则数量虚高）
    if os.environ.get("WECHAT_TOOL_INCLUDE_RESOURCE_IMAGES") != "1":
        before = len(entries)
        entries = {
            md5: entry for md5, entry in entries.items()
            if entry.get("source") != "resource" or entry.get("samples")
        }
        if before != len(entries):
            logger.info("[img-lib] 过滤掉 %s 张仅来自解密资源目录的图（可用环境变量打开）",
                        before - len(entries))

    meta = load_meta()
    for md5, entry in entries.items():
        info = meta.get(md5) or {}
        entry["name"] = info.get("name", "")
        entry["groups"] = _split_values(info.get("groups") or info.get("group"))
        entry["tags"] = _split_values(info.get("tags"))
        entry["note"] = info.get("note", "")

    data = {
        "account": name,
        "built_at": int(time.time()),
        "images": sorted(entries.values(), key=lambda e: (-int(e.get("size") or 0), e["md5"])),
    }
    path = image_index_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    logger.info("[img-lib] 索引完成：%s 张（扫描 %s 个 message_*.db / %s 个会话表）",
                len(entries), scanned_dbs, scanned_tables)
    return data


def _load_image_keys(account: Optional[str]) -> tuple[str, int]:
    """读账号的图片密钥（aes 16 ASCII 字符 / xor）。"""
    import json as _json

    try:
        name, _db, _key = wdb._account_db(account)
        data = _json.loads((get_output_dir() / "account_keys.json").read_text(encoding="utf-8"))
        entry = data.get(name) or {}
        aes = str(entry.get("image_aes_key") or "")
        xor_raw = entry.get("image_xor_key")
        try:
            xor = int(str(xor_raw), 16) if str(xor_raw).lower().startswith("0x") else int(xor_raw or 0)
        except (TypeError, ValueError):
            xor = 0
        return aes, xor
    except Exception:  # noqa: BLE001
        return "", 0


RESOURCE_INDEXED = "_resource_indexed_v1"

def _content_md5_of_entry(entry: dict[str, Any], acc_dir: Path) -> str:
    """算一条图片条目的「画面 md5」（解不开就返回空）。"""
    import hashlib as _hl

    path: Optional[Path] = None
    fp = entry.get("file_path")
    if fp:
        path = Path(fp)
    if path is None or not path.is_file():
        md5 = str(entry.get("md5") or "")
        cand = imported_dir() / f"{md5}.dat"
        if cand.is_file():
            path = cand
        else:
            sp = entry.get("source_path")
            if sp and Path(sp).is_file():
                path = Path(sp)
    if path is None or not path.is_file():
        return ""
    try:
        if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
            return _hl.md5(path.read_bytes()).hexdigest()
        from .media_helpers import _read_and_maybe_decrypt_media

        raw, _mime = _read_and_maybe_decrypt_media(path, account_dir=acc_dir, weixin_root=acc_dir)
        return _hl.md5(raw).hexdigest()
    except Exception:  # noqa: BLE001
        return ""


def _dedupe_by_content(entries: dict[str, dict[str, Any]], account: Optional[str] = None) -> int:
    """同一个画面只保留一条（聊天消息优先）。返回去掉的条数。"""
    try:
        _name, db_path, _key = wdb._account_db(account)
        acc_dir = Path(db_path).parent.parent.parent
    except Exception:  # noqa: BLE001
        return 0

    def _rank(entry: dict[str, Any]) -> int:
        if entry.get("samples"):
            return 0          # 聊天消息里的图，可克隆，最优先
        if entry.get("imported"):
            return 2          # 文件夹导入/解密资源
        return 1

    best: dict[str, dict[str, Any]] = {}
    dropped = 0
    for md5, entry in list(entries.items()):
        content = _content_md5_of_entry(entry, acc_dir)
        if not content:
            continue
        entry["content_md5"] = content
        keep = best.get(content)
        if keep is None:
            best[content] = entry
            continue
        if _rank(entry) < _rank(keep):
            # 新来的更优：丢掉旧的，但保留旧 md5 作为别名
            keep.setdefault("alias_md5", []).append(md5)
            dropped += 1
            best[content] = entry
        else:
            keep.setdefault("alias_md5", []).append(md5)
            dropped += 1

    # 重建 entries：同一画面只留最优那条
    survivors = {entry["md5"]: entry for entry in best.values()}
    # 没算成 content md5 的条目原样保留（避免误删）
    for md5, entry in entries.items():
        if md5 not in survivors and not entry.get("content_md5"):
            survivors[md5] = entry
    entries.clear()
    entries.update(survivors)
    if dropped:
        logger.info("[img-lib] 按画面去重，去掉 %s 条重复（同一张图的不同 md5）", dropped)
    return dropped


def _merge_attach_images(entries: dict[str, dict[str, Any]], account: Optional[str]) -> int:
    """把 attach 目录里的图片 .dat（即使没有消息行）也纳入图片库。"""
    import hashlib as _hl

    name, db_path, _key = wdb._account_db(account)
    attach = Path(db_path).parent.parent.parent / "msg" / "attach"
    if not attach.is_dir():
        return 0
    out_dir = imported_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    added = 0
    for chat_dir in attach.iterdir():
        if not chat_dir.is_dir():
            continue
        for path in chat_dir.rglob("*.dat"):
            stem = path.stem.lower()
            if stem.endswith("_t") or stem.endswith("_h"):
                continue
            if len(stem) != 32 or any(c not in "0123456789abcdef" for c in stem):
                continue  # 只处理 md5 命名的；<localid>_<ts> 命名的交给消息行逻辑
            if stem in entries or stem in stickers:
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size < 512:
                continue
            dat = out_dir / f"{stem}.dat"
            if not dat.is_file():
                try:
                    dat.write_bytes(path.read_bytes())
                except OSError:
                    continue
            entries[stem] = {
                "md5": stem,
                "aeskey": "",
                "payload": "",
                "chats": [],
                "samples": [],
                "months": [],
                "size": size,
                "name": "",
                "groups": [],
                "tags": [],
                "note": "",
                "imported": True,
                "cloneable": False,
                "source": "attach",
                "source_path": str(path),
            }
            added += 1
    if added:
        logger.info("[img-lib] attach 目录补入 %s 张（无消息行的图片文件）", added)
    return added


def _merge_imported_images(entries: dict[str, dict[str, Any]], account: Optional[str]) -> int:
    """把「从文件夹导入」的图片并回索引（重建时不能把它们丢掉）。"""
    out_dir = imported_dir()
    if not out_dir.is_dir():
        return 0
    stickers = _sticker_md5_set(account)
    added = 0
    for path in out_dir.glob("*.dat"):
        md5 = path.stem.lower()
        if len(md5) != 32 or md5 in entries:
            continue
        if md5 in stickers:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size < 512:
            continue
        entries[md5] = {
            "md5": md5,
            "aeskey": "",
            "payload": "",
            "chats": [],
            "samples": [],
            "months": [],
            "size": size,
            "name": "",
            "groups": [],
            "tags": [],
            "note": "",
            "imported": True,
            "source": "imported_folder",
            "cloneable": False,
        }
        added += 1
    if added:
        logger.info("[img-lib] 导入目录补入 %s 张", added)
    return added


_STICKER_CACHE: dict[str, set[str]] = {}


def _sticker_md5_set(account: Optional[str] = None) -> set[str]:
    """本机表情库里的 md5 集合（图片库要把它们排除掉）。"""
    try:
        name, db_path, _key = wdb._account_db(account)
    except Exception:  # noqa: BLE001
        return set()
    if name in _STICKER_CACHE:
        return _STICKER_CACHE[name]
    acc_dir = Path(db_path).parent.parent.parent
    out: set[str] = set()
    emoticon = acc_dir / "business" / "emoticon" / "Persist"
    if emoticon.is_dir():
        for sub in emoticon.iterdir():
            if not sub.is_dir():
                continue
            for f in sub.iterdir():
                if f.is_file() and len(f.name) == 32:
                    out.add(f.name.lower())
    # 表情消息里的 md5（local_type=47）
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    for db_file in sorted(Path(db_path).parent.glob("message_*.db")):
        plain = work / f"_stk_{db_file.stem}.db"
        try:
            wdb.decrypt_db(db_file, _key, plain)
            con = sqlite3.connect(str(plain))
            try:
                for (table,) in con.execute(
                    "select name from sqlite_master where type='table' and name like 'Msg_%'"
                ):
                    for content, ct in con.execute(
                        f'select message_content, WCDB_CT_message_content from "{table}" where local_type=47'
                    ):
                        text = wdb._payload_text(content, int(ct or 0)) or ""
                        for m in _MD5_RE.finditer(text):
                            out.add(m.group(1).lower())
            finally:
                con.close()
        except Exception:  # noqa: BLE001
            continue
        finally:
            plain.unlink(missing_ok=True)
    _STICKER_CACHE[name] = out
    logger.info("[img-lib] 表情库 md5 %s 个（图片库会排除）", len(out))
    return out


def _merge_resource_images(entries: dict[str, dict[str, Any]], account: Optional[str]) -> int:
    """把「一键解密」产出的明文图片也纳入图片库。

    它们没有对应的消息行，但都是 decrypt 出来的真实图片：
    用账号密钥重新打包成 .dat（与导入一致），就能用于生成/换图。
    """
    import hashlib

    try:
        name, _db, _key = wdb._account_db(account)
    except Exception:  # noqa: BLE001
        return 0
    res_dir = get_output_dir() / "databases" / name / "resource"
    if not res_dir.is_dir():
        return 0
    aes_key, xor_key = _load_image_keys(account)
    if len(aes_key) != 16:
        logger.warning("[img-lib] 没有图片密钥，跳过解密资源目录")
        return 0
    out_dir = imported_dir()
    stickers = _sticker_md5_set(account)
    added = 0
    for path in res_dir.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
            continue
        md5 = path.stem.lower()
        if len(md5) != 32 or md5 in entries:
            continue
        if md5 in stickers:      # 表情包不是图片，交给表情库
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if len(raw) < 512:
            continue
        dat_path = out_dir / f"{md5}.dat"
        if not dat_path.is_file():
            try:
                dat_path.write_bytes(_encrypt_dat(raw, aes_key, xor_key))
            except Exception:  # noqa: BLE001
                continue
        aeskey = hashlib.md5((md5 + "aeskey").encode()).hexdigest()
        payload = ('<?xml version="1.0"?>\n<msg><img length="%d" hdlength="0" md5="%s" '
                   'cdnbigimgurl="" cdnmidimgurl="" cdnthumburl="" cdnthumblength="0" '
                   'aeskey="%s" encryver="1" filekey=""/></msg>'
                   % (dat_path.stat().st_size, md5, aeskey))
        entries[md5] = {
            "md5": md5,
            "aeskey": aeskey,
            "payload": payload,
            "chats": [],
            "samples": [],
            "months": [],
            "size": dat_path.stat().st_size,
            "name": "",
            "groups": [],
            "tags": [],
            "note": "",
            "imported": True,
            "source": "resource",
            "source_path": str(path),
        }
        added += 1
    if added:
        logger.info("[img-lib] 解密资源目录补入 %s 张", added)
    return added


def load_index() -> dict[str, Any]:
    path = image_index_path()
    if not path.is_file():
        return {"images": [], "built_at": 0}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"images": [], "built_at": 0}


def meta_path() -> Path:
    return get_output_dir() / "image_meta.json"


def load_meta() -> dict[str, dict[str, str]]:
    path = meta_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_meta(data: dict[str, dict[str, str]]) -> None:
    path = meta_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _split_values(value: Any) -> list[str]:
    """把 "a,b、c" 这类输入拆成去重列表（也接受已经是列表的）。"""
    if isinstance(value, (list, tuple, set)):
        raw = [str(v) for v in value]
    else:
        raw = re.split(r"[,，、;；|]+", str(value or ""))
    out: list[str] = []
    for item in raw:
        item = item.strip()
        if item and item not in out:
            out.append(item)
    return out


def set_meta(
    md5: str,
    *,
    name: str = "",
    group: str = "",
    note: str = "",
    groups: Any = None,
    tags: Any = None,
    favorite: Any = None,
) -> dict[str, Any]:
    """保存图片元数据：备注名 / 同图分组（可多个）/ 标签（可多个）/ 说明。"""
    md5 = str(md5 or "").strip().lower()
    if len(md5) != 32:
        raise ValueError("md5 不合法")
    data = load_meta()
    old = data.get(md5) or {}
    next_groups = _split_values(groups) if groups is not None else _split_values(old.get("groups") or group)
    next_tags = _split_values(tags) if tags is not None else _split_values(old.get("tags"))
    fav = old.get("favorite", False) if favorite is None else bool(favorite)
    entry = {
        "name": str(name or old.get("name") or ""),
        "note": str(note or old.get("note") or ""),
        "groups": next_groups,
        "tags": next_tags,
        "favorite": fav,
        "updated_at": int(time.time()),
    }
    data[md5] = entry
    save_meta(data)
    return entry


def list_images(
    account: Optional[str] = None,
    keyword: str = "",
    limit: int = 300,
    tags: Any = None,
    tag_mode: str = "any",
    group: str = "",
    favorite_only: bool = False,
) -> list[dict[str, Any]]:
    data = load_index()
    if not data.get("images"):
        data = build_index(account)
    images = data.get("images") or []
    # 读列表时合并最新的备注/分组/标签（保存后无需重建索引也能立即生效）
    meta = load_meta()
    for it in images:
        info = meta.get(str(it.get("md5"))) or {}
        it["name"] = info.get("name", it.get("name", ""))
        it["note"] = info.get("note", it.get("note", ""))
        it["groups"] = _split_values(info.get("groups") or info.get("group") or it.get("groups"))
        it["tags"] = _split_values(info.get("tags") or it.get("tags"))
        it["favorite"] = bool(info.get("favorite", it.get("favorite", False)))
        it["sendable"] = _has_real_file(it)
    kw = str(keyword or "").strip().lower()
    if kw:
        images = [
            it for it in images
            if kw in str(it.get("md5", "")).lower()
            or kw in str(it.get("name", "")).lower()
            or kw in str(it.get("note", "")).lower()
            or kw in ",".join(it.get("tags") or []).lower()
            or kw in ",".join(it.get("groups") or []).lower()
        ]
    want = _split_values(tags)
    if want:
        want_set = {w.lower() for w in want}

        def _match(it: dict[str, Any]) -> bool:
            have = {str(x).lower() for x in (it.get("tags") or [])}
            return want_set <= have if str(tag_mode).lower() == "all" else bool(want_set & have)

        images = [it for it in images if _match(it)]
    g = str(group or "").strip().lower()
    if g:
        images = [it for it in images if g in {str(x).lower() for x in (it.get("groups") or [])}]
    if favorite_only:
        images = [it for it in images if it.get("favorite")]
    return images[: max(1, int(limit))]


def all_tags(account: Optional[str] = None) -> list[str]:
    images = list_images(account, limit=10000)
    counter: dict[str, int] = {}
    for it in images:
        for tag in it.get("tags") or []:
            counter[tag] = counter.get(tag, 0) + 1
    return [t for t, _n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))]


def all_groups(account: Optional[str] = None) -> list[str]:
    images = list_images(account, limit=10000)
    counter: dict[str, int] = {}
    for it in images:
        for g in it.get("groups") or []:
            counter[g] = counter.get(g, 0) + 1
    return [g for g, _n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))]


def get_image(md5: str) -> Optional[dict[str, Any]]:
    md5 = str(md5 or "").strip().lower()
    data = load_index()
    for item in data.get("images") or []:
        if str(item.get("md5")) == md5:
            return item
    return None


def imported_dir() -> Path:
    path = get_output_dir() / "images_imported"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _encrypt_dat(plain: bytes, aes_key: str, xor_key: int) -> bytes:
    """把普通图片打包成微信 V2 格式 .dat（与 wxedit 的 encrypt_dat 一致）。"""
    import struct

    from Crypto.Cipher import AES
    from Crypto.Util import Padding

    if len(plain) <= 1024:
        aes_size = max(16, len(plain) - (len(plain) % 16))
    else:
        aes_size = 1024
    rest = plain[aes_size:]
    key = str(aes_key).encode("ascii", "ignore")[:16]
    cipher = AES.new(key, AES.MODE_ECB)
    enc_aes = cipher.encrypt(Padding.pad(plain[:aes_size], 16))
    enc_xor = bytes(b ^ int(xor_key) for b in rest)
    return bytes.fromhex("070856320807") + struct.pack("<LL", aes_size, len(rest)) + b"\x01" + enc_aes + enc_xor


def import_folder(folder: str, account: Optional[str] = None, limit: int = 200) -> dict[str, Any]:
    """把一个本地图片文件夹导入成图片库素材（加密成 .dat，带 aeskey 载荷）。"""
    import hashlib

    src = Path(str(folder or "").strip())
    if not src.is_dir():
        raise ValueError(f"文件夹不存在：{folder}")
    name, _db, _key = wdb._account_db(account)
    keys = {}
    try:
        import json as _json

        keys = _json.loads((get_output_dir() / "account_keys.json").read_text(encoding="utf-8")).get(name) or {}
    except Exception:  # noqa: BLE001
        keys = {}
    aes_key = str(keys.get("image_aes_key") or "")
    xor_raw = keys.get("image_xor_key")
    try:
        xor_key = int(str(xor_raw), 16) if str(xor_raw).lower().startswith("0x") else int(xor_raw or 0)
    except (TypeError, ValueError):
        xor_key = 0
    if len(aes_key) != 16:
        raise ValueError("没有可用的图片密钥（image_aes_key）")

    out_dir = imported_dir()
    entries: list[dict[str, Any]] = []
    for path in sorted(src.rglob("*")):
        if len(entries) >= max(1, int(limit)):
            break
        if not path.is_file() or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if len(raw) < 512:
            continue
        md5 = hashlib.md5(raw).hexdigest()
        dat = _encrypt_dat(raw, aes_key, xor_key)
        (out_dir / f"{md5}.dat").write_bytes(dat)
        aeskey = hashlib.md5((md5 + "aeskey").encode()).hexdigest()  # 32 hex，占位用（本地解密走账号密钥）
        payload = ('<?xml version="1.0"?>\n<msg><img length="%d" hdlength="0" md5="%s" '
                   'cdnbigimgurl="" cdnmidimgurl="" cdnthumburl="" cdnthumblength="0" '
                   'aeskey="%s" encryver="1" filekey=""/></msg>' % (len(dat), md5, aeskey))
        entries.append({
            "md5": md5,
            "aeskey": aeskey,
            "payload": payload,
            "chats": [],
            "samples": [],
            "months": [],
            "size": len(dat),
            "name": path.stem,
            "groups": [],
            "tags": [],
            "note": "",
            "imported": True,
            "source_path": str(path),
        })

    if not entries:
        return {"imported": 0, "count": len(load_index().get("images") or [])}

    data = load_index()
    images = data.get("images") or []
    existing = {str(it.get("md5")): it for it in images}
    for entry in entries:
        existing[entry["md5"]] = entry
    data["images"] = sorted(existing.values(), key=lambda e: (-int(e.get("size") or 0), e["md5"]))
    data["account"] = name
    data["built_at"] = int(time.time())
    image_index_path().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    logger.info("[img-lib] 从 %s 导入 %s 张", folder, len(entries))
    return {"imported": len(entries), "count": len(data["images"])}



def _has_real_file(item: dict[str, Any]) -> bool:
    """可发送 = 有真实会话来源，且该会话 attach 目录里确实存在 md5 文件。"""
    import hashlib as _hl

    md5 = str(item.get("md5") or "").lower()
    if len(md5) != 32:
        return False
    # 一键解密/文件夹导入的图：imported_dir 里有 <md5>.dat 就能发
    try:
        if (imported_dir() / f"{md5}.dat").is_file():
            return True
    except Exception:  # noqa: BLE001
        pass
    samples = item.get("samples") or []
    if not samples:
        return False
    try:
        name, db_path, _key = wdb._account_db(None)
        attach = Path(db_path).parent.parent.parent / "msg" / "attach"
    except Exception:  # noqa: BLE001
        return False
    chatted = {str(s.get("chat") or "") for s in samples if s.get("chat")}
    for chat in chatted:
        chat_dir = attach / _hl.md5(chat.encode()).hexdigest()
        if not chat_dir.is_dir():
            continue
        for path in chat_dir.rglob(f"{md5}*"):
            if path.is_file() and not path.stem.lower().endswith("_t"):
                return True
    return False


def prune_missing(account: Optional[str] = None) -> dict[str, Any]:
    """清理没有可用文件的图片条目（文件已被删除的占位记录）。"""
    data = load_index()
    images = data.get("images") or []
    if not images:
        return {"kept": 0, "removed": 0}
    try:
        name, _db, _key = wdb._account_db(account)
    except Exception:  # noqa: BLE001
        name = str(data.get("account") or "")
    attach = get_output_dir() / "databases"
    _ = attach
    account_root = Path(r"D:\xwechat_files")
    # 收集所有会话目录里的文件名（只要文件名以 md5 开头即算存在）
    candidates: set[str] = set()
    try:
        from . import wechat_db_write as _wdb

        _n, db_path, _k = _wdb._account_db(account)
        acc_dir = Path(db_path).parent.parent.parent
        attach_dir = acc_dir / "msg" / "attach"
        if attach_dir.is_dir():
            for path in attach_dir.rglob("*"):
                if path.is_file():
                    candidates.add(path.name.split(".")[0].lower())
    except Exception:  # noqa: BLE001
        pass
    imported = imported_dir()
    if imported.is_dir():
        candidates.update(p.stem.lower() for p in imported.glob("*.dat"))
    kept: list[dict[str, Any]] = []
    removed = 0
    for it in images:
        md5 = str(it.get("md5") or "").lower()
        if md5 in candidates or (imported / f"{md5}.dat").is_file():
            kept.append(it)
        else:
            removed += 1
    if removed:
        data["images"] = kept
        data["built_at"] = int(time.time())
        image_index_path().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    logger.info("[img-lib] 清理无文件条目 %s 张，保留 %s 张", removed, len(kept))
    return {"kept": len(kept), "removed": removed}
