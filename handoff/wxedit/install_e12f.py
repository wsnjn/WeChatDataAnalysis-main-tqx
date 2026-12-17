"""把 staging_e12f 里的加密库写入六六账号（需要微信完全退出，否则 WAL 删不掉）。"""
import os
import shutil
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

ACC = r"D:\xwechat_files\wxid_a4gwmrninstg22_e12f\db_storage"
STAGE = r"D:\weflow\wxedit\staging_e12f"
BACKUPS = r"D:\weflow\wxedit\backups"
KEY = "2c8f795a50d94a6e859c8588692cb0b7ef509f0f551f434fa1ecf8a887b1fc32"
TARGETS = [("message_0.enc.db", os.path.join(ACC, "message", "message_0.db")),
           ("session.enc.db", os.path.join(ACC, "session", "session.db"))]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    running = wxdb.wechat_running()
    if running:
        print(f"微信还在运行（PID {running}），先完全退出微信再执行。")
        return
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = os.path.join(BACKUPS, f"e12f-{stamp}")
    os.makedirs(bak, exist_ok=True)
    for staged, live in TARGETS:
        folder, base = os.path.dirname(live), os.path.basename(live)
        for name in os.listdir(folder):
            if name == base or name.startswith(base + "-"):
                shutil.copy2(os.path.join(folder, name), os.path.join(bak, name))
        shutil.copy2(os.path.join(STAGE, staged), live)
        print(f"  写入 {base} ({os.path.getsize(live)} B)")
        for ext in ("-wal", "-shm"):
            p = live + ext
            if os.path.exists(p):
                try:
                    os.remove(p)
                    print(f"    删除 {base}{ext}")
                except OSError as exc:
                    print(f"    ⚠ {base}{ext} 删除失败: {exc}")
    print(f"备份: {bak}")

    # 回读校验
    for _, live in TARGETS:
        tmp = os.path.join(tempfile.gettempdir(), "_verify_" + os.path.basename(live))
        info = wxdb.decrypt_db(live, KEY, tmp)
        con = sqlite3.connect(tmp)
        integ = con.execute("pragma integrity_check").fetchone()[0]
        if os.path.basename(live).startswith("message"):
            n = con.execute("select count(*) from Msg_e724913442c72aa048075f37a8b9c7b0").fetchone()[0]
            print(f"  校验 {os.path.basename(live)}: pages={info['pages']} integrity={integ} 呜呜会话={n} 条")
        else:
            row = con.execute("select summary, last_timestamp from SessionTable where username='wxid_z4835krqa8pq12'").fetchone()
            print(f"  校验 {os.path.basename(live)}: pages={info['pages']} integrity={integ} 摘要={row}")
        con.close()
        os.remove(tmp)


if __name__ == "__main__":
    main()
