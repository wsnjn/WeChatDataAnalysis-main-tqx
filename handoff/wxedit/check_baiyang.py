"""Show the current state of the 白杨 (wxid_9115vchc3b2v22) chat in the live DB."""
import os
import sqlite3
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

KEY = "d1ba82905a8b4d1eac25fb74a51a641233535f1a10d94798a45eb6ced8283312"
ACC = r"D:\xwechat_files\wxid_z4835krqa8pq12_b0b3\db_storage"
PEER = "wxid_9115vchc3b2v22"          # 白杨
TABLE = "Msg_308b74064b0f0ea08ebaa390e57a123e"
SELF = "wxid_z4835krqa8pq12"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    tmp = os.path.join(tempfile.gettempdir(), "baiyang.db")
    info = wxdb.decrypt_db(os.path.join(ACC, "message", "message_0.db"), KEY, tmp)
    con = sqlite3.connect(tmp)
    ids = {r[0]: r[1] for r in con.execute("select rowid, user_name from Name2Id")}
    print(f"解密 {info['pages']} 页，合并 WAL {info['wal_frames']} 帧；integrity:",
          con.execute("pragma integrity_check").fetchone()[0])
    rows = con.execute(f'select local_id, real_sender_id, create_time, local_type, status, message_content '
                       f'from "{TABLE}" order by sort_seq').fetchall()
    print(f"\n白杨（{PEER}）会话共 {len(rows)} 条：")
    for r in rows:
        who = "我" if ids.get(r[1]) == SELF else "白杨"
        txt = r[5] if isinstance(r[5], str) else bytes(r[5] or b"").decode("utf-8", "replace")
        print(f"  {r[0]:2} {datetime.fromtimestamp(r[2]):%m-%d %H:%M:%S} {who:2} type={r[3]} status={r[4]}  {txt}")
    con.close()
    os.remove(tmp)

    tmp2 = os.path.join(tempfile.gettempdir(), "baiyang_ses.db")
    wxdb.decrypt_db(os.path.join(ACC, "session", "session.db"), KEY, tmp2)
    s = sqlite3.connect(tmp2)
    row = s.execute("select summary, last_timestamp, last_msg_locald_id from SessionTable where username=?",
                    (PEER,)).fetchone()
    print("\n会话摘要:", row)
    s.close()
    os.remove(tmp2)


if __name__ == "__main__":
    main()
