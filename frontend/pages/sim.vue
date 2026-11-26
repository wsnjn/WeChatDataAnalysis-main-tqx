<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

const api = useApi()
const chatAccounts = useChatAccountsStore()

const drafts = ref<any[]>([])
const activeId = ref('')
const draft = ref<any>(null)
const loading = ref(false)
const busy = ref('')
const message = ref('')
const error = ref('')

// 新建 / 导入
const importText = ref('')
const importTitle = ref('')

// 导入真实会话
const contacts = ref<any[]>([])
const contactKeyword = ref('')
const targetUsername = ref('')
const restartWechat = ref(true)
const importMode = ref<'append' | 'replace'>('append')
const replaceConfirmText = ref('')
const importResult = ref<any>(null)

const canImport = computed(() => {
  if (!activeId.value || !targetUsername.value || !!busy.value) return false
  if (importMode.value === 'replace' && replaceConfirmText.value.trim() !== '确认清空') return false
  return true
})

const TYPE_LABEL: Record<string, string> = {
  text: '文字',
  image: '图片',
  sticker: '表情包',
  voice: '语音',
  call: '通话',
  video: '视频'
}

const filteredContacts = computed(() => {
  const kw = contactKeyword.value.trim()
  const list = contacts.value || []
  if (!kw) return list.slice(0, 40)
  return list.filter((c) => {
    const name = String(c.display_name || c.remark || c.nickname || c.username || '')
    return name.includes(kw) || String(c.username || '').includes(kw)
  }).slice(0, 40)
})

