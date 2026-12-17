"""WeFlow external key provider (keyProviderPath) adapter.

WeFlow（electron/services/keyProviderService.ts）的调用约定：
  * 用 spawn(path, [], {shell:false}) 启动，所以必须是一个真正的 .exe；
  * stdin 写入一行 JSON 请求后立即关闭；
  * stdout 逐行输出 NDJSON：
        {"type":"progress","message":"...","level":0}   可多次
        {"type":"result", ...}                         恰好一次，然后退出 0

支持的动作
  get_db_key             读 wxedit\\config.json 的 keys 字典；给了 dbPath 就用 page-1 HMAC 实测校验
  get_image_key          未实现（本工具链没有图片密钥 xor/aes 的获取能力），如实返回失败
  scan_image_key_memory  同上

退出码恒为 0，错误通过 result 的 success=false / error 字段表达，避免 WeFlow 把
「工具退出(code=1)」当成崩溃信息覆盖掉真正的失败原因。
"""
import hashlib
import hmac
import json
import os
import struct
import sys

CONFIG_PATH = r"D:\weflow\wxedit\config.json"
PAGE = 4096
SALT_LEN = 16
HMAC_LEN = 64
PBKDF2_ROUNDS = 256000

_logs = []


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def progress(message, level=0):
    _logs.append(str(message))
    emit({"type": "progress", "message": str(message), "level": int(level)})


def finish(**fields):
    payload = {"type": "result"}
    payload.update(fields)
    if _logs:
        payload.setdefault("logs", _logs[-20:])
    emit(payload)


# ---------------------------------------------------------------- key material
def load_keys():
    """返回 (config, {账号: 64 位密钥})。"""
    with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    keys = dict(cfg.get("keys") or {})
    account = str(cfg.get("account") or "").strip()
    key = str(cfg.get("key") or "").strip()
    if account and key:
        keys.setdefault(account, key)
    return cfg, {a: str(k).strip() for a, k in keys.items() if str(k).strip()}


def verify_key(db_path, key_hex):
    """用 page-1 HMAC 校验密钥是否真的能开这个库（与 wxdb.open_key 同一算法）。"""
    with open(db_path, "rb") as fh:
        page1 = fh.read(PAGE)
    if len(page1) < PAGE:
        raise ValueError("数据库文件太小")
    salt = page1[:SALT_LEN]
    enc_key = hashlib.pbkdf2_hmac("sha512", bytes.fromhex(key_hex), salt, PBKDF2_ROUNDS, 32)
    mac_key = hashlib.pbkdf2_hmac(
        "sha512", enc_key, bytes(b ^ 0x3A for b in salt), 2, 32
    )
    digest = hmac.new(mac_key, page1[SALT_LEN:PAGE - HMAC_LEN], hashlib.sha512)
    digest.update(struct.pack("<I", 1))
    return hmac.compare_digest(digest.digest(), page1[PAGE - HMAC_LEN:])


def account_from_db_path(db_path):
    parts = os.path.normpath(str(db_path)).split(os.sep)
    for index, part in enumerate(parts):
        if part.lower() == "xwechat_files" and index + 1 < len(parts):
            return parts[index + 1]
    return None


# ---------------------------------------------------------------- actions
def candidate_db_paths(target, cfg):
    """没给 dbPath 时，按账号推几个常见的库路径出来做校验。"""
    paths = []
    if target:
        paths.append(rf"D:\xwechat_files\{target}\db_storage\message\message_0.db")
    data_dir = str(cfg.get("data_dir") or "").strip()
    if data_dir:
        paths.append(os.path.join(data_dir, "message", "message_0.db"))
    seen, unique = set(), []
    for path in paths:
        normalized = os.path.normcase(os.path.abspath(path))
        if normalized not in seen:
            seen.add(normalized)
            unique.append(path)
    return unique


