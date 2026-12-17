"""从真实聊天记录里提取「语言指纹」——用于给每个主播/运营建人设档案。

用法:
    python persona_profile.py --account wxid_a4gwmrninstg22_e12f --chat wxid_xxxx
    python persona_profile.py --file 导出.txt --me 六六        # 文本格式: 时间 发送者: 内容

输出: profiles/<chat>_<时间>.md
"""
import argparse
import collections
import hashlib
import json
import os
import re
import sqlite3
import statistics
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, r"D:\weflow\wxedit")
import library as lib  # noqa: E402
import wxdb  # noqa: E402

HERE = r"D:\weflow\wxedit"
OUTDIR = os.path.join(HERE, "profiles")
STOP = set("的 了 是 我 你 他 她 它 在 有 就 不 也 都 和 与 这 那 吧 啊 呢 吗 呀 哦 嗯 好 一个 什么 怎么 "
           "可以 不是 没有 我们 你们 他们 自己 现在 今天 明天 昨天 时候 这样 那样 因为 所以 但是 然后".split())


def load_all_my_msgs(account: str, exclude=None) -> list:
    exclude = set(exclude or [])
    """汇总该账号里「我」发过的所有文字消息（跨会话）。"""
    keys = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
    key = keys["keys"][account]
    acc_dir = os.path.join(r"D:\xwechat_files", account)
    tmp = os.path.join(tempfile.gettempdir(), "pp_all.db")
    wxdb.decrypt_db(os.path.join(acc_dir, "db_storage", "message", "message_0.db"), key, tmp)
    con = sqlite3.connect(tmp)
    ids = {r[0]: r[1] for r in con.execute("select rowid, user_name from Name2Id")}
    self_wxid = account.rsplit("_", 1)[0]
    out = []
    tables = [r[0] for r in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")]
    import zstandard
    for t in tables:
        if t in exclude:
            continue
        try:
            rows = con.execute(f'select local_type, create_time, real_sender_id, message_content, compress_content '
                               f'from "{t}" where local_type=1').fetchall()
        except sqlite3.Error:
            continue
        for lt, ts, sender, content, comp in rows:
            if ids.get(sender) != self_wxid:
                continue
            txt = content
            if isinstance(txt, (bytes, bytearray)) and bytes(txt[:4]) == b"\x28\xb5\x2f\xfd":
                try:
                    txt = zstandard.ZstdDecompressor().decompress(bytes(txt), max_output_size=1 << 22)
                except Exception:  # noqa: BLE001
                    continue
            if isinstance(txt, (bytes, bytearray)):
                txt = txt.decode("utf-8", "replace")
            if txt and not str(txt).startswith("<"):
                out.append({"ts": ts, "is_me": True, "type": 1, "text": str(txt)})
    con.close()
    os.remove(tmp)
    out.sort(key=lambda x: x["ts"])
    return out


def load_from_db(account: str, chat: str) -> list:
    """从账号库里直接读（先用 web 服务的 work 目录副本，没有再解密）。"""
    keys = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8-sig"))
    key = keys["keys"][account]
    acc_dir = os.path.join(r"D:\xwechat_files", account)
    tmp = os.path.join(tempfile.gettempdir(), "pp_msg.db")
    wxdb.decrypt_db(os.path.join(acc_dir, "db_storage", "message", "message_0.db"), key, tmp)
    con = sqlite3.connect(tmp)
    con.row_factory = sqlite3.Row
    table = "Msg_" + hashlib.md5(chat.encode()).hexdigest()
    ids = {r[0]: r[1] for r in con.execute("select rowid, user_name from Name2Id")}
    self_wxid = account.rsplit("_", 1)[0]
    rows = con.execute(
        f'select local_type, create_time, real_sender_id, message_content, compress_content '
        f'from "{table}" order by sort_seq').fetchall()
    out = []
    for r in rows:
        sender = ids.get(r["real_sender_id"], "")
        text = lib.decrypt_dat  # noqa: F841  (占位，下面用通用解压)
        content = r["message_content"]
        # zstd 内联压缩
        if isinstance(content, (bytes, bytearray)) and bytes(content[:4]) == b"\x28\xb5\x2f\xfd":
            import zstandard
            try:
                content = zstandard.ZstdDecompressor().decompress(bytes(content), max_output_size=1 << 22)
                content = content.decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                content = ""
        if isinstance(content, (bytes, bytearray)):
            content = content.decode("utf-8", "replace")
        out.append({"ts": r["create_time"], "is_me": sender == self_wxid,
                    "type": r["local_type"], "text": content or ""})
    con.close()
    os.remove(tmp)
    return out


def load_from_file(path: str, me: str) -> list:
    out = []
    pat = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?)\s+([^:：]{1,20})[:：]\s*(.*)$")
    for line in open(path, encoding="utf-8", errors="replace"):
        m = pat.match(line.strip())
        if not m:
            continue
        ts = m.group(1).replace("T", " ")
        try:
            t = int(datetime.strptime(ts if len(ts) > 16 else ts + ":00", "%Y-%m-%d %H:%M:%S").timestamp())
        except ValueError:
            continue
        out.append({"ts": t, "is_me": m.group(2).strip() == me, "type": 1, "text": m.group(3)})
    return out


