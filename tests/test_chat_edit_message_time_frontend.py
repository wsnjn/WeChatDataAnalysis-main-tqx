import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestChatEditSurfaceFrontend(unittest.TestCase):
    def test_only_text_messages_expose_the_single_modify_text_action(self):
        overlays = (ROOT / "frontend" / "components" / "chat" / "ChatOverlays.vue").read_text(
            encoding="utf-8"
        )

        self.assertEqual(overlays.count("修改文字"), 1)
        self.assertIn('v-if="isLikelyTextMessage(contextMenu.message)"', overlays)
        self.assertIn('@click="onEditMessageClick"', overlays)
        for label in (
            "修改消息",
            "编辑源码",
            "修改时间",
            "字段编辑",
            "恢复原消息",
            "修复为我发送",
            "反转微信气泡位置",
            "检查修改状态",
        ):
            self.assertNotIn(label, overlays)

    def test_modify_text_opens_the_real_write_back_dialog(self):
        editing = (ROOT / "frontend" / "composables" / "chat" / "useChatEditing.js").read_text(
            encoding="utf-8"
        )
        overlays = (ROOT / "frontend" / "components" / "chat" / "ChatOverlays.vue").read_text(
            encoding="utf-8"
        )
        app = (ROOT / "frontend" / "app.vue").read_text(encoding="utf-8")
        dialog = (ROOT / "frontend" / "components" / "ChatEditMessageDialog.vue").read_text(
            encoding="utf-8"
        )
        composable = (ROOT / "frontend" / "composables" / "useMessageEditDialog.js").read_text(
            encoding="utf-8"
        )
        client = (ROOT / "frontend" / "composables" / "useApi.js").read_text(encoding="utf-8")
        handler = editing.split("const onEditMessageClick = () => {", 1)[1].split(
            "const onLocateQuotedMessageClick", 1
        )[0]

        # 右键「修改文字」→ 打开真实写回弹窗，而不是弹「高级版」购买引导
        self.assertIn("if (!isLikelyTextMessage(message)) return", handler)
        self.assertIn("openMessageEditDialog(message,", handler)
        self.assertLess(
            handler.index("closeContextMenu()"), handler.index("openMessageEditDialog(message,")
        )
        self.assertNotIn("openFeatureUnavailableDialog", editing)
        self.assertNotIn("useAdvancedFeaturesDialog", editing)

        self.assertIn("useState('message-edit-dialog-open', () => false)", composable)
        self.assertIn("open.value = true", composable)
        self.assertIn("open.value = false", composable)

        # 购买引导弹窗已从应用外壳移除
        self.assertIn("<ChatEditMessageDialog", app)
        self.assertNotIn("<AdvancedFeaturesDialog", app)
        self.assertNotIn("advancedFeaturesDialogOpen", app)

        # 弹窗必须走真实写回接口，并把复查结果逐项展示
        self.assertIn("api.editPreflight", dialog)
        self.assertIn("api.editApply", dialog)
        self.assertIn("confirm: true", dialog)
        self.assertIn("result.checks", dialog)
        self.assertIn("'/chat/edit/preflight'", client)
        self.assertIn("'/chat/edit/apply'", client)
        self.assertIn("'/chat/edit/backups'", client)
        self.assertIn("'/chat/edit/rollback'", client)
        self.assertNotIn("modifyTextUnavailableDialogOpen", overlays)

        for symbol in (
            "editChatMessage",
            "getChatEditStatus",
            "resetChatEditedMessage",
            "resetChatEditedSession",
            "repairChatMessageSender",
            "flipChatMessageDirection",
            "messageEditModal",
            "messageTimeModal",
            "messageFieldsModal",
        ):
            self.assertNotIn(symbol, editing)

    def test_edit_history_page_navigation_and_backend_routes_are_removed(self):
        sidebar = (ROOT / "frontend" / "components" / "SidebarRail.vue").read_text(encoding="utf-8")
        app = (ROOT / "frontend" / "app.vue").read_text(encoding="utf-8")
        client = (ROOT / "frontend" / "composables" / "useApi.js").read_text(encoding="utf-8")
        backend = (ROOT / "src" / "wechat_decrypt_tool" / "routers" / "chat.py").read_text(
            encoding="utf-8"
        )

        self.assertFalse((ROOT / "frontend" / "pages" / "edits" / "[[username]].vue").exists())
        for source in (sidebar, app):
            self.assertNotIn("/edits", source)
        self.assertNotIn("goEdits", sidebar)
        self.assertNotIn("isEditsRoute", sidebar)
        self.assertNotIn("编辑记录", sidebar)
        self.assertNotIn("修改记录", sidebar)

        for route in (
            "/api/chat/messages/edit",
            "/api/chat/edits/sessions",
            "/api/chat/edits/messages",
            "/api/chat/edits/message_status",
            "/api/chat/messages/repair_sender",
            "/api/chat/messages/flip_direction",
            "/api/chat/edits/reset_message",
            "/api/chat/edits/reset_session",
        ):
            self.assertNotIn(route, backend)
            self.assertNotIn(route.removeprefix("/api"), client)

        for route in (
            "/chat/messages/add_text",
            "/chat/messages/add_image",
            "/chat/messages/add_file",
        ):
            self.assertNotIn(route, client)

    def test_edit_only_backend_helpers_are_removed_but_read_compatibility_remains(self):
        backend = (ROOT / "src" / "wechat_decrypt_tool" / "routers" / "chat.py").read_text(
            encoding="utf-8"
        )
        native_realtime = (
            ROOT / "src" / "wechat_decrypt_tool" / "native_core_realtime.py"
        ).read_text(encoding="utf-8")
        native_client = (
            ROOT / "src" / "wechat_decrypt_tool" / "native_core_client.py"
        ).read_text(encoding="utf-8")
        development_lease = (
            ROOT / "src" / "wechat_decrypt_tool" / "native_core_dev_lease.py"
        ).read_text(encoding="utf-8")
        realtime_api = (ROOT / "src" / "wechat_decrypt_tool" / "wcdb_realtime.py").read_text(
            encoding="utf-8"
        )
        smoke_tool = (ROOT / "tools" / "smoke_native_core_real_database.py").read_text(
            encoding="utf-8"
        )

        for symbol in (
            "update_message as _wcdb_update_message",
            "def _sql_literal",
            "def _normalize_edit_value",
            "def _is_safe_edit_column",
            "def _pb_read_varint",
            "def _pb_write_varint",
            "def _swap_packed_info_from_to",
            "def _table_info_columns",
            "def _has_column",
            "def _lookup_output_my_rowid",
            "def _lookup_output_username_by_rowid",
            "def _select_output_message_row",
            "def _build_wcdb_update_sql",
            "def _build_sqlite_update_sql",
        ):
            self.assertNotIn(symbol, backend)

        self.assertFalse((ROOT / "src" / "wechat_decrypt_tool" / "chat_edit_store.py").exists())
        self.assertFalse((ROOT / "tests" / "test_chat_edit_store.py").exists())
        self.assertNotIn("chat_edit_store", backend)
        self.assertNotIn("removed_edit_count", backend)
        for source in (native_realtime, realtime_api):
            self.assertNotIn("def update_message(", source)
            self.assertNotIn("def delete_message(", source)
        self.assertNotIn("def _execute(", native_realtime)
        self.assertNotIn("_WRITE_PREFIXES", native_realtime)
        self.assertNotIn("NativeCoreRealtimeWriteRequired", native_realtime)
        self.assertIn('raise NativeCoreRealtimeError("Native-core raw SQL is read-only.")', native_realtime)
        for symbol in (
            "DATABASE_WRITE",
            "READ_WRITE",
            "execute_dml",
            "wce_database_execute_dml",
            "_WceDatabaseExecuteOptions",
        ):
            self.assertNotIn(symbol, native_client)
        self.assertNotIn("DATABASE_WRITE", development_lease)
        self.assertNotIn("--write-copy", smoke_tool)
        self.assertNotIn("execute_dml", smoke_tool)

        self.assertIn('@router.get("/api/chat/messages/raw"', backend)
        self.assertIn("def _normalize_table_name_case", backend)
        self.assertIn("def _resolve_db_storage_message_paths", backend)


