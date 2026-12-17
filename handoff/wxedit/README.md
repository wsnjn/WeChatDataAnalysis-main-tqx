# 微信数据库编辑器（wxedit）

微信 4.x（`xwechat_files`）本地数据库的**浏览 + 修改 + 覆盖写回**工具。单文件 Tkinter，零第三方依赖（只用系统 Python + pycryptodome）。

## 启动

双击 `D:\weflow\微信数据库编辑器.cmd`（内部用 `pythonw.exe`，无黑框）。

首次使用：
1. 数据目录默认 `D:\xwechat_files`，点「刷新账号」自动列出所有账号
2. 填入 **数据库密钥**（64 位十六进制，账号级 passphrase）
3. 点「加载数据」→ 左侧出现会话列表，右侧显示消息

密钥会记在 `config.json`（明文，和 WeFlow 一样），不想留就清空。

## 改一条消息

1. 左侧点会话 → 右侧点某条消息
2. 下方编辑框里改文本，时间改成 `YYYY-MM-DD HH:MM:SS`
3. 点「应用修改（暂存）」→ 该行变黄，底部显示「待写入 N 条」
4. **完全退出微信**（托盘右键退出）
5. 点「① 备份并写入微信」→ 自动备份 → 重新加密 → 覆盖 → 重新加载

## 写回做了什么（安全设计）

| 步骤 | 说明 |
|---|---|
| 检查微信进程 | 有 `Weixin.exe` 在跑直接拒绝 |
| 重新解密 | 从**当前**线上库重新解密（含 WAL 合并），不是用旧快照 |
| 应用修改 | 只 UPDATE 指定的 `(表, local_id)` |
| REINDEX + VACUUM | 修掉 WAL 合并带来的索引不一致 |
| integrity_check | 不通过就中止，绝不写坏库 |
| 备份 | 整个 `message_0.db*` 拷到 `backups\<时间戳>\` |
| 重新加密 | 同 salt + passphrase 派生，逐页新 IV/HMAC |
| 覆盖 | 替换 `message_0.db`，删除旧 `-wal`/`-shm` |
| 回读校验 | 解密回来再读一遍确认 |

「② 回滚最近一次备份」可一键还原。

## 只碰这些

- 写：`<账号>\db_storage\message\message_0.db`（仅此一个文件）
- 读：`message_0.db`、`session\session.db`、`contact\contact.db`
- 其它库（朋友圈、收藏、图片索引等）**完全不碰**

## 已知限制

- **全文索引 `message_fts.db` 不更新**：微信内搜索可能仍命中旧文本，聊天界面显示的是新文本
- 图片/语音/视频消息只有索引信息，改它们的「文本」只改显示，不改媒体文件
- 原本用 zstd 压缩存储的消息（`compress_content` 非空），改写后会以明文存储（`WCDB_CT_message_content=0`）
- 时间改到更晚会让该消息在会话里排到后面（勾选「同时调整排序值 sort_seq」时）
- 微信若做数据校验/云端覆盖，可能把修改还原

## 文件

| 文件 | 作用 |
|---|---|
| `app.py` | Tkinter 界面 + 业务流程 |
| `wxdb.py` | SQLCipher 解密/加密/备份/替换核心 |
| `selftest.py` | 沙箱自测（不动真实数据） |
| `config.json` | 数据目录、密钥、上次账号 |
| `work\` | 解密后的明文工作副本 |
| `backups\` | 每次写回前的备份 |
| `app.log` | 运行日志（出问题先看这个） |

## 自测

```
python selftest.py
```
会在 `selftest\` 下复制一份库，跑完「解密→改→整理→加密→备份→覆盖→回读」再删掉，不碰真实数据。
