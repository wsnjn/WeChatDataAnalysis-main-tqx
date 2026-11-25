<template>
  <Teleport to="body">
    <div v-if="open" class="theme-scope fixed inset-0 z-[9999] flex items-center justify-center">
      <div class="absolute inset-0 bg-black/40" @click="close" />

      <section
        class="relative w-[min(600px,calc(100vw-32px))] max-h-[calc(100vh-64px)] overflow-y-auto rounded-lg border border-gray-200 bg-white shadow-xl"
        role="dialog"
        aria-modal="true"
        aria-labelledby="message-edit-title"
        @keydown.esc="close"
      >
        <header class="flex items-start justify-between gap-3 px-5 pt-5">
          <div class="min-w-0">
            <div class="text-xs text-gray-500">写回微信数据库</div>
            <h2 id="message-edit-title" class="mt-1 text-lg font-semibold text-gray-900">{{ timeOnly ? '修改消息时间' : '修改消息' }}</h2>
            <p class="mt-1 text-xs leading-5 text-gray-500">
              直接改写微信自己的 <code class="rounded bg-gray-100 px-1">message_0.db</code>：写入前自动备份，写入后自动复查，复查不通过会自动回滚。
              <span v-if="timeOnly">表情 / 图片 / 通话的载荷原样保留，这里只改时间。</span>
            </p>
          </div>
          <button
            type="button"
            class="h-8 w-8 flex-shrink-0 rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-700"
            aria-label="关闭"
            @click="close"
          >
            <span class="text-xl leading-none">&times;</span>
          </button>
        </header>

        <div class="px-5 pb-2">
          <!-- 预检状态 -->
          <div class="mt-3 rounded-md border p-3" :class="preflightClass">
            <div class="flex items-center justify-between gap-2">
              <div class="text-xs font-medium">{{ preflightTitle }}</div>
              <button
                type="button"
                class="rounded border border-gray-300 bg-white px-2 py-0.5 text-[11px] text-gray-700 hover:bg-gray-50 disabled:opacity-50"
                :disabled="checking"
                @click="refreshPreflight"
              >
                {{ checking ? '检查中…' : '重新检查' }}
              </button>
            </div>
            <div v-if="preflightDetail" class="mt-1 text-[11px] leading-5 text-gray-600 break-all">{{ preflightDetail }}</div>
          </div>

          <template v-if="!timeOnly">
            <label class="mt-4 block text-xs font-medium text-gray-700">原内容</label>
            <div class="mt-1 max-h-32 overflow-y-auto whitespace-pre-wrap rounded-md border border-gray-200 bg-gray-50 p-2 text-xs text-gray-700">{{ originalText || '（空）' }}</div>

            <label class="mt-4 block text-xs font-medium text-gray-700" for="message-edit-content">新内容</label>
            <textarea
              id="message-edit-content"
              v-model="text"
              rows="4"
              class="mt-1 w-full resize-y rounded-md border border-gray-200 p-2 text-sm text-gray-900 focus:border-wechat-green focus:outline-none"
              placeholder="要写入微信的文本"
            />
          </template>

          <div class="mt-3 flex flex-wrap items-center gap-2 text-xs text-gray-700">
            <template v-if="!timeOnly">
              <input id="message-edit-change-time" v-model="changeTime" type="checkbox" />
              <label for="message-edit-change-time">同时修改时间</label>
            </template>
            <span v-else class="font-medium">新的消息时间</span>
            <input
              v-if="changeTime"
              v-model="timeValue"
              type="datetime-local"
              class="rounded border border-gray-200 px-2 py-1 text-xs"
            />
          </div>

          <div v-if="timeOnly && isCall" class="mt-3 flex flex-wrap items-center gap-2 text-xs text-gray-700">
            <span class="font-medium">通话时长</span>
            <input
              v-model="callDurationText"
              class="w-28 rounded border border-gray-200 px-2 py-1 text-xs"
              placeholder="05:49 或 349"
            />
            <span class="text-gray-500">不填就保持原时长</span>
          </div>
          <div v-if="changeTime" class="mt-2 flex items-center gap-2 text-xs text-gray-600">
            <input id="message-edit-adjust-sort" v-model="adjustSort" type="checkbox" />
            <label for="message-edit-adjust-sort">同步调整排序值（按新时间重新排序）</label>
          </div>

          <div v-if="error" class="mt-3 rounded-md border border-red-200 bg-red-50 p-2 text-xs leading-5 text-red-700">{{ error }}</div>

          <div
            v-if="result"
            class="mt-3 rounded-md border p-3"
            :class="result.ok ? 'border-green-200 bg-green-50' : 'border-red-200 bg-red-50'"
          >
            <div class="text-xs font-medium" :class="result.ok ? 'text-green-800' : 'text-red-800'">
              {{ result.ok ? `已写入 ${result.applied} 条并通过复查` : '写入失败，已自动回滚' }}
            </div>
            <ul class="mt-2 space-y-1">
              <li
                v-for="check in result.checks || []"
                :key="check.name"
                class="text-[11px] leading-5"
                :class="check.ok ? 'text-gray-600' : 'text-red-700'"
              >
                {{ check.ok ? '✓' : '✗' }} {{ check.name }}<span v-if="check.detail"> — {{ check.detail }}</span>
              </li>
            </ul>
            <div v-if="result.ok" class="mt-2 text-[11px] leading-5 text-gray-700">
              备份在 <code class="break-all rounded bg-white/70 px-1">{{ result.backup_dir }}</code>。
              <template v-if="(result.auto_steps || []).length">
                <br />
                <template v-for="step in result.auto_steps || []" :key="step.step">
                  <span v-if="step.step === 'close_wechat'">
                    微信：{{ step.was_running ? `已退出（${step.method === 'graceful' ? '正常退出' : '强制结束'}）` : '本来就没开' }}
                  </span>
                  <span v-else-if="step.step === 'launch_wechat'">
                    {{ step.skipped ? '（无需重启微信）' : (step.ok ? '已自动重新打开微信' : `微信未重启：${step.reason || '请手动打开'}`) }}
                  </span>
                </template>
              </template>
              <template v-else>
                请退出并重新启动微信，消息即变成新内容。
              </template>
            </div>
            <div v-if="!result.ok && result.error" class="mt-2 text-[11px] leading-5 text-red-700">{{ result.error }}</div>
          </div>
        </div>

        <footer class="flex items-center justify-between gap-3 px-5 py-4">
          <div class="min-w-0 text-[11px] leading-4 text-gray-500 break-all">{{ targetHint }}</div>
          <div class="flex flex-shrink-0 gap-2">
            <button
              type="button"
              class="rounded-md border border-gray-300 px-3 py-1.5 text-xs text-gray-700 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="!canStash"
              title="先攒着，回头和别的修改一起写入（不写库）"
              @click="stash"
            >
              暂存到批量
            </button>
            <button
              type="button"
              class="rounded-md border border-gray-300 px-3 py-1.5 text-xs text-gray-700 hover:bg-gray-50"
              @click="close"
            >
              取消
            </button>
            <button
              type="button"
              class="rounded-md bg-red-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="!canSubmit"
              :title="submitBlockedReason"
              @click="submit"
            >
              {{ busy ? '写入中…' : '一键写入（自动退微信）' }}
            </button>
          </div>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { useApi } from '~/composables/useApi'
