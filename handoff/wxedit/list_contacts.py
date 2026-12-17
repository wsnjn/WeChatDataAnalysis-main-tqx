"""List contacts (and resolved session names) of the new account, and locate a nickname."""
import os
import sqlite3
import sys

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

KEY = "d1ba82905a8b4d1eac25fb74a51a641233535f1a10d94798a45eb6ced8283312"
ACC = r"D:\xwechat_files\wxid_z4835krqa8pq12_b0b3\db_storage"
OUT = r"D:\weflow\exports\decrypted_z4835"
WANT = sys.argv[1] if len(sys.argv) > 1 else "沐森"


def dec(rel, name):
    src = os.path.join(ACC, *rel.split("/"))
    dst = os.path.join(OUT, name)
    if not os.path.exists(dst):
        wxdb.decrypt_db(src, KEY, dst)
        wxdb.compact_plain(dst)
    return dst


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    con_path = dec("contact/contact.db", "contact_contact.db")
    con = sqlite3.connect(con_path)
    print("== contact 表 ==")
    rows = con.execute("select username, remark, nick_name, alias from contact order by username").fetchall()
    print(f"共 {len(rows)} 条")
    for u, remark, nick, alias in rows:
        print(f"  {u:34} remark={remark!r:12} nick={nick!r:16} alias={alias!r}")
    print("\n== stranger 表 ==")
    try:
        srows = con.execute("select username, remark, nick_name from stranger").fetchall()
        print(f"共 {len(srows)} 条")
        for u, remark, nick in srows:
            short = u[:24] + "..." if len(u) > 27 else u
            print(f"  {short:28} remark={remark!r:10} nick={nick!r}")
    except sqlite3.Error as exc:
        print("  err", exc)
    print(f"\n== 搜索 {WANT!r} ==")
    for t in ("contact", "stranger"):
        for u, remark, nick in con.execute(f"select username, remark, nick_name from {t}"):
            if WANT and WANT in ((remark or "") + (nick or "") + (u or "")):
                print(f"  [{t}] {u}  remark={remark!r} nick={nick!r}")
    con.close()

    ses_path = dec("session/session.db", "session_session.db")
    ses = sqlite3.connect(ses_path)
    print("\n== 会话列表（19 个）==")
    names = {}
    try:
        for u, remark, nick in sqlite3.connect(con_path).execute("select username, remark, nick_name from contact"):
            names[u] = remark or nick or ""
        for u, remark, nick in sqlite3.connect(con_path).execute("select username, remark, nick_name from stranger"):
            names.setdefault(u, remark or nick or "")
    except sqlite3.Error:
        pass
    for u, ts, summary, typ in ses.execute(
            "select username, last_timestamp, summary, type from SessionTable order by username"):
        print(f"  {u:38} 名字={names.get(u,'')!r:14} ts={ts} type={typ} summary={str(summary)[:30]!r}")
    ses.close()


if __name__ == "__main__":
    main()
