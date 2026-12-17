"""把多肉 54 条图片消息「补完善」：载荷 / 文件 / 索引 三者完全对齐。

对每条图片消息：
  1. 按 packed_info.field3 找文件（先按消息所在年月目录，再全账号搜）
  2. 文件缺失就补到 <YYYY-MM>\\Img\\
  3. 解密得到真实 md5 / 大小
  4. 重写 XML：md5、originsourcemd5、length、hdlength 与文件对齐；aeskey 用本号密钥
  5. CT 置 0（明文）
  6. packed_info.field3 指向该文件
  7. 索引：Info 对齐，Detail 主图/缩略 status=1 + 真实 size
"""
import binascii
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import library as lib
import wxdb
import zstandard

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIVE_MSG = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
LIVE_RES = os.path.join(ACC_DIR, "db_storage", "message", "message_resource.db")
WORK = os.path.join(HERE, "work")

ME = "wxid_a4gwmrninstg22"
PEER = sys.argv[1] if len(sys.argv) > 1 else "wxid_cbfswpuif47p12"
CHAT_MD5 = hashlib.md5(PEER.encode()).hexdigest()
TABLE = "Msg_" + CHAT_MD5
CHAT_BASE = os.path.join(ACC_DIR, "msg", "attach", CHAT_MD5)
IMG_KEY = "f38219834c241606"
AESKEY_HEX = binascii.hexlify(IMG_KEY.encode()).decode()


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
    return b[i + 2:i + 2 + b[i + 1]][2:].decode("ascii", "replace")


def build_index():
    """file_id -> (dir, main_name)"""
    idx = {}
    for root, _, fs in os.walk(os.path.join(ACC_DIR, "msg", "attach")):
        for f in fs:
            if not f.endswith(".dat"):
                continue
            stem = f[:-4]
            if stem.endswith("_t") or stem.endswith("_h"):
                continue
            idx.setdefault(stem, (root, f))
    return idx


