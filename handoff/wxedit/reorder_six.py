"""把「_六_六_」会话里 6 张图的消息顺序倒过来（时间戳 + sort_seq 一起翻）。"""
import json
import os
import shutil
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
LIVE = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
TABLE = "Msg_39ca7228be86696ddbeccd2d08e6aa74"
WORK = os.path.join(HERE, "work")

import re


def main():
    plain = os.path.join(WORK, "_reorder.db")
    info = wxdb.decrypt_db(LIVE, KEY, plain)

    con = sqlite3.connect(plain)
    con.row_factory = sqlite3.Row
    rows = con.execute(f'select local_id, create_time, sort_seq, message_content from "{TABLE}" '
                       'order by sort_seq').fetchall()
    print(f"共 {len(rows)} 条，当前顺序：")
    for r in rows:
        md5 = (re.search(r'md5="([0-9a-f]{32})"', str(r["message_content"])) or [None, ""])[1]
        print(f"  local_id={r['local_id']} {time.strftime('%m-%d %H:%M:%S', time.localtime(r['create_time']))} "
              f"sort={r['sort_seq']} md5={md5[:10]}")

    times = [r["create_time"] for r in rows][::-1]
    print("\n倒序后写入：")
    for i, r in enumerate(rows):
        new_t = times[i]
        new_sort = new_t * 1000 + int(r["local_id"])
        con.execute(f'update "{TABLE}" set create_time=?, sort_seq=? where local_id=?',
                    (new_t, new_sort, r["local_id"]))
        md5 = (re.search(r'md5="([0-9a-f]{32})"', str(r["message_content"])) or [None, ""])[1]
        print(f"  local_id={r['local_id']} -> {time.strftime('%m-%d %H:%M:%S', time.localtime(new_t))} "
              f"sort={new_sort} md5={md5[:10]}")
    con.commit()

    check = con.execute(f'select local_id, create_time from "{TABLE}" order by sort_seq').fetchall()
    print("\n最终显示顺序:", [(r["local_id"], time.strftime('%H:%M:%S', time.localtime(r["create_time"]))) for r in check])
    con.close()

    # 写回
    safe = os.path.join(WORK, "_preorder_backup.db")
    shutil.copy2(LIVE, safe)
    enc = os.path.join(WORK, "_reorder.enc.db")
    wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, LIVE)
    v = os.path.join(WORK, "_reorder_check.db")
    wxdb.decrypt_db(LIVE, KEY, v)
    c2 = sqlite3.connect(v)
    print("写回 integrity:", c2.execute("pragma integrity_check").fetchone()[0])
    c2.close()
    for p in (v, enc):
        if os.path.exists(p):
            os.remove(p)
    print("原库另存:", safe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
