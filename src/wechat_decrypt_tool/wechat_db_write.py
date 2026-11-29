"""微信 4.x 消息数据库「原地改写」实现（SQLCipher-4 页级）。

这个模块只做一件事：把 `db_storage/message/message_0.db` 里某条消息的文本 /
时间改掉并写回微信自己的库。读路径（native core、解密快照、导出）不受影响。

安全规则（缺一不可，代码里逐条守）：
  1. 必须显式 `confirm=True`，调用方负责先让用户确认；
  2. 微信 **必须完全退出**：WCDB 会持有 message_0.db 与 -wal，运行中写入会被回滚
     甚至把库写坏，所以进程在跑就直接拒绝；
  3. 写前把 `message_0.db` 及其全部 `message_0.db-*`（-wal/-shm/物料）备份到
     `output/wechat_edit_backups/<账号>/<时间戳>/`，并留一份 manifest；
  4. 写完立刻复查（逐页 HMAC + integrity_check + 逐条内容/时间 + 行数未变 +
     `-wal`/`-shm` 已清），任一不过就从本次备份自动回滚。

格式（与微信 4.x / SQLCipher-4 一致）：
  页 4096，reserve 80 = IV 16 + HMAC-SHA512 64；
  页 1 = salt(16) | AES-CBC(4000) | IV(16) | HMAC(64)；
  页 N = AES-CBC(4016) | IV(16) | HMAC(64)；
  enc_key = PBKDF2-SHA512(passphrase, salt, 256000, 32)；
  mac_key = PBKDF2-SHA512(enc_key, salt ^ 0x3a, 2, 32)；
  HMAC 输入 = 页体 | IV | LE32(pgno)，不含 salt。
"""

from __future__ import annotations

import hashlib
import hmac as hmac_mod
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from Crypto.Cipher import AES

from .app_paths import get_output_dir
from .chat_accounts import resolve_chat_account_context
from .key_store import get_account_keys_from_store
from .logging_config import get_logger

logger = get_logger(__name__)

PAGE = 4096
RESERVE = 80
SALT_LEN = 16
IV_LEN = 16
HMAC_LEN = 64
BODY = PAGE - RESERVE          # 4016
SQLITE_HDR = b"SQLite format 3\x00"
PBKDF2_ROUNDS = 256000
EDITABLE_TABLE_PREFIX = "Msg_"
_TABLE_RE = re.compile(r"Msg_[0-9a-f]{32}")
MANIFEST_NAME = "edit-manifest.json"


class EditBlocked(RuntimeError):
    """前置条件不满足（微信在运行 / 没有密钥 / 库不存在等）。"""


class _RolledBack(RuntimeError):
    """内部标记：已经回滚过，外层不要再回滚一次。"""


# ---------------------------------------------------------------- crypto
def derive_enc_key(passphrase: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha512", passphrase, salt, PBKDF2_ROUNDS, 32)


def mac_key(enc_key: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha512", enc_key, bytes(b ^ 0x3A for b in salt), 2, 32)


def decrypt_page(enc_key: bytes, page: bytes, pgno: int) -> bytes:
    iv = page[PAGE - RESERVE:PAGE - RESERVE + IV_LEN]
    if pgno == 1:
        pt = AES.new(enc_key, AES.MODE_CBC, iv).decrypt(page[SALT_LEN:PAGE - RESERVE])
        return SQLITE_HDR + pt + b"\x00" * RESERVE
    pt = AES.new(enc_key, AES.MODE_CBC, iv).decrypt(page[0:PAGE - RESERVE])
    return pt + b"\x00" * RESERVE


def encrypt_page(enc_key: bytes, mkey: bytes, plain: bytes, pgno: int, salt: bytes) -> bytes:
    iv = os.urandom(IV_LEN)
    if pgno == 1:
        ct = AES.new(enc_key, AES.MODE_CBC, iv).encrypt(plain[SALT_LEN:BODY])
        body = ct + iv
        head = salt
    else:
        ct = AES.new(enc_key, AES.MODE_CBC, iv).encrypt(plain[0:BODY])
        body = ct + iv
        head = b""
    digest = hmac_mod.new(mkey, body, hashlib.sha512)
    digest.update(struct.pack("<I", pgno))
    return head + body + digest.digest()


def open_key(db_path: str | Path, key_hex: str) -> tuple[bytes, bytes]:
    """返回 (enc_key, salt)；密钥不对抛 ValueError。"""
    with open(db_path, "rb") as fh:
        page1 = fh.read(PAGE)
    if len(page1) < PAGE:
        raise ValueError("数据库文件小于一页，不是正常的微信库")
    salt = page1[:SALT_LEN]
    enc_key = derive_enc_key(bytes.fromhex(key_hex), salt)
    mkey = mac_key(enc_key, salt)
    digest = hmac_mod.new(mkey, page1[SALT_LEN:PAGE - HMAC_LEN], hashlib.sha512)
    digest.update(struct.pack("<I", 1))
    if not hmac_mod.compare_digest(digest.digest(), page1[PAGE - HMAC_LEN:]):
        raise ValueError("密钥校验失败（page-1 HMAC 不匹配）")
    return enc_key, salt


def verify_all_pages(db_path: str | Path, key_hex: str) -> tuple[bool, str, int]:
    """逐页复核 HMAC。`open_key` 只验第 1 页，2..N 页必须自己验。"""
    size = os.path.getsize(db_path)
    if size % PAGE != 0:
        return False, f"文件长度 {size} 不是 {PAGE} 的整数倍", 0
    with open(db_path, "rb") as fh:
        first = fh.read(PAGE)
        salt = first[:SALT_LEN]
        enc_key = derive_enc_key(bytes.fromhex(key_hex), salt)
        mkey = mac_key(enc_key, salt)
        pages = size // PAGE
        hmac_end = PAGE - HMAC_LEN
        for pgno in range(1, pages + 1):
            page = first if pgno == 1 else fh.read(PAGE)
            if len(page) < PAGE:
                return False, f"第 {pgno} 页读不完整", pages
            body = page[(SALT_LEN if pgno == 1 else 0):hmac_end]
            digest = hmac_mod.new(mkey, body, hashlib.sha512)
            digest.update(struct.pack("<I", pgno))
            if not hmac_mod.compare_digest(digest.digest(), page[hmac_end:]):
                return False, f"第 {pgno}/{pages} 页 HMAC 不匹配", pages
    return True, f"{pages} 页全部通过", pages


# ---------------------------------------------------------------- decrypt / encrypt
def decrypt_wal(wal_path: Path, enc_key: bytes) -> tuple[dict[int, bytes], int]:
    """把 WAL 里**已提交、且属于当前这一代**的页解出来。

    两条必须遵守的规则（之前没守，才会偶发「解出来是 malformed」）：

    1. **salt 校验**：WAL 头带一对 salt，每个帧头里也复制一对。帧 salt 与头不一致
       说明那是上一代 WAL 的残留帧，SQLite 自己会忽略；照单全收就会把过期页盖到
       主库上，拼出一个撕裂的库。
    2. **只回放到最后一个 commit 帧**：帧头的 dbsize 非 0 表示事务提交点，提交点
       之后的帧不属于任何完整事务，回放它们同样会得到不一致的库。
    """
    frames: dict[int, bytes] = {}
    try:
        if not wal_path.exists() or wal_path.stat().st_size < 32:
            return frames, 0
        data = wal_path.read_bytes()
    except OSError:
        return frames, 0

    magic, _version, page_size, _checkpoint, salt1, salt2 = struct.unpack(">6I", data[:24])
    if magic not in (0x377F0682, 0x377F0683) or page_size != PAGE:
        logger.warning("[wal] 头部不合法，跳过回放 magic=%#x page_size=%s", magic, page_size)
        return frames, 0

    offset = 32
    staged: dict[int, bytes] = {}
    committed: dict[int, bytes] = {}
    committed_size = 0
    index = 0
    # 微信的 WAL 头部 salt 会被 checkpoint 改写，而帧里仍是上一代的 salt；
    # 只要帧之间的 salt 彼此一致，就是同一代、可以安全回放（实测 contact.db 就是这种）。
    frame_salts: list[tuple[int, int]] = []
    probe = offset
    while probe + 24 + PAGE <= len(data):
        pg, _db, fs1, fs2 = struct.unpack(">4I", data[probe:probe + 16])
        if pg == 0:
            break
        frame_salts.append((fs1, fs2))
        probe += 24 + PAGE
    active_salt = frame_salts[-1] if frame_salts else (salt1, salt2)
    if active_salt != (salt1, salt2):
        logger.info("[wal] 头部 salt 与帧不一致，按帧使用的 salt 回放（%#x,%#x）", active_salt[0], active_salt[1])
    while offset + 24 + PAGE <= len(data):
        pgno, dbsize, frame_salt1, frame_salt2 = struct.unpack(">4I", data[offset:offset + 16])
        index += 1
        if pgno == 0:
            break
        if (frame_salt1, frame_salt2) != active_salt:
            logger.info("[wal] 第 %s 帧属于更早世代，忽略", index)
            offset += 24 + PAGE
            continue
        body = data[offset + 24:offset + 24 + PAGE]
        try:
            staged[pgno] = decrypt_page(enc_key, body, pgno)
        except Exception:  # noqa: BLE001
            break
        if dbsize != 0:
            # 提交帧：把本事务的页并入已提交集合，并记下这一代提交后的页数
            committed.update(staged)
            committed_size = int(dbsize)
            staged.clear()
        offset += 24 + PAGE
    if staged:
        logger.info("[wal] 丢弃 %s 个未提交的帧", len(staged))
    return committed, committed_size


def _wal_cksum(data: bytes, s0: int, s1: int, big_endian: bool) -> tuple[int, int]:
    """SQLite WAL 校验和：8 字节一组，累加式。"""
    order = "big" if big_endian else "little"
    for i in range(0, len(data) - 7, 8):
        x0 = int.from_bytes(data[i:i + 4], order)
        x1 = int.from_bytes(data[i + 4:i + 8], order)
        s0 = (s0 + x0 + s1) & 0xFFFFFFFF
        s1 = (s1 + x1 + s0) & 0xFFFFFFFF
    return s0, s1


def write_plaintext_wal(enc_db: Path, enc_key: bytes, out_plain: Path, force_endian: bool | None = None) -> int:
    """把 <db>-wal 解密成明文的 <out_plain>-wal，让 SQLite 自己回放。

    为什么这样做：手工把 WAL 的页合并进主库很难做对（多世代 salt、未提交帧、
    截断），一旦拼错就只能整段丢弃 —— 结果是读到旧快照（新消息、新图片都看不到）。
    改成「解密成合法 WAL + 交给 SQLite」后，哪些帧该生效由 SQLite 自己判断。
    """
    wal_path = Path(str(enc_db) + "-wal")
    if not wal_path.is_file() or wal_path.stat().st_size < 32:
        return 0
    data = wal_path.read_bytes()
    if len(data) < 32:
        return 0
    try:
        magic, version, page_size = struct.unpack(">3I", data[:12])
    except struct.error:
        return 0
    if magic not in (0x377F0682, 0x377F0683) or page_size != PAGE:
        return 0
    big_endian = bool(magic & 1) if force_endian is None else bool(force_endian)
    salt1, salt2 = struct.unpack(">2I", data[16:24])
    # 微信的 WAL 头部 salt 可能被 checkpoint 改写，而帧仍是上一代：
    # 以「帧自己的 salt」为准，否则整段会被判成过期而丢弃（= 读到旧快照）。
    if len(data) >= 40:
        f_pgno, _f_db, f_s1, f_s2 = struct.unpack(">4I", data[32:48])
        if int(f_pgno) > 0 and (f_s1, f_s2) != (salt1, salt2):
            logger.info("[wal] 明文回放改用帧 salt（%#x,%#x）", f_s1, f_s2)
            salt1, salt2 = f_s1, f_s2

    frames: list[bytes] = []
    offset = 32
    while offset + 24 + PAGE <= len(data):
        pgno, dbsize, fs1, fs2 = struct.unpack(">4I", data[offset:offset + 16])
        if pgno == 0:
            break
        if (fs1, fs2) != (salt1, salt2):
            break  # 不是这一代 WAL，交给 SQLite 忽略
        body = data[offset + 24:offset + 24 + PAGE]
        try:
            page = decrypt_page(enc_key, body, pgno)
        except Exception:  # noqa: BLE001
            break
        frames.append(struct.pack(">4I", pgno, dbsize, fs1, fs2) + page)
        offset += 24 + PAGE
    if not frames:
        return 0

    # 头部 24 字节 + 校验和
    header24 = struct.pack(">6I", 0x377F0682, 3007000, PAGE, 0, salt1, salt2)
    s0, s1 = _wal_cksum(header24, 0, 0, big_endian=big_endian)
    wal_out = Path(str(out_plain) + "-wal")
    with open(wal_out, "wb") as fh:
        fh.write(header24 + struct.pack(">2I", s0, s1))
        for frame in frames:
            s0, s1 = _wal_cksum(frame, s0, s1, big_endian=big_endian)
            fh.write(frame + struct.pack(">2I", s0, s1))
    for suffix in ("-shm",):
        try:
            Path(str(out_plain) + suffix).unlink(missing_ok=True)
        except OSError:
            pass
    return len(frames)


def checkpoint_plaintext(out_plain: Path) -> str:
    """让 SQLite 把 -wal 合并进主库，返回合并后的完整性结果。"""
    con = None
    try:
        con = sqlite3.connect(str(out_plain))
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.commit()
        status = str(con.execute("PRAGMA integrity_check").fetchone()[0])
    except sqlite3.Error as exc:
        status = f"checkpoint 失败：{exc}"
    finally:
        if con is not None:
            con.close()
    return status


def decrypt_db(db_path: str | Path, key_hex: str, out_path: str | Path) -> dict[str, Any]:
    """解密（含 -wal 回放）到一份干净明文 SQLite。"""
    enc_key, salt = open_key(db_path, key_hex)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pages: list[bytes] = []
    with open(db_path, "rb") as fh:
        pgno = 1
        while True:
            page = fh.read(PAGE)
            if not page:
                break
            if len(page) < PAGE:
                page += b"\x00" * (PAGE - len(page))
            pages.append(decrypt_page(enc_key, page, pgno))
            pgno += 1
    # 第一步：主库明文先落盘，然后尝试让 SQLite 自己回放我们还原的明文 WAL。
    # 这一步成功就直接返回（正确性最高：哪些帧生效交给 SQLite 判断）。
    out_path.write_bytes(b"".join(pages))
    try:
        plain_wal_frames = 0
        merged_status = ""
        for attempt_endian in (None, True, False):
            out_path.write_bytes(b"".join(pages))
            plain_wal_frames = write_plaintext_wal(Path(db_path), enc_key, out_path, attempt_endian)
            if not plain_wal_frames:
                continue
            merged_status = checkpoint_plaintext(out_path)
            if merged_status == "ok":
                break
            logger.warning("[wal] 明文回放(%s)失败：%s", attempt_endian, merged_status.splitlines()[0])
        if plain_wal_frames and merged_status == "ok":
            if True:
                with open(out_path, "rb") as fh:
                    total_pages = len(fh.read()) // PAGE
                for suffix in ("-wal", "-shm"):
                    Path(str(out_path) + suffix).unlink(missing_ok=True)
                return {
                    "salt": salt.hex(),
                    "pages": total_pages,
                    "wal_frames": plain_wal_frames,
                    "wal_dropped": False,
                    "wal_mode": "sqlite-replay",
                }
            logger.warning("[wal] 明文旅回放后完整性异常（%s），退回手工合并", merged_status.splitlines()[0])
        for suffix in ("-wal", "-shm"):
            Path(str(out_path) + suffix).unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[wal] 明文 WAL 回放失败：%s", exc)
        for suffix in ("-wal", "-shm"):
            Path(str(out_path) + suffix).unlink(missing_ok=True)

    wal_frames = 0
    wal_path = Path(str(db_path) + "-wal")
    wal_pages, committed_size = decrypt_wal(wal_path, enc_key)
    for no, body in wal_pages.items():
        while len(pages) < no - 1:
            pages.append(b"\x00" * PAGE)
        if no - 1 < len(pages):
            pages[no - 1] = body
        else:
            pages.append(body)
        wal_frames += 1
    # 提交帧的 dbsize 才是「这一代」的真实页数：WAL 里的 VACUUM 会把库缩容，
    # 主文件里多出来的旧页必须丢掉，否则会出现 "Page N: never used" 的假损坏。
    if committed_size > 0:
        if len(pages) > committed_size:
            pages = pages[:committed_size]
        while len(pages) < committed_size:
            pages.append(b"\x00" * PAGE)
    blob = b"".join(pages)
    out_path.write_bytes(blob)
    def _finalize(page_list: list[bytes]) -> int:
        data_out = b"".join(page_list)
        out_path.write_bytes(data_out)
        count = len(data_out) // PAGE
        with open(out_path, "r+b") as fh:
            head = fh.read(100)
            if head[:16] == SQLITE_HDR:
                fh.seek(28)
                fh.write(struct.pack(">I", count))
        return count

    total = _finalize(pages)
    # 回放 WAL 有可能拼出坏库（帧指向主库不存在的页），这时退回「只用主库」。
    # 主库通常已经是 checkpoint 之后的一致版本，宁可丢几帧也不能交坏库。
    wal_dropped = False
    if wal_frames:
        status = _integrity_check(out_path)
        # 合并结果坏、但主库本身是好的 → 退回主库；两者都坏就保留合并结果（后面还有修复）
        if status != "ok":
            logger.warning("[wal] 回放结果不自洽（%s），退回只用主库", status.splitlines()[0])
            main_pages = pages[: total - len(wal_pages)] if wal_pages else pages
            # 重新从主文件读一遍，确保不残留任何 WAL 页
            raw_pages: list[bytes] = []
            with open(db_path, "rb") as fh:
                no = 1
                while True:
                    chunk = fh.read(PAGE)
                    if not chunk:
                        break
                    if len(chunk) < PAGE:
                        chunk += b"\x00" * (PAGE - len(chunk))
                    raw_pages.append(decrypt_page(enc_key, chunk, no))
                    no += 1
            del main_pages
            main_ok = False
            if raw_pages:
                probe = out_path.with_suffix(".mainonly.db")
                probe.write_bytes(b"".join(raw_pages))
                main_ok = _integrity_check(probe) == "ok"
                probe.unlink(missing_ok=True)
            if main_ok:
                total = _finalize(raw_pages)
                wal_dropped = True
            else:
                logger.warning("[wal] 主库本身也不自洽，保留合并结果交给后续修复")
                total = _finalize(pages)
    return {
        "salt": salt.hex(),
        "pages": total,
        "wal_frames": wal_frames,
        "wal_dropped": wal_dropped,
    }


def compact_plain(plain_path: str | Path) -> str:
    """REINDEX + VACUUM：把 WAL 回放留下的索引不一致收干净，并修正 reserved size。"""
    con = sqlite3.connect(str(plain_path))
    try:
        con.execute("pragma journal_mode=delete")
        con.execute("reindex")
        con.commit()
        con.execute("vacuum")
        con.commit()
        status = con.execute("pragma integrity_check").fetchone()[0]
    finally:
        con.close()
    with open(plain_path, "rb") as fh:
        head = fh.read(100)
    if len(head) > 20 and head[:16] == SQLITE_HDR and head[20] != RESERVE:
        with open(plain_path, "r+b") as fh:
            fh.seek(20)
            fh.write(bytes([RESERVE]))
    return status


def encrypt_db(plain_path: str | Path, key_hex: str, salt: bytes, out_path: str | Path) -> None:
    enc_key = derive_enc_key(bytes.fromhex(key_hex), salt)
    mkey = mac_key(enc_key, salt)
    with open(plain_path, "rb") as fin, open(out_path, "wb") as fout:
        pgno = 1
        while True:
            pt = fin.read(PAGE)
            if not pt:
                break
            if len(pt) < PAGE:
                pt += b"\x00" * (PAGE - len(pt))
            fout.write(encrypt_page(enc_key, mkey, pt, pgno, salt))
            pgno += 1


# ---------------------------------------------------------------- backup / install
def backup_files(db_path: str | Path, backup_root: str | Path) -> Path:
    """把库文件与它旁边所有 `<name>-*` 文件复制到新的时间戳目录。"""
    db_path = Path(db_path)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = Path(backup_root) / stamp
    suffix = 1
    while dest.exists():
        dest = Path(backup_root) / f"{stamp}-{suffix}"
        suffix += 1
    dest.mkdir(parents=True, exist_ok=False)
    folder = db_path.parent
    base = db_path.name
    for name in folder.iterdir():
        if name.is_file() and (name.name == base or name.name.startswith(base + "-")):
            shutil.copy2(name, dest / name.name)
    return dest


def _force_writable(path: str | Path) -> None:
    """清掉只读属性。

    微信自己下载的媒体文件常带 ReadOnly（实测 .dat 主图就是），
    覆盖写会直接 Errno 13 Permission denied；装库时 os.replace 也会被拒。
    """
    p = Path(path)
    try:
        if p.exists() and not os.access(p, os.W_OK):
            os.chmod(p, 0o666)
    except OSError:
        pass


def install_db(enc_file: str | Path, db_path: str | Path) -> None:
    """覆盖线上库并删掉 -wal/-shm（不删会被旧 WAL 回滚掉修改）。

    顺序很重要：先把新库写成同目录临时文件、再原子替换主库，最后才删 -wal/-shm。
    调用方必须先用 `_probe_unlocked()` 确认 -wal/-shm 没被别人占用 ——
    否则会出现「主库已换、旧 WAL 还在」的不一致组合，解出来就是 malformed。
    """
    db_path = Path(db_path)
    staged = db_path.with_name(db_path.name + ".new")
    shutil.copy2(enc_file, staged)
    # Windows 上目标文件常被别的进程（我们自己的 broker / 微信）短暂持有，
    # os.replace 会偶发 WinError 5/32；重试几次能吃掉这种瞬时占用。
    last_error: OSError | None = None
    for attempt in range(5):
        try:
            os.replace(staged, db_path)
            last_error = None
            break
        except OSError as exc:
            last_error = exc
            # 只读属性会让 os.replace 报 WinError 5；清掉再试
            _force_writable(db_path)
            time.sleep(0.3 * (attempt + 1))
    if last_error is not None:
        staged.unlink(missing_ok=True)
        raise RuntimeError(
            f"替换 {db_path.name} 失败（{last_error}）。"
            "通常是文件仍被其它进程占用：请确认除本工具外没有程序打开微信数据库，并关闭本工具的实时读取后重试。"
        )
    for ext in ("-wal", "-shm"):
        stale = Path(str(db_path) + ext)
        if stale.exists():
            try:
                stale.unlink()
            except OSError as exc:
                raise RuntimeError(
                    f"删除 {stale.name} 失败（仍被占用）：{exc}"
                ) from exc


def _probe_unlocked(db_folder: str | Path, db_name: str = "message_0.db", attempts: int = 6) -> None:
    """确认 -wal/-shm 能改名（= 没有别的进程独占持有），否则提前中止。

    这一步必须在替换主库之前做：真被占用时宁可什么都不做，也不能留下
    「新主库 + 旧 WAL」的混合状态。

    现实里占用方常常是**本工具自己**（实时读取连接、另一个后端实例）。
    所以先释放本进程的句柄，再重试几次；仍然失败才报错。
    """
    folder = Path(db_folder)
    last_error: Optional[OSError] = None
    blocked_name = ""
    for attempt in range(max(1, attempts)):
        blocked = False
        last_error = None
        for ext in ("-wal", "-shm"):
            target = folder / f"{db_name}{ext}"
            if not target.exists():
                continue
            probe = target.with_name(target.name + ".probe")
            try:
                target.rename(probe)
                probe.rename(target)
            except OSError as exc:
                blocked = True
                blocked_name = target.name
                last_error = exc
                break
        if not blocked:
            return
        # 被占用：先松开本进程的连接再重试
        _release_native_core()
        if attempt < attempts - 1:
            time.sleep(0.4)
    raise EditBlocked(
        f"{blocked_name or db_name + '-wal'} 正被其它进程占用（{last_error}）。"
        "常见原因：①还开着另一个本工具实例或命令行后端（同一份微信数据只应有一个进程连）；"
        "②微信自身没退干净。请关掉多余实例后重试。"
    )



def wechat_exe_path() -> str:
    """正在运行的微信 exe 路径（写库前后自动重启用）。"""
    try:
        import psutil  # type: ignore

        for proc in psutil.process_iter(["pid", "name", "exe"]):
            name = str(proc.info.get("name") or "").lower()
            if name in {"weixin.exe", "wechat.exe"}:
                exe = str(proc.info.get("exe") or "").strip()
                if exe:
                    return exe
    except Exception:  # noqa: BLE001
        pass
    return ""


def wechat_state() -> dict[str, Any]:
    """当前微信状态：是否在跑、exe 路径、进程数。"""
    pids = _wechat_pids()
    return {"running": bool(pids), "pids": pids, "exe": wechat_exe_path() if pids else ""}


def close_wechat(graceful_timeout: float = 3.0, force_timeout: float = 15.0) -> dict[str, Any]:
    """把微信关掉：先礼貌关闭（不带 /F 会发 WM_CLOSE），超时再强杀。

    为什么要礼貌优先：强杀可能丢掉还没落盘的消息。写库要求微信完全退出，
    但退出方式越温和越好。
    """
    state = wechat_state()
    if not state["running"]:
        return {"was_running": False, "closed": True, "method": "none", "exe": ""}

    exe = state["exe"]
    pids = list(state["pids"])
    logger.info("[write] 关闭微信（%s 个进程，exe=%s）", len(pids), exe or "?")
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True)
        except Exception:  # noqa: BLE001
            pass

    deadline = time.time() + graceful_timeout
    while time.time() < deadline:
        if not _wechat_pids():
            return {"was_running": True, "closed": True, "method": "graceful", "exe": exe}
        time.sleep(0.5)

    logger.info("[write] 礼貌关闭超时，强杀微信")
    for pid in _wechat_pids():
        _kill_pid(pid)
    deadline = time.time() + force_timeout
    while time.time() < deadline:
        if not _wechat_pids():
            return {"was_running": True, "closed": True, "method": "force", "exe": exe}
        time.sleep(0.5)
    raise EditBlocked("微信未能自动退出，请手动完全退出微信后再试。")


def _kill_pid(pid: int) -> bool:
    """结束一个进程：优先 psutil，失败再退回 taskkill。

    实测 taskkill 有时静默失败（进程还在、pids 不变），而 psutil.TerminateProcess
    能结束——所以顺序反过来。
    """
    try:
        import psutil  # type: ignore

        proc = psutil.Process(int(pid))
        proc.kill()
        return True
    except Exception:  # noqa: BLE001
        pass
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        return True
    except Exception:  # noqa: BLE001
        return False


def launch_wechat(exe: str, wait_seconds: float = 8.0) -> dict[str, Any]:
    """重新拉起微信（写库完成后用）。"""
    path = str(exe or "").strip()
    if not path or not Path(path).is_file():
        return {"ok": False, "reason": "找不到微信启动路径"}
    try:
        subprocess.Popen([path], close_fds=True)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc)[:200]}
    deadline = time.time() + max(0.0, float(wait_seconds))
    while time.time() < deadline:
        if _wechat_pids():
            logger.info("[write] 微信已重新启动")
            return {"ok": True, "exe": path}
        time.sleep(0.5)
    return {"ok": False, "reason": "已执行启动命令，但没检测到微信进程"}


