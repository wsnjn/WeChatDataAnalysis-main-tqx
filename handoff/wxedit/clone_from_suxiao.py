"""用「苏小」里已被微信成功拉取的 4 条图片消息，克隆到多肉的 60 条。"""
import hashlib
import json
import os
import random
import shutil
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import wxdb

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIVE_MSG = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
LIVE_RES = os.path.join(ACC_DIR, "db_storage", "message", "message_resource.db")
WORK = os.path.join(HERE, "work")

SU_U = "wxid_mneln9w9075322"
PEER = "wxid_cbfswpuif47p12"
ME = "wxid_a4gwmrninstg22"
SU_T = "Msg_" + hashlib.md5(SU_U.encode()).hexdigest()
DST_T = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
SU_DIR = os.path.join(ACC_DIR, "msg", "attach", hashlib.md5(SU_U.encode()).hexdigest(), "2026-11", "Img")
DST_DIR = os.path.join(ACC_DIR, "msg", "attach", hashlib.md5(PEER.encode()).hexdigest(), "2026-11", "Img")


def varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | 0x80]) if n else bytes([b])
        if not n:
            return out


def packed(sender, recv, fid):
    payload = b'" ' + fid.encode()
    return b"\x08" + varint(sender) + b"\x10" + varint(recv) + b"\x1a" + varint(len(payload)) + payload


def fid_of(pi):
    b = bytes(pi) if pi else b""
    i = b.find(b"\x1a")
    if i <= 0:
        return None
    ln = b[i + 1]
    return b[i + 2:i + 2 + ln][2:].decode("ascii", "replace")


def main():
    mp = os.path.join(WORK, "_su2_msg.db")
    rp = os.path.join(WORK, "_su2_res.db")
    wxdb.decrypt_db(LIVE_MSG, KEY, mp)
    wxdb.decrypt_db(LIVE_RES, KEY, rp)

    m = sqlite3.connect(mp)
    m.row_factory = sqlite3.Row
    srcs = []
    for r in m.execute(f'select * from "{SU_T}" where (local_type & 4294967295)=3 order by sort_seq'):
        fid = fid_of(r["packed_info_data"])
        if not fid:
            continue
        raw = r["message_content"]
        content = raw if isinstance(raw, (bytes, bytearray)) else str(raw).encode("utf-8")
        src = r["source"]
        src = src if isinstance(src, (bytes, bytearray)) else (str(src).encode("utf-8") if src else b"")
        srcs.append({"fid": fid, "content": bytes(content),
                     "ct": r["WCDB_CT_message_content"], "source": src,
                     "ct_src": r["WCDB_CT_source"]})
    print("苏小可用源:", [s["fid"] for s in srcs])
    if not srcs:
        return 1

    def nid(wxid):
        row = m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()
        if row:
            return row[0]
        m.execute("insert into Name2Id(user_name) values (?)", (wxid,))
        return m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(PEER)
    os.makedirs(DST_DIR, exist_ok=True)
    # 源文件（有就带上）
    for s in srcs:
        for suffix in ("", "_t"):
            src = os.path.join(SU_DIR, s["fid"] + suffix + ".dat")
            dst = os.path.join(DST_DIR, s["fid"] + suffix + ".dat")
            if os.path.exists(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)

    rows = m.execute(f'select local_id from "{DST_T}" where (local_type & 4294967295)=3 order by sort_seq').fetchall()
    print(f"目标 {len(rows)} 条 → 循环 {len(srcs)} 种")
    for i, (lid,) in enumerate(rows):
        s = srcs[i % len(srcs)]
        m.execute(f'update "{DST_T}" set message_content=?, WCDB_CT_message_content=?, source=?, '
                  'WCDB_CT_source=?, packed_info_data=? where local_id=?',
                  (s["content"], s["ct"], s["source"], s["ct_src"],
                   packed(me_id, peer_id, s["fid"]), lid))
    m.commit()
    m.close()
    print("消息已克隆")

    for tag, plain, live in (("msg", mp, LIVE_MSG),):
        info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_s.db"))
        enc = os.path.join(WORK, f"_su2_{tag}.enc.db")
        wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
        wxdb.install_db(enc, live)
        v = os.path.join(WORK, "_v.db")
        wxdb.decrypt_db(live, KEY, v)
        c = sqlite3.connect(v)
        print(f"  {tag} integrity=", c.execute("pragma integrity_check").fetchone()[0])
        c.close()
        for p in (v, enc, os.path.join(WORK, "_s.db")):
            if os.path.exists(p):
                os.remove(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
