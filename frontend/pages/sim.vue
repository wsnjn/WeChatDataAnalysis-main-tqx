<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'

const api = useApi()
const chatAccounts = useChatAccountsStore()

const drafts = ref<any[]>([])
const activeId = ref('')
const draft = ref<any>(null)
const loading = ref(false)
const busy = ref('')
const message = ref('')
const error = ref('')

const importText = ref('')
const importTitle = ref('')

const contacts = ref<any[]>([])
const contactKeyword = ref('')
const targetUsername = ref('')
const restartWechat = ref(true)
const importMode = ref<'append' | 'replace'>('append')
const replaceConfirmText = ref('')
const importResult = ref<any>(null)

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

const canImport = computed(() => {
  if (!activeId.value || !targetUsername.value || !!busy.value) return false
  if (importMode.value === 'replace' && replaceConfirmText.value.trim() !== '确认清空') return false
  return true
})

// 媒体筛选：用来快速定位「哪里发了图片/表情包/通话」
const filterType = ref<'all' | 'text' | 'image' | 'sticker' | 'voice' | 'call'>('all')
const jumpHighlight = ref(-1)

const typeCounts = computed(() => {
  const list = draft.value?.messages || []
  const out: Record<string, number> = { text: 0, image: 0, sticker: 0, voice: 0, call: 0, video: 0 }
  for (const m of list) {
    const key = String(m.type || 'text')
    out[key] = (out[key] || 0) + 1
  }
  return out
})

const filteredEntries = computed(() => {
  const list = draft.value?.messages || []
  if (filterType.value === 'all') return []
  return list
    .map((msg: any, index: number) => ({ msg, index }))
    .filter(({ msg }: any) => String(msg.type || 'text') === filterType.value)
})

const jumpToMessage = async (index: number) => {
  filterType.value = 'all'
  jumpHighlight.value = index
  await nextTick()
  const el = document.getElementById(`sim-msg-${index}`)
  if (el) el.scrollIntoView({ block: 'center', behavior: 'smooth' })
  window.setTimeout(() => {
    if (jumpHighlight.value === index) jumpHighlight.value = -1
  }, 2200)
}

