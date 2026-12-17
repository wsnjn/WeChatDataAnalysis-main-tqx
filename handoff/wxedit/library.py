"""媒体素材库：扫描账户内所有图片/视频资源，建索引供网页版使用。

关键事实：同一个账号所有 .dat 用同一把密钥加密，所以
  * 无法解密预览（拿不到密钥）
  * 但可以把 A 的 .dat 字节覆盖到 B 的 .dat 文件名上，微信照样能解出来
    → 「换图」不需要密钥，只要库里存在这张图
"""
import hashlib
import json
import os
import re
import shutil
import struct
import sys
from datetime import datetime

try:                     # pythonw 下 sys.stdout 是 None，直接 reconfigure 会崩
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:        # noqa: BLE001
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "library")
DATA_DIR = r"D:\xwechat_files"
PLAIN_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


def dat_sizes(path: str):
    """解析 V2 头：返回 (明文大小, 类型标记) 或 None。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(20)
            size = os.path.getsize(path)
    except OSError:
        return None
    if len(head) < 15 or head[2:4] != b"V2":
        return None
    aes_size, xor_size = struct.unpack("<II", head[6:14])
    if aes_size > 1 << 20 or xor_size > 1 << 30:
        return None
    plain = aes_size + xor_size
    if plain <= 0 or plain > size:
        return None
    return plain


def scan_account(account: str):
    acc_dir = os.path.join(DATA_DIR, account)
    if not os.path.isdir(acc_dir):
        return []
    # 会话目录 md5 -> username
    dir2user = {}
    attach = os.path.join(acc_dir, "msg", "attach")
    for d in os.listdir(attach) if os.path.isdir(attach) else []:
        if os.path.isdir(os.path.join(attach, d)):
            dir2user[d] = None
    # 明文缓存：按大小和文件名尽量对应
    plain = []
    for root, _, files in os.walk(os.path.join(acc_dir, "cache")):
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext in PLAIN_EXT:
                p = os.path.join(root, f)
                try:
                    if os.path.getsize(p) >= 4096:
                        plain.append((os.path.splitext(f)[0], p))
                except OSError:
                    pass
    plain_by_stem = {s: p for s, p in plain}

    entries = []
    for root, _, files in os.walk(acc_dir):
        if "\\cache\\" in root and "_b.dat" not in "".join(files):
            pass
        for f in files:
            lower = f.lower()
            ext = os.path.splitext(lower)[1]
            path = os.path.join(root, f)
            if lower.endswith(".dat"):
                if lower.endswith("_t.dat"):
                    variant = "thumb"
                elif lower.endswith("_h.dat"):
                    variant = "hd"
                elif lower.endswith("_b.dat"):
                    variant = "bubble"
                else:
                    variant = "img"
                if variant == "thumb":
                    continue                     # 缩略图不单独成项
                md5 = re.sub(r"_(t|h|b)$", "", os.path.splitext(f)[0]).lower()
                sizes = dat_sizes(path)
                try:
                    fsize = os.path.getsize(path)
                    mtime = os.path.getmtime(path)
                except OSError:
                    continue
                thumb = os.path.join(root, os.path.splitext(f)[0] + "_t.dat")
                entries.append({
                    "md5": md5, "kind": "image", "variant": variant,
                    "path": path, "rel": os.path.relpath(path, acc_dir),
                    "file_size": fsize, "plain_size": sizes or 0,
                    "date": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"),
                    "dir": os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(path))))
                    if "attach" in path else "",
                    "has_thumb": os.path.exists(thumb),
                    "preview": None,
                })
            elif lower.endswith(".mp4"):
                stem = os.path.splitext(path)[0]
                cover = None
                for ext2 in (".jpg", ".png"):
                    cand = stem + ext2
                    if os.path.exists(cand):
                        cover = cand
                        break
                if not cover:
                    cand = stem + "_thumb.jpg"
                    cover = cand if os.path.exists(cand) else None
                entries.append({
                    "md5": os.path.splitext(f)[0].lower(), "kind": "video",
                    "variant": "video", "path": path, "rel": os.path.relpath(path, acc_dir),
                    "file_size": os.path.getsize(path), "plain_size": 0,
                    "date": datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M"),
                    "dir": "", "has_thumb": bool(cover), "preview_src": cover,
                    "preview": None,
                })
            elif ext in PLAIN_EXT:
                try:
                    size = os.path.getsize(path)
                except OSError:
                    continue
                if size < 4096:
                    continue
                entries.append({
                    "md5": os.path.splitext(f)[0].lower(), "kind": "plain",
                    "variant": "plain", "path": path, "rel": os.path.relpath(path, acc_dir),
                    "file_size": size, "plain_size": size,
                    "date": datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M"),
                    "dir": "", "has_thumb": True, "preview_src": path, "preview": None,
                })

    # 生成预览图（视频封面 / 明文图）
    os.makedirs(LIB, exist_ok=True)
    for e in entries:
        src = e.get("preview_src")
        if not src or not os.path.exists(src):
            continue
        try:
            from PIL import Image
            out = os.path.join(LIB, f"{e['md5']}_{e['kind']}.jpg")
            im = Image.open(src)
            im.thumbnail((420, 420))
            im.convert("RGB").save(out, "JPEG", quality=82)
            e["preview"] = out
        except Exception:  # noqa: BLE001
            e["preview"] = None

    entries.sort(key=lambda x: (x["kind"] != "image", x["date"]), reverse=True)
    return entries


def decrypt_dat(path: str, aes_key: str, xor_key: int = 0x88) -> bytes:
    """解开 V2 格式 .dat（按公开实现的结构）。

    布局: [6B 签名][4B aes_size][4B xor_size][1B pad]
          [aligned_aes_size 字节 AES-ECB(PKCS7)][raw 未加密][xor_size 字节 XOR]

    注意：
      * AES 段长度要 16 对齐（1024 → 1040），解密后 PKCS7 去填充
      * aes_key 是 16 个 ASCII 字符，直接 encode，不要 hex 解码
      * XOR 段的 key 若不确定，传 None 会自动探测
    """
    from Crypto.Cipher import AES
    from Crypto.Util import Padding
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) < 32 or data[:6] != bytes.fromhex("070856320807"):
        raise ValueError("不是 V2 格式的 .dat")
    aes_size, xor_size = struct.unpack_from("<LL", data, 6)
    aligned = aes_size + 16 if aes_size % 16 == 0 else aes_size + (16 - aes_size % 16)
    if 15 + aligned > len(data):
        raise ValueError("AES 段超出文件长度")
    key = str(aes_key).encode("ascii", "ignore")[:16]
    if len(key) < 16:
        raise ValueError("密钥不足 16 字节")
    aes = AES.new(key, AES.MODE_ECB)
    raw_aes = aes.decrypt(data[15:15 + aligned])
    try:
        dec_aes = Padding.unpad(raw_aes, AES.block_size)
    except ValueError:
        dec_aes = raw_aes
    # 快速失败：AES 段解出来不像图片就说明密钥错，不必再试 256 个 XOR key
    head4 = dec_aes[:4]
    if not (head4[:3] == b"\xff\xd8\xff" or head4 == b"\x89PNG" or head4[:3] == b"GIF"
            or head4 == b"RIFF" or head4 == b"wxgf" or head4[:4] == b"\x00\x00\x00"):
        raise ValueError("AES 密钥不正确（解出的头部不是图片格式）")
    offset = 15 + aligned
    raw_end = len(data) - xor_size
    raw = data[offset:raw_end] if offset < raw_end else b""
    tail = data[raw_end:]

    def build(k):
        return dec_aes + raw + bytes(b ^ k for b in tail)

    if xor_key is None:
        for k in range(256):
            cand = build(k)
            if cand[:3] == b"\xff\xd8\xff" and cand[-2:] == b"\xff\xd9":
                return cand
            if cand[:4] == b"\x89PNG" and b"IEND" in cand[-12:]:
                return cand
        return build(0x88)
    return build(int(xor_key))


def detect_image(plain: bytes) -> str:
    if plain[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if plain[:4] == b"\x89PNG":
        return "png"
    if plain[:3] == b"GIF":
        return "gif"
    if plain[:4] == b"RIFF" and plain[8:12] == b"WEBP":
        return "webp"
    if plain[:4] == b"wxgf":
        return "wxgf"
    return ""


def build(account: str, aes_key: str = "") -> dict:
    entries = scan_account(account)
    os.makedirs(LIB, exist_ok=True)
    out = os.path.join(LIB, f"index_{account}.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"account": account, "built": datetime.now().isoformat(timespec="seconds"),
                   "entries": entries}, fh, ensure_ascii=False, indent=1)
    kinds = {}
    for e in entries:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    previews = sum(1 for e in entries if e["preview"])
    return {"account": account, "count": len(entries), "kinds": kinds,
            "previews": previews, "index": out}


def encrypt_dat(plain: bytes, aes_key: str, xor_key: int = 0x56) -> bytes:
    """把任意图片字节打包成微信 V2 格式 .dat（加密方向）。

    布局：[6B 签名][4B aes_size][4B xor_size][1B pad][AES 段 16 对齐+PKCS7][XOR 段]
    取前 1024 字节做 AES（补齐到 1040），其余整段 XOR。
    """
    from Crypto.Cipher import AES
    from Crypto.Util import Padding
    if len(plain) <= 1024:
        # 太小的图：整段走 AES
        aes_size = len(plain) - (len(plain) % 16)
        aes_size = max(16, aes_size)
        rest = plain[aes_size:]
    else:
        aes_size = 1024
        rest = plain[aes_size:]
    key = str(aes_key).encode("ascii", "ignore")[:16]
    if len(key) < 16:
        raise ValueError("密钥不足 16 字节")
    aes = AES.new(key, AES.MODE_ECB)
    head_plain = plain[:aes_size]
    if aes_size % 16:
        raise ValueError("aes_size 未对齐")
    enc_aes = aes.encrypt(Padding.pad(head_plain, 16))
    enc_xor = bytes(b ^ int(xor_key) for b in rest)
    header = bytes.fromhex("070856320807") + struct.pack("<LL", aes_size, len(rest)) + b"\x01"
    return header + enc_aes + enc_xor


def import_image(src_path: str, account: str, aes_key: str, xor_key: int = 0x56) -> dict:
    """把本地图片加密成 .dat 放进素材库，返回索引条目。"""
    from PIL import Image
    import io
    with open(src_path, "rb") as fh:
        raw = fh.read()
    # 统一转成 JPEG，保证微信能解
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=92)
        plain = buf.getvalue()
        dims = im.size
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"不是可识别的图片: {exc}") from exc
    dat = encrypt_dat(plain, aes_key, xor_key)
    md5 = hashlib.md5(plain).hexdigest()
    outdir = os.path.join(LIB, "imported")
    os.makedirs(outdir, exist_ok=True)
    dat_path = os.path.join(outdir, md5 + ".dat")
    with open(dat_path, "wb") as fh:
        fh.write(dat)
    # 自检：解密回来必须和明文一致
    back = decrypt_dat(dat_path, aes_key, int(xor_key))
    if back != plain:
        raise ValueError("加密自检失败（解密结果不一致）")
    prev = os.path.join(LIB, f"{md5}_image.jpg")
    thumb = im.copy()
    thumb.thumbnail((420, 420))
    thumb.convert("RGB").save(prev, "JPEG", quality=82)
    entry = {
        "md5": md5, "kind": "image", "variant": "imported",
        "path": dat_path, "rel": os.path.join("imported", md5 + ".dat"),
        "file_size": len(dat), "plain_size": len(plain),
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "dir": "", "has_thumb": True, "preview": prev,
        "format": "jpeg", "dims": list(dims), "imported": True,
    }
    # 写进索引
    index = os.path.join(LIB, f"index_{account}.json")
    data = {"account": account, "entries": []}
    if os.path.exists(index):
        try:
            with open(index, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:  # noqa: BLE001
            pass
    data.setdefault("entries", []).insert(0, entry)
    with open(index, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    return entry


def decrypt_previews(account: str, aes_key: str, xor_key: int = None) -> dict:
    """有密钥时：解开所有加密 .dat，生成真实缩略图。"""
    if not xor_key:
        # 先查派生结果里的 xor，避免逐文件暴力试 256 个
        try:
            with open(os.path.join(LIB, "image_keys.json"), encoding="utf-8") as fh:
                meta = json.load(fh).get(account) or {}
            xor_key = int(meta.get("xor", 0)) or None
        except Exception:  # noqa: BLE001
            xor_key = None
    path = os.path.join(LIB, f"index_{account}.json")
    if not os.path.exists(path):
        build(account, aes_key)
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    entries = data["entries"]
    ok = fail = 0
    for e in entries:
        if e["kind"] != "image" or not e.get("path") or not os.path.exists(e["path"]):
            continue
        out = os.path.join(LIB, f"{e['md5']}_image.jpg")
        try:
            plain = None
            for k in ([xor_key] if xor_key is not None else []) + [None, 0x88]:
                try:
                    plain = decrypt_dat(e["path"], aes_key, k)
                    break
                except Exception:
                    continue
            if plain is None:
                raise ValueError("解不开")
            kind = detect_image(plain)
            e["format"] = kind
            e["plain_size"] = e.get("plain_size") or len(plain)
            if kind in ("jpeg", "png", "gif", "webp"):
                from PIL import Image
                import io
                im = Image.open(io.BytesIO(plain))
                im.thumbnail((420, 420))
                im.convert("RGB").save(out, "JPEG", quality=82)
                e["preview"] = out
                e["has_thumb"] = True
            ok += 1
        except Exception as exc:  # noqa: BLE001
            e["decrypt_error"] = str(exc)[:80]
            fail += 1
    data["decrypted"] = {"ok": ok, "fail": fail, "at": datetime.now().isoformat(timespec="seconds")}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    return {"ok": ok, "fail": fail, "previews": sum(1 for e in entries if e.get("preview"))}


if __name__ == "__main__":
    acc = sys.argv[1] if len(sys.argv) > 1 else "wxid_a4gwmrninstg22_e12f"
    r = build(acc)
    print(f"素材库: {r['count']} 项 {r['kinds']}，可预览 {r['previews']} 项")
    print("索引:", r["index"])
