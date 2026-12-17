"""为指定会话重建 N 条图片消息（用该会话目录里已存在的 .dat 文件）。

用法：python rebuild_chat_images.py <wxid> [条数]
"""
import binascii
import glob
import hashlib
import json
import os
import random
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

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIVE_MSG = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
LIVE_RES = os.path.join(ACC_DIR, "db_storage", "message", "message_resource.db")
SES = os.path.join(ACC_DIR, "db_storage", "session", "session.db")
WORK = os.path.join(HERE, "work")
ME = "wxid_a4gwmrninstg22"
IMG_KEY = "f38219834c241606"
AESKEY_HEX = binascii.hexlify(IMG_KEY.encode()).decode()


def varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | 0x80]) if n else bytes([b])
        if not n:
            return out


def packed(sender, recv, fid):
    p = b'" ' + fid.encode()
    return b"\x08" + varint(sender) + b"\x10" + varint(recv) + b"\x1a" + varint(len(p)) + p


def img_xml(md5, size, ts):
    return (f'<?xml version="1.0"?><msg><img aeskey="{AESKEY_HEX}" encryver="1" '
            f'cdnthumbaeskey="{AESKEY_HEX}" cdnthumburl="" cdnthumblength="0" cdnthumbheight="0" '
            f'cdnthumbwidth="0" cdnmidimgurl="" cdnbigimgurl="" length="{size}" hdlength="{size}" '
            f'hevc_mid_size="{size}" md5="{md5}" originsourcemd5="{md5}" '
            f'filekey="{ME}_7_{ts}" uploadcontinuecount="0" imgsourceurl="">'
            f'<imgdataitems></imgdataitems><imgdatasize>0</imgdatasize></msg>')


