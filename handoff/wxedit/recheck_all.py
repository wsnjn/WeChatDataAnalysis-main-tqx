"""Full re-check of the live account: sessions, per-chat message counts, and the two injected chats."""
import hashlib
import os
import sqlite3
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

KEY = "d1ba82905a8b4d1eac25fb74a51a641233535f1a10d94798a45eb6ced8283312"
ACC = r"D:\xwechat_files\wxid_z4835krqa8pq12_b0b3\db_storage"
SELF = "wxid_z4835krqa8pq12"
PEERS = {"wxid_8jj8x43nycie22": "沐森", "wxid_9115vchc3b2v22": "白杨"}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    msg = os.path.join(ACC, "message", "message_0.db")
    ses = os.path.join(ACC, "session", "session.db")
    now = datetime.now().strftime("%H:%M:%S")
    print(f"检测时间 {now}")
    for p in (msg, ses):
        wal = os.path.getsize(p + "-wal") if os.path.exists(p + "-wal") else 0
        print(f"  {os.path.basename(p):14} {os.path.getsize(p):>7} B  mtime "
              f"{datetime.fromtimestamp(os.path.getmtime(p)):%H:%M:%S}  WAL {wal} B")

    tmp = os.path.join(tempfile.gettempdir(), "rc_msg.db")
    info = wxdb.decrypt_db(msg, KEY, tmp)
    con = sqlite3.connect(tmp)
    print(f"\n解密 {info['pages']} 页 / WAL {info['wal_frames']} 帧；integrity:",
          con.execute("pragma integrity_check").fetchone()[0])
    ids = {r[0]: r[1] for r in con.execute("select rowid, user_name from Name2Id")}
    tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")]
    print(f"\n消息表 {len(tables)} 个：")
    for t in tables:
        h = t[4:]
        peer = next((u for u in list(PEERS) + [""] if hashlib.md5(u.encode()).hexdigest() == h), "")
        n = con.execute(f'select count(*) from "{t}"').fetchone()[0]
        name = PEERS.get(peer, peer or "(未知会话)")
        print(f"  {name:6} {peer:26} {n:3} 条")
        if peer:
            for r in con.execute(f'select local_id, real_sender_id, create_time, status, message_content '
                                 f'from "{t}" order by sort_seq'):
                who = "我" if ids.get(r[1]) == SELF else name
                txt = r[4] if isinstance(r[4], str) else bytes(r[4] or b"").decode("utf-8", "replace")
                print(f"      {r[0]:2} {datetime.fromtimestamp(r[2]):%H:%M:%S} {who:2} s={r[3]}  {txt[:36]}")
    con.close()
    os.remove(tmp)

    tmp2 = os.path.join(tempfile.gettempdir(), "rc_ses.db")
    wxdb.decrypt_db(ses, KEY, tmp2)
    s = sqlite3.connect(tmp2)
    print("\n会话表：")
    for u, summ, ts, lid, sort in s.execute(
            "select username, summary, last_timestamp, last_msg_locald_id, sort_timestamp "
            "from SessionTable order by sort_timestamp desc"):
        label = PEERS.get(u, u)
        print(f"  {label:28} sort={sort:<12} last={ts:<12} lid={lid:<3} summary={str(summ)[:26]!r}")
    s.close()
    os.remove(tmp2)


if __name__ == "__main__":
    main()
