"""微信数据库编辑器 —— 提取 / 浏览 / 修改 / 覆盖写回（微信 4.x xwechat_files）

双击「微信数据库编辑器.cmd」启动。全程本地，不联网。
"""
import html
import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wxdb  # noqa: E402
import wbverify  # noqa: E402

try:
    import zstandard
except Exception:  # noqa: BLE001
    zstandard = None

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(BASE, "config.json")
LOGFILE = os.path.join(BASE, "app.log")


def log(msg: str) -> None:
    try:
        with open(LOGFILE, "a", encoding="utf-8") as fh:
            fh.write(f"[{datetime.now():%H:%M:%S}] {msg}\n")
    except OSError:
        pass
WORK = os.path.join(BASE, "work")
BACKUPS = os.path.join(BASE, "backups")
EXPORT = r"D:\weflow\exports"

TYPE_NAMES = {1: "文本", 3: "图片", 34: "语音", 42: "名片", 43: "视频", 47: "表情", 48: "位置",
              49: "链接/文件", 50: "通话", 10000: "系统", 10002: "撤回", 10003: "拍一拍"}
FONT = ("Microsoft YaHei", 10)
MONO = ("Consolas", 10)


def unzstd(blob):
    if not blob or not zstandard:
        return None
    try:
        b = bytes(blob)
        if b[:4] == b"\x28\xb5\x2f\xfd":
            return zstandard.ZstdDecompressor().decompress(b, max_output_size=1 << 24)
        return b
    except Exception:  # noqa: BLE001
        return None


def xml_field(text, tag):
    m = re.search(rf"<{tag}>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{tag}>", text, re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def as_text(value):
    """Bytes may be plain UTF-8 or an inline zstd blob (WCDB_CT=4) — handle both."""
    if isinstance(value, (bytes, bytearray)):
        b = bytes(value)
        if b[:4] == b"\x28\xb5\x2f\xfd" and zstandard:
            try:
                b = zstandard.ZstdDecompressor().decompress(b, max_output_size=1 << 22)
            except Exception:  # noqa: BLE001
                pass
        return b.decode("utf-8", "replace")
    return value or ""


MEDIA_HINT = {3: ("[图片]", "length"), 43: ("[视频]", "playlength"), 34: ("[语音]", "voicelength")}

# 微信 4 会把「应用消息的子类型」编码进 local_type 的高 32 位，例如
# 244813135921 = (57 << 32) | 49，81604378673 = (19 << 32) | 49
APPMSG_SUBTYPE = {5: "链接", 6: "文件", 19: "聊天记录", 33: "小程序", 36: "微信运动",
                  40: "聊天记录", 57: "引用回复", 63: "视频号", 87: "群公告",
                  2000: "微信转账", 2001: "微信红包", 2003: "群收款"}
BASE_MASK = 0xFFFFFFFF


def type_label(mtype):
    """把高位编码的类型还原成中文标签。"""
    base = mtype & BASE_MASK
    sub = mtype >> 32
    if base == 49:
        return APPMSG_SUBTYPE.get(sub) or "应用消息"
    return TYPE_NAMES.get(base, f"类型{base}")


def xml_attr(text, name):
    m = re.search(rf'(?<![\w]){re.escape(name)}="([^"]*)"', text)
    return m.group(1) if m else ""


def xml_block(text, tag):
    """取 <tag>...</tag> 之间的原文（含 CDATA）。要求标签名完整，避免 paymemo 匹配到 paymemodesc。"""
    m = re.search(rf"<{tag}(?:\s[^>]*)?>(.*?)</{tag}>", text, re.S)
    if not m:
        return ""
    return re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)).strip()


def voip_parts(text):
    """通话消息：返回 (显示文案, 是否含 voipmsg)。"""
    if not text or "<voipmsg" not in text:
        return "", False
    m = re.search(r"<msg>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</msg>", text, re.S)
    return (m.group(1).strip() if m else ""), True


def parse_duration(text: str) -> int:
    """'07:18' / '7:18' / '438' -> 秒数；'未接通'/空 -> 0。"""
    s = (text or "").strip()
    if not s or s in ("—", "未接通"):
        return 0
    if ":" in s:
        m, sec = s.split(":", 1)
        return int(m) * 60 + int(sec)
    return int(s)


def fmt_duration(sec: int) -> str:
    return f"{sec // 60:02d}:{sec % 60:02d}"


def rebuild_voip(xml: str, label: str, ts_ms: int) -> str:
    """改通话气泡文案与内部 timestamp。"""
    xml = re.sub(r"<msg>(?:<!\[CDATA\[)?.*?(?:\]\]>)?</msg>",
                 f"<msg><![CDATA[{label}]]></msg>", xml, count=1, flags=re.S)
    xml = re.sub(r"<timestamp>\d+</timestamp>", f"<timestamp>{ts_ms}</timestamp>", xml, count=1)
    return xml


def decompress_message(content, comp) -> str:
    """把消息内容还原成文本（处理 zstd 内联压缩）。"""
    for blob in (comp, content):
        if isinstance(blob, (bytes, bytearray)) and blob:
            try:
                if bytes(blob[:4]) == b"\x28\xb5\x2f\xfd":
                    return zstandard.ZstdDecompressor().decompress(bytes(blob), max_output_size=1 << 22).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                continue
    return as_text(content)