const formatTime = (ts: number | null | undefined) => {
  if (!ts) return '未设置'
  const d = new Date(Number(ts) * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

const toLocalInput = (ts: number | null | undefined) => {
  if (!ts) return ''
  const d = new Date(Number(ts) * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`
}

const fromLocalInput = (value: string) => {
  if (!value) return null
  const t = new Date(value).getTime()
  return Number.isFinite(t) ? Math.floor(t / 1000) : null
}

const loadDrafts = async () => {
  loading.value = true
  try {
    const data = await api.listSimDrafts()
    drafts.value = data?.items || []
    if (!activeId.value && drafts.value.length) await openDraft(drafts.value[0].id)
  } catch (e: any) {
    error.value = e?.message || '读取草稿失败'
  } finally {
    loading.value = false
  }
}

const openDraft = async (id: string) => {
  busy.value = '打开中'
  try {
    const data = await api.getSimDraft(id)
    draft.value = data?.draft || null
    activeId.value = id
    message.value = ''
    error.value = ''
  } catch (e: any) {
    error.value = e?.message || '读取草稿失败'
  } finally {
    busy.value = ''
  }
}

const createDraft = async () => {
  busy.value = '新建中'
  try {
    const data = await api.createSimDraft({ title: importTitle.value, text: importText.value })
    importText.value = ''
    importTitle.value = ''
    await loadDrafts()
    if (data?.draft?.id) await openDraft(data.draft.id)
  } catch (e: any) {
    error.value = e?.message || '新建失败'
  } finally {
    busy.value = ''
  }
}

const reparse = async () => {
  if (!activeId.value || !importText.value.trim()) return
  busy.value = '导入模板中'
  try {
    const data = await api.parseSimDraft(activeId.value, { text: importText.value, replace: true })
    draft.value = data?.draft || draft.value
    importText.value = ''
    message.value = `已导入 ${data?.parsed ?? 0} 条`
    await loadDrafts()
  } catch (e: any) {
    error.value = e?.message || '导入失败'
  } finally {
    busy.value = ''
  }
}

const saveDraft = async () => {
  if (!activeId.value || !draft.value) return
  busy.value = '保存中'
  try {
    const data = await api.saveSimDraft(activeId.value, {
      title: draft.value.title,
      peer_name: draft.value.peer_name,
      messages: draft.value.messages
    })
    draft.value = data?.draft || draft.value
    message.value = '已保存'
  } catch (e: any) {
    error.value = e?.message || '保存失败'
  } finally {
    busy.value = ''
  }
}

const editContent = (index: number) => {
  const msg = draft.value?.messages?.[index]
  if (!msg) return
  const next = window.prompt('消息内容', String(msg.content || ''))
  if (next === null) return
  msg.content = next
}

const editTime = (index: number) => {
  const msg = draft.value?.messages?.[index]
  if (!msg) return
  const next = window.prompt('时间（YYYY-MM-DD HH:MM）', formatTime(msg.create_time))
  if (next === null) return
  const ts = fromLocalInput(String(next).replace(' ', 'T'))
  if (ts) msg.create_time = ts
}

const changeType = (index: number) => {
  const msg = draft.value?.messages?.[index]
  if (!msg) return
  const next = window.prompt('类型：text / image / sticker / voice / call / video', msg.type || 'text')
  if (next === null) return
  const value = String(next).trim().toLowerCase()
  if (TYPE_LABEL[value]) msg.type = value
}

const toggleSender = (index: number) => {
  const msg = draft.value?.messages?.[index]
  if (!msg) return
  msg.sender = msg.sender === 'me' ? 'peer' : 'me'
}

const removeMessage = (index: number) => {
  draft.value?.messages?.splice(index, 1)
}

const addMessage = (sender: string) => {
  if (!draft.value) return
  const list = draft.value.messages || []
  const last = list[list.length - 1]
  draft.value.messages = [
    ...list,
    {
      id: `m${Date.now()}`,
      sender,
      type: 'text',
      content: '',
      create_time: last?.create_time ? Number(last.create_time) + 60 : Math.floor(Date.now() / 1000)
    }
  ]
}

const loadContacts = async () => {
  try {
    const data = await api.listChatContacts({ account: chatAccounts.selectedAccount, limit: 500, include_friends: true, include_groups: true, refresh: true })
    contacts.value = data?.contacts || data?.items || []
  } catch (e: any) {
    error.value = e?.message || '读取好友失败'
  }
}

const doImport = async () => {
  if (!activeId.value || !targetUsername.value) return
  const count = draft.value?.messages?.length || 0
  const replace = importMode.value === 'replace'
  const tip = replace
    ? `⚠ 会先清空这个会话的全部历史消息，再写入 ${count} 条。\n（写前会自动备份 message_0.db）\n\n确定继续？`
    : `把 ${count} 条消息追加到这个会话？\n导入会写入微信库（自动退出并重启微信）。`
  if (!window.confirm(tip)) return
  busy.value = replace ? '清空并写入中（自动退微信）' : '导入中（自动退微信）'
  importResult.value = null
  try {
    const data = await api.importSimDraft(activeId.value, {
      account: chatAccounts.selectedAccount,
      username: targetUsername.value,
      mode: importMode.value,
      confirm: true,
      restart_wechat: restartWechat.value
    })
    importResult.value = data
    message.value = `已写入 ${data?.written ?? 0} / ${data?.attempted ?? 0} 条`
  } catch (e: any) {
    error.value = e?.message || '导入失败'
  } finally {
    busy.value = ''
  }
}

onMounted(async () => {
  await chatAccounts.ensureLoaded()
  await loadDrafts()
  await loadContacts()
})
</script>

<template>
  <div class="sim-page">
    <header class="sim-head">
      <h1>模拟聊天</h1>
      <p class="sim-sub">本地写草稿、随便改，确认后再导入到真实好友会话</p>
    </header>

    <div v-if="error" class="sim-alert sim-alert--err">{{ error }}</div>
    <div v-if="message" class="sim-alert sim-alert--ok">{{ message }}</div>
    <div v-if="busy" class="sim-alert sim-alert--info">{{ busy }}…</div>

    <div class="sim-body">
      <!-- 左：草稿 -->
      <aside class="sim-side">
        <div class="sim-card">
          <h2>新建 / 导入模板</h2>
          <input v-model="importTitle" class="sim-input" placeholder="标题（可留空）" />
          <textarea
            v-model="importText"
            class="sim-textarea"
            rows="6"
            placeholder="粘贴模板文本，例如：&#10;## == 2025-06-06 14:20 ==&#10;我：晚上八点开播行吗&#10;小锤子：可以&#10;我：[图片: 封面草稿]"
          />
          <div class="sim-row">
            <button class="sim-btn sim-btn--primary" :disabled="!!busy" @click="createDraft">新建草稿</button>
            <button class="sim-btn" :disabled="!activeId || !importText.trim() || !!busy" @click="reparse">导入到当前草稿</button>
          </div>
        </div>

        <div class="sim-card sim-card--grow">
          <h2>草稿列表</h2>
          <div v-if="loading" class="sim-muted">读取中…</div>
          <ul v-else class="sim-list">
            <li v-for="item in drafts" :key="item.id" :class="['sim-list-item', { active: item.id === activeId }]" @click="openDraft(item.id)">
              <span class="sim-list-title">{{ item.title || item.id }}</span>
              <span class="sim-list-meta">{{ item.message_count }} 条</span>
            </li>
            <li v-if="!drafts.length" class="sim-muted">还没有草稿</li>
          </ul>
        </div>
      </aside>

      <!-- 中：聊天窗口 -->
      <section class="sim-chat">
        <div class="sim-chat-head">
          <input v-if="draft" v-model="draft.title" class="sim-input sim-input--inline" placeholder="草稿标题" />
          <input v-if="draft" v-model="draft.peer_name" class="sim-input sim-input--inline" placeholder="对方名字（占位，导入时用真实好友名）" />
          <button class="sim-btn" :disabled="!draft || !!busy" @click="saveDraft">保存</button>
        </div>

        <div v-if="!draft" class="sim-empty">左侧新建一个草稿，或点选已有草稿</div>

        <div v-else class="sim-messages">
          <div class="sim-add-row">
            <button class="sim-btn sim-btn--mini" @click="addMessage('me')">+ 我发一条</button>
            <button class="sim-btn sim-btn--mini" @click="addMessage('peer')">+ 对方发一条</button>
          </div>

          <div
            v-for="(msg, index) in draft.messages"
            :key="msg.id || index"
            :class="['sim-msg', msg.sender === 'me' ? 'sim-msg--me' : 'sim-msg--peer']"
          >
            <div class="sim-msg-meta">
              <span class="sim-msg-time">{{ formatTime(msg.create_time) }}</span>
              <span class="sim-msg-type">{{ TYPE_LABEL[msg.type] || msg.type }}</span>
            </div>
            <div class="sim-bubble">
              <template v-if="msg.type === 'text'">{{ msg.content }}</template>
              <template v-else>[{{ TYPE_LABEL[msg.type] }}: {{ msg.content }}]</template>
            </div>
            <div class="sim-msg-actions">
              <button @click="editContent(index)">改内容</button>
              <button @click="editTime(index)">改时间</button>
              <button @click="changeType(index)">改类型</button>
              <button @click="toggleSender(index)">换说话人</button>
              <button class="danger" @click="removeMessage(index)">删除</button>
            </div>
          </div>
        </div>
      </section>

      <!-- 右：导入 -->
      <aside class="sim-side sim-side--right">
        <div class="sim-card">
          <h2>导入到好友</h2>
          <input v-model="contactKeyword" class="sim-input" placeholder="搜好友名字 / wxid" />
          <select v-model="targetUsername" class="sim-select">
            <option value="">选择目标会话</option>
            <option v-for="c in filteredContacts" :key="c.username" :value="c.username">
              {{ c.display_name || c.remark || c.nickname || c.username }}
            </option>
          </select>
          <label class="sim-check">
            <input v-model="restartWechat" type="checkbox" /> 写完自动重启微信
          </label>
          <div class="sim-modes">
            <label class="sim-check">
              <input v-model="importMode" type="radio" value="append" /> 追加到现有记录后面
            </label>
            <label class="sim-check">
              <input v-model="importMode" type="radio" value="replace" /> 清空该会话后重写
            </label>
          </div>
          <input
            v-if="importMode === 'replace'"
            v-model="replaceConfirmText"
            class="sim-input"
            placeholder="输入「确认清空」才能执行"
          />
          <button class="sim-btn sim-btn--primary" :disabled="!canImport" @click="doImport">
            {{ importMode === 'replace' ? '清空并导入' : '导入' }} {{ draft?.messages?.length || 0 }} 条
          </button>
          <div v-if="importResult" class="sim-result">
            <div>写入 {{ importResult.written ?? 0 }} / {{ importResult.attempted ?? 0 }}</div>
            <div v-for="(step, i) in importResult.auto_steps || []" :key="i" class="sim-result-step">
              {{ step.step }}：{{ step.method || step.reason || (step.ok ? 'ok' : '') }}
            </div>
            <div v-if="importResult.skipped?.length" class="sim-result-step">
              跳过 {{ importResult.skipped.length }} 条：{{ importResult.skipped[0]?.reason || '' }}
            </div>
          </div>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.sim-page { display: flex; flex-direction: column; gap: 12px; padding: 16px; height: 100%; }
.sim-head h1 { font-size: 18px; font-weight: 600; }
.sim-sub { font-size: 12px; color: #6b7280; margin-top: 2px; }
.sim-alert { padding: 8px 12px; border-radius: 8px; font-size: 12px; }
.sim-alert--err { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.sim-alert--ok { background: #f0fdf4; color: #15803d; border: 1px solid #bbf7d0; }
.sim-alert--info { background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe; }
.sim-body { display: flex; gap: 12px; flex: 1; min-height: 0; }
.sim-side { width: 260px; display: flex; flex-direction: column; gap: 12px; min-height: 0; }
.sim-side--right { width: 240px; }
.sim-card { background: #fff; border: 1px solid #e5e7eb; border-radius: 10px; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
.sim-card--grow { flex: 1; min-height: 0; }
.sim-card h2 { font-size: 13px; font-weight: 600; color: #374151; }
.sim-input, .sim-select, .sim-textarea { border: 1px solid #d1d5db; border-radius: 6px; padding: 6px 8px; font-size: 12px; width: 100%; }
.sim-input--inline { flex: 1; }
.sim-textarea { resize: vertical; font-family: inherit; }
.sim-row { display: flex; gap: 6px; }
.sim-btn { border: 1px solid #d1d5db; background: #fff; border-radius: 6px; padding: 6px 10px; font-size: 12px; cursor: pointer; }
.sim-btn:disabled { opacity: .5; cursor: not-allowed; }
.sim-btn--primary { background: #2563eb; border-color: #2563eb; color: #fff; }
.sim-btn--mini { padding: 3px 8px; font-size: 11px; }
.sim-list { list-style: none; padding: 0; margin: 0; overflow: auto; }
.sim-list-item { padding: 6px 8px; border-radius: 6px; cursor: pointer; display: flex; justify-content: space-between; font-size: 12px; }
.sim-list-item:hover { background: #f3f4f6; }
.sim-list-item.active { background: #eff6ff; color: #1d4ed8; }
.sim-list-meta { color: #9ca3af; font-size: 11px; }
.sim-muted { color: #9ca3af; font-size: 12px; }
.sim-chat { flex: 1; min-width: 0; background: #fff; border: 1px solid #e5e7eb; border-radius: 10px; display: flex; flex-direction: column; }
.sim-chat-head { display: flex; gap: 8px; padding: 10px; border-bottom: 1px solid #f3f4f6; }
.sim-empty { flex: 1; display: flex; align-items: center; justify-content: center; color: #9ca3af; font-size: 13px; }
.sim-messages { flex: 1; overflow: auto; padding: 12px; display: flex; flex-direction: column; gap: 10px; }
.sim-add-row { display: flex; gap: 6px; justify-content: center; }
.sim-msg { display: flex; flex-direction: column; gap: 3px; max-width: 72%; }
.sim-msg--me { align-self: flex-end; align-items: flex-end; }
.sim-msg--peer { align-self: flex-start; align-items: flex-start; }
.sim-msg-meta { font-size: 10px; color: #9ca3af; display: flex; gap: 6px; }
.sim-bubble { padding: 6px 10px; border-radius: 10px; font-size: 13px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
.sim-msg--me .sim-bubble { background: #2563eb; color: #fff; }
.sim-msg--peer .sim-bubble { background: #f3f4f6; color: #111827; }
.sim-msg-actions { display: flex; gap: 6px; font-size: 10px; opacity: 0; transition: opacity .15s; }
.sim-msg:hover .sim-msg-actions { opacity: 1; }
.sim-msg-actions button { background: none; border: none; color: #6b7280; cursor: pointer; padding: 0; }
.sim-msg-actions button:hover { color: #2563eb; }
.sim-msg-actions button.danger:hover { color: #dc2626; }
.sim-check { font-size: 12px; color: #374151; display: flex; align-items: center; gap: 6px; }
.sim-modes { display: flex; flex-direction: column; gap: 4px; padding: 6px 0; border-top: 1px dashed #e5e7eb; }
.sim-result { font-size: 11px; color: #374151; background: #f9fafb; border-radius: 6px; padding: 8px; display: flex; flex-direction: column; gap: 3px; }
.sim-result-step { color: #6b7280; }
</style>
