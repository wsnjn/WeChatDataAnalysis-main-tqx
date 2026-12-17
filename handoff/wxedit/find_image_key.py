"""派生微信 4.x 图片密钥（不需要读进程内存）。

算法（源自 lyrcsjy/wechat-decrypt 的公开说明）：
    xor_key  = uin & 0xFF
    aes_key  = md5(f"{uin}{wxid}").hexdigest()[:16]   # 16 个 ASCII 字符当 AES-128 密钥
其中 wxid 是去掉 "_<4位hex>" 后缀的账号 id；
uin 满足 md5(str(uin))[:4] == 目录名后缀（这就是目录名后缀的来历）。

用法: python find_image_key.py [账号目录...]
"""
import hashlib
import json
import multiprocessing as mp
import os
import re
import struct
import sys
import time
from collections import Counter

from Crypto.Cipher import AES

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

MAGICS = [b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"GIF8", b"RIFF", b"wxgf"]
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "library", "image_keys.json")


def normalize_wxid(dirname: str) -> str:
    m = re.match(r"^(wxid_[^_]+)", dirname, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.match(r"^(.+)_([a-zA-Z0-9]{4})$", dirname)
    return m.group(1) if m else dirname


def suffix_of(dirname: str) -> str:
    m = re.match(r"^.+_([0-9a-fA-F]{4})$", dirname)
    return m.group(1).lower() if m else ""


def collect_templates(acc, limit=3):
    """取几个 V2 .dat 的 [0xF:0x1F] 密文做验证模板。"""
    out = {}
    for root, _, files in os.walk(acc):
        for f in files:
            if not f.lower().endswith(".dat"):
                continue
            p = os.path.join(root, f)
            try:
                with open(p, "rb") as fh:
                    head = fh.read(32)
                    fh.seek(-1, 2)
                    last = fh.read(1)
            except OSError:
                continue
            if len(head) < 32 or head[:6] != bytes.fromhex("070856320807"):
                continue
            out.setdefault(head[15:31], []).append(last[0] if last else 0)
    ordered = sorted(out.items(), key=lambda x: -len(x[1]))[:limit]
    lasts = [b for _, v in ordered for b in v]
    xor_vote = Counter(b ^ 0xD9 for b in lasts).most_common(1)[0][0] if lasts else None
    return [ct for ct, _ in ordered], xor_vote


def _worker(args):
    start, step, stop, target = args
    out = []
    md5 = hashlib.md5
    for uin in range(start, stop, step):
        if md5(str(uin).encode()).hexdigest()[:4] == target:
            out.append(uin)
    return out


def brute_uin(suffix, xor_key, procs=12):
    """枚举 uin 使 md5(str(uin))[:4]==suffix（并按 xor_key 过滤低位）。"""
    n = 2 ** 32
    starts = [(xor_key + 256 * i, 256, n, suffix) for i in range(procs)]
    out = []
    with mp.Pool(procs) as pool:
        for res in pool.imap_unordered(_worker, starts):
            out.extend(res)
    return sorted(out)


def verify(aes_ascii, templates, need=2):
    key = aes_ascii.encode()[:16]
    if len(key) < 16:
        return 0, []
    aes = AES.new(key, AES.MODE_ECB)
    kinds = []
    for ct in templates:
        try:
            plain = aes.decrypt(ct)
        except Exception:  # noqa: BLE001
            continue
        kind = next((m for m in ("jpeg", "png", "gif", "webp", "wxgf")
                     if plain.startswith({"jpeg": b"\xff\xd8\xff", "png": b"\x89PNG",
                                          "gif": b"GIF8", "webp": b"RIFF", "wxgf": b"wxgf"}[m])), "")
        kinds.append(kind)
    return sum(1 for k in kinds if k), kinds


def solve(acc):
    dirname = os.path.basename(acc.rstrip("\\/"))
    wxid = normalize_wxid(dirname)
    suffix = suffix_of(dirname)
    templates, xor_vote = collect_templates(acc)
    print(f"\n=== {dirname}")
    print(f"  wxid={wxid} 目录后缀={suffix} 模板={len(templates)} 个 xor推测={hex(xor_vote) if xor_vote else None}")
    if not suffix:
        print("  目录名没有 _<4hex> 后缀，跳过")
        return None
    t0 = time.time()
    cands = brute_uin(suffix, xor_vote if xor_vote is not None else 0)
    print(f"  uin 候选 {len(cands)} 个（{time.time()-t0:.0f}s）")
    hits = []
    for uin in cands:
        aes_ascii = hashlib.md5(f"{uin}{wxid}".encode()).hexdigest()[:16]
        n, kinds = verify(aes_ascii, templates, need=2)
        if n >= 2:
            hits.append((uin, aes_ascii, kinds, uin & 0xFF))
    print(f"  通过验证: {len(hits)} 个")
    for uin, aes_ascii, kinds, xk in hits[:5]:
        print(f"    uin={uin} xor=0x{xk:02x} aes={aes_ascii} {kinds}")
    return hits


def main():
    accs = sys.argv[1:] or [
        r"D:\xwechat_files\wxid_a4gwmrninstg22_e12f",
        r"D:\xwechat_files\wxid_z4835krqa8pq12_b0b3",
    ]
    result = {}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as fh:
                result = json.load(fh)
        except Exception:  # noqa: BLE001
            result = {}
    for acc in accs:
        if not os.path.isdir(acc):
            print("跳过（不存在）:", acc)
            continue
        hits = solve(acc)
        if hits:
            uin, aes_ascii, kinds, xk = hits[0]
            result[os.path.basename(acc.rstrip("\\/"))] = {
                "uin": uin, "xor": xk, "aes": aes_ascii,
                "verified_with": kinds, "found": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    print("\n写入", OUT)
    print(json.dumps(result, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    mp.freeze_support()
    main()
