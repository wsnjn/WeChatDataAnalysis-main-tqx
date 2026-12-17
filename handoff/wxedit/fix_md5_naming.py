"""修正多肉会话里 6 条图片消息：md5 改用「明文 md5」，文件同步改名（aeskey 保持账号图片密钥）。"""
import binascii
import glob
import hashlib
import json
import os
import re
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

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIVE = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
WORK = os.path.join(HERE, "work")
PEER = "wxid_cbfswpuif47p12"
TABLE = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
CHAT_MD5 = hashlib.md5(PEER.encode()).hexdigest()
IMG_DIR = os.path.join(ACC_DIR, "msg", "attach", CHAT_MD5, "2026-11", "Img")
IMG_KEY = "f38219834c241606"
AESKEY_HEX = binascii.hexlify(IMG_KEY.encode()).decode()


def img_xml(md5, length, ts):
    return (f'<?xml version="1.0"?><msg><img aeskey="{AESKEY_HEX}" encryver="1" '
            f'cdnthumbaeskey="{AESKEY_HEX}" cdnthumburl="" cdnthumblength="0" cdnthumbheight="0" '
            f'cdnthumbwidth="0" cdnmidimgurl="" cdnbigimgurl="" length="{length}" hdlength="{length}" '
            f'md5="{md5}" originsourcemd5="{md5}" filekey="{PEER}_7_{ts}" uploadcontinuecount="0" '
            f'imgsourceurl="" hevc_mid_size="0"><platform_signature></platform_signature>'
            f'<imgdataitems></imgdataitems><imgdatasize>0</imgdatasize>'
            f'<cdnbigimgurl2></cdnbigimgurl2><cdnmidimgurl2></cdnmidimgurl2></msg>')


def main():
    plain = os.path.join(WORK, "_fixmd5.db")
    info = wxdb.decrypt_db(LIVE, KEY, plain)
    con = sqlite3.connect(plain)
    con.row_factory = sqlite3.Row
    rows = con.execute(f'select local_id, create_time, message_content from "{TABLE}" '
                       'where (local_type & 4294967295)=3 order by sort_seq').fetchall()
    print(f"待修正 {len(rows)} 条")
    fixed = 0
    for r in rows:
        body = str(r["message_content"])
        old_md5 = (re.search(r'md5="([0-9a-f]{32})"', body) or [None, ""])[1]
        src = os.path.join(IMG_DIR, old_md5 + ".dat")
        if not old_md5 or not os.path.exists(src):
            print(f"  #{r['local_id']} 找不到原文件（{old_md5[:10]}），跳过")
            continue
        raw = lib.decrypt_dat(src, IMG_KEY, None)
        new_md5 = hashlib.md5(raw).hexdigest()
        dst = os.path.join(IMG_DIR, new_md5 + ".dat")
        if not os.path.exists(dst):
            os.rename(src, dst)
        else:
            os.remove(src)
        # 顺便生成缩略图（微信会用）
        con.execute(f'update "{TABLE}" set message_content=? where local_id=?',
                    (img_xml(new_md5, len(raw), r["create_time"]), r["local_id"]))
        fixed += 1
        print(f"  #{r['local_id']} {old_md5[:10]} -> {new_md5[:10]}  {len(raw)} B  一致={new_md5 == os.path.basename(dst)[:-4]}")
    con.commit()
    con.close()
    print("修正", fixed, "条")

    enc = os.path.join(WORK, "_fixmd5.enc.db")
    wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, LIVE)
    v = os.path.join(WORK, "_fixmd5v.db")
    wxdb.decrypt_db(LIVE, KEY, v)
    c2 = sqlite3.connect(v)
    print("写回 integrity:", c2.execute("pragma integrity_check").fetchone()[0])
    c2.close()
    for p in (v, enc, plain):
        if os.path.exists(p):
            os.remove(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