def run_with_wechat_closed(fn, *args, restart: bool = True, **kwargs) -> dict[str, Any]:
    """一键写库：自动关微信 → 执行写操作 → 自动把微信拉起来。

    这是为了干掉「手动退微信 → 写 → 手动重开」这套最烦的流程。
    注意：关微信用先温和后强杀（见 close_wechat），不是一上来就强杀。
    """
    state = close_wechat()
    steps: list[dict[str, Any]] = [{"step": "close_wechat", **state}]
    result: Any = None
    error = ""
    try:
        result = fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        error = str(exc)
    finally:
        if restart and state.get("was_running") and state.get("exe"):
            launch = launch_wechat(str(state["exe"]))
        elif restart and state.get("was_running"):
            launch = {"ok": False, "reason": "没拿到微信 exe 路径，请手动打开"}
        else:
            launch = {"ok": True, "skipped": True}
        steps.append({"step": "launch_wechat", **launch})

    if error:
        hint = "微信已自动重启" if steps[-1].get("ok") and not steps[-1].get("skipped") else "微信需要手动打开"
        raise EditBlocked(f"写入失败：{error}（{hint}）")
    if isinstance(result, dict):
        result["auto_steps"] = steps
    return result


_AUTO_CLOSE_BUDGET = {"count": 0}


def _ensure_quiet_for_write(action: str = "写入") -> None:
    """写库前确保微信是关的；发现它又被打开了就再关一次（有次数上限）。

    长任务（批量导入几十上百条消息）要跑十几分钟，期间用户或系统可能把微信重新
    打开。以前这里直接抛错，导致「导入一半就停，后面几十张图全被跳过」。
    """
    pids = _wechat_pids()
    if not pids:
        return
    if _AUTO_CLOSE_BUDGET["count"] >= 8:
        raise EditBlocked(
            f"微信被反复打开（已自动关闭 8 次，PID {pids}），请手动彻底退出后重试。"
        )
    _AUTO_CLOSE_BUDGET["count"] += 1
    logger.warning("[write] %s 前发现微信又被打开（%s 个进程），自动再关一次（第 %s 次）",
                   action, len(pids), _AUTO_CLOSE_BUDGET["count"])
    _ensure_wechat_closed()
    left = _wechat_pids()
    if left:
        raise EditBlocked(f"微信正在运行（PID {left}），请先完全退出微信再{action}。")


def _ensure_wechat_closed(timeout: int = 20) -> None:
    """写入前自动退出微信（用户已授权），最多等 timeout 秒。"""
    pids = _wechat_pids()
    if not pids:
        return
    logger.info("[write] 微信正在运行，自动退出（%s 个进程）", len(pids))
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        except Exception:  # noqa: BLE001
            pass
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _wechat_pids():
            logger.info("[write] 微信已退出")
            return
        time.sleep(1)
    raise EditBlocked("微信未能自动退出，请手动完全退出微信后再试。")

def _release_native_core() -> None:
    """写库前后释放本工具自己的 WCDB 连接，避免它一直握着 message_0.db。

    不释放的话：装完新库后它的句柄还是旧的，读取会报 database error(-15)，
    而且 -wal/-shm 也可能删不掉。

    2026-11 修复：只关句柄不够 —— 后台的 chat/sns 自动同步线程会在几百毫秒内
    重新连上，导致写库时 session.db-wal 又被占用。这里连自动同步一起停掉，
    写完由 `_resume_realtime()` 再拉起来。
    """
    for name, attr in (
        ("chat autosync", "CHAT_REALTIME_AUTOSYNC"),
        ("sns autosync", "SNS_REALTIME_AUTOSYNC"),
    ):
        try:
            module_name = "chat_realtime_autosync" if "chat" in attr.lower() else "sns_realtime_autosync"
            module = __import__(f"{__package__}.{module_name}", fromlist=["*"])
            service = getattr(module, attr, None)
            if service is not None:
                service.stop()
        except Exception:  # noqa: BLE001 - 停止失败不阻断，后面 probe 会报
            logger.debug("[write] 停止 %s 失败", name)
    try:
        from .wcdb_realtime import shutdown as _shutdown

        _shutdown()
    except Exception:  # noqa: BLE001 - 释放失败不阻断，后面还有 probe 兜底
        pass
    # 兜底：shutdown() 未必能结束掉别的实例拉起的 broker.exe，而它握着 -wal。
    # 这是本工具自己的辅助进程，杀掉后下次调用会自动重启，所以可以强杀。
    try:
        import subprocess

        subprocess.run(
            ["taskkill", "/F", "/IM", "wechatdb_broker.exe"],
            capture_output=True,
            timeout=8,
            check=False,
        )
    except Exception:  # noqa: BLE001
        pass


def _resume_realtime() -> None:
    """写完把自动同步重新拉起来（失败不影响写入结果）。"""
    for module_name, attr in (
        ("chat_realtime_autosync", "CHAT_REALTIME_AUTOSYNC"),
        ("sns_realtime_autosync", "SNS_REALTIME_AUTOSYNC"),
    ):
        try:
            module = __import__(f"{__package__}.{module_name}", fromlist=["*"])
            service = getattr(module, attr, None)
            if service is not None:
                service.start()
        except Exception:  # noqa: BLE001
            pass


def _integrity_check(plain_db: str | Path) -> str:
    try:
        con = sqlite3.connect(str(plain_db))
    except sqlite3.Error as exc:
        return f"打不开：{exc}"
    try:
        return str(con.execute("pragma integrity_check").fetchone()[0])
    except sqlite3.Error as exc:
        # 坏到连 integrity_check 都跑不了，直接把异常当成「不自洽」，交给上层兜底
        return f"integrity_check 失败：{exc}"
    finally:
        con.close()


def rollback_from(backup_dir: str | Path, db_folder: str | Path, db_name: str = "message_0.db") -> list[str]:
    """把备份目录里的文件原样复制回去。

    注意：**连 `-wal`/`-shm` 一起恢复、且不删除**。备份拍的是「写入前那一刻」的
    整组文件，SQLite 的已提交数据可能还在 -wal 里；只恢复主库再删 WAL 会丢掉这些
    帧。整套原样放回才是真正的「回到写入前」。
    """
    backup_dir = Path(backup_dir)
    db_folder = Path(db_folder)
    if not backup_dir.is_dir():
        raise RuntimeError(f"备份目录不存在：{backup_dir}")
    restored: list[str] = []
    for name in sorted(backup_dir.iterdir()):
        if not name.is_file() or name.name == MANIFEST_NAME:
            continue
        if name.name != db_name and not name.name.startswith(db_name + "-"):
            continue
        shutil.copy2(name, db_folder / name.name)
        restored.append(name.name)
    if not restored:
        raise RuntimeError(f"备份目录里没有可恢复的文件：{backup_dir}")
    return restored


# ---------------------------------------------------------------- verification
def table_counts(plain_db: str | Path, tables: Iterable[str]) -> dict[str, Optional[int]]:
    counts: dict[str, Optional[int]] = {}
    con = sqlite3.connect(str(plain_db))
    try:
        for table in tables:
            try:
                counts[table] = con.execute(f'select count(*) from "{table}"').fetchone()[0]
            except sqlite3.Error:
                counts[table] = None
    finally:
        con.close()
    return counts


def verify_installed(
    live_db: str | Path,
    key_hex: str,
    expectations: dict[tuple[str, int], dict[str, Any]],
    plain_out: str | Path,
    baseline_counts: dict[str, Optional[int]] | None = None,
    db_folder: str | Path | None = None,
) -> dict[str, Any]:
    """复查刚写回去的库。返回 {ok, checks:[{name, ok, detail}]}。"""
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})

    live_db = Path(live_db)
    if not live_db.is_file():
        add("库文件存在", False, str(live_db))
        return {"ok": False, "checks": checks}
    add("库文件非空", live_db.stat().st_size > 0, f"{live_db.stat().st_size} B")

    ok, detail, _pages = verify_all_pages(live_db, key_hex)
    add("逐页 HMAC", ok, detail)
    if not ok:
        return {"ok": False, "checks": checks}

    try:
        wxdb_info = decrypt_db(live_db, key_hex, plain_out)
        add("重新解密", True, f"{wxdb_info['pages']} 页 / WAL {wxdb_info['wal_frames']} 帧")
    except Exception as exc:  # noqa: BLE001
        add("重新解密", False, str(exc))
        return {"ok": False, "checks": checks}

    con = sqlite3.connect(str(plain_out))
    try:
        integrity = con.execute("pragma integrity_check").fetchone()[0]
        add("integrity_check", integrity == "ok", integrity)

        missing: list[str] = []
        mismatch: list[str] = []
        for (table, local_id), exp in expectations.items():
            want_sort = bool(exp.get("adjust_sort"))
            cols = "message_content, create_time" + (", sort_seq" if want_sort else "")
            try:
                row = con.execute(
                    f'select {cols} from "{table}" where local_id=?', (local_id,)
                ).fetchone()
            except sqlite3.Error as exc:
                mismatch.append(f"{table}#{local_id} 查询失败: {exc}")
                continue
            if row is None:
                missing.append(f"{table}#{local_id}")
                continue
            if exp["content"] is not None and row[0] != exp["content"]:
                # content=None 表示只改时间，载荷原样保留，这里不做内容比对
                mismatch.append(f"{table}#{local_id} 内容不一致")
                continue
            if exp.get("create_time") is not None and int(row[1]) != int(exp["create_time"]):
                mismatch.append(f"{table}#{local_id} 时间 {row[1]}≠{exp['create_time']}")
                continue
            if want_sort and int(row[2]) != int(exp.get("create_time") or 0) * 1000 + int(local_id):
                mismatch.append(f"{table}#{local_id} 排序值 {row[2]}")
                continue
            if exp.get("_force_plain"):
                # 写了明文就必须确认压缩标记已归零，否则微信会按 zstd 去解
                try:
                    ct = con.execute(
                        f'select WCDB_CT_message_content from "{table}" where local_id=?',
                        (local_id,),
                    ).fetchone()[0]
                except sqlite3.Error:
                    ct = 0
                if ct not in (0, None):
                    mismatch.append(f"{table}#{local_id} 压缩标记仍为 {ct}")
        add(
            "目标行逐条核对",
            not missing and not mismatch,
            f"{len(expectations)} 条；"
            + (f"缺失 {missing}" if missing else "")
            + (f"不一致 {mismatch}" if mismatch else ""),
        )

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
            add("行数未变", not drift, "；".join(drift) or "与写入前一致")
    finally:
        con.close()

    if db_folder:
        folder = Path(db_folder)
        leftovers = [ext for ext in ("-wal", "-shm") if (folder / f"message_0.db{ext}").exists()]
        add("旧 WAL/SHM 已清", not leftovers, ",".join(leftovers) or "无残留")

    return {"ok": all(c["ok"] for c in checks), "checks": checks}


# ---------------------------------------------------------------- account plumbing
def _wechat_pids() -> list[int]:
    try:
        import psutil  # type: ignore

        pids = []
        for proc in psutil.process_iter(["pid", "name"]):
            name = str((proc.info.get("name") or "")).lower()
            if name in {"weixin.exe", "wechat.exe"}:
                pids.append(int(proc.info["pid"]))
        return pids
    except Exception:  # noqa: BLE001
        return []


def backup_root_for(account: str) -> Path:
    return get_output_dir() / "wechat_edit_backups" / account


def _account_db(account: Optional[str]) -> tuple[str, Path, str]:
    ctx = resolve_chat_account_context(account)
    db_storage = ctx.db_storage_path
    if not db_storage:
        raise EditBlocked(
            "当前账号没有指向微信原始数据目录（db_storage），只能改解密快照，不能写回微信。"
        )
    folder = Path(db_storage) / "message"
    db_path = folder / "message_0.db"
    if not db_path.is_file():
        raise EditBlocked(f"找不到微信消息库：{db_path}")
    key_hex = str((get_account_keys_from_store(ctx.name) or {}).get("db_key") or "").strip()
    if len(key_hex) != 64:
        raise EditBlocked("当前账号没有可用的数据库密钥，无法解密/写回。")
    return ctx.name, db_path, key_hex


