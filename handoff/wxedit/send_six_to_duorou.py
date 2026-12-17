"""把「_六_六_」会话缓存里的 6 张真实图片，作为图片消息发给「多肉」。"""
import binascii
import glob
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import library as lib
import wxdb
from make_gu_chat import pickle_packed

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
DATA = CFG.get("data_dir", r"D:\xwechat_files")
ACC_DIR = os.path.join(DATA, ACC)
LIVE = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
SES = os.path.join(ACC_DIR, "db_storage", "session", "session.db")
CON = os.path.join(ACC_DIR, "db_storage", "contact", "contact.db")
WORK = os.path.join(HERE, "work")

ME = "wxid_a4gwmrninstg22"
PEER = "wxid_cbfswpuif47p12"          # 多肉
IMG_KEY_ASCII = "f38219834c241606"
AESKEY_HEX = binascii.hexlify(IMG_KEY_ASCII.encode()).decode()   # 微信 XML 里要 32 位 hex
SRC_DIR = os.path.join(ACC_DIR, "msg", "attach", "39ca7228be86696ddbeccd2d08e6aa74", "2026-11", "Img")


def pick_images():
    """取 6 张主图（排除 _t/_h 缩略图），返回 [(md5, dat_path, plain_size)]。"""
    out = []
    for f in sorted(glob.glob(os.path.join(SRC_DIR, "*.dat"))):
        base = os.path.basename(f)[:-4]
        if base.endswith("_t") or base.endswith("_h"):
            continue
        try:
            raw = lib.decrypt_dat(f, IMG_KEY_ASCII, None)
        except Exception:  # noqa: BLE001
            continue
        if raw[:3] != b"\xff\xd8\xff" and raw[:4] != b"\x89PNG":
            continue
        out.append((base, f, len(raw)))
    return out


def img_xml(md5, length, ts):
    return (f'<?xml version="1.0"?><msg><img aeskey="{AESKEY_HEX}" encryver="1" '
            f'cdnthumbaeskey="{AESKEY_HEX}" cdnthumburl="" cdnthumblength="0" cdnthumbheight="0" '
            f'cdnthumbwidth="0" cdnmidimgurl="" cdnbigimgurl="" length="{length}" hdlength="{length}" '
            f'md5="{md5}" originsourcemd5="{md5}" filekey="{PEER}_7_{ts}" uploadcontinuecount="0" '
            f'imgsourceurl="" hevc_mid_size="0"><platform_signature></platform_signature>'
            f'<imgdataitems></imgdataitems><imgdatasize>0</imgdatasize>'
            f'<cdnbigimgurl2></cdnbigimgurl2><cdnmidimgurl2></cdnmidimgurl2></msg>')