import { useMessageEditDialog } from '~/composables/useMessageEditDialog'
import { usePendingEdits } from '~/composables/usePendingEdits'
import { useChatAccountsStore } from '~/stores/chatAccounts'

const { open, target, meta, closeDialog } = useMessageEditDialog()
const api = useApi()
const chatAccounts = useChatAccountsStore()
const { upsert: upsertPendingEdit } = usePendingEdits()

const text = ref('')
const changeTime = ref(false)
const adjustSort = ref(true)
const timeValue = ref('')
const busy = ref(false)
const checking = ref(false)
const error = ref('')
const preflight = ref(null)
const result = ref(null)

const TABLE_RE = /^Msg_[0-9a-f]{32}$/

const targetInfo = computed(() => {
  const message = target.value || {}
  const parts = String(message.id || '').split(':')
  if (parts.length >= 3 && TABLE_RE.test(parts[1])) {
    return { table: parts[1], localId: Number(parts[2]) || Number(message.localId || 0) }
  }
  return { table: '', localId: Number(message.localId || 0) }
})

const originalText = computed(() => String(target.value?.content ?? ''))
const timeOnly = computed(() => !!meta.value?.timeOnly)
const isCall = computed(() => String(target.value?.renderType || '').trim() === 'voip')
const callDurationText = ref('')

// 时长输入：支持 "05:49" 或纯秒数 "349"；空 = 不改
const parseDuration = (value) => {
  const raw = String(value || '').trim()
  if (!raw) return 0
  if (/^\d+$/.test(raw)) return Number(raw)
  const m = raw.match(/^(\d{1,3}):([0-5]?\d)$/)
  if (m) return Number(m[1]) * 60 + Number(m[2])
  return -1
}
const toDurationInput = (text) => {
  const m = String(text || '').match(/(\d{1,3}):(\d{2})/)
  return m ? `${m[1]}:${m[2]}` : ''
}
const targetHint = computed(() =>
  targetInfo.value.table
    ? `${targetInfo.value.table} · local_id ${targetInfo.value.localId}`
    : '这条消息缺少表信息（id 形如 message_0:Msg_xxx:24），无法写回'
)