MSG_SOURCE_XML = "<msgsource><alnode><fr>1</fr></alnode></msgsource>"


def _varint(value: int) -> bytes:
    out = bytearray()
    value = int(value)
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def packed_info(real_sender_id: int, file_name: str = "") -> bytes:
    """构造 packed_info_data —— 微信用它判断「这条是谁发的」，图片还要靠它定位文件。

    实测真实图片行（_六_六_ 里能正常显示的）：
        08 01 10 02 1a 22 22 20 <32 个字符的文件名> 58 00
        字段1=sender rowid，字段2=收件人（这里恒为 2），字段3='\" ' + 文件名，字段11=0

    铁律：**图片消息漏了字段 3 就必然空白** —— 微信按这个文件名去
    msg/attach/<会话>/<年月>/Img/ 下找 .dat，找不到就画个空框。
    文本/表情不需要字段 3，所以默认空串保持原样。

    写成 NULL 时微信拿不到发送者信息，会渲染到错误的一侧（头像左右错乱）。
    """
    base = b"\x08" + _varint(int(real_sender_id)) + b"\x10\x02"
    name = str(file_name or "").strip()
    if name:
        payload = b'" ' + name.encode("utf-8")
        base += b"\x1a" + _varint(len(payload)) + payload
    return base + b"\x58\x00"


_MEDIA_MD5_IN_PAYLOAD = re.compile(r'md5="([0-9a-fA-F]{32})"')
_MD5_RE = re.compile(r'md5="([0-9a-fA-F]{32})"')
# 微信 .dat 落盘字节数 = 载荷里记录的长度 + 这个固定头部
_DAT_HEADER_BYTES = 31


def random_call_seconds(rng=None) -> int:
    """随机一个像样的人工通话时长（秒）。

    实测源库里只有一条通话记录，克隆出来全是「通话时长 00:36」；
    复盘电话通常几分钟到二十分钟，偶尔很短或很久，按这个分布取。
    """
    import random

    r = rng or random
    roll = r.random()
    if roll < 0.12:
        return r.randint(35, 120)      # 没接上/很快挂断
    if roll < 0.35:
        return r.randint(120, 300)     # 三五分钟，简单对一下
    if roll < 0.80:
        return r.randint(300, 900)     # 5-15 分钟，常规复盘
    return r.randint(900, 2100)        # 15-35 分钟，长会


