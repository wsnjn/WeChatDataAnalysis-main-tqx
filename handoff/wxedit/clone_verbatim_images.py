"""把 _六_六_ 里「能显示的 9 条图片消息」整条字节级克隆到多肉（不含 #48/#49 那种无 field3 的）。"""
import glob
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

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIVE_MSG = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
LIVE_RES = os.path.join(ACC_DIR, "db_storage", "message", "message_resource.db")
WORK = os.path.join(HERE, "work")

SRC_U = "wxid_tgz58hoa8ggp22"
PEER = "wxid_cbfswpuif47p12"
ME = "wxid_a4gwmrninstg22"
SRC_T = "Msg_" + hashlib.md5(SRC_U.encode()).hexdigest()
DST_T = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
SRC_DIR = os.path.join(ACC_DIR, "msg", "attach", hashlib.md5(SRC_U.encode()).hexdigest(), "2026-11", "Img")
DST_DIR = os.path.join(ACC_DIR, "msg", "attach", hashlib.md5(PEER.encode()).hexdigest(), "2026-11", "Img")


def varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | 0x80]) if n else bytes([b])
        if not n:
            return out


def main():
    mp = os.path.join(WORK, "_cl_msg.db")
    rp = os.path.join(WORK, "_cl_res.db")
    mi = wxdb.decrypt_db(LIVE_MSG, KEY, mp)
    ri = wxdb.decrypt_db(LIVE_RES, KEY, rp)

    m = sqlite3.connect(mp)
    m.row_factory = sqlite3.Row
    src = []
    for r in m.execute(f'select * from "{SRC_T}" where (local_type & 4294967295)=3 order by sort_seq'):
        pi = r["packed_info_data"]
        b = bytes(pi) if pi else b""
        i = b.find(b"\x1a")
        if i <= 0:
            continue
        ln = b[i + 1]
        fid = b[i + 2:i + 2 + ln][2:].decode("ascii", "replace")
        f = os.path.join(SRC_DIR, fid + ".dat")
        if not os.path.exists(f):
            print("  源文件缺失，跳过", fid)
            continue
        src.append({"fid": fid, "content": bytes(r["message_content"]),
                    "ct": r["WCDB_CT_message_content"], "src": r["source"],
                    "ct_src": r["WCDB_CT_source"], "size": os.path.getsize(f),
                    "thumb": os.path.join(SRC_DIR, fid + "_t.dat")})
    print(f"可用克隆源 {len(src)} 条:", [s["fid"][:10] for s in src])
    if not src:
        return 1

    def nid(wxid):
        row = m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()
        if row:
            return row[0]
        m.execute("insert into Name2Id(user_name) values (?)", (wxid,))
        return m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(PEER)
    os.makedirs(DST_DIR, exist_ok=True)

    rows = m.execute(f'select local_id, create_time from "{DST_T}" '
                     'where (local_type & 4294967295)=3 order by sort_seq').fetchall()
    print(f"目标 {len(rows)} 条")

    rdb = sqlite3.connect(rp)
    chat_id = rdb.execute("select rowid from ChatName2Id where user_name=?", (PEER,)).fetchone()[0]

    for i, (lid, ts) in enumerate(rows):
        s = src[i % len(src)]
        # 文件按源名字落位
        dst = os.path.join(DST_DIR, s["fid"] + ".dat")
        if not os.path.exists(dst):
            shutil.copy2(s["src"], dst)
        if os.path.exists(s["thumb"]):
            dt = os.path.join(DST_DIR, s["fid"] + "_t.dat")
            if not os.path.exists(dt):
                shutil.copy2(s["thumb"], dt)
        # packed_info：field3 用源文件名，sender/receiver 按本会话
        payload = b'" ' + s["fid"].encode()
        blob = b"\x08" + varint(me_id) + b"\x10" + varint(peer_id) + b"\x1a" + varint(len(payload)) + payload
        m.execute(f'update "{DST_T}" set message_content=?, compressed_content_placeholder=0 '
                  .replace(", compressed_content_placeholder=0", "") +
                  ', WCDB_CT_message_content=?, source=?, WCDB_CT_source=?, packed_info_data=?, '
                  'status=2, origin_source=1 where local_id=?',
                  (s["content"], s["ct"], s["src"], s["ct_src"], blob, lid))
        # 索引
        info = rdb.execute("select message_id from MessageResourceInfo where chat_id=? and message_local_id=?",
                           (chat_id, lid)).fetchone()
        if info:
            mid = info[0]
            rdb.execute("update MessageResourceInfo set message_create_time=? where message_id=?", (ts, mid))
        else:
            cur = rdb.execute("insert into MessageResourceInfo(message_id, chat_id, sender_id, "
                              "message_local_type, message_create_time, message_local_id, message_svr_id, "
                              "message_origin_source, packed_info) values (NULL,?,?,3,?,?,?,1,NULL)",
                              (chat_id, 1, ts, lid, random.randrange(4 * 10**18, 9 * 10**18)))
            mid = cur.lastrowid
        for typ, path in ((131073, dst), (262145, os.path.join(DST_DIR, s["fid"] + "_t.dat"))):
            size = os.path.getsize(path) if os.path.exists(path) else 0
            got = rdb.execute("select resource_id from MessageResourceDetail where message_id=? and type=?",
                              (mid, typ)).fetchone()
            if size > 0:
                if got:
                    rdb.execute("update MessageResourceDetail set size=?, status=1 where resource_id=?",
                                (size, got[0]))
                else:
                    rdb.execute("insert into MessageResourceDetail(resource_id, message_id, type, size, "
                                "create_time, access_time, status, data_index, packed_info) "
                                "values (NULL,?,?,?,?,?,1,0,NULL)", (mid, typ, size, ts, ts))
            elif got:
                rdb.execute("update MessageResourceDetail set size=0, status=0 where resource_id=?", (got[0],))
    m.commit()
    m.close()
    rdb.commit()
    rdb.close()

    for tag, plain, live in (("msg", mp, LIVE_MSG), ("res", rp, LIVE_RES)):
        info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_s.db"))
        enc = os.path.join(WORK, f"_cl_{tag}.enc.db")
        wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
        wxdb.install_db(enc, live)
        v = os.path.join(WORK, "_v.db")
        wxdb.decrypt_db(live, KEY, v)
        c = sqlite3.connect(v)
        print(f"  {tag} integrity=", c.execute("pragma integrity_check").fetchone()[0])
        c.close()
        for p in (v, enc, os.path.join(WORK, "_s.db")):
            if os.path.exists(p):
                os.remove(p)
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
