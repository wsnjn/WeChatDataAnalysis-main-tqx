<template>
  <div class="conversation-pane flex-1 flex flex-col min-h-0 min-w-0">
    <div v-if="selectedContact" class="flex-1 flex flex-col min-h-0 min-w-0 relative">
      <div class="chat-header">
        <div class="flex min-w-0 items-center gap-3">
          <h2 class="chat-header-title flex min-w-0 items-center gap-1.5 text-base font-medium">
            <span class="min-w-0 truncate" :class="{ 'privacy-blur': privacyMode }">{{ selectedContact.name }}</span>
            <span
              v-if="selectedContact.enterpriseName"
              class="min-w-0 max-w-[16rem] truncate text-[14px] text-[#ff8000]"
              :class="{ 'privacy-blur': privacyMode }"
            >@{{ selectedContact.enterpriseName }}</span>
            <img
              v-if="selectedContact.isEnterpriseGroup"
              src="/assets/images/wechat/wecom.png"
              alt="企业微信群"
              title="企业微信群"
              class="h-4 w-4 shrink-0"
            >
          </h2>
          <button
            v-if="groupAnnouncement"
            type="button"
            class="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-[#07C160] hover:bg-[#07C160]/10"
            aria-haspopup="dialog"
            title="查看群公告"
            @click="openGroupAnnouncement"
          >
            <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M4 13V7l12-3v12L4 13Z" />
              <path d="M8 13v6h3l1-5M19 8v4" />
            </svg>
            <span>群公告</span>
          </button>
        </div>
        <div class="ml-auto flex shrink-0 items-center gap-2">
          <button type="button" class="header-btn-icon" aria-label="AI 助手" title="AI 助手" @click="openAiPage">AI</button>
          <button
            type="button"
            class="header-btn-icon"
            title="添加消息"
            aria-label="添加消息"
            @click="openFeatureUnavailableDialog"
          >
            <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
          <button
            type="button"
            class="header-btn-icon"
            :disabled="isLoadingMessages || isJumpingToFirst"
            :aria-busy="isJumpingToFirst"
            aria-label="从第一条消息开始阅读"
            title="从第一条消息开始阅读"
            @click="jumpToConversationFirst"
          >
            <svg class="w-4 h-4" :class="{ 'animate-pulse': isJumpingToFirst }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" aria-hidden="true">
              <path d="M5 4h14" />
              <path d="M12 20V7" />
              <path d="m7.5 11.5 4.5-4.5 4.5 4.5" />
            </svg>
          </button>
          <button class="header-btn-icon" @click="refreshSelectedMessages" :disabled="isLoadingMessages" title="刷新消息">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/>
            </svg>
          </button>
          <button class="header-btn-icon" @click="openExportModal" :disabled="isExportCreating" title="导出聊天记录">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"/>
            </svg>
          </button>
          <button
            type="button"
            class="header-btn-icon"
            :class="{ 'header-btn-icon-active': voiceSidebarOpen }"
            :disabled="!selectedContact"
            :aria-pressed="voiceSidebarOpen"
            aria-label="语音转文字"
            title="语音转文字"
            @click="toggleVoiceSidebar"
          >
            <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="8" y="3" width="8" height="12" rx="4" />
              <path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6" />
            </svg>
          </button>
          <button class="header-btn-icon" :class="{ 'header-btn-icon-active': resourceSidebarOpen }" @click="toggleResourceSidebar" :disabled="!selectedContact" title="查看图片和视频资源">
            <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <rect x="3" y="4" width="18" height="16" rx="2" />
              <circle cx="8.5" cy="9" r="1.5" />
              <path d="M21 15l-5-5L5 20" />
              <path d="M14 7l4 2.5-4 2.5V7z" />
            </svg>
          </button>
          <button class="header-btn-icon" :class="{ 'header-btn-icon-active': messageSearchOpen }" @click="toggleMessageSearch" :title="messageSearchOpen ? '关闭搜索 (Esc)' : '搜索聊天记录 (Ctrl+F)'">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 16 16">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M7.33333 12.6667C10.2789 12.6667 12.6667 10.2789 12.6667 7.33333C12.6667 4.38781 10.2789 2 7.33333 2C4.38781 2 2 4.38781 2 7.33333C2 10.2789 4.38781 12.6667 7.33333 12.6667Z" />
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M14 14L11.1 11.1" />
            </svg>
          </button>
          <button class="header-btn-icon" :class="{ 'header-btn-icon-active': timeSidebarOpen }" @click="toggleTimeSidebar" :disabled="!selectedContact || isLoadingMessages" title="按日期定位">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M8 7V3m8 4V3M3 11h18" />
              <rect x="4" y="5" width="16" height="16" rx="2" ry="2" stroke-width="1.8" />
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M7 14h2m3 0h2m3 0h2M7 18h2m3 0h2" />
            </svg>
          </button>
          <select
            v-model="messageTypeFilter"
            class="message-filter-select"
            :disabled="isLoadingMessages || searchContext.active"
            :title="searchContext.active ? '上下文模式下暂不可筛选' : '筛选消息类型'"
          >
            <option v-for="opt in messageTypeFilterOptions" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </option>
          </select>
          <button
            v-if="selectedContact.isGroup"
            type="button"
            class="header-btn-icon"
            :class="{ 'header-btn-icon-active': groupMembersSidebarOpen }"
            :title="groupMembersSidebarOpen ? '关闭群成员' : '更多（群成员）'"
            :aria-label="groupMembersSidebarOpen ? '关闭群成员' : '更多（群成员）'"
            :aria-expanded="groupMembersSidebarOpen"
            aria-controls="group-members-sidebar"
            @click="toggleGroupMembersSidebar"
          >
            <svg class="h-5 w-5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <circle cx="5" cy="12" r="1.8" />
              <circle cx="12" cy="12" r="1.8" />
              <circle cx="19" cy="12" r="1.8" />
            </svg>
          </button>
        </div>
      </div>

      <div v-if="searchContext.active" class="chat-context-banner px-6 py-2 border-b border-emerald-200 bg-emerald-50 flex items-center gap-3">
        <div class="chat-context-banner-title text-sm text-emerald-900">
          {{ searchContextBannerText }}
        </div>
        <div class="ml-auto flex items-center gap-2">
          <button type="button" class="chat-context-banner-btn text-xs px-3 py-1 rounded-md bg-white border border-emerald-200 hover:bg-emerald-100" @click="exitSearchContext">
            退出定位
          </button>
          <button type="button" class="chat-context-banner-btn2 text-xs px-3 py-1 rounded-md bg-white border border-gray-200 hover:bg-gray-50" @click="refreshSelectedMessages">
            返回最新
          </button>
        </div>
      </div>

      <MessageList :state="state" />

      <div v-if="pendingWrites.length" class="chat-pending-bar">
        <button type="button" class="chat-pending-toggle" @click="pendingOpen = !pendingOpen">
          待写入 {{ pendingWrites.length }} 条 {{ pendingOpen ? '▾' : '▸' }}
        </button>
        <button type="button" class="chat-pending-apply" :disabled="pendingBusy" @click="applyPending">
          {{ pendingBusy ? '写入中…' : '一键写入' }}
        </button>
        <button type="button" class="chat-pending-clear" :disabled="pendingBusy" @click="clearPending">清空</button>
      </div>
      <div v-if="pendingOpen && pendingWrites.length" class="chat-pending-list">
        <div v-for="(item, idx) in pendingWrites" :key="item.queuedAt" class="chat-pending-row">
          <span class="chat-pending-kind">{{ item.kind || item.action }}</span>
          <span class="chat-pending-time">{{ new Date((item.create_time || 0) * 1000).toLocaleString() }}</span>
          <span class="chat-pending-extra">{{ (item.text || item.md5 || '').slice(0, 24) }}</span>
          <button type="button" class="chat-pending-del" @click="removePending(idx)">✕</button>
        </div>
      </div>

      <form class="chat-composer" @submit.prevent="onComposerSubmit">
        <textarea
          v-model="composerText"
          class="chat-composer-input"
          rows="2"
          aria-label="输入要发送的微信消息"
          :disabled="composerBusy"
        />
        <div class="chat-composer-media-bar">
          <button type="button" class="chat-media-btn" title="发送图片" :disabled="composerBusy" @click="toggleMedia('image')">
            <i class="fa-regular fa-image"></i>
          </button>
          <button type="button" class="chat-media-btn" title="发送表情" :disabled="composerBusy" @click="toggleMedia('sticker')">
            <i class="fa-regular fa-face-smile"></i>
          </button>
          <button type="button" class="chat-media-btn" title="发送通话记录" :disabled="composerBusy" @click="toggleMedia('call')">
            <i class="fa-solid fa-phone"></i>
          </button>
        </div>

        <Teleport to="body">
          <div v-if="mediaPanel" class="chat-media-modal-mask" @click.self="mediaPanel = ''">
            <div class="chat-media-modal">
              <div class="chat-media-modal-head">
                <span class="chat-media-modal-title">
                  {{ replaceTarget ? `更换图片 · 替换第 ${replaceTarget.localId} 条` : mediaPanelTitle }}
                </span>
                <span class="chat-media-count">{{ mediaShown.length }} 个</span>
                <button type="button" class="chat-media-close" @click="closeMediaPanel">✕</button>
              </div>
              <div v-if="replaceTarget" class="chat-media-filters">
                <span class="text-xs text-gray-600">点任意一张替换原图（时间、发送方不变）</span>
                <button type="button" class="chat-media-input" @click="cancelReplace">取消更换</button>
              </div>
              <div v-if="mediaPanel !== 'call'" class="chat-media-filters">
                <input v-model="mediaQuery" class="chat-media-input" placeholder="搜索名称 / md5 / 描述" />
                <label class="chat-media-fav"><input v-model="mediaFavOnly" type="checkbox" /> 只看收藏</label>
                <select v-model="mediaAsSender" class="chat-media-input chat-media-num">
                  <option value="me">我发的</option>
                  <option value="peer">对方发的</option>
                </select>
                <input v-model="mediaTime" class="chat-media-input" type="datetime-local" step="60" title="消息时间（留空=现在）" />
              </div>
              <div class="chat-media-modal-body">
                <div v-if="mediaPanel === 'call'" class="chat-media-call">
                  <input v-model="callStatus" class="chat-media-input" placeholder="状态文案，如 通话时长 00:36 / 已取消" />
                  <input v-model.number="callDuration" class="chat-media-input chat-media-num" type="number" placeholder="时长（秒）" />
                  <button type="button" class="chat-media-send" :disabled="composerBusy" @click="sendCallRecord">
                    {{ composerBusy ? '写入中…' : '写入通话' }}
                  </button>
                </div>
                <div v-else class="chat-media-grid">
                  <p v-if="mediaLoading" class="chat-media-hint">加载中…</p>
                  <button
                    v-for="item in mediaShown"
                    :key="item.md5 || item.key"
                    type="button"
                    class="chat-media-cell"
                    :title="item.name || item.md5"
                    @click="sendMediaItem(item)"
                  >
                    <img v-if="mediaPreview(item)" :src="mediaPreview(item)" loading="lazy" alt="" />
                    <span v-else class="chat-media-fallback">{{ (item.name || item.md5 || '').slice(0, 6) }}</span>
                    <span v-if="item.favorite" class="chat-media-star">★</span>
                    <span
                      v-if="mediaPanel === 'sticker'"
                      class="chat-media-del"
                      title="从表情库删除"
                      @click.stop="deleteMediaItem(item)"
                      >✕</span
                    >
                  </button>
                  <p v-if="!mediaLoading && mediaShown.length === 0" class="chat-media-hint">没有匹配的素材</p>
                </div>
              </div>
            </div>
          </div>
        </Teleport>

        <div class="chat-composer-toolbar">
          <button
            type="submit"
            class="chat-composer-send"
            :disabled="composerBusy || !String(composerText || '').trim()"
          >
            {{ composerBusy ? '写入中…' : '发送' }}
          </button>
        </div>
      </form>

      <button
        v-if="showJumpToBottom"
        type="button"
        class="jump-to-bottom-btn absolute bottom-32 right-6 z-20 w-10 h-10 rounded-full border shadow flex items-center justify-center"
        title="回到最新"
        @click="scrollToBottom"
      >
        <svg class="w-5 h-5 text-gray-700" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      <button
        v-if="pendingEditCount"
        type="button"
        class="absolute bottom-20 right-6 z-30 rounded-full border border-[#07b75b] bg-white px-3 py-1.5 text-xs text-[#078A45] shadow-sm hover:bg-[#f2fbf6]"
        @click="openPendingEditDialog"
      >
        待写入 {{ pendingEditCount }} 条
      </button>
    </div>

    <div v-else class="conversation-empty flex-1 flex items-center justify-center">
      <div class="text-center">
        <div class="w-20 h-20 mx-auto mb-5 rounded-2xl bg-gradient-to-br from-[#03C160]/10 to-[#03C160]/5 flex items-center justify-center">
          <svg class="w-10 h-10 text-[#03C160]/60" viewBox="0 0 24 24" fill="currentColor">
            <path d="M12 19.8C17.52 19.8 22 15.99 22 11.3C22 6.6 17.52 2.8 12 2.8C6.48 2.8 2 6.6 2 11.3C2 13.29 2.8 15.12 4.15 16.57C4.6 17.05 4.82 17.29 4.92 17.44C5.14 17.79 5.21 17.99 5.23 18.4C5.24 18.59 5.22 18.81 5.16 19.26C5.1 19.75 5.07 19.99 5.13 20.16C5.23 20.49 5.53 20.71 5.87 20.72C6.04 20.72 6.27 20.63 6.72 20.43L8.07 19.86C8.43 19.71 8.61 19.63 8.77 19.59C8.95 19.55 9.04 19.54 9.22 19.54C9.39 19.53 9.64 19.57 10.14 19.65C10.74 19.75 11.37 19.8 12 19.8Z"/>
          </svg>
        </div>
        <h3 class="conversation-empty-title text-base font-medium mb-1.5">选择一个会话</h3>
        <p class="conversation-empty-text text-sm">
          从左侧列表选择联系人查看聊天记录
        </p>
        <button v-if="selectedAccount" type="button" class="mt-5 rounded-lg border px-4 py-2 text-sm" @click="openAiPage">向全部聊天提问</button>
      </div>
    </div>

    <GuideDialog
      :open="sendDialogOpen"
      eyebrow="本地补录"
      :title="sendPhase === 'done' ? '补录完成' : '写入这条消息？'"
      :description="
        sendPhase === 'done'
          ? '已写进微信数据库并通过复查。重启微信后即可在会话里看到它。'
          : sendAsSender === 'peer'
            ? '会把这条记成“对方发来的”（未读 +1）。同样需要先完全退出微信，而且不会真的投递给任何人。'
            : '会写进微信自己的数据库：需要先完全退出微信，且这条消息不会真的发送给对方。'
      "
      :primary-label="sendPhase === 'done' ? '关闭' : '确认写入'"
      :secondary-label="sendPhase === 'done' ? '' : '取消'"
      :tone="sendPhase === 'done' ? 'success' : 'warning'"
      @primary="onSendPrimary"
      @secondary="closeSendDialog"
      @close="closeSendDialog"
    >
      <div class="space-y-2 text-xs leading-6 text-[#3f4a44]">
        <div>会话：{{ selectedContact?.displayName || selectedContact?.username || '—' }}</div>
        <div class="flex flex-wrap items-center gap-3">
          <span>记成：</span>
          <label class="inline-flex items-center gap-1">
            <input v-model="sendAsSender" type="radio" value="me" :disabled="sendPhase === 'done' || composerBusy" />
            我发的
          </label>
          <label class="inline-flex items-center gap-1">
            <input v-model="sendAsSender" type="radio" value="peer" :disabled="sendPhase === 'done' || composerBusy" />
            对方发的
          </label>
        </div>
        <div v-if="sendAsSender === 'peer'" class="flex items-center gap-2">
          <span>发送者</span>
          <input
            v-if="isGroupChat"
            v-model="sendSenderUsername"
            class="min-w-0 flex-1 rounded border border-gray-200 px-2 py-1"
            placeholder="群成员 wxid（群里必须填）"
            :disabled="sendPhase === 'done' || composerBusy"
          />
          <span v-else class="text-[#909090]">{{ selectedContact?.displayName || selectedContact?.username }}</span>
        </div>
        <div class="whitespace-pre-wrap break-words rounded border border-gray-200 bg-gray-50 p-2">{{ pendingSendText }}</div>
        <div v-if="sendError" class="rounded border border-red-200 bg-red-50 p-2 text-red-700">{{ sendError }}</div>
        <ul v-if="sendChecks.length" class="space-y-1">
          <li v-for="check in sendChecks" :key="check.name" :class="check.ok ? '' : 'text-red-700'">
            {{ check.ok ? '✓' : '✗' }} {{ check.name }}<span v-if="check.detail"> — {{ check.detail }}</span>
          </li>
        </ul>
      </div>
    </GuideDialog>

    <GuideDialog
      :open="pendingEditDialogOpen"
      eyebrow="批量修改"
      :title="pendingEditResult ? '批量写入完成' : `一次性写入 ${pendingEditCount} 条修改`"
      :description="
        pendingEditResult ||
        '会先备份，再一次性写入并逐条复查；任何一项不通过就整体回滚。需要先完全退出微信。'
      "
      :primary-label="pendingEditResult ? '关闭' : '全部写入'"
      :secondary-label="pendingEditResult ? '' : '关闭'"
      tone="info"
      @primary="onPendingEditPrimary"
      @secondary="closePendingEditDialog"
      @close="closePendingEditDialog"
    >
      <div class="space-y-2 text-xs leading-6 text-[#3f4a44]">
        <div v-if="pendingEditError" class="rounded border border-red-200 bg-red-50 p-2 text-red-700">{{ pendingEditError }}</div>
        <ul class="max-h-64 space-y-2 overflow-y-auto">
          <li
            v-for="item in pendingEditsForAccount"
            :key="`${item.table}:${item.localId}`"
            class="flex items-start justify-between gap-2"
          >
            <div class="min-w-0">
              <div class="truncate text-[11px] text-[#909090]">原：{{ item.original || '（媒体消息，仅改时间）' }}</div>
              <div class="whitespace-pre-wrap break-words">{{ item.content === null || item.content === undefined ? '（仅修改时间，内容不变）' : item.content }}</div>
            </div>
            <button
              type="button"
              class="shrink-0 text-[11px] text-[#b42318]"
              @click="dropPendingEdit(item)"
            >
              移除
            </button>
          </li>
        </ul>
      </div>
    </GuideDialog>

    <GuideDialog
      :open="groupAnnouncementOpen"
      eyebrow=""
      title="群公告"
      description=""
      primary-label="关闭"
      tone="info"
      @primary="closeGroupAnnouncement"
      @close="closeGroupAnnouncement"
    >
      <p
        class="whitespace-pre-wrap break-words text-sm leading-7 text-[#3f4a44]"
        :class="{ 'privacy-blur': privacyMode }"
      >{{ groupAnnouncement }}</p>
    </GuideDialog>
  </div>