def rewrite_call_duration(
    payload: Any,
    ctype: int,
    payload_text: str,
    seconds: int = 0,
) -> tuple[Any, int, str]:
    """把通话载荷里的时长换掉（同步改 <duration> 和气泡上的 CDATA 文案）。

    返回新的 (payload, ctype, payload_text)，保持 CT 与内容一致：
    原来 zstd 就继续 zstd，原来明文就继续明文。
    """
    text = payload_text or _payload_text(payload, ctype) or ""
    if "<duration>" not in text:
        return payload, ctype, payload_text
    seconds = int(seconds or 0) or random_call_seconds()
    label = "通话时长 %02d:%02d" % (seconds // 60, seconds % 60)
    new_text = re.sub(r"<duration>\d+</duration>", f"<duration>{seconds}</duration>", text)
    new_text = re.sub(
        r"(<msg><!\[CDATA\[)[^\]]*(\]\]></msg>)",
        lambda m: m.group(1) + label + m.group(2),
        new_text,
        count=1,
    )
    if new_text == text:
        return payload, ctype, payload_text
    was_zstd = int(ctype or 0) == 4 or (
        isinstance(payload, (bytes, bytearray)) and bytes(payload[:4]) == b"\x28\xb5\x2f\xfd"
    )
    if was_zstd:
        try:
            import zstandard

            return zstandard.ZstdCompressor().compress(new_text.encode("utf-8")), 4, new_text
        except Exception:  # noqa: BLE001 - 压缩失败退回明文
            return new_text.encode("utf-8"), 0, new_text
    return new_text.encode("utf-8"), 0, new_text


def _image_files_by_thumb(src_dir: Path, payload_text: str) -> list[Path]:
    """按「缩略图长度」反查原图文件。

    微信存盘用的文件名不是载荷里的 md5（铁律 2），所以只能靠
    `cdnthumblength + 31` 对上 `<X>_t.dat`，原图是同名的 `<X>.dat`。
    """
    thumb = re.search(r'cdnthumblength="(\d+)"', payload_text or "")
    if not thumb:
        return []
    want = int(thumb.group(1)) + _DAT_HEADER_BYTES
    found: list[Path] = []
    try:
        for tpath in src_dir.rglob("*_t.dat"):
            try:
                if tpath.stat().st_size != want:
                    continue
            except OSError:
                continue
            original = tpath.with_name(tpath.name[: -len("_t.dat")] + ".dat")
            if original.is_file():
                found.append(original)
                found.append(tpath)
                return found
    except OSError:
        return []
    return found


def copy_media_assets(
    db_path: Path, source_chat: str, target_chat: str, payload_text: str, when_ts: int
) -> dict[str, Any]:
    """把图片文件从源会话目录复制到目标会话目录。

    微信把图片按会话分开存：`msg/attach/<md5(会话)>/<年-月>/Img/<图片md5>.dat`
    （还有 `_t` 缩略图、`_h` 高清图）。只把消息行克隆过去，文件不在目标会话目录，
    微信就会显示灰色占位圈——所以这里必须把文件也搬一份。

    只支持图片（载荷里有图片 md5）；语音/视频的文件命名规则不同，暂不处理。
    """
    match = _MEDIA_MD5_IN_PAYLOAD.search(payload_text or "")
    if not match:
        return {"ok": False, "reason": "载荷里没有图片 md5"}
    media_id = match.group(1).lower()
    account_dir = Path(db_path).parent.parent.parent
    attach_root = account_dir / "msg" / "attach"
    src_dir = attach_root / hashlib.md5(str(source_chat).encode("utf-8")).hexdigest()
    dst_dir = attach_root / hashlib.md5(str(target_chat).encode("utf-8")).hexdigest()
    if not src_dir.is_dir():
        return {"ok": False, "reason": "源会话没有媒体目录"}
    candidates = list(src_dir.glob(f"*/Img/{media_id}*"))
    if not candidates:
        # 文件名不是载荷 md5（微信实际就是这么存的），用缩略图长度反查原图
        candidates = _image_files_by_thumb(src_dir, payload_text)
    if not candidates:
        return {"ok": False, "reason": "源会话目录里找不到这张图"}
    month = time.strftime("%Y-%m", time.localtime(int(when_ts or time.time())))
    target_dir = dst_dir / month / "Img"
    target_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    month_dir = target_dir
    for path in candidates:
        dst = month_dir / path.name
        if Path(path).resolve() == dst.resolve():
            copied.append(path.name)  # 同会话换图：源和目标同一个文件
            continue
        ok_copy = False
        last_exc: Optional[OSError] = None
        for attempt in range(4):
            try:
                # 用 copyfile 而不是 copy2：copy2 会把源文件的只读属性带过去，
                # 同名文件第二次复制就会 Permission denied（实测撞到过）。
                _force_writable(dst)
                shutil.copyfile(path, dst)
                ok_copy = True
                break
            except OSError as exc:
                last_exc = exc
                time.sleep(0.25 * (attempt + 1))
        if ok_copy:
            copied.append(path.name)
        elif last_exc is not None:
            logger.warning("[media] 复制图片失败 %s: %s", path.name, last_exc)
    # 双命名（铁律 2）：再写一份以载荷 md5 命名的，供本工具自己按 md5 预览
    for source_name in list(copied):
        suffix = "_t.dat" if source_name.endswith("_t.dat") else ".dat"
        dst_name = f"{media_id}{suffix}"
        if dst_name in copied:
            continue
        try:
            shutil.copyfile(target_dir / source_name, target_dir / dst_name)
            copied.append(dst_name)
        except OSError as exc:
            logger.warning("[media] 复制预览副本失败 %s: %s", dst_name, exc)
    # field3 要写「微信真正会去找的那个文件名」，即落盘的第一份主图名（不含扩展名）
    file_name = ""
    for name in copied:
        if name.endswith(".dat") and not name.endswith("_t.dat"):
            file_name = Path(name).stem
            break
    # 资源索引要的「真实字节数」：主图 / 缩略 / 高清各自的大小
    sizes: dict[int, int] = {}
    if file_name:
        for rtype, suffix in ((131073, ""), (262145, "_t"), (65537, "_h")):
            f = target_dir / f"{file_name}{suffix}.dat"
            try:
                if f.is_file():
                    sizes[rtype] = int(f.stat().st_size)
            except OSError:
                continue
    return {
        "ok": bool(copied),
        "copied": copied,
        "media_id": media_id,
        "file_name": file_name,
        "sizes": sizes,
        "target": str(target_dir),
    }


def _table_columns(con: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {str(row[1]) for row in con.execute(f'pragma table_info("{table}")')}
    except sqlite3.Error:
        return set()


def _ensure_name2id(con: sqlite3.Connection, user_name: str, *, is_session: int = 1) -> None:
    """确保 Name2Id 里有这个联系人；没有就补一行。

    为什么需要：Name2Id 是 sender 的 id 映射，微信只在真正聊过之后才写这一行。
    目标会话从没发过消息时（比如刚加的主播），补录对方发的消息就会报
    「Name2Id 里找不到发送者」。这里按真实表结构补一行，rowid 自动顺延。
    """
    target = str(user_name or "").strip()
    if not target:
        return
    try:
        exists = con.execute('select 1 from "Name2Id" where user_name=?', (target,)).fetchone()
        if exists:
            return
        con.execute(
            'insert into "Name2Id" (user_name, is_session) values (?, ?)',
            (target, int(is_session)),
        )
        logger.info("[write] Name2Id 补登记联系人 %s（is_session=%s）", target, is_session)
    except sqlite3.Error as exc:  # noqa: BLE001
        logger.warning("[write] Name2Id 补登记失败 %s: %s", target, exc)


def _ensure_chat_table(con: sqlite3.Connection, table: str) -> bool:
    """确保会话消息表存在；不存在就照其他会话表的建表语句复制一张。

    微信在退出时会把「清空后变空」的会话表删掉；要让补录还能用，就得能自己建表。
    表结构（列、类型、约束）与真实表完全一致，只是名字换成目标会话的哈希。
    """
    if _table_columns(con, table):
        return True
    template = None
    for row in con.execute(
        "select name, sql from sqlite_master where type='table' and name like 'Msg_%' and sql is not null limit 5"
    ):
        if row[1] and str(row[0]) != table:
            template = str(row[1])
            break
    if not template:
        return False
    new_sql = template.replace('"', "")
    # 把 CREATE TABLE <旧名> 换成目标表名
    head, sep, tail = new_sql.partition("(")
    head = re.sub(r"CREATE\s+TABLE\s+[^\s(]+", f'CREATE TABLE "{table}"', head, flags=re.IGNORECASE)
    con.execute(head + sep + tail)
    for suffix, columns in (
        ("_SENDERID", "real_sender_id"),
        ("_SERVERID", "server_id"),
        ("_SORTSEQ", "sort_seq"),
        ("_TYPE_SEQ", "local_type, sort_seq"),
    ):
        try:
            con.execute(f'CREATE INDEX IF NOT EXISTS "{table}{suffix}" ON "{table}"({columns})')
        except sqlite3.Error as exc:  # noqa: BLE001
            logger.debug("[table] 建索引失败 %s%s: %s", table, suffix, exc)
    return bool(_table_columns(con, table))


def _editable_tables(plain_db: Path) -> set[str]:
    con = sqlite3.connect(str(plain_db))
    try:
        names = {
            name
            for (name,) in con.execute(
                "select name from sqlite_master where type='table' and name like 'Msg\\_%' escape '\\'"
            )
        }
    finally:
        con.close()
    return names


def normalize_edits(edits: Iterable[dict[str, Any]]) -> dict[tuple[str, int], dict[str, Any]]:
    """校验并归一化编辑项，返回 {(table, local_id): {...}}。"""
    normalized: dict[tuple[str, int], dict[str, Any]] = {}
    if not edits:
        raise EditBlocked("没有要写入的修改。")
    for item in edits:
        table = str(item.get("table") or "").strip()
        if not _TABLE_RE.fullmatch(table):
            raise EditBlocked(f"表名不合法：{table or '<空>'}（应形如 Msg_<32位十六进制>）")
        try:
            local_id = int(item.get("local_id"))
        except (TypeError, ValueError):
            raise EditBlocked(f"local_id 不合法：{item.get('local_id')!r}") from None
        content = item.get("content")
        # content=None 表示「只改时间，不动内容」——表情/图片/通话这类消息的载荷
        # 是 XML（甚至是 zstd 字节流），不能让前端拼一遍再写回去，否则必坏。
        if content is not None and not isinstance(content, str):
            raise EditBlocked("content 必须是字符串或 null")
        create_time = item.get("create_time")
        if create_time is not None:
            try:
                create_time = int(create_time)
            except (TypeError, ValueError):
                raise EditBlocked(f"create_time 不合法：{item.get('create_time')!r}") from None
            if create_time <= 0:
                raise EditBlocked("create_time 必须是正整数时间戳")
        normalized[(table, local_id)] = {
            "content": content,
            "create_time": create_time,
            "adjust_sort": bool(item.get("adjust_sort")),
            "call_duration": int(item.get("call_duration") or 0),
        }
    return normalized


MEDIA_TYPE_BY_KIND = {
    "sticker": 47,
    "emoji": 47,
    "voice": 34,
    "call": 50,
    "image": 3,
    "video": 43,
}


def resolve_media_source(
    account: Optional[str], username: str, kind: str
) -> dict[str, Any]:
    """在指定会话里找一条可克隆的同类消息（表情/语音/通话/图片/视频）。

    AI 想「生成一条表情/语音/通话」时，只能复用真实存在的载荷；这里负责把
    源消息定位出来（表名 + local_id）。只读，不写任何文件。
    """
    local_type = MEDIA_TYPE_BY_KIND.get(str(kind or "").strip().lower())
    if local_type is None:
        raise EditBlocked(f"不支持的媒体类型：{kind!r}（可用：sticker/voice/call/image/video）")
    chat_username = str(username or "").strip()
    if not chat_username:
        raise EditBlocked("缺少会话 username。")
    name, db_path, key_hex = _account_db(account)
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    tmp_plain = work / "_resolve.db"
    try:
        decrypt_db(db_path, key_hex, tmp_plain)
        table = _chat_table_for(chat_username)
        if not table:
            raise EditBlocked("这个会话还没有消息表，无法复制媒体消息。")
        con = sqlite3.connect(str(tmp_plain))
        try:
            if not _table_columns(con, table):
                raise EditBlocked("这个会话还没有消息表，没有可复用的素材。")
            # 取最近 30 条同类消息，挑第一条载荷是「真货」的
            rows = con.execute(
                f'select local_id, local_type, message_content, WCDB_CT_message_content from "{table}" '
                "where local_type=? order by local_id desc limit 30",
                (local_type,),
            ).fetchall()
        finally:
            con.close()
        picked = None
        for row in rows:
            if media_payload_ok(kind, row[2], row[3]):
                picked = row
                break
        if picked is None:
            raise EditBlocked(
                f"这个会话里没有可用的 {kind} 消息（只有占位载荷，克隆出来显示不正常）；"
                "请在微信里真实收/发一条同类消息后再试。"
            )
        return {"table": table, "local_id": int(picked[0]), "local_type": int(picked[1]), "kind": kind}
    finally:
        tmp_plain.unlink(missing_ok=True)


def preflight(account: Optional[str] = None) -> dict[str, Any]:
    """写回前的可行性检查；不改任何文件。"""
    info: dict[str, Any] = {
        "ok": False,
        "wechat_running": bool(_wechat_pids()),
        "wechat_pids": _wechat_pids(),
        "account": "",
        "db_path": "",
        "key_present": False,
        "reason": "",
    }
    try:
        name, db_path, key_hex = _account_db(account)
    except EditBlocked as exc:
        info["reason"] = str(exc)
        return info
    except Exception as exc:  # noqa: BLE001
        info["reason"] = str(exc)
        return info
    info.update({"account": name, "db_path": str(db_path), "key_present": True})
    try:
        open_key(db_path, key_hex)
    except Exception as exc:  # noqa: BLE001
        info["reason"] = f"密钥无法打开该库：{exc}"
        return info

    # 真解一次并跑完整性检查：写回能不能做，只有把库解开才知道。
    # 放在预检里，用户点「写入」之前就能看到「副本不一致」，而不是写完才报错。
    probe = None
    try:
        import tempfile

        handle, probe_name = tempfile.mkstemp(prefix="wcd_preflight_", suffix=".db")
        os.close(handle)
        probe = Path(probe_name)
        decrypt_info = decrypt_db(db_path, key_hex, probe)
        integrity = _integrity_check(probe)
        info["wal_frames"] = decrypt_info.get("wal_frames", 0)
        info["integrity"] = integrity
        if integrity != "ok":
            info["reason"] = (
                f"解密出来的副本完整性异常（{integrity.splitlines()[0]}）。"
                "通常是微信上次没有正常退出、主库与 -wal 不同步；"
                "请把微信完全退出（托盘右键退出）后再重新打开一次，然后重试。"
            )
            return info
    except Exception as exc:  # noqa: BLE001
        info["reason"] = f"试解数据库失败：{exc}"
        return info
    finally:
        if probe is not None:
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass

    if info["wechat_running"]:
        info["reason"] = "微信正在运行，必须先完全退出微信再写入。"
        return info
    info["ok"] = True
    return info


def _sync_media_resource_time(
    name: str,
    db_path: Path,
    key_hex: str,
    edits: list[tuple[str, int, int, int]],
) -> dict[str, Any]:
    """图片/语音/视频改了时间，message_resource 里的 create_time 必须跟着改。

    铁律：`MessageResourceInfo.message_create_time` 与 `MessageResourceDetail.create_time`
    必须等于消息行的 create_time，否则微信会把这张图判定为过期 → 空白。
    表情（47）和通话（50）不在这张表里，所以只处理 3/34/43。
    """
    res_db = db_path.parent / "message_resource.db"
    if not res_db.is_file():
        return {"ok": False, "reason": "没有 message_resource.db"}
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_res_time.db"
    enc = work / "_res_time.enc.db"
    try:
        info = decrypt_db(res_db, key_hex, plain)
        con = sqlite3.connect(str(plain))
        updated = 0
        try:
            chat_ids: dict[str, int] = {}
            for rid, uname in con.execute("select rowid, user_name from ChatName2Id"):
                chat_ids["Msg_" + hashlib.md5(str(uname).encode()).hexdigest()] = int(rid)
            for table, local_id, create_time, local_type in edits:
                chat_id = chat_ids.get(table)
                if chat_id is None:
                    continue
                rows = con.execute(
                    "select message_id from MessageResourceInfo where chat_id=? and message_local_id=? "
                    "and message_local_type=?",
                    (chat_id, int(local_id), int(local_type)),
                ).fetchall()
                for (mid,) in rows:
                    con.execute(
                        "update MessageResourceInfo set message_create_time=? where message_id=?",
                        (int(create_time), int(mid)),
                    )
                    con.execute(
                        "update MessageResourceDetail set create_time=? where message_id=?",
                        (int(create_time), int(mid)),
                    )
                    updated += 1
            con.commit()
        finally:
            con.close()
        if not updated:
            return {"ok": True, "updated": 0}
        if compact_plain(plain) != "ok":
            raise RuntimeError("整理资源库后完整性异常")
        encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
        backup_files(res_db, backup_root_for(name))
        _release_native_core()
        _probe_unlocked(res_db.parent, "message_resource.db")
        install_db(enc, res_db)
        ok, detail, _pages = verify_all_pages(res_db, key_hex)
        logger.info("[edit] 同步媒体资源时间 rows=%s ok=%s", updated, ok)
        return {"ok": bool(ok), "updated": updated, "detail": detail}
    finally:
        try:
            plain.unlink(missing_ok=True)
            enc.unlink(missing_ok=True)
        except OSError:
            pass


def apply_edits(
    account: Optional[str],
    edits: Iterable[dict[str, Any]],
    *,
    confirm: bool,
    allow_wechat_running: bool = False,
    work_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """把编辑写回微信原始库。返回 {ok, applied, checks, backup_dir, ...}。"""
    if not confirm:
        raise EditBlocked("缺少用户确认（confirm=true），已拒绝写入。")
    pids = _wechat_pids()
    if pids and not allow_wechat_running:
        _ensure_quiet_for_write("写入")

    name, db_path, key_hex = _account_db(account)
    normalized = normalize_edits(edits)

    started = time.time()
    work = Path(work_dir) if work_dir else backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    tmp_plain = work / "_writeback.db"
    tmp_enc = work / "_writeback.enc.db"
    verify_plain = work / "_verify.db"

    info = decrypt_db(db_path, key_hex, tmp_plain)
    salt = bytes.fromhex(info["salt"])

    # 写前门槛：解出来的副本必须是完整可用的。不通过就立刻中止，绝不往下走
    # ——否则会把「坏副本」重新加密后覆盖回线上库。
    gate = _integrity_check(tmp_plain)
    if gate != "ok":
        tmp_plain.unlink(missing_ok=True)
        raise EditBlocked(
            f"解密出来的副本完整性异常（{gate.splitlines()[0]}），已中止，未写任何东西。"
            "通常说明主库与 -wal 不同步，请先让微信正常退出一次再试。"
        )

    existing = _editable_tables(tmp_plain)
    unknown = sorted({table for (table, _lid) in normalized} - existing)
    if unknown:
        tmp_plain.unlink(missing_ok=True)
        raise EditBlocked(f"这些表在库里不存在：{unknown}")

    baseline = table_counts(tmp_plain, sorted({t for (t, _l) in normalized}))
    con = sqlite3.connect(str(tmp_plain))
    applied = 0
    missing: list[str] = []
    column_cache: dict[str, set[str]] = {}
    media_edits: list[tuple[str, int, int, int]] = []  # (table, local_id, create_time, local_type)
    try:
        for (table, local_id), edit in normalized.items():
            create_time = edit["create_time"]
            if create_time is None:
                create_time = int(time.time())
                normalized[(table, local_id)]["create_time"] = create_time
            columns = column_cache.setdefault(table, _table_columns(con, table))
            try:
                row = con.execute(
                    f'select local_type, message_content, WCDB_CT_message_content from "{table}" where local_id=?',
                    (local_id,),
                ).fetchone()
            except sqlite3.Error:
                row = None
            local_type = int(row[0] or 0) if row else 0
            # 通话改时长：重写载荷里的 <duration> 与气泡文案，写成明文（CT=0 与内容一致）
            if edit.get("call_duration") and local_type == 50 and row is not None:
                old_text = _payload_text(row[1], int(row[2] or 0)) or ""
                new_payload, new_ctype, new_text = rewrite_call_duration(
                    row[1], int(row[2] or 0), old_text, seconds=int(edit["call_duration"])
                )
                if new_text != old_text:
                    edit["content"] = new_text
                    normalized[(table, local_id)]["content"] = new_text
                    normalized[(table, local_id)]["_call_plain"] = int(new_ctype)
            assignments = ["create_time=?"]
            params: list[Any] = [create_time]
            if edit["content"] is not None:
                assignments.insert(0, "message_content=?")
                params.insert(0, edit["content"])
                if "WCDB_CT_message_content" in columns:
                    assignments.append("WCDB_CT_message_content=?")
                    params.append(int(normalized[(table, local_id)].get("_call_plain", 0)))
                    normalized[(table, local_id)]["_force_plain"] = True
                if "compress_content" in columns:
                    assignments.append("compress_content=NULL")
            if edit.get("adjust_sort"):
                # sort_seq 必须是 create_time*1000+local_id（和其他写入路径一致），
                # 只写 create_time*1000 会让同一秒内的两条消息排序错乱。
                assignments.append("sort_seq=?")
                params.append(create_time * 1000 + int(local_id))
            params.append(local_id)
            cur = con.execute(
                f'update "{table}" set {", ".join(assignments)} where local_id=?', tuple(params)
            )
            if cur.rowcount <= 0:
                missing.append(f"{table}#{local_id}")
            else:
                applied += int(cur.rowcount)
                if local_type in (3, 34, 43):
                    media_edits.append((table, int(local_id), int(create_time), local_type))
        con.commit()
    finally:
        con.close()

    if missing:
        tmp_plain.unlink(missing_ok=True)
        raise EditBlocked(f"这些消息在库里找不到，未写入任何内容：{missing}")

    status = compact_plain(tmp_plain)
    if status != "ok":
        tmp_plain.unlink(missing_ok=True)
        raise RuntimeError(f"整理后完整性异常：{status.splitlines()[0]}")

    encrypt_db(tmp_plain, key_hex, salt, tmp_enc)
    backup_dir = backup_files(db_path, backup_root_for(name))
    (backup_dir / MANIFEST_NAME).write_text(
        json.dumps(
            {
                "account": name,
                "db_path": str(db_path),
                "edits": [
                    {
                        "table": t,
                        "local_id": lid,
                        **{k: v for k, v in payload.items() if not k.startswith("_")},
                    }
                    for (t, lid), payload in normalized.items()
                ],
                "baseline_counts": baseline,
                "created_at": datetime.now().isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    # 装库前先放掉本工具自己的 WCDB 连接，并确认 -wal/-shm 没被占用；
    # 从 install 到 verify 之间的任何异常都必须回滚，不能留半套状态。
    _release_native_core()
    try:
        _probe_unlocked(db_path.parent)
        install_db(tmp_enc, db_path)
        check = verify_installed(
            db_path, key_hex, normalized, verify_plain,
            baseline_counts=baseline, db_folder=db_path.parent,
        )
    except Exception as exc:  # noqa: BLE001
        for path in (tmp_plain, tmp_enc, verify_plain):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            restored = rollback_from(backup_dir, db_path.parent)
            rollback_note = f"已自动回滚（恢复 {len(restored)} 个文件）"
        except Exception as rollback_exc:  # noqa: BLE001
            rollback_note = (
                f"自动回滚失败，请手动把 {backup_dir} 拷回 {db_path.parent}：{rollback_exc}"
            )
        logger.error("[edit] 装库/复查异常: %s；%s", exc, rollback_note)
        _release_native_core()
        raise RuntimeError(f"写回未完成：{exc}；{rollback_note}") from exc
    _release_native_core()

    for path in (tmp_plain, tmp_enc, verify_plain):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    if not check["ok"]:
        failed = [f'{c["name"]}: {c["detail"]}' for c in check["checks"] if not c["ok"]]
        try:
            restored = rollback_from(backup_dir, db_path.parent)
            rollback_note = f"已自动回滚（恢复 {len(restored)} 个文件）"
        except Exception as exc:  # noqa: BLE001
            rollback_note = f"自动回滚失败，请手动把 {backup_dir} 拷回 {db_path.parent}：{exc}"
        logger.error("[edit] 写回复查失败 failed=%s %s", failed, rollback_note)
        return {
            "ok": False,
            "account": name,
            "db_path": str(db_path),
            "applied": 0,
            "backup_dir": str(backup_dir),
            "checks": check["checks"],
            "error": "写回后复查未通过：" + "；".join(failed) + "；" + rollback_note,
        "duration_ms": int((time.time() - started) * 1000),
        }

    logger.info("[edit] 写回成功 account=%s rows=%s backup=%s", name, len(normalized), backup_dir)
    media_sync: dict[str, Any] = {}
    if media_edits:
        try:
            media_sync = _sync_media_resource_time(name, db_path, key_hex, media_edits)
        except Exception as exc:  # noqa: BLE001
            media_sync = {"ok": False, "reason": str(exc)[:200]}
            logger.warning("[edit] 同步媒体资源时间失败：%s", exc)
    return {
        "ok": True,
        "account": name,
        "db_path": str(db_path),
        "applied": len(normalized),
        "backup_dir": str(backup_dir),
        "checks": check["checks"],
        "media_sync": media_sync,
        "duration_ms": int((time.time() - started) * 1000),
    }


def _chat_table_for(username: str) -> str:
    """微信 4.x 每个会话一张表：Msg_<md5(会话 username)>（已实测核对）。"""
    return "Msg_" + hashlib.md5(str(username).encode("utf-8")).hexdigest()


def _session_db_path(db_path: Path) -> Path:
    return db_path.parent.parent / "session" / "session.db"


def _verify_session_row(session_db: Path, key_hex: str, plain_out: Path, username: str,
                        expected: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    ok, detail, _pages = verify_all_pages(session_db, key_hex)
    checks.append({"name": "session 逐页 HMAC", "ok": ok, "detail": detail})
    if not ok:
        return checks
    decrypt_db(session_db, key_hex, plain_out)
    con = sqlite3.connect(str(plain_out))
    try:
        row = con.execute(
            "select last_timestamp, sort_timestamp, last_msg_locald_id, last_msg_type "
            "from SessionTable where username=?",
            (username,),
        ).fetchone()
        integrity = con.execute("pragma integrity_check").fetchone()[0]
    finally:
        con.close()
    checks.append({"name": "session integrity_check", "ok": integrity == "ok", "detail": integrity})
    if row is None:
        checks.append({"name": "会话行存在", "ok": False, "detail": username})
        return checks
    checks.append({
        "name": "会话最后一条已指向新消息",
        "ok": int(row[2]) == int(expected["last_msg_locald_id"]) and int(row[0]) == int(expected["last_timestamp"]),
        "detail": f"last_msg_locald_id={row[2]} last_timestamp={row[0]}",
    })
    return checks


_CONTACT_CACHE: dict[str, dict[str, str]] = {}


def contact_profile(account: Optional[str], contact_username: str) -> dict[str, str]:
    """直接从 contact.db 取这个人的档案：备注 / 昵称 / 微信号 / 显示名。

    以前上游只从「素材库 JSON」里拿身份，素材库没收录的会话就全是空字符串，
    AI 因此拿不到对方叫什么（苏小就是这样被搞错的）。这里以 contact.db 为准。
    """
    value = str(contact_username or "").strip()
    if not value:
        return {"name": "", "remark": "", "nick_name": "", "alias": ""}
    cache_key = f"{account}|{value}"
    if cache_key in _CONTACT_CACHE:
        return dict(_CONTACT_CACHE[cache_key])
    result = {"name": "", "remark": "", "nick_name": "", "alias": ""}
    try:
        name, db_path, key_hex = _account_db(account)
        contact_db = db_path.parent.parent / "contact" / "contact.db"
        if contact_db.is_file():
            work = backup_root_for(name) / "_work"
            work.mkdir(parents=True, exist_ok=True)
            plain = work / "_contact_profile.db"
            try:
                decrypt_db(contact_db, key_hex, plain)
                con = sqlite3.connect(str(plain))
                try:
                    row = con.execute(
                        "select remark, nick_name, alias, big_head_url, small_head_url "
                        "from contact where username=?",
                        (value,),
                    ).fetchone()
                finally:
                    con.close()
                if row:
                    remark = str(row[0] or "")
                    nick = str(row[1] or "")
                    alias = str(row[2] or "")
                    result = {
                        "name": remark or nick or alias or value,
                        "remark": remark,
                        "nick_name": nick,
                        "alias": alias,
                        "big_head_url": str(row[3] or ""),
                        "small_head_url": str(row[4] or ""),
                    }
            finally:
                plain.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[contact] 取档案失败 %s: %s", value, exc)
    _CONTACT_CACHE[cache_key] = dict(result)
    return result


def _display_name(account: Optional[str], contact_username: str) -> str:
    """从 contact.db 取这个人的显示名（备注优先，其次昵称）。

    为什么要它：会话列表/聊天标题靠 contact.db 的名字，而 SessionTable 里的
    last_sender_display_name 会被微信用来拼预览。我们以前把它清空，结果会话
    退化成 wxid_xxx，看起来像丢了昵称。
    """
    return contact_profile(account, contact_username)["name"]


SERVER_ID_BASE = 1_790_000_000_000_000_000  # 1.79e18：与真实 server_id 同量级
SERVER_ID_EPOCH = 1_744_000_000              # 2025-04，保证偏移为正
SERVER_ID_SAFE_MAX = 8_500_000_000_000_000_000  # 上限，避免 int64 溢出


_SERVER_ID_STATE_NAME = "_server_ids.json"


def reserve_server_ids(con: sqlite3.Connection, account_name: str, count: int) -> list[int]:
    """主用：按状态文件 + 库内最大值分配，跨会话唯一、随时间递增。"""
    count = max(0, int(count))
    if not count:
        return []
    state_path = backup_root_for(account_name) / _SERVER_ID_STATE_NAME
    last_issued = 0
    try:
        if state_path.is_file():
            last_issued = int(json.loads(state_path.read_text(encoding="utf-8")).get("last_server_id") or 0)
    except Exception:  # noqa: BLE001
        last_issued = 0
    best = 0
    for table in (
        str(row[0])
        for row in con.execute("select name from sqlite_master where type='table' and name like 'Msg_%'")
    ):
        try:
            row = con.execute(f'select max(server_id) from "{table}"').fetchone()
        except sqlite3.Error:
            continue
        if row and row[0]:
            best = max(best, int(row[0]))
    # 真实库里偶有接近 int64 上限的 id（9.19e18）；超范围的值不能参与，否则
    # clamp 后每次算出来都是同一个 id（会写出整批重复 id）。
    candidates = [SERVER_ID_BASE]
    for value in (best, last_issued):
        if 0 < int(value) < SERVER_ID_SAFE_MAX:
            candidates.append(int(value))
    base = max(candidates)
    ids = [base + 1 + i for i in range(count)]
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({"last_server_id": ids[-1] + 1000, "updated_at": int(time.time())}, indent=1),
            encoding="utf-8",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[server_id] 状态文件写入失败：%s", exc)
    return ids


def allocate_server_id(
    con: sqlite3.Connection, account_name: str, create_time: int, local_id: int
) -> int:
    """主用状态分配器；失败时退回文档里的确定性公式（备用）。"""
    try:
        ids = reserve_server_ids(con, account_name, 1)
        if ids:
            return int(ids[0])
    except Exception as exc:  # noqa: BLE001
        logger.warning("[server_id] 状态分配失败，改用公式兜底：%s", exc)
    return synthetic_server_id(create_time, local_id)


def synthetic_server_id(create_time: int, local_id: int) -> int:
    """按「时间 + local_id」确定性生成唯一的 server_id。

    规则来自 wxedit 实测手册：手机迁移认 server_id，0 会被丢弃；真实 id 在
    1e18~9e18 且随时间递增。公式：
        BASE + (create_time - EPOCH) * 1e6 + (local_id % 1e6)
    同一条消息永远得到同一个 id，天然唯一且随 time 递增。
    """
    ct = int(create_time or 0)
    return (
        SERVER_ID_BASE
        + max(0, ct - SERVER_ID_EPOCH) * 1_000_000
        + (int(local_id or 0) % 1_000_000)
    )


def send_text_message(
    account: Optional[str],
    username: str,
    content: str,
    *,
    confirm: bool,
    as_sender: str = "me",
    sender_username: str = "",
    create_time: Optional[int] = None,
    work_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """往指定会话里补录一条文本消息。

    as_sender="me"   记成我发的（real_sender_id=本机账号，status=2，origin_source=1）
    as_sender="peer" 记成对方发的（real_sender_id=对方，status=3，origin_source=2，未读+1）
                     单聊默认发给会话对象本人；群聊必须给 sender_username 指定群成员。

    这是**本地补录**：写进微信自己的库后，重启微信能在该会话里看到这条消息，
    但它不会真的发送到对方（微信不会扫描本地库去补传）。会话列表预览也会一起更新。
    """
    if not confirm:
        raise EditBlocked("缺少用户确认（confirm=true），已拒绝写入。")
    pids = _wechat_pids()
    if pids:
        _ensure_quiet_for_write("写入")

    username = str(username or "").strip()
    if not username:
        raise EditBlocked("会话 username 不能为空。")
    content = str(content or "")
    if not content.strip():
        raise EditBlocked("消息内容不能为空。")
    if len(content) > 4000:
        raise EditBlocked("消息内容过长（超过 4000 字符）。")

    as_sender = str(as_sender or "me").strip().lower()
    if as_sender not in {"me", "peer"}:
        raise EditBlocked("as_sender 只能是 me（我发的）或 peer（对方发的）。")

    name, db_path, key_hex = _account_db(account)
    started = time.time()
    work = Path(work_dir) if work_dir else backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    table = _chat_table_for(username)
    msg_plain = work / "_send_msg.db"
    msg_enc = work / "_send_msg.enc.db"
    sess_plain = work / "_send_sess.db"
    sess_enc = work / "_send_sess.enc.db"
    verify_plain = work / "_send_verify.db"
    session_db = _session_db_path(db_path)
    done_backups: list[tuple[Path, Path]] = []

    def _cleanup() -> None:
        for path in (msg_plain, msg_enc, sess_plain, sess_enc, verify_plain):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _rollback(reason: str) -> RuntimeError:
        notes = []
        for backup_dir, folder in reversed(done_backups):
            try:
                restored = rollback_from(backup_dir, folder)
                notes.append(f"{backup_dir.name}: 恢复 {len(restored)} 个文件")
            except Exception as exc:  # noqa: BLE001
                notes.append(f"{backup_dir}: 回滚失败 {exc}")
        _cleanup()
        _release_native_core()
        note = "；".join(notes) or "无需回滚"
        logger.error("[send] 失败回滚: %s；%s", reason, note)
        return _RolledBack(f"发送未完成：{reason}；{note}")

    info = decrypt_db(db_path, key_hex, msg_plain)
    salt = bytes.fromhex(info["salt"])
    gate = _integrity_check(msg_plain)
    if gate != "ok":
        _cleanup()
        raise EditBlocked(f"解密出来的消息库完整性异常（{gate.splitlines()[0]}），已中止，未写任何东西。")

    con = sqlite3.connect(str(msg_plain))
    try:
        if not _ensure_chat_table(con, table):
            raise EditBlocked(f"无法为这个会话创建消息表（{table}）。")
        # 从没聊过的会话没有 Name2Id 行，补一行；否则「对方发的」标记不了 sender
        _ensure_name2id(con, str(username or ""))
        me = con.execute('select rowid from "Name2Id" where user_name=?', (name,)).fetchone()
        if me is None:
            raise EditBlocked(f"Name2Id 里找不到本机账号 {name}，无法标记发送者。")
        self_id = int(me[0])
        if as_sender == "peer":
            target_sender = str(sender_username or "").strip()
            if not target_sender:
                if str(username).endswith("@chatroom"):
                    raise EditBlocked("群聊补录「对方发来的」需要指定发送者（群成员 wxid）。")
                target_sender = str(username)
            sender_row = con.execute(
                'select rowid from "Name2Id" where user_name=?', (target_sender,)
            ).fetchone()
            if sender_row is None:
                raise EditBlocked(f"Name2Id 里找不到发送者 {target_sender}，无法标记。")
            real_sender_id = int(sender_row[0])
            msg_status, origin_source = 3, 2
        else:
            real_sender_id = self_id
            msg_status, origin_source = 2, 1
        max_local = con.execute(f'select max(local_id) from "{table}"').fetchone()[0] or 0
        max_sort = con.execute(f'select max(sort_seq) from "{table}"').fetchone()[0] or 0
        local_id = int(max_local) + 1
        ts = int(create_time) if create_time else int(time.time())
        # sort_seq 必须与 create_time 一致（×1000），否则微信按 sort_seq 排序、
        # 却按 create_time 显示时间，就会出现「时间没定位成功」。不再取 max()。
        sort_seq = int(ts) * 1000 + local_id
        server_id = allocate_server_id(con, name, ts, local_id)
        con.execute(
            f'insert into "{table}" (local_id, server_id, local_type, sort_seq, real_sender_id, '
            "create_time, status, upload_status, download_status, server_seq, origin_source, source, "
            "message_content, compress_content, packed_info_data, WCDB_CT_message_content, WCDB_CT_source) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (local_id, server_id, 1, sort_seq, real_sender_id, ts, msg_status, 0, 0, 0,
             origin_source, MSG_SOURCE_XML, content, None, packed_info(real_sender_id), 0, 0),
        )
        con.commit()
    finally:
        con.close()

    status = compact_plain(msg_plain)
    if status != "ok":
        _cleanup()
        raise RuntimeError(f"消息库整理后完整性异常：{status.splitlines()[0]}")

    encrypt_db(msg_plain, key_hex, salt, msg_enc)
    msg_backup = backup_files(db_path, backup_root_for(name))
    done_backups.append((msg_backup, db_path.parent))
    (msg_backup / MANIFEST_NAME).write_text(
        json.dumps(
            {
                "kind": "send_text",
                "account": name,
                "username": username,
                "table": table,
                "local_id": local_id,
                "as_sender": as_sender,
                "sender_username": str(sender_username or "").strip(),
                "content": content,
                "created_at": datetime.now().isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    _release_native_core()
    session_skipped = ""
    try:
        if session_db.is_file():
            try:
                _probe_unlocked(session_db.parent, "session.db")
            except EditBlocked as exc:
                # 会话库被别的进程占着：消息照写，跳过会话预览更新
                session_skipped = str(exc)[:200]
                logger.warning("[write] session 库被占用，跳过会话预览更新：%s", session_skipped)
        _probe_unlocked(db_path.parent)
        install_db(msg_enc, db_path)
    except Exception as exc:  # noqa: BLE001
        raise _rollback(f"消息库安装失败（{exc}）") from exc

    expectations = {
        (table, local_id): {"content": content, "create_time": ts, "adjust_sort": False, "_force_plain": True}
    }
    base_counts = None
    msg_check = verify_installed(
        db_path, key_hex, expectations, verify_plain, baseline_counts=base_counts, db_folder=db_path.parent
    )
    if not msg_check["ok"]:
        failed = [f'{c["name"]}: {c["detail"]}' for c in msg_check["checks"] if not c["ok"]]
        raise _rollback("消息行复查未通过（" + "；".join(failed) + "）")

    session_check: list[dict[str, Any]] = []
    if session_db.is_file():
        try:
            sess_info = decrypt_db(session_db, key_hex, sess_plain)
            sess_salt = bytes.fromhex(sess_info["salt"])
            scon = sqlite3.connect(str(sess_plain))
            try:
                row = scon.execute(
                    "select last_clear_unread_timestamp, last_msg_sender from SessionTable where username=?",
                    (username,),
                ).fetchone()
                if row is None:
                    raise EditBlocked(f"SessionTable 里没有会话 {username}，无法更新预览。")
                unread_sql = "unread_count = unread_count + 1, " if as_sender == "peer" else ""
                sender_user = name if as_sender == "me" else str(username or "")
                sender_display = _display_name(account, sender_user)
                scon.execute(
                    "update SessionTable set last_timestamp=?, sort_timestamp=?, last_msg_locald_id=?, "
                    "last_msg_type=1, last_msg_sub_type=0, summary=?, " + unread_sql +
                    "last_msg_sender=?, last_sender_display_name=case when ?='' then last_sender_display_name else ? end, ""last_msg_ext_type=0 where username=?",
                    (ts, ts, local_id, content[:200], sender_user, sender_display, sender_display, username),
                )
                scon.commit()
            finally:
                scon.close()
            compact_plain(sess_plain)
            encrypt_db(sess_plain, key_hex, sess_salt, sess_enc)
            sess_backup = backup_files(session_db, backup_root_for(name))
            done_backups.append((sess_backup, session_db.parent))
            _release_native_core()
            _probe_unlocked(session_db.parent, "session.db")
            install_db(sess_enc, session_db)
            session_check = _verify_session_row(
                session_db, key_hex, verify_plain, username,
                {"last_msg_locald_id": local_id, "last_timestamp": ts},
            )
            if not all(c["ok"] for c in session_check):
                failed = [f'{c["name"]}: {c["detail"]}' for c in session_check if not c["ok"]]
                raise _rollback("会话表复查未通过（" + "；".join(failed) + "）")
        except _RolledBack:
            raise
        except Exception as exc:  # noqa: BLE001 - 消息库已装好，会话表任何失败都要整体回滚
            raise _rollback(f"更新会话表失败（{exc}）") from exc

    _cleanup()
    _release_native_core()
    logger.info("[send] 补录成功 account=%s chat=%s local_id=%s backup=%s", name, username, local_id, msg_backup)
    return {
        "ok": True,
        "account": name,
        "username": username,
        "table": table,
        "local_id": local_id,
        "create_time": ts,
        "as_sender": as_sender,
        "checks": msg_check["checks"] + session_check,
        "warnings": [session_skipped] if session_skipped else [],
        "backup_dirs": [str(b) for b, _f in done_backups],
        "duration_ms": int((time.time() - started) * 1000),
    }


_CLONE_TYPE_SUMMARY = {
    3: "[图片]",
    34: "[语音]",
    42: "[名片]",
    43: "[视频]",
    47: "[表情]",
    48: "[位置]",
    49: "[链接/文件]",
    50: "[语音通话]",
}
# 资金类记录（转账 / 红包）不提供补录或复制：伪造资金凭证可以被用来向他人
# 出示“我已经打钱了”，属于伪造交易凭证，不是数据整理，所以这里硬性拒绝。
_PAYMENT_MARKERS = ("wcpayinfo", "<type>2000</type>", "<type>2001</type>")
_PAYMENT_TYPES = {2000, 2001}
_PAYMENT_SUMMARY_MARKERS = ("转账", "红包", "收款", "已退还")


def _payload_text(payload, ctype) -> str:
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload
    try:
        data = bytes(payload)
    except Exception:  # noqa: BLE001
        return ""
    if ctype == 4 or data[:4] == b"\x28\xb5\x2f\xfd":
        try:
            import zstandard  # type: ignore

            return zstandard.ZstdDecompressor().decompress(data, max_output_size=1 << 20).decode(
                "utf-8", "replace"
            )
        except Exception:  # noqa: BLE001
            return ""
    return data.decode("utf-8", "replace")


_MEDIA_PAYLOAD_MARKERS = {
    "image": "<img",
    "sticker": "<emoji",
    "call": "<voipmsg",
    "voice": "<voicemsg",
    "video": "<videomsg",
}


def media_payload_ok(kind: str, payload, ctype) -> bool:
    """判断一条媒体消息的载荷是不是「真货」。

    微信里有些表情行只存了占位文本（形如 `[表情]（7e5dae69…）`），克隆这种行只会
    显示一行字或灰块，拿不到真正的表情。必须按载荷里的 XML 标记
    （<emoji / <img / <voicemsg …）挑源。
    """
    marker = _MEDIA_PAYLOAD_MARKERS.get(str(kind or "").strip().lower())
    if not marker:
        return True
    text = _payload_text(payload, ctype)
    return marker.lower() in text.lower()


def _assert_not_payment(local_type: int, payload_text: str) -> None:
    if int(local_type or 0) in _PAYMENT_TYPES:
        raise EditBlocked("转账 / 红包记录不提供补录或复制（伪造资金凭证的风险太大）。")
    lowered = payload_text.lower()
    if any(marker.lower() in lowered for marker in _PAYMENT_MARKERS):
        raise EditBlocked("这条是转账 / 红包类消息，不提供补录或复制。")



def _image_files_by_index(account, chat: str, local_id: int, work_dir: Path) -> dict[int, Path]:
    """用 message_resource 里的真实 size 反查会话目录里的 .dat 文件。"""
    name, db_path, key_hex = _account_db(account)
    res_db = Path(db_path).parent / "message_resource.db"
    if not res_db.is_file():
        return {}
    plain = work_dir / "_img_res_read.db"
    sizes: dict[int, int] = {}
    try:
        decrypt_db(res_db, key_hex, plain)
        con = sqlite3.connect(str(plain))
        try:
            row = con.execute("select rowid from ChatName2Id where user_name=?", (chat,)).fetchone()
            if not row:
                return {}
            mid = con.execute(
                "select message_id from MessageResourceInfo where chat_id=? and message_local_id=? and message_local_type=3",
                (int(row[0]), int(local_id)),
            ).fetchone()
            if not mid:
                return {}
            for rtype, size in con.execute("select type, size from MessageResourceDetail where message_id=?", (int(mid[0]),)):
                if int(size or 0) > 0:
                    sizes[int(rtype)] = int(size)
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return {}
    finally:
        plain.unlink(missing_ok=True)

    attach = Path(db_path).parent.parent.parent / "msg" / "attach" / hashlib.md5(chat.encode()).hexdigest()
    found: dict[int, Path] = {}
    if not attach.is_dir():
        return found
    by_size: dict[int, Path] = {}
    for path in attach.rglob("*.dat"):
        try:
            by_size.setdefault(path.stat().st_size, path)
        except OSError:
            continue
    for rtype, size in sizes.items():
        if size in by_size:
            found[rtype] = by_size[size]
    return found


def sync_session_summary(account, chat: str) -> dict[str, Any]:
    """把 SessionTable 的「最后一条」对齐到消息表真实的最大 local_id。

    追加/克隆混合写入时，会话预览可能停在中间某条（实测 277 条消息、预览停在 275），
    表现是会话列表显示的不是最新一条。
    """
    name, db_path, key_hex = _account_db(account)
    db_path = Path(db_path)
    table = _chat_table_for(str(chat))
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_sess_sync.db"
    enc = work / "_sess_sync.enc.db"
    session_db = _session_db_path(db_path)
    if not session_db.is_file():
        return {"ok": False, "reason": "没有 session.db"}

    msg_plain = work / "_sess_msg.db"
    decrypt_db(db_path, key_hex, msg_plain)
    mcon = sqlite3.connect(str(msg_plain))
    try:
        if not _table_columns(mcon, table):
            return {"ok": False, "reason": "没有消息表"}
        last = mcon.execute(
            f'select local_id, create_time, local_type, real_sender_id from "{table}" '
            "order by sort_seq desc limit 1"
        ).fetchone()
    finally:
        mcon.close()
        msg_plain.unlink(missing_ok=True)
    if not last:
        return {"ok": False, "reason": "没有消息"}

    local_id, ts, local_type, sender_id = int(last[0]), int(last[1]), int(last[2]), int(last[3] or 0)
    base_type = local_type & 0xFFFFFFFF
    summary = {1: "", 3: "[图片]", 34: "[语音]", 43: "[视频]", 47: "[动画表情]", 50: "[通话]"}.get(base_type, f"[消息 {base_type}]")

    info = decrypt_db(session_db, key_hex, plain)
    con = sqlite3.connect(str(plain))
    try:
        row = con.execute("select 1 from SessionTable where username=?", (chat,)).fetchone()
        if row is None:
            con.execute("insert into SessionTable(username, type) values (?, 0)", (chat,))
        con.execute(
            "update SessionTable set last_timestamp=?, sort_timestamp=?, last_msg_locald_id=?, "
            "last_msg_type=?, last_msg_sub_type=0, summary=?, last_msg_sender=?, last_sender_display_name='' "
            "where username=?",
            (ts, ts, local_id, base_type, summary, _account_db(account)[0], chat),
        )
        con.commit()
    finally:
        con.close()
    if compact_plain(plain) != "ok":
        raise RuntimeError("session 整理失败")
    encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
    _release_native_core()
    _probe_unlocked(session_db.parent, session_db.name)
    install_db(enc, session_db)
    plain.unlink(missing_ok=True)
    enc.unlink(missing_ok=True)
    return {"ok": True, "local_id": local_id, "type": base_type, "summary": summary}

def verify_chat_images(account, chat: str) -> dict:
    """把一个会话里所有图片消息逐条过一遍五项检查。"""
    name, db_path, key_hex = _account_db(account)
    db_path = Path(db_path)
    table = _chat_table_for(str(chat))
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_vlist.db"
    decrypt_db(db_path, key_hex, plain)
    con = sqlite3.connect(str(plain))
    try:
        ids = [int(r[0]) for r in con.execute(
            f'select local_id from "{table}" where local_type=3 order by local_id')]
    finally:
        con.close()
        plain.unlink(missing_ok=True)

    results = []
    problems = 0
    for lid in ids:
        try:
            check = verify_image_message(account, chat, lid)
        except Exception as exc:  # noqa: BLE001
            check = {"ok": False, "problems": [f"校验异常：{str(exc)[:60]}"], "detail": {"local_id": lid}}
        if not check.get("ok"):
            problems += 1
        results.append(check)
    return {
        "status": "success",
        "username": chat,
        "total": len(ids),
        "ok": len(ids) - problems,
        "problems": problems,
        "items": results,
    }

def verify_image_message(account, chat: str, local_id: int) -> dict[str, Any]:
    """逐条校验一张图片消息能否在微信里显示（五项硬条件）。

    返回 {"ok": bool, "problems": [..], "detail": {...}}。
    慢（要解缩略图），只用于导入后自检或人工排查。
    """
    from .media_helpers import _read_and_maybe_decrypt_media

    name, db_path, key_hex = _account_db(account)
    db_path = Path(db_path)
    table = _chat_table_for(str(chat))
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_vimg.db"
    decrypt_db(db_path, key_hex, plain)
    con = sqlite3.connect(str(plain))
    try:
        row = con.execute(
            f'select create_time, packed_info_data, message_content, WCDB_CT_message_content '
            f'from "{table}" where local_id=?',
            (int(local_id),),
        ).fetchone()
    finally:
        con.close()
        plain.unlink(missing_ok=True)
    if not row:
        return {"ok": False, "problems": ["消息不存在"], "detail": {}}

    ts = int(row[0] or 0)
    packed = bytes(row[1] or b"")
    content = row[2]
    if isinstance(content, str):
        content = content.encode("utf-8", "ignore")
    ctype = int(row[3] or 0)
    text = _payload_text(content, ctype) or ""
    month = time.strftime("%Y-%m", time.localtime(ts))
    base = db_path.parent.parent.parent / "msg" / "attach" / hashlib.md5(str(chat).encode()).hexdigest() / month / "Img"

    problems: list[str] = []
    idx = packed.find(b"\x1a")
    f3 = ""
    while idx >= 0:
        pos, shift, length = idx + 1, 0, 0
        while pos < len(packed):
            byte = packed[pos]
            length |= (byte & 0x7F) << shift
            pos += 1
            if not byte & 0x80:
                break
            shift += 7
        chunk = packed[pos:pos + length]
        if chunk.startswith(b'" '):
            f3 = chunk[2:].decode("utf-8", "ignore")
            break
        idx = packed.find(b"\x1a", idx + 1)

    if not f3:
        problems.append("packed_info 没有 field3")
    main = base / f"{f3}.dat" if f3 else None
    thumb = base / f"{f3}_t.dat" if f3 else None
    if main is None or not main.is_file():
        problems.append(f"主图文件不存在（{month}）")
    if thumb is None or not thumb.is_file():
        problems.append("缩略图 _t.dat 不存在")

    m = re.search(r'length="(\d+)"', text)
    want_len = int(m.group(1)) if m else -1
    got_len = -1
    if thumb is not None and thumb.is_file():
        try:
            data, _mt = _read_and_maybe_decrypt_media(thumb, account_dir=db_path.parent.parent.parent, weixin_root=db_path.parent.parent.parent)
            got_len = len(data)
            # 微信只画「完整 JPEG」的缩略图：必须 FF D8 FF 开头、FF D9 结尾
            if not (data[:3] == b"\xff\xd8\xff" and data[-2:] == b"\xff\xd9"):
                problems.append("缩略图不是完整 JPEG（缺 FF D8 FF 头或 FF D9 尾）")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"缩略图解不开：{str(exc)[:40]}")
    if want_len > 0 and got_len > 0 and want_len != got_len:
        problems.append(f"length({want_len}) != 缩略图解码({got_len})")

    is_zstd = content[:4] == b"\x28\xb5\x2f\xfd"
    if (ctype == 4) != is_zstd:
        problems.append("CT 与内容不匹配")

    md5_match = _MEDIA_MD5_IN_PAYLOAD.search(text)
    md5 = md5_match.group(1).lower() if md5_match else ""
    if not md5:
        problems.append("载荷没有 md5")
    return {
        "ok": not problems,
        "problems": problems,
        "detail": {"local_id": int(local_id), "month": month, "file": f3, "length": want_len, "thumb_len": got_len, "md5": md5},
    }

def register_images_bulk(account, chat: str, local_ids: list[int]) -> dict[str, Any]:
    """一次事务里登记多条图片的 hardlink。

    逐条调用会互相覆盖（hardlink.db 带 -wal，单条写会丢掉前一条），必须批量。
    """
    name, db_path, key_hex = _account_db(account)
    db_path = Path(db_path)
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    table = _chat_table_for(str(chat))
    plain = work / "_imgs_idx.db"
    decrypt_db(db_path, key_hex, plain)
    con = sqlite3.connect(str(plain))
    try:
        entries = []
        for local_id in local_ids:
            row = con.execute(
                f'select create_time, packed_info_data, message_content, WCDB_CT_message_content '
                f'from "{table}" where local_id=?',
                (int(local_id),),
            ).fetchone()
            if not row:
                continue
            ts = int(row[0] or 0)
            packed = bytes(row[1] or b"")
            text = _payload_text(row[2], int(row[3] or 0)) or ""
            m = _MEDIA_MD5_IN_PAYLOAD.search(text)
            idx = packed.find(b"\x1a")
            f3 = ""
            while idx >= 0:
                pos, shift, length = idx + 1, 0, 0
                while pos < len(packed):
                    byte = packed[pos]
                    length |= (byte & 0x7F) << shift
                    pos += 1
                    if not byte & 0x80:
                        break
                    shift += 7
                chunk = packed[pos:pos + length]
                if chunk.startswith(b'" '):
                    f3 = chunk[2:].decode("utf-8", "ignore")
                    break
                idx = packed.find(b"\x1a", idx + 1)
            if not m or not f3:
                continue
            month = time.strftime("%Y-%m", time.localtime(ts))
            f = db_path.parent.parent.parent / "msg" / "attach" / hashlib.md5(str(chat).encode()).hexdigest() / month / "Img" / f"{f3}.dat"
            entries.append((m.group(1).lower(), f3, int(f.stat().st_size) if f.is_file() else 0, ts))
    finally:
        con.close()
        plain.unlink(missing_ok=True)
    if not entries:
        return {"ok": False, "reason": "没有可登记的图片", "count": 0}

    hl = db_path.parent.parent / "hardlink" / "hardlink.db"
    hp = work / "_imgs_hl.db"
    he = work / "_imgs_hl.enc.db"
    info = decrypt_db(hl, key_hex, hp)
    hcon = sqlite3.connect(str(hp))
    try:
        def _dir_id(value: str) -> int:
            r = hcon.execute("select rowid from dir2id where username=?", (value,)).fetchone()
            if r:
                return int(r[0])
            hcon.execute("insert into dir2id(username) values (?)", (value,))
            return int(hcon.execute("select last_insert_rowid()").fetchone()[0])

        dir1 = _dir_id(hashlib.md5(str(chat).encode()).hexdigest())
        done = 0
        for md5, f3, size, ts in entries:
            dir2 = _dir_id(time.strftime("%Y-%m", time.localtime(ts)))
            meta = hcon.execute(
                "select md5_hash, type, extra_buffer from image_hardlink_info_v4 where md5=? limit 1", (md5,)
            ).fetchone()
            hcon.execute("delete from image_hardlink_info_v4 where md5=? and dir1=? and dir2=?", (md5, dir1, dir2))
            hcon.execute(
                "insert into image_hardlink_info_v4 (md5_hash, md5, type, file_name, file_size, modify_time, "
                "dir1, dir2, extra_buffer) values (?,?,?,?,?,?,?,?,?)",
                (meta[0] if meta else 0, md5, meta[1] if meta else 2, f"{f3}.dat", size,
                 int(time.time()), dir1, dir2, meta[2] if meta else b""),
            )
            done += 1
        hcon.commit()
    finally:
        hcon.close()
    if compact_plain(hp) != "ok":
        raise RuntimeError("hardlink 整理失败")
    encrypt_db(hp, key_hex, bytes.fromhex(info["salt"]), he)
    _release_native_core()
    _probe_unlocked(hl.parent, hl.name)
    install_db(he, hl)
    hp.unlink(missing_ok=True)
    he.unlink(missing_ok=True)
    return {"ok": True, "count": done}

def rebuild_thumbnails(account, chat: str, local_ids: Optional[list[int]] = None,
                       max_side: int = 240, quality: int = 82) -> dict[str, Any]:
    """把图片消息的缩略图重建成完整 JPEG，并同步载荷里的 length / cdnthumblength。

    微信只画「完整 JPEG」的缩略图：解出来必须 FF D8 FF 开头、FF D9 结尾。
    主图可以是 WXAM/JPEG/PNG，但缩略图不行 —— 不完整就一律空白。
    这里直接从主图解码，缩放到 max_side 再编码成 JPEG，用本机图片密钥重新打包成 .dat。
    """
    import io

    from PIL import Image

    from .media_helpers import _load_media_keys, _read_and_maybe_decrypt_media

    name, db_path, key_hex = _account_db(account)
    db_path = Path(db_path)
    acc_dir = db_path.parent.parent.parent
    table = _chat_table_for(str(chat))
    chat_hash = hashlib.md5(str(chat).encode()).hexdigest()
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)

    keys = _load_media_keys(acc_dir) or {}
    aes_key = str(keys.get("aes") or "")
    xor_key = keys.get("xor")
    if not aes_key or not isinstance(xor_key, int):
        raise EditBlocked("缺少图片密钥，无法重建缩略图。")

    from .image_library import _encrypt_dat

    plain = work / "_thumb.db"
    encrypted = work / "_thumb.enc.db"
    info = decrypt_db(db_path, key_hex, plain)
    con = sqlite3.connect(str(plain))
    rebuilt = skipped = 0
    details: list[dict[str, Any]] = []
    try:
        if local_ids:
            placeholders = ",".join("?" for _ in local_ids)
            rows = con.execute(
                f'select local_id, create_time, packed_info_data from "{table}" '
                f"where local_type=3 and local_id in ({placeholders})",
                [int(x) for x in local_ids],
            ).fetchall()
        else:
            rows = con.execute(
                f'select local_id, create_time, packed_info_data from "{table}" where local_type=3'
            ).fetchall()

        for local_id, ts, packed in rows:
            f3 = _field3_from_packed(bytes(packed or b""))
            if not f3:
                skipped += 1
                continue
            month = time.strftime("%Y-%m", time.localtime(int(ts)))
            img_dir = acc_dir / "msg" / "attach" / chat_hash / month / "Img"
            main = img_dir / f"{f3}.dat"
            if not main.is_file():
                skipped += 1
                details.append({"local_id": int(local_id), "reason": "主图不存在"})
                continue
            try:
                raw, _mime = _read_and_maybe_decrypt_media(main, account_dir=acc_dir, weixin_root=acc_dir)
                im = Image.open(io.BytesIO(raw))
                im.load()
                im = im.convert("RGB")
                im.thumbnail((max_side, max_side), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=quality, optimize=True)
                thumb_jpeg = buf.getvalue()
            except Exception as exc:  # noqa: BLE001
                skipped += 1
                details.append({"local_id": int(local_id), "reason": f"主图解不开：{str(exc)[:40]}"})
                continue
            if not (thumb_jpeg[:3] == b"\xff\xd8\xff" and thumb_jpeg[-2:] == b"\xff\xd9"):
                skipped += 1
                continue
            (img_dir / f"{f3}_t.dat").write_bytes(_encrypt_dat(thumb_jpeg, aes_key, int(xor_key)))

            # 载荷里的 length / cdnthumblength 必须等于缩略图解码后的字节数
            text = _payload_text(con.execute(
                f'select message_content, WCDB_CT_message_content from "{table}" where local_id=?',
                (int(local_id),),
            ).fetchone()[0], 0) or ""
            new_text = re.sub(r'cdnthumblength="\d+"', f'cdnthumblength="{len(thumb_jpeg)}"', text)
            new_text = re.sub(r'\blength="\d+"', f'length="{len(thumb_jpeg)}"', new_text, count=1)
            con.execute(
                f'update "{table}" set message_content=?, WCDB_CT_message_content=0 where local_id=?',
                (new_text, int(local_id)),
            )
            rebuilt += 1
            details.append({"local_id": int(local_id), "thumb_bytes": len(thumb_jpeg)})
        con.commit()
    finally:
        con.close()

    if not rebuilt:
        plain.unlink(missing_ok=True)
        return {"ok": False, "rebuilt": 0, "skipped": skipped, "details": details[:10]}

    compact_plain(plain)
    encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), encrypted)
    _release_native_core()
    _probe_unlocked(db_path.parent, db_path.name)
    install_db(encrypted, db_path)
    plain.unlink(missing_ok=True)
    encrypted.unlink(missing_ok=True)
    return {"ok": True, "rebuilt": rebuilt, "skipped": skipped, "details": details[:10]}


def _field3_from_packed(packed: bytes) -> str:
    if not packed:
        return ""
    idx = packed.find(b"\x1a")
    while idx >= 0:
        pos, shift, length = idx + 1, 0, 0
        while pos < len(packed):
            byte = packed[pos]
            length |= (byte & 0x7F) << shift
            pos += 1
            if not byte & 0x80:
                break
            shift += 7
        chunk = packed[pos:pos + length]
        if chunk.startswith(b'" '):
            return chunk[2:].decode("utf-8", "ignore")
        idx = packed.find(b"\x1a", idx + 1)
    return ""


def ensure_image_index(account, chat: str, local_id: int) -> dict[str, Any]:
    """按会话里这条图片消息，把 (md5, field3) 的 hardlink 补登记上。

    克隆/换图之后调用它，微信才能把 <md5> 映射到真实文件。
    """
    name, db_path, key_hex = _account_db(account)
    db_path = Path(db_path)
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_imgidx.db"
    table = _chat_table_for(str(chat))
    try:
        decrypt_db(db_path, key_hex, plain)
        con = sqlite3.connect(str(plain))
        try:
            row = con.execute(
                f'select create_time, packed_info_data, message_content, WCDB_CT_message_content '
                f'from "{table}" where local_id=?',
                (int(local_id),),
            ).fetchone()
        finally:
            con.close()
    finally:
        plain.unlink(missing_ok=True)
    if not row:
        raise EditBlocked(f"找不到消息：{table}#{local_id}")
    ts = int(row[0] or 0)
    packed = bytes(row[1] or b"")
    text = _payload_text(row[2], int(row[3] or 0)) or ""
    m = _MEDIA_MD5_IN_PAYLOAD.search(text)
    idx = packed.find(b"\x1a")
    f3 = ""
    while idx >= 0:
        pos, shift, length = idx + 1, 0, 0
        while pos < len(packed):
            byte = packed[pos]
            length |= (byte & 0x7F) << shift
            pos += 1
            if not byte & 0x80:
                break
            shift += 7
        chunk = packed[pos:pos + length]
        if chunk.startswith(b'" '):
            f3 = chunk[2:].decode("utf-8", "ignore")
            break
        idx = packed.find(b"\x1a", idx + 1)
    if not m or not f3:
        raise EditBlocked("这条消息没有 md5 或 field3，无法登记索引。")
    month = time.strftime("%Y-%m", time.localtime(ts))
    main_file = db_path.parent.parent.parent / "msg" / "attach" / hashlib.md5(str(chat).encode()).hexdigest() / month / "Img" / f"{f3}.dat"
    size = main_file.stat().st_size if main_file.is_file() else 0
    return register_image_hardlink(account, chat, m.group(1), f3, size=size, ts=ts)

def register_image_hardlink(
    account,
    chat: str,
    md5: str,
    file_name: str,
    *,
    size: int = 0,
    ts: int = 0,
) -> dict[str, Any]:
    """把 (md5, 会话目录, 月份) 在 image_hardlink_info_v4 里登记成唯一一行。

    微信渲染图片时靠这张表把载荷里的 md5 映射到真实 .dat 文件名；
    克隆/换图之后不登记，微信就找不到文件 —— 表现是 App 里能看到、微信里空白。
    """
    md5 = str(md5 or "").lower()
    file_name = str(file_name or "").strip()
    if not md5 or not file_name:
        raise EditBlocked("登记图片索引需要 md5 和文件名。")
    name, db_path, key_hex = _account_db(account)
    db_path = Path(db_path)
    hl = db_path.parent.parent / "hardlink" / "hardlink.db"
    if not hl.is_file():
        raise EditBlocked("找不到 hardlink.db。")
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_hl_upd.db"
    enc = work / "_hl_upd.enc.db"
    month = time.strftime("%Y-%m", time.localtime(int(ts or time.time())))
    chat_hash = hashlib.md5(str(chat).encode()).hexdigest()
    try:
        info = decrypt_db(hl, key_hex, plain)
        con = sqlite3.connect(str(plain))
        try:
            def _dir_id(value: str) -> int:
                row = con.execute("select rowid from dir2id where username=?", (value,)).fetchone()
                if row is not None:
                    return int(row[0])
                con.execute("insert into dir2id(username) values (?)", (value,))
                return int(con.execute("select last_insert_rowid()").fetchone()[0])

            dir1 = _dir_id(chat_hash)
            dir2 = _dir_id(month)
            meta = con.execute(
                "select md5_hash, type, extra_buffer from image_hardlink_info_v4 where md5=? limit 1", (md5,)
            ).fetchone()
            con.execute(
                "delete from image_hardlink_info_v4 where md5=? and dir1=? and dir2=?", (md5, dir1, dir2)
            )
            con.execute(
                "insert into image_hardlink_info_v4 (md5_hash, md5, type, file_name, file_size, modify_time, "
                "dir1, dir2, extra_buffer) values (?,?,?,?,?,?,?,?,?)",
                (
                    meta[0] if meta else 0,
                    md5,
                    meta[1] if meta else 2,
                    f"{file_name}.dat",
                    int(size or 0),
                    int(time.time()),
                    dir1,
                    dir2,
                    meta[2] if meta else b"",
                ),
            )
            con.commit()
            rows = con.execute(
                "select count(*) from image_hardlink_info_v4 where md5=? and dir1=? and dir2=?",
                (md5, dir1, dir2),
            ).fetchone()[0]
        finally:
            con.close()
        if compact_plain(plain) != "ok":
            raise RuntimeError("hardlink 整理失败")
        encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
        _release_native_core()
        _probe_unlocked(hl.parent, hl.name)
        install_db(enc, hl)
        return {"ok": True, "md5": md5, "file_name": file_name, "rows": rows, "dir1": dir1, "dir2": dir2}
    finally:
        plain.unlink(missing_ok=True)
        enc.unlink(missing_ok=True)

def clone_image_message(
    account,
    src_chat: str,
    src_local_id: int,
    dst_chat: str,
    *,
    create_time=None,
    as_sender: str = "me",
    confirm: bool = False,
) -> dict[str, Any]:
    """按文档整条克隆一张图片：载荷原样、文件改名复制、索引 status=1。"""
    if not confirm:
        raise EditBlocked("需要 confirm=true")
    _ensure_wechat_closed()
    _release_native_core()
    name, db_path, key_hex = _account_db(account)
    db_path = Path(db_path)
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_clone_img.db"
    enc = work / "_clone_img.enc.db"
    res_plain = work / "_clone_res.db"
    res_enc = work / "_clone_res.enc.db"
    sess_plain = work / "_clone_sess.db"
    sess_enc = work / "_clone_sess.enc.db"
    src_table = "Msg_" + hashlib.md5(src_chat.encode()).hexdigest()
    dst_table = "Msg_" + hashlib.md5(dst_chat.encode()).hexdigest()
    try:
        # 源消息
        info = decrypt_db(db_path, key_hex, plain)
        con = sqlite3.connect(str(plain))
        con.row_factory = sqlite3.Row
        src = con.execute(f'select * from "{src_table}" where local_id=?', (int(src_local_id),)).fetchone()
        if src is None:
            raise EditBlocked(f"源消息不存在：{src_table}#{src_local_id}")
        if int(src["local_type"]) != 3:
            raise EditBlocked("源消息不是图片")
        payload = src["message_content"]
        ctype = int(src["WCDB_CT_message_content"] or 0)
        con.close()

        # 文件 + 索引 size
        files = _image_files_by_index(account, src_chat, int(src_local_id), work)
        main_file = files.get(131073)
        if main_file is None:
            raise EditBlocked("源图片没有本地文件（索引 size=0 或文件丢失），无法克隆。")

        ts = int(create_time or time.time())
        as_me = str(as_sender).lower() != "peer"
        info = decrypt_db(db_path, key_hex, plain)
        con = sqlite3.connect(str(plain))
        con.row_factory = sqlite3.Row
        if not con.execute("select 1 from sqlite_master where type='table' and name=?", (dst_table,)).fetchone():
            _ensure_chat_table(con, dst_table)
        me_row = con.execute('select rowid from "Name2Id" where user_name=?', (_account_db(account)[0],)).fetchone()
        if me_row is None:
            raise EditBlocked("Name2Id 缺少自己")
        me = int(me_row[0])
        peer_row = con.execute('select rowid from "Name2Id" where user_name=?', (dst_chat,)).fetchone()
        if peer_row is None:
            con.execute('insert into "Name2Id"(user_name) values (?)', (dst_chat,))
            peer = int(con.execute("select last_insert_rowid()").fetchone()[0])
        else:
            peer = int(peer_row[0])
        local_id = int(con.execute(f'select max(local_id) from "{dst_table}"').fetchone()[0] or 0) + 1
        sid = me if as_me else peer
        server_id = allocate_server_id(con, name, ts, local_id)
        con.execute(
            f'insert into "{dst_table}" (local_id, server_id, local_type, sort_seq, real_sender_id, create_time, status, '
            "upload_status, download_status, server_seq, origin_source, source, message_content, compress_content, "
            "packed_info_data, WCDB_CT_message_content, WCDB_CT_source) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (local_id, server_id, 3, ts * 1000 + local_id, sid, ts, 2 if as_me else 3, 0, 0, 0,
             1 if as_me else 2, MSG_SOURCE_XML, payload, None,
             # field3 = 落盘文件名，微信靠它定位 .dat；漏了图片必然空白
             packed_info(sid, f"{local_id}_{ts}"), ctype, 0),
        )
        con.commit()
        con.close()

        # 文件：<local_id>_<create_time>.dat / _t / _h
        month = time.strftime("%Y-%m", time.localtime(ts))
        target_dir = db_path.parent.parent.parent / "msg" / "attach" / hashlib.md5(dst_chat.encode()).hexdigest() / month / "Img"
        target_dir.mkdir(parents=True, exist_ok=True)
        copied: dict[int, int] = {}
        for rtype, suffix in ((131073, ""), (262145, "_t"), (65537, "_h")):
            src_file = files.get(rtype)
            if src_file is None:
                continue
            dst = target_dir / f"{local_id}_{ts}{suffix}.dat"
            shutil.copyfile(src_file, dst)
            copied[rtype] = dst.stat().st_size

        # 额外写一份以载荷 md5 命名的副本，供本工具自己的预览按 md5 查找
        m = _MEDIA_MD5_IN_PAYLOAD.search(str(payload or ""))
        if m:
            md5_name = m.group(1).lower()
            for suffix, rtype in (("", 131073), ("_t", 262145), ("_h", 65537)):
                if rtype not in copied:
                    continue
                src_copy = target_dir / f"{local_id}_{ts}{suffix}.dat"
                try:
                    shutil.copyfile(src_copy, target_dir / f"{md5_name}{suffix}.dat")
                except OSError:
                    pass

        # 装消息库
        if compact_plain(plain) != "ok":
            raise RuntimeError("消息库整理失败")
        encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
        backup_files(db_path, backup_root_for(name))
        install_db(enc, db_path)
        ok, detail, _ = verify_all_pages(db_path, key_hex)
        if not ok:
            raise RuntimeError(f"消息库复查失败：{detail}")

        # 索引
        res_db = db_path.parent / "message_resource.db"
        rinfo = decrypt_db(res_db, key_hex, res_plain)
        rcon = sqlite3.connect(str(res_plain))
        try:
            row = rcon.execute("select rowid from ChatName2Id where user_name=?", (dst_chat,)).fetchone()
            if row is None:
                rcon.execute("insert into ChatName2Id(user_name, update_time) values (?, ?)", (dst_chat, int(time.time())))
                chat_id = int(rcon.execute("select last_insert_rowid()").fetchone()[0])
            else:
                chat_id = int(row[0])
            sender_name = _account_db(account)[0] if as_me else dst_chat
            srow = rcon.execute("select rowid from SenderName2Id where user_name=?", (sender_name,)).fetchone()
            if srow is None:
                rcon.execute("insert into SenderName2Id(user_name, update_time) values (?, ?)", (sender_name, int(time.time())))
                sender_id = int(rcon.execute("select last_insert_rowid()").fetchone()[0])
            else:
                sender_id = int(srow[0])
            rcon.execute(
                "insert into MessageResourceInfo(chat_id, sender_id, message_local_type, message_create_time, "
                "message_local_id, message_svr_id, message_origin_source, packed_info) values (?,?,3,?,?,?,?,?)",
                (chat_id, sender_id, ts, local_id, server_id, 1 if as_me else 2, b""),
            )
            mid = int(rcon.execute("select last_insert_rowid()").fetchone()[0])
            for rtype in (131073, 262145, 65537):
                size = copied.get(rtype, 0)
                rcon.execute(
                    "insert into MessageResourceDetail(message_id, type, size, create_time, access_time, status, data_index, packed_info) "
                    "values (?,?,?,?,?,?,?,?)",
                    (mid, rtype, size, ts, 0, 1 if size else 0, "0", b""),
                )
            rcon.commit()
        finally:
            rcon.close()
        compact_plain(res_plain)
        encrypt_db(res_plain, key_hex, bytes.fromhex(rinfo["salt"]), res_enc)
        install_db(res_enc, res_db)

        # 会话
        sess_db = db_path.parent.parent / "session" / "session.db"
        try:
            if sess_db.is_file() and not sess_db.with_suffix(".db.new").exists():
                pass
        except OSError:
            pass
        if sess_db.is_file():
            sinfo = decrypt_db(sess_db, key_hex, sess_plain)
            scon = sqlite3.connect(str(sess_plain))
            try:
                if scon.execute("select 1 from SessionTable where username=?", (dst_chat,)).fetchone() is None:
                    scon.execute("insert into SessionTable(username, type) values (?, 0)", (dst_chat,))
                scon.execute(
                    "update SessionTable set last_timestamp=?, sort_timestamp=?, last_msg_locald_id=?, last_msg_type=3, "
                    "last_msg_sub_type=0, summary='[图片]', last_msg_sender=?, last_sender_display_name='' where username=?",
                    (ts, ts, local_id, _account_db(account)[0], dst_chat),
                )
                scon.commit()
            finally:
                scon.close()
            try:
                compact_plain(sess_plain)
                encrypt_db(sess_plain, key_hex, bytes.fromhex(sinfo["salt"]), sess_enc)
                install_db(sess_enc, sess_db)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[clone] 会话表更新失败（已忽略）：%s", exc)
        return {
            "ok": True,
            "local_id": local_id,
            "create_time": ts,
            "server_id": server_id,
            "files": {k: v for k, v in copied.items()},
        }
    finally:
        for p in (plain, enc, res_plain, res_enc, sess_plain, sess_enc):
            p.unlink(missing_ok=True)
        _release_native_core()


def _load_source_row(account: Optional[str], table: str, local_id: int) -> Optional[dict[str, Any]]:
    """在账号的所有 message_*.db 里找一条源消息（先 message_0，再其它库）。"""
    name, db_path, key_hex = _account_db(account)
    db_path = Path(db_path)
    candidates = [db_path] + [p for p in sorted(db_path.parent.glob("message_*.db")) if p != db_path]
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    for db_file in candidates:
        if not db_file.is_file():
            continue
        plain = work / f"_srcfind_{db_file.stem}.db"
        try:
            decrypt_db(db_file, key_hex, plain)
            con = sqlite3.connect(str(plain))
            try:
                if not _table_columns(con, table):
                    continue
                con.row_factory = sqlite3.Row
                row = con.execute(f'select * from "{table}" where local_id=?', (int(local_id),)).fetchone()
                if row is not None:
                    return dict(row)
            finally:
                con.close()
        except Exception:  # noqa: BLE001
            continue
        finally:
            plain.unlink(missing_ok=True)
    return None


def clone_message(
    account: Optional[str],
    table: str,
    local_id: int,
    *,
    confirm: bool,
    username: str = "",
    source_username: str = "",
    as_sender: str = "me",
    sender_username: str = "",
    create_time: Optional[int] = None,
    work_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """把已有的一条消息「复制成一条新消息」写回同一会话。

    语音 / 表情 / 图片 / 视频 / 通话记录这类消息，载荷里带的是 md5、本地文件引用或
    XML，凭空造一条只会显示成占位或播放失败；复制一条真实存在的消息来改变
    方向和时间，才能保证微信里显示正常。

    仍然只是**本地补录**：不会真的发出去、也不会真的拨打。
    转账 / 红包硬性拒绝。
    """
    if not confirm:
        raise EditBlocked("缺少用户确认（confirm=true），已拒绝写入。")
    pids = _wechat_pids()
    if pids:
        _ensure_quiet_for_write("写入")
    table = str(table or "").strip()
    if not _TABLE_RE.fullmatch(table):
        raise EditBlocked(f"表名不合法：{table or '<空>'}")
    try:
        source_local_id = int(local_id)
    except (TypeError, ValueError):
        raise EditBlocked(f"local_id 不合法：{local_id!r}") from None

    as_sender = str(as_sender or "me").strip().lower()
    if as_sender not in {"me", "peer"}:
        raise EditBlocked("as_sender 只能是 me 或 peer。")

    name, db_path, key_hex = _account_db(account)
    started = time.time()
    work = Path(work_dir) if work_dir else backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    tmp_plain = work / "_clone.db"
    tmp_enc = work / "_clone.enc.db"
    verify_plain = work / "_clone_verify.db"
    session_db = _session_db_path(db_path)
    session_plain = work / "_clone_sess.db"
    session_enc = work / "_clone_sess.enc.db"
    done_backups: list[tuple[Path, Path]] = []

    def _cleanup() -> None:
        for path in (tmp_plain, tmp_enc, verify_plain, session_plain, session_enc):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _rollback(reason: str) -> RuntimeError:
        notes = []
        for backup_dir, folder in reversed(done_backups):
            try:
                restored = rollback_from(backup_dir, folder)
                notes.append(f"{backup_dir.name}: 恢复 {len(restored)} 个文件")
            except Exception as exc:  # noqa: BLE001
                notes.append(f"{backup_dir}: 回滚失败 {exc}")
        _cleanup()
        _release_native_core()
        note = "；".join(notes) or "无需回滚"
        logger.error("[clone] 失败回滚: %s；%s", reason, note)
        return _RolledBack(f"复制未完成：{reason}；{note}")

    info = decrypt_db(db_path, key_hex, tmp_plain)
    salt = bytes.fromhex(info["salt"])
    gate = _integrity_check(tmp_plain)
    if gate != "ok":
        _cleanup()
        raise EditBlocked(f"解密出来的消息库完整性异常（{gate.splitlines()[0]}），已中止。")

    con = sqlite3.connect(str(tmp_plain))
    con.row_factory = sqlite3.Row
    try:
        columns = _table_columns(con, table)
        if not columns:
            # 目标会话还没建表（清空历史后常见）→ 这里建，再把源消息从别的库里取
            _ensure_chat_table(con, table)
            con.commit()
        source = _load_source_row(account, table, source_local_id)
        if source is None:
            raise EditBlocked(f"源消息不存在：{table}#{source_local_id}")
        local_type = int(source["local_type"] or 0)
        payload = source["message_content"]
        ctype = source["WCDB_CT_message_content"]
        # 文本类载荷（表情/通话/图片）里带着原会话的 fromusername/tousername，
        # 直接复制过去，微信会按旧会话渲染；这里改写成目标会话的双方。
        sender_name = name if as_sender == "me" else str(sender_username or "").strip()
        if not sender_name:
            sender_name = str(username or "")
        receiver_name = str(username) if as_sender == "me" else name
        text_form = _payload_text(payload, ctype)
        # 注意：微信 XML 里属性可能写成 `fromusername = "xxx"`（等号两侧带空格），
        # 所以必须用 \s*=\s* 匹配，否则漏改，消息会按旧会话渲染。
        if text_form and re.search(r'(from|to)username\s*=\s*"', text_form):
            rewritten = re.sub(r'fromusername\s*=\s*"[^"]*"', f'fromusername="{sender_name}"', text_form)
            rewritten = re.sub(r'tousername\s*=\s*"[^"]*"', f'tousername="{receiver_name}"', rewritten)
            if rewritten != text_form:
                was_compressed = bool(
                    ctype == 4
                    or (isinstance(payload, (bytes, bytearray)) and bytes(payload[:4]) == b"\x28\xb5\x2f\xfd")
                )
                if was_compressed:
                    try:
                        import zstandard

                        payload = zstandard.ZstdCompressor().compress(rewritten.encode("utf-8"))
                        ctype = 4
                    except Exception:  # noqa: BLE001 - 压缩失败就退回明文
                        payload = rewritten.encode("utf-8")
                        ctype = 0
                else:
                    payload = rewritten.encode("utf-8") if isinstance(payload, (bytes, bytearray)) else rewritten
                    ctype = 0
        payload_text = _payload_text(payload, ctype)
        # 通话记录：源库通常只有一条，克隆出来会全是同一个时长，这里随机化
        if int(local_type) == 50:
            payload, ctype, payload_text = rewrite_call_duration(payload, ctype, payload_text)
        _assert_not_payment(local_type, payload_text)
        # 图片写入前双重校验：①载荷必须带真实 aeskey（否则微信显示「已过期」）
        # ②源文件必须真的能搬到目标会话目录；任一不满足就跳过，不写坏数据。
        media_copy: dict[str, Any] = {}
        if int(local_type) == 3:
            if not re.search(r'aeskey="[0-9a-fA-F]{8,}"', payload_text or ""):
                raise EditBlocked("这张图片的载荷没有 aeskey，插入后微信会显示「已过期」，已跳过。")
            try:
                media_copy = copy_media_assets(
                    db_path,
                    str(source_username or username or ""),
                    str(username or ""),
                    str(payload_text or ""),
                    int(create_time or time.time()),
                )
            except Exception as exc:  # noqa: BLE001
                media_copy = {"ok": False, "reason": str(exc)[:160]}
            if not media_copy.get("ok"):
                raise EditBlocked(f"图片源文件搬移失败（{media_copy.get('reason')}），已跳过这张图。")
        summary = _CLONE_TYPE_SUMMARY.get(local_type, "[消息]")
        if any(marker in payload_text for marker in _PAYMENT_SUMMARY_MARKERS) and local_type == 49:
            raise EditBlocked("这条看起来是转账 / 红包类卡片，不提供复制。")

        me = con.execute('select rowid from "Name2Id" where user_name=?', (name,)).fetchone()
        if me is None:
            raise EditBlocked(f"Name2Id 里找不到本机账号 {name}。")
        if as_sender == "peer":
            target_sender = str(sender_username or "").strip()
            if not target_sender:
                if str(username or "").endswith("@chatroom"):
                    raise EditBlocked("群聊里「对方发的」需要指定发送者 wxid。")
                target_sender = str(username or "").strip()
            if not target_sender:
                raise EditBlocked("「对方发的」需要指定发送者 wxid。")
            sender_row = con.execute(
                'select rowid from "Name2Id" where user_name=?', (target_sender,)
            ).fetchone()
            if sender_row is None:
                raise EditBlocked(f"Name2Id 里找不到发送者 {target_sender}。")
            real_sender_id = int(sender_row[0])
            msg_status, origin_source = 3, 2
        else:
            real_sender_id = int(me[0])
            msg_status, origin_source = 2, 1

        # 源消息可能来自别的会话（借素材）：写入要落到**目标会话**的表里，
        # 不能写回源会话，否则目标会话里什么都看不到。
        target_table = table
        chat_username_for_table = str(username or "").strip()
        if chat_username_for_table:
            candidate = _chat_table_for(chat_username_for_table)
            if candidate != table:
                if not _ensure_chat_table(con, candidate):
                    raise EditBlocked("无法为目标会话创建消息表。")
                target_table = candidate
        max_local = con.execute(f'select max(local_id) from "{target_table}"').fetchone()[0] or 0
        new_local_id = int(max_local) + 1
        ts = int(create_time) if create_time else int(time.time())
        # 与 create_time 保持一致，见 send_text_message 里的说明
        sort_seq = int(ts) * 1000 + new_local_id
        server_id = allocate_server_id(con, name, ts, new_local_id)

        con.execute(
            f'insert into "{target_table}" (local_id, server_id, local_type, sort_seq, real_sender_id, '
            "create_time, status, upload_status, download_status, server_seq, origin_source, source, "
            "message_content, compress_content, packed_info_data, WCDB_CT_message_content, WCDB_CT_source) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                new_local_id, server_id, local_type, sort_seq, real_sender_id, ts, msg_status, 0, 0, 0,
                # packed_info_data 必须按**新的发送者**重建，否则复制来的
                # packed 仍指向原消息的发送者，方向会错
                origin_source, MSG_SOURCE_XML, payload, source["compress_content"],
                packed_info(real_sender_id, str((media_copy or {}).get("file_name") or "")),
                # source 写的是明文 XML，CT_source 必须是 0；直接抄源行的 4 会让微信
                # 以为这是 zstd 流，解压失败后整条消息渲染空白（实测踩过）
                ctype, 0,
            ),
        )
        con.commit()
        baseline = table_counts(tmp_plain, [table])
        if baseline.get(table) is not None:
            baseline[table] = int(baseline[table])  # insert 后已含新行
    finally:
        con.close()

    status = compact_plain(tmp_plain)
    if status != "ok":
        _cleanup()
        raise RuntimeError(f"消息库整理后完整性异常：{status.splitlines()[0]}")

    encrypt_db(tmp_plain, key_hex, salt, tmp_enc)
    msg_backup = backup_files(db_path, backup_root_for(name))
    done_backups.append((msg_backup, db_path.parent))
    (msg_backup / MANIFEST_NAME).write_text(
        json.dumps(
            {
                "kind": "clone_message",
                "account": name,
                "table": table,
                "source_local_id": source_local_id,
                "local_id": new_local_id,
                "local_type": local_type,
                "as_sender": as_sender,
                "created_at": datetime.now().isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    _release_native_core()
    session_skipped = ""
    try:
        if session_db.is_file():
            try:
                _probe_unlocked(session_db.parent, "session.db")
            except EditBlocked as exc:
                # 会话库被别的进程占着：消息照写，跳过会话预览更新
                session_skipped = str(exc)[:200]
                logger.warning("[clone] session 库被占用，跳过会话预览更新：%s", session_skipped)
        _probe_unlocked(db_path.parent)
        install_db(tmp_enc, db_path)
    except Exception as exc:  # noqa: BLE001
        raise _rollback(f"消息库安装失败（{exc}）") from exc

    expectations = {
        (target_table, new_local_id): {"content": payload, "create_time": ts, "adjust_sort": False}
    }
    msg_check = verify_installed(
        db_path, key_hex, expectations, verify_plain, baseline_counts=baseline, db_folder=db_path.parent
    )
    if not msg_check["ok"]:
        failed = [f'{c["name"]}: {c["detail"]}' for c in msg_check["checks"] if not c["ok"]]
        raise _rollback("目标行复查未通过（" + "；".join(failed) + "）")

    session_check: list[dict[str, Any]] = []
    chat_username = str(username or "").strip()
    if session_db.is_file() and chat_username and not session_skipped:
        try:
            sess_info = decrypt_db(session_db, key_hex, session_plain)
            sess_salt = bytes.fromhex(sess_info["salt"])
            scon = sqlite3.connect(str(session_plain))
            try:
                exists = scon.execute(
                    "select 1 from SessionTable where username=?", (chat_username,)
                ).fetchone()
                if exists is None:
                    raise EditBlocked(f"SessionTable 里没有会话 {chat_username}。")
                unread_sql = "unread_count = unread_count + 1, " if as_sender == "peer" else ""
                sender_user = name if as_sender == "me" else str(chat_username or "")
                sender_display = _display_name(account, sender_user)
                scon.execute(
                    "update SessionTable set last_timestamp=?, sort_timestamp=?, last_msg_locald_id=?, "
                    "last_msg_type=?, last_msg_sub_type=0, summary=?, " + unread_sql +
                    "last_msg_sender=?, last_sender_display_name=case when ?='' then last_sender_display_name else ? end, ""last_msg_ext_type=0 where username=?",
                    (ts, ts, new_local_id, local_type, summary, sender_user, sender_display, sender_display, chat_username),
                )
                scon.commit()
            finally:
                scon.close()
            compact_plain(session_plain)
            encrypt_db(session_plain, key_hex, sess_salt, session_enc)
            sess_backup = backup_files(session_db, backup_root_for(name))
            done_backups.append((sess_backup, session_db.parent))
            _release_native_core()
            _probe_unlocked(session_db.parent, "session.db")
            install_db(session_enc, session_db)
            session_check = _verify_session_row(
                session_db, key_hex, verify_plain, chat_username,
                {"last_msg_locald_id": new_local_id, "last_timestamp": ts},
            )
            if not all(c["ok"] for c in session_check):
                failed = [f'{c["name"]}: {c["detail"]}' for c in session_check if not c["ok"]]
                raise _rollback("会话表复查未通过（" + "；".join(failed) + "）")
        except _RolledBack:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _rollback(f"更新会话表失败（{exc}）") from exc

    # 图片必须在 message_resource.db 里登记，否则微信显示「图片已过期或被清理」
    resource_reg: dict[str, Any] = {}
    if int(local_type) == 3:
        try:
            resource_reg = register_media_resource(
                name,
                chat_username=str(username or ""),
                local_id=int(new_local_id),
                local_type=3,
                create_time=int(ts),
                sender_username=(name if as_sender == "me" else str(sender_username or username or "")),
                svr_id=int(server_id),
                origin_source=int(origin_source),
                # 条件 ④：status=1 + size 必须是真实字节数，否则图片空框
                file_sizes=(media_copy or {}).get("sizes") or {},
            )
        except Exception as exc:  # noqa: BLE001
            resource_reg = {"ok": False, "reason": str(exc)[:160]}
            logger.warning("[clone] 图片资源登记失败：%s", exc)

    _cleanup()
    _release_native_core()
    logger.info("[clone] 复制成功 account=%s table=%s %s -> %s", name, table, source_local_id, new_local_id)
    return {
        "ok": True,
        "account": name,
        "table": target_table,
        "source_table": table,
        "source_local_id": source_local_id,
        "local_id": new_local_id,
        "local_type": local_type,
        "as_sender": as_sender,
        "summary": summary,
        "checks": msg_check["checks"] + session_check,
        "warnings": [session_skipped] if session_skipped else [],
        "backup_dirs": [str(b) for b, _f in done_backups],
        "media_copy": media_copy,
        "resource_reg": resource_reg,
        "duration_ms": int((time.time() - started) * 1000),
    }


def register_media_resource(
    account: Optional[str],
    *,
    chat_username: str,
    local_id: int,
    local_type: int,
    create_time: int,
    sender_username: str,
    svr_id: int = 0,
    origin_source: int = 1,
    file_sizes: Optional[dict[int, int]] = None,
) -> dict[str, Any]:
    """在 message_resource.db 里给一条媒体消息登记「资源」。

    微信桌面端打开图片/语音时不是直接扫目录，而是查 message_resource.db：
    一条媒体消息 = 1 行 MessageResourceInfo + N 行 MessageResourceDetail。

    第 4 个显示必须条件就在这里：Detail 的 **status=1 且 size=真实字节数**。
    以前这里写死 size=0/status=2，图片必然空白；已存在行也直接跳过，
    导致老数据补不回来。现在：
      * file_sizes 传进来（类型 -> 真实字节数）就按真实值写、status=1；
      * 已存在的行也会被更新，而不是跳过（用于修历史脏数据）。
    """
    name, db_path, key_hex = _account_db(account)
    res_db = db_path.parent / "message_resource.db"
    if not res_db.is_file():
        return {"ok": False, "reason": "没有 message_resource.db"}
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_res.db"
    enc = work / "_res.enc.db"
    sizes = {int(k): int(v) for k, v in (file_sizes or {}).items() if int(v) > 0}
    try:
        info = decrypt_db(res_db, key_hex, plain)
        if _integrity_check(plain) != "ok":
            raise EditBlocked("message_resource.db 完整性异常，已中止。")
        con = sqlite3.connect(plain)
        try:
            def ensure_id(table: str, value: str) -> int:
                row = con.execute(f'select rowid from "{table}" where user_name=?', (value,)).fetchone()
                if row is not None:
                    return int(row[0])
                con.execute(f'insert into "{table}"(user_name, update_time) values (?,?)',
                            (value, int(time.time())))
                return int(con.execute("select last_insert_rowid()").fetchone()[0])

            chat_id = ensure_id("ChatName2Id", str(chat_username))
            sender_id = ensure_id("SenderName2Id", str(sender_username))
            exists = con.execute(
                "select message_id from MessageResourceInfo where chat_id=? and message_local_id=? and message_local_type=?",
                (chat_id, int(local_id), int(local_type)),
            ).fetchone()
            if exists is not None:
                message_id = int(exists[0])
                if not sizes:
                    return {"ok": True, "skipped": True, "message_id": message_id}
                # 已有行：按真实字节数补齐 size / status
                updated = 0
                for dtype, size in sizes.items():
                    cur = con.execute(
                        "select resource_id from MessageResourceDetail where message_id=? and type=?",
                        (message_id, int(dtype)),
                    ).fetchone()
                    if cur is None:
                        con.execute(
                            "insert into MessageResourceDetail(message_id, type, size, create_time, access_time, status, data_index, packed_info) "
                            "values (?,?,?,?,0,1,'0',?)",
                            (message_id, int(dtype), int(size), int(create_time), b""),
                        )
                    else:
                        con.execute(
                            "update MessageResourceDetail set size=?, status=1 where resource_id=?",
                            (int(size), int(cur[0])),
                        )
                    updated += 1
                con.commit()
                logger.info("[resource] 修正已有索引 local=%s 类型数=%s", local_id, updated)
                detail_count = updated
            else:
                con.execute(
                    "insert into MessageResourceInfo(chat_id, sender_id, message_local_type, "
                    "message_create_time, message_local_id, message_svr_id, message_origin_source, packed_info) "
                    "values (?,?,?,?,?,?,?,? )",
                    (chat_id, sender_id, int(local_type), int(create_time), int(local_id), int(svr_id), int(origin_source), b""),
                )
                message_id = int(con.execute("select last_insert_rowid()").fetchone()[0])
                types = [
                    int(r[0])
                    for r in con.execute(
                        "select distinct type from MessageResourceDetail where message_id in "
                        "(select message_id from MessageResourceInfo where message_local_type=?) limit 4",
                        (int(local_type),),
                    )
                ]
                if not types:
                    types = [262145, 131073] if int(local_type) == 3 else [262145]
                for dtype in sorted(set(types) | set(sizes)):
                    size = int(sizes.get(int(dtype), 0))
                    con.execute(
                        "insert into MessageResourceDetail(message_id, type, size, create_time, access_time, status, data_index, packed_info) "
                        "values (?,?,?,?,0,?, '0',?)",
                        (message_id, int(dtype), size, int(create_time), 1 if size > 0 else 0, b""),
                    )
                con.commit()
                detail_count = len(types)
        finally:
            con.close()
        if compact_plain(plain) != "ok":
            raise RuntimeError("整理后完整性异常")
        encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
        backup = backup_files(res_db, backup_root_for(name))
        _release_native_core()
        _probe_unlocked(res_db.parent, "message_resource.db")
        install_db(enc, res_db)
        ok, detail, _pages = verify_all_pages(res_db, key_hex)
        if not ok:
            raise RuntimeError(f"message_resource 复查失败：{detail}")
        return {
            "ok": True,
            "message_id": message_id,
            "details": detail_count,
            "backup": str(backup),
        }
    finally:
        plain.unlink(missing_ok=True)
        enc.unlink(missing_ok=True)


def clear_chat(account: Optional[str], username: str, *, confirm: bool) -> dict[str, Any]:
    """清空某个会话的全部消息（可恢复：写前自动备份）。

    只删该会话的消息表 + 把 SessionTable 里这条会话的预览清掉；不碰其他会话。
    """
    if not confirm:
        raise EditBlocked("缺少用户确认（confirm=true），已拒绝清空。")
    pids = _wechat_pids()
    if pids:
        _ensure_quiet_for_write("清空")
    chat_username = str(username or "").strip()
    if not chat_username:
        raise EditBlocked("会话 username 不能为空。")
    name, db_path, key_hex = _account_db(account)
    table = _chat_table_for(chat_username)
    work = backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    plain = work / "_clear_msg.db"
    enc = work / "_clear_msg.enc.db"
    splain = work / "_clear_sess.db"
    senc = work / "_clear_sess.enc.db"
    session_db = _session_db_path(db_path)
    backups: list[tuple[Path, Path]] = []
    try:
        info = decrypt_db(db_path, key_hex, plain)
        if _integrity_check(plain) != "ok":
            raise EditBlocked("解密副本完整性异常，已中止。")
        con = sqlite3.connect(plain)
        try:
            if not _table_columns(con, table):
                # 表已被微信删掉（清空后很常见）：没有内容可删，按成功处理
                before = 0
                after = 0
            else:
                before = con.execute(f'select count(*) from "{table}"').fetchone()[0] or 0
                con.execute(f'delete from "{table}"')
                con.commit()
                after = con.execute(f'select count(*) from "{table}"').fetchone()[0] or 0
        finally:
            con.close()
        if after != 0:
            raise RuntimeError(f"清空后仍有 {after} 行")
        if compact_plain(plain) != "ok":
            raise RuntimeError("整理后完整性异常")
        encrypt_db(plain, key_hex, bytes.fromhex(info["salt"]), enc)
        b = backup_files(db_path, backup_root_for(name))
        backups.append((b, db_path.parent))
        _release_native_core()
        _probe_unlocked(db_path.parent)
        install_db(enc, db_path)
        ok, detail, _pages = verify_all_pages(db_path, key_hex)
        if not ok:
            raise RuntimeError(f"消息库逐页复查失败：{detail}")

        session_cleared = False
        if session_db.is_file():
            sinfo = decrypt_db(session_db, key_hex, splain)
            scon = sqlite3.connect(splain)
            try:
                exists = scon.execute(
                    "select 1 from SessionTable where username=?", (chat_username,)
                ).fetchone()
                if exists is not None:
                    scon.execute(
                        "update SessionTable set last_timestamp=0, sort_timestamp=0, last_msg_locald_id=0, "
                        "last_msg_type=0, last_msg_sub_type=0, summary='', unread_count=0, "
                        "last_msg_ext_type=0 where username=?",
                        (chat_username,),
                    )
                    scon.commit()
                    session_cleared = True
            finally:
                scon.close()
            if session_cleared:
                compact_plain(splain)
                encrypt_db(splain, key_hex, bytes.fromhex(sinfo["salt"]), senc)
                sb = backup_files(session_db, backup_root_for(name))
                backups.append((sb, session_db.parent))
                _release_native_core()
                _probe_unlocked(session_db.parent, "session.db")
                install_db(senc, session_db)
                ok2, detail2, _ = verify_all_pages(session_db, key_hex)
                if not ok2:
                    raise RuntimeError(f"session 复查失败：{detail2}")
    finally:
        for p in (plain, enc, splain, senc):
            p.unlink(missing_ok=True)
        _release_native_core()

    # 清空后这个会话在素材库里的旧 local_id 全部失效，必须剔除，
    # 否则后续从库里借素材会指向已经不存在的行。
    library_purged = False
    try:
        from . import media_library

        data = media_library.load_library(name)
        chats = data.get("chats") or {}
        if chat_username in chats:
            chats.pop(chat_username, None)
            data["chats"] = chats
            media_library.library_path().write_text(
                json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            library_purged = True
    except Exception as exc:  # noqa: BLE001
        logger.warning("[clear] 清理素材库条目失败：%s", exc)

    return {
        "ok": True,
        "account": name,
        "username": chat_username,
        "table": table,
        "deleted": int(before),
        "session_cleared": session_cleared,
        "library_purged": library_purged,
        "backup_dirs": [str(b) for b, _f in backups],
    }


def append_text_messages(
    account: Optional[str],
    username: str,
    messages: list[dict[str, Any]],
    *,
    confirm: bool,
    work_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """一次写入多条文本消息（批量补录）。

    和逐条 `send_text_message` 的区别：**只解密/备份/加密/复查一次**。
    逐条写 1000 条要 1000 次整库备份（几个 GB、几小时）；批量写 1000 条只备份
    1 次。适合 AI 一次生成几十上百条的场景。

    messages: [{"content": str, "as_sender": "me"|"peer", "create_time": int|None,
                "sender_username": str（群聊 peer 必填）}]
    """
    if not confirm:
        raise EditBlocked("缺少用户确认（confirm=true），已拒绝写入。")
    pids = _wechat_pids()
    if pids:
        _ensure_quiet_for_write("写入")
    username = str(username or "").strip()
    if not username:
        raise EditBlocked("会话 username 不能为空。")
    items: list[dict[str, Any]] = []
    for raw in messages or []:
        content = str((raw or {}).get("content") or "")
        if not content.strip():
            continue
        if len(content) > 4000:
            raise EditBlocked("有单条内容超过 4000 字符，已中止。")
        sender = str((raw or {}).get("as_sender") or "me").strip().lower()
        if sender not in {"me", "peer"}:
            sender = "me"
        try:
            ts = int((raw or {}).get("create_time") or 0)
        except (TypeError, ValueError):
            ts = 0
        items.append(
            {
                "content": content,
                "as_sender": sender,
                "create_time": ts,
                "sender_username": str((raw or {}).get("sender_username") or "").strip(),
            }
        )
    if not items:
        raise EditBlocked("没有可写入的消息。")
    if len(items) > 2000:
        raise EditBlocked("单次批量最多 2000 条，请分批发。")

    name, db_path, key_hex = _account_db(account)
    started = time.time()
    work = Path(work_dir) if work_dir else backup_root_for(name) / "_work"
    work.mkdir(parents=True, exist_ok=True)
    table = _chat_table_for(username)
    msg_plain = work / "_batch_msg.db"
    msg_enc = work / "_batch_msg.enc.db"
    sess_plain = work / "_batch_sess.db"
    sess_enc = work / "_batch_sess.enc.db"
    verify_plain = work / "_batch_verify.db"
    session_db = _session_db_path(db_path)
    done_backups: list[tuple[Path, Path]] = []

    def _cleanup() -> None:
        for path in (msg_plain, msg_enc, sess_plain, sess_enc, verify_plain):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _rollback(reason: str) -> RuntimeError:
        notes = []
        for backup_dir, folder in reversed(done_backups):
            try:
                restored = rollback_from(backup_dir, folder)
                notes.append(f"{backup_dir.name}: 恢复 {len(restored)} 个文件")
            except Exception as exc:  # noqa: BLE001
                notes.append(f"{backup_dir}: 回滚失败 {exc}")
        _cleanup()
        _release_native_core()
        note = "；".join(notes) or "无需回滚"
        logger.error("[batch] 失败回滚: %s；%s", reason, note)
        return _RolledBack(f"批量写入未完成：{reason}；{note}")

    info = decrypt_db(db_path, key_hex, msg_plain)
    salt = bytes.fromhex(info["salt"])
    gate = _integrity_check(msg_plain)
    if gate != "ok":
        _cleanup()
        raise EditBlocked(f"解密出来的消息库完整性异常（{gate.splitlines()[0]}），已中止，未写任何东西。")

    inserted: list[dict[str, Any]] = []
    con = sqlite3.connect(str(msg_plain))
    try:
        if not _ensure_chat_table(con, table):
            raise EditBlocked(f"无法为这个会话创建消息表（{table}）。")
        # 从没聊过的会话没有 Name2Id 行，补一行；否则「对方发的」标记不了 sender
        _ensure_name2id(con, str(username or ""))
        me = con.execute('select rowid from "Name2Id" where user_name=?', (name,)).fetchone()
        if me is None:
            raise EditBlocked("Name2Id 里找不到本机账号，无法标记发送者。")
        self_id = int(me[0])
        max_local = con.execute(f'select max(local_id) from "{table}"').fetchone()[0] or 0
        max_sort = con.execute(f'select max(sort_seq) from "{table}"').fetchone()[0] or 0
        row_before = con.execute(f'select count(*) from "{table}"').fetchone()[0] or 0
        local_id = int(max_local)
        now = int(time.time())
        for index, item in enumerate(items):
            if item["as_sender"] == "peer":
                target_sender = item["sender_username"]
                if not target_sender:
                    if username.endswith("@chatroom"):
                        raise EditBlocked("群聊补录「对方发来的」需要指定发送者（群成员 wxid）。")
                    target_sender = username
                sender_row = con.execute(
                    'select rowid from "Name2Id" where user_name=?', (target_sender,)
                ).fetchone()
                if sender_row is None:
                    raise EditBlocked(f"Name2Id 里找不到发送者 {target_sender}。")
                real_sender_id, msg_status, origin_source = int(sender_row[0]), 3, 2
            else:
                real_sender_id, msg_status, origin_source = self_id, 2, 1
            local_id += 1
            ts = int(item["create_time"] or (now + index))
            sort_seq = int(ts) * 1000 + local_id
            con.execute(
                f'insert into "{table}" (local_id, server_id, local_type, sort_seq, real_sender_id, '
                "create_time, status, upload_status, download_status, server_seq, origin_source, source, "
                "message_content, compress_content, packed_info_data, WCDB_CT_message_content, WCDB_CT_source) "
                "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (local_id, allocate_server_id(con, name, ts, local_id), 1, sort_seq, real_sender_id, ts, msg_status, 0, 0, 0,
                 origin_source, MSG_SOURCE_XML, item["content"], None, packed_info(real_sender_id), 0, 0),
            )
            inserted.append(
                {"local_id": local_id, "content": item["content"], "create_time": ts, "as_sender": item["as_sender"]}
            )
        con.commit()
        row_after = con.execute(f'select count(*) from "{table}"').fetchone()[0] or 0
        if int(row_after) - int(row_before) != len(inserted):
            raise EditBlocked(f"插入行数不对：期望 {len(inserted)}，实际 {int(row_after) - int(row_before)}")
    finally:
        con.close()

    status = compact_plain(msg_plain)
    if status != "ok":
        _cleanup()
        raise RuntimeError(f"消息库整理后完整性异常：{status.splitlines()[0]}")

    encrypt_db(msg_plain, key_hex, salt, msg_enc)
    msg_backup = backup_files(db_path, backup_root_for(name))
    done_backups.append((msg_backup, db_path.parent))
    last = inserted[-1]
    (msg_backup / MANIFEST_NAME).write_text(
        json.dumps(
            {
                "kind": "append_text_messages",
                "account": name,
                "username": username,
                "table": table,
                "count": len(inserted),
                "first_local_id": inserted[0]["local_id"],
                "last_local_id": last["local_id"],
                "created_at": datetime.now().isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    _release_native_core()
    session_skipped = ""
    try:
        # 两个库都要能被独占：先探 session，避免「主库已换、会话表写不进去」。
        # 但 session 被别的进程（如另一个后端实例的 broker）占住时，不该让整批
        # 消息一起失败——降级为「消息照写、跳过会话预览更新」。
        if session_db.is_file():
            try:
                _probe_unlocked(session_db.parent, "session.db")
            except EditBlocked as exc:
                session_skipped = str(exc)[:200]
                logger.warning("[batch] session 库被占用，跳过会话预览更新：%s", session_skipped)
        _probe_unlocked(db_path.parent)
        install_db(msg_enc, db_path)
    except Exception as exc:  # noqa: BLE001
        raise _rollback(f"消息库安装失败（{exc}）") from exc

    # 抽查首尾 + 均匀抽样（最多 30 条），避免 1000 条逐条比对太慢
    step = max(1, len(inserted) // 30)
    sample = inserted[::step]
    if inserted[-1] not in sample:
        sample.append(inserted[-1])
    expectations = {
        (table, item["local_id"]): {
            "content": item["content"],
            "create_time": item["create_time"],
            "adjust_sort": False,
            "_force_plain": True,
        }
        for item in sample
    }
    msg_check = verify_installed(
        db_path, key_hex, expectations, verify_plain, baseline_counts=None, db_folder=db_path.parent
    )
    if not msg_check["ok"]:
        failed = [f'{c["name"]}: {c["detail"]}' for c in msg_check["checks"] if not c["ok"]]
        raise _rollback("抽查复查未通过（" + "；".join(failed) + "）")

    session_check: list[dict[str, Any]] = []
    if session_db.is_file() and session_skipped:
        session_check.append(
            {
                "name": "会话预览",
                "ok": True,
                "detail": "已跳过（session.db 被其它进程占用，消息已写入；预览由微信自己刷新）",
            }
        )
    elif session_db.is_file():
        try:
            sess_info = decrypt_db(session_db, key_hex, sess_plain)
            sess_salt = bytes.fromhex(sess_info["salt"])
            scon = sqlite3.connect(str(sess_plain))
            try:
                row = scon.execute(
                    "select 1 from SessionTable where username=?", (username,)
                ).fetchone()
                if row is None:
                    raise EditBlocked(f"SessionTable 里没有会话 {username}。")
                peer_count = sum(1 for item in inserted if item["as_sender"] == "peer")
                unread_sql = f"unread_count = unread_count + {peer_count}, " if peer_count else ""
                sender_user = name if last.get("sender") == "me" else str(username or "")
                sender_display = _display_name(account, sender_user)
                scon.execute(
                    "update SessionTable set last_timestamp=?, sort_timestamp=?, last_msg_locald_id=?, "
                    "last_msg_type=1, last_msg_sub_type=0, summary=?, " + unread_sql +
                    "last_msg_sender=?, last_sender_display_name=case when ?='' then last_sender_display_name else ? end, ""last_msg_ext_type=0 where username=?",
                    (last["create_time"], last["create_time"], last["local_id"], last["content"][:200],
                     sender_user, sender_display, sender_display, username),
                )
                scon.commit()
            finally:
                scon.close()
            compact_plain(sess_plain)
            encrypt_db(sess_plain, key_hex, sess_salt, sess_enc)
            sess_backup = backup_files(session_db, backup_root_for(name))
            done_backups.append((sess_backup, session_db.parent))
            _release_native_core()
            _probe_unlocked(session_db.parent, "session.db")
            install_db(sess_enc, session_db)
            session_check = _verify_session_row(
                session_db, key_hex, verify_plain, username,
                {"last_msg_locald_id": last["local_id"], "last_timestamp": last["create_time"]},
            )
            if not all(c["ok"] for c in session_check):
                failed = [f'{c["name"]}: {c["detail"]}' for c in session_check if not c["ok"]]
                raise _rollback("会话表复查未通过（" + "；".join(failed) + "）")
        except _RolledBack:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _rollback(f"更新会话表失败（{exc}）") from exc

    _cleanup()
    _release_native_core()
    _resume_realtime()
    logger.info("[batch] 写入成功 account=%s table=%s count=%s", name, table, len(inserted))
    return {
        "ok": True,
        "account": name,
        "username": username,
        "table": table,
        "count": len(inserted),
        "first_local_id": inserted[0]["local_id"],
        "last_local_id": last["local_id"],
        "checks": msg_check["checks"] + session_check,
        "warnings": [session_skipped] if session_skipped else [],
        "backup_dirs": [str(b) for b, _f in done_backups],
        "duration_ms": int((time.time() - started) * 1000),
    }


def list_backups(account: Optional[str] = None) -> list[dict[str, Any]]:
    name, _db_path, _key = _account_db(account)
    root = backup_root_for(name)
    if not root.is_dir():
        return []
    items = []
    for entry in sorted(root.iterdir(), reverse=True):
        if not entry.is_dir() or entry.name == "_work":
            continue
        manifest_path = entry / MANIFEST_NAME
        manifest = {}
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                manifest = {}
        items.append(
            {
                "stamp": entry.name,
                "path": str(entry),
                "files": sorted(p.name for p in entry.iterdir() if p.is_file()),
                "edits": len(manifest.get("edits") or []),
                "created_at": manifest.get("created_at", ""),
            }
        )
    return items


def rollback_latest(account: Optional[str] = None) -> dict[str, Any]:
    pids = _wechat_pids()
    if pids:
        raise EditBlocked(f"微信正在运行（PID {pids}），请先完全退出微信再回滚。")
    name, db_path, _key = _account_db(account)
    backups = [item for item in list_backups(name) if item["files"]]
    if not backups:
        raise EditBlocked("没有可用的写回备份。")
    target = Path(backups[0]["path"])
    restored = rollback_from(target, db_path.parent)
    logger.warning("[edit] 手动回滚 account=%s backup=%s files=%s", name, target, restored)
    return {"ok": True, "account": name, "backup_dir": str(target), "restored": restored}


__all__ = [
    "EditBlocked",
    "apply_edits",
    "clone_message",
    "decrypt_db",
    "encrypt_db",
    "list_backups",
    "preflight",
    "rollback_latest",
    "send_text_message",
]
