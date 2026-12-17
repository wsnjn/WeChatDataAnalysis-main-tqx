"""按当前账号实况重建：图片库（7 张）+ 表情包库（35 个）。"""
import glob
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import library as lib
import wxdb
import zstandard

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
ACC = "wxid_a4gwmrninstg22_e12f"
KEY = CFG["keys"][ACC]
ACC_DIR = os.path.join(CFG.get("data_dir", r"D:\xwechat_files"), ACC)
LIB = lib.LIB
IMG_KEY = "f38219834c241606"


def main():
    print("=== 1) 清理旧的图片库缓存 ===")
    removed = 0
    for f in glob.glob(os.path.join(LIB, "*.jpg")):
        os.remove(f)
        removed += 1
    for f in glob.glob(os.path.join(LIB, "index_*.json")):
        os.remove(f)
        removed += 1
    print(f"  已删除 {removed} 个旧预览/索引（imported 目录保留）")

    print("=== 2) 重建图片库（扫当前账号 .dat）===")
    r = lib.build(ACC, IMG_KEY)
    print("  build:", {k: r[k] for k in ("count", "kinds", "previews")})
    d = lib.decrypt_previews(ACC, IMG_KEY, 0x56)
    print("  解密预览:", d)

    # 去重：<md5>.dat 与 <md5>_t.dat / _h.dat 是同一条消息的不同变体
    idx_path = os.path.join(LIB, f"index_{ACC}.json")
    idx = json.load(open(idx_path, encoding="utf-8"))
    best = {}
    for e in idx["entries"]:
        if e["kind"] != "image":
            continue
        md5 = e["md5"]
        base = md5[:-2] if md5.endswith("_t") or md5.endswith("_h") else md5
        variant = md5[-1] if md5.endswith("_t") or md5.endswith("_h") else ""
        cur = best.get(base)
        # 优先保留主图（无后缀）
        if cur is None or (cur.get("variant") and not variant):
            e["variant"] = variant
            e["base_md5"] = base
            best[base] = e
    uniq = list(best.values())
    idx["entries"] = uniq
    json.dump(idx, open(idx_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    imgs = uniq
    print(f"  图片库条目（去重后）: {len(imgs)} 张")

    print("=== 3) 重建表情包库（按消息实际用到的 md5）===")
    tmp = os.path.join(tempfile.gettempdir(), "_stk.db")
    wxdb.decrypt_db(os.path.join(ACC_DIR, "db_storage", "message", "message_0.db"), KEY, tmp)
    con = sqlite3.connect(tmp)
    tables = [r[0] for r in con.execute(
        "select name from sqlite_master where type='table' and name like 'Msg_%'")]
    used, total_msgs = [], 0
    for t in tables:
        for (body,) in con.execute(f'select message_content from "{t}" where (local_type & 4294967295)=47'):
            total_msgs += 1
            b = body
            if isinstance(b, (bytes, bytearray)):
                try:
                    b = zstandard.ZstdDecompressor().decompress(bytes(b), max_output_size=1 << 20)
                except Exception:  # noqa: BLE001
                    b = bytes(b)
            s = b.decode("utf-8", "replace") if isinstance(b, (bytes, bytearray)) else str(b)
            m = re.search(r'md5="([0-9a-f]{32})"', s)
            if m and m.group(1) not in used:
                used.append(m.group(1))
    con.close()
    os.remove(tmp)
    print(f"  表情消息 {total_msgs} 条，不同 md5 {len(used)} 个")

    stk_dir = os.path.join(LIB, "stickers", ACC)
    if os.path.isdir(stk_dir):
        shutil.rmtree(stk_dir)
    os.makedirs(stk_dir, exist_ok=True)
    persist = os.path.join(ACC_DIR, "business", "emoticon", "Persist")
    copied, missing = 0, []
    entries = []
    for md5 in used:
        hit = glob.glob(os.path.join(persist, "*", md5))
        if not hit:
            missing.append(md5)
            continue
        src = hit[0]
        dst = os.path.join(stk_dir, md5)
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
            copied += 1
        entries.append({"md5": md5, "size": os.path.getsize(dst),
                        "file": os.path.relpath(dst, LIB)})
    with open(os.path.join(LIB, f"stickers_{ACC}.json"), "w", encoding="utf-8") as fh:
        json.dump({"account": ACC, "count": len(entries), "entries": entries}, fh,
                  ensure_ascii=False, indent=1)
    print(f"  表情库: {len(entries)} 个（新复制 {copied}，缺失 {len(missing)}）")
    if missing:
        print("   缺文件:", missing[:5])

    print("=== 4) 汇总 ===")
    print(f"  图片库  : {len(imgs)} 张")
    print(f"  表情包库: {len(entries)} 个")
    return 0


if __name__ == "__main__":
    sys.exit(main())
