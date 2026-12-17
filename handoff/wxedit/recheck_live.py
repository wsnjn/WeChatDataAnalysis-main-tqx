"""Re-check after WeChat took over: list 沐森 chat as it exists now, including any WAL frames."""
import os
import sqlite3
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

KEY = "d1ba82905a8b4d1eac25fb74a51a641233535f1a10d94798a45eb6ced8283312"
ACC = r"D:\xwechat_files\wxid_z4835krqa8pq12_b0b3\db_storage"
TABLE = "Msg_713976151b37db79668941c7966ccd6e"
SELF = "wxid_z4835krqa8pq12"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    msg = os.path.join(ACC, "message", "message_0.db")
    ses = os.path.join(ACC, "session", "session.db")
    for p in (msg, ses):
        print(f"{os.path.basename(p)}: {os.path.getsize(p)} B, mtime "
              f"{datetime.fromtimestamp(os.path.getmtime(p)):%H:%M:%S}, "
              f"wal={os.path.getsize(p + '-wal') if os.path.exists(p + '-wal') else '-'}, "
              f"shm={'有' if os.path.exists(p + '-shm') else '无'}")

    tmp = os.path.join(tempfile.gettempdir(), "re_msg.db")
    info = wxdb.decrypt_db(msg, KEY, tmp)
    print(f"\n解密: {info['pages']} 页, 合并 WAL {info['wal_frames']} 帧")
    con = sqlite3.connect(tmp)
    print("integrity:", con.execute("pragma integrity_check").fetchone()[0])
    ids = {r[0]: r[1] for r in con.execute("select rowid, user_name from Name2Id")}
    tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")]
    print("Msg_ 表:", tables)
    if TABLE in tables:
        rows = con.execute(f'select local_id, real_sender_id, create_time, status, message_content '
                           f'from "{TABLE}" order by sort_seq').fetchall()
        print(f"\n沐森会话 {len(rows)} 条:")
        for r in rows:
            who = "我" if ids.get(r[1]) == SELF else "沐森"
            txt = r[4] if isinstance(r[4], str) else bytes(r[4] or b"").decode("utf-8", "replace")
            print(f"  {r[0]:2} {datetime.fromtimestamp(r[2]):%m-%d %H:%M:%S} {who:2} status={r[3]}  {txt[:40]}")
    else:
        print("沐森表不见了！")
    con.close()
    os.remove(tmp)

    tmp2 = os.path.join(tempfile.gettempdir(), "re_ses.db")
    wxdb.decrypt_db(ses, KEY, tmp2)
    s = sqlite3.connect(tmp2)
    row = s.execute("select summary, last_timestamp, last_msg_locald_id from SessionTable "
                    "where username='wxid_8jj8x43nycie22'").fetchone()
    print("\n会话摘要:", row)
    s.close()
    os.remove(tmp2)


if __name__ == "__main__":
    main()
