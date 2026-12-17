"""从微信进程内存里提取数据库密钥（不靠暴力扫描）。

原理（参考 WeChatDataAnalysis 的 key_v4 思路，独立实现）：
  微信把数据库口令存在一个 32 字节的 std::string 里，其描述结构形如
      [8字节 指向字符串的指针][8字节 容量/长度区 其中一处为 0x20=32][0x2f=47]
  在进程内存里搜这个结构 → 读出指针 → 读 32 字节 → 用 PBKDF2+page1 HMAC 校验。

用法:
    python dbkey_extract.py --account wxid_xxx_yyyy     # 自动关联账号库校验
    python dbkey_extract.py --db D:\\...\\message_0.db
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import hashlib
import multiprocessing as mp
import os
import re
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import wxdb  # noqa: E402

DATA_DIR = r"D:\xwechat_files"

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
READABLE = 0x02 | 0x04 | 0x08 | 0x20 | 0x40 | 0x80


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("PartitionId", wt.WORD),
                ("RegionSize", ctypes.c_void_p), ("State", wt.DWORD),
                ("Protect", wt.DWORD), ("Type", wt.DWORD)]


k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
k32.ReadProcessMemory.restype = wt.BOOL
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]

# 6 个通配字节 + 10 个 0 + 0x20 + 7 个 0 + 0x2f + 7 个 0
PATTERN = re.compile(b".{6}\x00{10}\x20\x00{7}\x2f\x00{7}", re.S)


def regions(pid):
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return [], None
    out, addr, mbi = [], 0, MBI()
    while True:
        got = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
        if not got:
            break
        base, size = mbi.BaseAddress or 0, mbi.RegionSize or 0
        if size == 0:
            break
        if (mbi.State == MEM_COMMIT and (mbi.Protect & READABLE)
                and not (mbi.Protect & PAGE_GUARD) and not (mbi.Protect & PAGE_NOACCESS)):
            out.append((base, size))
        addr = base + size
        if addr > 0x7FFFFFFFFFFF:
            break
    return out, h


def read_mem(h, addr, size):
    buf = ctypes.create_string_buffer(size)
    got = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(got)):
        return b""
    return buf.raw[: got.value]


def scan_task(args):
    """在一个区域里找结构，返回候选指针列表。"""
    pid, base, size = args
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return []
    ptrs = []
    chunk = 4 * 1024 * 1024
    off = 0
    while off < size:
        n = min(chunk, size - off)
        data = read_mem(h, base + off, n)
        if data:
            for m in PATTERN.finditer(data):
                ptr = struct.unpack_from("<Q", data, m.start())[0]
                if 0x10000 < ptr < 0x7FFFFFFFFFFF:
                    ptrs.append(ptr)
        off += n
    k32.CloseHandle(h)
    return ptrs


def is_potential(key: bytes) -> bool:
    if len(key) != 32:
        return False
    if len(set(key)) < 15:
        return False
    if sum(32 <= b <= 126 for b in key) > 24:
        return False
    return True


def find_weixin_pids():
    import subprocess
    import json
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-Process Weixin -ErrorAction SilentlyContinue | "
                          "Sort-Object WorkingSet64 -Descending | Select-Object Id | ConvertTo-Json -Compress"],
                         capture_output=True, text=True)
    try:
        data = json.loads(out.stdout or "[]")
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [d["Id"] for d in data if isinstance(d, dict)]


def extract(db_path: str, procs=None):
    if not os.path.exists(db_path):
        print("数据库不存在:", db_path)
        return None
    with open(db_path, "rb") as fh:
        page1 = fh.read(wxdb.PAGE)
    pids = find_weixin_pids()
    if not pids:
        print("没有找到 Weixin.exe 进程")
        return None
    print("Weixin 进程:", pids)
    candidates = set()
    for pid in pids:
        regs, h = regions(pid)
        if h:
            k32.CloseHandle(h)
        total = sum(s for _, s in regs)
        print(f"进程 {pid}: {len(regs)} 个可读区 {total/1024/1024:.0f} MB")
        tasks = [(pid, b, s) for b, s in regs if s >= 4096]
        t0 = time.time()
        with mp.Pool(max(2, (mp.cpu_count() or 8) - 2)) as pool:
            for res in pool.imap_unordered(scan_task, tasks, chunksize=4):
                candidates.update(res)
        print(f"  结构命中 {len(candidates)} 个指针，用时 {time.time()-t0:.0f}s")
    if not candidates:
        print("没找到密钥结构（微信可能没登录该账号）")
        return None

    # 读 32 字节 + 过滤 + 校验
    pid = pids[0]
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    tried = 0
    for ptr in candidates:
        raw = read_mem(h, ptr, 32)
        if len(raw) != 32 or not is_potential(raw):
            continue
        tried += 1
        hexkey = raw.hex()
        try:
            wxdb.open_key(db_path, hexkey)
        except Exception:  # noqa: BLE001
            continue
        print(f"✓ 找到有效密钥（第 {tried} 个候选）")
        k32.CloseHandle(h)
        return hexkey
    k32.CloseHandle(h)
    print(f"校验了 {tried} 个候选，都不匹配（可能微信登录的不是这个账号）")
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account")
    ap.add_argument("--db")
    a = ap.parse_args()
    db = a.db
    if not db:
        if not a.account:
            print("需要 --account 或 --db")
            return 1
        db = os.path.join(DATA_DIR, a.account, "db_storage", "message", "message_0.db")
    key = extract(db)
    print("KEY:", key or "(未找到)")
    return 0 if key else 1


if __name__ == "__main__":
    mp.freeze_support()
    sys.exit(main())
