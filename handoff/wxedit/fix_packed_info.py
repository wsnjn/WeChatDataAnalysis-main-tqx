"""给多肉 60 条图片消息补 packed_info_data 的 field3（图片文件名），并把文件按该名落位。"""
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import library as lib
import wxdb

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIVE = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
WORK = os.path.join(HERE, "work")

ME = "wxid_a4gwmrninstg22"
PEER = "wxid_cbfswpuif47p12"
CHAT_MD5 = hashlib.md5(PEER.encode()).hexdigest()
TABLE = "Msg_" + CHAT_MD5
IMG_DIR = os.path.join(ACC_DIR, "msg", "attach", CHAT_MD5, "2026-11", "Img")
IMG_KEY = "f38219834c241606"


def varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | 0x80]) if n else bytes([b])
        if not n:
            return out


def packed(sender, recv, file_id):
    payload = b'" ' + file_id.encode()
    return b"\x08" + varint(sender) + b"\x10" + varint(recv) + b"\x1a" + varint(len(payload)) + payload


def collect():
    """(file_id, md5, size, main_path, thumb_path)"""
    out, seen = [], set()
    for d in glob.glob(os.path.join(ACC_DIR, "msg", "attach", "*", "2026-*", "Img")):
        for f in glob.glob(os.path.join(d, "*.dat")):
            fid = os.path.basename(f)[:-4]
            if fid.endswith("_t") or fid.endswith("_h") or fid in seen:
                continue
            try:
                raw = lib.decrypt_dat(f, IMG_KEY, None)
            except Exception:  # noqa: BLE001
                continue
            if raw[:3] != b"\xff\xd8\xff" and raw[:4] != b"\x89PNG" and raw[:4] != b"wxgf":
                continue
            t = os.path.join(d, fid + "_t.dat")
            out.append((fid, hashlib.md5(raw).hexdigest(), len(raw), f, t if os.path.exists(t) else ""))
            seen.add(fid)
    return out


def main():
    srcs = collect()
    print(f"源图 {len(srcs)} 张:", [s[0][:10] for s in srcs])
    if not srcs:
        return 1
    os.makedirs(IMG_DIR, exist_ok=True)

    plain = os.path.join(WORK, "_pi.db")
    info = wxdb.decrypt_db(LIVE, KEY, plain)
    con = sqlite3.connect(plain)

    def nid(wxid):
        r = con.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()
        if r:
            return r[0]
        con.execute("insert into Name2Id(user_name) values (?)", (wxid,))
        return con.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(PEER)
    rows = con.execute(f'select local_id, real_sender_id from "{TABLE}" '
                       'where (local_type & 4294967295)=3 order by sort_seq').fetchall()
    print(f"待处理 {len(rows)} 条")

    for i, (lid, rsid) in enumerate(rows):
        fid, md5, size, main_path, thumb_path = srcs[i % len(srcs)]
        dst = os.path.join(IMG_DIR, fid + ".dat")
        if not os.path.exists(dst):
            shutil.copy2(main_path, dst)
        if thumb_path:
            dt = os.path.join(IMG_DIR, fid + "_t.dat")
            if not os.path.exists(dt):
                shutil.copy2(thumb_path, dt)
        sender = me_id if (rsid or me_id) == me_id else me_id
        packed_blob = packed(sender, peer_id if sender == me_id else me_id, fid)
        con.execute(f'update "{TABLE}" set packed_info_data=? where local_id=?', (packed_blob, lid))
        # XML 里的 md5/length 必须和这个文件一致
        row = con.execute(f'select create_time, message_content from "{TABLE}" where local_id=?', (lid,)).fetchone()
        ts0 = row[0]
        old = row[1]
        old = old.decode('utf-8','replace') if isinstance(old,(bytes,bytearray)) else str(old)
        import re as _re
        new_xml = _re.sub(r'md5="[0-9a-f]{32}"', f'md5="{md5}"', old)
        new_xml = _re.sub(r'originsourcemd5="[0-9a-f]{32}"', f'originsourcemd5="{md5}"', new_xml)
        new_xml = _re.sub(r' length="\d+"', f' length="{size}"', new_xml, count=1)
        new_xml = _re.sub(r'hdlength="\d+"', f'hdlength="{size}"', new_xml)
        con.execute(f'update "{TABLE}" set message_content=?, WCDB_CT_message_content=0 where local_id=?', (new_xml, lid))
    con.commit()
    con.close()
    print("packed_info 已更新")

    enc = os.path.join(WORK, "_pi.enc.db")
    wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, LIVE)
    v = os.path.join(WORK, "_piv.db")
    wxdb.decrypt_db(LIVE, KEY, v)
    c2 = sqlite3.connect(v)
    print("integrity:", c2.execute("pragma integrity_check").fetchone()[0])
    c2.close()
    for p in (v, enc, plain):
        if os.path.exists(p):
            os.remove(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
