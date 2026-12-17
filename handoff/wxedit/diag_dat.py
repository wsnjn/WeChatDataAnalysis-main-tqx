"""诊断：.dat 结构 + 密钥矩阵尝试 + 找出明文图片缓存。"""
import hashlib
import os
import struct
import sys

from Crypto.Cipher import AES

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ACC = r"D:\xwechat_files\wxid_a4gwmrninstg22_e12f"
KNOWN_AES = "f38219834c241606"
XOR_KEY = 0x56
HEADERS = {b"\xff\xd8\xff": "JPEG", b"\x89PNG": "PNG", b"GIF8": "GIF", b"RIFF": "WEBP",
           b"wxgf": "WXGF", b"\x00\x00\x00": "MP4?"}


def find_dats(limit=8):
    out = []
    for root, _, files in os.walk(os.path.join(ACC, "msg", "attach")):
        for f in files:
            if f.endswith(".dat") and not f.endswith("_t.dat") and not f.endswith("_h.dat"):
                out.append(os.path.join(root, f))
    out.sort(key=lambda p: -os.path.getsize(p))
    return out[:limit]


def key_candidates():
    k = KNOWN_AES
    raw = bytes.fromhex(k)
    cands = {
        "8字节原样+0填充": raw + b"\x00" * 8,
        "8字节重复": raw + raw,
        "ascii16": k.encode()[:16].ljust(16, b"\x00"),
        "md5(raw)": hashlib.md5(raw).digest(),
        "md5(hex)": hashlib.md5(k.encode()).digest(),
        "sha256(raw)[:16]": hashlib.sha256(raw).digest()[:16],
        "全0": b"\x00" * 16,
    }
    return cands


def try_decrypt(blob):
    """返回 [(说明, 明文前16字节)]"""
    results = []
    # V2: 15 字节头（6 签名 + aes_size + xor_size + pad），AES 段从 15 开始
    for off in (15, 16, 31):
        if len(blob) < off + 32:
            continue
        try:
            aes_size, xor_size = struct.unpack("<II", blob[6:14])
        except struct.error:
            aes_size = xor_size = 0
        seg = blob[off:off + 16]
        for name, key in key_candidates().items():
            for xor_first in (True, False):
                data = seg
                if xor_first:
                    data = bytes(b ^ XOR_KEY for b in data)
                try:
                    plain = AES.new(key, AES.MODE_ECB).decrypt(data)
                except Exception:  # noqa: BLE001
                    continue
                if not xor_first:
                    plain2 = bytes(b ^ XOR_KEY for b in plain)
                else:
                    plain2 = plain
                for tag, pl in (("", plain), ("+xor", plain2)):
                    for sig, label in HEADERS.items():
                        if pl.startswith(sig):
                            results.append((f"off={off} key={name}{tag} -> {label}", pl))
        # 记录头部数值
        results.append((f"off={off} aes_size={aes_size} xor_size={xor_size}", b""))
    return results


def main():
    dats = find_dats()
    print(f"找到 {len(dats)} 个原图 .dat")
    for p in dats[:4]:
        size = os.path.getsize(p)
        with open(p, "rb") as fh:
            head = fh.read(40)
        print(f"\n=== {os.path.relpath(p, ACC)}  {size} B")
        print("  头20字节:", head[:20].hex(), "  签名:", head[:6])
        try:
            aes_size, xor_size = struct.unpack("<II", head[6:14])
            print(f"  aes_size={aes_size} xor_size={xor_size} pad={head[14]}")
            print(f"  推算: 15+{aes_size}+{xor_size} = {15 + aes_size + xor_size} (文件 {size})")
        except struct.error:
            print("  头解析失败")
        res = try_decrypt(head)
        hit = [r for r in res if r[1]]
        print("  密钥尝试:", hit if hit else "全部失败")
        for r in res[:3]:
            if not r[1]:
                print("   ", r[0])

    print("\n=== 找明文图片缓存 ===")
    sigs = {b"\xff\xd8\xff": "JPEG", b"\x89PNG\r\n\x1a\n": "PNG", b"GIF89a": "GIF", b"GIF87a": "GIF"}
    roots = [ACC, os.path.join(os.path.expandvars("%TEMP%"), "wechat"), os.path.expandvars("%TEMP%")]
    found = 0
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, _, files in os.walk(root):
            for f in files:
                if found > 12:
                    break
                if os.path.splitext(f)[1].lower() not in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".dat"):
                    continue
                p = os.path.join(dirpath, f)
                try:
                    if os.path.getsize(p) < 2048:
                        continue
                    with open(p, "rb") as fh:
                        head = fh.read(8)
                except OSError:
                    continue
                for sig, label in sigs.items():
                    if head.startswith(sig):
                        print(f"  {label}: {p} ({os.path.getsize(p)} B)")
                        found += 1
                        break
    print("  明文图片数:", found)


if __name__ == "__main__":
    main()
