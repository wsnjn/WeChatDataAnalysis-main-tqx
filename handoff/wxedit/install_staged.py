"""把 staging 里准备好的 message_0.db / session.db 写回线上（微信必须已退出）。

原版只做「备份 → 覆盖」，覆盖完没有任何校验：加密有偏差、文件被截断、
或者 staging 里放错了一个文件，用户都不会知道，直到打开微信发现会话列表没了。

现在每个目标走：备份 → 覆盖 → 校验（全页 HMAC + integrity + 与暂存明文逐表摘要 + WAL 残留）。
校验不过就用该次备份自动回滚，并停止后续目标（避免第二个库也被写坏）。
"""
import os
import sys

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402
import wbverify  # noqa: E402

ACC_DIR = r"D:\xwechat_files\wxid_z4835krqa8pq12_b0b3\db_storage"
STAGE = r"D:\weflow\wxedit\staging"
BACKUP = r"D:\weflow\wxedit\backups"
WORK = r"D:\weflow\wxedit\work"

# (live 子目录, 文件名主干)：staging 里对应 <base>.db（明文）与 <base>.enc.db（待写入）
TARGETS = [
    ("message", "message_0"),
    ("session", "session"),
]


def account_id(acc_dir=ACC_DIR):
    parts = os.path.normpath(acc_dir).split(os.sep)
    for index, part in enumerate(parts):
        if part.lower() == "xwechat_files" and index + 1 < len(parts):
            return parts[index + 1]
    return ""


def install_all(
    acc_dir=ACC_DIR,
    stage=STAGE,
    backup=BACKUP,
    work=WORK,
    key=None,
    targets=TARGETS,
    verbose=True,
):
    """返回 0=全部成功，1=前置条件不满足，2=校验失败已回滚。"""
    acc = account_id(acc_dir)
    key = key or wbverify.load_key_for_account(acc)
    if not key:
        print(f"读不到账号 {acc} 的密钥（wxedit\\config.json），没有密钥就无法做写回后校验，已中止。")
        return 1

    running = wxdb.wechat_running()
    if running:
        print(f"微信还在运行（PID {running}），请先完全退出微信再执行。")
        return 1

    for folder, base in targets:
        for path in (os.path.join(stage, base + ".enc.db"), os.path.join(stage, base + ".db")):
            if not os.path.exists(path):
                print("缺少", path, "（.db 明文用于写回后比对，同样必需）")
                return 1

    os.makedirs(work, exist_ok=True)
    for folder, base in targets:
        staged_enc = os.path.join(stage, base + ".enc.db")
        staged_plain = os.path.join(stage, base + ".db")
        live = os.path.join(acc_dir, folder, base + ".db")
        live_folder = os.path.dirname(live)

        bak = wxdb.backup_files(live, backup)
        print(f"  备份 -> {bak}  ({os.listdir(bak)})")
        wxdb.install_db(staged_enc, live)
        print(f"  已写入 {live}  ({os.path.getsize(live)} 字节)")

        check = wbverify.verify_roundtrip(
            live, key, staged_plain,
            os.path.join(work, f"_verify_{base}.db"),
            db_folder=live_folder, verbose=verbose,
        )
        try:
            os.remove(os.path.join(work, f"_verify_{base}.db"))
        except OSError:
            pass

        if not check["ok"]:
            failed = [f'{c["name"]}: {c["detail"]}' for c in check["checks"] if not c["ok"]]
            print("  写回后校验失败：")
            for item in failed:
                print("   -", item)
            try:
                restored = wbverify.rollback_from(bak, live_folder, db_name=base + ".db")
                print(f"  已用该次备份自动回滚（恢复 {len(restored)} 个文件）")
            except Exception as exc:  # noqa: BLE001
                print(f"  ⚠ 自动回滚也失败了，请手动把 {bak} 拷回 {live_folder}：{exc}")
            return 2
        print("  ", wbverify.summarize(check))

    print("\n完成：", len(targets), "个库已写入并通过校验。可以打开微信查看。")
    return 0


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(install_all())


if __name__ == "__main__":
    main()
