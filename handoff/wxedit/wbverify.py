"""写回后自动复查：重新解密刚装上去的线上库，逐项核对；不过就回滚。

为什么需要它：`wxdb.install_db()` 只是 `copy2` + 删 `-wal`/`-shm`。
如果加密有偏差、写入被截断、或者写的时候微信偷偷把库又打开了，
用户只会看到「写入成功」，直到打开微信才发现消息没了。
这里做的就是把「写成功」变成「验证过才算成功」。

全部只读操作，唯一会写文件的是 `rollback_from()`（而且只从备份目录往回复制）。
"""
import hashlib
import json
import os
import shutil
import sqlite3

import wxdb

DEFAULT_DB_NAME = "message_0.db"


def _rows_of(con, table, local_id, want_sort):
    """取一行：(message_content, create_time[, sort_seq])；行不存在返回 None。"""
    cols = "message_content, create_time" + (", sort_seq" if want_sort else "")
    return con.execute(f'select {cols} from "{table}" where local_id=?', (local_id,)).fetchone()


def table_counts(plain_db, tables):
    """统计若干表的行数（用于「写入前后行数必须一致」这条检查）。"""
    counts = {}
    con = sqlite3.connect(plain_db)
    try:
        for table in tables:
            try:
                counts[table] = con.execute(f'select count(*) from "{table}"').fetchone()[0]
            except sqlite3.Error:
                counts[table] = None
    finally:
        con.close()
    return counts


def verify_all_pages(db_path, key_hex):
    """逐页复核 HMAC。

    wxdb.decrypt_db() 只校验第 1 页（open_key 里的 verify_page1），
    后面 2..N 页的 IV/HMAC 根本不验 —— 所以密文被改坏、文件被截断，
    只要没动到第 1 页就照样「解密成功」。写回复查必须自己把每一页都验一遍。

    返回 (ok, detail, pages)
    """
    import hashlib
    import hmac as hmac_mod
    import struct

    if os.path.getsize(db_path) % wxdb.PAGE != 0:
        return False, f"长度 {os.path.getsize(db_path)} 不是 {wxdb.PAGE} 的整数倍", 0

    with open(db_path, "rb") as fh:
        first = fh.read(wxdb.PAGE)
        if len(first) < wxdb.PAGE:
            return False, "文件不足一页", 0
        salt = first[:wxdb.SALT_LEN]
        enc_key = wxdb.derive_enc_key(bytes.fromhex(key_hex), salt)
        mac_key = wxdb.mac_key(enc_key, salt)

        pages = os.path.getsize(db_path) // wxdb.PAGE
        hmac_end = wxdb.PAGE - wxdb.HMAC_LEN      # 4032：IV 之后就是 HMAC
        for pgno in range(1, pages + 1):
            page = first if pgno == 1 else fh.read(wxdb.PAGE)
            if len(page) < wxdb.PAGE:
                return False, f"第 {pgno} 页读不完整", pages
            # 第 1 页的 HMAC 覆盖 salt 之后的部分，其余页从第 0 字节开始
            body = page[(wxdb.SALT_LEN if pgno == 1 else 0):hmac_end]
            digest = hmac_mod.new(mac_key, body, hashlib.sha512)
            digest.update(struct.pack("<I", pgno))
            if not hmac_mod.compare_digest(digest.digest(), page[hmac_end:]):
                return False, f"第 {pgno}/{pages} 页 HMAC 不匹配", pages
    return True, f"{pages} 页全部通过", pages


