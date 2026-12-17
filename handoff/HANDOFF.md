# 交接总文档（换电脑 / 新会话必读）

> 仓库：`https://github.com/wsnjn/WeChatDataAnalysis-main-tqx.git`（分支 `main`）
> 项目根：`D:\WeChatDataAnalysis-main`（新电脑克隆后路径可不同，下文路径以根目录为基准）
> 最后更新：2026-11-26
> 本轮会话结束时仓库状态：main @ 22a956a（与 origin/main 同步）

---

## 0. 新电脑 5 步上手

```powershell
# 1) 克隆
git clone https://github.com/wsnjn/WeChatDataAnalysis-main-tqx.git D:\WeChatDataAnalysis-main
cd D:\WeChatDataAnalysis-main

# 2) 安装依赖（先看 README.md / 部署说明.md）
#    Python 侧（uv）、Node 侧（pnpm，frontend 与 desktop）

# 3) 启动后端（开发用）
$env:WECHAT_TOOL_PORT='10392'
uv run --no-sync main.py

# 4) 启动前端（已内置在仓库的 pnpm 脚本）
pnpm --dir frontend dev        # http://127.0.0.1:3000

# 5) 启动窗口（桌面快捷方式可一键）
#    或在 desktop 目录：electron.exe .   （ELECTRON_START_URL=http://127.0.0.1:3000/chat）
```

然后用 `handoff/START-HERE-PROMPT.md` 里的「题词」发给 AI，即可无缝接手。

---

## 1. 我们做了什么（按时间线）

| 阶段 | 内容 | 结果 |
|---|---|---|
| 1 | WeChat 4.x 数据库解密、写回（SQLCipher-4） | ✅ 稳定 |
| 2 | 真实消息编辑：文本写入/改时间/克隆/清空/回滚 | ✅ 稳定 |
| 3 | AI 生成聊天记录（9 个月跨度、批量、媒体比例） | ✅ 文字/通话稳定 |
| 4 | 媒体库（表情/通话/图片池） | ✅ 基本可用 |
| 5 | **图片插入攻坚（最久）** | ✅ 最终打通（见 §2） |
| 6 | 图片库页面 `/images` + 侧栏入口 | ✅ 已上线（索引口径仍在收口） |
| 7 | 聊天输入框 🖼 😊 📞 三个图标 + 弹窗选图 | ✅ 图片可用 |
| 8 | 待写入队列 + 一键写入 | ✅ 已实现（待验收） |
| 9 | 表情库清洗、去重、删除、会话范围 | ⚠️ 部分生效（见 §5 任务） |
| 10 | 数据清理与重新解密流程 | ✅ 已跑通多次 |

---

## 2. 图片插入为什么能成功（核心认知，务必记牢）

权威依据：`D:\weflow\wxedit\微信图片存储与跨会话发送.md`（**先读它**）。

### 2.1 三层结构，缺一即空白
```
① 消息行   message_0.db → Msg_<md5(会话wxid)> ，local_type=3，message_content 原样
② 图片文件 msg\attach\<md5(会话)>\<YYYY-MM>\Img\<local_id>_<create_time>.dat（+ _t / _h）
③ 资源索引 message_resource.db → MessageResourceInfo + MessageResourceDetail
   type：131073 中图 / 262145 缩略图 / 65537 高清
   status 必须 = 1（2 = 空白），size 必须是真实字节数
```

### 2.2 七条铁律
1. **载荷原样克隆**：`message_content` 一个字节都不改（md5/aeskey/filekey/cdn 描述符都别动）；
2. **文件双命名**：`<local_id>_<create_time>.dat`（微信用）+ `<md5>.dat`（本工具 App 预览用）；
3. **索引 status=1、size=真实**（这是空白的第一号原因）；
4. **写前退微信** + 杀 `wechatdb_broker.exe` + 停占用库的后端（否则 WinError 5 锁文件）；
5. **建库排除自造消息**：`server_id ∈ [1.79e18, 2.1e18)` 是本工具写入的，不进素材库（防回灌）；
6. **库 = 指定会话的媒体镜像**（当前 `_六_六_` = `wxid_tgz58hoa8ggp22`）：会话删了，库跟着删；
7. **凭空生成的 .dat 微信不认**（永远“已过期”）——只能来自真实消息，或让微信自己下载。