def main():
    imgs = pick_images()
    print(f"找到 {len(imgs)} 张主图")
    for m, _, n in imgs:
        print(f"  {m[:12]}  {n/1024:.0f} KB")

    msg_p = os.path.join(WORK, "_tomr_msg.db")
    ses_p = os.path.join(WORK, "_tomr_ses.db")
    con_p = os.path.join(WORK, "_tomr_con.db")
    wxdb.decrypt_db(LIVE, KEY, msg_p)
    wxdb.decrypt_db(SES, KEY, ses_p)
    wxdb.decrypt_db(CON, KEY, con_p)

    m = sqlite3.connect(msg_p)
    table = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
    if not m.execute("select name from sqlite_master where name=?", (table,)).fetchone():
        m.execute(f'CREATE TABLE "{table}"(local_id INTEGER PRIMARY KEY AUTOINCREMENT, server_id INTEGER, '
                  'local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, '
                  'status INTEGER, upload_status INTEGER, download_status INTEGER, server_seq INTEGER, '
                  'origin_source INTEGER, source TEXT, message_content TEXT, compress_content TEXT, '
                  'packed_info_data BLOB, WCDB_CT_message_content INTEGER DEFAULT NULL, '
                  'WCDB_CT_source INTEGER DEFAULT NULL)')
        for suffix, cols in (("SENDERID", "real_sender_id"), ("SERVERID", "server_id"),
                             ("SORTSEQ", "sort_seq"), ("TYPE_SEQ", "local_type, sort_seq")):
            m.execute(f'CREATE INDEX "{table}_{suffix}" on "{table}"({cols})')
        print("已创建消息表", table)

    def nid(wxid):
        r = m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()
        if r:
            return r[0]
        m.execute("insert into Name2Id(user_name) values (?)", (wxid,))
        return m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(PEER)

    chat_md5 = hashlib.md5(PEER.encode()).hexdigest()
    dst_dir = os.path.join(ACC_DIR, "msg", "attach", chat_md5, "2026-11", "Img")
    os.makedirs(dst_dir, exist_ok=True)

    nid_next = (m.execute(f'select coalesce(max(local_id),0) from "{table}"').fetchone()[0] or 0) + 1
    base_t = int(time.time()) - 600
    n = 0
    for i, (md5, src, size) in enumerate(imgs):
        dst = os.path.join(dst_dir, md5 + ".dat")
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
        ts = base_t + i * 40
        row = (nid_next, random.randrange(4 * 10**18, 9 * 10**18), 3, ts * 1000 + nid_next,
               me_id, ts, 2, 0, 0, 0, 1,
               "<msgsource><alnode><fr>1</fr></alnode></msgsource>",
               img_xml(md5, size, ts), "", pickle_packed(me_id, peer_id), 0, 0)
        m.execute(f'insert into "{table}"(local_id, server_id, local_type, sort_seq, real_sender_id, '
                  'create_time, status, upload_status, download_status, server_seq, origin_source, source, '
                  'message_content, compress_content, packed_info_data, WCDB_CT_message_content, '
                  'WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', row)
        nid_next += 1
        n += 1
        print(f"  + #{nid_next-1} {time.strftime('%H:%M:%S', time.localtime(ts))} {md5[:10]} {size/1024:.0f} KB")

    # 会话 + 联系人
    s = sqlite3.connect(ses_p)
    last_t = base_t + (n - 1) * 40
    cols = [r[1] for r in s.execute("pragma table_info(SessionTable)")]
    vals = {"username": PEER, "type": 0, "unread_count": 0, "is_hidden": 0, "summary": "[图片]",
            "draft": "", "status": 0, "last_timestamp": last_t, "sort_timestamp": last_t,
            "last_clear_unread_timestamp": last_t, "last_msg_locald_id": nid_next - 1,
            "last_msg_type": 3, "last_msg_sub_type": 0, "last_msg_sender": "",
            "last_sender_display_name": "", "last_msg_ext_type": 0,
            "unread_first_msg_srv_id": 0, "unread_first_pat_msg_local_id": 0,
            "unread_first_pat_msg_sort_seq": 0}
    if s.execute("select 1 from SessionTable where username=?", (PEER,)).fetchone():
        use = {k: v for k, v in vals.items() if k != "username" and k in cols}
        s.execute(f"update SessionTable set {','.join(k+'=?' for k in use)} where username=?",
                  list(use.values()) + [PEER])
        print("会话已更新")
    else:
        use = {k: v for k, v in vals.items() if k in cols}
        s.execute(f"insert into SessionTable({','.join(use)}) values ({','.join('?'*len(use))})",
                  list(use.values()))
        print("会话已创建")

    c = sqlite3.connect(con_p)
    if not c.execute("select 1 from contact where username=?", (PEER,)).fetchone():
        cid = (c.execute("select coalesce(max(id),0) from contact").fetchone()[0] or 0) + 1
        c.execute("insert into contact(id, username, local_type, alias, encrypt_username, flag, delete_flag, "
                  "verify_flag, remark, remark_quan_pin, remark_pin_yin_initial, nick_name, pin_yin_initial, "
                  "quan_pin, big_head_url, small_head_url, head_img_md5, chat_room_notify, is_in_chat_room, "
                  "description, extra_buffer, chat_room_type) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (cid, PEER, 0, "", "", 0, 0, 0, "多肉", "duorou", "d", "多肉", "d", "duorou",
                   "", "", "", 0, 0, "", b"", 0))
        print("联系人已补")
    else:
        c.execute("update contact set remark=? where username=?", ("多肉", PEER))
        print("联系人备注改为 多肉")

    m.commit(); s.commit(); c.commit()
    m.close(); s.close(); c.close()

    for kind, plain, live in (("msg", msg_p, LIVE), ("ses", ses_p, SES), ("con", con_p, CON)):
        info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_salt.db"))
        enc = os.path.join(WORK, f"_tomr_{kind}.enc.db")
        wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
        wxdb.install_db(enc, live)
        v = os.path.join(WORK, "_ver.db")
        wxdb.decrypt_db(live, KEY, v)
        cc = sqlite3.connect(v)
        print(f"  {kind} 写回 integrity=", cc.execute("pragma integrity_check").fetchone()[0])
        cc.close()
        for p in (v, enc, os.path.join(WORK, "_salt.db")):
            if os.path.exists(p):
                os.remove(p)
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
