"""验证 wechat_db_write.apply_edits 端到端：全部在副本上，不碰线上库。"""
import json
import os
import shutil
import sqlite3
import sys

sys.path.insert(0, r"D:\WeChatDataAnalysis-main\src")

from wechat_decrypt_tool import wechat_db_write as wdb  # noqa: E402

LIVE = r"D:\xwechat_files\wxid_z4835krqa8pq12_b0b3\db_storage\message"
KEY = "d1ba82905a8b4d1eac25fb74a51a641233535f1a10d94798a45eb6ced8283312"
SANDBOX = r"D:\wechat-edit-test"
DB = os.path.join(SANDBOX, "message", "message_0.db")
BACKUPS = os.path.join(SANDBOX, "backups")
WORK = os.path.join(SANDBOX, "work")

shutil.rmtree(SANDBOX, ignore_errors=True)
os.makedirs(os.path.dirname(DB), exist_ok=True)
os.makedirs(BACKUPS, exist_ok=True)
for name in os.listdir(LIVE):
    if name == "message_0.db" or name.startswith("message_0.db-"):
        shutil.copy2(os.path.join(LIVE, name), os.path.join(os.path.dirname(DB), name))
print("沙箱库:", sorted(os.listdir(os.path.dirname(DB))))

# 打桩：指向沙箱、假装微信已退出、备份写到沙箱
wdb._wechat_pids = lambda: []
wdb._account_db = lambda account: ("testacc", wdb.Path(DB), KEY)
wdb.backup_root_for = lambda account: wdb.Path(BACKUPS)

plain = os.path.join(SANDBOX, "probe.db")
info = wdb.decrypt_db(DB, KEY, plain)
print(f"解密: {info['pages']} 页 / WAL {info['wal_frames']} 帧")

con = sqlite3.connect(plain)
tables = [n for (n,) in con.execute("select name from sqlite_master where type='table'")]
editable = []
for n in tables:
    cols = {r[1] for r in con.execute(f'pragma table_info("{n}")')}
    if {"message_content", "local_id", "create_time"} <= cols:
        editable.append(n)
table = editable[0]
row = con.execute(f'select local_id, message_content from "{table}" order by local_id limit 1').fetchone()
con.close()
print(f"目标: {table}#{row[0]}, 原内容 {row[1]!r}")

NEW_TEXT = "[WCDA 写回测试] 这条是 apply_edits 写的"
NEW_TS = 1795250000

print("\n=== 1. 正常写回（含备份 + 复查）===")
report = wdb.apply_edits(None, [{
    "table": table, "local_id": row[0], "content": NEW_TEXT,
    "create_time": NEW_TS, "adjust_sort": False,
}], confirm=True, work_dir=wdb.Path(WORK))
print("  ok:", report["ok"], "| applied:", report["applied"], "| 耗时:", report["duration_ms"], "ms")
print("  备份:", report["backup_dir"])
for check in report["checks"]:
    print(f"   {'OK ' if check['ok'] else 'FAIL'} {check['name']}: {check['detail']}")
manifest = json.load(open(os.path.join(report["backup_dir"], "edit-manifest.json"), encoding="utf-8"))
print("  manifest edits:", manifest["edits"][0]["content"] == NEW_TEXT)

wdb.decrypt_db(DB, KEY, plain)
con = sqlite3.connect(plain)
got = con.execute(f'select message_content, create_time from "{table}" where local_id=?', (row[0],)).fetchone()
con.close()
print(f"  写入后: {got!r} | 内容正确: {got[0] == NEW_TEXT and int(got[1]) == NEW_TS}")
print("  work 目录清理:", sorted(os.listdir(WORK)) if os.path.isdir(WORK) else "无")

print("\n=== 2. 不存在的 local_id 应拒绝且不写 ===")
try:
    wdb.apply_edits(None, [{"table": table, "local_id": 999999, "content": "x"}],
                    confirm=True, work_dir=wdb.Path(WORK))
    print("  未抛错（不符合预期）")
except wdb.EditBlocked as exc:
    print("  按预期拒绝:", str(exc)[:60])

print("\n=== 3. 缺 confirm 应拒绝 ===")
try:
    wdb.apply_edits(None, [{"table": table, "local_id": row[0], "content": "x"}],
                    confirm=False, work_dir=wdb.Path(WORK))
    print("  未抛错（不符合预期）")
except wdb.EditBlocked as exc:
    print("  按预期拒绝:", exc)

print("\n=== 4. 非法表名应拒绝 ===")
for bad in ("message", "Msg_short", "Msg_" + "z" * 32):
    try:
        wdb.normalize_edits([{"table": bad, "local_id": 1, "content": "x"}])
        print(f"  {bad}: 未拒绝（不符合预期）")
    except wdb.EditBlocked as exc:
        print(f"  {bad}: 拒绝 -> {str(exc)[:40]}")

print("\n=== 5. -wal 被占用时应中止，且不改主库 ===")
# 重新写一次，保证 -wal 存在
shutil.copy2(os.path.join(LIVE, "message_0.db-wal"), os.path.join(os.path.dirname(DB), "message_0.db-wal"))
db_size_before = os.path.getsize(DB)
wdb.decrypt_db(DB, KEY, plain)
con = sqlite3.connect(plain)
before_text = con.execute(f'select message_content from "{table}" where local_id=?', (row[0],)).fetchone()[0]
con.close()
holder = open(os.path.join(os.path.dirname(DB), "message_0.db-wal"), "rb")
try:
    try:
        wdb.apply_edits(None, [{"table": table, "local_id": row[0], "content": "不该写入"}],
                        confirm=True, work_dir=wdb.Path(WORK))
        print("  未中止（不符合预期）")
    except (wdb.EditBlocked, RuntimeError) as exc:
        print("  按预期中止:", str(exc)[:70])
finally:
    holder.close()
print("  主库大小未变:", os.path.getsize(DB) == db_size_before)
wdb.decrypt_db(DB, KEY, plain)
con = sqlite3.connect(plain)
after_text = con.execute(f'select message_content from "{table}" where local_id=?', (row[0],)).fetchone()[0]
con.close()
print("  内容与尝试前一致:", after_text == before_text)

print("\n=== 6. 列出备份 + 回滚 ===")
items = wdb.list_backups(None)
print("  备份条数:", len(items), "| 首条文件:", items[0]["files"])
backup_db = os.path.join(items[0]["path"], "message_0.db")
size_before_rollback = os.path.getsize(backup_db)
result = wdb.rollback_latest(None)
print("  回滚:", result["ok"], "| 恢复文件:", result["restored"])
print("  主库大小与备份一致:", os.path.getsize(DB) == size_before_rollback)
wdb.decrypt_db(DB, KEY, plain)
con = sqlite3.connect(plain)
back = con.execute(f'select message_content from "{table}" where local_id=?', (row[0],)).fetchone()[0]
con.close()
print("  回滚后内容 = 该备份里的内容:", back == before_text, f"({back!r})")
