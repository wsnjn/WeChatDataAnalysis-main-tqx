"""图片库接口：列表 / 重建 / 备注分组 / 预览；聊天内图片换图与改时间。"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .. import cloneable_index, image_library, wechat_db_write as wdb
from ..logging_config import get_logger

logger = get_logger("images_router")
router = APIRouter()


def _safe_unlink(path: Path) -> None:
    """删临时解密库；被自己或别的进程占着时不要抛异常。

    否则 finally 里的 unlink 会抛 WinError 32，把真正的原因（比如源图搬不过来）盖掉。
    """
    for _ in range(3):
        try:
            Path(path).unlink(missing_ok=True)
            return
        except OSError:
            time.sleep(0.2)


class ImageMetaRequest(BaseModel):
    md5: str = Field(..., description="图片 md5")
    name: str = Field("", description="备注名，如「复盘1」")
    note: str = Field("", description="补充说明（什么时候用）")
    groups: list[str] = Field(default_factory=list, description="同图分组：同一个分组里的 md5 视为同一张照片")
    tags: list[str] = Field(default_factory=list, description="标签：人名、用途、场景等，可多个")
    favorite: Optional[bool] = Field(None, description="收藏：常用图片，发送时优先展示")


class ReplaceImageRequest(BaseModel):
    account: Optional[str] = None
    username: str = Field(..., description="会话 username")
    local_id: int = Field(..., description="要替换的图片消息 local_id")
    md5: str = Field(..., description="换成图片库里的哪个 md5")
    create_time: Optional[int] = Field(None, description="顺便改时间（秒级时间戳）")
    auto_close: bool = Field(True, description="自动退出微信并在写完后重新启动")
    confirm: bool = Field(False, description="必须为 true")


@router.get("/api/images/cloneable", summary="可克隆图片清单（消息行 + 资源索引 size，可跨会话发送）")
async def images_cloneable(account: Optional[str] = None, limit: int = 300):
    try:
        items = await asyncio.to_thread(cloneable_index.list_cloneable, account, limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "cloneable_failed", "message": str(exc)}) from exc
    return {"status": "success", "count": len(items), "items": items}


@router.get("/api/images/list", summary="图片库列表（含 aeskey / 备注 / 同图分组 / 标签）")
async def images_list(
    account: Optional[str] = None,
    keyword: str = "",
    limit: int = 300,
    tags: str = "",
    tag_mode: str = "any",
    group: str = "",
    favorite: bool = False,
):
    try:
        items = await asyncio.to_thread(
            image_library.list_images, account, keyword, limit, tags, tag_mode, group, favorite
        )
        all_tags = await asyncio.to_thread(image_library.all_tags, account)
        all_groups = await asyncio.to_thread(image_library.all_groups, account)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "images_list_failed", "message": str(exc)}) from exc
    return {
        "status": "success",
        "count": len(items),
        "items": items,
        "all_tags": all_tags,
        "all_groups": all_groups,
    }


@router.post("/api/images/rebuild", summary="重建图片库索引（只读扫描）")
async def images_rebuild(account: Optional[str] = None):
    try:
        data = await asyncio.to_thread(image_library.build_index, account)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "images_rebuild_failed", "message": str(exc)}) from exc
    items = data.get("images") or []
    groups: dict[str, int] = {}
    for it in items:
        g = str(it.get("group") or "")
        if g:
            groups[g] = groups.get(g, 0) + 1
    return {"status": "success", "count": len(items), "groups": groups, "built_at": data.get("built_at")}


@router.post("/api/images/meta", summary="保存图片备注 / 同图分组")
async def images_meta(payload: ImageMetaRequest):
    try:
        entry = await asyncio.to_thread(
            image_library.set_meta,
            payload.md5,
            name=payload.name,
            note=payload.note,
            groups=payload.groups,
            tags=payload.tags,
            favorite=payload.favorite,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "bad_md5", "message": str(exc)}) from exc
    return {"status": "success", "md5": payload.md5, "entry": entry}


def _find_image_file(md5: str, account: Optional[str]) -> Optional[Path]:
    md5 = str(md5 or "").strip().lower()
    if len(md5) != 32:
        return None
    _name, db_path, _key, attach = image_library._account_paths(account)

    # 1) 我们自己加密入库的 .dat 优先（与图片库条目一致）
    try:
        imported = image_library.imported_dir() / f"{md5}.dat"
        if imported.is_file():
            return imported
    except Exception:  # noqa: BLE001
        pass

    # 2) 一键解密的明文图片
    res_dir = Path(r"D:\WeChatDataAnalysis-main\output\databases") / _name / "resource"
    if res_dir.is_dir():
        for path in res_dir.rglob(f"{md5}.*"):
            if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
                return path

    # 3) 会话目录里的原图（优先非 _t 缩略图）
    root = Path(attach)
    if root.is_dir():
        best = None
        for hashdir in root.iterdir():
            if not hashdir.is_dir():
                continue
            for path in hashdir.rglob(f"{md5}*"):
                if not path.is_file() or path.suffix.lower() not in {".dat", ".jpg", ".jpeg", ".png", ".gif", ".webp"}:
                    continue
                if path.stem.lower().endswith("_t"):
                    best = best or path
                    continue
                return path
        if best is not None:
            return best
    # 导入的图片（我们自己加密的 .dat）
    try:
        imported = image_library.imported_dir()
        hit = imported / f"{md5}.dat"
        if hit.is_file():
            return hit
    except Exception:  # noqa: BLE001
        pass
    # 解密资源目录兜底
    res_dir = Path(r"D:\WeChatDataAnalysis-main\output\databases") / _name / "resource"
    if res_dir.is_dir():
        for path in res_dir.rglob(f"{md5}.*"):
            if path.is_file():
                return path
    return None


def _load_image_keys(account: Optional[str]) -> tuple[bytes, int]:
    """取账号的图片密钥：aes（16 个 ASCII 字符）与 xor。"""
    import json as _json
    from ..app_paths import get_output_dir

    keys_path = get_output_dir() / "account_keys.json"
    try:
        data = _json.loads(keys_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return b"", 0
    candidates = [str(account or "")]
    try:
        name, _db, _key = wdb._account_db(account)
        candidates.append(name)
    except Exception:  # noqa: BLE001
        pass
    for key in candidates:
        entry = data.get(key) or {}
        aes = str(entry.get("image_aes_key") or "").strip()
        xor_raw = entry.get("image_xor_key")
        if aes:
            try:
                xor = int(str(xor_raw), 16) if str(xor_raw).lower().startswith("0x") else int(xor_raw or 0)
            except (TypeError, ValueError):
                xor = 0
            return aes.encode("ascii", "ignore")[:16], xor
    return b"", 0


@router.get("/api/images/preview", summary="图片预览（解密 .dat 后返回图片字节）")
async def images_preview(md5: str, account: Optional[str] = None):
    path = _find_image_file(md5, account)
    if path is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "找不到这张图"})
    data = path.read_bytes()
    if path.suffix.lower() != ".dat":
        media = _guess_media_type(data)
        return Response(content=data, media_type=media, headers={"Cache-Control": "public, max-age=300"})

    aes_key, xor_key = _load_image_keys(account)
    from ..media_helpers import _decrypt_wechat_dat_v4, _try_xor_decrypt_by_magic

    plain: Optional[bytes] = None
    if len(aes_key) == 16:
        try:
            plain = _decrypt_wechat_dat_v4(data, xor_key, aes_key)
        except Exception:  # noqa: BLE001
            plain = None
    if not plain:
        try:
            plain, _fmt = _try_xor_decrypt_by_magic(data)
        except Exception:  # noqa: BLE001
            plain = None
    if not plain:
        raise HTTPException(status_code=404, detail={"code": "decrypt_failed", "message": "这张图解不开（密钥不匹配）"})
    return Response(content=plain, media_type=_guess_media_type(plain), headers={"Cache-Control": "public, max-age=300"})


def _guess_media_type(data: bytes) -> str:
    head = bytes(data[:12])
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"GIF8"):
        return "image/gif"
    if head.startswith(b"RIFF") and b"WEBP" in head:
        return "image/webp"
    if head.startswith(b"BM"):
        return "image/bmp"
    # 微信图片绝大多数是 JPEG，识别不出来时按 JPEG 返回，交给浏览器嗅探
    return "image/jpeg"


class ImportImagesRequest(BaseModel):
    folder: str = Field(..., description="本地图片文件夹路径")
    account: Optional[str] = None
    limit: int = Field(200, description="最多导入多少张")


@router.post("/api/images/import", summary="从本地文件夹导入图片（加密成 .dat 并入图片库）")
async def images_import(payload: ImportImagesRequest):
    try:
        result = await asyncio.to_thread(image_library.import_folder, payload.folder, payload.account, payload.limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "bad_folder", "message": str(exc)}) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[images] 导入失败")
        raise HTTPException(status_code=500, detail={"code": "import_failed", "message": str(exc)}) from exc
    return {"status": "success", **result}


@router.post("/api/images/prune", summary="清理没有文件的图片条目")
async def images_prune(account: Optional[str] = None):
    try:
        result = await asyncio.to_thread(image_library.prune_missing, account)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "prune_failed", "message": str(exc)}) from exc
    return {"status": "success", **result}




class WriteMessageRequest(BaseModel):
    account: Optional[str] = None
    username: str = Field(..., description="会话 username")
    action: str = Field("send", description="send=新增一条；replace=替换已有消息")
    kind: str = Field("text", description="text / image / sticker / call")
    local_id: Optional[int] = Field(None, description="replace 时的目标消息 local_id")
    md5: str = Field("", description="image/sticker：图片库或表情库里的 md5")
    src_chat: str = Field("", description="image：可克隆图片的来源会话")
    src_local_id: Optional[int] = Field(None, description="image：可克隆图片的来源 local_id")
    text: str = Field("", description="text：文本内容")
    call_status: str = Field("", description="call：状态文案，如「通话时长 00:36」「已取消」")
    call_duration: int = Field(0, description="call：时长（秒）")
    as_sender: str = Field("me", description="me=我发的；peer=对方发的")
    create_time: Optional[int] = Field(None, description="消息时间（秒）")
    confirm: bool = Field(False, description="必须为 true")


CALL_TPL = ('<voipmsg type="VoIPBubbleMsg"><VoIPBubbleMsg><msg><![CDATA[%s]]></msg>'
            '<room_type>1</room_type><red_dot>false</red_dot><duration>%d</duration></VoIPBubbleMsg></voipmsg>')


def _fmt_call_status(status: str, duration: int) -> tuple[str, int]:
    text = str(status or "").strip()
    secs = int(duration or 0)
    if text:
        if secs <= 0:
            m = re.match(r".*?(\d{1,2}):(\d{2})\s*$", text)
            if m:
                secs = int(m.group(1)) * 60 + int(m.group(2))
        return text, max(0, secs)
    return "通话时长 %02d:%02d" % (secs // 60, secs % 60), max(0, secs)


@router.post("/api/images/message/write", summary="新增/替换消息（文本、图片、表情、通话，可自定义时间与发送方）")
async def images_write_message(payload: WriteMessageRequest):
    if not payload.confirm:
        raise HTTPException(status_code=400, detail={"code": "need_confirm", "message": "需要 confirm=true"})
    try:
        result = await asyncio.to_thread(_write_message_sync, payload)
    except wdb.EditBlocked as exc:
        raise HTTPException(status_code=409, detail={"code": "blocked", "message": str(exc)}) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[images] 写消息失败")
        raise HTTPException(status_code=500, detail={"code": "write_failed", "message": str(exc)}) from exc
    return {"status": "success", **result}


def _write_message_sync(payload: WriteMessageRequest) -> dict[str, Any]:
    if wdb._wechat_pids():
        raise wdb.EditBlocked("微信正在运行，请先完全退出微信。")
    kind = str(payload.kind or "text").lower()
    action = str(payload.action or "send").lower()
    if kind == "image" and action == "send" and payload.src_chat and payload.src_local_id:
        return {"action": "send", "kind": "image", "mode": "clone", **wdb.clone_image_message(
            payload.account,
            str(payload.src_chat),
            int(payload.src_local_id),
            str(payload.username),
            create_time=int(payload.create_time or time.time()),
            as_sender=str(payload.as_sender or "me"),
            confirm=True,
        )}
    wdb._release_native_core()

    name, db_path, key_hex = wdb._account_db(payload.account)
    chat = str(payload.username)
    table = "Msg_" + hashlib.md5(chat.encode()).hexdigest()
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_img_write.db"
    enc = work / "_img_write.enc.db"
    entry: dict[str, Any] = {}
    if kind == "image":
        entry = image_library.get_image(payload.md5) or {}
        if not entry.get("payload") or not entry.get("aeskey"):
            raise wdb.EditBlocked("图片库里没有这张可用的图（或缺 aeskey）。")
        if entry.get("cloneable") and entry.get("src_chat") and action == "send":
            # 按文档：整条克隆（载荷原样 + 文件改名全套 + 索引 status=1）
            res = wdb.clone_image_message(
                payload.account,
                str(entry["src_chat"]),
                int(entry.get("src_local_id") or 0),
                str(payload.username),
                create_time=int(payload.create_time or time.time()),
                as_sender=str(payload.as_sender or "me"),
                confirm=True,
            )
            return {"action": "send", "kind": "image", "mode": "clone", **res}
        if not (entry.get("samples") or []):
            # 没有真实消息来源（一键解密/文件夹导入的图）：只要 imported_dir 里有 dat 就能发，
            # 发送后会补建缩略图 + 登记 hardlink，保证气泡能画出来
            if not (image_library.imported_dir() / f"{str(payload.md5).lower()}.dat").is_file():
                raise wdb.EditBlocked("这张图在本地没有可用的 .dat 文件，请先重建图片库或重新导入。")
    sticker_src = None
    if kind == "sticker":
        sticker_src = _find_sticker_source(payload.account, payload.md5)
        if sticker_src is None:
            # 用最小合法载荷兜底：md5 + 本地表情文件即可
            raise wdb.EditBlocked(
                "这个表情在本机没有真实消息记录（拼出来的载荷微信不认，会显示空白）。"
                "请先在微信里真实收发一次该表情，或从聊天里已存在的表情选。"
            )
    try:
        info = wdb.decrypt_db(db_path, key_hex, plain)
        con = sqlite3.connect(str(plain))
        con.row_factory = sqlite3.Row
        if not con.execute("select 1 from sqlite_master where type='table' and name=?", (table,)).fetchone():
            wdb._ensure_chat_table(con, table)
        me = con.execute('select rowid from "Name2Id" where user_name=?', ((wdb._account_db(payload.account)[0],))).fetchone()
        me_row = me[0] if me else None
        peer_row = con.execute('select rowid from "Name2Id" where user_name=?', (chat,)).fetchone()
        peer = int(peer_row[0]) if peer_row else None
        if me_row is None or peer is None:
            raise wdb.EditBlocked("Name2Id 里缺少双方账号记录。")
        ts = int(payload.create_time or time.time())
        as_me = str(payload.as_sender).lower() != "peer"
        sid = int(me_row) if as_me else int(peer)
        status, origin = (2, 1) if as_me else (3, 2)

        if action == "replace":
            if not payload.local_id:
                raise wdb.EditBlocked("replace 需要 local_id")
            row = con.execute(f'select * from "{table}" where local_id=?', (int(payload.local_id),)).fetchone()
            if row is None:
                raise wdb.EditBlocked(f"消息不存在：{table}#{payload.local_id}")
            local_id = int(payload.local_id)
            sid = int(row["real_sender_id"])
            status, origin = int(row["status"]), int(row["origin_source"])
            as_me = sid == int(me_row)
        else:
            local_id = int(con.execute(f'select max(local_id) from "{table}"').fetchone()[0] or 0) + 1

        if kind == "text":
            ltype, text_payload = 1, str(payload.text or "")
        elif kind == "call":
            text, secs = _fmt_call_status(payload.call_status, payload.call_duration)
            ltype, text_payload = 50, CALL_TPL % (text, secs)
        elif kind == "image":
            ltype, text_payload = 3, entry["payload"]
        else:
            ltype, text_payload = 47, sticker_src["payload"]

        server_id = int(row["server_id"]) if action == "replace" else wdb.allocate_server_id(con, name, ts, local_id)
        if action == "replace":
            con.execute(
                f'update "{table}" set message_content=?, local_type=?, create_time=?, sort_seq=?, WCDB_CT_message_content=0 where local_id=?',
                (text_payload, ltype, ts, ts * 1000 + local_id, local_id),
            )
        else:
            con.execute(
                f'insert into "{table}" (local_id, server_id, local_type, sort_seq, real_sender_id, create_time, status, '
                "upload_status, download_status, server_seq, origin_source, source, message_content, compress_content, "
                "packed_info_data, WCDB_CT_message_content, WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (local_id, server_id, ltype, ts * 1000 + local_id, sid, ts, status, 0, 0, 0,
                 origin, wdb.MSG_SOURCE_XML, text_payload, None, wdb.packed_info(sid), 0, 0),
            )
        con.commit()
        con.close()
        if wdb.compact_plain(plain) != "ok":
            raise RuntimeError("整理后完整性异常")
        wdb.encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
        wdb.backup_files(db_path, wdb.backup_root_for(name))
        try:
            wdb.install_db(enc, db_path)
        except Exception:
            wdb._release_native_core()
            import subprocess as _sp
            _sp.run(["taskkill", "/F", "/IM", "wechatdb_broker.exe"], capture_output=True)
            import time as _time
            _time.sleep(1.5)
            wdb.install_db(enc, db_path)
        ok, detail, _ = wdb.verify_all_pages(db_path, key_hex)
        if not ok:
            raise RuntimeError(f"复查失败：{detail}")

        copy_info: dict[str, Any] = {}
        if kind == "image" and entry.get("src_chat"):
            src_chat = str((entry.get("samples") or [{}])[0].get("chat") or "")
            copy_info = wdb.copy_media_assets(db_path, src_chat, chat, entry["payload"], ts)
            if not copy_info.get("ok"):
                # 图片库里的图可能只有 output/images_imported/<md5>.dat（不在任何会话目录）
                md5 = str(payload.md5).lower()
                month = time.strftime("%Y-%m", time.localtime(ts))
                chat_dir = Path(db_path).parent.parent.parent / "msg" / "attach" / hashlib.md5(chat.encode()).hexdigest()
                target = chat_dir / month / "Img"
                target.mkdir(parents=True, exist_ok=True)
                src = image_library.imported_dir() / f"{md5}.dat"
                if not src.is_file():
                    raise wdb.EditBlocked("图片文件不存在（库里只有索引，没有 .dat），请先重建图片库。")
                dst = target / f"{md5}.dat"
                if dst.exists():
                    try:
                        os.chmod(dst, 0o666)
                    except OSError:
                        pass
                shutil.copyfile(src, dst)
                copy_info = {"ok": True, "target": str(target), "copied": [dst.name], "fallback": "imported"}
            _register_image_indexes(payload.account, chat, payload.md5, ts, copy_info, local_id)
            # 缩略图必须是完整 JPEG 微信才画；源图（解密资源/导入图）没有 _t.dat，这里现做
            thumb_info: dict[str, Any] = {}
            try:
                thumb_info = wdb.rebuild_thumbnails(payload.account, chat, [int(local_id)])
            except Exception as exc:  # noqa: BLE001
                logger.warning("[images] 发送图片后重建缩略图失败：%s", exc)
            try:
                wdb.register_images_bulk(payload.account, chat, [int(local_id)])
            except Exception as exc:  # noqa: BLE001
                logger.warning("[images] 发送图片后登记 hardlink 失败：%s", exc)
            copy_info = {**copy_info, "thumb": thumb_info.get("rebuilt", 0)}
        _update_session(payload.account, chat, local_id, ts, ltype, text_payload, as_me, sid)
        return {"action": action, "kind": kind, "local_id": local_id, "create_time": ts, "file_copy": copy_info}
    finally:
        _safe_unlink(plain)
        _safe_unlink(enc)
        wdb._release_native_core()


def _find_sticker_source(account: Optional[str], md5: str) -> Optional[dict[str, Any]]:
    md5 = str(md5 or "").strip().lower()
    if len(md5) != 32:
        return None
    name, db_path, key_hex = wdb._account_db(account)
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_sticker_src.db"
    try:
        wdb.decrypt_db(db_path, key_hex, plain)
        con = sqlite3.connect(str(plain))
        try:
            tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")]
            for table in tables:
                try:
                    rows = con.execute(
                        f'select message_content from "{table}" where local_type=47 and message_content like ? limit 1',
                        (f"%{md5}%",),
                    ).fetchall()
                except sqlite3.Error:
                    continue
                if rows:
                    text = wdb._payload_text(rows[0][0], 0) or ""
                    import re as _re
                    m = _re.search(r'md5="([0-9a-fA-F]{32})"', text)
                    if not m:
                        continue
                    md5 = m.group(1).lower()
                    exist = False
                    for acc_dir in _account_roots(payload_account):
                        f = Path(acc_dir) / "business" / "emoticon" / "Persist" / md5[:2] / md5
                        if f.is_file():
                            exist = True
                            break
                    if exist:
                        return {"table": table, "payload": rows[0][0], "md5": md5}
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return None
    finally:
        _safe_unlink(plain)
    return _sticker_template(account, md5)



def _account_roots(account: Optional[str]):
    roots = []
    try:
        name, db_path, _k = wdb._account_db(account)
        roots.append(str(Path(db_path).parent.parent.parent))
    except Exception:  # noqa: BLE001
        pass
    return roots

def _sticker_template(account, md5: str):
    """没有表情消息时，用任意一条真实表情载荷做模板，只替换 md5。"""
    name, db_path, key_hex = wdb._account_db(account)
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_sticker_tpl.db"
    try:
        wdb.decrypt_db(db_path, key_hex, plain)
        con = sqlite3.connect(str(plain))
        try:
            tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")]
            for table in tables:
                rows = con.execute(
                    f'select message_content from "{table}" where local_type=47 limit 1'
                ).fetchall()
                if not rows:
                    continue
                text = wdb._payload_text(rows[0][0], 0)
                if "md5=" not in text:
                    continue
                return {"table": table, "payload": re.sub(r'md5="[0-9a-fA-F]{32}"', f'md5="{md5}"', text, count=1), "template": True}
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return None
    finally:
        _safe_unlink(plain)
    return None


def _update_session(account: Optional[str], chat: str, local_id: int, ts: int, ltype: int, payload: str, as_me: bool, sid: int) -> None:
    name, db_path, key_hex = wdb._account_db(account)
    sess = Path(db_path).parent.parent / "session" / "session.db"
    if not sess.is_file():
        return
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_write_sess.db"
    enc = work / "_write_sess.enc.db"
    try:
        info = wdb.decrypt_db(sess, key_hex, plain)
        con = sqlite3.connect(str(plain))
        summary = {1: payload[:200], 3: "[图片]", 47: "[表情]", 50: "[语音通话]"}.get(ltype, payload[:200])
        con.execute(
            "update SessionTable set last_timestamp=?, sort_timestamp=?, last_msg_locald_id=?, last_msg_type=?, "
            "last_msg_sub_type=0, summary=?, last_msg_sender=?, last_sender_display_name=? where username=?",
            (ts, ts, local_id, ltype, summary, "", "", chat),
        )
        con.commit()
        con.close()
        wdb.compact_plain(plain)
        wdb.encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
        wdb.install_db(enc, sess)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[images] 会话表同步失败：%s", exc)
    finally:
        _safe_unlink(plain)
        _safe_unlink(enc)


@router.post("/api/images/message/replace", summary="把聊天里的一张图片换成图片库里的另一张（可同时改时间）")
async def images_replace(payload: ReplaceImageRequest):
    if not payload.confirm:
        raise HTTPException(status_code=400, detail={"code": "need_confirm", "message": "需要 confirm=true"})
    try:
        if payload.auto_close:
            # 一键换图：自动关微信 → 换图 → 自动把微信拉起来
            result = await asyncio.to_thread(
                wdb.run_with_wechat_closed, _replace_image_sync, payload, restart=True
            )
        else:
            result = await asyncio.to_thread(_replace_image_sync, payload)
    except wdb.EditBlocked as exc:
        raise HTTPException(status_code=409, detail={"code": "blocked", "message": str(exc)}) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("[images] 换图失败")
        raise HTTPException(status_code=500, detail={"code": "replace_failed", "message": str(exc)}) from exc
    return {"status": "success", **result}


def _copy_image_files(
    db_path: Path,
    chat: str,
    ts: int,
    local_id: int,
    files: dict[int, Path],
    payload_text: str,
) -> dict[str, Any]:
    """把「按索引 size 解析出来的真实文件」落到目标会话目录。

    比 copy_media_assets 的「按缩略图长度猜」可靠：换图时源图必须精确，
    猜错就会换上一张别的图。命名沿用铁律 2：<local_id>_<create_time>.dat + <md5>.dat。
    """
    attach = Path(db_path).parent.parent.parent / "msg" / "attach" / hashlib.md5(chat.encode()).hexdigest()
    month = time.strftime("%Y-%m", time.localtime(int(ts)))
    target_dir = attach / month / "Img"
    target_dir.mkdir(parents=True, exist_ok=True)
    md5_match = re.search(r'md5="([0-9a-fA-F]{32})"', payload_text or "")
    md5 = md5_match.group(1).lower() if md5_match else ""
    # 用「当前时间」做文件名后缀，而不是消息原来的 create_time：
    # 换图时如果沿用 <local_id>_<原时间>，文件名和旧图一模一样，
    # 微信会沿用 Bubble 缓存里那张旧图（表现为「App 显示新的、微信还是旧的」）。
    stem = f"{int(local_id)}_{int(time.time())}"
    copied: list[str] = []
    sizes: dict[int, int] = {}
    for rtype, suffix in ((131073, ""), (262145, "_t"), (65537, "_h")):
        src = files.get(int(rtype))
        if src is None or not Path(src).is_file():
            continue
        dst = target_dir / f"{stem}{suffix}.dat"
        # 同一个会话里换图时，源文件和目标可能是同一个路径 → 不能自己复制自己
        if Path(src).resolve() == dst.resolve():
            copied.append(dst.name)
            sizes[int(rtype)] = int(dst.stat().st_size)
            continue
        wdb._force_writable(dst)   # 目标文件可能是上次留下的只读副本
        last_exc: Exception | None = None
        for attempt in range(4):
            try:
                wdb._force_writable(dst)
                shutil.copyfile(src, dst)
                last_exc = None
                break
            except OSError as exc:
                last_exc = exc
                time.sleep(0.25 * (attempt + 1))
        if last_exc is not None:
            raise wdb.EditBlocked(
                f"替换目标文件失败（{last_exc}）。确认微信已完全退出、且没有别的程序占用这张图后重试。"
            )
        copied.append(dst.name)
        sizes[int(rtype)] = int(dst.stat().st_size)
        if md5:
            try:
                alt = target_dir / f"{md5}{suffix}.dat"
                wdb._force_writable(alt)
                if alt.resolve() != dst.resolve():
                    shutil.copyfile(dst, alt)
                copied.append(f"{md5}{suffix}.dat")
            except OSError:
                pass
    return {
        "ok": bool(copied),
        "copied": copied,
        "media_id": md5,
        "file_name": stem,
        "sizes": sizes,
        "target": str(target_dir),
    }


def _parse_field3(packed: bytes) -> str:
    """从 packed_info_data 里取出 field3 的图片文件名。"""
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
        payload = packed[pos:pos + length]
        if payload.startswith(b'" '):
            return payload[2:].decode("utf-8", "ignore")
        idx = packed.find(b"\x1a", idx + 1)
    return ""


def _resolve_source_files(
    account: Optional[str],
    db_path: Path,
    key_hex: str,
    work: Path,
    chat_hint: str,
    entries: list[tuple[str, int]],
    target_md5: str,
) -> tuple[dict[int, Path], str]:
    """找出「载荷 md5 正好等于目标 md5」的那条源消息，并按它的 field3 定位文件。

    为什么不能直接按 md5 猜：微信存盘文件名和载荷 md5 没关系，而且同一个 md5
    可能出现在多条消息里（我们换过图之后尤其如此）。只有按「消息行的载荷 md5 +
    该行 field3 指向的真实文件」取，才能保证搬过去的就是那张图。
    """
    plain = work / "_src_scan.db"
    wdb.decrypt_db(db_path, key_hex, plain)
    con = sqlite3.connect(str(plain))
    account_dir = Path(db_path).parent.parent.parent
    try:
        for chat, local_id in entries:
            if not chat or not local_id:
                continue
            table = "Msg_" + hashlib.md5(str(chat).encode()).hexdigest()
            try:
                row = con.execute(
                    f'select message_content, WCDB_CT_message_content, packed_info_data, create_time '
                    f'from "{table}" where local_id=?',
                    (int(local_id),),
                ).fetchone()
            except sqlite3.Error:
                continue
            if not row:
                continue
            text = wdb._payload_text(row[0], int(row[1] or 0)) or ""
            m = re.search(r'md5="([0-9a-fA-F]{32})"', text)
            if not m or m.group(1).lower() != target_md5:
                continue
            field3 = _parse_field3(bytes(row[2]) if row[2] else b"")
            if not field3:
                continue
            month = time.strftime("%Y-%m", time.localtime(int(row[3] or 0)))
            img_dir = account_dir / "msg" / "attach" / hashlib.md5(str(chat).encode()).hexdigest() / month / "Img"
            files: dict[int, Path] = {}
            for rtype, suffix in ((131073, ""), (262145, "_t"), (65537, "_h")):
                candidate = img_dir / f"{field3}{suffix}.dat"
                if candidate.is_file():
                    files[int(rtype)] = candidate
            if files.get(131073) is not None:
                return files, chat
        return {}, ""
    finally:
        con.close()
        _safe_unlink(plain)


def _replace_image_sync(payload: ReplaceImageRequest) -> dict[str, Any]:
    if wdb._wechat_pids():
        raise wdb.EditBlocked("微信正在运行，请先完全退出微信再改图。")
    entry = image_library.get_image(payload.md5)
    if entry is None:
        raise wdb.EditBlocked("图片库里没有这张图，先重建图片库。")
    if not entry.get("aeskey"):
        raise wdb.EditBlocked("这张图没有 aeskey，换上去微信会显示已过期。")

    name, db_path, key_hex = wdb._account_db(payload.account)
    work = wdb.backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_img_replace.db"
    enc = work / "_img_replace.enc.db"
    chat = str(payload.username)
    table = "Msg_" + hashlib.md5(chat.encode()).hexdigest()
    md5 = str(payload.md5).strip().lower()
    try:
        info = wdb.decrypt_db(db_path, key_hex, plain)
        con = sqlite3.connect(str(plain))
        con.row_factory = sqlite3.Row
        try:
            row = con.execute(f'select * from "{table}" where local_id=?', (int(payload.local_id),)).fetchone()
            if row is None:
                raise wdb.EditBlocked(f"消息不存在：{table}#{payload.local_id}")
            if int(row["local_type"]) != 3:
                raise wdb.EditBlocked("这条不是图片消息，不能换图。")
            ts = int(payload.create_time or row["create_time"])
            sender_id = int(row["real_sender_id"] or 0)
            server_id = int(row["server_id"] or 0)
            old_field3 = _parse_field3(bytes(row["packed_info_data"] or b""))
            old_md5_match = re.search(r'md5="([0-9a-fA-F]{32})"', wdb._payload_text(row["message_content"], int(row["WCDB_CT_message_content"] or 0)) or "")
            old_md5 = old_md5_match.group(1).lower() if old_md5_match else ""
        finally:
            # 必须先把连接关掉：后面搬文件失败时，finally 要 unlink 这个明文库，
            # 自己还开着就会变成 WinError 32「另一个程序正在使用此文件」，
            # 把真正的原因（源图搬不过来）盖掉。
            con.close()

        # ① 先搬文件：按「载荷 md5 相同」的真实源消息 + 它的 field3 定位，取不到就拒绝
        text = str(entry["payload"] or "")
        entries: list[tuple[str, int]] = []
        if entry.get("src_chat") and entry.get("src_local_id"):
            entries.append((str(entry["src_chat"]), int(entry["src_local_id"])))
        for sample in entry.get("samples") or []:
            pair = (str(sample.get("chat") or ""), int(sample.get("local_id") or 0))
            if pair not in entries:
                entries.append(pair)
        files, _src_chat = _resolve_source_files(
            payload.account, db_path, key_hex, work, chat, entries, md5
        )
        if files:
            copy_info = _copy_image_files(db_path, chat, ts, int(payload.local_id), files, text)
        else:
            copy_info = wdb.copy_media_assets(db_path, "", chat, text, ts)
        if not copy_info.get("ok"):
            raise wdb.EditBlocked(
                "没有找到这张图的原文件（库里所有引用这张图的消息都没有可用的 .dat），"
                "换上去会是空白，已中止。换一张图试试。"
            )
        file_name = str(copy_info.get("file_name") or "")

        # ② 再更新消息行：载荷 + CT=0 + field3（缺了字段 3 微信找不到文件，必空白）
        new_text = str(entry["payload"] or "")
        con = sqlite3.connect(str(plain))
        try:
            con.execute(
                f'update "{table}" set message_content=?, WCDB_CT_message_content=0, '
                "compress_content=NULL, create_time=?, sort_seq=?, packed_info_data=? where local_id=?",
                (
                    new_text,
                    ts,
                    ts * 1000 + int(payload.local_id),
                    wdb.packed_info(sender_id, file_name),
                    int(payload.local_id),
                ),
            )
            con.commit()
        finally:
            con.close()
        if wdb.compact_plain(plain) != "ok":
            raise RuntimeError("整理后完整性异常")
        wdb.encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
        wdb.backup_files(db_path, wdb.backup_root_for(name))
        # 关键：装库前必须先放掉本进程自己的 WCDB 句柄并确认没被占用，
        # 否则 os.replace 会以 WinError 5/32 失败（自己占着自己的文件）。
        wdb._release_native_core()
        wdb._probe_unlocked(db_path.parent, db_path.name)
        wdb.install_db(enc, db_path)
        ok, detail, _ = wdb.verify_all_pages(db_path, key_hex)
        if not ok:
            raise RuntimeError(f"复查失败：{detail}")

        # ③ 索引：status=1 + 真实字节数（缺了这条图片也是空白）
        reg = wdb.register_media_resource(
            payload.account,
            chat_username=chat,
            local_id=int(payload.local_id),
            local_type=3,
            create_time=ts,
            sender_username=name,
            svr_id=server_id,
            origin_source=1,
            file_sizes=copy_info.get("sizes") or {},
        )
        # ④ hardlink / 索引时间（失败不阻断，主流程已写完）
        try:
            _register_image_indexes(payload.account, chat, md5, ts, copy_info, int(payload.local_id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[images] 换图后索引登记失败：%s", exc)
        # ⑤ 删掉旧文件名对应的图，避免微信继续用旧缓存/旧文件
        #    只删「<local_id>_<时间>」这种本消息专属的名字，别碰 <md5>.dat（可能被多条消息共用）
        if old_field3 and old_field3 != file_name and old_field3.startswith(f"{int(payload.local_id)}_"):
            attach = Path(db_path).parent.parent.parent / "msg" / "attach" / hashlib.md5(chat.encode()).hexdigest()
            for suffix in ("", "_t", "_h"):
                stale = attach / time.strftime("%Y-%m", time.localtime(ts)) / "Img" / f"{old_field3}{suffix}.dat"
                try:
                    if stale.is_file():
                        wdb._force_writable(stale)   # 只读文件删不掉会报 WinError 5
                        stale.unlink()
                        logger.info("[images] 已删除旧图文件 %s", stale.name)
                except OSError as exc:
                    logger.warning("[images] 删除旧图失败 %s: %s", stale.name, exc)
        return {
            "username": chat,
            "local_id": int(payload.local_id),
            "md5": md5,
            "create_time": ts,
            "file_name": file_name,
            "file_copy": copy_info,
            "resource": reg,
        }
    finally:
        _safe_unlink(plain)
        _safe_unlink(enc)
        wdb._release_native_core()


def _register_image_indexes(account: Optional[str], chat: str, md5: str, ts: int, copy_info: dict[str, Any], local_id: int = 0) -> None:
    name, db_path, key_hex = wdb._account_db(account)
    import hashlib as _hl

    month = time.strftime("%Y-%m", time.localtime(ts))
    # hardlink
    hl = Path(db_path).parent.parent / "hardlink" / "hardlink.db"
    if hl.is_file():
        plain = wdb.backup_root_for(name) / "_work" / "_img_hl.db"
        enc = plain.with_suffix(".enc.db")
        try:
            info = wdb.decrypt_db(hl, key_hex, plain)
            con = sqlite3.connect(str(plain))
            row = con.execute("select md5_hash, type, extra_buffer from image_hardlink_info_v4 where md5=? limit 1", (md5,)).fetchone()
            dir1 = _ensure_dir_id(con, _hl.md5(chat.encode()).hexdigest())
            dir2 = _ensure_dir_id(con, month)
            # 关键：同一个 md5 在同一目录下可能已经堆了好几行（历史每次克隆/换图各插一行），
            # 微信按 (md5, dir1, dir2) 取哪一行是不确定的 —— 取到旧行就会显示另一张图。
            # 这里先清掉该组合的全部旧行，只留一行指向本次真正落盘的文件名。
            con.execute(
                "delete from image_hardlink_info_v4 where md5=? and dir1=? and dir2=?",
                (md5, dir1, dir2),
            )
            file_name = str((copy_info or {}).get("file_name") or "") or f"{md5}.dat"
            size = int(((copy_info or {}).get("sizes") or {}).get(131073) or 0)
            if not size:
                target = Path(copy_info.get("target") or "")
                candidate = target / f"{file_name}.dat"
                if candidate.exists():
                    size = candidate.stat().st_size
            con.execute(
                "insert into image_hardlink_info_v4 (md5_hash, md5, type, file_name, file_size, modify_time, dir1, dir2, extra_buffer) "
                "values (?,?,?,?,?,?,?,?,?)",
                (
                    row[0] if row else 0,
                    md5,
                    row[1] if row else 2,
                    f"{file_name}.dat",
                    size,
                    int(time.time()),
                    dir1,
                    dir2,
                    row[2] if row else b"",
                ),
            )
            con.commit()
            con.close()
            wdb.compact_plain(plain)
            wdb.encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
            wdb._release_native_core()
            wdb._probe_unlocked(hl.parent, hl.name)
            wdb.install_db(enc, hl)
        finally:
            _safe_unlink(plain)
            _safe_unlink(enc)
    # message_resource
    res = Path(db_path).parent / "message_resource.db"
    if res.is_file():
        plain = wdb.backup_root_for(name) / "_work" / "_img_res.db"
        enc = plain.with_suffix(".enc.db")
        try:
            info = wdb.decrypt_db(res, key_hex, plain)
            con = sqlite3.connect(str(plain))
            chat_id = _ensure_dir_id(con, chat, table="ChatName2Id")
            con.execute(
                "update MessageResourceInfo set message_create_time=? "
                "where chat_id=? and message_local_id=? and message_local_type=3",
                (ts, chat_id, int(local_id)),
            )
            con.execute(
                "update MessageResourceDetail set create_time=? where message_id in "
                "(select message_id from MessageResourceInfo where chat_id=? and message_local_id=? and message_local_type=3)",
                (ts, chat_id, int(local_id)),
            )
            con.commit()
            con.close()
            wdb.compact_plain(plain)
            wdb.encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
            wdb._release_native_core()
            wdb._probe_unlocked(res.parent, res.name)
            wdb.install_db(enc, res)
        finally:
            _safe_unlink(plain)
            _safe_unlink(enc)


def _ensure_dir_id(con: sqlite3.Connection, value: str, table: str = "dir2id") -> int:
    col = "username" if table == "dir2id" else "user_name"
    row = con.execute(f'select rowid from "{table}" where {col}=?', (value,)).fetchone()
    if row:
        return int(row[0])
    con.execute(f'insert into "{table}"({col}) values (?)', (value,))
    return int(con.execute("select last_insert_rowid()").fetchone()[0])
