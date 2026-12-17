# 新会话「题词」（直接粘贴给 AI）

```
你接手的是一个微信数据分析工具项目，仓库已克隆到本机：
https://github.com/wsnjn/WeChatDataAnalysis-main-tqx.git
项目根目录：D:\WeChatDataAnalysis-main（如路径不同请先确认）

请先读这两个文件（按顺序）：
1) handoff/HANDOFF.md          —— 我们做了什么、知道了什么、要干什么（总文档）
2) D:\weflow\wxedit\微信图片存储与跨会话发送.md —— 图片写入的权威依据（务必先读）

然后按下面的状态与任务继续，不要重新发明：

【环境】
- FastAPI 后端：uv run --no-sync main.py（WECHAT_TOOL_PORT=10392）
- 前端：pnpm --dir frontend dev（http://127.0.0.1:3000）
- 窗口：desktop 目录用 electron.exe . 启动（ELECTRON_START_URL=http://127.0.0.1:3000/chat）
- 微信数据：D:\xwechat_files\<账号目录>\
- 当前账号：wxid_a4gwmrninstg22（目录 wxid_a4gwmrninstg22_e12f）
- 目标会话：_六_六_ = wxid_tgz58hoa8ggp22

【已在上一台电脑验证成功的结论 —— 必须遵守的 7 条铁律】
1. 图片消息 = 消息行 + 文件 + message_resource 索引，缺一即空白；
2. message_content 必须原样克隆（md5/aeskey/filekey/cdn 描述符一个字节不改）；
3. 文件双命名：<local_id>_<create_time>.dat（微信）+ <md5>.dat（App 预览）；
4. 索引 MessageResourceDetail 必须 status=1 且 size=真实字节数（status=2 必空白）；
5. 写库前退出微信 + 杀 wechatdb_broker.exe + 停占用库的后端；
6. 建库时排除本工具写入的消息（server_id 在 1.79e18–2.1e18）；
7. 图片库/表情库 = 指定会话（_六_六_）的媒体镜像：会话删了，库跟着删。

【当前进度】
- 图片插入已打通（跨会话克隆成功，微信桌面端+手机都能显示）；
- 图片库页面 /images 已上线（侧栏入口已有），聊天输入框下方有 🖼 😊 📞 图标；
- 待写入队列 + 一键写入已实现，待验收；
- 表情库数量不对（现 52 条/41 个，应为 35 个），范围过滤还没真正生效；
- 素材库图片池 127 条，仍全账号，需要按会话收口；
- 图片库 7 张里 3 张无预览（微信没下载 .dat）。

【马上要做】
1. 修 media_library.build_library：表情/图片池只收 _六_六_ 会话里实际出现过的（35 个表情）；
2. 图片池按会话收口；
3. 图片库页面标注「可克隆/仅预览」；
4. 验收待写入队列。

工作方式要求：
- 改完代码必须重启对应后端/窗口，否则跑的是旧代码；
- 写库前一定先 /api/chat/edit/preflight；
- 千万不要凭空造 .dat 或改载荷字段（已验证会导致“图片已过期”）；
- 数量/预览不确定时，直接查库核对再回答，不要猜。
```

---

## 换机操作清单（人工）

1. `git clone https://github.com/wsnjn/WeChatDataAnalysis-main-tqx.git D:\WeChatDataAnalysis-main`
2. 看 `README.md` + `部署说明.md` 装依赖（Python uv / Node pnpm）
3. 微信登录本机 → 工具里重新提取数据库密钥 → 解密 → 解密图片
4. 用上面「题词」开新会话
5. 桌面快捷方式：运行 `handoff/install-shortcuts.ps1`（或直接复制 `handoff/shortcuts/*.lnk` 到桌面后按本机路径改目标）
