"""补写会话/联系人（多肉），消息部分已在上一步写好。"""
import hashlib
import json
import os
import sqlite3
import sys
import time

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
SES = os.path.join(ACC_DIR, "db_storage", "session", "session.db")
CON = os.path.join(ACC_DIR, "db_storage", "contact", "contact.db")
WORK = os.path.join(HERE, "work")
PEER = "wxid_cbfswpuif47p12"


def write_db(live, plain, label):
    info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_s2.db"))
    enc = os.path.join(WORK, f"_s2_{label}.enc.db")
    wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, live)
    v = os.path.join(WORK, "_s2v.db")
    wxdb.decrypt_db(live, KEY, v)
    c = sqlite3.connect(v)
    print(f"  {label} integrity=", c.execute("pragma integrity_check").fetchone()[0])
    c.close()
    for p in (v, enc, os.path.join(WORK, "_s2.db")):
        if os.path.exists(p):
            os.remove(p)


def main():
    print("=== 会话 ===")
    p_ses = os.path.join(WORK, "_fix_ses.db")
    wxdb.decrypt_db(SES, KEY, p_ses)
    s = sqlite3.connect(p_ses)
    cols = [r[1] for r in s.execute("pragma table_info(SessionTable)")]
    now = int(time.time())
    vals = {"username": PEER, "type": 0, "unread_count": 0, "is_hidden": 0, "summary": "[图片]",
            "draft": "", "status": 0, "last_timestamp": now, "sort_timestamp": now,
            "last_clear_unread_timestamp": now, "last_msg_locald_id": 6,
            "last_msg_type": 3, "last_msg_sub_type": 0, "last_msg_sender": "",
            "last_sender_display_name": "", "last_msg_ext_type": 0,
            "unread_first_msg_srv_id": 0, "unread_first_pat_msg_local_id": 0,
            "unread_first_pat_msg_sort_seq": 0}
    if s.execute("select 1 from SessionTable where username=?", (PEER,)).fetchone():
        use = {k: v for k, v in vals.items() if k != "username" and k in cols}
        s.execute(f"update SessionTable set {','.join(k + '=?' for k in use)} where username=?",
                  list(use.values()) + [PEER])
        print("  会话已更新")
    else:
        use = {k: v for k, v in vals.items() if k in cols}
        s.execute(f"insert into SessionTable({','.join(use)}) values ({','.join('?' * len(use))})",
                  list(use.values()))
        print("  会话已创建")
    s.commit()
    s.close()
    write_db(SES, p_ses, "session")

    print("=== 联系人 ===")
    p_con = os.path.join(WORK, "_fix_con.db")
    wxdb.decrypt_db(CON, KEY, p_con)
    c = sqlite3.connect(p_con)
    if c.execute("select 1 from contact where username=?", (PEER,)).fetchone():
        c.execute("update contact set remark=? where username=?", ("多肉", PEER))
        print("  备注更新为 多肉")
    else:
        cid = (c.execute("select coalesce(max(id),0) from contact").fetchone()[0] or 0) + 1
        c.execute("insert into contact(id, username, local_type, alias, encrypt_username, flag, delete_flag, "
                  "verify_flag, remark, remark_quan_pin, remark_pin_yin_initial, nick_name, pin_yin_initial, "
                  "quan_pin, big_head_url, small_head_url, head_img_md5, chat_room_notify, is_in_chat_room, "
                  "description, extra_buffer, chat_room_type) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (cid, PEER, 0, "", "", 0, 0, 0, "多肉", "duorou", "d", "多肉", "d", "duorou",
                   "", "", "", 0, 0, "", b"", 0))
        print("  联系人已创建")
    c.commit()
    c.close()
    write_db(CON, p_con, "contact")
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
