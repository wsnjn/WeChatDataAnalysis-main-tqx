"""找出所有语音通话消息，dump 完整 XML，看时长/日期存在哪。"""
import hashlib
import os
import sqlite3
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

KEY = "2c8f795a50d94a6e859c8588692cb0b7ef509f0f551f434fa1ecf8a887b1fc32"
ACC = r"D:\xwechat_files\wxid_a4gwmrninstg22_e12f\db_storage"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    tmp = os.path.join(tempfile.gettempdir(), "voip.db")
    info = wxdb.decrypt_db(os.path.join(ACC, "message", "message_0.db"), KEY, tmp)
    print(f"解密 {info['pages']} 页 / WAL {info['frames'] if 'frames' in info else info['wal_frames']} 帧")
    con = sqlite3.connect(tmp)
    con.row_factory = sqlite3.Row
    id2name = dict(con.execute("select rowid, user_name from Name2Id").fetchall())
    tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")]
    found = 0
    for t in tables:
        rows = con.execute(
            f'select local_id, local_type, create_time, real_sender_id, status, substring(message_content,1,1200) c '
            f'from "{t}" where local_type in (50, 10001) or local_type & 4294967295 = 50').fetchall()
        for r in rows:
            found += 1
            who = id2name.get(r["real_sender_id"], "?")
            print(f"\n--- 会话 {t[4:12]} local_id={r['local_id']} type={r['local_type']} "
                  f"{datetime.fromtimestamp(r['create_time'])} sender={who} status={r['status']}")
            print(r["c"][:900])
    print(f"\n共找到 {found} 条通话类消息")
    con.close()
    os.remove(tmp)


if __name__ == "__main__":
    main()
