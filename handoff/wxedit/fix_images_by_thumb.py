"""把会话里的图片消息统一指向「缩略图完好」的图片文件。

判据：_t.dat 解密后必须是完整 JPEG（FFD8 开头、FFD9 结尾）。
用法：python fix_images_by_thumb.py <wxid> [<wxid> ...]
"""
import binascii
import glob
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import sys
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
IMG_KEY = "f38219834c241606"
AESKEY_HEX = binascii.hexlify(IMG_KEY.encode()).decode()
ATTACH = os.path.join(ACC_DIR, "msg", "attach")


def varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | 0x80]) if n else bytes([b])
        if not n:
            return out


def packed(sender, recv, fid):
    p = b'" ' + fid.encode()
    return b"\x08" + varint(sender) + b"\x10" + varint(recv) + b"\x1a" + varint(len(p)) + p


def good_library():
    """返回缩略图完好、主图可解的 (file_id, dir, md5, size) 列表。"""
    good, seen = [], set()
    for f in glob.glob(os.path.join(ATTACH, "*", "*", "Img", "*.dat")):
        stem = os.path.basename(f)[:-4]
        if stem.endswith("_t") or stem.endswith("_h") or stem in seen:
            continue
        t = os.path.join(os.path.dirname(f), stem + "_t.dat")
        if not os.path.exists(t):
            continue
        try:
            main = lib.decrypt_dat(f, IMG_KEY, None)
            th = lib.decrypt_dat(t, IMG_KEY, None)
        except Exception:  # noqa: BLE001
            continue
        if not (main[:4] == b"wxgf" or main[:3] == b"\xff\xd8\xff" or main[:4] == b"\x89PNG"):
            continue
        if not (th[:3] == b"\xff\xd8\xff" and th[-2:] == b"\xff\xd9"):
            continue
        good.append({"fid": stem, "dir": os.path.dirname(f),
                     "md5": hashlib.md5(main).hexdigest(), "size": len(main)})
        seen.add(stem)
    return good


def img_xml(md5, size, ts):
    return (f'<?xml version="1.0"?><msg><img filekey="{ME}_7_{ts}" aeskey="{AESKEY_HEX}" '
            f'encryver="1" cdnthumbaeskey="{AESKEY_HEX}" cdnthumburl="" cdnthumblength="0" '
            f'cdnthumbheight="0" cdnthumbwidth="0" cdnmidimgurl="" cdnbigimgurl="" '
            f'length="{size}" hdlength="{size}" hevc_mid_size="{size}" md5="{md5}" '
            f'originsourcemd5="{md5}" uploadcontinuecount="0" imgsourceurl="">'
            f'<imgdataitems></imgdataitems><imgdatasize>0</imgdatasize></msg>')


def main():
    targets = sys.argv[1:] or ["wxid_cbfswpuif47p12", "wxid_mneln9w9075322"]
    good = good_library()
    print(f"缩略图完好的图片 {len(good)} 张")
    if not good:
        return 1

    mp = os.path.join(WORK, "_th_msg.db")
    rp = os.path.join(WORK, "_th_res.db")
    wxdb.decrypt_db(LIVE_MSG, KEY, mp)
    wxdb.decrypt_db(LIVE_RES, KEY, rp)
    con = sqlite3.connect(mp)
    con.row_factory = sqlite3.Row
    rdb = sqlite3.connect(rp)

    def nid(x):
        r = con.execute("select rowid from Name2Id where user_name=?", (x,)).fetchone()
        if r:
            return r[0]
        con.execute("insert into Name2Id(user_name) values (?)", (x,))
        return con.execute("select rowid from Name2Id where user_name=?", (x,)).fetchone()[0]

    me_id = nid(ME)
    total = 0
    k = 0
    for wxid in targets:
        cm = hashlib.md5(wxid.encode()).hexdigest()
        table = "Msg_" + cm
        if not con.execute("select name from sqlite_master where name=?", (table,)).fetchone():
            print(f"  {wxid} 无消息表")
            continue
        peer_id = nid(wxid)
        chat = rdb.execute("select rowid from ChatName2Id where user_name=?", (wxid,)).fetchone()
        if not chat:
            continue
        chat_id = chat[0]
        rows = con.execute(f'select local_id, create_time from "{table}" '
                           'where (local_type & 4294967295)=3 order by sort_seq').fetchall()
        fixed = 0
        for r in rows:
            lid, ts = r["local_id"], r["create_time"]
            g = good[k % len(good)]
            k += 1
            ym = time.strftime("%Y-%m", time.localtime(ts))
            dst_dir = os.path.join(ATTACH, cm, ym, "Img")
            os.makedirs(dst_dir, exist_ok=True)
            for suffix in ("", "_t"):
                src = os.path.join(g["dir"], g["fid"] + suffix + ".dat")
                dst = os.path.join(dst_dir, g["fid"] + suffix + ".dat")
                if os.path.exists(src) and not os.path.exists(dst):
                    shutil.copy2(src, dst)
            con.execute(f'update "{table}" set message_content=?, WCDB_CT_message_content=0, '
                        'packed_info_data=? where local_id=?',
                        (img_xml(g["md5"], g["size"], ts), packed(me_id, peer_id, g["fid"]), lid))
            info = rdb.execute("select message_id from MessageResourceInfo where chat_id=? and "
                               "message_local_id=?", (chat_id, lid)).fetchone()
            if info:
                mid = info[0]
            else:
                mid = rdb.execute("insert into MessageResourceInfo(message_id, chat_id, sender_id, "
                                  "message_local_type, message_create_time, message_local_id, message_svr_id, "
                                  "message_origin_source, packed_info) values (NULL,?,?,3,?,?,?,1,NULL)",
                                  (chat_id, me_id, ts, lid,
                                   random.randrange(4 * 10**18, 9 * 10**18))).lastrowid
            for typ, path in ((131073, os.path.join(dst_dir, g["fid"] + ".dat")),
                              (262145, os.path.join(dst_dir, g["fid"] + "_t.dat"))):
                sz = os.path.getsize(path) if os.path.exists(path) else 0
                got = rdb.execute("select resource_id from MessageResourceDetail "
                                  "where message_id=? and type=?", (mid, typ)).fetchone()
                if sz > 0:
                    if got:
                        rdb.execute("update MessageResourceDetail set size=?, status=1 where resource_id=?",
                                    (sz, got[0]))
                    else:
                        rdb.execute("insert into MessageResourceDetail(resource_id,message_id,type,size,"
                                    "create_time,access_time,status,data_index,packed_info) "
                                    "values (NULL,?,?,?,?,?,1,0,NULL)", (mid, typ, sz, ts, ts))
                elif got:
                    rdb.execute("update MessageResourceDetail set size=0,status=0 where resource_id=?", (got[0],))
            fixed += 1
        print(f"  {wxid}: 重指 {fixed} 条")
        total += fixed
    con.commit()
    con.close()
    rdb.execute("reindex")
    rdb.commit()
    rdb.close()
    print("共处理", total, "条")

    for tag, plain, live in (("msg", mp, LIVE_MSG), ("res", rp, LIVE_RES)):
        info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_s.db"))
        enc = os.path.join(WORK, f"_th_{tag}.enc.db")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