### 2.3 已经验证成功的链路
- 同会话克隆（改时间/换发送方）：✅
- 跨会话克隆（从 `_六_六_` → 苏智垚/小汐）：✅（微信桌面端 + 手机都能看）
- App 预览：✅（需要 md5 命名副本，已写入 clone 代码）
- 新会话（微信还不认识的空会话）：⚠️ 有被微信清表的风险，优先往已有消息的会话写

---

## 3. 代码地图（关键文件）

### 后端 `src/wechat_decrypt_tool/`
| 文件 | 作用 |
|---|---|
| `wechat_db_write.py` | 解密/写入核心：`decrypt_db`、`encrypt_db`、`install_db`、`verify_all_pages`、`_ensure_wechat_closed`、`_release_native_core`、`clone_image_message`、`send_text_message`、`append_text_messages`、`apply_edits`、`clear_chat`、`_ensure_chat_table`、`copy_media_assets` |
| `image_library.py` | 图片库索引（md5 聚合、备注/分组/标签/收藏）、预览补齐、导入、prune |
| `cloneable_index.py` | 可克隆图片清单（消息行 + resource size） |
| `media_library.py` | 素材库（表情/图片池/通话）、合成消息过滤、删除 |
| `ai_agent.py` | AI 生成聊天记录（bulk/plan、时间铺排、媒体比例） |
| `routers/images.py` | 图片库与媒体写入接口（list/rebuild/meta/preview/import/prune/cloneable/message/write/replace） |
| `routers/ai.py` | AI 生成与素材库接口 |
| `routers/chat_edit.py` | 消息编辑接口（preflight/apply/send/clone/backups/rollback/clear） |
| `routers/chat_media.py` | 聊天媒体读取（图片/表情/语音预览） |
| `media_helpers.py` | 媒体解密（V2 .dat：AES-ECB + XOR）、按 md5 解析文件 |

### 前端 `frontend/`
| 文件 | 作用 |
|---|---|
| `pages/chat.vue` + `components/chat/ConversationPane.vue` | 聊天窗口；输入框下方 🖼 😊 📞 图标、弹窗选素材、**待写入队列 + 一键写入** |
| `pages/images.vue` | 图片库页面（收藏/标签/分组/导入/清理/预览） |
| `pages/ai.vue` | AI 生成页 |
| `composables/useApi.js` | 接口封装（imageLibraryList / imageCloneable / imageWriteMessage / aiMediaItems / aiMediaDelete 等） |
| `stores/chatAccounts.js` | 当前账号选择（页面取账号必须用这个 store，别用 localStorage） |
| `assets/css/tailwind.css` | 弹窗/队列/媒体面板样式（不在此组件 scoped 内） |
| `components/SidebarRail.vue` | 左侧栏（已加「图片库」入口） |

