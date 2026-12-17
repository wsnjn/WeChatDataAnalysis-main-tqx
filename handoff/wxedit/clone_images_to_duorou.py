"""把 _六_六_ 里「能显示」的 6 条图片消息原样克隆到多肉，并同步 message_resource 索引。"""
import hashlib
import json
import os
import random
import shutil
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import wxdb
from make_gu_chat import pickle_packed

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIVE_MSG = os.path.join(ACC_DIR, "db_storage", "message", "message_0.db")
LIVE_RES = os.path.join(ACC_DIR, "db_storage", "message", "message_resource.db")
WORK = os.path.join(HERE, "work")

SRC_CHAT = "wxid_tgz58hoa8ggp22"      # _六_六_
PEER = "wxid_cbfswpuif47p12"          # 多肉
ME = "wxid_a4gwmrninstg22"
SRC_T = "Msg_" + hashlib.md5(SRC_CHAT.encode()).hexdigest()
DST_T = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
SRC_DIR = os.path.join(ACC_DIR, "msg", "attach", hashlib.md5(SRC_CHAT.encode()).hexdigest(), "2026-11", "Img")
DST_DIR = os.path.join(ACC_DIR, "msg", "attach", hashlib.md5(PEER.encode()).hexdigest(), "2026-11", "Img")


def write_db(live, plain, tag):
    info = wxdb.decrypt_db(live, KEY, os.path.join(WORK, "_c_salt.db"))
    enc = os.path.join(WORK, f"_c_{tag}.enc.db")
    wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
    wxdb.install_db(enc, live)
    v = os.path.join(WORK, "_c_v.db")
    wxdb.decrypt_db(live, KEY, v)
    c = sqlite3.connect(v)
    print(f"  {tag} 写回 integrity=", c.execute("pragma integrity_check").fetchone()[0])
    c.close()
    for p in (v, enc, os.path.join(WORK, "_c_salt.db")):
        if os.path.exists(p):
            os.remove(p)


def main():
    # ---------- 消息 ----------
    msg_p = os.path.join(WORK, "_clone_msg.db")
    wxdb.decrypt_db(LIVE_MSG, KEY, msg_p)
    m = sqlite3.connect(msg_p)
    m.row_factory = sqlite3.Row
    src = m.execute(f'select * from "{SRC_T}" order by sort_seq').fetchall()
    print(f"源会话 {len(src)} 条，原样克隆")

    def nid(wxid):
        r = m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()
        if r:
            return r[0]
        m.execute("insert into Name2Id(user_name) values (?)", (wxid,))
        return m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(PEER)
    m.execute(f'delete from "{DST_T}"')
    base_t = int(time.time()) - 300
    new_rows = []
    for i, r in enumerate(src):
        ts = base_t + i * 40
        row = (i + 1, random.randrange(4 * 10**18, 9 * 10**18), r["local_type"], ts * 1000 + i + 1,
               me_id, ts, 2, 0, 0, 0, 1, r["source"],
               r["message_content"], r["compress_content"] or "",
               pickle_packed(me_id, peer_id),
               r["WCDB_CT_message_content"], r["WCDB_CT_source"])
        m.execute(f'insert into "{DST_T}"(local_id, server_id, local_type, sort_seq, real_sender_id, '
                  'create_time, status, upload_status, download_status, server_seq, origin_source, source, '
                  'message_content, compress_content, packed_info_data, WCDB_CT_message_content, '
                  'WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', row)
        new_rows.append((i + 1, ts, row[1]))
        print(f"  clone #{i+1} type={r['local_type']} {time.strftime('%H:%M:%S', time.localtime(ts))}")
    m.commit()
    m.close()

    # ---------- 文件 ----------
    os.makedirs(DST_DIR, exist_ok=True)
    for f in os.listdir(SRC_DIR):
        s = os.path.join(SRC_DIR, f)
        d = os.path.join(DST_DIR, f)
        if os.path.exists(d):
            continue
        shutil.copy2(s, d)
    print(f"文件已同步（{len(os.listdir(DST_DIR))} 个）")

    # ---------- 索引 ----------
    res_p = os.path.join(WORK, "_clone_res.db")
    wxdb.decrypt_db(LIVE_RES, KEY, res_p)
    rdb = sqlite3.connect(res_p)
    rdb.row_factory = sqlite3.Row
    chat_map = {r["user_name"]: i for i, r in enumerate(rdb.execute("select * from ChatName2Id"), 1)}
    src_chat_id = chat_map[SRC_CHAT]
    dst_chat_id = chat_map[PEER]
    print("chat_id:", SRC_CHAT, "=", src_chat_id, "|", PEER, "=", dst_chat_id)

    src_infos = rdb.execute("select * from MessageResourceInfo where chat_id=? order by message_local_id",
                            (src_chat_id,)).fetchall()
    print(f"源索引 {len(src_infos)} 条")

    for (lid, ts, svr), info in zip(new_rows, src_infos):
        di = dict(info)
        old_mid = di["message_id"]
        detail = rdb.execute("select * from MessageResourceDetail where message_id=?", (old_mid,)).fetchall()
        # 目标：chat 下的同一 local_id 行
        tgt = rdb.execute("select * from MessageResourceInfo where chat_id=? and message_local_id=?",
                          (dst_chat_id, lid)).fetchone()
        if not tgt:
            print(f"  ⚠ 目标索引缺 local_id={lid}")
            continue
        tgt = dict(tgt)
        rdb.execute("update MessageResourceInfo set message_create_time=?, message_svr_id=?, "
                    "message_origin_source=1 where message_id=?",
                    (ts, svr, tgt["message_id"]))
        for d in detail:
            dd = dict(d)
            rdb.execute("update MessageResourceDetail set size=?, status=1, data_index=?, packed_info=? "
                        "where message_id=? and type=?",
                        (dd["size"], dd["data_index"], dd["packed_info"], tgt["message_id"], dd["type"]))
        print(f"  local_id={lid} 索引更新：{[(d['type'], d['size'], d['status']) for d in detail]}")
        # 补齐缺失的资源行（源有、目标没有的类型）
        tgt_types = {x["type"] for x in rdb.execute(
            "select type from MessageResourceDetail where message_id=?", (tgt["message_id"],))}
        for d in detail:
            if d["type"] in tgt_types:
                continue
            rdb.execute("insert into MessageResourceDetail(resource_id, message_id, type, size, create_time, "
                        "access_time, status, data_index, packed_info) values (?,?,?,?,?,?,?,?,?)",
                        (None, tgt["message_id"], d["type"], d["size"], int(time.time()),
                         int(time.time()), 1, d["data_index"], d["packed_info"]))
            print(f"    + 补 type={d['type']} size={d['size']}")
    rdb.commit()
    rdb.close()

    write_db(LIVE_MSG, msg_p, "message")
    write_db(LIVE_RES, res_p, "resource")
    for p in (msg_p, res_p):
        if os.path.exists(p):
            os.remove(p)
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