def clean(text: str) -> str:
    t = re.sub(r"<[^>]+>", "", text or "")
    t = re.sub(r"https?://\S+", "[链接]", t)
    return t.strip()


def analyze(msgs: list, me_name: str, peer_name: str) -> dict:
    text_msgs = [m for m in msgs if m["type"] == 1 and clean(m["text"])]
    stats = {}
    for label, flag in ((me_name, True), (peer_name, False)):
        mine = [clean(m["text"]) for m in text_msgs if m["is_me"] == flag]
        if not mine:
            continue
        lens = [len(t) for t in mine]
        seg = collections.Counter()
        for n in lens:
            seg["1-3字" if n <= 3 else "4-8字" if n <= 8 else "9-20字" if n <= 20 else "20字以上"] += 1
        punct = {
            "问号": sum(t.count("?") + t.count("？") for t in mine),
            "感叹号": sum(t.count("!") + t.count("！") for t in mine),
            "省略号": sum(t.count("...") + t.count("…") for t in mine),
            "波浪号": sum(t.count("~") + t.count("～") for t in mine),
            "句号": sum(t.count("。") for t in mine),
        }
        emoji_face = sum(1 for t in mine if re.search(r"\[[^\]]{1,6}\]", t))
        # 高频词
        words = collections.Counter()
        for t in mine:
            for w in re.findall(r"[\u4e00-\u9fa5]{2,4}|[a-zA-Z]{2,}", t):
                if w not in STOP:
                    words[w] += 1
        # 口头禅：整句重复（只保留真正重复的）
        phrase = collections.Counter(t for t in mine if 2 <= len(t) <= 8)
        phrase_top = [(k, v) for k, v in phrase.most_common(30) if v >= 2][:12]
        # 句首/句尾习惯
        heads = collections.Counter(t[:2] for t in mine if len(t) >= 2)
        tails = collections.Counter(t[-2:] for t in mine if len(t) >= 2)
        stats[label] = {
            "条数": len(mine),
            "平均字数": round(statistics.mean(lens), 1),
            "字数中位数": statistics.median(lens),
            "最长": max(lens),
            "分段": dict(seg),
            "标点": punct,
            "带括号表情": emoji_face,
            "高频词": words.most_common(18),
            "重复短句": phrase_top,
            "句首": heads.most_common(8),
            "句尾": tails.most_common(8),
            "样例": [t for t in mine if len(t) > 6][:15],
        }
    # 节奏
    rhythm = {}
    for label, flag in ((me_name, True), (peer_name, False)):
        mine = [m for m in msgs if m["is_me"] == flag]
        if not mine:
            continue
        hours = collections.Counter(datetime.fromtimestamp(m["ts"]).hour for m in mine)
        # 连发：同一分钟内多条
        burst = 0
        prev = None
        for m in mine:
            if prev and m["ts"] - prev <= 60:
                burst += 1
            prev = m["ts"]
        # 回复时延（对方说完到我开口）
        lat = []
        other_last = None
        for m in msgs:
            if m["is_me"] != flag:
                other_last = m["ts"]
            elif other_last:
                d = m["ts"] - other_last
                if 0 < d < 3600:
                    lat.append(d)
                other_last = None
        rhythm[label] = {
            "活跃时段Top5": [f"{h}点×{n}" for h, n in hours.most_common(5)],
            "连发比例": f"{burst}/{len(mine)}",
            "回复中位秒": statistics.median(lat) if lat else None,
            "发起对话次数": sum(1 for i, m in enumerate(msgs)
                                if m["is_me"] == flag and (i == 0 or m["ts"] - msgs[i - 1]["ts"] > 1800)),
        }
    return {"统计": stats, "节奏": rhythm, "总数": len(msgs),
            "时间范围": (datetime.fromtimestamp(msgs[0]["ts"]).strftime("%Y-%m-%d"),
                     datetime.fromtimestamp(msgs[-1]["ts"]).strftime("%Y-%m-%d")) if msgs else ("", "")}