</template>

<script>
import { computed, defineComponent, nextTick, ref, watch } from 'vue'
import MessageList from '~/components/chat/MessageList.vue'
import GuideDialog from '~/components/GuideDialog.vue'
import { useApi } from '~/composables/useApi'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { usePendingEdits } from '~/composables/usePendingEdits'
import { useImageReplace } from '~/composables/useImageReplace'

export default defineComponent({
  name: 'ConversationPane',
  components: { MessageList, GuideDialog },
  props: {
    state: { type: Object, required: true }
  },
  setup(props) {
    const state = props.state
    // chatState 里没有 api，组件自己取一个（和其他组件一致）
    const api = useApi()
    const unwrap = (value) => (value && typeof value === 'object' && 'value' in value ? value.value : value)

    const composerText = ref('')
    const composerBusy = ref(false)
    const sendDialogOpen = ref(false)
    const sendPhase = ref('confirm')
    const pendingSendText = ref('')
    const sendChecks = ref([])
    const sendError = ref('')
    const sendAsSender = ref('me')
    const sendSenderUsername = ref('')

    // ---- 批量修改（待写入队列）----
    const {
      forAccount: pendingForAccount,
      remove: removePendingEdit,
      clearAccount: clearPendingEdits
    } = usePendingEdits()
    const pendingEditDialogOpen = ref(false)
    const pendingEditBusy = ref(false)
    const pendingEditError = ref('')
    const pendingEditResult = ref('')
    const pendingEditAccount = () => String(unwrap(state.selectedAccount) || '')
    const pendingEditsForAccount = computed(() => pendingForAccount(pendingEditAccount()))
    const pendingEditCount = computed(() => pendingEditsForAccount.value.length)

    const openPendingEditDialog = () => {
      if (!pendingEditCount.value) return
      pendingEditError.value = ''
      pendingEditResult.value = ''
      pendingEditDialogOpen.value = true
    }
    const closePendingEditDialog = () => {
      if (pendingEditBusy.value) return
      pendingEditDialogOpen.value = false
      pendingEditError.value = ''
      pendingEditResult.value = ''
    }
    const dropPendingEdit = (item) => {
      removePendingEdit(item)
      if (!pendingEditCount.value) closePendingEditDialog()
    }
    const onPendingEditPrimary = async () => {
      if (pendingEditResult.value) {
        closePendingEditDialog()
        return
      }
      if (pendingEditBusy.value || !pendingEditCount.value) return
      const account = pendingEditAccount()
      pendingEditBusy.value = true
      pendingEditError.value = ''
      const count = pendingEditCount.value
      try {
        const response = await api.editAutoApply({
          account,
          confirm: true,
          restart_wechat: true,
          edits: pendingEditsForAccount.value.map((item) => ({
            table: item.table,
            local_id: item.localId,
            content: item.content,
            create_time: item.create_time,
            adjust_sort: !!item.adjust_sort,
            call_duration: Number(item.call_duration || 0)
          }))
        })
        const checks = Array.isArray(response?.checks) ? response.checks : []
        const passed = checks.filter((check) => check.ok).length
        clearPendingEdits(account)
        pendingEditResult.value = `已写入 ${response?.applied ?? count} 条，复查 ${passed}/${checks.length} 项通过。重启微信后生效。`
        if (typeof state.refreshSelectedMessages === 'function') {
          await state.refreshSelectedMessages()
        }
      } catch (err) {
        pendingEditError.value = String(err?.data?.detail?.message || err?.message || '批量写入失败')
      } finally {
        pendingEditBusy.value = false
      }
    }

    const currentUsername = () => String(unwrap(state.selectedContact)?.username || '')
    const isGroupChat = computed(() => {
      const contact = unwrap(state.selectedContact) || {}
      return !!contact.isGroup || String(contact.username || '').endsWith('@chatroom')
    })

    const closeSendDialog = () => {
      if (composerBusy.value) return
      sendDialogOpen.value = false
      sendPhase.value = 'confirm'
      sendChecks.value = []
      sendError.value = ''
    }

    const pendingWrites = ref([])
    const pendingOpen = ref(false)
    const pendingBusy = ref(false)
    const PENDING_KEY = 'wda:pending-writes'

    const loadPending = () => {
      try {
        const raw = localStorage.getItem(PENDING_KEY)
        pendingWrites.value = raw ? JSON.parse(raw) : []
      } catch {
        pendingWrites.value = []
      }
    }

    const savePending = () => {
      try {
        localStorage.setItem(PENDING_KEY, JSON.stringify(pendingWrites.value))
      } catch {
        // ignore
      }
    }

    const enqueueWrite = (item) => {
      pendingWrites.value.push({ ...item, queuedAt: Date.now() })
      savePending()
      pendingOpen.value = true
    }

    const removePending = (idx) => {
      pendingWrites.value.splice(idx, 1)
      savePending()
    }

    const clearPending = () => {
      pendingWrites.value = []
      savePending()
    }

    const applyPending = async () => {
      if (!pendingWrites.value.length) return
      if (!(await ensurePreflight())) return
      pendingBusy.value = true
      const failed = []
      try {
        for (const item of [...pendingWrites.value]) {
          try {
            if (item.action === 'text') {
              await api.sendChatMessage({
                account: unwrap(state.selectedAccount),
                username: item.username,
                content: item.text,
                as_sender: item.as_sender || 'me',
                confirm: true,
              })
            } else {
              await api.imageWriteMessage({
                account: unwrap(state.selectedAccount),
                username: item.username,
                action: 'send',
                kind: item.kind,
                md5: item.md5 || '',
                src_chat: item.src_chat || '',
                src_local_id: item.src_local_id || undefined,
                call_status: item.call_status || '',
                call_duration: item.call_duration || 0,
                as_sender: item.as_sender || 'me',
                create_time: item.create_time || Math.floor(Date.now() / 1000),
                confirm: true,
              })
            }
          } catch (err) {
            failed.push({ item, message: String(err?.data?.detail?.message || err?.message || '写入失败') })
          }
        }
        pendingWrites.value = pendingWrites.value.filter((it) => failed.some((f) => f.item.queuedAt === it.queuedAt))
        savePending()
        try {
          await state.refreshSelectedMessages?.()
        } catch {
          // ignore
        }
      } finally {
        pendingBusy.value = false
      }
      if (failed.length) {
        showErrorAlert(`${failed.length} 条写入失败：${failed[0].message}`)
      }
    }

    const mediaPanel = ref('')
    const mediaItems = ref([])
    const mediaLoading = ref(false)
    const mediaQuery = ref('')
    const mediaFavOnly = ref(false)
    const mediaAsSender = ref('me')
    const mediaTime = ref('')
    const callStatus = ref('通话时长 00:36')
    const callDuration = ref(36)

    // 换图：右键 → 更换图片 之后，把媒体弹窗切到图片模式当选择器用
    const imageReplace = useImageReplace()
    const replaceTarget = computed(() => imageReplace.target.value)
    const loadReplaceImageItems = async () => {
      const account = unwrap(state.selectedAccount)
      mediaLoading.value = true
      mediaQuery.value = ''
      mediaItems.value = []
      try {
        const data = await api.imageCloneable(account, 120)
        mediaItems.value = (data?.items || []).map((it) => ({
          md5: it.md5,
          name: (it.chat || '').slice(0, 8) + ' #' + it.local_id,
          preview: `/api/chat/media/image?account=${encodeURIComponent(account || '')}&username=${encodeURIComponent(it.chat || '')}&md5=${it.md5}`,
          src_chat: it.chat,
          src_local_id: it.local_id
        }))
      } catch (err) {
        showErrorAlert(String(err?.message || '图片列表加载失败'))
        imageReplace.clear()
      } finally {
        mediaLoading.value = false
      }
    }
    watch(
      () => imageReplace.target.value,
      (target) => {
        if (!target) return
        mediaPanel.value = 'image'
        void loadReplaceImageItems()
      }
    )
    const cancelReplace = () => {
      imageReplace.clear()
      mediaPanel.value = ''
    }
    const closeMediaPanel = () => {
      imageReplace.clear()
      mediaPanel.value = ''
    }

    const mediaShown = computed(() => {
      const kw = String(mediaQuery.value || '').trim().toLowerCase()
      return (mediaItems.value || []).filter((it) => {
        if (mediaFavOnly.value && !it.favorite) return false
        if (!kw) return true
        const hay = [it.name, it.md5, it.description, it.category, (it.tags || []).join(',')].join(' ').toLowerCase()
        return hay.includes(kw)
      })
    })

    const mediaPanelTitle = computed(() => (
      mediaPanel.value === 'image' ? '发送图片（收藏优先）' : mediaPanel.value === 'sticker' ? '发送表情' : '发送通话记录'
    ))

    const mediaPreview = (item) => {
      if (!item) return ''
      if (item.preview) return item.preview
      const md5 = item.md5 || ''
      if (!md5) return ''
      if (mediaPanel.value === 'sticker') {
        return `/api/ai/media/preview?account=${encodeURIComponent(unwrap(state.selectedAccount) || '')}&md5=${md5}`
      }
      return `/api/images/preview?account=${encodeURIComponent(unwrap(state.selectedAccount) || '')}&md5=${md5}`
    }

    const toggleMedia = async (kind) => {
      if (mediaPanel.value === kind) {
        mediaPanel.value = ''
        return
      }
      mediaPanel.value = kind
      if (kind === 'call') return
      mediaLoading.value = true
      mediaItems.value = []
      try {
        const account = unwrap(state.selectedAccount)
        if (kind === 'image') {
          const data = await api.imageCloneable(account, 120)
          mediaItems.value = (data?.items || []).map((it) => ({
            md5: it.md5,
            name: (it.chat || '').slice(0, 8) + ' #' + it.local_id,
            preview: `/api/chat/media/image?account=${encodeURIComponent(account || '')}&username=${encodeURIComponent(it.chat || '')}&md5=${it.md5}`,
            src_chat: it.chat,
            src_local_id: it.local_id,
          }))
        } else {
          const data = await api.aiMediaItems(account, 'sticker', 60)
          mediaItems.value = Array.isArray(data?.items) ? data.items : []
        }
      } catch (err) {
        showErrorAlert(String(err?.message || '素材加载失败'))
      } finally {
        mediaLoading.value = false
      }
    }

    const ensurePreflight = async () => {
      try {
        const preflight = await api.editPreflight({ account: unwrap(state.selectedAccount) })
        if (!preflight?.ok) {
          showErrorAlert(String(preflight?.reason || '当前不能写入：请先完全退出微信'))
          return false
        }
        return true
      } catch (err) {
        showErrorAlert(String(err?.message || '预检失败'))
        return false
      }
    }

    const writeMedia = async (body) => {
      composerBusy.value = true
      try {
        enqueueWrite({
          action: 'media',
          username: currentUsername(),
          kind: body.kind,
          md5: body.md5 || '',
          src_chat: body.src_chat || '',
          src_local_id: body.src_local_id || undefined,
          call_status: body.call_status || '',
          call_duration: body.call_duration || 0,
          as_sender: String(mediaAsSender.value || 'me'),
          create_time: (() => {
            const raw = String(mediaTime.value || '').trim()
            if (!raw) return Math.floor(Date.now() / 1000)
            const ts = new Date(raw).getTime()
            return Number.isFinite(ts) ? Math.floor(ts / 1000) : Math.floor(Date.now() / 1000)
          })(),
        })
        mediaPanel.value = ''
        return
        const res = await api.imageWriteMessage({
          account: unwrap(state.selectedAccount),
          username: currentUsername(),
          as_sender: String(mediaAsSender.value || 'me'),
          create_time: (() => {
            const raw = String(mediaTime.value || '').trim()
            if (!raw) return Math.floor(Date.now() / 1000)
            const ts = new Date(raw).getTime()
            return Number.isFinite(ts) ? Math.floor(ts / 1000) : Math.floor(Date.now() / 1000)
          })(),
          confirm: true,
          ...body,
        })
        mediaPanel.value = ''
        if (res?.local_id) {
          try {
            await nextTick()
            if (typeof state.refreshSelectedMessages === 'function') {
              await state.refreshSelectedMessages()
            } else if (typeof refreshSelectedMessages === 'function') {
              await refreshSelectedMessages()
            }
          } catch {
            // 刷新失败不影响已写入的消息
          }
        }
      } catch (err) {
        showErrorAlert(String(err?.data?.detail?.message || err?.message || '写入失败'))
      } finally {
        composerBusy.value = false
      }
    }

    const deleteMediaItem = async (item) => {
      const md5 = String(item?.md5 || '')
      if (!md5) return
      try {
        await api.aiMediaDelete(unwrap(state.selectedAccount) || '', 'sticker', md5)
        mediaItems.value = (mediaItems.value || []).filter((it) => String(it.md5 || '') !== md5)
      } catch (err) {
        showErrorAlert(String(err?.data?.detail?.message || err?.message || '删除失败'))
      }
    }

    const sendMediaItem = async (item) => {
      const kind = mediaPanel.value === 'sticker' ? 'sticker' : 'image'
      const md5 = String(item?.md5 || '')
      if (!md5) return
      const target = imageReplace.target.value
      if (target) {
        // 换图：保留原消息的时间/发送方/local_id，只把图片内容换掉
        composerBusy.value = true
        try {
          const res = await api.imageReplaceMessage({
            account: unwrap(state.selectedAccount),
            username: target.username,
            local_id: target.localId,
            md5,
            create_time: target.createTime || undefined,
            confirm: true
          })
          imageReplace.clear()
          mediaPanel.value = ''
          if (typeof state.refreshSelectedMessages === 'function') {
            await state.refreshSelectedMessages()
          }
          if (!res?.status) showErrorAlert('换图返回异常')
        } catch (err) {
          showErrorAlert(String(err?.data?.detail?.message || err?.message || '换图失败'))
        } finally {
          composerBusy.value = false
        }
        return
      }
      await writeMedia({
        action: 'send',
        kind,
        md5,
        src_chat: item?.src_chat || '',
        src_local_id: item?.src_local_id || undefined,
      })
    }

    const sendCallRecord = async () => {
      await writeMedia({
        action: 'send',
        kind: 'call',
        call_status: String(callStatus.value || ''),
        call_duration: Number(callDuration.value || 0),
      })
    }

    const onComposerSubmit = async () => {
      const text = String(composerText.value || '').trim()
      if (!text || !currentUsername()) return
      // 预检：微信必须已完全退出、密钥可用，否则不往下走
      try {
        const preflight = await api.editPreflight({ account: unwrap(state.selectedAccount) })
        if (!preflight?.ok) {
          showErrorAlert(String(preflight?.reason || '当前不能写入：请先完全退出微信'))
          return
        }
      } catch (err) {
        showErrorAlert(String(err?.message || '预检失败'))
        return
      }
      pendingSendText.value = text
      sendPhase.value = 'confirm'
      sendChecks.value = []
      sendError.value = ''
      sendAsSender.value = 'me'
      sendSenderUsername.value = isGroupChat.value ? '' : currentUsername()
      sendDialogOpen.value = true
    }

    const onSendPrimary = async () => {
      if (sendPhase.value === 'done') {
        closeSendDialog()
        return
      }
      // 改为进待写入队列：攒够后一键写入
      enqueueWrite({
        action: 'text',
        username: currentUsername(),
        text: pendingSendText.value,
        as_sender: 'me',
        create_time: Math.floor(Date.now() / 1000),
      })
      composerText.value = ''
      closeSendDialog()
      return
      composerBusy.value = true
      sendError.value = ''
      try {
        const response = await api.sendChatMessage({
          account: unwrap(state.selectedAccount),
          username: currentUsername(),
          content: pendingSendText.value,
          confirm: true,
          as_sender: sendAsSender.value,
          sender_username: sendAsSender.value === 'peer' ? sendSenderUsername.value : ''
        })
        sendChecks.value = Array.isArray(response?.checks) ? response.checks : []
        sendPhase.value = 'done'
        composerText.value = ''
        if (typeof state.refreshSelectedMessages === 'function') {
          await state.refreshSelectedMessages()
        }
      } catch (err) {
        sendError.value = String(err?.data?.detail?.message || err?.message || '写入失败')
      } finally {
        composerBusy.value = false
      }
    }

    return {
      ...state,
      composerText,
      composerBusy,
      sendDialogOpen,
      sendPhase,
      pendingSendText,
      sendChecks,
      sendError,
      sendAsSender,
      sendSenderUsername,
      isGroupChat,
      onComposerSubmit,
      onSendPrimary,
      closeSendDialog,
      pendingEditsForAccount,
      pendingEditCount,
      pendingEditDialogOpen,
      pendingEditBusy,
      pendingEditError,
      pendingEditResult,
      openPendingEditDialog,
      closePendingEditDialog,
      dropPendingEdit,
      onPendingEditPrimary,
      mediaPanel,
      mediaItems,
      mediaShown,
      mediaLoading,
      mediaQuery,
      mediaFavOnly,
      mediaAsSender,
      mediaTime,
      mediaPanelTitle,
      mediaPreview,
      toggleMedia,
      deleteMediaItem,
      replaceTarget,
      cancelReplace,
      closeMediaPanel,
      pendingWrites,
      pendingOpen,
      pendingBusy,
      applyPending,
      removePending,
      clearPending,
      sendMediaItem,
      sendCallRecord,
      callStatus,
      callDuration
    }
  }
})
</script>
