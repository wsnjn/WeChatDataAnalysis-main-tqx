<template>
  <div class="ai-page theme-scope">
    <!-- 左栏：会话列表 + 任务 -->
    <aside class="ai-side">
      <div class="ai-tabs">
        <button type="button" :class="{ 'is-active': tab === 'chat' }" @click="tab = 'chat'">对话</button>
        <button type="button" :class="{ 'is-active': tab === 'task' }" @click="tab = 'task'">任务</button>
      </div>

      <div class="ai-side-head">
        <input v-model="threadQuery" class="ai-side-search" type="search" placeholder="搜索对话" />
        <button type="button" class="ai-side-new" title="新对话" @click="newThread">＋</button>
      </div>

      <div class="ai-side-list">
        <template v-if="tab === 'chat'">
          <button
            v-for="thread in filteredThreads"
            :key="thread.id"
            type="button"
            class="ai-side-item"
            :class="{ 'is-active': thread.id === activeThreadId }"
            @click="activateThread(thread.id)"
          >
            <span class="ai-side-item-title">{{ thread.title }}</span>
            <span class="ai-side-item-sub">{{ thread.scopeName || '未选会话' }} · {{ thread.messages.length }} 条</span>
          </button>
          <p v-if="!filteredThreads.length" class="ai-side-empty">还没有对话，点右上角 ＋ 新建。</p>
        </template>
        <template v-else>
          <div v-for="task in tasks" :key="task.id" class="ai-task-item">
            <span class="ai-task-text">{{ task.text }}</span>
            <button type="button" class="ai-task-remove" title="移除" @click="removeTask(task.id)">×</button>
          </div>
          <p v-if="!tasks.length" class="ai-side-empty">
            在对话里点「提取待办」，AI 整理出的条目会出现在这里。
          </p>
        </template>
      </div>
    </aside>

    <!-- 右栏：对话 -->
    <main class="ai-main">
      <header class="ai-head">
        <div class="ai-head-left">
          <button type="button" class="ai-scope" :class="{ 'is-empty': !scope.username }" @click="openPicker">
            <span class="ai-scope-label">{{ scope.name || '选择一个聊天记录' }}</span>
            <span class="ai-scope-hint">{{ scope.username ? 'AI 会基于这个会话回答' : '点这里挑会话' }}</span>
          </button>
        </div>
        <div class="ai-head-right">
          <button type="button" class="ai-ghost" @click="openGenDialog">生成记录</button>
          <button type="button" class="ai-ghost" @click="openModelSettings">模型设置</button>
          <span class="ai-model">{{ config.model || '未配置模型' }}</span>
        </div>
      </header>

      <section ref="threadRef" class="ai-thread">
        <div v-if="!currentMessages.length" class="ai-welcome">
          <h2>选定一个聊天记录，让 AI 帮你读</h2>
          <p>总结重点、提取待办、起草回复——都基于你选中的那个会话，不是泛泛问答。</p>
          <div class="ai-chips">
            <button type="button" class="ai-chip" :disabled="!scope.username" @click="askPreset('summary')">总结这个会话</button>
            <button type="button" class="ai-chip" :disabled="!scope.username" @click="askPreset('todos')">提取待办</button>
            <button type="button" class="ai-chip" :disabled="!scope.username" @click="askPreset('reply')">起草一条回复</button>
          </div>
          <p v-if="!configured" class="ai-warn">
            还没有配置模型：<button type="button" class="ai-link" @click="openModelSettings">去「AI 模型」填写</button>
          </p>
        </div>

        <ul v-else class="ai-list">
          <li v-for="(message, index) in currentMessages" :key="index" :class="['ai-row', message.role]">
            <div class="ai-bubble">
              <div class="ai-bubble-text">{{ message.content }}</div>
              <div v-if="message.source" class="ai-bubble-meta">{{ message.source }}</div>
            </div>
          </li>
          <li v-if="busy" class="ai-row assistant">
            <div class="ai-bubble ai-bubble-loading">正在读取会话并思考…</div>
          </li>
        </ul>
      </section>

      <div v-if="error" class="ai-error">{{ error }}</div>

      <form class="ai-composer" @submit.prevent="send">
        <input
          v-model="draft"
          class="ai-input"
          type="text"
          :disabled="busy"
          :placeholder="scope.username ? '问关于这个会话的问题，例如：他到底想让我做什么？' : '先在上面选一个聊天记录（也可以直接问通用问题）'"
        />
        <button type="submit" class="ai-send" :disabled="busy || !draft.trim()">
          {{ busy ? '思考中…' : '发送' }}
        </button>
      </form>
    </main>

    <!-- 生成聊天记录 -->
    <div v-if="genOpen" class="ai-picker-mask" @click.self="genOpen = false">
      <div class="ai-gen">
        <header class="ai-gen-head">
          <div>
            <h3>生成聊天记录</h3>
            <p>{{ scope.username ? `目标会话：${scope.name}` : '先在右上角「选择一个聊天记录」' }}</p>
          </div>
          <button type="button" class="ai-ghost" @click="genOpen = false">关闭</button>
        </header>

        <div class="ai-gen-body">
          <div class="ai-gen-row">
            <label>
              <span>套用模板（自动填好描述）</span>
              <select :value="''" @change="onTemplatePick($event)">
                <option value="">选择一个模板…</option>
                <option v-for="tpl in GEN_TEMPLATES" :key="tpl.key" :value="tpl.key">{{ tpl.label }}</option>
              </select>
            </label>
            <label>
              <span>语气基线</span>
              <span class="ai-gen-note">同事 + 朋友，不暧昧</span>
            </label>
          </div>

          <label class="ai-gen-label">
            <span>用一句话说清要生成什么</span>
            <textarea
              v-model="genInstruction"
              rows="4"
              placeholder="例：她今天说手机进水了，我先关心手机修好没，再提醒她晚上 8 点开播，答应给她带杯奶茶，来回四五句，语气轻松"
            />
          </label>

          <div class="ai-gen-row">
            <label>
              <span>开始时间</span>
              <input v-model="genStart" type="datetime-local" />
            </label>
            <label>
              <span>最多条数</span>
              <input v-model.number="genMax" type="number" min="1" max="10000" @change="clampGenMax" />
            </label>
          </div>

          <div class="ai-gen-actions">
            <button type="button" :disabled="genBusy || !scope.username" @click="generatePlan">
              {{ genBusy ? '生成中…' : '生成预览' }}
            </button>
            <button type="button" :disabled="genBusy || !scope.username" @click="learnPersona">
              学习对方风格
            </button>
            <button
              v-if="bulkMode"
              type="button"
              class="ai-gen-write"
              :disabled="genBusy || !scope.username"
              @click="runBulk"
            >
              {{ genBusy ? '分批处理中…' : `分批生成并写入（${genMax} 条）` }}
            </button>
            <button
              v-else
              type="button"
              class="ai-gen-write"
              :disabled="genExecuting || !genItems.length"
              @click="executePlan"
            >
              {{ genExecuting ? '写入中…' : `写入微信（${genItems.length} 条）` }}
            </button>
          </div>

          <div class="ai-gen-media">
            <span>
              素材库：图片 {{ mediaStats.totals.image || 0 }} · 表情 {{ mediaStats.totals.sticker || 0 }} ·
              语音 {{ mediaStats.totals.voice || 0 }} · 通话 {{ mediaStats.totals.call || 0 }} ·
              视频 {{ mediaStats.totals.video || 0 }}
              <template v-if="mediaStats.chats">（{{ mediaStats.chats }} 个会话）</template>
              <span v-if="mediaStats.stale" class="ai-gen-warn">　⚠ 快照可能不是最新（{{ mediaStats.stale_reason }}）</span>
            </span>
            <button type="button" :disabled="mediaBuilding" @click="rebuildMedia">
              {{ mediaBuilding ? '扫描中…' : '重建素材库' }}
            </button>
            <button type="button" @click="toggleMediaPanel">
              {{ mediaPanelOpen ? '收起标注' : '标注素材' }}
            </button>
          </div>

          <div v-if="mediaPanelOpen" class="ai-gen-meta">
            <div class="ai-gen-meta-head">
              <select v-model="mediaFilter" @change="loadMediaItems()">
                <option value="">全部类型</option>
                <option value="image">图片</option>
                <option value="sticker">表情</option>
                <option value="call">通话</option>
              </select>
              <span>
                共 {{ mediaItems.length }} 条 · 写好分类和描述后，生成时会按描述挑素材
              </span>
            </div>
            <div v-if="mediaMetaMessage" class="ai-gen-ok">{{ mediaMetaMessage }}</div>
            <div v-for="item in mediaItems" :key="item.key" class="ai-gen-meta-row">
              <img
                v-if="item.kind === 'image' || item.kind === 'sticker'"
                :src="mediaPreviewUrl(item)"
                class="ai-gen-meta-thumb"
                :alt="item.md5"
                loading="lazy"
              />
              <span v-else class="ai-gen-meta-thumb ai-gen-meta-thumb-empty">—</span>
              <span class="ai-gen-meta-kind">{{ mediaKindLabel(item.kind) }}</span>
              <span class="ai-gen-meta-id">{{ String(item.md5 || item.local_id).slice(0, 8) }}</span>
              <select v-model="item.category">
                <option value="">未分类</option>
                <option v-for="cat in mediaCategories" :key="cat" :value="cat">{{ cat }}</option>
              </select>
              <input v-model="item.description" placeholder="这张图/表情适合怎么用？（例：开播前催对方别迟到）" />
              <button type="button" @click="saveMediaItem(item)">保存</button>
            </div>
            <p v-if="!mediaItems.length" class="ai-gen-note">没有素材，先点「重建素材库」。</p>
          </div>

          <p v-if="genError" class="ai-gen-error">{{ genError }}</p>
          <p v-if="personaMessage" class="ai-gen-ok">{{ personaMessage }}</p>

          <table v-if="genItems.length" class="ai-gen-table">
            <thead>
              <tr><th>时间</th><th>方向</th><th>类型</th><th>内容</th><th></th></tr>
            </thead>
            <tbody>
              <tr v-for="(item, index) in genItems" :key="index">
                <td>{{ formatTime(item.create_time) }}</td>
                <td>{{ item.sender === 'me' ? '我' : '对方' }}</td>
                <td>{{ typeLabel(item.type) }}</td>
                <td>
                  <input
                    v-model="item.content"
                    class="ai-gen-input"
                    :disabled="item.type !== 'text'"
                    :placeholder="item.type === 'text' ? '' : '复用真实媒体'"
                  />
                </td>
                <td><button type="button" class="ai-gen-del" @click="genItems.splice(index, 1)">×</button></td>
              </tr>
            </tbody>
          </table>

          <div v-if="execResult" class="ai-gen-result">
            写入 {{ execResult.written }}/{{ execResult.attempted }} 条
            <span v-if="execResult.stopped">（中途停止）</span>
            <ul>
              <li v-for="row in execResult.results" :key="row.index" :class="{ err: !row.ok }">
                #{{ row.index }} {{ row.ok ? '成功' : '失败：' + row.error }}
              </li>
            </ul>
          </div>
        </div>
      </div>
    </div>

    <!-- 会话选择弹层 -->
    <div v-if="pickerOpen" class="ai-picker-mask" @click.self="pickerOpen = false">
      <div class="ai-picker">
        <div class="ai-picker-head">
          <input v-model="pickerQuery" class="ai-picker-search" type="search" placeholder="搜索会话 / 备注 / 昵称" autofocus />
          <button type="button" class="ai-ghost" @click="pickerOpen = false">关闭</button>
        </div>
        <div class="ai-picker-list">
          <button
            v-for="session in filteredSessions"
            :key="session.username"
            type="button"
            class="ai-picker-item"
            :class="{ 'is-active': session.username === scope.username }"
            @click="selectScope(session)"
          >
            <span class="ai-picker-name">{{ sessionDisplayName(session) }}</span>
            <span class="ai-picker-sub">{{ session.username }}<template v-if="session.lastMessage"> · {{ session.lastMessage }}</template></span>
          </button>
          <p v-if="sessionsLoading" class="ai-side-empty">读取会话列表…</p>
          <p v-else-if="!filteredSessions.length" class="ai-side-empty">
            没有可用的会话。先让工具识别到账号：打开微信 → 在「解密」页抓一次密钥并解密。
            <button type="button" class="ai-link" @click="goDecrypt">去检测 / 解密账号</button>
          </p>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'

