"""对比真实「我方发出」与「对方发来」消息的全部字段，找出微信判断气泡左右的那一列。"""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

KEY = "2c8f795a50d94a6e859c8588692cb0b7ef509f0f551f434fa1ecf8a887b1fc32"
ACC = r"D:\xwechat_files\wxid_a4gwmrninstg22_e12f\db_storage"
SELF = "wxid_a4gwmrninstg22"


def show(row: dict, title: str) -> None:
    print(f"\n===== {title}")
    for k, v in row.items():
        if isinstance(v, bytes):
            print(f"  {k:26} <blob {len(v)}B> {v[:32].hex()}")
        elif isinstance(v, str) and len(v) > 70:
            print(f"  {k:26} {v[:70]!r}…")
        else:
            print(f"  {k:26} {v!r}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    tmp = os.path.join(tempfile.gettempdir(), "diffmsg.db")
    wxdb.decrypt_db(os.path.join(ACC, "message", "message_0.db"), KEY, tmp)
    con = sqlite3.connect(tmp)
    con.row_factory = sqlite3.Row
    id2name = dict(con.execute("select rowid, user_name from Name2Id").fetchall())
    print("Name2Id:", id2name)

    # 找一个小会话，取前两条一正一反
    tables = [r[0] for r in con.execute(
        "select name from sqlite_master where type='table' and name like 'Msg_%'")]
    picked = 0
    for t in tables:
        rows = con.execute(f'select * from "{t}" order by sort_seq limit 6').fetchall()
        if len(rows) < 4:
            continue
        mine = [r for r in rows if id2name.get(r["real_sender_id"]) == SELF and r["local_type"] == 1]
        theirs = [r for r in rows if id2name.get(r["real_sender_id"]) != SELF and r["local_type"] == 1]
        if mine and theirs:
            show(dict(mine[0]), f"我方发出  table={t[4:12]}")
            show(dict(theirs[0]), f"对方发来  table={t[4:12]}")
            # 差异列
            a, b = dict(mine[0]), dict(theirs[0])
            print("\n>>> 不一致的字段:")
            for k in a:
                if a[k] != b[k]:
                    print(f"    {k}: 我={a[k]!r}  对方={b[k]!r}")
            picked += 1
            if picked >= 2:
                break
    con.close()
    os.remove(tmp)


if __name__ == "__main__":
    main()
