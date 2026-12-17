"""解析「合并转发的聊天记录」消息，导出成可分析的文本。

用法: python parse_merged.py --account <账号目录名> --chat <wxid>
输出: profiles/merged_<chat>_<时间>.txt  (格式: YYYY-MM-DD HH:MM:SS 发送者: 内容)
"""
import argparse
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, r"D:\weflow\wxedit")
import wxdb  # noqa: E402

HERE = r"D:\weflow\wxedit"
OUTDIR = os.path.join(HERE, "profiles")
DATA = r"D:\xwechat_files"


def decode_content(content, comp):
    import zstandard
    raw = None
    for blob in (content, comp):
        if isinstance(blob, (bytes, bytearray)) and bytes(blob[:4]) == b"\x28\xb5\x2f\xfd":
            try:
                raw = zstandard.ZstdDecompressor().decompress(bytes(blob), max_output_size=1 << 24)
                break
            except Exception:  # noqa: BLE001
                continue
    if raw is None:
        raw = content if isinstance(content, (bytes, bytearray)) else str(content).encode()
    return raw.decode("utf-8", "replace")


def items_from_record(xml: str):
    """从 recorditem 里提取 (时间, 发送者, 内容) 列表。"""
    m = re.search(r"<recorditem>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</recorditem>", xml, re.S)
    body = m.group(1) if m else xml
    title = re.search(r"<title>(.*?)</title>", body, re.S)
    out = []
    for it in re.findall(r"<dataitem.*?</dataitem>", body, re.S):
        name = re.search(r"<sourcename>(.*?)</sourcename>", it, re.S)
        time = re.search(r"<sourcetime>(.*?)</sourcetime>", it, re.S)
        desc = re.search(r"<datadesc>(.*?)</datadesc>", it, re.S)
        if not (name and desc):
            continue
        text = html.unescape(desc.group(1))
        text = text.replace("&#x20;", " ").replace("&#x0A;", "\n").replace("&#x0D;", "")
        out.append((html.unescape(time.group(1)).strip() if time else "",
                    html.unescape(name.group(1)).strip(), text.strip()))
    return (html.unescape(title.group(1)).strip() if title else ""), out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", default="wxid_a4gwmrninstg22_e12f")
    ap.add_argument("--chat", required=True)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
    key = cfg["keys"][a.account]
    acc = os.path.join(DATA, a.account)
    tmp = os.path.join(tempfile.gettempdir(), "pm.db")
    wxdb.decrypt_db(os.path.join(acc, "db_storage", "message", "message_0.db"), key, tmp)
    con = sqlite3.connect(tmp)
    con.row_factory = sqlite3.Row
    table = "Msg_" + hashlib.md5(a.chat.encode()).hexdigest()
    ids = {r[0]: r[1] for r in con.execute("select rowid, user_name from Name2Id")}
    rows = con.execute(f'select local_id, local_type, create_time, real_sender_id, message_content, '
                       f'compress_content from "{table}" order by sort_seq').fetchall()
    print(f"会话 {a.chat}: {len(rows)} 条消息")
    total_items = 0
    records = []
    for r in rows:
        txt = decode_content(r["message_content"], r["compress_content"])
        if "<recorditem>" not in txt:
            continue
        title, items = items_from_record(txt)
        if items:
            records.append((r["create_time"], title, items))
            total_items += len(items)
            print(f"  合并记录 @ {datetime.fromtimestamp(r['create_time']):%m-%d %H:%M} "
                  f"《{title[:40]}》 {len(items)} 条")
    con.close()
    os.remove(tmp)
    if not records:
        print("没有找到合并转发的聊天记录")
        return
    os.makedirs(OUTDIR, exist_ok=True)
    out = os.path.join(OUTDIR, f"merged_{a.chat[:16]}_{datetime.now():%Y%m%d-%H%M}.txt")
    # 按转发时间顺序拼接，同名发送者保留原样
    lines = []
    for _, title, items in sorted(records, key=lambda x: x[0]):
        lines.append(f"### {title}")
        for t, name, text in items:
            text = text.replace("\n", " ").strip()
            lines.append(f"{t} {name}: {text}")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    names = sorted({n for _, _, items in records for _, n, _ in items})
    print(f"\n共 {len(records)} 条合并记录 / {total_items} 条消息")
    print("参与者:", "、".join(names))
    print("已导出:", out)


if __name__ == "__main__":
    main()
