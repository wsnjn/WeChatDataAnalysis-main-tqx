"""微信数据库编辑器 · Web 版后端（本地 HTTP 服务，微信桌面端风格）

启动: python server.py  -> 自动打开 http://127.0.0.1:8777
接口全部本地，不联网。
"""
import base64
import hashlib
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import library as lib  # noqa: E402
import app as ed  # noqa: E402  复用 render/type_label/voip 等
import wxdb  # noqa: E402

WEB = os.path.join(HERE, "web")
CONFIG = os.path.join(HERE, "config.json")
WORK = os.path.join(HERE, "work")
BACKUPS = os.path.join(HERE, "backups")
def _cfg_value(key, default):
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"), encoding="utf-8-sig") as fh:
            return json.load(fh).get(key) or default
    except Exception:
        return default


DATA_DIR = _cfg_value("data_dir", r"D:\xwechat_files")
EXPORT_DIR = _cfg_value("export_dir", os.path.join(os.path.dirname(os.path.abspath(__file__)), "exports"))
PORT = 8777

BASE_MASK = ed.BASE_MASK

STATE = {
    "account": None,
    "account_dir": None,
    "self_wxid": "",
    "key": "",
    "chats": [],
    "tables": set(),
    "messages": {},      # username -> list
    "pending": {},       # (table, local_id) -> {...}
    "loaded_at": None,
}
LOCK = threading.Lock()


