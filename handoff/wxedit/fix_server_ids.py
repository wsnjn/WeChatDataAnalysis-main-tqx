"""给所有 server_id=0 的合成消息补一个唯一、随时间递增的 server_id。

微信手机端「聊天记录迁移」按 server_id 认消息，0 会被当成未同步消息丢掉。
"""
import json
import os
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
ACC = CFG.get("account") or "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
DATA = CFG.get("data_dir", r"D:\xwechat_files")
DB = os.path.join(DATA, ACC, "db_storage", "message", "message_0.db")
WORK = os.path.join(HERE, "work")
BACKUP = os.path.join(HERE, "backups")

BASE = 1_790_000_000_000_000_000     # 1.79e18，落在真实 server_id 的量级里
EPOCH = 1_744_000_000                # 2025-04 左右，保证偏移为正


def main():
    plain = os.path.join(WORK, "_fixsid.db")
    wxdb.decrypt_db(DB, KEY, plain)
    con = sqlite3.connect(plain)
    con.row_factory = sqlite3.Row

    tables = [r[0] for r in con.execute(
        "select name from sqlite_master where type='table' and name like 'Msg_%'")]
    total = 0
    changed_tables = []
    for t in tables:
        rows = con.execute(f'select local_id, create_time from "{t}" where server_id=0 or server_id is null '
                           'order by sort_seq').fetchall()
        if not rows:
            continue
        for r in rows:
            ct = int(r["create_time"] or 0)
            sid = BASE + max(0, ct - EPOCH) * 1_000_000 + (int(r["local_id"]) % 1_000_000)
            con.execute(f'update "{t}" set server_id=? where local_id=?', (sid, r["local_id"]))
            total += 1
        changed_tables.append((t, len(rows)))
    con.commit()
    print(f"共修复 {total} 条，涉及 {len(changed_tables)} 个会话")
    for t, n in changed_tables:
        print(f"  {t[:28]}… {n} 条")

    # 抽查
    chk = con.execute("select local_id, server_id from Msg_9ce08841730a8d49d03b987628b1f893 "
                      "where local_id between 21 and 26 order by local_id").fetchall()
    print("抽查苏智垚 #21-#26:", [(r[0], r[1]) for r in chk])
    dup = 0
    for t in tables:
        d = con.execute(f'select count(*) from (select server_id from "{t}" group by server_id having count(*)>1)').fetchone()[0]
        dup += d
    print("修复后重复 server_id 组数:", dup)
    con.close()

    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = os.path.join(BACKUP, f"fixsid-{stamp}", "message")
    os.makedirs(root, exist_ok=True)
    wxdb.backup_files(DB, root)
    info = wxdb.decrypt_db(DB, KEY, os.path.join(WORK, "_sid_salt.db"))
    enc = os.path.join(WORK, "_fixsid.enc.db")
    wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, DB)
    v = os.path.join(WORK, "_sid_chk.db")
    wxdb.decrypt_db(DB, KEY, v)
    c2 = sqlite3.connect(v)
    print("写回 integrity:", c2.execute("pragma integrity_check").fetchone()[0])
    c2.close()
    for p in (v, enc, os.path.join(WORK, "_sid_salt.db")):
        if os.path.exists(p):
            os.remove(p)
    print("备份:", root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