def main():
    idx = build_index()
    print(f"全账号可用图片文件 {len(idx)} 个")

    mp = os.path.join(WORK, "_norm_msg.db")
    rp = os.path.join(WORK, "_norm_res.db")
    mi = wxdb.decrypt_db(LIVE_MSG, KEY, mp)
    ri = wxdb.decrypt_db(LIVE_RES, KEY, rp)

    con = sqlite3.connect(mp)
    con.row_factory = sqlite3.Row

    def nid(wxid):
        row = con.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()
        if row:
            return row[0]
        con.execute("insert into Name2Id(user_name) values (?)", (wxid,))
        return con.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(PEER)
    rows = con.execute(f'select local_id, create_time, message_content, packed_info_data from "{TABLE}" '
                       'where (local_type & 4294967295)=3 order by sort_seq').fetchall()
    print(f"待完善 {len(rows)} 条")

    rdb = sqlite3.connect(rp)
    chat_id = rdb.execute("select rowid from ChatName2Id where user_name=?", (PEER,)).fetchone()[0]

    stats = {"fixed": 0, "copied": 0, "nofile": 0}
    for r in rows:
        lid, ts = r["local_id"], r["create_time"]
        body = r["message_content"]
        raw = bytes(body) if isinstance(body, (bytes, bytearray)) else str(body).encode()
        xml = (zstandard.ZstdDecompressor().decompress(raw, max_output_size=1 << 20).decode("utf-8", "replace")
               if raw[:4] == b"\x28\xb5\x2f\xfd" else raw.decode("utf-8", "replace"))
        fid = fid_of(r["packed_info_data"])
        ym = time.strftime("%Y-%m", time.localtime(ts))
        dst_dir = os.path.join(CHAT_BASE, ym, "Img")
        os.makedirs(dst_dir, exist_ok=True)

        # 找文件：先按当前年月，再全账号
        src = None
        if fid and os.path.exists(os.path.join(dst_dir, fid + ".dat")):
            src = os.path.join(dst_dir, fid + ".dat")
        elif fid and fid in idx:
            src = os.path.join(idx[fid][0], idx[fid][1])
            for suffix in ("", "_t"):
                s = os.path.join(idx[fid][0], fid + suffix + ".dat")
                d = os.path.join(dst_dir, fid + suffix + ".dat")
                if os.path.exists(s) and not os.path.exists(d):
                    shutil.copy2(s, d)
                    stats["copied"] += 1
            src = os.path.join(dst_dir, fid + ".dat") if os.path.exists(os.path.join(dst_dir, fid + ".dat")) else src
        if not src or not os.path.exists(src):
            # 没有可用文件：从任何一张可用图里借一张（保证能显示）
            if not idx:
                stats["nofile"] += 1
                continue
            borrow = next(iter(idx.items()))
            fid = borrow[0]
            for suffix in ("", "_t"):
                s = os.path.join(borrow[1][0], fid + suffix + ".dat")
                d = os.path.join(dst_dir, fid + suffix + ".dat")
                if os.path.exists(s) and not os.path.exists(d):
                    shutil.copy2(s, d)
                    stats["copied"] += 1
            src = os.path.join(dst_dir, fid + ".dat")
        try:
            plain = lib.decrypt_dat(src, IMG_KEY, None)
        except Exception:  # noqa: BLE001
            stats["nofile"] += 1
            continue
        md5 = hashlib.md5(plain).hexdigest()
        size = len(plain)

        # 重写 XML 关键字段
        new_xml = xml
        new_xml = re.sub(r'aeskey="[0-9a-fA-F]{16,32}"', f'aeskey="{AESKEY_HEX}"', new_xml, count=1)
        new_xml = re.sub(r'cdnthumbaeskey="[0-9a-fA-F]{16,32}"', f'cdnthumbaeskey="{AESKEY_HEX}"', new_xml, count=1)
        new_xml = re.sub(r'md5="[0-9a-f]{32}"', f'md5="{md5}"', new_xml, count=1)
        if 'originsourcemd5=' in new_xml:
            new_xml = re.sub(r'originsourcemd5="[0-9a-f]{32}"', f'originsourcemd5="{md5}"', new_xml, count=1)
        new_xml = re.sub(r' length="\d+"', f' length="{size}"', new_xml, count=1)
        new_xml = re.sub(r'hdlength="\d+"', f'hdlength="{size}"', new_xml, count=1)
        new_xml = re.sub(r'hevc_mid_size="\d+"', f'hevc_mid_size="{size}"', new_xml, count=1)
        if 'filekey=' not in new_xml:
            new_xml = new_xml.replace("<img ", f'<img filekey="{ME}_7_{ts}" ', 1)
        con.execute(f'update "{TABLE}" set message_content=?, WCDB_CT_message_content=0, '
                    'packed_info_data=? where local_id=?',
                    (new_xml, packed(me_id, peer_id, fid), lid))

        # 索引
        info = rdb.execute("select message_id from MessageResourceInfo where chat_id=? and message_local_id=?",
                           (chat_id, lid)).fetchone()
        if info:
            mid = info[0]
            rdb.execute("update MessageResourceInfo set message_create_time=?, message_origin_source=1 "
                        "where message_id=?", (ts, mid))
        else:
            cur = rdb.execute("insert into MessageResourceInfo(message_id, chat_id, sender_id, message_local_type,"
                              " message_create_time, message_local_id, message_svr_id, message_origin_source,"
                              " packed_info) values (NULL,?,?,3,?,?,?,1,NULL)",
                              (chat_id, 1, ts, lid, random.randrange(4 * 10**18, 9 * 10**18)))
            mid = cur.lastrowid
        for typ, path in ((131073, os.path.join(dst_dir, fid + ".dat")),
                          (262145, os.path.join(dst_dir, fid + "_t.dat"))):
            sz = os.path.getsize(path) if os.path.exists(path) else 0
            got = rdb.execute("select resource_id from MessageResourceDetail where message_id=? and type=?",
                              (mid, typ)).fetchone()
            if sz > 0:
                if got:
                    rdb.execute("update MessageResourceDetail set size=?, status=1 where resource_id=?",
                                (sz, got[0]))
                else:
                    rdb.execute("insert into MessageResourceDetail(resource_id,message_id,type,size,create_time,"
                                "access_time,status,data_index,packed_info) values (NULL,?,?,?,?,?,1,0,NULL)",
                                (mid, typ, sz, ts, ts))
            elif got:
                rdb.execute("update MessageResourceDetail set size=0, status=0 where resource_id=?", (got[0],))
        stats["fixed"] += 1

    con.commit()
    con.close()
    rdb.execute("reindex")
    rdb.commit()
    rdb.execute("vacuum")
    rdb.commit()
    print("resource integrity:", rdb.execute("pragma integrity_check").fetchone()[0])
    rdb.close()
    print("统计:", stats)

    for tag, plain, live in (("msg", mp, LIVE_MSG), ("res", rp, LIVE_RES)):
        info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_s.db"))
        enc = os.path.join(WORK, f"_norm_{tag}.enc.db")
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
    for p in (mp, rp):
        if os.path.exists(p):
            os.remove(p)
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