import { useApi } from '~/composables/useApi'
import { useSettingsDialog } from '~/composables/useSettingsDialog'
import { useChatAccountsStore } from '~/stores/chatAccounts'

const api = useApi()
const chatAccounts = useChatAccountsStore()
const { openDialog: openSettingsDialog } = useSettingsDialog()

const MAX_TRANSCRIPT_CHARS = 12000
const HISTORY_LIMIT = 80

const tab = ref('chat')
const config = ref({})
const sessions = ref([])
const sessionsLoading = ref(false)
const pickerOpen = ref(false)
const pickerQuery = ref('')
const threadQuery = ref('')
const draft = ref('')
const busy = ref(false)
const error = ref('')
const threadRef = ref(null)

const scope = ref({ username: '', name: '', account: '' })
const threads = ref([])
const activeThreadId = ref('')
const tasks = ref([])

const configured = computed(() => !!config.value?.configured)
const activeThread = computed(() => threads.value.find((item) => item.id === activeThreadId.value) || null)
const currentMessages = computed(() => activeThread.value?.messages || [])

const filteredThreads = computed(() => {
  const keyword = threadQuery.value.trim().toLowerCase()
  if (!keyword) return threads.value
  return threads.value.filter((item) =>
    `${item.title} ${item.scopeName}`.toLowerCase().includes(keyword)
  )
})

