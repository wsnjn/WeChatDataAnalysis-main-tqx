# 交接总文档（换电脑 / 新会话必读）

> 仓库：`https://github.com/wsnjn/WeChatDataAnalysis-main-tqx.git`（分支 `main`）
> 项目根：`D:\WeChatDataAnalysis-main`（新电脑克隆后路径可不同）
> 最后更新：**2026-12-17**
> 本轮结束时仓库状态：见文末「仓库状态」

---

## 0. 新电脑 5 步上手

```powershell
# 1) 克隆
git clone https://github.com/wsnjn/WeChatDataAnalysis-main-tqx.git D:\WeChatDataAnalysis-main
cd D:\WeChatDataAnalysis-main

# 2) 装依赖（看 README.md / 部署说明.md）
#    Python: uv   Node: pnpm（frontend、desktop）

# 3) 恢复桌面快捷方式
powershell -ExecutionPolicy Bypass -File handoff\install-shortcuts.ps1

# 4) 启动后端（开发用）
$env:WECHAT_TOOL_PORT='10392'
uv run --no-sync main.py

# 5) 启动前端与窗口
pnpm --dir frontend dev          # http://127.0.0.1:3000
# desktop: electron.exe .   （ELECTRON_START_URL=http://127.0.0.1:3000/chat）
```

然后把 `handoff/START-HERE-PROMPT.md` 里的「题词」粘贴给 AI，即可无缝接手。

---

## 1. 我们做了什么（时间线）

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 微信 4.x 数据库解密 / 写回（SQLCipher-4，4096 页，reserve 80，PBKDF2-SHA512 256000） | ✅ 稳定 |
| 2 | 真实消息编辑：文本写入 / 改时间 / 克隆 / 清空 | ✅ 稳定 |
| 3 | AI 生成聊天记录（9 个月跨度、批量、媒体比例） | ✅ 文字/通话稳定 |
| 4 | 媒体库（表情 / 通话 / 图片池） | ✅ 基本可用 |
| 5 | **图片插入攻坚（最久，见 §2）** | ✅ 打通，规则见下 |
| 6 | 图片库页面 `/images` + 侧栏入口 | ✅ |
| 7 | 聊天输入框 🖼 😊 📞 三个图标 + 弹窗选图 / 表情 / 通话 | ✅ |
| 8 | 待写入队列 + 一键写入 | ✅ 已实现，待验收 |
| 9 | 表情库按会话收口（应为 35 个） | ⚠️ 范围过滤未生效 |
| 10 | **自建 Web 编辑器 wxedit（D:\weflow\wxedit）** | ✅ 独立工具，已打包进 `handoff/wxedit/` |
| 11 | **图片显示规则查清**（缩略图完整性、md5、field3、索引） | ✅ 见 §2 |
| 12 | **表情 / 通话 XML 补全** | ✅ 已写脚本 |
| 13 | **干扰源定位**（WeChatDataAnalysis 自启 + 微信自启） | ✅ 已处理 |

### 本轮新增的关键发现（2026-12 上旬）

1. **图片能不能显示，最终判据是缩略图**：`_t.dat` 解密后必须是完整 JPEG（`FF D8 FF` 开头、`FF D9` 结尾）。扫描账号：可用 30 张，损坏 137 张。
2. **文件必须放在消息所在年月的目录**：`msg\attach\<md5(会话)>\<YYYY-MM>\Img\`，放错月份微信找不到。
3. **XML 的 `md5` 必须等于文件内容的 md5**，`length` 等于真实字节数（否则部分客户端不显示）。
4. **表情消息缺字段会显示异常**：需要 `<emoji md5 type len width height fromusername tousername productid androidmd5 androidlen/>`。
5. **通话消息缺字段会显示异常**：需要完整 `<voipmsg>`（msg/room_type/red_dot/roomid/roomkey/inviteid/msg_type/timestamp/identity/duration/inviteid64）。
6. **`message_resource` 里只有 Info 行、没有 Detail 行** → 工具读 size=0 → 报“源图片没有本地文件（索引 size=0）”。必须补 `131073`/`262145` 两行、`status=1`、`size=真实值`。
7. **干扰源**：`WeChatDataAnalysis` 的 Nuxt dev server（node + esbuild）常驻，后端按需拉起；微信的 `Weixin.exe -autorun` 自启。二者在运行时会**重写整个账号库**，把我们的修改覆盖掉（曾出现 3203→277 条、苏小被清空、131 张独立变体被还原成 2 张）。
   - 已删除 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\Weixin`（原值备份在 `D:\weflow\backup_reg\weixin_autorun.txt`）
   - 改库期间必须：退出微信 + 结束 node/esbuild + 结束 WeChatDataAnalysis 的 python + 结束 `wechatdb_broker.exe`

---

## 2. 图片插入为什么能成功（核心认知，务必记牢）

权威依据：`D:\weflow\wxedit\微信图片存储与跨会话发送.md`（**先读它**）
另见：`D:\weflow\wxedit\微信数据库修改规则.md`

