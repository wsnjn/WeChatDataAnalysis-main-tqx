"""扫描微信进程内存，找能解开 .dat 首块的 AES-128 密钥。

用法:
    python imgkey_scan.py --selftest            自检（验证扫描管线）
    python imgkey_scan.py --pid 1234 --ct <hex> 扫描指定进程
    python imgkey_scan.py --auto                自动挑最大的 Weixin 进程
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import multiprocessing as mp
import os
import json
import random
import sys
import time

from Crypto.Cipher import AES

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
PAGE_READONLY = 0x02
PAGE_READWRITE = 0x04
PAGE_WRITECOPY = 0x08
PAGE_EXECUTE_READ = 0x20
PAGE_EXECUTE_READWRITE = 0x40
PAGE_EXECUTE_WRITECOPY = 0x80
READABLE = (PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY |
            PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY)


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
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                  ctypes.POINTER(ctypes.c_size_t)]


def readable_regions(pid):
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return []
    out = []
    addr = 0
    mbi = MBI()
    while True:
        got = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
        if not got:
            break
        base = mbi.BaseAddress or 0
        size = mbi.RegionSize or 0
        if size == 0:
            break
        if (mbi.State == MEM_COMMIT and (mbi.Protect & READABLE)
                and not (mbi.Protect & PAGE_GUARD) and not (mbi.Protect & PAGE_NOACCESS)):
            out.append((base, size))
        addr = base + size
        if addr > 0x7FFFFFFFFFFF:
            break
    k32.CloseHandle(h)
    return out


def matches(plain: bytes) -> str:
    if len(plain) < 12:
        return ""
    if plain[0] == 0xFF and plain[1] == 0xD8 and plain[2] == 0xFF:
        return "jpeg"
    if plain[:4] == b"\x89PNG":
        return "png"
    if plain[:3] == b"GIF":
        return "gif"
    if plain[:4] == b"RIFF":
        return "webp"
    if plain[4:8] == b"ftyp":
        return "mp4"
    if plain[:4] == b"wxgf":
        return "wxgf"
    return ""


def scan_slice(args):
    pid, base, size, ct_hex, stride = args
    ct = bytes.fromhex(ct_hex)
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return []
    hits = []
    buf_size = min(size, 4 * 1024 * 1024)
    buf = ctypes.create_string_buffer(buf_size)
    read = ctypes.c_size_t(0)
    offset = 0
    while offset < size:
        chunk = min(buf_size, size - offset)
        if not k32.ReadProcessMemory(h, ctypes.c_void_p(base + offset), buf, chunk, ctypes.byref(read)):
            offset += chunk
            continue
        data = buf.raw[:read.value]
        view = memoryview(data)
        for i in range(0, len(data) - 16, stride):
            key = view[i:i + 16].tobytes()
            try:
                plain = AES.new(key, AES.MODE_ECB).decrypt(ct)
            except ValueError:
                continue
            kind = matches(plain)
            if kind:
                hits.append((base + offset + i, key.hex(), kind))
        offset += chunk
    k32.CloseHandle(h)
    return hits


def run_scan(pid, ct_hex, stride=4, procs=None, min_region=1 << 20):
    regs = [(b, s) for b, s in readable_regions(pid) if s >= min_region]
    total = sum(s for _, s in regs)
    print(f"进程 {pid}: {len(regs)} 个可读区，共 {total/1024/1024:.0f} MB", flush=True)
    tasks = []
    for b, s in regs:
        # 每块不超过 64MB，便于并行
        step = 64 * 1024 * 1024
        off = 0
        while off < s:
            tasks.append((pid, b + off, min(step, s - off), ct_hex, stride))
            off += step
    procs = procs or max(4, (os.cpu_count() or 8) - 2)
    hits = []
    t0 = time.time()
    with mp.Pool(procs) as pool:
        for n, res in enumerate(pool.imap_unordered(scan_slice, tasks, chunksize=1), 1):
            if res:
                hits.extend(res)
                print("  命中:", res, flush=True)
            if n % 20 == 0 or n == len(tasks):
                done = sum(t[2] for t in tasks[:n])
                print(f"  {n}/{len(tasks)} 块 · {done/1024/1024:.0f} MB · {time.time()-t0:.0f}s", flush=True)
    return hits


def find_weixin_pids():
    import subprocess
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-Process Weixin -ErrorAction SilentlyContinue | "
                          "Sort-Object WorkingSet64 -Descending | "
                          "Select-Object -First 3 Id,WorkingSet64 | ConvertTo-Json -Compress"],
                         capture_output=True, text=True)
    import json
    try:
        data = json.loads(out.stdout or "[]")
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [(d["Id"], d.get("WorkingSet64", 0)) for d in data]


def collect_blocks(account_dir, limit=6):
    """收集该账号所有 .dat 的首块密文（用于交叉验证）。"""
    blocks = {}
    for root, _, files in os.walk(account_dir):
        for f in files:
            if not f.lower().endswith(".dat"):
                continue
            p = os.path.join(root, f)
            try:
                with open(p, "rb") as fh:
                    head = fh.read(32)
            except OSError:
                continue
            if len(head) < 32 or head[2:4] != b"V2":
                continue
            ct = head[15:31].hex()
            blocks[ct] = blocks.get(ct, 0) + 1
    ordered = sorted(blocks.items(), key=lambda x: -x[1])
    return [ct for ct, _ in ordered[:limit]]


def verify_key(key_hex, cts, need=2):
    """用多个不同密文块验证：至少 need 个解出合法图片头才算真密钥。"""
    from Crypto.Cipher import AES as AES2
    aes = AES2.new(bytes.fromhex(key_hex), AES2.MODE_ECB)
    kinds = []
    for ct in cts:
        try:
            kind = matches(aes.decrypt(bytes.fromhex(ct)))
        except Exception:  # noqa: BLE001
            kind = ""
        kinds.append(kind)
    return sum(1 for k in kinds if k) >= need, kinds


def selftest():
    print("自检：生成随机密钥 + 伪造密文，扫描本进程……")
    key = bytes(random.randrange(256) for _ in range(16))
    plain = (b"\xff\xd8\xff\xe0\x00\x10" + b"JFIF\x00\x01\x02").ljust(16, b"\x00")
    ct = AES.new(key, AES.MODE_ECB).encrypt(plain)
    # 把密钥撒进内存（多个副本 + 噪声）
    blobs = [os.urandom(4096) + key + os.urandom(4096) for _ in range(50)]
    ctypes.create_string_buffer(b"".join(blobs), 500 * 1024)
    pid = os.getpid()
    hits = run_scan(pid, ct.hex(), stride=1, procs=2, min_region=1 << 16)
    ok = any(h[1] == key.hex() for h in hits)
    print(f"自检结果: {'通过 ✅' if ok else '失败 ❌'}（期望密钥 {key.hex()}，命中 {len(hits)} 个）")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--pid", type=int)
    ap.add_argument("--ct")
    ap.add_argument("--stride", type=int, default=4)
    ap.add_argument("--verify-account", help="用该账号目录里所有 .dat 首块交叉验证候选密钥")
    ap.add_argument("--auto", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    ct = args.ct or "157057df63cbb6c8290949b2e4465c61"
    pid = args.pid
    if args.auto or not pid:
        cands = find_weixin_pids()
        if not cands:
            print("没有找到 Weixin.exe 进程，请先打开微信并查看一张图片")
            return 1
        for p, ws in cands:
            print(f"  Weixin PID {p} · {ws/1024/1024:.0f} MB")
        pid = cands[0][0]
    hits = run_scan(pid, ct, stride=args.stride)
    print(f"\n共命中 {len(hits)} 个候选密钥")
    if not hits:
        return 1
    cts = [ct]
    if args.verify_account:
        cts = collect_blocks(args.verify_account)
        print(f"交叉验证用 {len(cts)} 个密文块: {cts}")
    good = []
    for addr, key, kind in hits:
        ok, kinds = verify_key(key, cts, need=2)
        flag = "✅ 真密钥" if ok else "  (误报)"
        print(f"  {addr:#x}  {key}  {kinds}  {flag}")
        if ok:
            good.append(key)
    if good:
        print(f"\n找到 {len(good)} 个通过验证的密钥: {good}")
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "library", "image_keys.json")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        data = {}
        if os.path.exists(out):
            try:
                with open(out, encoding="utf-8") as fh:
                    data = json.load(fh)
            except Exception:  # noqa: BLE001
                data = {}
        for k in good:
            data[k] = {"verified_with": cts, "found": time.strftime("%Y-%m-%d %H:%M:%S")}
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        print("已写入", out)
    return 0 if good else 1


if __name__ == "__main__":
    mp.freeze_support()
    sys.exit(main())