const formatTime = (ts: number | null | undefined) => {
  if (!ts) return ''
  const d = new Date(Number(ts) * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

const fromLocalInput = (value: string) => {
  if (!value) return null
  const t = new Date(value).getTime()
  return Number.isFinite(t) ? Math.floor(t / 1000) : null
}

const avatarText = (msg: any) => {
  if (msg.sender === 'me') return '我'
  return String(draft.value?.peer_name || '主播').slice(0, 1)
}

const showDivider = (index: number) => {
  const list = draft.value?.messages || []
  const cur = list[index]
  if (!cur?.create_time) return index === 0
  if (index === 0) return true
  const prev = list[index - 1]
  if (!prev?.create_time) return true
  return Number(cur.create_time) - Number(prev.create_time) > 300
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

const fillMedia = async () => {
  if (!activeId.value) return
  const ok = window.confirm('按上下文补表情包 / 图片 / 语音 / 通话？\n\n· 会先清掉上次自动补的媒体再重新补\n· 表情包跟在应答/夸奖后面，图片跟在封面·数据话题后，语音在深夜，通话在着急时')
  if (!ok) return
  busy.value = '补媒体中'
  try {
    const res = await api.fillMediaSimDraft(activeId.value, { max_media: 240, min_gap: 4, replace_existing: true })
    if (res?.draft) draft.value = res.draft
    const added = res?.added || {}
    message.value = `已补：表情包 ${added.sticker || 0} / 图片 ${added.image || 0} / 语音 ${added.voice || 0} / 通话 ${added.call || 0}`
  } catch (e: any) {
    error.value = e?.message || '补媒体失败'
  } finally {
    busy.value = ''
  }
}

const aiRewrite = async () => {
  if (!activeId.value) return
  const ok = window.confirm('用 AI 按上下文重写读不通的句子？\n\n· 只改明显乱码的行，读得通的原样保留\n· 会分批发给模型，1454 条约需 2 分钟\n· 改写后建议先浏览一遍再导入')
  if (!ok) return
  busy.value = 'AI 重写中（几分钟）'
  try {
    const res = await api.aiRewriteSimDraft(activeId.value, { batch_size: 40, max_lines: 1500 })
    if (res?.draft) draft.value = res.draft
    message.value = `AI 改写了 ${res?.changed ?? 0} 条`
  } catch (e: any) {
    error.value = e?.message || 'AI 重写失败'
  } finally {
    busy.value = ''
  }
}

const normalizeTexts = async (scope: 'all' | 'garbled' = 'all') => {  if (!activeId.value) return
  busy.value = scope === 'garbled' ? '修乱码中' : '修正错别字/繁体中'
  try {
    const preview = await api.normalizeSimDraft(activeId.value, { scope, dry_run: true })
    const count = preview?.changed ?? 0
    if (!count) {
      message.value = '没有需要修的内容'
      return
    }
    const samples = (preview?.samples || []).slice(0, 3)
      .map((s: any) => `· ${s.before} → ${s.after}`).join('\n')
    if (!window.confirm(`会修改 ${count} 条消息：\n\n${samples}\n\n确定应用？`)) return
    const res = await api.normalizeSimDraft(activeId.value, { scope, dry_run: false })
    if (res?.draft) draft.value = res.draft
    message.value = `已修正 ${res?.changed ?? 0} 条`
  } catch (e: any) {
    error.value = e?.message || '修正失败'
  } finally {
    busy.value = ''
  }
}

// Electron 里没有 window.prompt，所以改成页内编辑（原生弹窗在桌面端直接返回 null）
// 用独立 ref；编辑目标用 **消息 id** 定位，不用下标 —— 改时间会触发重排，
// 下标会错位，之前就出现「写进去的内容和气泡显示的不一样」（写到了别的消息上）
const editIndex = ref(-1)
const editId = ref('')
const editField = ref<'content' | 'time' | 'type'>('content')
const editValue = ref('')

const findMessageById = (id: string) => {
  const list = draft.value?.messages || []
  return list.find((m: any) => String(m?.id) === String(id)) || null
}

const beginEdit = (index: number, field: 'content' | 'time' | 'type') => {
  const msg = draft.value?.messages?.[index]
  if (!msg) return
  editIndex.value = index
  editId.value = String(msg.id || '')
  editField.value = field
  editValue.value = field === 'content'
    ? String(msg.content || '')
    : field === 'time'
      ? (formatTime(msg.create_time) || '2025-06-06 21:12')
      : String(msg.type || 'text')
}

const cancelEdit = () => {
  editIndex.value = -1
  editId.value = ''
  editValue.value = ''
}

const commitEdit = () => {
  const field = editField.value
  const value = editValue.value
  // 优先按 id 找目标，找不到才退回下标
  const msg = (editId.value ? findMessageById(editId.value) : null)
    || draft.value?.messages?.[editIndex.value]
  if (msg) {
    if (field === 'content') {
      msg.content = value
    } else if (field === 'time') {
      const ts = fromLocalInput(String(value).replace(' ', 'T'))
      if (ts) {
        msg.create_time = ts
        sortMessages()
        message.value = '时间已改，已按时间重排（记得点「保存」写回文件）'
      }
    } else {
      const next = String(value || '').trim().toLowerCase()
      if (TYPE_LABEL[next]) msg.type = next
    }
    message.value = '已修改（记得点「保存」写回文件）'
  }
  cancelEdit()
}

const fillNow = () => {
  editValue.value = formatTime(Math.floor(Date.now() / 1000))
}

const editContent = (index: number) => beginEdit(index, 'content')
const editTime = (index: number) => beginEdit(index, 'time')
const changeType = (index: number) => beginEdit(index, 'type')

// 改完时间要按时间重排，否则界面上顺序和实际写入顺序不一致
const sortMessages = () => {
  const list = draft.value?.messages
  if (!Array.isArray(list) || list.length < 2) return
  const indexed = list.map((msg, i) => ({ msg, i }))
  indexed.sort((a, b) => {
    const ta = Number(a.msg.create_time || 0)
    const tb = Number(b.msg.create_time || 0)
    if (ta !== tb) return ta - tb
    return a.i - b.i // 同一秒保持原顺序
  })
  draft.value!.messages = indexed.map((x) => x.msg)
}

const onSortByTime = () => {
  sortMessages()
  message.value = '已按时间重排'
}

// 图片气泡显示真实照片：草稿里绑定的 media 决定显示哪张
const accountForUrl = () => encodeURIComponent(String(chatAccounts.selectedAccount || ''))
const mediaUrl = (msg: any) => {
  const media = msg?.media || null
  if (!media || !media.md5) return ''
  const acc = accountForUrl()
  if (media.mode === 'clone' && media.src_chat && media.src_local_id) {
    return `/api/chat/media/image?account=${acc}&username=${encodeURIComponent(media.src_chat)}&local_id=${media.src_local_id}&md5=${media.md5}`
  }
  if (media.mode === 'library') {
    return `/api/images/preview?account=${acc}&md5=${media.md5}`
  }
  if (media.kind === 'sticker' || media.mode === 'sticker') {
    return `/api/chat/media/emoji?account=${acc}&md5=${media.md5}`
  }
  return ''
}

// 选图器：点开弹网格，直接挑想要的那张（比一个个换快）
const pickerOpen = ref(false)
const pickerKind = ref<'image' | 'sticker'>('image')
const pickerLoading = ref(false)
const pickerItems = ref<any[]>([])
const pickerTarget = ref<any>(null)
const pickerQuery = ref('')

const pickerShown = computed(() => {
  const kw = String(pickerQuery.value || '').trim().toLowerCase()
  if (!kw) return pickerItems.value
  return (pickerItems.value || []).filter((it: any) =>
    String(it.md5 || '').toLowerCase().includes(kw) || String(it.caption || '').toLowerCase().includes(kw))
})

const openPicker = async (msg: any) => {
  if (!msg?.id) return
  pickerTarget.value = msg
  pickerKind.value = String(msg.type) === 'sticker' ? 'sticker' : 'image'
  pickerQuery.value = ''
  pickerOpen.value = true
  pickerLoading.value = true
  pickerItems.value = []
  try {
    const res = await api.simMediaCandidates(pickerKind.value)
    pickerItems.value = res?.items || []
  } catch (e: any) {
    error.value = e?.message || '素材列表加载失败'
  } finally {
    pickerLoading.value = false
  }
}

const chooseMedia = async (item: any) => {
  const msg = pickerTarget.value
  if (!msg?.id || !item?.md5) return
  try {
    const res = await api.simMediaSet(activeId.value, msg.id, item.md5, pickerKind.value)
    if (res?.media) msg.media = res.media
    message.value = '已换成选中的这张（记得点「保存」）'
    pickerOpen.value = false
  } catch (e: any) {
    error.value = e?.message || '换图失败'
  }
}

const pickerPreview = (item: any) => {
  const acc = accountForUrl()
  const md5 = String(item?.md5 || '')
  if (!md5) return ''
  if (pickerKind.value === 'sticker') return `/api/chat/media/emoji?account=${acc}&md5=${md5}`
  if (item?.mode === 'clone' && item?.src_chat) {
    return `/api/chat/media/image?account=${acc}&username=${encodeURIComponent(item.src_chat)}&local_id=${item.src_local_id}&md5=${md5}`
  }
  return `/api/images/preview?account=${acc}&md5=${md5}`
}

const nextMedia = async (msg: any) => {
  if (!activeId.value || !msg?.id) return
  try {
    const res = await api.simMediaNext(activeId.value, msg.id, 1)
    if (res?.media) msg.media = res.media
    message.value = res ? `已换成第 ${res.index + 1} / ${res.total} 张` : ''
  } catch (e: any) {
    error.value = e?.message || '换图失败'
  }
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
  sortMessages()
}

const loadContacts = async () => {
  try {
    const data = await api.listChatContacts({ account: chatAccounts.selectedAccount, limit: 500, include_friends: true, include_groups: true, refresh: true })
    contacts.value = data?.contacts || data?.items || []
  } catch (e: any) {
    error.value = e?.message || '读取好友失败'
  }
}

const importProgress = ref<any>(null)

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
  importProgress.value = { percent: 0, status: 'starting', done: 0, total: count }
  try {
    const started = await api.importSimDraftJob(activeId.value, {
      account: chatAccounts.selectedAccount,
      username: targetUsername.value,
      mode: importMode.value,
      confirm: true,
      restart_wechat: restartWechat.value
    })
    const jobId = started?.job_id
    if (!jobId) throw new Error('没有拿到任务 id')

    // 轮询进度：1500 条要 10 分钟左右，不能让前端干等超时
    for (let i = 0; i < 1500; i += 1) {
      await new Promise((r) => setTimeout(r, 2000))
      const res = await api.getSimImportJob(jobId)
      const job = res?.job || {}
      importProgress.value = {
        percent: Number(job.percent || 0),
        status: String(job.status || 'running'),
        done: Number(job.done || 0),
        total: Number(job.total || count),
        error: String(job.error || '')
      }
      if (job.status === 'done' || job.status === 'failed') {
        const skippedCount = Number(job.result?.skipped || 0)
        importResult.value = {
          written: job.written ?? 0,
          attempted: job.total ?? count,
          skipped: skippedCount ? new Array(skippedCount) : [],
          auto_steps: []
        }
        if (job.status === 'done') message.value = `已写入 ${job.written ?? 0} / ${job.total ?? count} 条`
        else error.value = job.error || '导入失败'
        break
      }
    }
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
            rows="5"
            placeholder="粘贴模板文本，例如：&#10;## == 2025-06-06 14:20 ==&#10;我：晚上八点开播行吗&#10;小锤子：可以&#10;我：[图片: 封面草稿]"
          />
          <div class="sim-row">
            <button class="sim-btn sim-btn--primary" :disabled="!!busy" @click="createDraft">新建草稿</button>
            <button class="sim-btn" :disabled="!activeId || !importText.trim() || !!busy" @click="reparse">导入到当前</button>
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

      <!-- 中：聊天窗口（与真实聊天页同一套气泡样式） -->
      <section class="sim-chat">
        <div class="sim-chat-head">
          <input v-if="draft" v-model="draft.title" class="sim-input sim-input--inline" placeholder="草稿标题" />
          <input v-if="draft" v-model="draft.peer_name" class="sim-input sim-input--inline" placeholder="对方名字（占位）" />
          <button class="sim-btn" :disabled="!draft || !!busy" @click="saveDraft">保存</button>
          <button class="sim-btn" :disabled="!draft || !!busy" title="繁体转简体 + 常见 OCR 错字 + 标点空格整理" @click="normalizeTexts('all')">
            修错字/繁体
          </button>
          <button class="sim-btn" :disabled="!draft || !!busy" title="只处理疑似 OCR 乱码的行" @click="normalizeTexts('garbled')">
            只修乱码
          </button>
          <button class="sim-btn" :disabled="!draft || !!busy" title="用 AI 按上下文重写读不通的句子" @click="aiRewrite">
            AI 重写乱码
          </button>
          <button class="sim-btn" :disabled="!draft || !!busy" title="按上下文自动补表情包/图片/语音/通话" @click="fillMedia">
            补媒体
          </button>
          <button class="sim-btn" :disabled="!draft || !!busy" title="按 create_time 重新排序（改完时间会自动排，这里可手动触发）" @click="onSortByTime">
            按时间重排
          </button>
        </div>

        <div v-if="!draft" class="sim-empty">左侧新建一个草稿，或点选已有草稿</div>

        <template v-else>
          <!-- 筛选条：快速定位图片/表情包/语音/通话 -->
          <div class="sim-filter">
            <button :class="['sim-filter-btn', { active: filterType === 'all' }]" @click="filterType = 'all'">
              全部 {{ draft.messages?.length || 0 }}
            </button>
            <button :class="['sim-filter-btn', { active: filterType === 'image' }]" @click="filterType = 'image'">
              图片 {{ typeCounts.image || 0 }}
            </button>
            <button :class="['sim-filter-btn', { active: filterType === 'sticker' }]" @click="filterType = 'sticker'">
              表情包 {{ typeCounts.sticker || 0 }}
            </button>
            <button :class="['sim-filter-btn', { active: filterType === 'voice' }]" @click="filterType = 'voice'">
              语音 {{ typeCounts.voice || 0 }}
            </button>
            <button :class="['sim-filter-btn', { active: filterType === 'call' }]" @click="filterType = 'call'">
              通话 {{ typeCounts.call || 0 }}
            </button>
            <button :class="['sim-filter-btn', { active: filterType === 'text' }]" @click="filterType = 'text'">
              文字 {{ typeCounts.text || 0 }}
            </button>
          </div>

          <!-- 筛选结果列表：一条一行，点一下就跳到聊天里那条 -->
          <div v-if="filterType !== 'all'" class="sim-filter-list">
            <div v-if="!filteredEntries.length" class="sim-empty sim-empty--small">
              这个草稿里还没有「{{ TYPE_LABEL[filterType] || filterType }}」，可以在上面点「补媒体」
            </div>
            <div
              v-for="entry in filteredEntries"
              :key="entry.index"
              class="sim-filter-item"
              @click="jumpToMessage(entry.index)"
            >
              <span class="sim-filter-time">{{ formatTime(entry.msg.create_time) }}</span>
              <span class="sim-filter-who">{{ entry.msg.sender === 'me' ? '我' : (draft.peer_name || '对方') }}</span>
              <span class="sim-filter-tag">{{ TYPE_LABEL[entry.msg.type] }}</span>
              <span class="sim-filter-text">{{ entry.msg.content || '（空）' }}</span>
              <span class="sim-filter-go">定位 →</span>
            </div>
          </div>

          <div v-else class="sim-messages">
            <div class="sim-add-row">
              <button class="sim-btn sim-btn--mini" @click="addMessage('me')">+ 我发一条</button>
              <button class="sim-btn sim-btn--mini" @click="addMessage('peer')">+ 对方发一条</button>
            </div>

            <div
              v-for="(msg, index) in draft.messages"
              :id="`sim-msg-${index}`"
              :key="msg.id || index"
              class="mb-4 sim-row-msg"
              :class="{ 'sim-row-highlight': jumpHighlight === index }"
            >
              <div v-if="showDivider(index)" class="flex justify-center mb-3">
                <div class="message-time-divider px-2.5 py-0.5 text-xs">{{ formatTime(msg.create_time) || '未设置时间' }}</div>
              </div>

              <div class="flex items-center" :class="msg.sender === 'me' ? 'justify-end' : 'justify-start'">
                <div class="flex items-start max-w-md" :class="msg.sender === 'me' ? 'flex-row-reverse' : ''">
                  <div
                    class="message-avatar h-[34px] w-[34px] flex-shrink-0 overflow-hidden rounded-md bg-gray-300"
                    :class="msg.sender === 'me' ? 'ml-2.5' : 'mr-2.5'"
                  >
                    <div class="w-full h-full flex items-center justify-center text-white text-xs font-bold">
                      {{ avatarText(msg) }}
                    </div>
                  </div>

                  <div class="flex flex-col relative group" :class="msg.sender === 'me' ? 'items-end' : 'items-start'">
                    <div
                      class="px-3 py-1.5 text-[13px] max-w-sm relative msg-bubble whitespace-pre-wrap break-words leading-relaxed"
                      :class="msg.sender === 'me' ? 'bg-[#95EC69] text-black bubble-tail-r' : 'bg-white text-gray-800 bubble-tail-l'"
                    >
                      <template v-if="msg.type === 'text'">{{ msg.content || '（空）' }}</template>
                      <template v-else-if="msg.type === 'image' && mediaUrl(msg)">
                        <div class="sim-img-wrap" @click="openPicker(msg)" :title="'点击选图：' + (msg.content || '')">
                          <img class="sim-img" :src="mediaUrl(msg)" :alt="msg.content || '图片'" loading="lazy" />
                          <span class="sim-img-hint">选</span>
                        </div>
                        <div class="sim-media-caption">{{ msg.content }}</div>
                      </template>
                      <template v-else-if="msg.type === 'sticker' && mediaUrl(msg)">
                        <div class="sim-img-wrap" @click="openPicker(msg)" :title="'点击选表情：' + (msg.content || '')">
                          <img class="sim-sticker" :src="mediaUrl(msg)" :alt="msg.content || '表情'" loading="lazy" />
                          <span class="sim-img-hint">选</span>
                        </div>
                        <div class="sim-media-caption">{{ msg.content }}</div>
                      </template>
                      <template v-else>
                        <span class="sim-media-tag">{{ TYPE_LABEL[msg.type] }}</span>
                        <span>{{ msg.content }}</span>
                      </template>
                    </div>

                    <div class="sim-msg-actions">
                      <button type="button" @click="editContent(index)">改内容</button>
                      <button type="button" @click="editTime(index)">改时间</button>
                      <button type="button" @click="changeType(index)">改类型</button>
                      <button type="button" @click="toggleSender(index)">换说话人</button>
                      <button type="button" class="danger" @click="removeMessage(index)">删除</button>
                    </div>

                    <!-- 页内编辑：Electron 没有 window.prompt，只能用这种 -->
                    <div v-if="editIndex === index" class="sim-inline-edit" @click.stop>
                      <div class="sim-inline-title">
                        {{ editField === 'content' ? '改内容' : editField === 'time' ? '改时间' : '改类型' }}
                      </div>
                      <textarea
                        v-if="editField === 'content'"
                        v-model="editValue"
                        class="sim-inline-input"
                        rows="3"
                        placeholder="输入消息内容"
                      />
                      <template v-else-if="editField === 'time'">
                        <input v-model="editValue" type="text" class="sim-inline-input" placeholder="2025-06-06 21:12" />
                        <div class="sim-inline-hint">格式：YYYY-MM-DD HH:MM</div>
                      </template>
                      <select v-else v-model="editValue" class="sim-inline-input">
                        <option v-for="(label, key) in TYPE_LABEL" :key="key" :value="key">{{ label }}</option>
                      </select>
                      <div class="sim-inline-actions">
                        <button class="sim-btn sim-btn--mini sim-btn--primary" @click="commitEdit">确定</button>
                        <button v-if="editField === 'time'" class="sim-btn sim-btn--mini" @click="fillNow">现在</button>
                        <button class="sim-btn sim-btn--mini" @click="cancelEdit">取消</button>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </template>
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
          <div v-if="importProgress" class="sim-progress">
            <div class="sim-progress-bar"><span :style="{ width: importProgress.percent + '%' }"></span></div>
            <div class="sim-progress-text">
              {{ importProgress.status === 'clearing' ? '清空中' : (importProgress.status === 'closing_wechat' ? '关闭微信中' : '写入中') }}
              {{ importProgress.done }} / {{ importProgress.total }}（{{ importProgress.percent }}%）
            </div>
          </div>
          <div v-if="importResult" class="sim-result">
            <div>写入 {{ importResult.written ?? 0 }} / {{ importResult.attempted ?? 0 }}</div>
            <div v-if="importResult.cleared" class="sim-result-step">
              已清空：{{ importResult.cleared.before ?? 0 }} 条 → {{ importResult.cleared.after ?? 0 }} 条
            </div>
            <div v-for="(step, i) in importResult.auto_steps || []" :key="i" class="sim-result-step">
              {{ step.step }}：{{ step.method || step.reason || (step.ok ? 'ok' : '') }}
            </div>
          </div>
        </div>
      </aside>
    </div>
  
  <!-- 选图器：点图片/表情弹出，直接挑想要的 -->
  <div v-if="pickerOpen" class="sim-picker-mask" @click.self="pickerOpen = false">
    <div class="sim-picker">
      <div class="sim-picker-head">
        <span>{{ pickerKind === 'sticker' ? '选择表情' : '选择图片' }}</span>
        <span class="sim-picker-count">{{ pickerShown.length }} / {{ pickerItems.length }}</span>
        <button class="sim-btn sim-btn--mini" @click="pickerOpen = false">关闭</button>
      </div>
      <div class="sim-picker-search">
        <input v-model="pickerQuery" class="sim-inline-input" placeholder="搜索 md5 或名称" />
      </div>
      <div v-if="pickerLoading" class="sim-picker-empty">加载中…</div>
      <div v-else-if="!pickerShown.length" class="sim-picker-empty">没有可选素材</div>
      <div v-else class="sim-picker-grid">
        <button
          v-for="item in pickerShown"
          :key="item.md5"
          class="sim-picker-cell"
          :class="{ 'sim-picker-cell--on': pickerTarget && pickerTarget.media && pickerTarget.media.md5 === item.md5 }"
          @click="chooseMedia(item)"
        >
          <img :src="pickerPreview(item)" loading="lazy" :alt="item.md5" />
          <span v-if="item.caption" class="sim-picker-cap">{{ item.caption }}</span>
        </button>
      </div>
    </div>
  </div>
</div>
</template>

<style scoped>
.sim-page { display: flex; flex-direction: column; gap: 8px; padding: 10px; height: 100%; min-height: 0; }
.sim-alert { padding: 6px 10px; border-radius: 8px; font-size: 12px; }
.sim-alert--err { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
.sim-alert--ok { background: #f0fdf4; color: #15803d; border: 1px solid #bbf7d0; }
.sim-alert--info { background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe; }
.sim-body { display: flex; gap: 10px; flex: 1; min-height: 0; }
.sim-side { width: 240px; display: flex; flex-direction: column; gap: 8px; min-height: 0; }
.sim-side--right { width: 220px; }
.sim-card { background: #fff; border: 1px solid #e5e7eb; border-radius: 10px; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
.sim-card--grow { flex: 1; min-height: 0; }
.sim-card h2 { font-size: 12px; font-weight: 600; color: #374151; }
.sim-input, .sim-select, .sim-textarea { border: 1px solid #d1d5db; border-radius: 6px; padding: 5px 8px; font-size: 12px; width: 100%; }
.sim-input--inline { flex: 1; }
.sim-textarea { resize: vertical; font-family: inherit; }
.sim-row { display: flex; gap: 6px; }
.sim-btn { border: 1px solid #d1d5db; background: #fff; border-radius: 6px; padding: 5px 10px; font-size: 12px; cursor: pointer; }
.sim-btn:disabled { opacity: .5; cursor: not-allowed; }
.sim-btn--primary { background: #2563eb; border-color: #2563eb; color: #fff; }
.sim-btn--mini { padding: 2px 8px; font-size: 11px; }
.sim-list { list-style: none; padding: 0; margin: 0; overflow: auto; }
.sim-list-item { padding: 5px 8px; border-radius: 6px; cursor: pointer; display: flex; justify-content: space-between; font-size: 12px; }
.sim-list-item:hover { background: #f3f4f6; }
.sim-list-item.active { background: #eff6ff; color: #1d4ed8; }
.sim-list-meta { color: #9ca3af; font-size: 11px; }
.sim-muted { color: #9ca3af; font-size: 12px; }
.sim-chat { flex: 1; min-width: 0; background: var(--chat-bg, #f5f5f5); border: 1px solid #e5e7eb; border-radius: 10px; display: flex; flex-direction: column; overflow: hidden; }
.sim-chat-head { display: flex; gap: 8px; padding: 8px; background: #fff; border-bottom: 1px solid #f3f4f6; }
.sim-empty { flex: 1; display: flex; align-items: center; justify-content: center; color: #9ca3af; font-size: 13px; }
.sim-filter { display: flex; flex-wrap: wrap; gap: 6px; padding: 8px 10px; background: #fff; border-bottom: 1px solid #f3f4f6; }
.sim-filter-btn { border: 1px solid #e5e7eb; background: #fff; border-radius: 999px; padding: 3px 10px; font-size: 12px; color: #4b5563; cursor: pointer; }
.sim-filter-btn:hover { background: #f9fafb; }
.sim-filter-btn.active { background: #2563eb; border-color: #2563eb; color: #fff; }
.sim-filter-list { flex: 1; overflow: auto; padding: 8px 10px; display: flex; flex-direction: column; gap: 2px; }
.sim-filter-item { display: flex; align-items: center; gap: 8px; font-size: 12px; padding: 6px 8px; border-radius: 6px; cursor: pointer; }
.sim-filter-item:hover { background: #eff6ff; }
.sim-filter-time { color: #9ca3af; font-size: 11px; width: 118px; flex-shrink: 0; }
.sim-filter-who { color: #374151; width: 46px; flex-shrink: 0; }
.sim-filter-tag { background: #eef2ff; color: #4338ca; border-radius: 4px; padding: 0 5px; font-size: 11px; flex-shrink: 0; }
.sim-filter-text { color: #111827; flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sim-filter-go { color: #2563eb; font-size: 11px; flex-shrink: 0; }
.sim-empty--small { font-size: 12px; padding: 24px 0; }
.sim-row-highlight { background: #fef9c3; border-radius: 8px; transition: background .3s; }
.sim-messages { flex: 1; overflow: auto; padding: 14px 12px; display: flex; flex-direction: column; }
.sim-add-row { display: flex; gap: 6px; justify-content: center; margin-bottom: 14px; }
.sim-row-msg { width: 100%; }
.sim-row-msg:hover .sim-msg-actions { opacity: 1; }
.sim-msg-actions { display: flex; gap: 6px; font-size: 10px; opacity: 0; transition: opacity .15s; margin-top: 2px; }
.sim-msg-actions button { background: none; border: none; color: #6b7280; cursor: pointer; padding: 0; }
.sim-msg-actions button:hover { color: #2563eb; }
.sim-msg-actions button.danger:hover { color: #dc2626; }
.sim-media-tag { display: inline-block; font-size: 11px; padding: 0 4px; margin-right: 4px; border-radius: 3px; background: rgba(0,0,0,.08); }
.sim-check { font-size: 12px; color: #374151; display: flex; align-items: center; gap: 6px; }
.sim-modes { display: flex; flex-direction: column; gap: 4px; padding-top: 6px; border-top: 1px dashed #e5e7eb; }
.sim-result { font-size: 11px; color: #374151; background: #f9fafb; border-radius: 6px; padding: 6px; display: flex; flex-direction: column; gap: 2px; }
.sim-result-step { color: #6b7280; }
.sim-progress { display: flex; flex-direction: column; gap: 4px; }
.sim-progress-bar { height: 6px; background: #e5e7eb; border-radius: 999px; overflow: hidden; }
.sim-progress-bar span { display: block; height: 100%; background: #2563eb; transition: width .3s; }
.sim-progress-text { font-size: 11px; color: #4b5563; }
.sim-inline-edit { margin-top: 6px; padding: 6px; border: 1px solid #d1d5db; border-radius: 8px; background: #fff; display: flex; flex-direction: column; gap: 6px; width: 260px; }
.sim-inline-input { border: 1px solid #d1d5db; border-radius: 6px; padding: 4px 6px; font-size: 12px; width: 100%; font-family: inherit; }
.sim-inline-actions { display: flex; gap: 6px; }
.sim-inline-title { font-size: 11px; color: #6b7280; }
.sim-inline-hint { font-size: 10px; color: #9ca3af; }
.sim-inline-edit { width: 280px; }
.sim-img-wrap { position: relative; display: inline-block; cursor: pointer; }
.sim-img { max-width: 220px; max-height: 260px; border-radius: 6px; display: block; }
.sim-img-hint { position: absolute; right: 4px; bottom: 4px; background: rgba(0,0,0,.55); color: #fff; font-size: 10px; padding: 1px 5px; border-radius: 4px; }
.sim-media-caption { font-size: 10px; color: #6b7280; margin-top: 2px; }
.sim-sticker { width: 110px; height: 110px; object-fit: contain; display: block; border-radius: 6px; background: rgba(255,255,255,.5); }

.sim-picker-mask { position: fixed; inset: 0; background: rgba(0,0,0,.35); display: flex; align-items: center; justify-content: center; z-index: 60; }
.sim-picker { width: min(880px, 92vw); max-height: 82vh; background: #fff; border-radius: 12px; display: flex; flex-direction: column; overflow: hidden; box-shadow: 0 12px 32px rgba(0,0,0,.18); }
.sim-picker-head { display: flex; align-items: center; gap: 10px; padding: 10px 14px; border-bottom: 1px solid #eef0f3; font-size: 13px; font-weight: 600; }
.sim-picker-count { font-size: 11px; color: #6b7280; font-weight: 400; }
.sim-picker-head .sim-btn { margin-left: auto; }
.sim-picker-search { padding: 8px 14px; border-bottom: 1px solid #f3f4f6; }
.sim-picker-empty { padding: 28px; text-align: center; color: #9ca3af; font-size: 12px; }
.sim-picker-grid { padding: 12px; overflow: auto; display: grid; grid-template-columns: repeat(auto-fill, minmax(104px, 1fr)); gap: 8px; }
.sim-picker-cell { position: relative; border: 2px solid transparent; border-radius: 8px; background: #f8f9fb; padding: 4px; cursor: pointer; display: flex; align-items: center; justify-content: center; min-height: 96px; }
.sim-picker-cell:hover { border-color: #93c5fd; }
.sim-picker-cell--on { border-color: #2563eb; box-shadow: 0 0 0 2px rgba(37,99,235,.15); }
.sim-picker-cell img { max-width: 100%; max-height: 88px; object-fit: contain; display: block; }
.sim-picker-cap { position: absolute; left: 2px; right: 2px; bottom: 2px; font-size: 10px; color: #4b5563; background: rgba(255,255,255,.85); border-radius: 4px; padding: 0 3px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
</style>