def verify_installed(
    live_db,
    key_hex,
    expectations,
    plain_out,
    baseline_counts=None,
    db_folder=None,
    verbose=False,
):
    """复查刚写入的线上库。

    expectations: {(table, local_id): {"content": str, "ts": int, "adjust_sort": bool}}
    baseline_counts: {table: 行数} 写入前的快照，用来确认没有丢行
    返回 {"ok": bool, "checks": [{"name","ok","detail"}], "plain": plain_out}
    """
    checks = []

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
        if verbose:
            print(("  [OK] " if ok else "  [FAIL] ") + name + (" — " + str(detail) if detail else ""))

    if not os.path.isfile(live_db):
        add("线上库存在", False, live_db)
        return {"ok": False, "checks": checks, "plain": plain_out}
    size = os.path.getsize(live_db)
    add("线上库非空", size > 0, f"{size} B")

    # 1) 密钥还能开库（page-1 HMAC）——加密这步没写坏
    try:
        enc_key, salt = wxdb.open_key(live_db, key_hex)
        add("page-1 HMAC", True, f"salt={salt.hex()[:16]}…")
    except Exception as exc:  # noqa: BLE001
        add("page-1 HMAC", False, str(exc))
        return {"ok": False, "checks": checks, "plain": plain_out}

    # 1b) 逐页 HMAC（open_key 只管第 1 页，这里把 2..N 页也验掉）
    try:
        pages_ok, pages_detail, _pages = verify_all_pages(live_db, key_hex)
        add("全页 HMAC", pages_ok, pages_detail)
    except Exception as exc:  # noqa: BLE001
        add("全页 HMAC", False, str(exc))
    if not checks[-1]["ok"]:
        return {"ok": False, "checks": checks, "plain": plain_out}

    # 2) 能完整解密 + 完整性
    try:
        info = wxdb.decrypt_db(live_db, key_hex, plain_out)
    except Exception as exc:  # noqa: BLE001
        add("重新解密", False, str(exc))
        return {"ok": False, "checks": checks, "plain": plain_out}
    add("重新解密", True, f"{info.get('pages')} 页 / WAL {info.get('wal_frames', 0)} 帧")

    con = sqlite3.connect(plain_out)
    try:
        integrity = con.execute("pragma integrity_check").fetchone()[0]
        add("integrity_check", integrity == "ok", integrity)

        # 3) 每条暂存修改都真的落到了目标行上
        missing, mismatch = [], []
        for (table, local_id), exp in (expectations or {}).items():
            want_sort = bool(exp.get("adjust_sort"))
            row = _rows_of(con, table, local_id, want_sort)
            if row is None:
                missing.append(f"{table}#{local_id}")
                continue
            if row[0] != exp["content"]:
                mismatch.append(f"{table}#{local_id} 内容不同")
                continue
            if int(row[1]) != int(exp["ts"]):
                mismatch.append(f"{table}#{local_id} 时间 {row[1]}≠{exp['ts']}")
                continue
            if want_sort and int(row[2]) != int(exp["ts"]) * 1000:
                mismatch.append(f"{table}#{local_id} 排序值 {row[2]}")
        add(
            "目标行逐条核对",
            not missing and not mismatch,
            f"共 {len(expectations or {})} 条；"
            + (f"缺失 {missing}" if missing else "")
            + (f" 不一致 {mismatch}" if mismatch else ""),
        )

        # 4) 行数不能因为写回而变少（VACUUM/更新都不该删行）
        if baseline_counts:
            drift = []
            for table, expected in baseline_counts.items():
                if expected is None:
                    continue
                try:
                    actual = con.execute(f'select count(*) from "{table}"').fetchone()[0]
                except sqlite3.Error as exc:
                    drift.append(f"{table} 读不到: {exc}")
                    continue
                if actual != expected:
                    drift.append(f"{table} {expected}→{actual}")
            add("行数一致", not drift, "；".join(drift) or "全部与写入前一致")
    finally:
        con.close()

    # 5) 旧 WAL/SHM 必须已经清掉，否则微信会拿旧 WAL 把修改盖回去
    if db_folder:
        leftovers = [
            ext for ext in ("-wal", "-shm")
            if os.path.exists(os.path.join(db_folder, DEFAULT_DB_NAME + ext))
        ]
        add("旧 WAL/SHM 已清", not leftovers, ",".join(leftovers) or "无残留")

    return {"ok": all(c["ok"] for c in checks), "checks": checks, "plain": plain_out}


def rollback_from(backup_dir, db_folder, db_name=DEFAULT_DB_NAME):
    """把备份目录里的文件原样复制回库目录，并清掉 -wal/-shm。返回恢复的文件列表。"""
    if not os.path.isdir(backup_dir):
        raise RuntimeError(f"备份目录不存在：{backup_dir}")
    restored = []
    for name in os.listdir(backup_dir):
        src = os.path.join(backup_dir, name)
        if not os.path.isfile(src):
            continue
        shutil.copy2(src, os.path.join(db_folder, name))
        restored.append(name)
    for ext in ("-wal", "-shm"):
        stale = os.path.join(db_folder, db_name + ext)
        if os.path.exists(stale):
            try:
                os.remove(stale)
            except OSError:
                pass
    if not restored:
        raise RuntimeError(f"备份目录是空的：{backup_dir}")
    return restored


