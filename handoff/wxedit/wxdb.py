"""WeChat 4.x (xwechat_files) SQLCipher core: decrypt, read, edit, re-encrypt.

Pure pycryptodome. Layout: page 4096, reserve 80 (IV 16 + HMAC-SHA512 64).
Key model: account-level passphrase -> per-database enc_key = PBKDF2-SHA512(pass, salt, 256000).
HMAC key = PBKDF2-SHA512(enc_key, salt ^ 0x3a, 2, 32).

Page layout
  page 1 : salt(16) | AES-CBC(pt[16:4016]) 4000 | IV(16) | HMAC(64),  HMAC over page[16:4032] + LE32(1)
  page N : AES-CBC(pt[0:4016]) 4016 | IV(16) | HMAC(64),               HMAC over page[0:4032] + LE32(N)
"""
import hashlib
import hmac as hmac_mod
import os
import shutil
import sqlite3
import struct

from Crypto.Cipher import AES

PAGE = 4096
RESERVE = 80
SALT_LEN = 16
IV_LEN = 16
HMAC_LEN = 64
BODY = PAGE - RESERVE          # 4016
SQLITE_HDR = b"SQLite format 3\x00"


# ---------------------------------------------------------------- key handling
def derive_enc_key(passphrase: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha512", passphrase, salt, 256000, 32)


def mac_key(enc_key: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha512", enc_key, bytes(b ^ 0x3A for b in salt), 2, 32)


def verify_page1(enc_key: bytes, page1: bytes) -> bool:
    if len(page1) < PAGE:
        return False
    mkey = mac_key(enc_key, page1[:SALT_LEN])
    h = hmac_mod.new(mkey, page1[SALT_LEN:PAGE - HMAC_LEN], hashlib.sha512)
    h.update(struct.pack("<I", 1))
    return hmac_mod.compare_digest(h.digest(), page1[PAGE - HMAC_LEN:])


def open_key(db_path: str, passphrase_hex: str):
    """Return (enc_key, salt) for a DB, or raise ValueError if the passphrase is wrong."""
    with open(db_path, "rb") as fh:
        page1 = fh.read(PAGE)
    if len(page1) < PAGE:
        raise ValueError("数据库文件太小")
    salt = page1[:SALT_LEN]
    enc = derive_enc_key(bytes.fromhex(passphrase_hex), salt)
    if not verify_page1(enc, page1):
        raise ValueError("密钥校验失败（page-1 HMAC 不匹配）")
    return enc, salt


# ---------------------------------------------------------------- decrypt/encrypt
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
    h = hmac_mod.new(mkey, body, hashlib.sha512)
    h.update(struct.pack("<I", pgno))
    return head + body + h.digest()


def decrypt_db(db_path: str, passphrase_hex: str, out_path: str) -> dict:
    """Decrypt a DB (main file + its -wal, if any) into a plain SQLite file."""
    enc, salt = open_key(db_path, passphrase_hex)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    pages = []
    with open(db_path, "rb") as fin:
        pgno = 1
        while True:
            page = fin.read(PAGE)
            if not page:
                break
            if len(page) < PAGE:
                page = page + b"\x00" * (PAGE - len(page))
            pages.append(decrypt_page(enc, page, pgno))
            pgno += 1
    wal_path = db_path + "-wal"
    wal_frames = 0
    if os.path.exists(wal_path):
        frames = decrypt_wal(wal_path, enc)
        for no in frames:
            if no - 1 < len(pages):
                pages[no - 1] = frames[no]
            else:
                while len(pages) < no - 1:
                    pages.append(b"\x00" * PAGE)
                pages.append(frames[no])
            wal_frames += 1
    blob = b"".join(pages)
    with open(out_path, "wb") as fout:
        fout.write(blob)
    # header page count stays authoritative: fix it to the real page count
    total = len(blob) // PAGE
    with open(out_path, "r+b") as fh:
        head = fh.read(100)
        if head[:16] == SQLITE_HDR:
            fh.seek(28)
            fh.write(struct.pack(">I", total))
    return {"salt": salt.hex(), "pages": total, "wal_frames": wal_frames}


def decrypt_wal(wal_path: str, enc_key: bytes, wal_path_name: str = "") -> dict:
    """Decrypt WAL frames -> {pgno: plaintext page}. Frames live in 24B hdr + 4096B body."""
    frames = {}
    if not os.path.exists(wal_path) or os.path.getsize(wal_path) < 32:
        return frames
    with open(wal_path, "rb") as fh:
        data = fh.read()
    off = 32
    frame_no = 0
    while off + 24 + PAGE <= len(data):
        hdr = data[off:off + 24]
        pgno = struct.unpack(">I", hdr[0:4])[0]
        body = data[off + 24:off + 24 + PAGE]
        if pgno == 0:
            break
        try:
            frames[pgno] = decrypt_page(enc_key, body, pgno)
        except Exception:
            pass
        off += 24 + PAGE
        frame_no += 1
    return frames


def encrypt_db(plain_path: str, passphrase_hex: str, salt: bytes, out_path: str) -> None:
    enc = derive_enc_key(bytes.fromhex(passphrase_hex), salt)
    mkey = mac_key(enc, salt)
    with open(plain_path, "rb") as fin, open(out_path, "wb") as fout:
        pgno = 1
        while True:
            pt = fin.read(PAGE)
            if not pt:
                break
            if len(pt) < PAGE:
                pt = pt + b"\x00" * (PAGE - len(pt))
            fout.write(encrypt_page(enc, mkey, pt, pgno, salt))
            pgno += 1


def compact_plain(plain_path: str) -> str:
    """REINDEX + VACUUM so the merged WAL leaves no inconsistent indexes."""
    con = sqlite3.connect(plain_path)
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


# ---------------------------------------------------------------- live file swap
def wechat_running():
    try:
        import psutil
        return [p.info["pid"] for p in psutil.process_iter(["pid", "name"])
                if (p.info.get("name") or "").lower() == "weixin.exe"]
    except Exception:
        import subprocess
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Weixin.exe"],
                             capture_output=True, text=True).stdout
        return [] if "Weixin.exe" not in out else ["?"]


def backup_files(db_path: str, backup_root: str) -> str:
    stamp = __import__("time").strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(backup_root, stamp)
    os.makedirs(dest, exist_ok=True)
    folder = os.path.dirname(db_path)
    base = os.path.basename(db_path)
    for name in os.listdir(folder):
        if name == base or name.startswith(base + "-"):
            if os.path.isfile(os.path.join(folder, name)):
                shutil.copy2(os.path.join(folder, name), os.path.join(dest, name))
    return dest


def install_db(enc_file: str, db_path: str) -> None:
    """Replace the live DB and drop stale WAL/SHM (they would roll the edit back)."""
    shutil.copy2(enc_file, db_path)
    for ext in ("-wal", "-shm"):
        p = db_path + ext
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError as exc:
                raise RuntimeError(f"删除 {os.path.basename(p)} 失败（可能被其它程序占用）: {exc}")
