"""统计账户里的媒体素材：加密 .dat、明文缓存、视频封面。"""
import os
import struct
import sys
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ACC = r"D:\xwechat_files\wxid_a4gwmrninstg22_e12f"


def scan():
    stats = Counter()
    samples = {}
    for root, _, files in os.walk(ACC):
        for f in files:
            p = os.path.join(root, f)
            rel = os.path.relpath(p, ACC)
            ext = os.path.splitext(f)[1].lower()
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            if f.endswith("_t.dat"):
                stats["缩略图 .dat"] += 1
                samples.setdefault("缩略图 .dat", rel)
            elif f.endswith("_h.dat"):
                stats["高清 .dat"] += 1
                samples.setdefault("高清 .dat", rel)
            elif ext == ".dat":
                stats["原图 .dat"] += 1
                samples.setdefault("原图 .dat", rel)
            elif ext in (".mp4",):
                stats["视频 .mp4"] += 1
                samples.setdefault("视频 .mp4", rel)
            elif ext in (".jpg", ".jpeg", ".png", ".gif", ".webp"):
                # 只统计够大的（排除头像/图标）
                if size >= 4096:
                    stats[f"明文 {ext[1:]}"] += 1
                    samples.setdefault(f"明文 {ext[1:]}", rel)
    print("账户:", ACC)
    for k, v in stats.most_common():
        print(f"  {k:12} {v:5} 个   例: {samples.get(k)}")
    print(f"  {'合计':12} {sum(stats.values()):5} 个")


if __name__ == "__main__":
    scan()