const preflightOk = computed(() => !!preflight.value?.ok)
const preflightClass = computed(() =>
  preflightOk.value ? 'border-green-200 bg-green-50' : 'border-amber-200 bg-amber-50'
)
const preflightTitle = computed(() => {
  if (checking.value && !preflight.value) return '正在检查写入条件…'
  if (preflightOk.value) return '可以写入（微信已退出、密钥可用）'
  if (preflight.value?.wechat_running) return '微信正在运行，无法写入'
  return '当前不能写入'
})
const preflightDetail = computed(() => {
  const info = preflight.value
  if (!info) return ''
  const bits = []
  if (info.reason) bits.push(info.reason)
  if (info.db_path) bits.push(`目标库：${info.db_path}`)
  if (info.account) bits.push(`账号：${info.account}`)
  return bits.join('\n')
})

const submitBlockedReason = computed(() => {
  if (!targetInfo.value.table) return '缺少消息表信息'
  if (timeOnly.value && !fromLocalInput(timeValue.value)) return '请选择新的时间'
  if (!timeOnly.value && !String(text.value || '').length) return '新内容不能为空'
  if (timeOnly.value && isCall.value && parseDuration(callDurationText.value) === -1) {
    return '通话时长格式应为 mm:ss 或秒数'
  }
  // 一键写入会自己关微信再重开，所以「微信在运行」不再阻塞提交
  if (preflight.value && preflight.value.wechat_running) return ''
  if (!preflightOk.value) return preflight.value?.reason || '先完成预检'
  return ''
})
const canSubmit = computed(() => !busy.value && !submitBlockedReason.value)
const canStash = computed(
  () =>
    !busy.value &&
    !!targetInfo.value.table &&
    (timeOnly.value ? !!fromLocalInput(timeValue.value) : String(text.value || '').length > 0)
)

// 暂存：只进本地队列，不写库；攒够后在聊天页一次性写入
const stash = () => {
  if (!canStash.value) return
  const message = target.value || {}
  const createTime = changeTime.value
    ? fromLocalInput(timeValue.value)
    : Number(message.createTime || 0) || undefined
  upsertPendingEdit({
    account: String(chatAccounts.selectedAccount || ''),
    username: String(meta.value?.username || ''),
    table: targetInfo.value.table,
    localId: targetInfo.value.localId,
    // timeOnly：content 传 null，后端只改时间、原样保留载荷
    content: timeOnly.value ? null : text.value,
    create_time: createTime,
    adjust_sort: changeTime.value ? adjustSort.value : false,
    call_duration: timeOnly.value && isCall.value ? Math.max(0, parseDuration(callDurationText.value)) : 0,
    original: timeOnly.value ? '' : originalText.value
  })
  closeDialog()
}

const pad = (value) => String(value).padStart(2, '0')
const toLocalInput = (ts) => {
  const date = new Date(Number(ts || 0) * 1000)
  if (!Number.isFinite(date.getTime())) return ''
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}
const fromLocalInput = (value) => {
  const ms = new Date(String(value || '')).getTime()
  return Number.isFinite(ms) ? Math.floor(ms / 1000) : 0
}

const refreshPreflight = async () => {
  checking.value = true
  try {
    preflight.value = await api.editPreflight({ account: chatAccounts.selectedAccount })
  } catch (err) {
    preflight.value = { ok: false, reason: String(err?.message || '预检失败') }
  } finally {
    checking.value = false
  }
}

const submit = async () => {
  if (!canSubmit.value) return
  busy.value = true
  error.value = ''
  result.value = null
  try {
    const message = target.value || {}
    const createTime = changeTime.value
      ? fromLocalInput(timeValue.value)
      : Number(message.createTime || 0) || undefined
    const response = await api.editAutoApply({
      account: chatAccounts.selectedAccount,
      confirm: true,
      restart_wechat: true,
      edits: [
        {
          table: targetInfo.value.table,
          local_id: targetInfo.value.localId,
          content: timeOnly.value ? null : text.value,
          create_time: createTime,
          adjust_sort: changeTime.value ? adjustSort.value : false,
          call_duration: timeOnly.value && isCall.value ? Math.max(0, parseDuration(callDurationText.value)) : 0
        }
      ]
    })
    result.value = response
    if (!response?.ok) {
      error.value = String(response?.error || '写入失败')
    }
  } catch (err) {
    const detail = err?.data?.detail
    error.value = String(detail?.message || err?.message || '写入失败')
  } finally {
    busy.value = false
    await refreshPreflight()
  }
}

const close = () => {
  if (busy.value) return
  closeDialog()
}

watch(open, (isOpen) => {
  if (!isOpen) return
  const message = target.value || {}
  text.value = String(message.content ?? '')
  // timeOnly（表情/图片/通话）：直接进改时间模式，不让人误改载荷
  changeTime.value = timeOnly.value
  adjustSort.value = true
  timeValue.value = toLocalInput(message.createTime)
  callDurationText.value = isCall.value ? toDurationInput(message.content) : ''
  error.value = ''
  result.value = null
  preflight.value = null
  void refreshPreflight()
})
</script>
