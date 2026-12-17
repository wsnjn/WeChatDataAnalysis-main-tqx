"""补全表情(47)和通话(50)消息的 XML 字段。

表情：<emoji md5 len type=1 fromusername tousername width height productid androidmd5 androidlen/>
通话：完整 <voipmsg>（msg/room_type/red_dot/roomid/roomkey/inviteid/msg_type/timestamp/identity/duration）
"""
import json
import os
import random
import re
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import wxdb
import zstandard

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIVE_MSG = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
WORK = os.path.join(HERE, "work")
ME = "wxid_a4gwmrninstg22"

VOIP = ('<voipmsg type="VoIPBubbleMsg"><VoIPBubbleMsg><msg><![CDATA[{label}]]></msg>'
        '<room_type>1</room_type><red_dot>false</red_dot><roomid>{roomid}</roomid>'
        '<roomkey>0</roomkey><inviteid>{inviteid}</inviteid><msg_type>100</msg_type>'
        '<timestamp>{ts_ms}</timestamp><identity><![CDATA[{identity}]]></identity>'
        '<duration>{sec}</duration><inviteid64>{ts_ms}</inviteid64></VoIPBubbleMsg></voipmsg>')

EMOJI = ('<msg><emoji md5="{md5}" type="1" len="{size}" width="{w}" height="{h}" '
         'fromusername="{f}" tousername="{t}" productid="" androidmd5="{md5}" androidlen="{size}"/>'
         '<gameext type="0" content="0"/></msg>')


def dec(b):
    raw = bytes(b) if isinstance(b, (bytes, bytearray)) else str(b).encode()
    if raw[:2] == b"\x28\xb5":
        try:
            return zstandard.ZstdDecompressor().decompress(raw, max_output_size=1 << 20).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
    return raw.decode("utf-8", "replace")


def main():
    wxid = sys.argv[1] if len(sys.argv) > 1 else "wxid_cbfswpuif47p12"
    cm = __import__("hashlib").md5(wxid.encode()).hexdigest()
    table = "Msg_" + cm
    plain = os.path.join(WORK, "_ec.db")
    info = wxdb.decrypt_db(LIVE_MSG, KEY, plain)
    con = sqlite3.connect(plain)
    con.row_factory = sqlite3.Row

    def nid(x):
        r = con.execute("select rowid from Name2Id where user_name=?", (x,)).fetchone()
        if r:
            return r[0]
        con.execute("insert into Name2Id(user_name) values (?)", (x,))
        return con.execute("select rowid from Name2Id where user_name=?", (x,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(wxid)

    # ---- 表情 ----
    rows = con.execute(f'select local_id, create_time, real_sender_id, message_content from "{table}" '
                       'where (local_type & 4294967295)=47').fetchall()
    e_fix = 0
    for r in rows:
        xml = dec(r["message_content"])
        m = re.search(r'md5="([0-9a-f]{32})"', xml)
        if not m:
            continue
        md5 = m.group(1)
        size = (re.search(r'len="(\d+)"', xml) or [None, "100000"])[1]
        w = (re.search(r'width="(\d+)"', xml) or [None, "0"])[1]
        h = (re.search(r'height="(\d+)"', xml) or [None, "0"])[1]
        is_me = (r["real_sender_id"] or me_id) == me_id
        f, t = (ME, wxid) if is_me else (wxid, ME)
        new = EMOJI.format(md5=md5, size=size, w=w, h=h, f=f, t=t)
        if new != xml:
            con.execute(f'update "{table}" set message_content=?, WCDB_CT_message_content=0 where local_id=?',
                        (new, r["local_id"]))
            e_fix += 1
    print(f"表情消息 {len(rows)} 条，重写 {e_fix} 条")

    # ---- 通话 ----
    rows = con.execute(f'select local_id, create_time, real_sender_id, message_content from "{table}" '
                       'where (local_type & 4294967295)=50').fetchall()
    c_fix = 0
    for r in rows:
        xml = dec(r["message_content"])
        sec = 0
        m = re.search(r'<duration>(\d+)</duration>', xml)
        if m:
            sec = int(m.group(1))
        else:
            mm = re.search(r'(\d{1,2}):(\d{2})', xml)
            if mm:
                sec = int(mm.group(1)) * 60 + int(mm.group(2))
        label = f"通话时长 {sec // 60:02d}:{sec % 60:02d}" if sec else "未接通"
        ts = int(r["create_time"] or time.time())
        new = VOIP.format(label=label, roomid=random.randrange(10**17, 10**18),
                          inviteid=random.randrange(10**9, 4 * 10**9),
                          identity=random.randrange(10**17, 10**18),
                          ts_ms=ts * 1000, sec=sec)
        con.execute(f'update "{table}" set message_content=?, WCDB_CT_message_content=0 where local_id=?',
                    (new, r["local_id"]))
        c_fix += 1
    print(f"通话消息 {len(rows)} 条，重写 {c_fix} 条")
    con.commit()
    con.close()

    enc = os.path.join(WORK, "_ec.enc.db")
    wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, LIVE_MSG)
    v = os.path.join(WORK, "_ec_v.db")
    wxdb.decrypt_db(LIVE_MSG, KEY, v)
    c = sqlite3.connect(v)
    print("integrity:", c.execute("pragma integrity_check").fetchone()[0])
    c.close()
    for p in (v, enc, plain):
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
