"""修复苏智垚会话：#19/#20 被 11-23 消息覆盖，把两条挪到末尾并补回 11-21 开场。"""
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
from make_gu_chat import pickle_packed

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
DATA = CFG.get("data_dir", r"D:\xwechat_files")
DB = os.path.join(DATA, ACC, "db_storage", "message", "message_0.db")
WORK = os.path.join(HERE, "work")
BACKUP = os.path.join(HERE, "backups")

TABLE = "Msg_9ce08841730a8d49d03b987628b1f893"   # 苏智垚 11.18
PEER = "wxid_qeek0264ir1m22"
ME = "wxid_a4gwmrninstg22"

# 补回 11-21 早上开场（原被覆盖的两条）
FILL = [
    ("2026-11-21 17:18:05", "me", "醒了没 今天正常播吗"),
    ("2026-11-21 17:19:12", "him", "刚醒 正常播"),
]


def ts(s):
    from datetime import datetime
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timestamp())


def main():
    plain = os.path.join(WORK, "_repair_su.db")
    wxdb.decrypt_db(DB, KEY, plain)
    con = sqlite3.connect(plain)
    con.row_factory = sqlite3.Row

    def nid(wxid):
        row = con.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()
        if row:
            return row[0]
        con.execute("insert into Name2Id(user_name) values (?)", (wxid,))
        return con.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(PEER)

    print("--- 修复前 ---")
    for lid in (18, 19, 20, 21, 80):
        r = con.execute(f'select local_id, create_time, substr(message_content,1,24) b from "{TABLE}" '
                        f'where local_id=?', (lid,)).fetchone()
        print(f"  #{lid}: {r['b'] if r else '空'}")

    # 1) 把 11-23 的两条挪到 81 / 82
    moved = []
    for old, new in ((19, 81), (20, 82)):
        r = con.execute(f'select * from "{TABLE}" where local_id=?', (old,)).fetchone()
        if not r:
            print(f"  #{old} 不存在，跳过")
            continue
        moved.append((new, dict(r)))
    if moved:
        for new, row in moved:
            con.execute(f'delete from "{TABLE}" where local_id=?', (new,))
        for new, row in moved:
            row = dict(row)
            row["local_id"] = new
            row["sort_seq"] = row["create_time"] * 1000 + new
            cols = ",".join(row.keys())
            con.execute(f'insert into "{TABLE}"({cols}) values ({",".join("?"*len(row))})',
                        list(row.values()))
        print("  已把 11-23 两条挪到 id 81/82")

    # 2) 补回 11-21 开场两条
    for when, who, text in FILL:
        t = ts(when)
        is_me = who == "me"
        sender, recv = (me_id, peer_id) if is_me else (peer_id, me_id)
        lid = 19 if who == "me" else 20
        con.execute(f'delete from "{TABLE}" where local_id=?', (lid,))
        con.execute(
            f'insert into "{TABLE}"(local_id, server_id, local_type, sort_seq, real_sender_id, '
            'create_time, status, upload_status, download_status, server_seq, origin_source, source, '
            'message_content, compress_content, packed_info_data, WCDB_CT_message_content, '
            'WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (lid, random.randrange(4 * 10**18, 9 * 10**18), 1, t * 1000 + lid, sender, t,
             2 if is_me else 3, 0, 0, 0, 1 if is_me else 2,
             "<msgsource><alnode><fr>1</fr></alnode></msgsource>", text, "",
             pickle_packed(sender, recv), 0, 0))
    print("  已补回 11-21 开场两条（#19 我 / #20 她）")

    con.commit()
    print("--- 修复后（按 sort_seq）---")
    rows = con.execute(f'select local_id, create_time, substr(message_content,1,26) b from "{TABLE}" '
                       'order by sort_seq').fetchall()
    print("  总条数:", len(rows))
    for r in rows[:4]:
        print(f"  #{r['local_id']:>3} {time.strftime('%m-%d %H:%M', time.localtime(r['create_time']))} {r['b']}")
    print("  ...")
    for r in rows[-3:]:
        print(f"  #{r['local_id']:>3} {time.strftime('%m-%d %H:%M', time.localtime(r['create_time']))} {r['b']}")
    con.close()

    # 3) 备份 + 写回
    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = os.path.join(BACKUP, f"repair-su-{stamp}", "message")
    os.makedirs(root, exist_ok=True)
    wxdb.backup_files(DB, root)
    info = wxdb.decrypt_db(DB, KEY, os.path.join(WORK, "_su_salt.db"))
    enc = os.path.join(WORK, "_repair_su.enc.db")
    wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, DB)
    chk = os.path.join(WORK, "_su_chk.db")
    wxdb.decrypt_db(DB, KEY, chk)
    c2 = sqlite3.connect(chk)
    print("写回 integrity:", c2.execute("pragma integrity_check").fetchone()[0],
          " 条数:", c2.execute(f'select count(*) from "{TABLE}"').fetchone()[0])
    c2.close()
    for p in (chk, enc, os.path.join(WORK, "_su_salt.db")):
        if os.path.exists(p):
            os.remove(p)
    print("备份:", root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
