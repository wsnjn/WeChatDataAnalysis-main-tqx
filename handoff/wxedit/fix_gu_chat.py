"""把「顾女士」相关内容迁到真实 wxid 上，并删掉上一步误建的假会话。"""
import hashlib
import json
import os
import random
import shutil
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import wxdb
from make_gu_chat import CONVO, VOIP, EMOJI_XML, IMG_XML, DB, KEY, ACC_DIR, ME, ts, pickle_packed

FAKE = "wxid_6xm3pwq8a2k1n5"
REAL = "wxid_0jgy5xpctn6z12"
WORK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "work")
BACKUP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backups")
CFG = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"),
                     encoding="utf-8-sig"))
_ik = CFG.get("imageKeys") or {}
IMG_KEY = (_ik.get(ACC_DIR.split("\\")[-1]) or {}).get("aes") if isinstance(
    _ik.get(ACC_DIR.split("\\")[-1]), dict) else _ik.get(ACC_DIR.split("\\")[-1])
IMG_KEY = IMG_KEY or "f38219834c241606"

SRC_KEYS = ("wxid_6xm3pwq8a2k1n5",)


def main():
    msg_p = os.path.join(WORK, "_fix_msg.db")
    ses_p = os.path.join(WORK, "_fix_ses.db")
    con_p = os.path.join(WORK, "_fix_con.db")
    wxdb.decrypt_db(DB["msg"], KEY, msg_p)
    wxdb.decrypt_db(DB["ses"], KEY, ses_p)
    wxdb.decrypt_db(DB["con"], KEY, con_p)

    m = sqlite3.connect(msg_p)
    s = sqlite3.connect(ses_p)
    c = sqlite3.connect(con_p)

    # 1) 删除假会话
    fake_tbl = "Msg_" + hashlib.md5(FAKE.encode()).hexdigest()
    if m.execute("select name from sqlite_master where name=?", (fake_tbl,)).fetchone():
        m.execute(f'drop table "{fake_tbl}"')
        print("已删除假消息表", fake_tbl)
    n = c.execute("delete from contact where username=?", (FAKE,)).rowcount
    print("删除假联系人行:", n)
    n = s.execute("delete from SessionTable where username=?", (FAKE,)).rowcount
    print("删除假会话行:", n)
    fake_dir = os.path.join(ACC_DIR, "msg", "attach", hashlib.md5(FAKE.encode()).hexdigest())
    if os.path.isdir(fake_dir):
        shutil.rmtree(fake_dir, ignore_errors=True)
        print("已删除假附件目录")

    # 2) 写入真实会话
    real_tbl = "Msg_" + hashlib.md5(REAL.encode()).hexdigest()
    if not m.execute("select name from sqlite_master where name=?", (real_tbl,)).fetchone():
        m.execute(f'CREATE TABLE "{real_tbl}"(local_id INTEGER PRIMARY KEY AUTOINCREMENT, server_id INTEGER, '
                  'local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, '
                  'status INTEGER, upload_status INTEGER, download_status INTEGER, server_seq INTEGER, '
                  'origin_source INTEGER, source TEXT, message_content TEXT, compress_content TEXT, '
                  'packed_info_data BLOB, WCDB_CT_message_content INTEGER DEFAULT NULL, '
                  'WCDB_CT_source INTEGER DEFAULT NULL)')
        for suffix, cols in (("SENDERID", "real_sender_id"), ("SERVERID", "server_id"),
                             ("SORTSEQ", "sort_seq"), ("TYPE_SEQ", "local_type, sort_seq")):
            m.execute(f'CREATE INDEX "{real_tbl}_{suffix}" on "{real_tbl}"({cols})')
        print("已创建真实消息表", real_tbl)

    def nid(wxid):
        row = m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()
        if row:
            return row[0]
        m.execute("insert into Name2Id(user_name) values (?)", (wxid,))
        return m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(REAL)
    print(f"Name2Id: 我={me_id} 真顾女士={peer_id}")

    existing = m.execute(f'select count(*) from "{real_tbl}"').fetchone()[0]
    if existing:
        print(f"真实会话里已有 {existing} 条，先清空重写")
        m.execute(f'delete from "{real_tbl}"')

    # 素材
    src_dat, img_md5 = None, "0" * 32
    for root, _, files in os.walk(os.path.join(ACC_DIR, "msg", "attach")):
        for f in files:
            if f.endswith(".dat") and len(f) == 36:
                src_dat = os.path.join(root, f)
                img_md5 = os.path.splitext(f)[0]
                break
        if src_dat:
            break
    emoji_md5, emoji_size = None, 0
    for root, _, files in os.walk(os.path.join(ACC_DIR, "business", "emoticon", "Persist")):
        for f in files:
            if len(f) == 32:
                emoji_md5, emoji_size = f, os.path.getsize(os.path.join(root, f))
                break
        if emoji_md5:
            break

    next_id = (m.execute(f'select coalesce(max(local_id),0) from "{real_tbl}"').fetchone()[0] or 0) + 1
    n = 0
    for when, who, kind, text in CONVO:
        t = ts(when)
        is_me = who == "me"
        sender, recv = (me_id, peer_id) if is_me else (peer_id, me_id)
        lt, body = 1, text
        if kind == "call":
            lt = 50
            mm, ss = text.split()[-1].split(":")
            label = f"通话时长 {int(mm)*60+int(ss):02d}:{int(ss):02d}"
            body = VOIP.format(label=f"通话时长 {int(mm):02d}:{int(ss):02d}",
                               roomid=random.randrange(10**17, 10**18),
                               inviteid=random.randrange(10**9, 4 * 10**9),
                               identity=random.randrange(10**17, 10**18), ts_ms=t * 1000)
        elif kind == "emoji":
            lt = 47
            body = EMOJI_XML.format(f=(ME if is_me else REAL), t=(REAL if is_me else ME),
                                    md5=emoji_md5, size=emoji_size)
        elif kind == "image":
            lt = 3
            body = IMG_XML.format(length=120000, aes=IMG_KEY, md5=img_md5, filekey=f"{REAL}_7_{t}")
        m.execute(f'insert into "{real_tbl}"(local_id, server_id, local_type, sort_seq, real_sender_id, '
                  'create_time, status, upload_status, download_status, server_seq, origin_source, source, '
                  'message_content, compress_content, packed_info_data, WCDB_CT_message_content, '
                  'WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                  (next_id, random.randrange(4 * 10**18, 9 * 10**18), lt, t * 1000 + next_id,
                   sender, t, 2 if is_me else 3, 0, 0, 0, 1 if is_me else 2,
                   "<msgsource><alnode><fr>1</fr></alnode></msgsource>", body, "",
                   pickle_packed(sender, recv), 0, 0))
        next_id += 1
        n += 1
    print(f"已写入真实会话 {n} 条")

    if src_dat:
        month_dir = os.path.join(ACC_DIR, "msg", "attach", hashlib.md5(REAL.encode()).hexdigest(),
                                 "2026-11", "Img")
        os.makedirs(month_dir, exist_ok=True)
        dst = os.path.join(month_dir, os.path.basename(src_dat))
        if not os.path.exists(dst):
            shutil.copy2(src_dat, dst)
        print("图片已放到:", dst)

    last_t = ts(CONVO[-1][0])
    vals = {"unread_count": 0, "summary": "收到 辛苦了", "last_timestamp": last_t,
            "sort_timestamp": last_t, "last_msg_locald_id": next_id - 1, "last_msg_type": 1,
            "is_hidden": 0}
    if s.execute("select 1 from SessionTable where username=?", (REAL,)).fetchone():
        sets = ", ".join(f"{k}=?" for k in vals)
        s.execute(f"update SessionTable set {sets} where username=?", list(vals.values()) + [REAL])
        print("已更新真实会话摘要")
    else:
        cols = [r[1] for r in s.execute("pragma table_info(SessionTable)")]
        use = {"username": REAL, **{k: v for k, v in vals.items() if k in cols}}
        s.execute(f"insert into SessionTable({','.join(use)}) values ({','.join('?'*len(use))})",
                  list(use.values()))
        print("已创建真实会话行")
    if not c.execute("select 1 from contact where username=?", (REAL,)).fetchone():
        nid2 = (c.execute("select coalesce(max(id),0) from contact").fetchone()[0] or 0) + 1
        c.execute("insert into contact(id, username, local_type, alias, encrypt_username, flag, delete_flag, "
                  "verify_flag, remark, remark_quan_pin, remark_pin_yin_initial, nick_name, pin_yin_initial, "
                  "quan_pin, big_head_url, small_head_url, head_img_md5, chat_room_notify, is_in_chat_room, "
                  "description, extra_buffer, chat_room_type) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (nid2, REAL, 0, "", "", 0, 0, 0, "顾女士", "gu", "g", "顾女士", "g", "gu",
                   "", "", "", 0, 0, "", b"", 0))
        print("已补联系人行")

    m.commit(); s.commit(); c.commit()
    m.close(); s.close(); c.close()

    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = os.path.join(BACKUP, f"fixgu-{stamp}")
    names = {"msg": "message", "ses": "session", "con": "contact"}
    for kind, plain in (("msg", msg_p), ("ses", ses_p), ("con", con_p)):
        kdir = os.path.join(root, names[kind])
        os.makedirs(kdir, exist_ok=True)
        wxdb.backup_files(DB[kind], kdir)
        info = wxdb.decrypt_db(DB[kind], KEY, os.path.join(WORK, "_tmp_salt.db"))
        enc = os.path.join(WORK, f"_fix_{kind}.enc.db")
        wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
        wxdb.install_db(enc, DB[kind])
        chk = os.path.join(WORK, "_chk2.db")
        wxdb.decrypt_db(DB[kind], KEY, chk)
        cc = sqlite3.connect(chk)
        print(f"  {kind} 写回 integrity=", cc.execute("pragma integrity_check").fetchone()[0])
        cc.close()
        for p in (chk, enc, os.path.join(WORK, "_tmp_salt.db")):
            if os.path.exists(p):
                os.remove(p)
    print("备份:", root)
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
