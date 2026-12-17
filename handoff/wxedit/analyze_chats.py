"""识别聊天内容：未知类型样本、关键词频率、话题分布。"""
import hashlib
import os
import re
import sqlite3
import sys
from collections import Counter

sys.path.insert(0, r"D:\weflow\wxedit")
import app as ed  # noqa: E402

WORK = r"D:\weflow\wxedit\work"
SELF = "wxid_a4gwmrninstg22"

KEYWORDS = ["公会", "寄拍", "合同", "违约金", "抖音", "直播", "日结", "结算", "工资", "面试",
            "合作", "账号", "粉丝", "拍", "试镜", "模特", "签约", "入职", "电话", "微信",
            "你好", "谢谢", "多少钱", "价格", "免费", "正规", "骗子", "坑"]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    msg = sqlite3.connect(os.path.join(WORK, "message_message_0.db"))
    id2name = dict(msg.execute("select rowid, user_name from Name2Id").fetchall())
    tables = [r[0] for r in msg.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")]

    unknown = []
    kw = Counter()
    per_chat_kw = {}
    total = 0
    for t in tables:
        rows = msg.execute(f'select local_type, message_content, compress_content from "{t}"').fetchall()
        chat_kw = Counter()
        for mtype, content, comp in rows:
            total += 1
            if mtype in (244813135921, 10000, 3, 47, 50, 43, 34):
                if mtype == 244813135921 and len(unknown) < 3:
                    unknown.append((t[4:], mtype, str(ed.render(mtype, content, comp))[:400]))
                continue
            txt = ed.render(mtype, content, comp)
            for k in KEYWORDS:
                n = txt.count(k)
                if n:
                    kw[k] += n
                    chat_kw[k] += n
        if chat_kw:
            per_chat_kw[t] = chat_kw
    print(f"总消息 {total} 条，文本扫描完成\n")

    print("=== 未知类型 244813135921 样本 ===")
    for h, ty, txt in unknown:
        print(f"  [{h[:8]}] type={ty}\n    {txt[:300]}\n")

    print("=== 关键词频率（全账号）===")
    for k, n in kw.most_common(20):
        print(f"  {k:6} {n}")

    print("\n=== 每个会话最热关键词 ===")
    for t, c in sorted(per_chat_kw.items(), key=lambda x: -sum(x[1].values()))[:8]:
        print(f"  {t[4:12]}…  " + ", ".join(f"{k}×{v}" for k, v in c.most_common(5)))
    msg.close()


if __name__ == "__main__":
    main()
