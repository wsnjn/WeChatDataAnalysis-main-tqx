"""Self-test of the editor's write-back path on a throwaway copy (never touches real data)."""
import os
import shutil
import sqlite3
import sys

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

KEY = "2c8f795a50d94a6e859c8588692cb0b7ef509f0f551f434fa1ecf8a887b1fc32"
SRC = r"D:\xwechat_files\wxid_a4gwmrninstg22_e12f\db_storage\message\message_0.db"
SANDBOX = r"D:\weflow\wxedit\selftest"
TABLE = "Msg_9e20f478899dc29eb19741386f9343c8"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if os.path.isdir(SANDBOX):
        shutil.rmtree(SANDBOX)
    os.makedirs(SANDBOX)
    live = os.path.join(SANDBOX, "message_0.db")
    shutil.copy2(SRC, live)
    for ext in ("-wal", "-shm"):
        if os.path.exists(SRC + ext):
            shutil.copy2(SRC + ext, live + ext)

    plain = os.path.join(SANDBOX, "_plain.db")
    enc = os.path.join(SANDBOX, "_enc.db")
    print("1) 模拟加载：解密")
    info = wxdb.decrypt_db(live, KEY, plain)
    print("   pages=", info["pages"], "wal=", info["wal_frames"])

    print("2) 模拟用户修改一条消息")
    con = sqlite3.connect(plain)
    old = con.execute(f'select message_content, create_time from "{TABLE}" where local_id=2').fetchone()
    con.execute(f'update "{TABLE}" set message_content=?, create_time=?, sort_seq=? where local_id=2',
                ("[自测] 被编辑器改过的内容", 1794474199, 1794474199000))
    con.commit()
    con.close()
    print("   old:", old)

    print("3) 整理 + 重新加密")
    print("   compact:", wxdb.compact_plain(plain))
    salt = bytes.fromhex(info["salt"])
    wxdb.encrypt_db(plain, KEY, salt, enc)

    print("4) 备份 + 覆盖（沙箱内）")
    bak = wxdb.backup_files(live, os.path.join(SANDBOX, "backups"))
    wxdb.install_db(enc, live)
    print("   备份:", bak, "->", os.listdir(bak))

    print("5) 回读验证")
    plain2 = os.path.join(SANDBOX, "_verify.db")
    wxdb.decrypt_db(live, KEY, plain2)
    con = sqlite3.connect(plain2)
    row = con.execute(f'select message_content, create_time from "{TABLE}" where local_id=2').fetchone()
    print("   改后:", row)
    print("   integrity:", con.execute("pragma integrity_check").fetchone()[0])
    con.close()

    print("6) 清理")
    shutil.rmtree(SANDBOX)
    print("   沙箱已删除")


if __name__ == "__main__":
    main()
