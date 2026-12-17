"""修正多肉 60 条图片消息：补全 XML 标签 + 配真实文件 + 索引置为已就绪。"""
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
PEER = "wxid_cbfswpuif47p12"
CHAT_MD5 = hashlib.md5(PEER.encode()).hexdigest()
TABLE = "Msg_" + CHAT_MD5
IMG_DIR = os.path.join(ACC_DIR, "msg", "attach", CHAT_MD5, "2026-11", "Img")
IMG_KEY = "f38219834c241606"
AESKEY_HEX = binascii.hexlify(IMG_KEY.encode()).decode()


def collect_sources():
    """收集账号里所有可用的（主图, 缩略图）文件对。"""
    out = []
    for d in glob.glob(os.path.join(ACC_DIR, "msg", "attach", "*", "2026-*", "Img")):
        for f in glob.glob(os.path.join(d, "*.dat")):
            base = os.path.basename(f)[:-4]
            if base.endswith("_t") or base.endswith("_h"):
                continue
            try:
                raw = lib.decrypt_dat(f, IMG_KEY, None)
            except Exception:  # noqa: BLE001
                continue
            if raw[:3] != b"\xff\xd8\xff" and raw[:4] != b"\x89PNG" and raw[:4] != b"wxgf":
                continue
            t = os.path.join(d, base + "_t.dat")
            md5 = hashlib.md5(raw).hexdigest()
            if any(x["md5"] == md5 for x in out):
                continue
            out.append({"md5": md5, "size": len(raw),
                        "main": f, "thumb": t if os.path.exists(t) else ""})
    return out


def _copy(src, dst):
    """微信给下载的图片设了只读属性，复制前要先解除。"""
    if os.path.abspath(src) == os.path.abspath(dst):
        return
    if os.path.exists(dst):
        try:
            os.chmod(dst, 0o666)
        except OSError:
            pass
    try:
        shutil.copy2(src, dst)
    except PermissionError:
        os.chmod(dst, 0o666)
        shutil.copy2(src, dst)


def img_xml(md5, length, ts, hdlength=None):
    return (f'<msg><img aeskey="{AESKEY_HEX}" encryver="1" md5="{md5}" '
            f'originsourcemd5="{md5}" filekey="{ME}_7_{ts}" length="{length}" '
            f'hdlength="{hdlength or length}" cdnthumbaeskey="{AESKEY_HEX}" '
            f'cdnthumburl="" cdnthumblength="0" cdnthumbwidth="0" cdnthumbheight="0" '
            f'cdnmidimgurl="" cdnbigimgurl="" uploadcontinuecount="0" imgsourceurl="" '
            f'hevc_mid_size="{length}"><imgdataitems></imgdataitems><imgdatasize>0</imgdatasize>'
            f'<platform_signature></platform_signature></msg>')


def main():
    srcs = collect_sources()
    # 先复制到中转目录，避免「源就是目标」或互相覆盖
    hold = os.path.join(WORK, "_imgsrc")
    os.makedirs(hold, exist_ok=True)
    for i, s_ in enumerate(srcs):
        h = os.path.join(hold, f"src{i}.dat")
        if not os.path.exists(h):
            shutil.copy2(s_["main"], h)
        s_["main"] = h
        if s_["thumb"]:
            ht = os.path.join(hold, f"src{i}_t.dat")
            if not os.path.exists(ht):
                shutil.copy2(s_["thumb"], ht)
            s_["thumb"] = ht
    print(f"可用源图 {len(srcs)} 张（已复制到中转目录）")
    if not srcs:
        return 1

    msg_p = os.path.join(WORK, "_fiximg_msg.db")
    res_p = os.path.join(WORK, "_fiximg_res.db")
    wxdb.decrypt_db(LIVE_MSG, KEY, msg_p)
    wxdb.decrypt_db(LIVE_RES, KEY, res_p)

    m = sqlite3.connect(msg_p)
    rows = m.execute(f'select local_id, create_time from "{TABLE}" '
                     'where (local_type & 4294967295)=3 order by sort_seq').fetchall()
    print(f"待修正 {len(rows)} 条")
    os.makedirs(IMG_DIR, exist_ok=True)

    # 索引
    rdb = sqlite3.connect(res_p)
    chat_id = rdb.execute("select rowid from ChatName2Id where user_name=?", (PEER,)).fetchone()[0]

    fixed = 0
    for i, (lid, ts) in enumerate(rows):
        s = srcs[i % len(srcs)]
        main_name = f"{lid}_{ts}.dat"
        thumb_name = f"{lid}_{ts}_t.dat"
        dst_main = os.path.join(IMG_DIR, main_name)
        _copy(s["main"], dst_main)
        if s["thumb"]:
            _copy(s["thumb"], os.path.join(IMG_DIR, thumb_name))
        # 同时按 md5 命名放一份，兼容两种查找方式
        md5_copy = os.path.join(IMG_DIR, s["md5"] + ".dat")
        if not os.path.exists(md5_copy):
            _copy(s["main"], md5_copy)

        m.execute(f'update "{TABLE}" set message_content=? where local_id=?',
                  (img_xml(s["md5"], s["size"], ts), lid))

        # 索引：Info 对齐，Detail 置 1
        info = rdb.execute("select message_id from MessageResourceInfo "
                           "where chat_id=? and message_local_id=?", (chat_id, lid)).fetchone()
        if info:
            mid = info[0]
            rdb.execute("update MessageResourceInfo set message_create_time=?, message_origin_source=1 "
                        "where message_id=?", (ts, mid))
        else:
            cur = rdb.execute("insert into MessageResourceInfo(message_id, chat_id, sender_id, "
                              "message_local_type, message_create_time, message_local_id, message_svr_id, "
                              "message_origin_source, packed_info) values (NULL,?,?,3,?,?,?,1,NULL)",
                              (chat_id, 1, ts, lid, random.randrange(4 * 10**18, 9 * 10**18)))
            mid = cur.lastrowid
        main_size = os.path.getsize(dst_main)
        thumb_size = os.path.getsize(os.path.join(IMG_DIR, thumb_name)) if s["thumb"] else 0
        for typ, size in ((131073, main_size), (262145, thumb_size)):
            if size <= 0:
                continue
            got = rdb.execute("select resource_id from MessageResourceDetail where message_id=? and type=?",
                              (mid, typ)).fetchone()
            if got:
                rdb.execute("update MessageResourceDetail set size=?, status=1 where resource_id=?",
                            (size, got[0]))
            else:
                rdb.execute("insert into MessageResourceDetail(resource_id, message_id, type, size, "
                            "create_time, access_time, status, data_index, packed_info) "
                            "values (NULL,?,?,?,?,?,1,0,NULL)",
                            (mid, typ, size, ts, ts))
        fixed += 1

    m.commit()
    m.close()
    rdb.commit()
    rdb.close()
    print(f"已修正 {fixed} 条")

    for tag, plain, live in (("msg", msg_p, LIVE_MSG), ("res", res_p, LIVE_RES)):
        info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_s.db"))
        enc = os.path.join(WORK, f"_fiximg_{tag}.enc.db")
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
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
