"""从导出的 messages.xlsx 里解析所有「合并转发」记录，汇总成完整语料。"""
import html
import json
import os
import re
import sys
from collections import Counter

from openpyxl import load_workbook

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SRC = (r"D:\weflow\聊天记录\六六和_六_六_"
       r"\wechat_chat_export_wxid_tgz58hoa8ggp22_20261123_143538_39321c45799d"
       r"\conversations\0001_六六_wxid_a4gwmrninstg22_48292ac9\messages.xlsx")
OUT = r"D:\weflow\wxedit\profiles\corpus_liuliu_streamer.txt"


def parse_record(cell: str):
    """从一个单元格里提取 (title, [(time, sender, text)])"""
    m = re.search(r"<recorditem>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</recorditem>", cell, re.S)
    body = m.group(1) if m else cell
    title = re.search(r"<title>(.*?)</title>", body, re.S)
    items = []
    for it in re.findall(r"<dataitem.*?</dataitem>", body, re.S):
        name = re.search(r"<sourcename>(.*?)</sourcename>", it, re.S)
        time = re.search(r"<sourcetime>(.*?)</sourcetime>", it, re.S)
        desc = re.search(r"<datadesc>(.*?)</datadesc>", it, re.S)
        if not (name and desc):
            continue
        text = html.unescape(desc.group(1))
        text = text.replace("&#x20;", " ").replace("&#x0A;", "\n").replace("&#x0D;", "")
        items.append((html.unescape(time.group(1)).strip() if time else "",
                      html.unescape(name.group(1)).strip(), text.strip()))
    return (html.unescape(title.group(1)).strip() if title else ""), items


def main():
    wb = load_workbook(SRC, read_only=True)
    ws = wb["消息"]
    records = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        cell = str(row[4] or "")
        if "<recorditem>" not in cell:
            continue
        title, items = parse_record(cell)
        if items:
            records.append((row[1], title, items))
    print(f"合并记录 {len(records)} 条")
    all_items = []
    for _, title, items in records:
        print(f"  {title[:46]:48} {len(items):3} 条")
        all_items.extend(items)
    # 去重（同时间+同人+同内容 只留一条）
    seen, uniq = set(), []
    for t, n, x in all_items:
        k = (t, n, x)
        if k in seen:
            continue
        seen.add(k)
        uniq.append((t, n, x))
    uniq.sort(key=lambda r: r[0])
    print(f"\n总条目 {len(all_items)}，去重后 {len(uniq)}")
    print("参与者:", dict(Counter(n for _, n, _ in uniq).most_common(8)))
    times = [t for t, _, _ in uniq if t]
    if times:
        print("时间范围:", min(times), "~", max(times))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        for t, n, x in uniq:
            fh.write(f"{t} {n}: {x.replace(chr(10), ' ').strip()}\n")
    print("已写出:", OUT)


if __name__ == "__main__":
    main()