const filteredSessions = computed(() => {
  const keyword = pickerQuery.value.trim().toLowerCase()
  const list = sessions.value
  if (!keyword) return list.slice(0, 200)
  return list
    .filter((item) => {
      const haystack = `${sessionDisplayName(item)} ${item.username} ${item.lastMessage || ''}`.toLowerCase()
      return haystack.includes(keyword)
    })
    .slice(0, 200)
})

const sessionDisplayName = (session) => {
  const name = session?.name || session?.displayName || session?.remark || session?.nickname || ''
  return String(name || session?.username || '未知会话')
}

const scrollThread = async () => {
  await nextTick()
  const node = threadRef.value
  if (node) node.scrollTop = node.scrollHeight
}

const loadConfig = async () => {
  try {
    config.value = (await api.aiGetConfig()) || {}
  } catch {
    config.value = {}
  }
}

const resolveAccount = () => {
  const selected = String(chatAccounts.selectedAccount || '').trim()
  if (selected) return selected
  const list = Array.isArray(chatAccounts.accounts) ? chatAccounts.accounts : []
  return String(list[0] || '').trim()
}

const loadSessions = async () => {
  const account = resolveAccount()
  if (!account) return
  sessionsLoading.value = true
  try {
    const result = await api.listChatSessions({ account, limit: 500 })
    sessions.value = Array.isArray(result?.sessions) ? result.sessions : []
  } catch (err) {
    sessions.value = []
    error.value = String(err?.data?.detail?.message || err?.message || '读取会话列表失败')
  } finally {
    sessionsLoading.value = false
  }
}

const openModelSettings = () => openSettingsDialog('ai')
const goDecrypt = () => navigateTo('/decrypt')

const openPicker = async () => {
  pickerOpen.value = true
  pickerQuery.value = ''
  if (!sessions.value.length) await loadSessions()
}

const selectScope = (session) => {
  const name = sessionDisplayName(session)
  scope.value = {
    username: String(session.username || ''),
    name,
    account: String(chatAccounts.selectedAccount || '')
  }
  pickerOpen.value = false
  const thread = activeThread.value
  if (thread) {
    thread.scopeName = name
    if (thread.messages.length === 0) thread.title = name
  }
}

const newThread = () => {
  const id = `t${Date.now()}`
  threads.value.unshift({
    id,
    title: scope.value.name || '新对话',
    scopeName: scope.value.name || '',
    messages: []
  })
  activeThreadId.value = id
}