### 2.1 四层结构，缺一即空白

```
① 消息行   message_0.db → Msg_<md5(会话 wxid)>，local_type=3
           WCDB_CT_message_content 必须与内容匹配：明文=0，zstd（28 b5 2f fd）=4
② 载荷     message_content（XML）里的 md5 / length / aeskey 必须与文件真实一致
③ 图片文件 msg\attach\<md5(会话)>\<YYYY-MM>\Img\<文件名>.dat（+ _t 缩略图 / _h 高清）
④ 资源索引 message_resource.db → MessageResourceInfo + MessageResourceDetail
           type：131073 中图 / 262145 缩略图 / 65537 高清
           status 必须=1，size 必须=真实字节数
```

### 2.2 图片显示的五个硬条件

| # | 条件 | 说明 |
|---|---|---|
| ① | `WCDB_CT_message_content` 与内容匹配 | 明文 XML → `0`；zstd 字节流 → `4` |
| ② | XML `md5` == 解密后图片字节 md5 | `originsourcemd5` 同步 |
| ③ | `packed_info_data` 的 protobuf **field3** == 图片文件名 | `08 <sender> 10 <recv> 1a <len> '" ' + <名字>` |
| ④ | 文件存在且索引 `status=1`、`size` 真实 | 文件要在**消息所在年月**目录 |
| ⑤ | **缩略图 `_t.dat` 是完整 JPEG**（`FF D8 FF`…`FF D9`） | 缩略图坏了 → 选图器灰块、气泡空白 |

### 2.3 已经验证成功的链路

- 同会话克隆（改时间/换发送方）：✅
- 跨会话克隆（从 `_六_六_` → 苏智垚/小汐）：✅（桌面端 + 手机都能看）
- App 预览：✅（需 md5 命名副本）
- 让微信自己从 CDN 下载：✅（只放载荷、不放本地文件；苏小曾靠这条显示）
- 新会话（微信还不认识的空会话）：⚠️ 有被微信清表的风险

---

## 3. 代码地图

### 3.1 WeChatDataAnalysis（`D:\WeChatDataAnalysis-main`）

后端 `src/wechat_decrypt_tool/`：

| 文件 | 作用 |
|---|---|
| `wechat_db_write.py` | 解密/写入核心：`decrypt_db`、`encrypt_db`、`install_db`、`clone_image_message`、`send_text_message`、`packed_info`、`_ensure_wechat_closed` |
| `image_library.py` | 图片库索引、预览、导入、prune |
| `cloneable_index.py` | 可克隆图片清单 |
| `media_library.py` | 素材库（表情/图片池/通话） |
| `ai_agent.py` | AI 生成聊天记录 |
| `routers/images.py` | 图片/媒体接口 |
| `routers/chat_edit.py` | 消息编辑接口 |
| `media_helpers.py` | `.dat` 解密（V2：AES-ECB + XOR） |

前端 `frontend/`：`pages/chat.vue`、`pages/images.vue`、`pages/ai.vue`、`components/chat/ConversationPane.vue`、`stores/chatAccounts.js`。

### 3.2 wxedit（`D:\weflow\wxedit`，已打包到 `handoff/wxedit/`）

| 文件 | 作用 |
|---|---|
| `server.py` | 网页服务 + 全部 API（端口 8777） |
| `wxdb.py` | 解密/加密/WAL 合并/备份/安装 |
| `library.py` | 素材库 + `.dat` 解密/加密 |
| `app.py` | 旧版 Tkinter 界面（回滚按钮已删） |
| `library.py` / `rebuild_libraries.py` | 图片库 + 表情包库重建 |
| `normalize_duorou_images.py` | 图片消息规范化（md5/length/CT/field3/索引） |
| `fix_images_by_thumb.py` | 按“缩略图完好”重指图片 |
| `fix_emoji_call.py` | 补全表情/通话 XML |
| `fix_index_sizes.py` | 全账号补齐索引 size |
| `rebuild_chat_images.py` | 会话被清空后按现有文件重建图片消息 |
| `make_image_variants.py` | 用可用缩略图生成不同图片变体（减少重复） |
| `config.json` | 账号/密钥/路径（**不进仓库**，见 config.example.json） |

---

## 4. 接口速查（写库前先 `/api/chat/edit/preflight`）

| 接口 | 方法 | 用途 |
|---|---|---|
| `/api/health` | GET | 健康检查 |
| `/api/chat/sessions` | GET | 会话列表 |
| `/api/chat/edit/preflight` | GET | 写前预检（微信是否退出） |
| `/api/chat/edit/send` | POST | 写文本 |
| `/api/images/message/write` | POST | 写图片/表情/通话 |
| `/api/images/list` | GET | 图片库 |
| `/api/ai/media/items` | GET | 素材列表 |

wxedit 自己的接口（8777）：`/api/state`、`/api/chat`、`/api/insert`、`/api/avatar`、`/api/emoji`、`/api/detect`、`/api/test-key`、`/api/derive-imgkey`、`/api/extract-dbkey`。

---

## 5. 接下来要做什么（按优先级）