def render(profile: dict, me_name: str, peer_name: str, chat: str) -> str:
    s, r = profile["统计"], profile["节奏"]
    lines = [f"# 语言指纹档案 · {peer_name}", "",
             f"- 会话: `{chat}`", f"- 时间范围: {profile['时间范围'][0]} ~ {profile['时间范围'][1]}",
             f"- 消息总数: {profile['总数']}", ""]
    for name in (me_name, peer_name):
        if name not in s:
            continue
        d = s[name]
        lines += [f"## {name}", "",
                  f"- **平均字数 {d['平均字数']}（中位数 {d['字数中位数']}，最长 {d['最长']}）**",
                  f"- 长度分布: " + " / ".join(f"{k} {v}" for k, v in d["分段"].items()),
                  f"- 标点: " + "、".join(f"{k}{v}" for k, v in d["标点"].items()),
                  f"- 带 [表情] 的句子: {d['带括号表情']}",
                  f"- 节奏: 活跃 {', '.join(r[name]['活跃时段Top5'])}；连发 {r[name]['连发比例']}；"
                  f"回复中位 {r[name]['回复中位秒']} 秒；主动发起 {r[name]['发起对话次数']} 次",
                  "",
                  "**高频词**: " + "、".join(f"{w}×{n}" for w, n in d["高频词"]),
                  "",
                  "**重复短句（口头禅候选）**: "
                  + ("、".join(f"「{w}」×{n}" for w, n in d["重复短句"]) or "（无明显重复，偏一次性表达）"),
                  "",
                  "**句首习惯**: " + "、".join(f"{w}×{n}" for w, n in d["句首"]),
                  "**句尾习惯**: " + "、".join(f"{w}×{n}" for w, n in d["句尾"]),
                  "",
                  "**样例句**:"]
        for t in d["样例"]:
            lines.append(f"> {t}")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--account")
    ap.add_argument("--chat")
    ap.add_argument("--file")
    ap.add_argument("--all", action="store_true", help="汇总该账号我发过的全部文字消息")
    ap.add_argument("--me", default="我")
    ap.add_argument("--exclude", help="排除这些会话 wxid，逗号分隔（被我们改过的会话）")
    ap.add_argument("--peer", default="对方")
    a = ap.parse_args()
    if a.file:
        msgs = load_from_file(a.file, a.me)
        chat = os.path.basename(a.file)
    elif a.all:
        excl = set('Msg_' + hashlib.md5(x.encode()).hexdigest() for x in (a.exclude or '').split(',') if x)
        msgs = load_all_my_msgs(a.account, excl)
        chat = 'ALL_' + a.account
    else:
        msgs = load_from_db(a.account, a.chat)
        chat = a.chat
    if not msgs:
        print("没有读到消息")
        return
    prof = analyze(msgs, a.me, a.peer)
    text = render(prof, a.me, a.peer, chat)
    os.makedirs(OUTDIR, exist_ok=True)
    path = os.path.join(OUTDIR, f"{chat[:20]}_{datetime.now():%Y%m%d-%H%M}.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(text[:1800])
    print(f"\n已保存: {path}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()