def action_get_db_key(request):
    db_path = str(request.get("dbPath") or "").strip()
    account_id = str(request.get("accountId") or "").strip()
    progress("读取 wxedit\\config.json 的密钥表")
    try:
        cfg, keys = load_keys()
    except Exception as exc:
        finish(success=False, error=f"读不到配置 {CONFIG_PATH}: {exc}")
        return

    if not keys:
        finish(success=False, error="config.json 里没有任何账号密钥")
        return
    progress(f"可用账号 {len(keys)} 个: {', '.join(sorted(keys))}", 0)

    duplicates = {}
    for account, key_hex in keys.items():
        duplicates.setdefault(key_hex, []).append(account)
    for key_hex, accounts in duplicates.items():
        if len(accounts) > 1:
            progress(f"注意: 这些账号共用了同一把密钥 -> {', '.join(accounts)}", 1)

    inferred = account_from_db_path(db_path) if db_path else None
    target = account_id or inferred
    if inferred and account_id and inferred != account_id:
        progress(f"请求账号 {account_id} 与库路径账号 {inferred} 不一致，以库路径为准", 1)
        target = inferred

    verify_path = None
    search = ([db_path] if db_path else []) + candidate_db_paths(target, cfg)
    for path in search:
        if path and os.path.isfile(path):
            verify_path = path
            break
    if db_path and not verify_path:
        progress(f"库文件不存在: {db_path}", 1)
    if verify_path:
        progress(f"校验目标库: {verify_path}", 0)
    else:
        progress("找不到可校验的库文件，本次只能按账号直取（不校验）", 1)

    candidates = []
    if target and target in keys:
        candidates.append(target)
    candidates.extend(a for a in keys if a not in candidates)

    for account in candidates:
        key_hex = keys[account]
        if len(key_hex) != 64:
            progress(f"跳过 {account}：密钥不是 64 位十六进制", 1)
            continue
        if not verify_path:
            if target and account == target:
                progress(f"按账号直取 {account}（未做 HMAC 校验）", 1)
                finish(success=True, key=key_hex, accountId=account, unverified=True)
                return
            continue
        try:
            ok = verify_key(verify_path, key_hex)
        except Exception as exc:
            progress(f"{account} 校验异常: {exc}", 1)
            continue
        if ok:
            if account != target:
                progress(f"命中 {account}（请求的 {target or '<未指定>'} 对不上，已改用能开库的那把）", 1)
            else:
                progress(f"命中 {account}（page-1 HMAC 校验通过）", 1)
            finish(success=True, key=key_hex, accountId=account)
            return
        progress(f"{account} 的密钥与库不匹配", 1)

    hint = f"，config 里现有账号: {', '.join(sorted(keys))}" if keys else ""
    dup_note = ""
    if target and target in keys:
        twins = [a for a in duplicates.get(keys[target], []) if a != target]
        if twins:
            dup_note = f"；{target} 那条密钥与 {', '.join(twins)} 完全相同，属重复/错标，需要重抓"
    finish(
        success=False,
        error=(
            "config.json 里没有能打开该库的密钥"
            + (f"（目标账号 {target}）" if target else "")
            + dup_note
            + hint
        ),
    )


def action_unimplemented(name):
    progress(f"{name}: 本工具链未实现图片密钥获取", 1)
    finish(
        success=False,
        error=(
            "本工具只提供数据库密钥（get_db_key）；图片密钥/内存扫描请在 WeFlow 内用其它方式"
            "或直接关闭该功能"
        ),
    )


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    raw = sys.stdin.readline()
    try:
        request = json.loads(raw) if raw.strip() else {}
    except Exception as exc:
        finish(success=False, error=f"请求不是合法 JSON: {exc}")
        return
    if not isinstance(request, dict):
        finish(success=False, error="请求必须是 JSON 对象")
        return

    action = str(request.get("action") or "").strip()
    progress(f"收到请求 action={action or '<空>'}")
    if action == "get_db_key":
        action_get_db_key(request)
    elif action in {"get_image_key", "scan_image_key_memory"}:
        action_unimplemented(action)
    else:
        finish(success=False, error=f"不认识的 action: {action or '<空>'}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # 兜底：任何异常也要给 WeFlow 一个 result
        try:
            finish(success=False, error=f"内部错误: {exc}")
        except Exception:
            pass
    sys.exit(0)