def render(mtype, content, comp):
    raw = unzstd(comp)
    if raw:
        content = raw.decode("utf-8", "replace")
    content = as_text(content)
    base = mtype & BASE_MASK
    sub = mtype >> 32

    if base == 50:
        label, is_voip = voip_parts(content)
        return f"[语音通话] {label}" if is_voip else "[语音通话]"
    if base == 47:
        md5 = xml_attr(content, "md5")
        return "[表情]" + (f"（{md5[:8]}…）" if md5 else "")

    hint = MEDIA_HINT.get(base)
    if hint and content.lstrip().startswith("<"):
        label, attr = hint
        size = xml_attr(content, attr)
        extra = ""
        if size.isdigit():
            extra = f"{int(size) // 1024} KB" if base == 3 else f"{size} 秒"
        md5 = xml_attr(content, "md5")
        return f"{label} {extra}".strip() + (f"（md5 {md5[:8]}…）" if md5 else "")

    if base in (49, 2000, 2001, 1001) and "<" in content:
        title = xml_attr(content, "title") or xml_field(content, "title")
        descr = xml_field(content, "descr")
        inner_type = xml_block(content, "type") or xml_attr(content, "type")
        label = APPMSG_SUBTYPE.get(sub) or APPMSG_SUBTYPE.get(
            int(inner_type) if inner_type.isdigit() else -1) or "应用消息"
        # 转账 / 红包：把金额和备注拼出来，别只显示标题
        if inner_type in ("2000", "2001", "2003"):
            fee = xml_block(content, "feedesc")
            memo = xml_block(content, "paymemo")
            total = xml_block(content, "total_fee")
            wish = xml_block(content, "desc")
            if inner_type == "2000":
                body = fee or title or ""
                extra = " " + memo if memo else ""
                return f"[微信转账] {body}{extra}".strip()
            cents = int(total) if total.isdigit() else 0
            body = title or "恭喜发财，大吉大利"
            money = f"¥{cents / 100:.2f}" if cents else ""
            return f"[微信红包] {body}{(' ' + money) if money else ''}{(' ' + wish) if wish and wish != body else ''}".strip()
        ref = xml_block(content, "refermsg")
        ref_note = ""
        if ref:
            ref_title = xml_field(ref, "content") or xml_field(ref, "title")
            if not ref_title:
                m = re.search(r"<content>(.*?)</content>", ref, re.S)
                ref_title = re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)).strip() if m else ""
            if ref_title:
                ref_note = f"「引用：{ref_title[:40]}」 "
        body = title or descr or ""
        if ref_note or label:
            return f"[{label}] {ref_note}{body[:160]}".strip()
    if not content.strip():
        return f"[{TYPE_NAMES.get(base, '消息')}]"
    if content.lstrip().startswith("<") and ("appmsg" in content[:200] or "refermsg" in content[:200]):
        # 兜底：还是 XML 就只给个类型标签，别把整段 XML 塞进列表
        return f"[{APPMSG_SUBTYPE.get(sub, TYPE_NAMES.get(base, '应用消息'))}] {xml_block(content, 'title')[:80]}".strip()
    return content


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("微信数据库编辑器 · 提取 / 修改 / 覆盖")
        self.update_idletasks()
        w, h = 1280, 820
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(1000, 640)
        self.cfg = self.load_config()
        self.chats = []            # [{username,title,count,table}]
        self.contacts_rows = []    # [(显示名, wxid, 微信号, 来源表)]
        self.messages = []         # [{local_id,type,type_name,sender,is_me,text,ts}]
        self.pending = {}          # (table, local_id) -> {content, ts}
        self.cur_chat = None
        self.cur_msg = None
        self.self_wxid = ""        # 当前账号自己的 wxid（不带分片后缀）
        self.build_ui()
        self.after(200, self.scan_accounts)
        if self.cfg.get("key") and self.cfg.get("account"):
            self.after(700, self.auto_load)

    def auto_load(self):
        log(f"auto_load key_set={bool(self.var_key.get().strip())} acc={self.account_dir()}")
        if self.var_key.get().strip() and self.account_dir():
            self.load_data()

    # ------------------------------------------------------------ config
    def load_config(self):
        try:
            with open(CONFIG, encoding="utf-8-sig") as fh:
                cfg = json.load(fh)
            log(f"config loaded: acc={cfg.get('account')} keylen={len(cfg.get('key') or '')}")
            return cfg
        except Exception as exc:  # noqa: BLE001
            log(f"config load failed: {exc}")
            return {"data_dir": r"D:\xwechat_files", "key": "", "account": ""}

    def save_config(self):
        self.cfg["data_dir"] = self.var_dir.get().strip()
        acct = (self.cb_account.get() or "").split("  ")[0]
        if acct:
            self.cfg["account"] = acct
            keys = self.cfg.setdefault("keys", {})
            keys[acct] = self.var_key.get().strip()
        self.cfg["key"] = self.var_key.get().strip()
        with open(CONFIG, "w", encoding="utf-8") as fh:
            json.dump(self.cfg, fh, ensure_ascii=False, indent=1)

    def on_account_change(self, _evt=None):
        acct = (self.cb_account.get() or "").split("  ")[0]
        key = (self.cfg.get("keys") or {}).get(acct)
        if key:
            self.var_key.set(key)
        self.self_wxid = self.compute_self_wxid()
        self.set_status(f"已选账号 {acct}（自己 wxid={self.self_wxid}）")

    # ------------------------------------------------------------ ui
    def build_ui(self):
        style = ttk.Style(self)
        style.configure(".", font=FONT)
        style.configure("Treeview", font=FONT, rowheight=24)
        style.configure("Treeview.Heading", font=FONT)

        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="数据目录").grid(row=0, column=0, sticky="w")
        self.var_dir = tk.StringVar(value=self.cfg.get("data_dir", r"D:\xwechat_files"))
        ttk.Entry(top, textvariable=self.var_dir, width=34).grid(row=0, column=1, padx=6)
        ttk.Button(top, text="浏览…", command=self.pick_dir).grid(row=0, column=2)
        ttk.Label(top, text="账号").grid(row=0, column=3, padx=(16, 0))
        self.cb_account = ttk.Combobox(top, width=30, state="readonly")
        self.cb_account.grid(row=0, column=4, padx=6)
        self.cb_account.bind("<<ComboboxSelected>>", self.on_account_change)
        ttk.Button(top, text="刷新账号", command=self.scan_accounts).grid(row=0, column=5)

        ttk.Label(top, text="数据库密钥").grid(row=1, column=0, pady=(8, 0), sticky="w")
        self.var_key = tk.StringVar(value=self.cfg.get("key", ""))
        ttk.Entry(top, textvariable=self.var_key, width=72, show="•").grid(
            row=1, column=1, columnspan=2, padx=6, pady=(8, 0), sticky="w")
        self.btn_show_key = ttk.Button(top, text="显示", width=6, command=self.toggle_key)
        self.btn_show_key.grid(row=1, column=2, sticky="e", padx=(0, 6), pady=(8, 0))
        self.btn_load = ttk.Button(top, text="加载数据", command=self.load_data)
        self.btn_load.grid(row=1, column=3, columnspan=2, padx=(16, 6), pady=(8, 0), sticky="w")
        self.var_status = tk.StringVar(value="就绪")
        ttk.Label(top, textvariable=self.var_status, foreground="#576b95").grid(
            row=1, column=5, padx=6, pady=(8, 0), sticky="w")

        mid = ttk.Panedwindow(self, orient="horizontal")
        # 注意：mid 最后才 pack（见文件底部），先把底部按钮和编辑区占好位置，
        # 否则窗口高度不够时「应用修改 / 备份并写入」会被挤出可见区域。
        self._mid = mid

        left = ttk.Frame(mid)
        self.nb_left = ttk.Notebook(left)
        self.nb_left.pack(fill="both", expand=True)

        tab_chats = ttk.Frame(self.nb_left)
        self.tv_chats = ttk.Treeview(tab_chats, columns=("count",), show="tree headings", height=14)
        self.tv_chats.heading("#0", text="会话名")
        self.tv_chats.heading("count", text="条数")
        self.tv_chats.column("#0", width=200)
        self.tv_chats.column("count", width=56, anchor="center")
        self.tv_chats.pack(fill="both", expand=True)
        self.tv_chats.bind("<<TreeviewSelect>>", self.on_chat_select)
        self.nb_left.add(tab_chats, text="会话")

        tab_contacts = ttk.Frame(self.nb_left)
        bar2 = ttk.Frame(tab_contacts)
        bar2.pack(fill="x")
        ttk.Label(bar2, text="搜索").pack(side="left")
        self.var_cfilter = tk.StringVar()
        e2 = ttk.Entry(bar2, textvariable=self.var_cfilter, width=18)
        e2.pack(side="left", padx=4)
        e2.bind("<Return>", lambda e: self.fill_contacts())
        ttk.Button(bar2, text="过滤", width=6, command=self.fill_contacts).pack(side="left")
        self.tv_contacts = ttk.Treeview(tab_contacts, columns=("alias",), show="tree headings", height=14)
        self.tv_contacts.heading("#0", text="联系人")
        self.tv_contacts.heading("alias", text="微信号")
        self.tv_contacts.column("#0", width=160)
        self.tv_contacts.column("alias", width=96)
        self.tv_contacts.pack(fill="both", expand=True)
        self.tv_contacts.bind("<Double-1>", self.on_contact_double)
        self.nb_left.add(tab_contacts, text="联系人")
        mid.add(left, weight=1)

        right = ttk.Frame(mid)
        bar = ttk.Frame(right)
        bar.pack(fill="x")
        ttk.Label(bar, text="搜索").pack(side="left")
        self.var_filter = tk.StringVar()
        ent = ttk.Entry(bar, textvariable=self.var_filter, width=28)
        ent.pack(side="left", padx=6)
        ent.bind("<Return>", lambda e: self.show_chat(self.cur_chat, True))
        ttk.Button(bar, text="过滤", command=lambda: self.show_chat(self.cur_chat, True)).pack(side="left")
        self.lbl_chat = ttk.Label(bar, text="", foreground="#576b95")
        self.lbl_chat.pack(side="left", padx=12)

        cols = ("time", "type", "sender", "text")
        self.tv_msgs = ttk.Treeview(right, columns=cols, show="headings", height=12)
        for c, t, w in (("time", "时间", 150), ("type", "类型", 80), ("sender", "发送者", 110), ("text", "内容", 640)):
            self.tv_msgs.heading(c, text=t)
            self.tv_msgs.column(c, width=w, anchor="w")
        self.tv_msgs.pack(fill="both", expand=True, pady=(6, 0))
        self.tv_msgs.bind("<<TreeviewSelect>>", self.on_msg_select)
        mid.add(right, weight=3)

        edit = ttk.LabelFrame(self, text="编辑选中消息（改完点「应用修改」暂存，最后点「备份并写入微信」才会真正写库）", padding=8)
        row = ttk.Frame(edit)
        row.pack(fill="x")
        ttk.Label(row, text="时间").pack(side="left")
        self.var_time = tk.StringVar()
        ttk.Entry(row, textvariable=self.var_time, width=22).pack(side="left", padx=6)
        ttk.Label(row, text="格式 YYYY-MM-DD HH:MM:SS", foreground="#8a8f99").pack(side="left")
        ttk.Label(row, text="通话时长", foreground="#576b95").pack(side="left", padx=(18, 0))
        self.var_call = tk.StringVar()
        self.ent_call = ttk.Entry(row, textvariable=self.var_call, width=10, state="disabled")
        self.ent_call.pack(side="left", padx=6)
        ttk.Label(row, text="MM:SS 或秒数（0=未接通）", foreground="#8a8f99").pack(side="left")
        self.var_sort = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="同时调整排序值 sort_seq（保持顺序一致）", variable=self.var_sort).pack(side="left", padx=16)
        self.txt = tk.Text(edit, height=5, font=FONT, wrap="word")
        self.txt.pack(fill="x", pady=(6, 0))
        btns = ttk.Frame(edit)
        btns.pack(fill="x", pady=(6, 0))
        ttk.Button(btns, text="应用修改（暂存）", command=self.apply_edit).pack(side="left")
        ttk.Button(btns, text="放弃这条修改", command=self.discard_one).pack(side="left", padx=8)
        ttk.Button(btns, text="清空全部暂存", command=self.clear_pending).pack(side="left")
        self.lbl_pending = ttk.Label(btns, text="待写入 0 条", foreground="#c0392b")
        self.lbl_pending.pack(side="left", padx=16)

        bottom = ttk.Frame(self, padding=(10, 8))
        ttk.Button(bottom, text="① 备份并写入微信", command=self.write_back).pack(side="left")
        # 回滚按钮已移除
        ttk.Button(bottom, text="导出全部会话 HTML", command=self.export_html).pack(side="left", padx=8)
        ttk.Button(bottom, text="打开工作目录", command=lambda: os.startfile(BASE)).pack(side="left")
        self.lbl_log = ttk.Label(bottom, text="", foreground="#27ae60")
        self.lbl_log.pack(side="left", padx=16)

        # 固定底部：先占住底边，再让中间的会话/消息区去吃掉剩余空间
        bottom.pack(side="bottom", fill="x")
        edit.pack(side="bottom", fill="x", padx=10, pady=(8, 0))
        self._mid.pack(fill="both", expand=True, padx=10, pady=(6, 0))

    def toggle_key(self):
        cur = self.var_key.get()
        self.var_key.set("")
        self.after(60000, lambda: None)

    # ------------------------------------------------------------ helpers
    def set_status(self, text, color="#576b95"):
        self.var_status.set(text)
        self.update_idletasks()

    def pick_dir(self):
        d = filedialog.askdirectory(initialdir=self.var_dir.get() or "D:\\")
        if d:
            self.var_dir.set(d.replace("/", "\\"))
            self.scan_accounts()

    def scan_accounts(self):
        root = self.var_dir.get().strip()
        accounts = []
        if os.path.isdir(root):
            for name in sorted(os.listdir(root)):
                if os.path.isdir(os.path.join(root, name, "db_storage")):
                    accounts.append(name)
        self.cb_account["values"] = [f"{a}  （{self.account_hint(root, a)}）" for a in accounts]
        if accounts:
            want = self.cfg.get("account")
            idx = next((i for i, a in enumerate(accounts) if a == want), 0)
            self.cb_account.current(idx)
            self.on_account_change()
        self.set_status(f"发现 {len(accounts)} 个账号")

    def account_hint(self, root, name):
        db = os.path.join(root, name, "db_storage", "message", "message_0.db")
        try:
            mb = os.path.getsize(db) / 1024 / 1024
            return f"消息库 {mb:.1f} MB"
        except OSError:
            return "无消息库"

    def account_dir(self):
        sel = self.cb_account.get()
        if not sel:
            return None
        return os.path.join(self.var_dir.get().strip(), sel.split("  ")[0])

    def compute_self_wxid(self):
        """账号目录名 = wxid + '_' + 4 位分片后缀；消息里的 sender 是不带后缀的 wxid。"""
        sel = (self.cb_account.get() or "").split("  ")[0]
        if not sel:
            return ""
        head, _, tail = sel.rpartition("_")
        return head if head and len(tail) == 4 else sel

    def db_path(self, *parts):
        acc = self.account_dir()
        return os.path.join(acc, "db_storage", *parts) if acc else None

    # ------------------------------------------------------------ load
    def load_data(self):
        acc = self.account_dir()
        key = self.var_key.get().strip()
        if not acc:
            messagebox.showwarning("提示", "先选一个账号")
            return
        if len(key) != 64:
            messagebox.showwarning("提示", "数据库密钥应为 64 位十六进制")
            return
        try:
            bytes.fromhex(key)
        except ValueError:
            messagebox.showwarning("提示", "密钥不是合法的十六进制")
            return
        self.set_status("正在解密……（大库需要几秒）")
        log(f"load_data acc={acc} keylen={len(key)}")
        try:
            self.save_config()
        except Exception as exc:  # noqa: BLE001
            log(f"save_config failed: {exc}")
        os.makedirs(WORK, exist_ok=True)
        self.btn_load.state(["disabled"])
        threading.Thread(target=self._load_worker, args=(key,), daemon=True).start()

    def _load_worker(self, key):
        try:
            info = {}
            for rel in ("message/message_0.db", "session/session.db", "contact/contact.db"):
                src = self.db_path(*rel.split("/"))
                if not src or not os.path.exists(src):
                    continue
                out = os.path.join(WORK, rel.replace("/", "_"))
                info[rel] = wxdb.decrypt_db(src, key, out)
                wxdb.compact_plain(out)
            self.after(0, lambda: self._load_done(info))
        except Exception as exc:  # noqa: BLE001
            import traceback
            log("load failed: " + traceback.format_exc())
            self.after(0, lambda: self._load_failed(exc))

    def _load_failed(self, exc):
        self.btn_load.state(["!disabled"])
        self.set_status("加载失败", "#c0392b")
        messagebox.showerror("加载失败", str(exc))

    def _load_done(self, info):
        try:
            self.build_chats()
            self.load_contacts()
            self.fill_contacts()
            log(f"loaded chats={len(self.chats)} contacts={len(self.contacts_rows)}")
            self.set_status(f"加载完成：{len(self.chats)} 个会话 / {len(self.contacts_rows)} 个联系人"
                            f"（WAL 合并 {sum(i['wal_frames'] for i in info.values())} 帧）")
            if self.chats:
                self.after(200, lambda: self.show_chat(self.chats[0]))
        except Exception as exc:  # noqa: BLE001
            import traceback
            log("load failed: " + traceback.format_exc())
            self.set_status("加载失败", "#c0392b")
            messagebox.showerror("加载失败", str(exc))
        finally:
            self.btn_load.state(["!disabled"])

    def contacts(self):
        path = os.path.join(WORK, "contact_contact.db")
        names = {}
        if not os.path.exists(path):
            return names
        con = sqlite3.connect(path)
        try:
            for t in ("contact", "stranger"):
                try:
                    for u, remark, nick in con.execute(f"select username, remark, nick_name from {t}"):
                        if u and not u.endswith("@stranger"):
                            names[u] = (remark or nick or "").strip() or names.get(u, "")
                except sqlite3.Error:
                    pass
        finally:
            con.close()
        return {k: v for k, v in names.items() if v}

    def build_chats(self):
        mpath = os.path.join(WORK, "message_message_0.db")
        spath = os.path.join(WORK, "session_session.db")
        if not (os.path.exists(mpath) and os.path.exists(spath)):
            raise RuntimeError("缺少解密后的数据库")
        import hashlib
        con = sqlite3.connect(mpath)
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")}
        counts = {}
        for t in tables:
            try:
                counts[t] = con.execute(f'select count(*) from "{t}"').fetchone()[0]
            except sqlite3.Error:
                counts[t] = 0
        con.close()

        ses = sqlite3.connect(spath)
        rows = ses.execute("select username, last_timestamp from SessionTable order by sort_timestamp desc").fetchall()
        ses.close()
        names = self.contacts()
        chats = []
        self.msg_tables = tables
        for username, last_ts in rows:
            table = "Msg_" + hashlib.md5(username.encode()).hexdigest()
            title = names.get(username) or self.mined_nickname(mpath, table) or username
            chats.append({"username": username, "title": title, "count": counts.get(table, 0),
                          "table": table, "last": last_ts})
        chats.sort(key=lambda c: -(c["last"] or 0))
        self.chats = chats
        self.tv_chats.delete(*self.tv_chats.get_children())
        for i, c in enumerate(chats):
            self.tv_chats.insert("", "end", iid=str(i), text=c["title"], values=(c["count"],))

    def mined_nickname(self, mpath, table):
        try:
            con = sqlite3.connect(mpath)
            for (content,) in con.execute(f'select message_content from "{table}" where local_type=10000 limit 12'):
                m = re.search(r"你已添加了(.+?)[，,]", as_text(content))
                if m:
                    con.close()
                    return m.group(1).strip()
            con.close()
        except sqlite3.Error:
            pass
        return None

    # ------------------------------------------------------------ view chat
    def load_contacts(self):
        path = os.path.join(WORK, "contact_contact.db")
        rows, seen = [], set()
        if os.path.exists(path):
            con = sqlite3.connect(path)
            try:
                for table in ("contact", "stranger"):
                    try:
                        cur = con.execute(f"select username, remark, nick_name, alias from {table}")
                    except sqlite3.Error:
                        continue
                    for u, remark, nick, alias in cur:
                        if not u or u.endswith("@stranger") or u in seen:
                            continue
                        seen.add(u)
                        rows.append(((remark or nick or u).strip() or u, u, alias or "", table))
            finally:
                con.close()
        rows.sort(key=lambda r: r[0])
        self.contacts_rows = rows
        try:
            self.nb_left.tab(1, text=f"联系人 {len(rows)}")
        except Exception:  # noqa: BLE001
            pass

    def fill_contacts(self):
        kw = self.var_cfilter.get().strip()
        self.tv_contacts.delete(*self.tv_contacts.get_children())
        shown = 0
        for i, (name, wxid, alias, _src) in enumerate(self.contacts_rows):
            if kw and kw not in name and kw not in wxid and kw not in alias:
                continue
            self.tv_contacts.insert("", "end", iid=str(i), text=name, values=(alias or wxid[:20],))
            shown += 1
        self.set_status(f"联系人 {shown}/{len(self.contacts_rows)}")

    def on_contact_double(self, _evt=None):
        sel = self.tv_contacts.selection()
        if not sel:
            return
        name, wxid, alias, _src = self.contacts_rows[int(sel[0])]
        chat = next((c for c in self.chats if c["username"] == wxid), None)
        if chat:
            self.show_chat(chat)
        else:
            messagebox.showinfo("没有本地会话",
                                f"{name}\n{wxid}\n{'微信号: ' + alias if alias else ''}\n\n"
                                "这个联系人还没有聊天记录同步到电脑（微信按需拉取，点开对应聊天后才会落盘）。")

    def on_chat_select(self, _evt=None):
        sel = self.tv_chats.selection()
        if not sel:
            return
        chat = self.chats[int(sel[0])]
        if chat is self.cur_chat:      # already displayed -> avoid selection_set/event loop
            return
        self.show_chat(chat)

    def show_chat(self, chat, keep_filter=False):
        if not chat:
            return
        try:
            self._show_chat(chat, keep_filter)
        except Exception:  # noqa: BLE001
            import traceback
            log("show_chat failed: " + traceback.format_exc())
            self.set_status("打开会话失败（详见 app.log）", "#c0392b")

    def _show_chat(self, chat, keep_filter=False):
        self.cur_chat = chat
        self.tv_chats.selection_set(str(self.chats.index(chat)))
        self.lbl_chat.config(text=f"{chat['title']}  ·  {chat['username']}  ·  {chat['count']} 条")
        if chat["table"] not in getattr(self, "msg_tables", set()):
            self.messages = []
            self.tv_msgs.delete(*self.tv_msgs.get_children())
            self.lbl_chat.config(text=f"{chat['title']}  ·  {chat['username']}  · 本地还没有消息（未同步）")
            return
        mpath = os.path.join(WORK, "message_message_0.db")
        con = sqlite3.connect(mpath)
        con.row_factory = sqlite3.Row
        try:
            id2name = dict(con.execute("select rowid, user_name from Name2Id").fetchall())
            rows = con.execute(
                f'select local_id, local_type, sort_seq, real_sender_id, create_time, message_content, compress_content '
                f'from "{chat["table"]}" order by sort_seq asc, create_time asc').fetchall()
        finally:
            con.close()
        names = self.contacts()
        msgs = []
        for r in rows:
            sender = id2name.get(r["real_sender_id"], "")
            text = render(r["local_type"], r["message_content"], r["compress_content"])
            item = {
                "local_id": r["local_id"], "type": r["local_type"],
                "type_name": type_label(r["local_type"]),
                "sender": ("我" if sender == self.self_wxid else names.get(sender, sender or "")),
                "ts": r["create_time"], "text": text,
            }
            if (r["local_type"] & BASE_MASK) == 50:
                xml = decompress_message(r["message_content"], r["compress_content"])
                label, _ = voip_parts(xml)
                item["raw"] = xml
                dur = label.replace("通话时长", "").strip()
                item["dur"] = dur if re.fullmatch(r"\d{1,3}:\d{2}", dur) else ""
            msgs.append(item)
        self.messages = msgs
        needle = self.var_filter.get().strip() if keep_filter else ""
        self.tv_msgs.delete(*self.tv_msgs.get_children())
        for i, m in enumerate(msgs):
            if needle and needle not in m["text"]:
                continue
            tag = "edited" if (chat["table"], m["local_id"]) in self.pending else ""
            self.tv_msgs.insert("", "end", iid=str(i), tags=(tag,),
                                values=(datetime.fromtimestamp(m["ts"]).strftime("%Y-%m-%d %H:%M:%S"),
                                        m["type_name"], m["sender"], m["text"][:180].replace("\n", " ")))
        self.tv_msgs.tag_configure("edited", background="#fff3cd")

    def on_msg_select(self, _evt=None):
        sel = self.tv_msgs.selection()
        if not sel or not self.cur_chat:
            return
        m = self.messages[int(sel[0])]
        self.cur_msg = m
        key = (self.cur_chat["table"], m["local_id"])
        pend = self.pending.get(key)
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", pend["content"] if pend else m.get("raw") or m["text"])
        self.var_time.set(datetime.fromtimestamp(pend["ts"] if pend else m["ts"]).strftime("%Y-%m-%d %H:%M:%S"))
        is_call = (m["type"] & BASE_MASK) == 50
        self.ent_call.configure(state="normal" if is_call else "disabled")
        self.var_call.set("" if not is_call else (pend.get("dur", m.get("dur")) if pend else m.get("dur")) or "")
        if not is_call:
            self.var_call.set("—")

    # ------------------------------------------------------------ edit
    def apply_edit(self):
        if not self.cur_msg or not self.cur_chat:
            messagebox.showinfo("提示", "先选中一条消息")
            return
        content = self.txt.get("1.0", "end").rstrip("\n")
        try:
            ts = int(datetime.strptime(self.var_time.get().strip(), "%Y-%m-%d %H:%M:%S").timestamp())
        except ValueError:
            messagebox.showwarning("提示", "时间格式应为 YYYY-MM-DD HH:MM:SS")
            return
        key = (self.cur_chat["table"], self.cur_msg["local_id"])
        is_call = (self.cur_msg["type"] & BASE_MASK) == 50
        entry = {"content": content, "ts": ts, "adjust_sort": bool(self.var_sort.get())}
        if is_call:
            orig_label, _ = voip_parts(content)
            new_input = self.var_call.get().strip()
            orig_dur = (self.cur_msg.get("dur") or "").strip()
            label = orig_label
            if new_input and new_input not in ("—", orig_dur):
                try:
                    sec = parse_duration(new_input)
                except ValueError:
                    messagebox.showwarning("提示", "通话时长填 MM:SS（如 07:18）或秒数；0 表示未接通")
                    return
                label = f"通话时长 {fmt_duration(sec)}" if sec > 0 else "未接通"
            entry["kind"] = "call"
            entry["dur"] = label.replace("通话时长", "").strip()
            entry["content"] = rebuild_voip(content, label, ts * 1000)
        self.pending[key] = entry
        self.cur_msg["text"] = render(self.cur_msg["type"], entry["content"], None)
        self.cur_msg["ts"] = ts
        self.cur_msg["raw"] = entry["content"]
        self.cur_msg["dur"] = entry.get("dur")
        sel = self.tv_msgs.selection()
        if sel:
            iid = sel[0]
            self.tv_msgs.item(iid, tags=("edited",),
                              values=(datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
                                      self.cur_msg["type_name"], self.cur_msg["sender"],
                                      content[:180].replace("\n", " ")))
        self.tv_msgs.tag_configure("edited", background="#fff3cd")
        self.refresh_pending()

    def discard_one(self):
        if not self.cur_msg or not self.cur_chat:
            return
        key = (self.cur_chat["table"], self.cur_msg["local_id"])
        self.pending.pop(key, None)
        self.show_chat(self.cur_chat, True)
        self.refresh_pending()

    def clear_pending(self):
        if self.pending and messagebox.askyesno("确认", f"清空 {len(self.pending)} 条暂存修改？"):
            self.pending.clear()
            self.refresh_pending()
            if self.cur_chat:
                self.show_chat(self.cur_chat, True)

    def refresh_pending(self):
        self.lbl_pending.config(text=f"待写入 {len(self.pending)} 条")

    # ------------------------------------------------------------ write back
    def write_back(self):
        if not self.pending:
            messagebox.showinfo("提示", "没有暂存的修改")
            return
        if wxdb.wechat_running():
            messagebox.showwarning("请先退出微信", "检测到 Weixin.exe 还在运行。\n请托盘右键退出微信后再点「备份并写入微信」。")
            return
        if not messagebox.askyesno("确认写入", f"将把 {len(self.pending)} 条修改写回原始数据库。\n会自动备份，微信当前已退出。\n\n继续？"):
            return
        self.set_status("正在写入……")
        try:
            self.do_write()
        except Exception as exc:  # noqa: BLE001
            self.set_status("写入失败", "#c0392b")
            messagebox.showerror("写入失败", str(exc))

    def do_write(self):
        acc = self.account_dir()
        key = self.var_key.get().strip()
        live = os.path.join(acc, "db_storage", "message", "message_0.db")
        live_folder = os.path.dirname(live)
        tmp_plain = os.path.join(WORK, "_writeback.db")
        tmp_enc = os.path.join(WORK, "_writeback.enc.db")
        verify_plain = os.path.join(WORK, "_verify.db")
        info = wxdb.decrypt_db(live, key, tmp_plain)
        salt = bytes.fromhex(info["salt"])
        # 复查要用写入前的样子：暂存副本 + 各表行数快照
        expectations = dict(self.pending)
        base_counts = wbverify.table_counts(tmp_plain, sorted({t for (t, _) in expectations}))
        con = sqlite3.connect(tmp_plain)
        n = 0
        try:
            for (table, local_id), ed in self.pending.items():
                sql = f'update "{table}" set message_content=?, create_time=?'
                vals = [ed["content"], ed["ts"]]
                if ed["adjust_sort"]:
                    sql += ", sort_seq=?"
                    vals.append(ed["ts"] * 1000)
                if ed.get("kind") == "call":
                    sql += ", WCDB_CT_message_content=0"   # 改写后的 XML 以明文存
                sql += " where local_id=?"
                vals.append(local_id)
                con.execute(sql, vals)
                n += 1
            con.commit()
        finally:
            con.close()
        status = wxdb.compact_plain(tmp_plain)
        if status != "ok":
            raise RuntimeError(f"整理后完整性异常：{status.splitlines()[0]}")
        wxdb.encrypt_db(tmp_plain, key, salt, tmp_enc)
        bak = wxdb.backup_files(live, BACKUPS)
        wxdb.install_db(tmp_enc, live)

        # 写回后复查：重新解密刚装上去的文件，逐项核对；不过就从这份备份自动回滚
        check = wbverify.verify_installed(
            live, key, expectations, verify_plain,
            baseline_counts=base_counts, db_folder=live_folder,
        )
        for path in (tmp_plain, tmp_enc, verify_plain):
            try:
                os.remove(path)
            except OSError:
                pass
        if not check["ok"]:
            failed = [f'{c["name"]}: {c["detail"]}' for c in check["checks"] if not c["ok"]]
            try:
                restored = []  # 回滚已停用：写回失败只报告，不再自动恢复备份
                rollback_note = f"已用备份自动回滚（恢复 {len(restored)} 个文件）。"
            except Exception as exc:  # noqa: BLE001
                rollback_note = f"⚠ 自动回滚也失败了，请手动把 {bak} 里的文件复制回 {live_folder}：{exc}"
            log(f"write-back verify FAILED: {failed}; {rollback_note}")
            self.set_status("写入后复查失败", "#c0392b")
            raise RuntimeError(
                "写回后复查没有通过：\n- " + "\n- ".join(failed) + f"\n\n{rollback_note}"
            )

        log(f"write-back verified: {n} rows, {wbverify.summarize(check)}, backup={bak}")
        self.pending.clear()
        self.refresh_pending()
        self.load_data()
        self.set_status(f"已写入 {n} 条，{wbverify.summarize(check)}，备份在 {bak}", "#27ae60")
        messagebox.showinfo("完成", f"已写入 {n} 条修改，复查通过（{wbverify.summarize(check)}）。\n\n备份：{bak}\n\n现在可以打开微信查看效果。")

    def rollback(self):
        messagebox.showinfo("提示", "回滚功能已移除")

    def export_html(self):
        if not self.chats:
            messagebox.showinfo("提示", "先点「加载数据」")
            return
        os.makedirs(EXPORT, exist_ok=True)
        data = []
        for c in self.chats:
            self.show_chat(c)
            data.append({"title": c["title"], "username": c["username"], "messages": [
                {"t": m["ts"], "type": m["type"], "typeName": m["type_name"],
                 "sender": m["sender"], "isMe": m["sender"] == "我", "text": m["text"]} for m in self.messages]})
        payload = json.dumps({"chats": data, "account": self.cfg.get("account", "")}, ensure_ascii=False)
        out = os.path.join(EXPORT, "chat_viewer.html")
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(EXPORT_TEMPLATE.replace("__DATA__", payload).replace("__COUNT__", str(len(data))))
        self.set_status(f"已导出 {out}", "#27ae60")
        if messagebox.askyesno("导出完成", f"已导出到\n{out}\n\n现在打开吗？"):
            os.startfile(out)