### 数据与配置
| 路径 | 说明 |
|---|---|
| `D:\xwechat_files\<账号目录>\` | 微信原始数据（数据源，别乱删） |
| `output\databases\<账号>\` | 解密出来的库；`resource\` 是解密图片缓存 |
| `output\account_keys.json` | 数据库密钥 + 图片密钥（aes/xor） |
| `output\image_library.json` / `image_meta.json` | 图片库索引 / 备注标签收藏 |
| `output\media_library.json` / `media_meta.json` | 素材库（表情/图片池/通话） |
| `output\library_scope.json` / `sticker_scope.json` | 库的会话范围配置 |
| `output\wechat_edit_backups\<账号>\` | 写库前自动备份 |
| `output\logs\YYYY\MM\DD\` | 运行日志 |

---

## 4. 接口速查（写库前都先 `/api/chat/edit/preflight`）

| 接口 | 方法 | 用途 |
|---|---|---|
| `/api/health` | GET | 健康检查 |
| `/api/chat/sessions` | GET | 会话列表（`account` 参数） |
| `/api/chat/messages` | GET | 会话消息 |
| `/api/chat/edit/preflight` | GET | 写前预检（微信是否退出） |
| `/api/chat/edit/send` | POST | 写文本 |
| `/api/chat/edit/apply` | POST | 改内容/时间 |
| `/api/chat/edit/clone` | POST | 克隆消息 |
| `/api/chat/edit/clear` | POST | 清空会话 |
| `/api/images/message/write` | POST | 写图片/表情/通话（`action=send/replace`，`kind=text/image/sticker/call`，image 支持 `src_chat + src_local_id` 走克隆） |
| `/api/images/message/replace` | POST | 换图 |
| `/api/images/list` | GET | 图片库（tags/group/favorite/keyword） |
| `/api/images/rebuild` | POST | 重建图片库 |
| `/api/images/meta` | POST | 备注/分组/标签/收藏 |
| `/api/images/preview` | GET | 图片预览（解密 .dat） |
| `/api/images/import` | POST | 本地文件夹导入 |
| `/api/images/prune` | POST | 清理无文件条目 |
| `/api/images/cloneable` | GET | 可跨会话克隆的图片 |
| `/api/ai/media/rebuild` | POST | 重建素材库 |
| `/api/ai/media/items` | GET | 素材列表（kind=sticker/image/call） |
| `/api/ai/media/item` | DELETE | 删除素材条目 |
| `/api/ai/bulk` | POST | 批量生成生成聊天记录 |

---

## 5. 接下来要做什么（按优先级，含步骤与验收）

### 任务 1（最高）表情库 = `_六_六_` 会话实际用过的 35 个
- 现状：面板/库 52 条 / 41 个（应为 35）；范围过滤没生效。
- 做法：打开 `media_library.py` 的 `build_library` 行循环（`for row in candidates:`），先算 `allowed = {47 类消息 md5}`（范围会话），循环内 `if kind=="sticker" and md5 not in allowed: continue`；保留「本机 Persist 有文件」校验。
- 验收：`/api/ai/media/items?kind=sticker` 返回 35。

### 任务 2 素材库图片池按会话收口
- 现状 127 条（全账号）；同任务 1 的 allowed 过滤（或只扫 `library_scope.chat`）。
- 验收：≈ `_六_六_` 图片消息数。

### 任务 3 图片预览补齐
- 现状：图片库 7 张里 4 张有预览；3 张微信本地没 `.dat`。
- 方案 A：微信点开/重发 → 触发下载 → 重建。
- 方案 B：从 `cache\<YYYY-MM>\Message\<会话hash>\Bubble\<id>_<ct>_b.dat` 解出 JPEG 补位（仅用于预览）。

### 任务 4 图片库页面标注「可克隆 / 仅预览」
- `images.vue` 卡片加标签 + 「只看可发送」筛选（接口已返回 `cloneable`）。

### 任务 5 待写入队列验收
- 文字/图片/表情/通话入队 → 展开可删 → 一键写入（只退一次微信）→ 自动刷新。
- 队列键：`localStorage['wda:pending-writes']`。

### 任务 6 实时横幅
- 已精简为一行 + 可关；根因 WCDB 实时库未连上（快照模式不影响读写）。

### 任务 7 表情面板接库
- 😊 已走 `/api/ai/media/items`，待任务 1 后自然只剩 35。

---

## 6. 踩坑清单（别再犯）

1. 凭空造 .dat、拼载荷（改 md5/aeskey）→ 微信空白/已过期；
2. 只复制主图、不写索引或 status=2 → 空白；
3. 文件名当 md5 用 → 找不到（微信用 `<id>_<ct>`）；
4. 不杀 broker/不停后端 → session.db WinError 5；
5. 发过的表情又进库（自造消息无过滤）→ 用 server_id 区间排除；
6. 新会话（空表）写图 → 微信启动可能清表；
7. 用 localStorage 取账号 → 页面显示 0 张（要用 `chatAccounts` store）；
8. 改后端代码不重启 → 跑旧代码（曾因此丢图）；
9. `_t.dat` 是缩略图，预览接口要跳过；
10. resource 目录是解密缓存，会混入大量无关图，别把它当素材库。

---

## 7. 本机实测参数（换机后密钥可能变，以工具里重新提取为准）

| 项 | 值 |
|---|---|
| 主账号 | `wxid_a4gwmrninstg22`（目录 `wxid_a4gwmrninstg22_e12f`） |
| 会话 `_六_六_` | `wxid_tgz58hoa8ggp22`（attach 目录 hash `39ca7228be86696ddbeccd2d08e6aa74`） |
| 图片密钥 | aes `f38219834c241606`，xor `0x56` |
| XML aeskey | `66333832313938333463323431363036` |
| 图片消息 type | 131073 中图 / 262145 缩略图 / 65537 高清 |
| 资料参考 | `D:\weflow\wxedit\微信图片存储与跨会话发送.md` |