const activateThread = (id) => {
  activeThreadId.value = id
  const thread = threads.value.find((item) => item.id === id)
  if (thread?.scopeUsername) {
    scope.value = { username: thread.scopeUsername, name: thread.scopeName, account: String(chatAccounts.selectedAccount || '') }
  }
}

const buildTranscript = async () => {
  const account = scope.value.account || resolveAccount()
  if (!scope.value.username) return { text: '', count: 0 }
  const result = await api.listChatMessages({
    account,
    username: scope.value.username,
    limit: HISTORY_LIMIT,
    order: 'desc'
  })
  const raw = Array.isArray(result?.messages) ? result.messages.slice().reverse() : []
  const lines = []
  for (const message of raw) {
    const content = String(message?.content ?? '').replace(/\s+/g, ' ').trim()
    const who = message?.isSent ? '我' : String(message?.senderDisplayName || message?.senderUsername || '对方')
    const text = content || `[${message?.renderType || '非文本消息'}]`
    lines.push(`${who}：${text}`)
  }
  let text = lines.join('\n')
  if (text.length > MAX_TRANSCRIPT_CHARS) {
    text = `（只保留最近部分）\n${text.slice(-MAX_TRANSCRIPT_CHARS)}`
  }
  return { text, count: raw.length }
}

const pushMessage = (role, content, source = '') => {
  if (!activeThread.value) newThread()
  activeThread.value.messages.push({ role, content, source })
  void scrollThread()
}

const ask = async (question) => {
  const text = String(question || '').trim()
  if (!text || busy.value) return
  error.value = ''
  const thread = activeThread.value || (newThread(), activeThread.value)
  if (thread && thread.messages.length === 0) {
    thread.title = text.slice(0, 18)
  }
  pushMessage('user', text)
  busy.value = true
  try {
    let system = '你是微信聊天记录分析助手，回答要具体、简洁，只依据给出的聊天内容，不要编造。'
    let payload = text
    if (scope.value.username) {
      const { text: transcript, count } = await buildTranscript()
      if (transcript) {
        payload = `会话「${scope.value.name || scope.value.username}」最近 ${count} 条消息：\n${transcript}\n\n问题：${text}`
        const thread = activeThread.value
        if (thread) thread.scopeUsername = scope.value.username
      } else {
        payload = `（当前会话没有读到消息）\n\n问题：${text}`
      }
    }
    const response = await api.aiChat({
      messages: [
        { role: 'system', content: system },
        { role: 'user', content: payload }
      ]
    })
    pushMessage('assistant', String(response?.reply || '（空回复）'), response?.model || '')
  } catch (err) {
    const detail = err?.data?.detail
    error.value = String(detail?.message || err?.message || '调用失败')
    if (detail?.code === 'ai_not_configured') config.value = { ...config.value, configured: false }
  } finally {
    busy.value = false
    await scrollThread()
  }
}

const PRESETS = {
  summary: '请总结这段聊天：谁在说什么、结论是什么、有哪些待确认的事。用要点列出，不要复述原话。',
  todos: '从这段聊天里提取待办事项：谁要做什么、时间点是什么、有没有承诺。每条一行，格式「- 事项（负责人，时间）」。没有就说没有。',
  reply: '根据这段聊天，帮我起草一条回复，语气自然、简短，直接给可发送的文本。'
}

const askPreset = async (kind) => {
  const prompt = PRESETS[kind]
  if (!prompt) return
  await ask(prompt)
  if (kind === 'todos') collectTasks()
}

const collectTasks = () => {
  const thread = activeThread.value
  const last = thread?.messages[thread.messages.length - 1]
  if (!last || last.role !== 'assistant') return
  const lines = String(last.content)
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => /^[-*•]|^\d+[.、]/.test(line))
    .map((line) => line.replace(/^[-*•]\s*|^\d+[.、]\s*/, '').trim())
    .filter(Boolean)
  for (const line of lines) {
    if (!tasks.value.some((item) => item.text === line)) {
      tasks.value.push({ id: `k${Date.now()}${tasks.value.length}`, text: line })
    }
  }
}

const removeTask = (id) => {
  tasks.value = tasks.value.filter((item) => item.id !== id)
}

// ---------- 生成聊天记录 ----------
const genOpen = ref(false)
const genInstruction = ref('')
const genStart = ref('')
const genMax = ref(8)
const genBusy = ref(false)
const genExecuting = ref(false)
const genItems = ref([])
const genError = ref('')
const personaMessage = ref('')
const execResult = ref(null)

const pad2 = (value) => String(value).padStart(2, '0')

