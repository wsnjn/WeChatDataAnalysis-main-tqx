"""等微信退出后自动执行 install_e12f.py（轮询 Weixin.exe）。"""
import subprocess
import sys
import time

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

PY = sys.executable
INSTALLER = r"D:\weflow\wxedit\install_e12f.py"
LOG = r"D:\weflow\wxedit\auto_install.log"


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    open(LOG, "w", encoding="utf-8").close()
    log("等待微信退出……（关掉微信后会自动写入）")
    deadline = time.time() + 1800
    while time.time() < deadline:
        if not wxdb.wechat_running():
            log("检测到微信已退出，开始写入")
            time.sleep(1.5)
            r = subprocess.run([PY, INSTALLER], capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
            for line in (r.stdout or "").splitlines():
                log("  " + line)
            if r.returncode != 0:
                log("写入失败: " + (r.stderr or "")[-400:])
            log("DONE")
            return
        time.sleep(1.0)
    log("超时 30 分钟，未检测到微信退出")


if __name__ == "__main__":
    main()
