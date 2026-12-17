"""Inspect the odd message (local_id 7) in 白杨's chat: type, encoding, compressed payload."""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

KEY = "d1ba82905a8b4d1eac25fb74a51a641233535f1a10d94798a45eb6ced8283312"
ACC = r"D:\xwechat_files\wxid_z4835krqa8pq12_b0b3\db_storage"
TABLE = "Msg_308b74064b0f0ea08ebaa390e57a123e"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    tmp = os.path.join(tempfile.gettempdir(), "odd.db")
    wxdb.decrypt_db(os.path.join(ACC, "message", "message_0.db"), KEY, tmp)
    con = sqlite3.connect(tmp)
    for r in con.execute(f'select local_id, local_type, status, typeof(message_content), message_content, '
                         f'compress_content, WCDB_CT_message_content from "{TABLE}" order by local_id'):
        content = r[4]
        info = ""
        if isinstance(content, (bytes, bytearray)):
            info = f"<blob {len(content)}B head={bytes(content)[:24].hex()}>"
        else:
            info = repr(str(content)[:60])
        comp = r[5]
        comp_info = f"<comp {len(comp)}B>" if isinstance(comp, (bytes, bytearray)) and comp else repr(comp)
        print(f"id={r[0]:2} type={r[1]:<5} status={r[2]} typeof={r[3]:<4} CT={r[6]} compress={comp_info}  {info}")
    con.close()
    os.remove(tmp)


if __name__ == "__main__":
    main()
