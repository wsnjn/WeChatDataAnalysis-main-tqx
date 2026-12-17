"""全账号：把每条图片消息的资源索引补成 size>0 / status=1（文件存在就按真实大小写）。"""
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

import wxdb

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIVE_MSG = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
LIVE_RES = os.path.join(ACC_DIR, "db_storage", "message", "message_resource.db")
WORK = os.path.join(HERE, "work")


def fid_of(pi):
    b = bytes(pi) if pi else b""
    i = b.find(b"\x1a")
    if i <= 0:
        return None
    return b[i + 2:i + 2 + b[i + 1]][2:].decode("ascii", "replace")


def main():
    mp = os.path.join(WORK, "_isz_msg.db")
    rp = os.path.join(WORK, "_isz_res.db")
    wxdb.decrypt_db(LIVE_MSG, KEY, mp)
    wxdb.decrypt_db(LIVE_RES, KEY, rp)
    con = sqlite3.connect(mp)
    rdb = sqlite3.connect(rp)
    users = {row[1] for row in con.execute("select rowid, user_name from Name2Id")}
    cmap = {u: cid for cid, u in rdb.execute("select rowid, user_name from ChatName2Id")}

    total = fixed = missing = 0
    for (t,) in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'"):
        cm = t[4:]
        wxid = next((u for u in users if hashlib.md5(u.encode()).hexdigest() == cm), None)
        chat_id = cmap.get(wxid)
        if not chat_id:
            continue
        base = os.path.join(ACC_DIR, "msg", "attach", cm)
        rows = con.execute(f'select local_id, create_time, packed_info_data from "{t}" '
                           'where (local_type & 4294967295)=3').fetchall()
        for lid, ts, pi in rows:
            total += 1
            fid = fid_of(pi)
            ym = time.strftime("%Y-%m", time.localtime(ts))
            main = os.path.join(base, ym, "Img", (fid or "") + ".dat")
            thumb = os.path.join(base, ym, "Img", (fid or "") + "_t.dat")
            if not os.path.exists(main):
                missing += 1
                continue
            info = rdb.execute("select message_id from MessageResourceInfo where chat_id=? and "
                               "message_local_id=?", (chat_id, lid)).fetchone()
            if info:
                mid = info[0]
                rdb.execute("update MessageResourceInfo set message_create_time=? where message_id=?",
                            (ts, mid))
            else:
                mid = rdb.execute("insert into MessageResourceInfo(message_id, chat_id, sender_id, "
                                  "message_local_type, message_create_time, message_local_id, message_svr_id, "
                                  "message_origin_source, packed_info) values (NULL,?,?,3,?,?,?,1,NULL)",
                                  (chat_id, 1, ts, lid, random.randrange(4 * 10**18, 9 * 10**18))).lastrowid
            for typ, path in ((131073, main), (262145, thumb)):
                sz = os.path.getsize(path) if os.path.exists(path) else 0
                got = rdb.execute("select resource_id from MessageResourceDetail where message_id=? "
                                  "and type=?", (mid, typ)).fetchone()
                if sz > 0:
                    if got:
                        rdb.execute("update MessageResourceDetail set size=?, status=1 where resource_id=?",
                                    (sz, got[0]))
                    else:
                        rdb.execute("insert into MessageResourceDetail(resource_id,message_id,type,size,"
                                    "create_time,access_time,status,data_index,packed_info) "
                                    "values (NULL,?,?,?,?,?,1,0,NULL)", (mid, typ, sz, ts, ts))
                elif got:
                    rdb.execute("update MessageResourceDetail set size=0, status=0 where resource_id=?",
                                (got[0],))
            fixed += 1
        print(f"  {t[:22]} 处理 {len(rows)} 条")
    con.commit()
    con.close()
    rdb.execute("reindex")
    rdb.commit()
    rdb.execute("vacuum")
    rdb.commit()
    print(f"总计 {total} 条，已对齐 {fixed} 条，文件缺失 {missing} 条")

    for tag, plain, live in (("msg", mp, LIVE_MSG), ("res", rp, LIVE_RES)):
        info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_s.db"))
        enc = os.path.join(WORK, f"_isz_{tag}.enc.db")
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
    for p in (mp, rp):
        if os.path.exists(p):
            os.remove(p)
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