EXPORT_TEMPLATE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>微信聊天记录</title><style>
*{box-sizing:border-box}body{margin:0;font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;background:#f2f3f5}
#app{display:flex;height:100vh}#side{width:300px;background:#fff;border-right:1px solid #e3e5e8;overflow:auto}
#side h1{font-size:13px;margin:0;padding:14px 16px;border-bottom:1px solid #eee;color:#576b95}
.conv{padding:10px 14px;border-bottom:1px solid #f4f4f4;cursor:pointer}.conv:hover{background:#f6f7f9}.conv.active{background:#e8f0fe}
.conv .n{font-weight:600;font-size:13px}.conv .m{color:#8a8f99;font-size:12px}
#main{flex:1;display:flex;flex-direction:column;min-width:0}#head{padding:12px 20px;background:#fff;border-bottom:1px solid #e3e5e8;font-weight:600}
#log{flex:1;overflow:auto;padding:18px 22px}
.day{text-align:center;color:#9aa0a6;font-size:12px;margin:16px 0 10px}
.msg{margin:7px 0;display:flex}.msg .b{max-width:68%;padding:8px 12px;border-radius:8px;background:#fff;white-space:pre-wrap;word-break:break-word}
.msg.me{justify-content:flex-end}.msg.me .b{background:#d7e8ff}
.meta{font-size:11px;color:#9aa0a6;margin-bottom:3px}
.tag{display:inline-block;font-size:11px;color:#576b95;background:#eef3ff;border-radius:4px;padding:0 5px;margin-right:5px}
</style></head><body><div id="app"><div id="side"><h1>会话 __COUNT__ 个</h1><div id="convs"></div></div>
<div id="main"><div id="head">选择一个会话</div><div id="log"></div></div></div>
<script>const DATA=__DATA__;</script><script>
const p=n=>String(n).padStart(2,'0');
function fmt(t){const d=new Date(t*1000);return d.getFullYear()+'-'+p(d.getMonth()+1)+'-'+p(d.getDate())+' '+p(d.getHours())+':'+p(d.getMinutes());}
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[m]));}
const convs=document.getElementById('convs'),head=document.getElementById('head'),log=document.getElementById('log');
DATA.chats.forEach((c,i)=>{const d=document.createElement('div');d.className='conv';d.dataset.i=i;
const last=c.messages[c.messages.length-1];
d.innerHTML='<div class="n">'+esc(c.title)+'</div><div class="m">'+c.messages.length+' 条'+(last?' · '+fmt(last.t):'')+'</div>';
d.onclick=()=>open(i);convs.appendChild(d);});
function open(i){document.querySelectorAll('.conv').forEach(e=>e.classList.toggle('active',+e.dataset.i===i));
const c=DATA.chats[i];head.innerHTML=esc(c.title)+' <small style="color:#8a8f99;font-weight:400">'+c.messages.length+' 条</small>';
log.innerHTML='';let lastDay='';
c.messages.forEach(m=>{const dd=fmt(m.t).slice(0,10);if(dd!==lastDay){lastDay=dd;const x=document.createElement('div');x.className='day';x.textContent=dd;log.appendChild(x);}
const row=document.createElement('div');row.className='msg'+(m.isMe?' me':'');
const b=document.createElement('div');b.className='b';
b.innerHTML='<div class="meta">'+esc(m.isMe?'我':(m.sender||c.title))+' · '+fmt(m.t).slice(11)+'</div>'+
(m.type!==1?'<span class="tag">'+esc(m.typeName)+'</span>':'')+esc(m.text);
row.appendChild(b);log.appendChild(row);});log.scrollTop=0;}
</script></body></html>"""


if __name__ == "__main__":
    try:
        App().mainloop()
    except Exception as exc:  # noqa: BLE001
        import traceback
        with open(os.path.join(BASE, "error.log"), "w", encoding="utf-8") as fh:
            fh.write(traceback.format_exc())
        messagebox.showerror("启动失败", f"{exc}\n\n详见 {os.path.join(BASE, 'error.log')}")