# ------------------------------------------------------------------ helpers
def log(msg: str) -> None:
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        with open(os.path.join(HERE, "web_server.log"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def load_keys() -> dict:
    try:
        with open(CONFIG, encoding="utf-8-sig") as fh:
            return json.load(fh).get("keys", {})
    except Exception:  # noqa: BLE001
        return {}


def load_aliases() -> dict:
    try:
        with open(CONFIG, encoding="utf-8-sig") as fh:
            return json.load(fh).get("aliases", {}) or {}
    except Exception:  # noqa: BLE001
        return {}


def save_alias(username: str, name: str) -> None:
    try:
        with open(CONFIG, encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
    except Exception:  # noqa: BLE001
        cfg = {}
    aliases = cfg.setdefault("aliases", {})
    if name:
        aliases[username] = name
    else:
        aliases.pop(username, None)
    with open(CONFIG, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=1)


def decrypt(path: str, key: str, out: str) -> dict:
    info = wxdb.decrypt_db(path, key, out)
    wxdb.compact_plain(out)
    return info


def self_wxid_of(account_dir_name: str) -> str:
    head, _, tail = account_dir_name.rpartition("_")
    return head if head and len(tail) == 4 else account_dir_name


def refresh_contact_cache() -> None:
    """线上 contact.db 比本地解密副本新时重新解密（否则新加的好友认不出名字）。"""
    acc = STATE.get("account")
    if not acc:
        return
    live = os.path.join(DATA_DIR, acc, "db_storage", "contact", "contact.db")
    work = os.path.join(WORK, "contact_contact.db")
    try:
        if not os.path.exists(live):
            return
        if os.path.exists(work) and os.path.getmtime(work) >= os.path.getmtime(live):
            return
        wxdb.decrypt_db(live, load_keys()[acc], work)
        log("联系人缓存已刷新")
    except Exception as exc:  # noqa: BLE001
        log(f"刷新联系人缓存失败: {exc}")


def read_contacts() -> dict:
    refresh_contact_cache()
    path = os.path.join(WORK, "contact_contact.db")
    names = {}
    if not os.path.exists(path):
        return names
    con = sqlite3.connect(path)
    try:
        for t in ("contact", "stranger"):
            try:
                for u, r, n in con.execute(f"select username, remark, nick_name from {t}"):
                    if u and not u.endswith("@stranger"):
                        names[u] = (r or n or "").strip()
            except sqlite3.Error:
                pass
    finally:
        con.close()
    return {k: v for k, v in names.items() if v}


def load_image_key(account: str) -> tuple:
    """返回 (aes_ascii, xor_key)。

    优先级：config.json 里手动填的 imageKeys（可覆盖）> library/image_keys.json（自动派生）。
    """
    try:
        with open(CONFIG, encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
        aes = (cfg.get("imageKeys") or {}).get(account, "")
        if aes:
            return aes, int((cfg.get("imageXor") or {}).get(account, 0x56))
    except Exception:  # noqa: BLE001
        pass
    p = os.path.join(HERE, "library", "image_keys.json")
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as fh:
                data = json.load(fh).get(account)
            if data and data.get("aes"):
                return data["aes"], int(data.get("xor", 0x56))
        except Exception:  # noqa: BLE001
            pass
    return "", 0x56


def save_image_key(account: str, aes: str) -> None:
    try:
        with open(CONFIG, encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
    except Exception:  # noqa: BLE001
        cfg = {}
    cfg.setdefault("imageKeys", {})[account] = aes.strip()
    with open(CONFIG, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=1)


def get_library(rebuild: bool = False) -> list:
    acc = STATE["account"]
    if not acc:
        return []
    path = os.path.join(HERE, "library", f"index_{acc}.json")
    if rebuild or not os.path.exists(path):
        lib.build(acc)
    aes, xor = load_image_key(acc)
    if aes:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if rebuild or not (data.get("decrypted") or {}).get("ok"):
                lib.decrypt_previews(acc, aes, xor)
        except Exception as exc:  # noqa: BLE001
            log(f"图片解密失败: {exc}")
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh).get("entries", [])
    except Exception:  # noqa: BLE001
        return []


def do_apply_image(username: str, local_id: int, src_md5: str) -> dict:
    """把素材库里某张图覆盖到目标图片消息的 .dat 上（微信同账号同密钥，能直接解出）。"""
    chat = next((c for c in STATE["chats"] if c["username"] == username), None)
    if not chat:
        return {"ok": False, "error": "会话不存在"}
    msgs = chat_messages(username)
    msg = next((m for m in msgs if m["id"] == local_id), None)
    if not msg:
        return {"ok": False, "error": "消息不存在"}
    if (msg["type"] & BASE_MASK) != 3:
        return {"ok": False, "error": "只能替换「图片」类型消息"}
    xml = msg.get("raw") or ed.decompress_message(msg.get("text"), None)
    m = re.search(r'md5="([0-9a-fA-F]{32})"', xml or "")
    if not m:
        return {"ok": False, "error": "这条消息里没有找到图片 md5"}
    target_md5 = m.group(1).lower()

    entries = get_library()
    src = next((e for e in entries if e["md5"] == src_md5 and e["kind"] == "image"), None)
    if not src:
        return {"ok": False, "error": "素材库里没有这张图"}
    if src["md5"] == target_md5:
        return {"ok": False, "error": "选的就是原图"}

    chat_dir = hashlib.md5(username.encode()).hexdigest()
    month = datetime.fromtimestamp(msg["ts"]).strftime("%Y-%m")
    folder = os.path.join(STATE["account_dir"], "msg", "attach", chat_dir, month, "Img")
    os.makedirs(folder, exist_ok=True)

    # 首选方案：不碰可能被微信占用的原文件，直接把素材图以它自己的 md5 放进该会话目录，
    # 再把消息 XML 指向新 md5。微信按 md5 解析路径，所以这样同样能显示。
    new_path = os.path.join(folder, src_md5 + ".dat")
    new_md5 = src_md5
    method = "new-file"
    if not os.path.exists(new_path) or os.path.getsize(new_path) != os.path.getsize(src["path"]):
        shutil.copy2(src["path"], new_path)
    # 顺手把缩略图也放好（有就放）
    src_thumb = os.path.join(os.path.dirname(src["path"]), src_md5 + "_t.dat")
    if os.path.exists(src_thumb):
        try:
            shutil.copy2(src_thumb, os.path.join(folder, src_md5 + "_t.dat"))
        except OSError:
            pass

    # 万一原 XML 里的 md5 与素材图相同（极少见）或想原地替换，也尝试覆盖一次，成功就用旧 md5
    touched_original = False
    try:
        exact = None
        for root, _, files in os.walk(os.path.join(STATE["account_dir"], "msg")):
            if target_md5 + ".dat" in [f.lower() for f in files]:
                exact = os.path.join(root, target_md5 + ".dat")
                break
        if exact:
            shutil.copy2(src["path"], exact)
            touched_original = True
            new_md5 = target_md5
            method = "overwrite"
    except OSError as exc:
        log(f"原地覆盖失败（改走新文件方案）: {exc}")

    new_len = src.get("plain_size") or src.get("file_size") or 0
    new_xml = re.sub(r'md5="[0-9a-fA-F]{32}"', f'md5="{new_md5}"', xml, count=1)
    new_xml = re.sub(r'length="\d+"', f'length="{new_len}"', new_xml, count=1)
    with LOCK:
        STATE["pending"][(chat["table"], local_id)] = {
            "op": "update", "content": new_xml, "ts": msg["ts"],
            "kind": "image", "adjust_sort": False,
        }
        msg["pending"] = True
    log(f"换图 {username} #{local_id}: {target_md5[:8]} -> {new_md5[:8]} ({method})")
    return {"ok": True, "pending": len(STATE["pending"]), "message": msg,
            "method": method, "new_md5": new_md5,
            "target": os.path.basename(new_path), "src": src["rel"]}


def do_load(account: str) -> dict:
    keys = load_keys()
    key = keys.get(account)
    if not key:
        return {"ok": False, "error": f"没有 {account} 的密钥，请在配置里补上"}
    acc_dir = os.path.join(DATA_DIR, account)
    db_dir = os.path.join(acc_dir, "db_storage")
    if not os.path.isdir(db_dir):
        return {"ok": False, "error": "账号目录不存在"}
    os.makedirs(WORK, exist_ok=True)
    info = {}
    for rel in ("message/message_0.db", "session/session.db", "contact/contact.db"):
        src = os.path.join(db_dir, *rel.split("/"))
        if not os.path.exists(src):
            continue
        out = os.path.join(WORK, rel.replace("/", "_"))
        info[rel] = decrypt(src, key, out)

    msg = sqlite3.connect(os.path.join(WORK, "message_message_0.db"))
    tables = {r[0] for r in msg.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")}
    id2name = dict(msg.execute("select rowid, user_name from Name2Id").fetchall())
    msg.close()

    ses = sqlite3.connect(os.path.join(WORK, "session_session.db"))
    rows = ses.execute("select username, last_timestamp, last_msg_locald_id from SessionTable "
                       "order by sort_timestamp desc").fetchall()
    ses.close()

    names = read_contacts()
    me = self_wxid_of(account)
    msgdb = sqlite3.connect(os.path.join(WORK, "message_message_0.db"))
    mined = {}
    for username, *_ in rows:
        if names.get(username):
            continue
        table = "Msg_" + hashlib.md5(username.encode()).hexdigest()
        if table not in tables:
            continue
        try:
            for (content,) in msgdb.execute(
                    f'select message_content from "{table}" where local_type=10000 limit 12'):
                text = ed.decompress_message(content, None)
                m = re.search(r"你已添加了(.+?)[，,]", text)
                if m:
                    mined[username] = m.group(1).strip()
                    break
        except sqlite3.Error:
            pass
    msgdb.close()

    chats = []
    aliases = load_aliases()
    for username, last_ts, last_id in rows:
        table = "Msg_" + hashlib.md5(username.encode()).hexdigest()
        count = 0
        if table in tables:
            con = sqlite3.connect(os.path.join(WORK, "message_message_0.db"))
            try:
                count = con.execute(f'select count(*) from "{table}"').fetchone()[0]
            except sqlite3.Error:
                count = 0
            con.close()
        chats.append({"username": username, "table": table,
                      "title": aliases.get(username) or names.get(username) or mined.get(username) or username,
                      "count": count, "last_ts": last_ts or 0, "last_id": last_id or 0,
                      "is_group": username.endswith("@chatroom")})

    with LOCK:
        STATE.update({"account": account, "account_dir": acc_dir, "self_wxid": me, "key": key,
                      "chats": chats, "tables": tables, "messages": {}, "pending": {},
                      "loaded_at": datetime.now().isoformat(timespec="seconds")})
    restored = load_pending(account)
    if restored:
        log(f"恢复未写入的暂存 {restored} 条")
    log(f"加载 {account}: {len(chats)} 会话 / WAL {sum(i.get('wal_frames', 0) for i in info.values())} 帧")
    return {"ok": True, "chats": len(chats), "account": account,
            "wal": sum(i.get("wal_frames", 0) for i in info.values())}


def chat_messages(username: str) -> list:
    if username in STATE["messages"]:
        return STATE["messages"][username]
    chat = next((c for c in STATE["chats"] if c["username"] == username), None)
    if not chat or chat["table"] not in STATE["tables"]:
        return []
    con = sqlite3.connect(os.path.join(WORK, "message_message_0.db"))
    con.row_factory = sqlite3.Row
    try:
        id2name = dict(con.execute("select rowid, user_name from Name2Id").fetchall())
        rows = con.execute(
            f'select local_id, local_type, sort_seq, real_sender_id, create_time, message_content, compress_content '
            f'from "{chat["table"]}" order by sort_seq asc, create_time asc').fetchall()
    finally:
        con.close()
    names = read_contacts()
    me = STATE["self_wxid"]
    out = []
    for r in rows:
        sender = id2name.get(r["real_sender_id"], "")
        is_me = sender == me
        item = {
            "id": r["local_id"], "type": r["local_type"], "ts": r["create_time"],
            "kind": ed.type_label(r["local_type"]),
            "sender": "我" if is_me else (names.get(sender) or (chat["title"] if not chat["title"].startswith("wxid_") else ("群成员" if chat["is_group"] else "对方"))),
            "isMe": is_me, "avatar": "/api/avatar?u=" + quote(sender),
            "text": ed.render(r["local_type"], r["message_content"], r["compress_content"]),
        }
        base = r["local_type"] & BASE_MASK
        item["raw"] = ed.decompress_message(r["message_content"], r["compress_content"])
        if base == 50:
            xml = item["raw"]
            label, _ = ed.voip_parts(xml)
            item["call"] = label
            dur = label.replace("通话时长", "").strip()
            item["duration"] = dur if re.fullmatch(r"\d{1,3}:\d{2}", dur) else ""
            item["raw"] = xml
        out.append(item)
    STATE["messages"][username] = out
    return out


def varint(n: int) -> bytes:
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def packed_info(sender_id: int, receiver_id: int) -> bytes:
    """微信用这个决定消息算谁发的：field1=发送者, field2=接收者。"""
    return b"\x08" + varint(sender_id) + b"\x10" + varint(receiver_id) + b"\x58\x00"


VOIP_TMPL = ('<voipmsg type="VoIPBubbleMsg"><VoIPBubbleMsg><msg><![CDATA[通话时长 {label}]]></msg>'
             '<room_type>1</room_type><red_dot>false</red_dot><roomid>{roomid}</roomid><roomkey>0</roomkey>'
             '<inviteid>{inviteid}</inviteid><msg_type>100</msg_type><timestamp>{ts_ms}</timestamp>'
             '<identity><![CDATA[{identity}]]></identity><duration>0</duration><inviteid64>{ts_ms}</inviteid64>'
             '<business>1</business><caller_memberid>0</caller_memberid><callee_memberid>1</callee_memberid>'
             '<force_update>0</force_update></VoIPBubbleMsg></voipmsg>')


TRANSFER_XML = (
    '<?xml version="1.0"?><msg><appmsg appid="" sdkver="0"><title>转账</title>'
    '<des>{memo}</des><type>2000</type><appattach><cdnthumbaeskey/><aeskey></aeskey></appattach>'
    '<wcpayinfo><paysubtype>1</paysubtype><feedesc>¥{amount}</feedesc><paymemodesc>转账</paymemodesc>'
    '<paymemo>{memo}</paymemo><payee_username>{payee}</payee_username><payer_username>{payer}</payer_username>'
    '<payertruename>{payer_name}</payertruename><payeetruename>{payee_name}</payeetruename>'
    '<transferid>{tid}</transferid><invalidtime>{invalid}</invalidtime>'
    '<begintransfertime>{begin}</begintransfertime><effectivedate>{begin}</effectivedate>'
    '<dynamicinvalidate>1</dynamicinvalidate></wcpayinfo></appmsg></msg>')

REDPACKET_XML = (
    '<?xml version="1.0"?><msg><appmsg appid="" sdkver="0"><title>{title}</title><des>{wish}</des>'
    '<type>2001</type><appattach><cdnthumbaeskey/><aeskey></aeskey></appattach>'
    '<wcpayinfo><sendid>{sendid}</sendid><sendname>{sender}</sendname><receivename>{receiver}</receivename>'
    '<total_fee>{cents}</total_fee><desc>{wish}</desc><inner_type>0</inner_type>'
    '<paymsgid>{paymsgid}</paymsgid><receivertitle>{title}</receivertitle><sendertitle>{title}</sendertitle>'
    '<mchnoticedata>{{"message_key":"{tid}"}}</mchnoticedata><nativeurl></nativeurl></wcpayinfo>'
    '</appmsg></msg>')


def ensure_name2id(con, *wxids) -> dict:
    ids = {r[1]: r[0] for r in con.execute("select rowid, user_name from Name2Id")}
    changed = False
    for w in wxids:
        if w and w not in ids:
            con.execute("insert into Name2Id(user_name, is_session) values (?,?)", (w, 0))
            changed = True
    if changed:
        con.commit()
        ids = {r[1]: r[0] for r in con.execute("select rowid, user_name from Name2Id")}
    return ids


_AVATAR_DB = {"path": None, "mtime": 0}


def avatar_db_path(account: str) -> str:
    """把 head_image.db 解密到 work 目录并缓存（源库变了自动重建）。"""
    src = os.path.join(DATA_DIR, account, "db_storage", "head_image", "head_image.db")
    out = os.path.join(WORK, f"head_image_{account}.db")
    if not os.path.exists(src):
        return ""
    src_mtime = os.path.getmtime(src)
    if (not os.path.exists(out)) or os.path.getmtime(out) < src_mtime:
        try:
            keys = load_keys()
            wxdb.decrypt_db(src, keys[account], out)
        except Exception as exc:  # noqa: BLE001
            log(f"头像库解密失败: {exc}")
            return ""
    return out


def _contact_row(username: str):
    """从已解密的 contact 库里取该用户的行。"""
    path = os.path.join(WORK, "contact_contact.db")
    if not os.path.exists(path):
        return None
    try:
        con = sqlite3.connect(path)
        con.row_factory = sqlite3.Row
        row = con.execute("select * from contact where username=?", (username,)).fetchone()
        con.close()
        return row
    except sqlite3.Error:
        return None


def _download_avatar(url: str) -> bytes:
    """从微信头像 CDN 拉一张图，成功就缓存到 work/avatars。"""
    if not url or not url.startswith("http"):
        return b""
    cache_dir = os.path.join(WORK, "avatars")
    os.makedirs(cache_dir, exist_ok=True)
    cache = os.path.join(cache_dir, hashlib.md5(url.encode()).hexdigest() + ".jpg")
    if os.path.exists(cache) and os.path.getsize(cache) > 512:
        with open(cache, "rb") as fh:
            return fh.read()
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        data = urllib.request.urlopen(req, timeout=8).read()
        if len(data) > 512 and data[:2] == b"\xff\xd8":
            with open(cache, "wb") as fh:
                fh.write(data)
            return data
    except Exception:  # noqa: BLE001
        pass
    return b""


def get_avatar(account: str, username: str):
    """返回该用户的头像字节（JPEG/PNG），没有则 None。"""
    p = avatar_db_path(account)
    if not p or not username:
        return None
    try:
        con = sqlite3.connect(p)
        row = con.execute("select image_buffer from head_image where username=? limit 1",
                          (username,)).fetchone()
        if row and row[0]:
            con.close()
            return bytes(row[0])
        # 兜底 1：按 contact.head_img_md5 匹配
        info = _contact_row(username)
        md5 = (info["head_img_md5"] if info and "head_img_md5" in info.keys() else "") or ""
        if md5:
            row2 = con.execute("select image_buffer from head_image where md5=? limit 1",
                               (md5,)).fetchone()
            if row2 and row2[0]:
                con.close()
                return bytes(row2[0])
        con.close()
    except sqlite3.Error:
        pass
    # 兜底 2：从 CDN 下载并缓存
    info = _contact_row(username)
    if info:
        for col in ("big_head_url", "small_head_url"):
            try:
                url = info[col] or ""
            except Exception:  # noqa: BLE001
                url = ""
            data = _download_avatar(url)
            if data:
                return data
    return None



EMOJI_XML = ('<msg><emoji fromusername="{f}" tousername="{t}" type="1" md5="{md5}" len="{size}" '
             'productid="" androidmd5="{md5}" androidlen="{size}" /></msg>')


def list_emojis(account: str) -> list:
    """表情面板数据源：优先读表情包库索引（只含实际用过的），否则回退扫盘。"""
    idx = os.path.join(HERE, "library", f"stickers_{account}.json")
    out = []
    if os.path.exists(idx):
        try:
            with open(idx, encoding="utf-8") as fh:
                data = json.load(fh)
            for e in data.get("entries", []):
                md5 = (e.get("md5") or "").lower()
                if len(md5) == 32:
                    out.append({"md5": md5, "size": e.get("size") or 0,
                                "file": e.get("file") or ""})
            if out:
                return out
        except Exception:  # noqa: BLE001
            out = []
    # 回退：直接扫本机 emoticon 目录
    base = os.path.join(DATA_DIR, account, "business", "emoticon")
    seen = set()
    for sub in ("Persist", "Thumb"):
        d = os.path.join(base, sub)
        if not os.path.isdir(d):
            continue
        for root, _, files in os.walk(d):
            for f in files:
                md5 = f[:-6] if (sub == "Thumb" and f.endswith(".thumb")) else f
                md5 = md5.lower()
                if len(md5) == 32 and all(c in "0123456789abcdef" for c in md5) and md5 not in seen:
                    seen.add(md5)
                    out.append({"md5": md5, "size": os.path.getsize(os.path.join(root, f)),
                                "file": ""})
    return out


def pending_path(account: str) -> str:
    return os.path.join(HERE, f"pending_{account}.json")


def save_pending() -> None:
    """把内存里的暂存写到磁盘，重启后能接上。"""
    acc = STATE.get("account")
    if not acc:
        return
    path = pending_path(acc)
    try:
        def conv(v):
            if isinstance(v, (bytes, bytearray)):
                return {"__b64__": base64.b64encode(bytes(v)).decode()}
            if isinstance(v, tuple):
                return [conv(x) for x in v]
            if isinstance(v, list):
                return [conv(x) for x in v]
            if isinstance(v, dict):
                return {k: conv(x) for k, x in v.items()}
            return v

        data = []
        for (table, local_id), e in STATE["pending"].items():
            item = conv(dict(e))
            data.append({"table": table, "local_id": local_id, **item})
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        log(f"暂存落盘失败: {exc}")


def load_pending(account: str) -> int:
    path = pending_path(account)
    if not os.path.exists(path):
        return 0
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001
        return 0
    def unconv(v):
        if isinstance(v, dict) and "__b64__" in v:
            return base64.b64decode(v["__b64__"])
        if isinstance(v, list):
            return [unconv(x) for x in v]
        if isinstance(v, dict):
            return {k: unconv(x) for k, x in v.items()}
        return v

    restored = 0
    for item in data:
        table, local_id = item.pop("table"), item.pop("local_id")
        item = unconv(item)
        if "row" in item and item["row"] is not None:
            item["row"] = tuple(item["row"])
        STATE["pending"][(table, local_id)] = item
        restored += 1
    return restored


def clear_pending_file(account: str) -> None:
    try:
        p = pending_path(account)
        if os.path.exists(p):
            os.remove(p)
    except OSError:
        pass



def do_detect() -> dict:
    """扫描 data_dir 下所有微信账号目录，返回可用列表。"""
    out = []
    keys = load_keys()
    try:
        names = sorted(os.listdir(DATA_DIR))
    except OSError as exc:
        return {"ok": False, "error": f"读不到 {DATA_DIR}：{exc}"}
    for name in names:
        p = os.path.join(DATA_DIR, name)
        if not os.path.isdir(p):
            continue
        db = os.path.join(p, "db_storage", "message", "message_0.db")
        if not os.path.exists(db):
            continue
        out.append({
            "account": name,
            "db_mb": round(os.path.getsize(db) / 1048576, 2),
            "hasKey": bool(keys.get(name)),
            "key": keys.get(name, ""),
            "path": p,
        })
    out.sort(key=lambda x: -x["db_mb"])
    return {"ok": True, "data_dir": DATA_DIR, "accounts": out}


def do_test_key(account: str, key: str) -> dict:
    """用 page-1 HMAC 实测这把密钥对不对。"""
    if not account or not key:
        return {"ok": False, "error": "账号和密钥都要填"}
    if not re.fullmatch(r"[0-9a-fA-F]{64}", key.strip()):
        return {"ok": False, "error": "密钥应为 64 位十六进制"}
    db = os.path.join(DATA_DIR, account, "db_storage", "message", "message_0.db")
    if not os.path.exists(db):
        return {"ok": False, "error": "找不到数据库文件"}
    try:
        wxdb.open_key(db, key.strip().lower())      # 内部做 PBKDF2 + page-1 HMAC 校验
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"密钥不正确（{exc}）"}
    # 存进配置
    try:
        with open(CONFIG, encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
    except Exception:  # noqa: BLE001
        cfg = {}
    cfg.setdefault("keys", {})[account] = key.strip().lower()
    with open(CONFIG, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=1)
    return {"ok": True, "account": account}


def do_derive_imgkey(account: str) -> dict:
    """后台跑 find_image_key.py 派生图片密钥。"""
    import subprocess
    py = sys.executable
    script = os.path.join(HERE, "find_image_key.py")
    acc_dir = os.path.join(DATA_DIR, account)
    if not os.path.isdir(acc_dir):
        return {"ok": False, "error": "账号目录不存在"}
    try:
        proc = subprocess.run([py, script, acc_dir], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"派生失败：{exc}"}
    path = os.path.join(HERE, "library", "image_keys.json")
    data = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh).get(account) or {}
        except Exception:  # noqa: BLE001
            data = {}
    if not data.get("aes"):
        tail = (proc.stdout or "")[-300:]
        return {"ok": False, "error": "没派生出密钥（可能目录名没有 _4位hex 后缀）",
                "log": tail}
    return {"ok": True, "aes": data["aes"], "xor": data.get("xor"), "uin": data.get("uin")}


def do_extract_dbkey(account: str) -> dict:
    """从微信进程内存自动提取该账号的数据库密钥。"""
    import dbkey_extract
    db = os.path.join(DATA_DIR, account, "db_storage", "message", "message_0.db")
    if not os.path.exists(db):
        return {"ok": False, "error": "找不到该账号的数据库文件"}
    if not wxdb.wechat_running():
        return {"ok": False, "error": "请先打开微信并登录该账号，再点自动提取"}
    try:
        key = dbkey_extract.extract(db)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"提取失败：{exc}"}
    if not key:
        return {"ok": False,
                "error": "没抓到密钥。常见原因：当前登录的不是这个账号 / 微信版本结构变了"}
    try:
        with open(CONFIG, encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
    except Exception:  # noqa: BLE001
        cfg = {}
    cfg.setdefault("keys", {})[account] = key
    with open(CONFIG, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=1)
    return {"ok": True, "key": key[:8] + "…" + key[-4:]}


def do_insert(payload: dict) -> dict:
    """插入一条新消息（文本或通话），返回新消息 + 刷新后的列表。"""
    username = payload.get("chat") or ""
    chat = next((c for c in STATE["chats"] if c["username"] == username), None)
    if not chat:
        return {"ok": False, "error": "会话不存在"}
    table = chat["table"]
    side = payload.get("side") or "me"
    mtype = payload.get("kind") or "text"
    content = (payload.get("content") or "").strip()
    duration = (payload.get("duration") or "").strip()
    try:
        ts = int(datetime.strptime(payload.get("time") or "", "%Y-%m-%d %H:%M:%S").timestamp())
    except ValueError:
        return {"ok": False, "error": "时间格式应为 YYYY-MM-DD HH:MM:SS"}

    if mtype == "text" and not content:
        return {"ok": False, "error": "内容不能为空"}
    if mtype == "call":
        try:
            sec = ed.parse_duration(duration)
        except ValueError:
            return {"ok": False, "error": "通话时长填 MM:SS 或秒数"}
        label = ed.fmt_duration(sec) if sec > 0 else "未接通"
    amount = (payload.get("amount") or "").strip()
    yuan = 0.0
    if mtype in ("transfer", "redpacket"):
        try:
            yuan = round(float(amount), 2)
            if yuan <= 0:
                raise ValueError
        except ValueError:
            return {"ok": False, "error": "金额填数字，例如 200 或 88.88"}

    con = sqlite3.connect(os.path.join(WORK, "message_message_0.db"))
    try:
        if table not in STATE["tables"]:
            con.execute(f'CREATE TABLE {table}(local_id INTEGER PRIMARY KEY AUTOINCREMENT, server_id INTEGER, '
                        f'local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, '
                        f'status INTEGER, upload_status INTEGER, download_status INTEGER, server_seq INTEGER, '
                        f'origin_source INTEGER, source TEXT, message_content TEXT, compress_content TEXT, '
                        f'packed_info_data BLOB, WCDB_CT_message_content INTEGER DEFAULT NULL, '
                        f'WCDB_CT_source INTEGER DEFAULT NULL)')
            for suffix, cols in (("SENDERID", "real_sender_id"), ("SERVERID", "server_id"),
                                 ("SORTSEQ", "sort_seq"), ("TYPE_SEQ", "local_type, sort_seq")):
                con.execute(f"CREATE INDEX {table}_{suffix} ON {table}({cols})")
            STATE["tables"].add(table)
            con.commit()
        ids = ensure_name2id(con, STATE["self_wxid"], username)
        me_id, peer_id = ids.get(STATE["self_wxid"]), ids.get(username)
        if not me_id or not peer_id:
            return {"ok": False, "error": "Name2Id 缺映射"}
        next_id = (con.execute(f'select coalesce(max(local_id),0) from "{table}"').fetchone()[0] or 0) + 1
        is_me = side == "me"
        sender, receiver = (me_id, peer_id) if is_me else (peer_id, me_id)
        local_type = 50 if mtype == "call" else 1
        memo = (payload.get("memo") or "").strip()
        if mtype == "call":
            body = VOIP_TMPL.format(label=label, roomid=random.randrange(10**17, 10**18),
                                    inviteid=random.randrange(10**9, 4 * 10**9),
                                    identity=random.randrange(10**17, 10**18), ts_ms=ts * 1000)
        elif mtype == "emoji":
            local_type = 47
            md5 = (payload.get("md5") or "").lower()
            size = payload.get("size") or 100000
            if not re.fullmatch(r"[0-9a-f]{32}", md5):
                return {"ok": False, "error": "表情 md5 不合法"}
            body = EMOJI_XML.format(f=STATE["self_wxid"], t=username, md5=md5, size=size)
        elif mtype == "image":
            local_type = 3
            md5 = (payload.get("md5") or "").lower()
            entry = next((e for e in get_library() if e.get("md5") == md5), None)
            if not entry:
                return {"ok": False, "error": "素材库里没有这张图"}
            aes, _xor = load_image_key(STATE["account"])
            src = os.path.join(lib.LIB, entry["rel"])
            if not os.path.exists(src):
                jpg = os.path.join(lib.LIB, md5 + "_image.jpg")
                if os.path.exists(jpg):
                    with open(jpg, "rb") as fh:
                        raw = fh.read()
                    blob = lib.encrypt_dat(raw, aes, int(_xor) if _xor is not None else 86)
                    os.makedirs(os.path.dirname(src), exist_ok=True)
                    with open(src, "wb") as fh:
                        fh.write(blob)
                else:
                    return {"ok": False, "error": "找不到这张图的 .dat，也没有明文可加密"}
            chat_md5 = hashlib.md5(username.encode()).hexdigest()
            month = datetime.fromtimestamp(ts).strftime("%Y-%m")
            dst_dir = os.path.join(DATA_DIR, STATE["account"], "msg", "attach", chat_md5, month, "Img")
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, md5 + ".dat")
            if not os.path.exists(dst):
                shutil.copy2(src, dst)
            body = (f'<?xml version="1.0"?><msg><img hdlength="0" length="{entry["plain_size"]}" '
                    f'aeskey="{aes}" encryver="1" md5="{md5}" originsourcemd5="{md5}" '
                    f'filekey="{username}_7_{ts}" uploadcontinuecount="0" imgsourceurl="" '
                    f'hevc_mid_size="{entry["plain_size"]}" cdnbigimgurl="" cdnmidimgurl="" '
                    f'cdnthumburl="" cdnthumblength="0" cdnthumbwidth="0" cdnthumbheight="0" '
                    f'cdnthumbaeskey="{aes}" cdnthumbimgkey="" cdnthumbimgkeyv2="" cdnmidimgkey="" '
                    f'cdnbigimgkey=""><platform_signature></platform_signature>'
                    f'<imgdataitems></imgdataitems><imgdatasize>0</imgdatasize>'
                    f'<cdnbigimgurl2></cdnbigimgurl2><cdnmidimgurl2></cdnmidimgurl2></msg>')
        elif mtype == "transfer":
            local_type = (2000 << 32) | 49
            payer, payee = (STATE["self_wxid"], username) if is_me else (username, STATE["self_wxid"])
            payer_name = chat["title"] if not is_me else "我"
            body = TRANSFER_XML.format(memo=memo or "转账", amount=f"{yuan:.2f}",
                                       payee=payee, payer=payer,
                                       payer_name=payer_name, payee_name=chat["title"],
                                       tid=f"1000050001{random.randrange(10**10, 10**11)}",
                                       invalid=f"{int((ts + 86400) * 1000)}", begin=ts * 1000)
        elif mtype == "redpacket":
            local_type = (2001 << 32) | 49
            cents = int(round(yuan * 100))
            wish = memo or "恭喜发财，大吉大利"
            body = REDPACKET_XML.format(title=wish if len(wish) <= 12 else "恭喜发财，大吉大利",
                                        wish=wish, cents=cents,
                                        sendid=STATE["self_wxid"] if is_me else username,
                                        sender="我" if is_me else chat["title"],
                                        receiver=chat["title"] if is_me else "我",
                                        paymsgid=f"1000050001{random.randrange(10**12, 10**13)}",
                                        tid=f"1000050001{random.randrange(10**10, 10**11)}")
        else:
            body = content
        row = (next_id, random.randrange(4 * 10**18, 9 * 10**18), local_type, ts * 1000 + next_id,
               sender, ts, 2 if is_me else 3, 0, 0, 0, 1 if is_me else 2,
               "<msgsource><alnode><fr>1</fr></alnode></msgsource>", body, "",
               packed_info(sender, receiver), 0, 0)
        con.execute(f'insert into "{table}"(local_id, server_id, local_type, sort_seq, real_sender_id, '
                    f'create_time, status, upload_status, download_status, server_seq, origin_source, source, '
                    f'message_content, compress_content, packed_info_data, WCDB_CT_message_content, '
                    f'WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', row)
        con.commit()
    finally:
        con.close()

    with LOCK:
        STATE["pending"][(table, next_id)] = {
            "op": "insert", "content": body, "ts": ts, "adjust_sort": True,
            "kind": "call" if mtype == "call" else ("transfer" if mtype == "transfer"
                                                    else "redpacket" if mtype == "redpacket" else "text"), "row": row,
        }
        STATE["messages"].pop(username, None)
    log(f"插入消息 {username} #{next_id} {mtype} {side} {ts}")
    return {"ok": True, "pending": len(STATE["pending"]),
            "messages": chat_messages(username)}


def do_delete(username: str, local_id: int) -> dict:
    """标记删除一条消息（真正落库在写入时，可恢复：放弃暂存即可）。"""
    chat = next((c for c in STATE["chats"] if c["username"] == username), None)
    if not chat:
        return {"ok": False, "error": "会话不存在"}
    msgs = chat_messages(username)
    msg = next((m for m in msgs if m["id"] == local_id), None)
    if not msg:
        return {"ok": False, "error": "消息不存在"}
    with LOCK:
        STATE["pending"][(chat["table"], local_id)] = {"op": "delete", "ts": msg["ts"], "content": ""}
        msg["pending"] = "delete"
    log(f"标记删除 {username} #{local_id} {msg.get('kind')}")
    return {"ok": True, "pending": len(STATE["pending"]), "message": msg}


def do_undo(username: str, local_id: int) -> dict:
    """撤销某条消息的「删除」标记。"""
    chat = next((c for c in STATE["chats"] if c["username"] == username), None)
    if not chat:
        return {"ok": False, "error": "会话不存在"}
    key = (chat["table"], local_id)
    with LOCK:
        if STATE["pending"].get(key, {}).get("op") != "delete":
            return {"ok": False, "error": "这条没有删除标记"}
        STATE["pending"].pop(key, None)
        for m in STATE["messages"].get(username, []):
            if m["id"] == local_id:
                m.pop("pending", None)
                return {"ok": True, "pending": len(STATE["pending"]), "message": m}
    return {"ok": True, "pending": len(STATE["pending"])}


def apply_edit(username: str, local_id: int, payload: dict) -> dict:
    chat = next((c for c in STATE["chats"] if c["username"] == username), None)
    if not chat:
        return {"ok": False, "error": "会话不存在"}
    msgs = chat_messages(username)
    msg = next((m for m in msgs if m["id"] == local_id), None)
    if not msg:
        return {"ok": False, "error": "消息不存在"}
    table = chat["table"]
    key = (table, local_id)

    # 时间
    ts = msg["ts"]
    if payload.get("time"):
        try:
            ts = int(datetime.strptime(payload["time"], "%Y-%m-%d %H:%M:%S").timestamp())
        except ValueError:
            return {"ok": False, "error": "时间格式应为 YYYY-MM-DD HH:MM:SS"}

    base = msg["type"] & BASE_MASK
    prev = STATE["pending"].get(key, {})
    entry = {"ts": ts, "adjust_sort": True}

    if base == 50:
        xml = ed.decompress_message(msg.get("raw") or "", None)
        orig_label, _ = ed.voip_parts(xml)
        label = orig_label
        dur_in = (payload.get("duration") or "").strip()
        prev_dur = prev.get("dur_label", msg.get("duration") or "")
        if dur_in and dur_in != prev_dur and dur_in != (msg.get("duration") or ""):
            try:
                sec = ed.parse_duration(dur_in)
            except ValueError:
                return {"ok": False, "error": "时长填 MM:SS 或秒数；0 表示未接通"}
            label = f"通话时长 {ed.fmt_duration(sec)}" if sec > 0 else "未接通"
        entry.update({"kind": "call", "dur_label": label.replace("通话时长", "").strip(),
                      "content": ed.rebuild_voip(xml, label, ts * 1000)})
        msg["call"] = label
        msg["text"] = f"[语音通话] {label}"
    else:
        content = payload.get("content")
        if content is None:
            content = msg.get("raw") or msg["text"]
        entry["content"] = content
        msg["text"] = content
        msg["raw"] = content
    msg["ts"] = ts

    with LOCK:
        STATE["pending"][key] = entry
    return {"ok": True, "pending": len(STATE["pending"]), "message": msg}


def kill_helper_broker() -> None:
    """写库前清掉占用 -wal 的进程：wechatdb_broker 及其父进程（被父进程重启，得一起收）。"""
    import subprocess
    def run(args):
        try:
            subprocess.run(args, capture_output=True, timeout=8)
        except Exception:
            pass
    # 1) 先杀 broker
    run(["taskkill", "/IM", "wechatdb_broker.exe", "/F"])
    # 2) 再杀会重启它的 WeChatDataAnalysis 主进程
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmd = " ".join(proc.info.get("cmdline") or [])
                if "WeChatDataAnalysis" in cmd and "main.py" in cmd:
                    proc.kill()
            except Exception:
                continue
    except Exception:
        pass
    time.sleep(0.8)


def do_write() -> dict:
    if wxdb.wechat_running():
        return {"ok": False, "error": "检测到微信正在运行，请先完全退出微信再写入"}
    if not STATE["pending"]:
        return {"ok": False, "error": "没有待写入的修改"}
    kill_helper_broker()
    time.sleep(0.6)
    acc_dir, key = STATE["account_dir"], STATE["key"]
    live = os.path.join(acc_dir, "db_storage", "message", "message_0.db")
    ses_live = os.path.join(acc_dir, "db_storage", "session", "session.db")
    tmp_plain = os.path.join(WORK, "_writeback.db")
    tmp_enc = os.path.join(WORK, "_writeback.enc.db")
    info = wxdb.decrypt_db(live, key, tmp_plain)
    salt = bytes.fromhex(info["salt"])
    con = sqlite3.connect(tmp_plain)
    n_upd = n_ins = n_del = 0
    touched = {}
    try:
        for (table, local_id), e in list(STATE["pending"].items()):
            if e.get("op") == "delete":
                con.execute(f'delete from "{table}" where local_id=?', (local_id,))
                n_del += 1
                touched[table] = True
                continue
            if e.get("op") == "insert":
                r = list(e["row"])
                new_id = (con.execute(f'select coalesce(max(local_id),0) from "{table}"').fetchone()[0] or 0) + 1
                r[0] = new_id
                r[3] = e["ts"] * 1000 + new_id     # sort_seq
                r[5] = e["ts"]                      # create_time
                con.execute(f'insert into "{table}"(local_id, server_id, local_type, sort_seq, real_sender_id, '
                            f'create_time, status, upload_status, download_status, server_seq, origin_source, '
                            f'source, message_content, compress_content, packed_info_data, '
                            f'WCDB_CT_message_content, WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            tuple(r))
                n_ins += 1
            else:
                sql = f'update "{table}" set message_content=?, create_time=?'
                vals = [e["content"], e["ts"]]
                if e.get("adjust_sort", True):
                    sql += ", sort_seq=?"
                    vals.append(e["ts"] * 1000)
                if e.get("kind") in ("call", "image"):
                    sql += ", WCDB_CT_message_content=0"
                sql += " where local_id=?"
                vals.append(local_id)
                con.execute(sql, vals)
                n_upd += 1
            touched[table] = True
        con.commit()

        # 同步会话摘要（列表里显示的最后一条）
        summaries = {}
        for table in touched:
            row = con.execute(f'select local_id, create_time, message_content, local_type '
                              f'from "{table}" order by sort_seq desc limit 1').fetchone()
            if row:
                summaries[table] = (row[0], row[1],
                                    ed.render(row[3], row[2], None)[:120])
    finally:
        con.close()

    status = wxdb.compact_plain(tmp_plain)
    if status != "ok":
        return {"ok": False, "error": f"整理后完整性异常: {status.splitlines()[0]}"}
    wxdb.encrypt_db(tmp_plain, key, salt, tmp_enc)

    # session.db 摘要/时间同步（可选，失败不阻断）
    ses_enc = None
    if summaries and os.path.exists(ses_live):
        try:
            ses_plain = os.path.join(WORK, "_session_wb.db")
            si = wxdb.decrypt_db(ses_live, key, ses_plain)
            scon = sqlite3.connect(ses_plain)
            table2user = {c["table"]: c["username"] for c in STATE["chats"] if c["table"] in summaries}
            for table, (lid, ts, text) in summaries.items():
                user = table2user.get(table)
                if not user:
                    continue
                scon.execute("update SessionTable set summary=?, last_timestamp=?, sort_timestamp=?, "
                             "last_msg_locald_id=? where username=?", (text, ts, ts, lid, user))
            scon.commit()
            scon.close()
            wxdb.compact_plain(ses_plain)
            ses_enc = os.path.join(WORK, "_session_wb.enc.db")
            wxdb.encrypt_db(ses_plain, key, bytes.fromhex(si["salt"]), ses_enc)
        except Exception as exc:  # noqa: BLE001
            log(f"会话摘要同步失败（忽略）: {exc}")
            ses_enc = None

    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = os.path.join(BACKUPS, stamp)
    os.makedirs(bak, exist_ok=True)
    targets = [(live, tmp_enc, "message_0.db")]
    if ses_enc:
        targets.append((ses_live, ses_enc, "session.db"))
    for path, _, base in targets:
        folder = os.path.dirname(path)
        for name in os.listdir(folder):
            if name == base or name.startswith(base + "-"):
                shutil.copy2(os.path.join(folder, name), os.path.join(bak, name))
    removed = []
    # 先删旧 WAL/SHM：此时还没动 .db，删不掉就整体中止，避免写一半
    for path, _enc, base in targets:
        for ext in ("-wal", "-shm"):
            p = path + ext
            if os.path.exists(p):
                try:
                    os.remove(p)
                    removed.append(os.path.basename(p))
                except OSError as exc:
                    return {"ok": False,
                            "error": f"{os.path.basename(p)} 被占用（微信或微信数据分析工具的 broker 没退）：{exc}",
                            "backup": bak, "applied": False}
    # 再替换 .db
    for path, enc, _base in targets:
        shutil.copy2(enc, path)
    # 回读校验
    verify = os.path.join(WORK, "_verify.db")
    wxdb.decrypt_db(live, key, verify)
    con = sqlite3.connect(verify)
    integ = con.execute("pragma integrity_check").fetchone()[0]
    counts = {t: con.execute(f'select count(*) from "{t}"').fetchone()[0] for (t, _) in list(STATE["pending"])}
    con.close()
    for f in (tmp_plain, tmp_enc, verify):
        if os.path.exists(f):
            os.remove(f)
    STATE["pending"].clear()
    STATE["messages"].clear()
    clear_pending_file(STATE["account"])
    try:
        do_load(STATE["account"])   # 重新解密工作副本，界面立即显示最新状态
    except Exception as exc:
        log(f"写入后重载失败: {exc}")
    log(f"写入 改{n_upd}/插{n_ins}/删{n_del} 条，备份 {bak}，integrity={integ}")
    return {"ok": integ == "ok", "count": n_upd + n_ins + n_del, "updated": n_upd, "inserted": n_ins,
            "deleted": n_del,
            "backup": bak, "integrity": integ, "removed": removed, "counts": counts,
            "session": bool(ses_enc)}


def do_rollback() -> dict:
    if wxdb.wechat_running():
        return {"ok": False, "error": "请先退出微信"}
    if not os.path.isdir(BACKUPS):
        return {"ok": False, "error": "没有备份"}
    stamps = [d for d in os.listdir(BACKUPS) if os.path.isdir(os.path.join(BACKUPS, d))]
    if not stamps:
        return {"ok": False, "error": "没有备份"}
    stamps.sort(key=lambda d: os.path.getmtime(os.path.join(BACKUPS, d)))   # 按时间，不按名字
    latest = stamps[-1]
    src = os.path.join(BACKUPS, latest)
    acc_dir = STATE["account_dir"]
    folder = os.path.join(acc_dir, "db_storage", "message")
    for name in os.listdir(src):
        shutil.copy2(os.path.join(src, name), os.path.join(folder, name))
    for ext in ("-wal", "-shm"):
        p = os.path.join(folder, "message_0.db" + ext)
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass
    return {"ok": True, "restored": latest}


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "WxEdit/2.0"

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, no_store=False):
        if not os.path.exists(path):
            self.send_error(404)
            return
        ctype = {"html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8",
                 "js": "application/javascript; charset=utf-8", "png": "image/png"}.get(
            path.rsplit(".", 1)[-1], "application/octet-stream")
        with open(path, "rb") as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if no_store:
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
        else:
            self.send_header("Cache-Control", "max-age=60")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            return self._file(os.path.join(WEB, "index.html"), no_store=True)
        if u.path.startswith("/static/"):
            return self._file(os.path.join(WEB, u.path[len("/static/"):]))
        if u.path == "/api/state":
            return self._json({
                "account": STATE["account"], "self": STATE["self_wxid"],
                "chats": STATE["chats"], "pending": len(STATE["pending"]),
                "accounts": list(load_keys().keys()),
                "loadedAt": STATE["loaded_at"],
            })
        if u.path == "/api/messages":
            name = (q.get("chat") or [""])[0]
            return self._json({"messages": chat_messages(name)})
        if u.path == "/api/library":
            rebuild = (q.get("rebuild") or [""])[0] == "1"
            entries = get_library(rebuild)
            kind = (q.get("kind") or [""])[0]
            kw = (q.get("q") or [""])[0].lower()
            items = []
            for e in entries:
                if kind and e["kind"] != kind:
                    continue
                if kw and kw not in (e["rel"] + e["md5"] + e["date"]).lower():
                    continue
                items.append({k: e.get(k) for k in ("md5", "kind", "variant", "rel", "file_size",
                                                    "plain_size", "date", "has_thumb")}
                             | {"thumb": f"/api/library/thumb?md5={e['md5']}&kind={e['kind']}"})
            return self._json({"entries": items, "total": len(entries),
                               "key": (lambda kv: (kv[0][:4] + "…" + kv[0][-2:]) if kv[0] else "")(load_image_key(STATE["account"] or "")),
                               "hasKey": bool(load_image_key(STATE["account"] or "")[0])})
        if u.path == "/api/library/thumb":
            md5 = (q.get("md5") or [""])[0]
            kind = (q.get("kind") or [""])[0]
            p = os.path.join(HERE, "library", f"{md5}_{kind}.jpg")
            if os.path.exists(p):
                return self._file(p)
            self.send_error(404)
            return
        if u.path == "/api/detect":
            return self._json(do_detect())
        if u.path == "/api/emoji":
            return self._json({"emojis": list_emojis(STATE["account"] or "")})
        if u.path == "/api/avatar":
            name = (q.get("u") or [""])[0]
            data = get_avatar(STATE["account"] or "", name)
            if not data:
                self.send_error(404)
                return
            ctype = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=3600")
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/api/pending":
            return self._json({"pending": [
                {"table": t, "local_id": lid, "op": e.get("op", "update"),
                 "time": datetime.fromtimestamp(e["ts"]).strftime("%Y-%m-%d %H:%M:%S"),
                 "kind": e.get("kind", "text")}
                for (t, lid), e in STATE["pending"].items()]})
        return self.send_error(404)

    def do_POST(self):  # noqa: N802
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:  # noqa: BLE001
            payload = {}
        try:
            if u.path == "/api/load":
                return self._json(do_load(payload.get("account") or ""))
            if u.path == "/api/edit":
                r = apply_edit(payload.get("chat"), int(payload.get("id")), payload.get("changes") or {})
                if r.get("ok"):
                    save_pending()
                return self._json(r)
            if u.path == "/api/insert":
                r = do_insert(payload)
                if r.get("ok"):
                    save_pending()
                return self._json(r)
            if u.path == "/api/delete":
                r = do_delete(payload.get("chat"), int(payload.get("id")))
                if r.get("ok"):
                    save_pending()
                return self._json(r)
            if u.path == "/api/undo":
                r = do_undo(payload.get("chat"), int(payload.get("id")))
                if r.get("ok"):
                    save_pending()
                return self._json(r)
            if u.path == "/api/apply-image":
                try:
                    r = do_apply_image(payload.get("chat"), int(payload.get("id")),
                                       (payload.get("src_md5") or "").lower())
                    if r.get("ok"):
                        save_pending()
                    return self._json(r)
                except Exception as exc:  # noqa: BLE001
                    import traceback
                    log(traceback.format_exc())
                    return self._json({"ok": False, "error": f"换图失败：{exc}"})
            if u.path == "/api/library/rebuild":
                return self._json({"ok": True, "total": len(get_library(rebuild=True))})
            if u.path == "/api/library/upload":
                acc = STATE["account"]
                aes, xor = load_image_key(acc)
                if not aes:
                    return self._json({"ok": False, "error": "还没有该账号的图片密钥，无法加密新图"})
                import base64
                b64 = payload.get("data") or ""
                name = payload.get("name") or "upload.jpg"
                if "," in b64[:80]:
                    b64 = b64.split(",", 1)[1]
                try:
                    raw = base64.b64decode(b64)
                except Exception:  # noqa: BLE001
                    return self._json({"ok": False, "error": "base64 解析失败"})
                tmp = os.path.join(WORK, "_upload_tmp")
                with open(tmp, "wb") as fh:
                    fh.write(raw)
                try:
                    entry = lib.import_image(tmp, acc, aes, xor)
                except Exception as exc:  # noqa: BLE001
                    return self._json({"ok": False, "error": str(exc)})
                finally:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                log(f"上传图片入库 {name} -> {entry['md5'][:8]} ({entry['plain_size']}B)")
                return self._json({"ok": True, "entry": entry, "total": len(get_library())})
            if u.path == "/api/image-key":
                acc = STATE["account"]
                aes = (payload.get("aes") or "").strip()
                if aes and len(aes) != 16:
                    return self._json({"ok": False,
                                       "error": "密钥应为 16 个字符（例：f38219834c241606）"})
                if not aes:
                    save_image_key(acc, "")
                    return self._json({"ok": True, "saved": False, "cleared": True})
                # 先验证再保存：拿一个 .dat 试解
                entries = get_library()
                sample = next((e for e in entries if e.get("path") and e["kind"] == "image"), None)
                if sample:
                    try:
                        lib.decrypt_dat(sample["path"], aes, None)
                    except Exception as exc:  # noqa: BLE001
                        return self._json({"ok": False, "error": f"这个密钥解不开图片：{exc}"})
                save_image_key(acc, aes)
                r = lib.decrypt_previews(acc, aes, None)
                return self._json({"ok": True, "saved": True, **r})
            if u.path == "/api/extract-dbkey":
                return self._json(do_extract_dbkey(payload.get("account") or ""))
            if u.path == "/api/test-key":
                return self._json(do_test_key(payload.get("account") or "", payload.get("key") or ""))
            if u.path == "/api/derive-imgkey":
                return self._json(do_derive_imgkey(payload.get("account") or ""))
            if u.path == "/api/write":
                return self._json(do_write())
            if u.path == "/api/rollback":
                return self._json({"ok": False,
                                   "error": "回滚功能已停用。备份仍保留在 backups\\ 下，需要恢复请手动操作"})
            if u.path == "/api/discard":
                with LOCK:
                    STATE["pending"].clear()
                    STATE["messages"].clear()
                    clear_pending_file(STATE["account"])
                acc = STATE["account"]
                if acc:                       # 重新从线上库解密，丢弃工作副本里的插入
                    do_load(acc)
                return self._json({"ok": True})
            if u.path == "/api/alias":
                username = payload.get("username") or ""
                name = (payload.get("name") or "").strip()
                save_alias(username, name)
                for c in STATE["chats"]:
                    if c["username"] == username:
                        c["title"] = name or username
                return self._json({"ok": True})
        except Exception as exc:  # noqa: BLE001
            import traceback
            log(traceback.format_exc())
            return self._json({"ok": False, "error": str(exc)}, 500)
        return self.send_error(404)


def main() -> None:
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(BACKUPS, exist_ok=True)
    url = f"http://127.0.0.1:{PORT}/"
    # 已有实例在跑：直接打开浏览器，不再重复启动
    try:
        import urllib.request
        with urllib.request.urlopen(url + "api/state", timeout=2) as resp:
            if resp.status == 200:
                log("检测到已在运行，直接打开浏览器")
                webbrowser.open(url)
                return
    except Exception:  # noqa: BLE001
        pass
    keys = load_keys()
    if keys and not STATE["account"]:
        first = next(iter(keys))
        try:
            do_load(first)
        except Exception as exc:  # noqa: BLE001
            log(f"预加载失败: {exc}")
    log(f"服务已启动: {url}")
    webbrowser.open(url)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        import traceback
        try:
            with open(os.path.join(HERE, "web_server.log"), "a", encoding="utf-8") as fh:
                fh.write(f"\n[{datetime.now():%H:%M:%S}] 启动失败\n{traceback.format_exc()}\n")
        except OSError:
            pass
        raise