const toLocalInput = (timestamp) => {
  const date = new Date(Number(timestamp || 0) * 1000)
  if (!Number.isFinite(date.getTime())) return ''
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

const fromLocalInput = (value) => {
  const ms = new Date(String(value || '')).getTime()
  return Number.isFinite(ms) ? Math.floor(ms / 1000) : 0
}

const formatTime = (timestamp) => {
  const date = new Date(Number(timestamp || 0) * 1000)
  if (!Number.isFinite(date.getTime())) return '—'
  return `${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

const typeLabel = (type) =>
  ({ text: '文字', sticker: '表情', voice: '语音', call: '通话', image: '图片', video: '视频' }[type] || type)

const GEN_TEMPLATES = [
  {
    key: 'month',
    label: '综合一个月（工作+生活+多类型媒体）',
    text: '按一个月的跨度生成我和{对方}的日常聊天：工作中聊直播（开播时间、排班、数据复盘、封面标题、活动报名、链接），生活中聊吃饭、天气、下班、周末安排；大部分是文字，穿插表情包和图片，偶尔发一条语音，偶尔打一通电话复盘。语气是同事加朋友，直接、具体、不暧昧。'
  },
  {
    key: 'review',
    label: '直播复盘（数据 / 留人 / 封面）',
    text: '生成几次直播复盘：今天数据怎么样、哪段留人、封面标题要不要换、明天几点开播、要不要报名活动。我给具体建议，语气干脆；中间穿插表情和一条语音。保持同事关系，不暧昧。'
  },
  {
    key: 'shift',
    label: '排班与活动通知',
    text: '生成排班和活动沟通：调整开播时段、确认活动报名、准备物料、发链接。以工作安排为主，条理清楚，带一点日常寒暄，不暧昧。'
  },
  {
    key: 'daily',
    label: '日常闲聊（吃饭 / 天气 / 周末）',
    text: '生成日常闲聊：吃饭了没、今天天气、下班没、周末去哪。文字为主，夹杂表情包和一张随手拍的照片，语气轻松，像普通同事朋友，不暧昧。'
  },
  {
    key: 'voicecall',
    label: '语音 + 电话复盘',
    text: '生成一段先文字说事、再补一条语音、晚上打一通电话复盘的沟通：白天排问题，语音补充细节，电话里过一遍明天安排。保持工作关系，不暧昧。'
  },
  {
    key: 'care',
    label: '关心作息（不暧昧）',
    text: '她连续熬夜状态差，我提醒她调整作息，给具体办法（设闹钟、白天补觉、别空腹开播），中间发一个表情。语气关心但保持同事分寸，不暧昧。'
  }
]

const onTemplatePick = (event) => {
  const key = String(event?.target?.value || '')
  if (event?.target) event.target.value = ''
  const tpl = GEN_TEMPLATES.find((item) => item.key === key)
  if (!tpl) return
  genInstruction.value = tpl.text.replaceAll('{对方}', scope.value.name || '对方')
}

const bulkMode = computed(() => Number(genMax.value || 0) > 300)

const clampGenMax = () => {
  const value = Math.round(Number(genMax.value) || 8)
  genMax.value = Math.min(10000, Math.max(1, value))
}

const mediaStats = ref({ chats: 0, totals: {}, stale: false, stale_reason: '' })
const mediaPanelOpen = ref(false)
const mediaItems = ref([])
const mediaCategories = ref([])
const mediaFilter = ref('')
const mediaMetaMessage = ref('')

const mediaPreviewUrl = (item) => {
  const acc = scope.value.account || resolveAccount()
  const params = new URLSearchParams()
  params.set('account', acc || '')
  if (item.username) params.set('username', item.username)
  params.set('md5', item.md5 || '')
  // 解密资源目录里的素材优先走新接口（不依赖消息行）；否则回退到聊天媒体接口
  const base = item.file ? '/api/ai/media/preview' : item.kind === 'sticker' ? '/api/chat/media/emoji' : '/api/chat/media/image'
  return `${base}?${params.toString()}`
}

const mediaKindLabel = (kind) => ({ image: '图片', sticker: '表情', call: '通话', voice: '语音', video: '视频' }[kind] || kind)

const loadMediaItems = async () => {
  try {
    const data = await api.aiMediaItems(scope.value.account || resolveAccount(), mediaFilter.value, 80)
    mediaItems.value = (data?.items || []).map((item) => ({ ...item }))
    mediaCategories.value = data?.categories || []
  } catch (err) {
    genError.value = String(err?.data?.detail?.message || err?.message || '读取素材失败')
  }
}

const toggleMediaPanel = async () => {
  mediaPanelOpen.value = !mediaPanelOpen.value
  if (mediaPanelOpen.value) await loadMediaItems()
}

const saveMediaItem = async (item) => {
  try {
    await api.aiMediaMeta({
      kind: item.kind,
      key: item.key,
      category: item.category || '',
      description: item.description || '',
      tags: item.tags || [],
    })
    mediaMetaMessage.value = `已保存：${mediaKindLabel(item.kind)} ${String(item.md5 || item.local_id).slice(0, 8)}`
  } catch (err) {
    genError.value = String(err?.data?.detail?.message || err?.message || '保存失败')
  }
}
const mediaBuilding = ref(false)

const loadMediaStats = async () => {
  try {
    const data = await api.aiMediaStats(scope.value.account || resolveAccount())
    mediaStats.value = {
      chats: data?.chats || 0,
      totals: data?.totals || {},
      stale: Boolean(data?.stale),
      stale_reason: String(data?.stale_reason || ''),
    }
  } catch {
    mediaStats.value = { chats: 0, totals: {} }
  }
}

const rebuildMedia = async () => {
  if (mediaBuilding.value) return
  mediaBuilding.value = true
  genError.value = ''
  try {
    const data = await api.aiMediaRebuild(scope.value.account || resolveAccount())
    mediaStats.value = { chats: data?.chats || 0, totals: data?.totals || {} }
    personaMessage.value = data?.stale
        ? `素材库已重建：${data?.chats || 0} 个会话（${data?.stale_reason || '快照不是最新'}，建议退出微信后再重建）`
        : `素材库已重建：${data?.chats || 0} 个会话`
  } catch (err) {
    genError.value = String(err?.data?.detail?.message || err?.message || '重建素材库失败')
  } finally {
    mediaBuilding.value = false
  }
}

const openGenDialog = () => {
  if (!scope.value.username) {
    error.value = '先在右上角「选择一个聊天记录」，生成要写进哪个会话。'
    return
  }
  genOpen.value = true
  genError.value = ''
  personaMessage.value = ''
  execResult.value = null
  // 默认从一个月前开始，并且默认 800 条（超过 300 条自动走分批生成+写入）
  if (!genStart.value) genStart.value = toLocalInput(Math.floor(Date.now() / 1000) - 30 * 86400)
  if (!genMax.value || genMax.value === 8) genMax.value = 800
  void loadMediaStats()
}

const generatePlan = async () => {
  if (genBusy.value || !scope.value.username) return
  const instruction = genInstruction.value.trim()
  if (!instruction) {
    genError.value = '先写一句要生成什么。'
    return
  }
  genBusy.value = true
  genError.value = ''
  execResult.value = null
  try {
    const plan = await api.aiPlan({
      account: scope.value.account || resolveAccount(),
      username: scope.value.username,
      chat_name: scope.value.name,
      instruction,
      start_time: fromLocalInput(genStart.value) || null,
      max_items: Math.min(300, Math.max(1, Math.round(Number(genMax.value) || 8)))
    })
    genItems.value = (plan?.messages || []).map((item) => ({ ...item }))
    if (!genItems.value.length) genError.value = '模型没有生成内容，换个说法再试。'
  } catch (err) {
    genError.value = String(err?.data?.detail?.message || err?.message || '生成失败')
  } finally {
    genBusy.value = false
  }
}

const learnPersona = async () => {
  if (genBusy.value || !scope.value.username) return
  genBusy.value = true
  genError.value = ''
  personaMessage.value = ''
  try {
    const result = await api.aiPersonaLearn({
      account: scope.value.account || resolveAccount(),
      username: scope.value.username,
      chat_name: scope.value.name,
      sample: 120
    })
    personaMessage.value = `已学习「${scope.value.name}」的说话风格并保存（${String(result?.persona || '').length} 字），下次生成会用它模仿。`
  } catch (err) {
    genError.value = String(err?.data?.detail?.message || err?.message || '学习失败')
  } finally {
    genBusy.value = false
  }
}

const runBulk = async () => {
  if (genBusy.value || !scope.value.username) return
  const total = Math.min(10000, Math.max(1, Math.round(Number(genMax.value) || 60)))
  const confirmed = window.confirm(
    `会分批生成约 ${total} 条并直接写进「${scope.value.name || scope.value.username}」的微信库。\n\n` +
      '每批 200 条、每批一次备份；需要先完全退出微信。继续？'
  )
  if (!confirmed) return
  genBusy.value = true
  genError.value = ''
  execResult.value = null
  try {
    const result = await api.aiBulk({
      account: scope.value.account || resolveAccount(),
      username: scope.value.username,
      chat_name: scope.value.name,
      instruction: genInstruction.value.trim(),
      total,
      batch_size: 200,
      start_time: fromLocalInput(genStart.value) || null,
      write: true
    })
    genItems.value = (result?.preview || []).map((item) => ({ ...item }))
    const write = result?.write || {}
    execResult.value = {
      written: write.written || 0,
      attempted: write.attempted || result?.generated || 0,
      stopped: !!write.stopped,
      results: write.results || []
    }
    personaMessage.value = `分批完成：生成 ${result?.generated || 0} 条，写入 ${write.written || 0} 条（${(result?.rounds || []).length} 轮生成）`
    if (!write.ok && write.error) genError.value = String(write.error)
  } catch (err) {
    genError.value = String(err?.data?.detail?.message || err?.message || '分批处理失败')
  } finally {
    genBusy.value = false
  }
}

const executePlan = async () => {
  if (genExecuting.value || !genItems.value.length) return
  const confirmed = window.confirm(
    `会把 ${genItems.value.length} 条消息写进「${scope.value.name || scope.value.username}」的微信库。\n\n` +
      '需要先完全退出微信；写入前自动备份，失败会回滚。继续？'
  )
  if (!confirmed) return
  genExecuting.value = true
  genError.value = ''
  execResult.value = null
  try {
    const result = await api.aiPlanExecute({
      account: scope.value.account || resolveAccount(),
      username: scope.value.username,
      items: genItems.value.map((item, index) => ({
        index: index + 1,
        sender: item.sender,
        type: item.type,
        content: item.content || '',
        create_time: item.create_time || null,
        offset_seconds: item.offset_seconds || 0
      })),
      confirm: true
    })
    execResult.value = result
    if (!result?.ok) {
      if (Array.isArray(result?.skipped) && result.skipped.length) {
        const kinds = [...new Set(result.skipped.map((row) => row.type))].join('、')
        personaMessage.value = `已跳过 ${result.skipped.length} 条（缺素材：${kinds}）`
      }
      const firstError = (result?.results || []).find((row) => !row.ok)
      if (firstError) {
        const label = firstError.batch ? `第 ${firstError.batch} 批` : '写入'
        genError.value = `${label}失败：${firstError.error || '未知错误'}`
      }
    }
  } catch (err) {
    genError.value = String(err?.data?.detail?.message || err?.message || '写入失败')
  } finally {
    genExecuting.value = false
  }
}

const send = () => {
  const text = draft.value.trim()
  if (!text) return
  draft.value = ''
  return ask(text)
}

onMounted(async () => {
  await loadConfig()
  try {
    await chatAccounts.ensureLoaded()
  } catch {
    /* 账号还没加载出来时，下面仍允许直接问通用问题 */
  }
  newThread()
  await loadSessions()
})
</script>

<style scoped>
.ai-page {
  display: flex;
  height: 100%;
  min-height: 0;
  gap: 12px;
  padding: 12px;
  color: var(--app-text-primary);
}

/* 左栏 */
.ai-side {
  display: flex;
  flex-direction: column;
  width: 232px;
  flex-shrink: 0;
  min-height: 0;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface-bg);
  overflow: hidden;
}
.ai-tabs {
  display: flex;
  gap: 4px;
  padding: 8px;
  border-bottom: 1px solid var(--app-border-soft);
}
.ai-tabs button {
  flex: 1;
  padding: 5px 0;
  border-radius: 6px;
  font-size: 12px;
  color: var(--app-text-secondary);
}
.ai-tabs button.is-active {
  background: var(--app-accent);
  color: #fff;
}
.ai-side-head {
  display: flex;
  gap: 6px;
  padding: 8px;
}
.ai-side-search {
  flex: 1;
  min-width: 0;
  padding: 5px 8px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  font-size: 12px;
  background: #fff;
  color: #222;
}
.ai-side-new {
  width: 28px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  font-size: 15px;
  line-height: 1;
  color: var(--app-text-secondary);
  background: #fff;
}
.ai-side-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 0 8px 8px;
}
.ai-side-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  padding: 7px 8px;
  border-radius: 6px;
  text-align: left;
}
.ai-side-item:hover {
  background: var(--app-surface-raised);
}
.ai-side-item.is-active {
  background: rgba(7, 183, 91, 0.12);
}
.ai-side-item-title {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ai-side-item-sub {
  font-size: 10px;
  color: var(--app-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ai-side-empty {
  padding: 10px 6px;
  font-size: 11px;
  line-height: 1.7;
  color: var(--app-text-muted);
}
.ai-task-item {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 6px 8px;
  font-size: 12px;
  line-height: 1.6;
}
.ai-task-text { flex: 1; min-width: 0; word-break: break-word; }
.ai-task-remove { color: var(--app-text-muted); font-size: 14px; line-height: 1; }

/* 右栏 */
.ai-main {
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
  flex-direction: column;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface-bg);
  overflow: hidden;
}
.ai-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--app-border-soft);
}
.ai-scope {
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 4px 10px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  text-align: left;
  background: #fff;
}
.ai-scope.is-empty {
  border-style: dashed;
}
.ai-scope-label { font-size: 12px; font-weight: 500; color: #222; }
.ai-scope-hint { font-size: 10px; color: var(--app-text-muted); }
.ai-head-right { display: flex; align-items: center; gap: 8px; }
.ai-ghost {
  padding: 4px 8px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  font-size: 11px;
  color: var(--app-text-secondary);
  background: #fff;
}
.ai-model { font-size: 11px; color: var(--app-text-muted); }

.ai-thread {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 14px;
}
.ai-welcome {
  max-width: 620px;
  margin: 8vh auto 0;
  text-align: center;
}
.ai-welcome h2 { font-size: 16px; font-weight: 600; }
.ai-welcome p { margin-top: 6px; font-size: 12px; line-height: 1.8; color: var(--app-text-muted); }
.ai-chips { display: flex; flex-wrap: wrap; gap: 8px; justify-content: center; margin-top: 14px; }
.ai-chip {
  padding: 6px 12px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  font-size: 12px;
  color: var(--app-text-primary);
  background: #fff;
}
.ai-chip:disabled { opacity: 0.45; cursor: not-allowed; }
.ai-warn { margin-top: 12px; font-size: 12px; color: #b45309; }
.ai-link { text-decoration: underline; }

.ai-list { display: flex; flex-direction: column; gap: 10px; }
.ai-row { display: flex; }
.ai-row.user { justify-content: flex-end; }
.ai-bubble {
  max-width: 82%;
  padding: 8px 12px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.75;
  background: var(--app-surface-raised);
}
.ai-row.user .ai-bubble { background: #07b75b; color: #fff; }
.ai-bubble-text { white-space: pre-wrap; word-break: break-word; }
.ai-bubble-meta { margin-top: 4px; font-size: 10px; opacity: 0.6; }
.ai-bubble-loading { color: var(--app-text-muted); }

.ai-error {
  margin: 0 12px 8px;
  padding: 8px 10px;
  border: 1px solid #fecaca;
  border-radius: 8px;
  background: #fef2f2;
  color: #b91c1c;
  font-size: 12px;
}
.ai-composer {
  display: flex;
  gap: 8px;
  padding: 10px 12px 12px;
  border-top: 1px solid var(--app-border-soft);
}
.ai-input {
  flex: 1;
  min-width: 0;
  padding: 9px 12px;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  font-size: 13px;
  background: #fff;
  color: #222;
}
.ai-send {
  padding: 0 18px;
  border-radius: 10px;
  font-size: 13px;
  color: #fff;
  background: #07b75b;
}
.ai-send:disabled { opacity: 0.5; }

/* 会话选择弹层 */
.ai-picker-mask {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.35);
}
.ai-picker {
  display: flex;
  flex-direction: column;
  width: min(560px, calc(100vw - 32px));
  max-height: 70vh;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface-bg);
  overflow: hidden;
}
.ai-picker-head {
  display: flex;
  gap: 8px;
  padding: 10px;
  border-bottom: 1px solid var(--app-border-soft);
}
.ai-picker-search {
  flex: 1;
  padding: 6px 10px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  font-size: 12px;
  background: #fff;
  color: #222;
}
.ai-picker-list { flex: 1; min-height: 0; overflow-y: auto; padding: 6px; }
.ai-picker-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  padding: 7px 10px;
  border-radius: 6px;
  text-align: left;
}
.ai-picker-item:hover { background: var(--app-surface-raised); }
.ai-picker-item.is-active { background: rgba(7, 183, 91, 0.12); }
.ai-picker-name { font-size: 12px; }
.ai-picker-sub { font-size: 10px; color: var(--app-text-muted); }
.ai-gen-media {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  color: var(--app-text-muted);
}
.ai-gen-media button {
  padding: 3px 8px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  font-size: 11px;
  background: #fff;
  color: var(--app-text-primary);
}
.ai-gen-media button:disabled { opacity: 0.5; }

/* 生成聊天记录 */
.ai-gen {
  display: flex;
  flex-direction: column;
  width: min(760px, calc(100vw - 32px));
  max-height: 82vh;
  border: 1px solid var(--app-border);
  border-radius: 10px;
  background: var(--app-surface-bg);
  overflow: hidden;
}
.ai-gen-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 12px;
  border-bottom: 1px solid var(--app-border-soft);
}
.ai-gen-head h3 { font-size: 14px; font-weight: 600; }
.ai-gen-head p { margin-top: 2px; font-size: 11px; color: var(--app-text-muted); }
.ai-gen-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ai-gen-label span,
.ai-gen-row span {
  display: block;
  margin-bottom: 4px;
  font-size: 11px;
  color: var(--app-text-secondary);
}
.ai-gen-row select {
  width: 100%;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  padding: 5px 8px;
  font-size: 12px;
  background: #fff;
  color: #222;
}
.ai-gen-meta {
  border: 1px solid var(--app-border);
  border-radius: 8px;
  padding: 8px;
  background: #fbfbfb;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 260px;
  overflow-y: auto;
}
.ai-gen-meta-head {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: 11px;
  color: var(--app-text-muted);
}
.ai-gen-meta-row {
  display: flex;
  gap: 6px;
  align-items: center;
}
.ai-gen-meta-thumb {
  width: 28px;
  height: 28px;
  object-fit: cover;
  border-radius: 4px;
  border: 1px solid var(--app-border);
  background: #fff;
  flex-shrink: 0;
}
.ai-gen-meta-thumb-empty {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--app-text-muted);
  font-size: 11px;
}
.ai-gen-meta-kind {
  width: 34px;
  font-size: 11px;
  color: var(--app-text-secondary);
}
.ai-gen-meta-id {
  width: 60px;
  font-size: 11px;
  font-family: ui-monospace, monospace;
  color: var(--app-text-muted);
}
.ai-gen-meta-row select { width: 84px; }
.ai-gen-meta-row input { flex: 1; }
.ai-gen-meta-row button { padding: 3px 8px; font-size: 11px; }

.ai-gen-warn {
  color: #b45309;
  font-size: 11px;
}

.ai-gen-note {
  display: block;
  padding-top: 4px;
  font-size: 11px;
  color: var(--app-text-muted);
}

.ai-gen-label textarea {
  width: 100%;
  resize: vertical;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 12px;
  line-height: 1.7;
  background: #fff;
  color: #222;
}
.ai-gen-row { display: flex; gap: 12px; }
.ai-gen-row label { flex: 1; }
.ai-gen-row input {
  width: 100%;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  padding: 5px 8px;
  font-size: 12px;
  background: #fff;
  color: #222;
}
.ai-gen-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.ai-gen-actions button {
  padding: 6px 12px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  font-size: 12px;
  background: #fff;
  color: var(--app-text-primary);
}
.ai-gen-actions button:disabled { opacity: 0.5; cursor: not-allowed; }
.ai-gen-actions .ai-gen-write { background: #07b75b; border-color: #07b75b; color: #fff; }
.ai-gen-error {
  padding: 8px 10px;
  border: 1px solid #fecaca;
  border-radius: 8px;
  background: #fef2f2;
  color: #b91c1c;
  font-size: 12px;
}
.ai-gen-ok {
  padding: 8px 10px;
  border: 1px solid #bbf7d0;
  border-radius: 8px;
  background: #f0fdf4;
  color: #15803d;
  font-size: 12px;
}
.ai-gen-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.ai-gen-table th {
  padding: 4px 6px;
  text-align: left;
  font-weight: 500;
  font-size: 11px;
  color: var(--app-text-muted);
  border-bottom: 1px solid var(--app-border-soft);
}
.ai-gen-table td { padding: 4px 6px; border-bottom: 1px solid var(--app-border-soft); vertical-align: middle; }
.ai-gen-input {
  width: 100%;
  padding: 3px 6px;
  border: 1px solid transparent;
  border-radius: 4px;
  font-size: 12px;
  background: transparent;
  color: inherit;
}
.ai-gen-input:focus { border-color: var(--app-border); background: #fff; }
.ai-gen-input:disabled { color: var(--app-text-muted); }
.ai-gen-del { color: var(--app-text-muted); font-size: 14px; }
.ai-gen-result { font-size: 12px; }
.ai-gen-result ul { margin-top: 4px; }
.ai-gen-result li { color: #15803d; }
.ai-gen-result li.err { color: #b91c1c; }
</style>
