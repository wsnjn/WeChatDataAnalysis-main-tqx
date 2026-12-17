# 新会话「题词」（直接整段粘贴给新 AI）

```
你接手的是一个微信数据分析 + 数据库编辑项目。请先做三件事：

【第一步】确认真实环境
仓库：https://github.com/wsnjn/WeChatDataAnalysis-main-tqx.git
请在 D 盘克隆/更新：git clone 或 git pull（项目根一般 D:\WeChatDataAnalysis-main）

【第二步】按顺序读这些文件（都在仓库里，别跳过）
1) handoff/HANDOFF.md                          —— 总交接文档（我们做了什么/知道什么/要干什么）
2) handoff/wxedit/微信图片存储与跨会话发送.md      —— 图片写入权威依据
3) handoff/wxedit/微信数据库修改规则.md            —— 改库铁律
4) README.md、部署说明.md                        —— 启动方式

【第三步】读完后先回答我三句话，再开始干活：
  1) 我们之前做了什么
  2) 我们现在知道什么（尤其图片显示的五条硬条件）
  3) 接下来要干什么（HANDOFF.md §5 的任务清单）

环境与约束（务必遵守）：
- 后端：uv run --no-sync main.py（WECHAT_TOOL_PORT=10392）
- 前端：pnpm --dir frontend dev（http://127.0.0.1:3000）
- 微信数据：D:\xwechat_files\<账号目录>\
- 写库前必须先退出微信 + 结束 wechatdb_broker.exe + 停止占用库的后端
- WeChatDataAnalysis 的 Nuxt dev server（node/esbuild）常驻会重写库，改库期间也要停掉
- 不要在改库期间开微信或登录微信（会覆盖本机修改）

必须遵守的规则（已验证，别再踩）：
1. 图片消息 = 消息行 + 载荷 + 文件 + 资源索引，缺一即不显示；
2. WCDB_CT_message_content 必须与内容匹配（明文=0，zstd=4）；
3. XML md5 / length 必须等于文件真实 md5 / 字节数；
4. packed_info_data 的 protobuf field3 必须等于图片文件名；
5. 文件必须放在 msg\attach\<md5(会话)>\<消息所在年月>\Img\ 且索引 status=1、size 真实；
6. 缩略图 _t.dat 必须是完整 JPEG（FFD8…FFD9），否则微信不画；
7. 表情 / 通话 XML 缺字段会显示异常，需补全字段；
8. 消息唯一键 server_id 不能为 0（手机迁移会丢）；
9. 写回用原 salt 重新加密，REINDEX + VACUUM 后 integrity_check。

图片显示的五条硬条件（详细说明见 HANDOFF.md §2）：
  ① CT 与内容匹配  ② md5 与文件一致  ③ packed_info field3 = 文件名
  ④ 文件在正确年月目录 + 索引 status=1/size 真实  ⑤ 缩略图是完整 JPEG

当前已知待办（HANDOFF.md §5 有步骤和验收）：
1. 表情库按会话收口（应为 35 个）；
2. 素材库图片池按会话收口；
3. 补齐 3 张无预览图片；
4. 图片库页面标注「可克隆/仅预览」；
5. 验收待写入队列；
6. 减少图片重复（可用缩略图只有 30 张，消息却很多）。

工作方式：
- 改完代码必须重启对应后端/窗口，否则跑的是旧代码；
- 数量、状态不确定时直接查库核对，不要猜；
- 每完成一步就告诉我改了什么、怎么验证的、结果如何。
```
