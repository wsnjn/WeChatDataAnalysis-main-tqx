"""Quick check: is the live message DB still the injected version, and has WeChat written to it?"""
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

msg = os.path.join(ACC, "message", "message_0.db")
print("live 文件:", os.path.getsize(msg), "字节, 修改时间",
      datetime.fromtimestamp(os.path.getmtime(msg)).strftime("%H:%M:%S"))
print("WAL 存在:", os.path.exists(msg + "-wal"), "| SHM:", os.path.exists(msg + "-shm"))

tmp = os.path.join(tempfile.gettempdir(), "chk_live.db")
wxdb.decrypt_db(msg, KEY, tmp)
con = sqlite3.connect(tmp)
n = con.execute(f'select count(*) from "{TABLE}"').fetchone()[0]
last = con.execute(f'select create_time, message_content from "{TABLE}" order by sort_seq desc limit 1').fetchone()
print("沐森消息条数:", n)
print("最后一条:", datetime.fromtimestamp(last[0]).strftime("%H:%M:%S"), last[1])
con.close()
os.remove(tmp)