def table_digests(plain_db, tables=None):
    """每张表「按 rowid 排序后的全部行」的 sha256 + 行数，用于往返比对。

    加密再解密必须逐字节等价地还原数据；只要行内容/行序有任何偏差，
    摘要就对不上。没有解密密钥、也不依赖任何业务字段。
    """
    digests = {}
    con = sqlite3.connect(plain_db)
    try:
        if tables is None:
            tables = [
                name for (name,) in con.execute(
                    "select name from sqlite_master where type='table' and name not like 'sqlite_%'"
                )
            ]
        for table in tables:
            try:
                cur = con.execute(f'select * from "{table}" order by rowid')
            except sqlite3.Error:
                digests[table] = None
                continue
            digest = hashlib.sha256()
            rows = 0
            for row in cur:
                digest.update(repr(row).encode("utf-8", "replace"))
                rows += 1
            digests[table] = (digest.hexdigest(), rows)
    finally:
        con.close()
    return digests


def load_key_for_account(account_id, config_path=None):
    """从 wxedit\\config.json 里按账号取密钥（没有就返回 None）。"""
    path = config_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
    except Exception:  # noqa: BLE001
        return None
    keys = dict(cfg.get("keys") or {})
    account = str(cfg.get("account") or "").strip()
    if account and cfg.get("key"):
        keys.setdefault(account, cfg["key"])
    value = str(keys.get(account_id) or "").strip()
    return value if len(value) == 64 else None


def verify_roundtrip(
    live_db,
    key_hex,
    staged_plain,
    plain_out,
    db_folder=None,
    tables=None,
    verbose=False,
):
    """把「装上去的库」和「暂存明文」逐表摘要比对，确认加密-解密往返无损。"""
    checks = []

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
        if verbose:
            print(("  [OK] " if ok else "  [FAIL] ") + name + (" — " + str(detail) if detail else ""))

    if not os.path.isfile(live_db):
        add("线上库存在", False, live_db)
        return {"ok": False, "checks": checks, "plain": plain_out}
    add("线上库非空", os.path.getsize(live_db) > 0, f"{os.path.getsize(live_db)} B")

    pages_ok, pages_detail, _ = verify_all_pages(live_db, key_hex)
    add("全页 HMAC", pages_ok, pages_detail)
    if not pages_ok:
        return {"ok": False, "checks": checks, "plain": plain_out}

    try:
        wxdb.decrypt_db(live_db, key_hex, plain_out)
        add("重新解密", True, "")
    except Exception as exc:  # noqa: BLE001
        add("重新解密", False, str(exc))
        return {"ok": False, "checks": checks, "plain": plain_out}

    con = sqlite3.connect(plain_out)
    try:
        integrity = con.execute("pragma integrity_check").fetchone()[0]
        add("integrity_check", integrity == "ok", integrity)
    finally:
        con.close()

    want = table_digests(staged_plain, tables)
    got = table_digests(plain_out, tables)
    diff = []
    for table, expected in want.items():
        actual = got.get(table)
        if expected is None or actual is None:
            continue
        if expected != actual:
            if expected[1] != actual[1]:
                diff.append(f"{table} 行数 {expected[1]}→{actual[1]}")
            else:
                diff.append(f"{table} 内容不一致（{expected[1]} 行）")
    add("逐表内容摘要", not diff, "；".join(diff) or f"{len(want)} 张表一致")

    if db_folder:
        db_name = os.path.basename(live_db)
        leftovers = [
            ext for ext in ("-wal", "-shm")
            if os.path.exists(os.path.join(db_folder, db_name + ext))
        ]
        add("旧 WAL/SHM 已清", not leftovers, ",".join(leftovers) or "无残留")

    return {"ok": all(c["ok"] for c in checks), "checks": checks, "plain": plain_out}


def summarize(result):
    """把复查结果压成一行，便于塞进状态栏。"""
    checks = result.get("checks") or []
    passed = sum(1 for c in checks if c["ok"])
    failed = [c["name"] for c in checks if not c["ok"]]
    if result.get("ok"):
        return f"复查 {passed}/{len(checks)} 项通过"
    return f"复查失败 {len(failed)} 项：{', '.join(failed)}"