class TestMessageWriteBackBackend(unittest.TestCase):
    def test_write_back_module_and_routes_exist_with_safety_guards(self):
        module = (ROOT / "src" / "wechat_decrypt_tool" / "wechat_db_write.py").read_text(
            encoding="utf-8"
        )
        router = (ROOT / "src" / "wechat_decrypt_tool" / "routers" / "chat_edit.py").read_text(
            encoding="utf-8"
        )
        api = (ROOT / "src" / "wechat_decrypt_tool" / "api.py").read_text(encoding="utf-8")

        # 页级加解密 + 备份 + 复查 + 回滚都必须存在
        for symbol in (
            "def decrypt_db(",
            "def encrypt_db(",
            "def verify_all_pages(",
            "def backup_files(",
            "def install_db(",
            "def rollback_from(",
            "def verify_installed(",
            "class EditBlocked",
        ):
            self.assertIn(symbol, module)

        # 安全闸门：必须显式确认、微信必须退出、表名必须严格匹配
        self.assertIn("缺少用户确认（confirm=true），已拒绝写入。", module)
        self.assertIn("请先完全退出微信再写入。", module)
        self.assertIn('_TABLE_RE = re.compile(r"Msg_[0-9a-f]{32}")', module)
        # 逐页 HMAC（不能只验第 1 页）
        self.assertIn('digest.update(struct.pack("<I", pgno))', module)
        self.assertIn("第 {pgno}/{pages} 页 HMAC 不匹配", module)
        # WAL 回放必须按「帧自己的 salt 世代」+ commit 边界回放，并按提交页数截断
        # （曾因盲目回放把上一代过期帧盖上主库 → malformed；contact.db 则是头部 salt
        #  被 checkpoint 改写、帧仍是上一代，导致宝贵帧被整段丢弃 → never used）
        self.assertIn("active_salt = frame_salts[-1]", module)
        self.assertIn("committed.update(staged)", module)
        self.assertIn("committed_size = int(dbsize)", module)
        # 预检要真解一次并报完整性，问题在点「写入」之前暴露
        self.assertIn('info["integrity"] = integrity', module)
        self.assertIn('info["wal_frames"]', module)
        # 写明文必须同时把 WCDB 压缩标记归零，否则微信会按 zstd 解出乱码
        self.assertIn("WCDB_CT_message_content=0", module)
        self.assertIn("compress_content=NULL", module)
        self.assertIn("压缩标记仍为", module)
        # 装库前必须探锁，任何异常都要回滚
        self.assertIn("def _probe_unlocked(", module)
        self.assertIn("已自动回滚", module)

        for route in (
            '"/api/chat/edit/preflight"',
            '"/api/chat/edit/apply"',
            '"/api/chat/edit/backups"',
            '"/api/chat/edit/rollback"',
        ):
            self.assertIn(route, router)
        self.assertIn("include_router(_chat_edit_router)", api)

    def test_send_message_writes_back_two_databases(self):
        module = (ROOT / "src" / "wechat_decrypt_tool" / "wechat_db_write.py").read_text(
            encoding="utf-8"
        )
        router = (ROOT / "src" / "wechat_decrypt_tool" / "routers" / "chat_edit.py").read_text(
            encoding="utf-8"
        )
        pane = (ROOT / "frontend" / "components" / "chat" / "ConversationPane.vue").read_text(
            encoding="utf-8"
        )
        client = (ROOT / "frontend" / "composables" / "useApi.js").read_text(encoding="utf-8")

        # 后端：补录会同时写消息库与会话表，且复用同一套安全闸门
        self.assertIn("def send_text_message(", module)
        self.assertIn('as_sender: str = "me"', module)
        self.assertIn("群聊补录「对方发来的」需要指定发送者", module)
        self.assertIn("unread_count = unread_count + 1", module)
        self.assertIn("def _chat_table_for(", module)
        self.assertIn("hashlib.md5", module)
        self.assertIn("SessionTable", module)
        self.assertIn("last_msg_locald_id", module)
        self.assertIn('"/api/chat/edit/send"', router)
        self.assertIn("edit_send", router)

        # 前端：发送框不再弹购买引导，改走真实接口
        self.assertNotIn('@submit.prevent="openFeatureUnavailableDialog"', pane)
        self.assertIn("onComposerSubmit", pane)
        self.assertIn("const api = useApi()", pane)
        self.assertNotIn("state.api", pane)
        self.assertIn("api.sendChatMessage", pane)
        self.assertIn("api.editPreflight", pane)
        self.assertIn("'/chat/edit/send'", client)
        # 方向必须真的传到后端（曾经这里漏了 as_sender，导致永远记成我发的）
        self.assertIn("as_sender: data.as_sender === 'peer' ? 'peer' : 'me'", client)
        self.assertIn("sender_username: data.sender_username || ''", client)
        self.assertIn("as_sender: sendAsSender.value", pane)

    def test_ai_agent_generates_and_guards(self):
        agent = (ROOT / "src" / "wechat_decrypt_tool" / "ai_agent.py").read_text(encoding="utf-8")
        router = (ROOT / "src" / "wechat_decrypt_tool" / "routers" / "ai.py").read_text(encoding="utf-8")
        client = (ROOT / "frontend" / "composables" / "useApi.js").read_text(encoding="utf-8")
        page = (ROOT / "frontend" / "pages" / "ai.vue").read_text(encoding="utf-8")
        settings = (ROOT / "frontend" / "components" / "SettingsDialog.vue").read_text(encoding="utf-8")

        # agent 三段：出方案 / 学习形象 / 执行写入
        self.assertIn("def plan_chat(", agent)
        self.assertIn("def learn_persona(", agent)
        self.assertIn("def execute_plan(", agent)
        # 只出方案不写库；写入要走既有安全入口
        self.assertIn("append_text_messages(", agent)  # 连续文本合并成一次写库
        self.assertIn("resolve_media_source(", agent)
        self.assertIn("clone_message(", agent)
        self.assertIn("def bulk_generate(", agent)
        self.assertIn("def append_text_messages(", (ROOT / "src" / "wechat_decrypt_tool" / "wechat_db_write.py").read_text(encoding="utf-8"))
        # 资金类记录硬边界
        self.assertIn("转账、红包", agent)
        self.assertIn("MEDIA_KINDS", agent)

        for route in ('"/api/ai/plan"', '"/api/ai/plan/execute"', '"/api/ai/persona/learn"'):
            self.assertIn(route, router)
        for method in ("'/ai/plan'", "'/ai/plan/execute'", "'/ai/persona/learn'"):
            self.assertIn(method, client)
        self.assertIn("生成记录", page)
        self.assertIn("aiPlanExecute", page)
        self.assertIn("学习对方风格", page)
        self.assertIn("我方角色设定", settings)
        self.assertIn("知识库", settings)

    def test_ai_page_assists_selected_chat(self):
        page = (ROOT / "frontend" / "pages" / "ai.vue").read_text(encoding="utf-8")

        # 必须是「选定会话 → AI 基于该会话回答」，不能退化成裸问答框
        self.assertIn("选择一个聊天记录", page)
        self.assertIn("listChatSessions", page)
        self.assertIn("listChatMessages", page)
        self.assertIn("buildTranscript", page)
        self.assertIn("askPreset", page)
        # 三个预设入口 + 左栏结构
        for label in ("总结这个会话", "提取待办", "起草一条回复", "搜索对话"):
            self.assertIn(label, page)
        self.assertIn("ai-side", page)
        # 仍然走线上 API
        self.assertIn("api.aiChat", page)

    def test_ai_online_api_is_wired(self):
        service = (ROOT / "src" / "wechat_decrypt_tool" / "ai_service.py").read_text(encoding="utf-8")
        router = (ROOT / "src" / "wechat_decrypt_tool" / "routers" / "ai.py").read_text(encoding="utf-8")
        api = (ROOT / "src" / "wechat_decrypt_tool" / "api.py").read_text(encoding="utf-8")
        client = (ROOT / "frontend" / "composables" / "useApi.js").read_text(encoding="utf-8")
        page = (ROOT / "frontend" / "pages" / "ai.vue").read_text(encoding="utf-8")
        settings = (ROOT / "frontend" / "components" / "SettingsDialog.vue").read_text(encoding="utf-8")
        notice = (ROOT / "frontend" / "composables" / "useNotImplementedNotice.js").read_text(encoding="utf-8")

        # 后端：OpenAI 兼容端点 + 中文错误映射 + 配置不回传 Key 明文
        self.assertIn("def chat(", service)
        self.assertIn('"/chat/completions"', service)
        self.assertIn("API Key 无效或已过期", service)
        self.assertIn('"has_key": bool(key)', service)
        self.assertIn('"/api/ai/config"', router)
        self.assertIn('"/api/ai/chat"', router)
        self.assertIn("_ai_router", api)

        # 前端：设置里能配、AI 页面能聊
        self.assertIn("'/ai/chat'", client)
        self.assertIn("api.aiChat", page)
        self.assertIn("AI 模型（线上 API）", settings)
        self.assertIn("saveAiConfig", settings)

        # 回归：@click="show" 传来的 PointerEvent 不能变成 “[object PointerEvent]”
        self.assertIn("typeof label === 'string'", notice)

    def test_clone_message_feature_and_payment_refusal(self):
        module = (ROOT / "src" / "wechat_decrypt_tool" / "wechat_db_write.py").read_text(
            encoding="utf-8"
        )
        router = (ROOT / "src" / "wechat_decrypt_tool" / "routers" / "chat_edit.py").read_text(
            encoding="utf-8"
        )
        overlays = (ROOT / "frontend" / "components" / "chat" / "ChatOverlays.vue").read_text(
            encoding="utf-8"
        )
        editing = (ROOT / "frontend" / "composables" / "chat" / "useChatEditing.js").read_text(
            encoding="utf-8"
        )
        client = (ROOT / "frontend" / "composables" / "useApi.js").read_text(encoding="utf-8")
        app = (ROOT / "frontend" / "app.vue").read_text(encoding="utf-8")

        # 后端：克隆 + 资金类记录硬性拒绝
        self.assertIn("def clone_message(", module)
        self.assertIn("_PAYMENT_MARKERS", module)
        self.assertIn("转账 / 红包记录不提供补录或复制", module)
        self.assertIn("_PAYMENT_TYPES = {2000, 2001}", module)
        self.assertIn('"/api/chat/edit/clone"', router)

        # 前端：右键菜单入口 + 弹窗挂载 + 接口封装
        self.assertIn("复制成一条新消息", overlays)
        self.assertIn("onCloneMessageClick", overlays)
        self.assertIn("canCloneMessage", editing)
        self.assertIn("openCloneMessageDialog", editing)
        self.assertIn("'/chat/edit/clone'", client)
        self.assertIn("<ChatCloneMessageDialog", app)

    def test_batch_edit_pending_queue_is_wired(self):
        composable = (ROOT / "frontend" / "composables" / "usePendingEdits.js").read_text(
            encoding="utf-8"
        )
        dialog = (ROOT / "frontend" / "components" / "ChatEditMessageDialog.vue").read_text(
            encoding="utf-8"
        )
        pane = (ROOT / "frontend" / "components" / "chat" / "ConversationPane.vue").read_text(
            encoding="utf-8"
        )
        editing = (ROOT / "frontend" / "composables" / "chat" / "useChatEditing.js").read_text(
            encoding="utf-8"
        )

        # 队列本身
        self.assertIn("usePendingEdits", composable)
        self.assertIn("const upsert = ", composable)
        self.assertIn("const forAccount = ", composable)
        self.assertIn("const clearAccount = ", composable)

        # 单条弹窗能暂存（不写库），并把会话 username 带上
        self.assertIn("暂存到批量", dialog)
        self.assertIn("upsertPendingEdit", dialog)
        self.assertIn("meta.value?.username", dialog)
        self.assertIn("username: String(selectedContact?.value?.username || '')", editing)

        # 聊天页有多条待写入入口，且一次请求写入全部
        self.assertIn("pendingEditCount", pane)
        self.assertIn("openPendingEditDialog", pane)
        self.assertIn("onPendingEditPrimary", pane)
        self.assertIn("edits: pendingEditsForAccount.value.map(", pane)
        self.assertIn("clearPendingEdits(account)", pane)

    def test_writeback_backup_panel_is_wired(self):
        settings = (ROOT / "frontend" / "components" / "SettingsDialog.vue").read_text(
            encoding="utf-8"
        )
        # 设置里必须有写回备份面板与回滚入口（原来只有后端接口，前端没入口）
        self.assertIn("写回与备份", settings)
        self.assertIn("refreshWritebackBackups", settings)
        self.assertIn("rollbackLatestWrite", settings)
        self.assertIn("api.editBackups", settings)
        self.assertIn("api.editRollback", settings)
        self.assertIn("writebackSectionRef", settings)

    def test_pro_upsell_dialog_is_gone(self):
        app = (ROOT / "frontend" / "app.vue").read_text(encoding="utf-8")
        self.assertFalse(
            (ROOT / "frontend" / "components" / "AdvancedFeaturesDialog.vue").exists()
        )
        self.assertFalse(
            (ROOT / "frontend" / "composables" / "useAdvancedFeaturesDialog.js").exists()
        )
        self.assertFalse((ROOT / "frontend" / "lib" / "pro-demos").exists())
        self.assertNotIn("AdvancedFeaturesDialog", app)

        # 朋友圈仍是占位提示；AI 页已经换成真实对话，不再挂“尚未实现”
        sns = (ROOT / "frontend" / "pages" / "sns.vue").read_text(encoding="utf-8")
        self.assertIn("useNotImplementedNotice", sns)
        self.assertNotIn("useAdvancedFeaturesDialog", sns)

        ai = (ROOT / "frontend" / "pages" / "ai.vue").read_text(encoding="utf-8")
        self.assertNotIn("useAdvancedFeaturesDialog", ai)
        self.assertNotIn("pro-demos", ai)
        # 真的接了线上模型，而不是购买引导
        self.assertIn("api.aiChat", ai)
        self.assertNotIn("使用高级版", ai)


if __name__ == "__main__":
    unittest.main()
