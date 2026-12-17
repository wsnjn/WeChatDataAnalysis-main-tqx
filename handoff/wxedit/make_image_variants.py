"""用现有可用缩略图生成大量「各不相同」的图片变体，并分配给会话里的图片消息。

解决两个问题：
  1. 好图池太小（只有 2~30 张）导致重复
  2. 缩略图损坏导致不显示
"""
import glob
import hashlib
import io
import json
import os
import random
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from PIL import Image, ImageEnhance

import library as lib
import wxdb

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
XOR = 0x56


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


def img_xml(md5, size, ts):
    aeshex = __import__("binascii").hexlify(IMG_KEY.encode()).decode()
    return (f'<?xml version="1.0"?><msg><img filekey="{ME}_7_{ts}" aeskey="{aeshex}" encryver="1" '
            f'cdnthumbaeskey="{aeshex}" cdnthumburl="" cdnthumblength="0" cdnthumbheight="0" '
            f'cdnthumbwidth="0" cdnmidimgurl="" cdnbigimgurl="" length="{size}" hdlength="{size}" '
            f'hevc_mid_size="{size}" md5="{md5}" originsourcemd5="{md5}" uploadcontinuecount="0" '
            f'imgsourceurl=""><imgdataitems></imgdataitems><imgdatasize>0</imgdatasize></msg>')


def collect_thumbs():
    """收集所有能解成完整 JPEG 的缩略图。"""
    out, seen = [], set()
    for f in glob.glob(os.path.join(ACC_DIR, "msg", "attach", "*", "*", "Img", "*_t.dat")):
        try:
            raw = lib.decrypt_dat(f, IMG_KEY, None)
        except Exception:  # noqa: BLE001
            continue
        if not (raw[:3] == b"\xff\xd8\xff" and raw[-2:] == b"\xff\xd9"):
            continue
        h = hashlib.md5(raw).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        out.append(raw)
    return out


def make_variant(base_bytes, idx):
    im = Image.open(io.BytesIO(base_bytes)).convert("RGB")
    w, h = im.size
    # 变换：不同缩放 + 轻微亮度/对比
    scale = 1.0 + (idx % 5) * 0.12
    im2 = im.resize((max(64, int(w * scale)), max(64, int(h * scale))), Image.LANCZOS)
    if idx % 3 == 1:
        im2 = ImageEnhance.Brightness(im2).enhance(1.08)
    elif idx % 3 == 2:
        im2 = ImageEnhance.Contrast(im2).enhance(1.10)
    if idx % 4 == 3:
        cw, ch = im2.size
        im2 = im2.crop((int(cw * 0.05), int(ch * 0.05), int(cw * 0.95), int(ch * 0.95)))
    # 主图：放大到 720 宽；缩略：200 宽
    def enc(target_w, quality):
        cw, ch = im2.size
        r = target_w / cw
        im3 = im2.resize((target_w, max(1, int(ch * r))), Image.LANCZOS)
        buf = io.BytesIO()
        im3.save(buf, "JPEG", quality=quality)
        return buf.getvalue()
    return enc(720, 85), enc(200, 70)


def main():
    wxid = sys.argv[1] if len(sys.argv) > 1 else "wxid_cbfswpuif47p12"
    cm = hashlib.md5(wxid.encode()).hexdigest()
    table = "Msg_" + cm
    base_dir = os.path.join(ACC_DIR, "msg", "attach", cm)

    thumbs = collect_thumbs()
    print(f"可用缩略图基底 {len(thumbs)} 张")
    if not thumbs:
        return 1

    mp = os.path.join(WORK, "_var_msg.db")
    rp = os.path.join(WORK, "_var_res.db")
    mi = wxdb.decrypt_db(LIVE_MSG, KEY, mp)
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
    peer_id = nid(wxid)
    chat = rdb.execute("select rowid from ChatName2Id where user_name=?", (wxid,)).fetchone()
    chat_id = chat[0] if chat else rdb.execute(
        "insert into ChatName2Id(user_name, update_time) values (?,?)", (wxid, int(time.time()))).lastrowid

    rows = con.execute(f'select local_id, create_time from "{table}" '
                       'where (local_type & 4294967295)=3 order by sort_seq').fetchall()
    print(f"待分配图片消息 {len(rows)} 条")

    os.makedirs(WORK, exist_ok=True)
    for i, r in enumerate(rows):
        lid, ts = r["local_id"], r["create_time"]
        ym = time.strftime("%Y-%m", time.localtime(ts))
        d = os.path.join(base_dir, ym, "Img")
        os.makedirs(d, exist_ok=True)
        base = thumbs[i % len(thumbs)]
        main_jpg, thumb_jpg = make_variant(base, i)
        md5 = hashlib.md5(main_jpg).hexdigest()
        fid = md5
        with open(os.path.join(d, fid + ".dat"), "wb") as fh:
            fh.write(lib.encrypt_dat(main_jpg, IMG_KEY, XOR))
        with open(os.path.join(d, fid + "_t.dat"), "wb") as fh:
            fh.write(lib.encrypt_dat(thumb_jpg, IMG_KEY, XOR))
        con.execute(f'update "{table}" set message_content=?, WCDB_CT_message_content=0, '
                    'packed_info_data=? where local_id=?',
                    (img_xml(md5, len(main_jpg), ts), packed(me_id, peer_id, fid), lid))
        info = rdb.execute("select message_id from MessageResourceInfo where chat_id=? and message_local_id=?",
                           (chat_id, lid)).fetchone()
        if info:
            mid = info[0]
            rdb.execute("update MessageResourceInfo set message_create_time=? where message_id=?", (ts, mid))
        else:
            mid = rdb.execute("insert into MessageResourceInfo(message_id,chat_id,sender_id,message_local_type,"
                              "message_create_time,message_local_id,message_svr_id,message_origin_source,"
                              "packed_info) values (NULL,?,?,3,?,?,?,1,NULL)",
                              (chat_id, me_id, ts, lid, random.randrange(4 * 10**18, 9 * 10**18))).lastrowid
        for typ, path in ((131073, os.path.join(d, fid + ".dat")),
                          (262145, os.path.join(d, fid + "_t.dat"))):
            sz = os.path.getsize(path)
            got = rdb.execute("select resource_id from MessageResourceDetail where message_id=? and type=?",
                              (mid, typ)).fetchone()
            if got:
                rdb.execute("update MessageResourceDetail set size=?, status=1 where resource_id=?", (sz, got[0]))
            else:
                rdb.execute("insert into MessageResourceDetail(resource_id,message_id,type,size,create_time,"
                            "access_time,status,data_index,packed_info) values (NULL,?,?,?,?,?,1,0,NULL)",
                            (mid, typ, sz, ts, ts))
    con.commit()
    con.close()
    rdb.execute("reindex")
    rdb.commit()
    rdb.close()
    print("已生成并分配", len(rows), "张独立变体")

    for tag, plain, live in (("msg", mp, LIVE_MSG), ("res", rp, LIVE_RES)):
        info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_s.db"))
        enc = os.path.join(WORK, f"_var_{tag}.enc.db")
        wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
        wxdb.install_db(enc, live)
        v = os.path.join(WORK, "_v.db")
        wxdb.decrypt_db(live, KEY, v)
        c = sqlite3.connect(v)
        print(f"  {tag} integrity=", c.execute("pragma integrity_check").fetchone()[0])
        c.close()
        for p in (v, enc, os.path.join(WORK, "_s.db")):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
