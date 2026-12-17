"""新建一个人物会话（顾女士）并写入 11.18 的聊天内容。

包含：文本 / 图片 / 表情包 / 语音通话记录
写回前自动备份 message + session + contact 三个库。
"""
import hashlib
import json
import os
import random
import shutil
import sqlite3
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import wxdb  # noqa: E402

CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
WORK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "work")
BACKUP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backups")

CFG = json.load(open(CONFIG, encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
DATA = CFG.get("data_dir", r"D:\xwechat_files")
ACC_DIR = os.path.join(DATA, ACC)
DB = {
    "msg": os.path.join(ACC_DIR, "db_storage", "message", "message_0.db"),
    "ses": os.path.join(ACC_DIR, "db_storage", "session", "session.db"),
    "con": os.path.join(ACC_DIR, "db_storage", "contact", "contact.db"),
}
ME = "wxid_a4gwmrninstg22"
PEER = "wxid_6xm3pwq8a2k1n5"
NAME = "顾女士"
_ik = CFG.get("imageKeys") or {}
if isinstance(_ik, str):
    _ik = {ACC: {"aes": _ik}}
IMG_KEY = (_ik.get(ACC) or {}).get("aes") if isinstance(_ik.get(ACC), dict) else _ik.get(ACC)
IMG_KEY = IMG_KEY or "f38219834c241606"


def ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timestamp())


# ---- 11.18 的聊天内容（时间, 谁, 类型, 内容） ----
CONVO = [
    ("2026-11-18 09:12:31", "him", "text", "六六在吗"),
    ("2026-11-18 09:13:07", "me", "text", "在的 顾女士 早上好"),
    ("2026-11-18 09:14:22", "him", "text", "那个合同我看了 有三处要改"),
    ("2026-11-18 09:14:55", "me", "text", "您说 我记一下"),
    ("2026-11-18 09:15:26", "him", "text", "第一 结算周期改成月结"),
    ("2026-11-18 09:15:44", "him", "text", "第二 违约金比例太高"),
    ("2026-11-18 09:16:02", "him", "text", "第三 加一条保密"),
    ("2026-11-18 09:16:38", "me", "text", "好的 我下午改完发您"),
    ("2026-11-18 09:17:10", "him", "image", ""),
    ("2026-11-18 09:17:19", "him", "text", "就按我标的这样"),
    ("2026-11-18 09:18:05", "me", "text", "收到"),
    ("2026-11-18 15:30:12", "him", "emoji", ""),
    ("2026-11-18 15:30:48", "him", "text", "可以 就这样吧"),
    ("2026-11-18 16:52:03", "him", "call", "通话时长 03:12"),
    ("2026-11-18 16:53:40", "me", "text", "刚才电话里说的 我整理成文字发您"),
    ("2026-11-18 16:54:11", "me", "image", ""),
    ("2026-11-18 21:08:26", "me", "text", "顾女士 合同改好了 发您邮箱了"),
    ("2026-11-18 21:09:37", "him", "text", "收到 辛苦了"),
]

VOIP = ('<voipmsg type="VoIPBubbleMsg"><VoIPBubbleMsg><msg><![CDATA[{label}]]></msg>'
        '<room_type>1</room_type><red_dot>false</red_dot><roomid>{roomid}</roomid>'
        '<roomkey>0</roomkey><inviteid>{inviteid}</inviteid><msg_type>100</msg_type>'
        '<timestamp>{ts_ms}</timestamp><identity><![CDATA[{identity}]]></identity>'
        '<duration>0</duration><inviteid64>{ts_ms}</inviteid64></VoIPBubbleMsg></voipmsg>')

EMOJI_XML = ('<msg><emoji fromusername="{f}" tousername="{t}" type="1" md5="{md5}" len="{size}" '
             'productid="" androidmd5="{md5}" androidlen="{size}" /></msg>')

IMG_XML = ('<?xml version="1.0"?><msg><img hdlength="0" length="{length}" aeskey="{aes}" encryver="1" '
           'md5="{md5}" originsourcemd5="{md5}" filekey="{filekey}" uploadcontinuecount="0" imgsourceurl="" '
           'hevc_mid_size="{length}" cdnbigimgurl="" cdnmidimgurl="" cdnthumburl="" cdnthumblength="0" '
           'cdnthumbwidth="0" cdnthumbheight="0" cdnthumbaeskey="{aes}" cdnthumbimgkey="" cdnthumbimgkeyv2="" '
           'cdnmidimgkey="" cdnbigimgkey=""><platform_signature></platform_signature>'
           '<imgdataitems></imgdataitems><imgdatasize>0</imgdatasize>'
           '<cdnbigimgurl2></cdnbigimgurl2><cdnmidimgurl2></cdnmidimgurl2></msg>')


def load_plain(kind):
    out = os.path.join(WORK, f"_new_chat_{kind}.db")
    info = wxdb.decrypt_db(DB[kind], KEY, out)
    return out, info


def pickle_packed(sender_rowid, recv_rowid):
    """packed_info_data 的 protobuf：field1=sender, field2=receiver（varint）。"""
    def varint(n):
        out = b""
        while True:
            b = n & 0x7F
            n >>= 7
            if n:
                out += bytes([b | 0x80])
            else:
                out += bytes([b])
                return out
    return b"\x08" + varint(sender_rowid) + b"\x10" + varint(recv_rowid)


def main():
    for k, p in DB.items():
        if not os.path.exists(p):
            print("缺少", p)
            return 1
    print(f"=== 为 {NAME} 新建会话并写入 {len(CONVO)} 条消息 ===")

    msg_p, msg_info = load_plain("msg")
    ses_p, _ = load_plain("ses")
    con_p, _ = load_plain("con")

    con = sqlite3.connect(con_p)
    cur = con.execute("select username from contact where username=?", (PEER,)).fetchone()
    if cur:
        print("联系人已存在，跳过创建")
    else:
        next_id = (con.execute("select coalesce(max(id),0) from contact").fetchone()[0] or 0) + 1
        con.execute("insert into contact(id, username, local_type, alias, encrypt_username, flag, delete_flag, "
                    "verify_flag, remark, remark_quan_pin, remark_pin_yin_initial, nick_name, pin_yin_initial, "
                    "quan_pin, big_head_url, small_head_url, head_img_md5, chat_room_notify, is_in_chat_room, "
                    "description, extra_buffer, chat_room_type) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (next_id, PEER, 0, "", "", 0, 0, 0, NAME, "gu", "g", NAME, "g", "gu",
                     "", "", "", 0, 0, "", b"", 0))
        print(f"联系人已创建（id={next_id}）")

    m = sqlite3.connect(msg_p)
    m.row_factory = sqlite3.Row
    table = "Msg_" + hashlib.md5(PEER.encode()).hexdigest()
    exists = m.execute("select name from sqlite_master where name=?", (table,)).fetchone()
    if not exists:
        m.execute(f'CREATE TABLE "{table}"(local_id INTEGER PRIMARY KEY AUTOINCREMENT, server_id INTEGER, '
                  'local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, '
                  'status INTEGER, upload_status INTEGER, download_status INTEGER, server_seq INTEGER, '
                  'origin_source INTEGER, source TEXT, message_content TEXT, compress_content TEXT, '
                  'packed_info_data BLOB, WCDB_CT_message_content INTEGER DEFAULT NULL, '
                  'WCDB_CT_source INTEGER DEFAULT NULL)')
        for suffix, cols in (("SENDERID", "real_sender_id"), ("SERVERID", "server_id"),
                             ("SORTSEQ", "sort_seq"), ("TYPE_SEQ", "local_type, sort_seq")):
            m.execute(f'CREATE INDEX "{table}_{suffix}" on "{table}"({cols})')
        print(f"消息表已创建 {table}")

    def nid(wxid):
        row = m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()
        if row:
            return row[0]
        m.execute("insert into Name2Id(user_name) values (?)", (wxid,))
        return m.execute("select rowid from Name2Id where user_name=?", (wxid,)).fetchone()[0]

    me_id, peer_id = nid(ME), nid(PEER)
    print(f"Name2Id: 我={me_id} 对方={peer_id}")

    # 图片素材：复用账号里已存在的 .dat
    src_dat = None
    for root, _, files in os.walk(os.path.join(ACC_DIR, "msg", "attach")):
        for f in files:
            if f.endswith(".dat") and len(f) == 36:
                src_dat = os.path.join(root, f)
                break
        if src_dat:
            break
    img_md5 = os.path.splitext(os.path.basename(src_dat))[0] if src_dat else "0" * 32
    print("图片素材:", os.path.basename(src_dat) if src_dat else "无")

    # 表情素材
    emoji_md5, emoji_size = None, 0
    for root, _, files in os.walk(os.path.join(ACC_DIR, "business", "emoticon", "Persist")):
        for f in files:
            if len(f) == 32:
                emoji_md5 = f
                emoji_size = os.path.getsize(os.path.join(root, f))
                break
        if emoji_md5:
            break
    print("表情素材:", (emoji_md5 or "无")[:12])

    next_id = (m.execute(f'select coalesce(max(local_id),0) from "{table}"').fetchone()[0] or 0) + 1
    n = 0
    for when, who, kind, text in CONVO:
        t = ts(when)
        is_me = who == "me"
        sender, recv = (me_id, peer_id) if is_me else (peer_id, me_id)
        lt = 1
        body = text
        if kind == "call":
            lt = 50
            sec = int(text.split()[-1].split(":")[0]) * 60 + int(text.split()[-1].split(":")[1])
            label = f"通话时长 {sec // 60:02d}:{sec % 60:02d}"
            body = VOIP.format(label=label, roomid=random.randrange(10**17, 10**18),
                               inviteid=random.randrange(10**9, 4 * 10**9),
                               identity=random.randrange(10**17, 10**18), ts_ms=t * 1000)
        elif kind == "emoji":
            lt = 47
            body = EMOJI_XML.format(f=(ME if is_me else PEER),
                                    t=PEER if is_me else ME, md5=emoji_md5, size=emoji_size)
        elif kind == "image":
            lt = 3
            body = IMG_XML.format(length=120000, aes=IMG_KEY, md5=img_md5,
                                  filekey=f"{PEER}_7_{t}")
        row = (next_id, random.randrange(4 * 10**18, 9 * 10**18), lt, t * 1000 + next_id,
               sender, t, 2 if is_me else 3, 0, 0, 0, 1 if is_me else 2,
               "<msgsource><alnode><fr>1</fr></alnode></msgsource>", body, "",
               pickle_packed(sender, recv), 0, 0)
        m.execute(f'insert into "{table}"(local_id, server_id, local_type, sort_seq, real_sender_id, '
                  'create_time, status, upload_status, download_status, server_seq, origin_source, source, '
                  'message_content, compress_content, packed_info_data, WCDB_CT_message_content, '
                  'WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', row)
        next_id += 1
        n += 1
    print(f"已写入 {n} 条消息")

    # 图片文件：复制到该会话对应月份目录
    if src_dat:
        month_dir = os.path.join(ACC_DIR, "msg", "attach", hashlib.md5(PEER.encode()).hexdigest(),
                                 "2026-11", "Img")
        os.makedirs(month_dir, exist_ok=True)
        dst = os.path.join(month_dir, os.path.basename(src_dat))
        if not os.path.exists(dst):
            shutil.copy2(src_dat, dst)
        print("图片已复制到:", dst)

    # session 摘要
    s = sqlite3.connect(ses_p)
    last_t = ts(CONVO[-1][0])
    cols = [r[1] for r in s.execute("pragma table_info(SessionTable)")]
    row = s.execute("select username from SessionTable where username=?", (PEER,)).fetchone()
    vals = {
        "username": PEER, "type": 0, "unread_count": 0, "is_hidden": 0,
        "summary": CONVO[-1][3] or "[图片]", "draft": "", "status": 0,
        "last_timestamp": last_t, "sort_timestamp": last_t,
        "last_clear_unread_timestamp": last_t - 3600,
        "last_msg_locald_id": next_id - 1, "last_msg_type": 1, "last_msg_sub_type": 0,
        "last_msg_sender": "", "last_sender_display_name": "", "last_msg_ext_type": 0,
        "unread_first_msg_srv_id": 0, "unread_first_pat_msg_local_id": 0,
        "unread_first_pat_msg_sort_seq": 0,
    }
    if row:
        sets = ", ".join(f"{k}=?" for k in vals if k != "username")
        s.execute(f"update SessionTable set {sets} where username=?",
                  [v for k, v in vals.items() if k != "username"] + [PEER])
        print("会话记录已更新")
    else:
        use = {k: v for k, v in vals.items() if k in cols}
        s.execute(f"insert into SessionTable({','.join(use)}) values ({','.join('?' * len(use))})",
                  list(use.values()))
        print("会话记录已创建")

    m.commit(); s.commit(); con.commit()
    m.close(); s.close(); con.close()

    # 备份 + 加密写回
    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = os.path.join(BACKUP, f"newchat-{stamp}")
    os.makedirs(root, exist_ok=True)
    names = {"msg": "message", "ses": "session", "con": "contact"}   # con 是 Windows 保留名
    for kind in ("msg", "ses", "con"):
        kdir = os.path.join(root, names[kind])
        os.makedirs(kdir, exist_ok=True)
        wxdb.backup_files(DB[kind], kdir)
    print("已备份到", root)

    for kind, plain in (("msg", msg_p), ("ses", ses_p), ("con", con_p)):
        info = wxdb.decrypt_db(DB[kind], KEY, os.path.join(WORK, "_chk.db"))
        enc = os.path.join(WORK, f"_new_chat_{kind}.enc.db")
        wxdb.encrypt_db(plain, KEY, bytes.fromhex(info["salt"]), enc)
        wxdb.install_db(enc, DB[kind])
        # 回读校验
        ok = wxdb.decrypt_db(DB[kind], KEY, os.path.join(WORK, "_ver.db"))
        c = sqlite3.connect(os.path.join(WORK, "_ver.db"))
        ic = c.execute("pragma integrity_check").fetchone()[0]
        c.close()
        print(f"  {kind}: 已写回 salt={ok['salt'][:8]}… integrity={ic}")
        for p in (os.path.join(WORK, "_ver.db"), enc):
            if os.path.exists(p):
                os.remove(p)
    for p in (os.path.join(WORK, "_chk.db"),):
        if os.path.exists(p):
            os.remove(p)
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