### 任务 1 表情库 = 会话实际用过的 35 个
`media_library.build_library` 先算 `allowed = {47 类消息 md5}`（范围会话），循环内 `if kind=="sticker" and md5 not in allowed: continue`；保留「本机 Persist 有文件」校验。验收：`/api/ai/media/items?kind=sticker` 返回 35。

### 任务 2 素材库图片池按会话收口
同样用 allowed 过滤（或只扫 `library_scope.chat`）。

### 任务 3 图片预览补齐
3 张无 `.dat` 的图：方案 A 在微信里点开/重发触发下载；方案 B 从 `cache\<年月>\Message\<hash>\Bubble\<id>_<ct>_b.dat` 解出 JPEG 补预览。

### 任务 4 图片库页面标注「可克隆 / 仅预览」+「只看可发送」

### 任务 5 待写入队列验收（`localStorage['wda:pending-writes']`）

### 任务 6 表情面板接库（😊 走 `/api/ai/media/items`）

### 任务 7 避免重复图片
可用缩略图只有 30 张，54 条消息会循环复用。
- `make_image_variants.py` 可用现有缩略图生成变体（但被微信重写会还原）；
- 更根本：修好 137 张坏缩略图。

---

## 6. 踩坑清单（别再犯）

1. 凭空造 `.dat`、拼载荷（改 md5/aeskey）→ 微信空白/已过期；
2. 只复制主图、不写索引或 status=2 → 空白；
3. 文件名当 md5 用 → 找不到（微信用 `<id>_<ct>`，或 packed_info.field3）；
4. 不杀 broker/不停后端 → WinError 5 锁文件；
5. 发过的表情又进库 → 用 `server_id` 区间排除（1.79e18–2.1e18）；
6. 新会话（空表）写图 → 微信启动可能清表；
7. 用 localStorage 取账号 → 页面显示 0 张（要用 `chatAccounts` store）；
8. 改后端代码不重启 → 跑旧代码；
9. `_t.dat` 是缩略图，预览接口要跳过；
10. resource 目录是解密缓存，会混入无关图，别当素材库；
11. **文件放错月份目录** → 微信找不到；
12. **缩略图坏** → 选图器灰块、气泡空白；
13. **`message_resource` 缺 Detail 行** → 工具报“索引 size=0”；
14. **WeChatDataAnalysis / 微信在跑时改库** → 被覆盖（回滚、变少、变重复）。

---

## 7. 本机实测参数（换机后密钥可能变，以工具重新提取为准）

| 项 | 值 |
|---|---|
| 主账号 | `wxid_a4gwmrninstg22`（目录 `wxid_a4gwmrninstg22_e12f`） |
| `_六_六_` | `wxid_tgz58hoa8ggp22` |
| 多肉 | `wxid_cbfswpuif47p12` |
| 苏小 | `wxid_mneln9w9075322` |
| 图片密钥 | aes `f38219834c241606`，xor `0x56` |
| XML aeskey | `66333832313938333463323431363036` |
| 图片消息 type | 131073 中图 / 262145 缩略 / 65537 高清 |
| 数据库密钥 | 见 `config.json` / `output/account_keys.json`（换机需重新提取） |

---

## 8. 仓库状态（本轮结束）

- 仓库：`wsnjn/WeChatDataAnalysis-main-tqx`（main 分支）
- 本轮把 `handoff/wxedit/`（自建编辑器核心代码，约 577 KB）新增进来
- `handoff/shortcuts/` 已包含当前桌面全部 14 个快捷方式
- `install-shortcuts.ps1` 会同时恢复「微信数据分析工具」「微信编辑器(网页版)」两个快捷方式
- 另一仓库 `hicccc77/WeFlow`（`D:\weflow`）与上游有差异：本地领先 10 个提交、落后 12 个提交（上游已到 v1.5.0），本轮未改动它


---

## 9. 软件备份（GitHub Release，2026-12-18）

三个软件的当前版本（解压即用）：

| 软件 | 版本 | 压缩包 | 大小 |
|---|---|---|---|
| 艾可云 (VPN) | 4.1.8 | `aikeyun-4.1.8.zip` | 70.8 MB |
| Google Chrome | 158.0.8127.109 | `Chrome-158.0.8127.109.zip` | 247.5 MB |
| DeepSeek Harness | 0.2.0-rc.2 | `DeepSeekHarness-0.2.0-rc.2.zip` | 370.9 MB |

- Release tag：`apps-backup-2026-12-18`（仓库内附件，不是 git 文件 —— 因为单文件 >100MB 无法进仓库）
- 本地原件：`D:\weflow\_apps_backup\`
- 一键恢复：`handoff\restore-apps.cmd`（提示输入 GitHub token 后下载并解压）
- 压缩包文件结构：艾可云 = 艾可云\ ；Chrome = Application\ ；DeepSeek Harness = DeepSeek Harness\
- 注意：私有仓库附件需要 token；如果新电脑还没装 VPN/Chrome，建议同时把 zip 拷 U 盘 / 网盘备份。
