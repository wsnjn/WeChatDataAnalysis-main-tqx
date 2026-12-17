"""在账号目录的小文件里找疑似 AES 密钥（32 位十六进制或 16 字节块），用 .dat 首块验证。"""
import os
import re
import struct
import sys

from Crypto.Cipher import AES

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ACCOUNTS = [r"D:\xwechat_files\wxid_a4gwmrninstg22_e12f",
            r"D:\xwechat_files\wxid_z4835krqa8pq12_b0b3",
            r"D:\xwechat_files\all_users"]
HEX_RE = re.compile(rb"[0-9a-fA-F]{32}")
SIGS = {b"\xff\xd8\xff": "jpeg", b"\x89PNG": "png", b"GIF8": "gif", b"RIFF": "webp", b"wxgf": "wxgf"}


def collect_cts(acc, limit=6):
    out = {}
    for root, _, files in os.walk(acc):
        for f in files:
            if not f.lower().endswith(".dat"):
                continue
            try:
                with open(os.path.join(root, f), "rb") as fh:
                    head = fh.read(32)
            except OSError:
                continue
            if len(head) < 32 or head[2:4] != b"V2":
                continue
            out[head[15:31]] = out.get(head[15:31], 0) + 1
    return sorted(out.items(), key=lambda x: -x[1])[:limit]


def matches(plain):
    for sig, name in SIGS.items():
        if plain.startswith(sig):
            return name
    if plain[4:8] == b"ftyp":
        return "mp4"
    return ""


def try_key(key, cts, need=2):
    aes = AES.new(key, AES.MODE_ECB)
    kinds = []
    for ct, _ in cts:
        for variant in (ct, bytes(b ^ 0x56 for b in ct)):
            try:
                p = aes.decrypt(variant)
            except Exception:  # noqa: BLE001
                continue
            k = matches(p)
            if k:
                kinds.append(k)
                break
    return len(kinds) >= need, kinds


def main():
    hits = []
    tested = 0
    for acc in ACCOUNTS:
        if not os.path.isdir(acc):
            continue
        cts = collect_cts(acc)
        print(f"{os.path.basename(acc)}: {len(cts)} 种首块")
        for root, dirs, files in os.walk(acc):
            dirs[:] = [d for d in dirs if d not in ("msg", "cache", "FileStorage", "Video")]
            for f in files:
                p = os.path.join(root, f)
                try:
                    if os.path.getsize(p) > 2 * 1024 * 1024:
                        continue
                    with open(p, "rb") as fh:
                        data = fh.read()
                except OSError:
                    continue
                for m in HEX_RE.finditer(data):
                    try:
                        key = bytes.fromhex(m.group().decode())
                    except ValueError:
                        continue
                    tested += 1
                    ok, kinds = try_key(key, cts, need=2)
                    if ok:
                        print(f"  ★ 命中 {key.hex()} 来自 {os.path.relpath(p, acc)}  {kinds}")
                        hits.append((key.hex(), os.path.relpath(p, acc)))
                # 16 字节原始块（步长 4）
                for i in range(0, max(0, len(data) - 16), 4):
                    key = data[i:i + 16]
                    tested += 1
                    ok, kinds = try_key(key, cts, need=2)
                    if ok:
                        print(f"  ★ 命中 {key.hex()} 来自 {os.path.relpath(p, acc)}@0x{i:x}  {kinds}")
                        hits.append((key.hex(), f"{os.path.relpath(p, acc)}@0x{i:x}"))
    print(f"\n共测试 {tested} 个候选，命中 {len(hits)} 个")
    return hits


if __name__ == "__main__":
    main()