def main():
    wxid = sys.argv[1] if len(sys.argv) > 1 else "wxid_mneln9w9075322"
    want = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    chat_md5 = hashlib.md5(wxid.encode()).hexdigest()
    table = "Msg_" + chat_md5
    base = os.path.join(ACC_DIR, "msg", "attach", chat_md5)

    # 收集可用图片（主图 + 缩略图都需要）
    cands, seen = [], set()
    for d in sorted(glob.glob(os.path.join(base, "2026-*", "Img")), reverse=True):
        for f in glob.glob(os.path.join(d, "*.dat")):
            fid = os.path.basename(f)[:-4]
            if fid.endswith("_t") or fid.endswith("_h") or fid in seen:
                continue
            thumb = os.path.join(d, fid + "_t.dat")
            try:
                raw = lib.decrypt_dat(f, IMG_KEY, None)
            except Exception:  # noqa: BLE001
                continue
            if raw[:4] not in (b"wxgf", b"\x89PNG") and raw[:3] != b"\xff\xd8\xff":
                continue
            cands.append({"fid": fid, "md5": hashlib.md5(raw).hexdigest(), "size": len(raw),
                          "dir": d, "thumb": thumb if os.path.exists(thumb) else ""})
            seen.add(fid)
    print(f"可用图片 {len(cands)} 张:", [c["fid"][:12] for c in cands[:8]])
    if not cands:
        print("没有可用图片")
        return 1
    cands = cands[:want]

    mp = os.path.join(WORK, "_rb_msg.db")
    rp = os.path.join(WORK, "_rb_res.db")
    sp = os.path.join(WORK, "_rb_ses.db")
    mi = wxdb.decrypt_db(LIVE_MSG, KEY, mp)
    wxdb.decrypt_db(LIVE_RES, KEY, rp)
    wxdb.decrypt_db(SES, KEY, sp)

    con = sqlite3.connect(mp)
    con.row_factory = sqlite3.Row
    if not con.execute("select name from sqlite_master where name=?", (table,)).fetchone():
        con.execute(f'CREATE TABLE "{table}"(local_id INTEGER PRIMARY KEY AUTOINCREMENT, server_id INTEGER, '
                    'local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, '
                    'status INTEGER, upload_status INTEGER, download_status INTEGER, server_seq INTEGER, '
                    'origin_source INTEGER, source TEXT, message_content TEXT, compress_content TEXT, '
                    'packed_info_data BLOB, WCDB_CT_message_content INTEGER DEFAULT NULL, '
                    'WCDB_CT_source INTEGER DEFAULT NULL)')
        for suffix, cols in (("SENDERID", "real_sender_id"), ("SERVERID", "server_id"),
                             ("SORTSEQ", "sort_seq"), ("TYPE_SEQ", "local_type, sort_seq")):
            con.execute(f'CREATE INDEX "{table}_{suffix}" on "{table}"({cols})')
        print("已建表", table)
    con.execute(f'delete from "{table}"')
    con.execute("delete from Name2Id where user_name not in (select user_name from Name2Id)")

    def nid(x):
        r = con.execute("select rowid from Name2Id where user_name=?", (x,)).fetchone()
        if r:
            return r[0]
        con.execute("insert into Name2Id(user_name) values (?)", (x,))
        return con.execute("select rowid from Name2Id where user_name=?", (x,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(wxid)
    base_t = int(time.time()) - 3600
    rdb = sqlite3.connect(rp)
    row = rdb.execute("select rowid from ChatName2Id where user_name=?", (wxid,)).fetchone()
    chat_id = row[0] if row else rdb.execute("insert into ChatName2Id(user_name, update_time) values (?,?)",
                                             (wxid, int(time.time()))).lastrowid

    for i, c in enumerate(cands):
        lid = i + 1
        ts = base_t + i * 60
        con.execute(f'insert into "{table}"(local_id, server_id, local_type, sort_seq, real_sender_id, '
                    'create_time, status, upload_status, download_status, server_seq, origin_source, source, '
                    'message_content, compress_content, packed_info_data, WCDB_CT_message_content, '
                    'WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (lid, random.randrange(4 * 10**18, 9 * 10**18), 3, ts * 1000 + lid, peer_id, ts,
                     3, 0, 0, 0, 2, "<msgsource><alnode><fr>1</fr></alnode></msgsource>",
                     img_xml(c["md5"], c["size"], ts), "", packed(peer_id, me_id, c["fid"]), 0, 0))
        info = rdb.execute("select message_id from MessageResourceInfo where chat_id=? and message_local_id=?",
                           (chat_id, lid)).fetchone()
        if info:
            mid = info[0]
        else:
            mid = rdb.execute("insert into MessageResourceInfo(message_id,chat_id,sender_id,message_local_type,"
                              "message_create_time,message_local_id,message_svr_id,message_origin_source,"
                              "packed_info) values (NULL,?,?,3,?,?,?,2,NULL)",
                              (chat_id, peer_id, ts, lid, random.randrange(4 * 10**18, 9 * 10**18))).lastrowid
        for typ, path in ((131073, os.path.join(c["dir"], c["fid"] + ".dat")),
                          (262145, c["thumb"])):
            sz = os.path.getsize(path) if path and os.path.exists(path) else 0
            got = rdb.execute("select resource_id from MessageResourceDetail where message_id=? and type=?",
                              (mid, typ)).fetchone()
            if sz > 0:
                if got:
                    rdb.execute("update MessageResourceDetail set size=?, status=1 where resource_id=?",
                                (sz, got[0]))
                else:
                    rdb.execute("insert into MessageResourceDetail(resource_id,message_id,type,size,create_time,"
                                "access_time,status,data_index,packed_info) values (NULL,?,?,?,?,?,1,0,NULL)",
                                (mid, typ, sz, ts, ts))
            elif got:
                rdb.execute("update MessageResourceDetail set size=0,status=0 where resource_id=?", (got[0],))
        print(f"  #{lid} {c['fid'][:14]} {c['size']} B")
    con.commit()
    con.close()

    # 会话行
    s = sqlite3.connect(sp)
    last_t = base_t + (len(cands) - 1) * 60
    cols = [r[1] for r in s.execute("pragma table_info(SessionTable)")]
    vals = {"username": wxid, "type": 0, "unread_count": 0, "is_hidden": 0, "summary": "[图片]",
            "draft": "", "status": 0, "last_timestamp": last_t, "sort_timestamp": last_t,
            "last_clear_unread_timestamp": last_t, "last_msg_locald_id": len(cands),
            "last_msg_type": 3, "last_msg_sub_type": 0, "last_msg_sender": "",
            "last_sender_display_name": "", "last_msg_ext_type": 0}
    if s.execute("select 1 from SessionTable where username=?", (wxid,)).fetchone():
        use = {k: v for k, v in vals.items() if k != "username" and k in cols}
        s.execute(f"update SessionTable set {','.join(k + '=?' for k in use)} where username=?",
                  list(use.values()) + [wxid])
    else:
        use = {k: v for k, v in vals.items() if k in cols}
        s.execute(f"insert into SessionTable({','.join(use)}) values ({','.join('?' * len(use))})",
                  list(use.values()))
    s.commit()
    s.close()
    rdb.execute("reindex")
    rdb.commit()
    rdb.close()
    print(f"已重建 {len(cands)} 条图片消息 + 会话行")

    for tag, plain, live in (("msg", mp, LIVE_MSG), ("ses", sp, SES), ):
        info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_s.db"))
        enc = os.path.join(WORK, f"_rb_{tag}.enc.db")
        wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
        wxdb.install_db(enc, live)
        print(f"  {tag} 写回 ok")
        for p in (enc, os.path.join(WORK, "_s.db")):
            if os.path.exists(p):
                os.remove(p)
    info = wxdb.decrypt_db(LIVE_RES, KEY, os.path.join(WORK, "_s.db"))
    enc = os.path.join(WORK, "_rb_res.enc.db")
    wxdb.encrypt_db(rp if False else os.path.join(WORK, "_rb_res.db"), KEY,
                    bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, LIVE_RES)
    print("  res 写回 ok")
    for p in (enc, os.path.join(WORK, "_s.db"), mp, rp, sp):
        if os.path.exists(p):
            os.remove(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
