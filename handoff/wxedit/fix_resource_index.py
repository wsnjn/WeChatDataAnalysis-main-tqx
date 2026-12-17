"""修复 message_resource 索引不一致（REINDEX），并把苏小的索引行镜像到多肉。"""
import json
import os
import sqlite3
import sys
import tempfile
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
LIVE = os.path.join(ACC_DIR, "db_storage", "message", "message_resource.db")
WORK = os.path.join(HERE, "work")


def main():
    plain = os.path.join(WORK, "_res_fix.db")
    info = wxdb.decrypt_db(LIVE, KEY, plain)
    c = sqlite3.connect(plain)
    c.row_factory = sqlite3.Row
    print("修复前:", c.execute("pragma integrity_check").fetchone()[0])
    c.execute("reindex")
    c.commit()
    c.execute("vacuum")
    c.commit()
    print("修复后:", c.execute("pragma integrity_check").fetchone()[0])

    su = c.execute("select rowid from ChatName2Id where user_name='wxid_mneln9w9075322'").fetchone()[0]
    duo = c.execute("select rowid from ChatName2Id where user_name='wxid_cbfswpuif47p12'").fetchone()[0]
    su_map = {}
    for i in c.execute("select message_local_id, message_id from MessageResourceInfo where chat_id=?", (su,)):
        det = c.execute("select type,size,status,data_index,packed_info from MessageResourceDetail "
                        "where message_id=?", (i["message_id"],)).fetchall()
        su_map[i["message_local_id"]] = [(d["type"], d["size"], d["status"], d["data_index"], d["packed_info"]) for d in det]
    print("苏小索引:", {k: v for k, v in sorted(su_map.items())})

    keys = sorted(su_map)
    rows = [r[0] for r in c.execute("select message_local_id from MessageResourceInfo where chat_id=? "
                                    "order by message_local_id", (duo,))]
    print("多肉索引条数:", len(rows))
    upd = 0
    for i, lid in enumerate(rows):
        src = su_map[keys[i % len(keys)]]
        mid = c.execute("select message_id from MessageResourceInfo where chat_id=? and message_local_id=?",
                        (duo, lid)).fetchone()[0]
        for typ, size, status, di, pi in src:
            got = c.execute("select resource_id from MessageResourceDetail where message_id=? and type=?",
                            (mid, typ)).fetchone()
            if got:
                c.execute("update MessageResourceDetail set size=?, status=? where resource_id=?",
                          (size, status, got[0]))
            else:
                c.execute("insert into MessageResourceDetail(resource_id,message_id,type,size,create_time,"
                          "access_time,status,data_index,packed_info) values (NULL,?,?,?,?,?,?,?,?)",
                          (mid, typ, size, int(time.time()), int(time.time()), status, di, pi))
            upd += 1
    c.commit()
    print("镜像更新", upd, "行")
    print("多肉 status:", c.execute("select d.status,count(*) from MessageResourceDetail d "
                                    "join MessageResourceInfo i on d.message_id=i.message_id "
                                    "where i.chat_id=? group by d.status", (duo,)).fetchall())
    c.execute("reindex")
    c.commit()
    c.execute("vacuum")
    c.commit()
    print("最终 integrity:", c.execute("pragma integrity_check").fetchone()[0])
    c.close()

    enc = os.path.join(WORK, "_res_fix.enc.db")
    wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, LIVE)
    v = os.path.join(WORK, "_res_v.db")
    wxdb.decrypt_db(LIVE, KEY, v)
    c2 = sqlite3.connect(v)
    print("写回 integrity:", c2.execute("pragma integrity_check").fetchone()[0])
    c2.close()
    for p in (v, enc, plain):
        if os.path.exists(p):
            os.remove(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
