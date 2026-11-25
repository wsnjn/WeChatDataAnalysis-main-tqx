<template>
  <Teleport to="body">
    <div v-if="open" class="theme-scope fixed inset-0 z-[9999] flex items-center justify-center">
      <div class="absolute inset-0 bg-black/40" @click="close" />

      <section
        class="relative w-[min(560px,calc(100vw-32px))] max-h-[calc(100vh-64px)] overflow-y-auto rounded-lg border border-gray-200 bg-white shadow-xl"
        role="dialog"
        aria-modal="true"
        aria-labelledby="message-clone-title"
      >
        <header class="flex items-start justify-between gap-3 px-5 pt-5">
          <div class="min-w-0">
            <div class="text-xs text-gray-500">本地补录 · 复制已有消息</div>
            <h2 id="message-clone-title" class="mt-1 text-lg font-semibold text-gray-900">复制成一条新消息</h2>
            <p class="mt-1 text-xs leading-5 text-gray-500">
              语音、表情、图片、视频、通话记录这类消息带的是媒体引用或 XML，凭空造只会显示成占位；复制一条真实存在的消息最稳。
              仍是本地写入：不会真的发出、也不会真的拨打。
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

        <div class="space-y-3 px-5 pb-2">
          <div class="rounded-md border border-gray-200 bg-gray-50 p-2 text-xs text-gray-700">
            <div class="text-[11px] text-gray-500">源消息</div>
            <div class="mt-1 whitespace-pre-wrap break-words">{{ sourcePreview }}</div>
          </div>

          <div class="flex flex-wrap items-center gap-3 text-xs text-gray-700">
            <span>记成：</span>
            <label class="inline-flex items-center gap-1">
              <input v-model="asSender" type="radio" value="me" :disabled="busy || !!result" />
              我发的
            </label>
            <label class="inline-flex items-center gap-1">
              <input v-model="asSender" type="radio" value="peer" :disabled="busy || !!result" />
              对方发的
            </label>
          </div>

          <div v-if="asSender === 'peer'" class="flex items-center gap-2 text-xs text-gray-700">
            <span>发送者</span>
            <input
              v-if="isGroupChat"
              v-model="senderUsername"
              class="min-w-0 flex-1 rounded border border-gray-200 px-2 py-1"
              placeholder="群成员 wxid（群里必须填）"
              :disabled="busy || !!result"
            />
            <span v-else class="text-[#909090]">{{ meta.username || '当前会话对象' }}</span>
          </div>

          <div v-if="error" class="rounded border border-red-200 bg-red-50 p-2 text-xs leading-5 text-red-700">{{ error }}</div>

          <div
            v-if="result"
            class="rounded border p-3"
            :class="result.ok ? 'border-green-200 bg-green-50' : 'border-red-200 bg-red-50'"
          >
            <div class="text-xs font-medium" :class="result.ok ? 'text-green-800' : 'text-red-800'">
              {{ result.ok ? '已写入一条新消息并通过复查' : '复制失败' }}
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
            <div v-if="result.ok" class="mt-2 text-[11px] text-gray-700">重启微信后即可在会话里看到它。</div>
          </div>
        </div>

        <footer class="flex items-center justify-between gap-3 px-5 py-4">
          <div class="min-w-0 break-all text-[11px] leading-4 text-gray-500">{{ hint }}</div>
          <div class="flex flex-shrink-0 gap-2">
            <button
              type="button"
              class="rounded-md border border-gray-300 px-3 py-1.5 text-xs text-gray-700 hover:bg-gray-50"
              @click="close"
            >
              关闭
            </button>
            <button
              type="button"
              class="rounded-md bg-red-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="busy || !!result || !table"
              @click="submit"
            >
              {{ busy ? '写入中…' : '写入微信' }}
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
import { useMessageCloneDialog } from '~/composables/useMessageCloneDialog'
import { useChatAccountsStore } from '~/stores/chatAccounts'

const { open, target, meta, closeDialog } = useMessageCloneDialog()
const api = useApi()
const chatAccounts = useChatAccountsStore()

const TABLE_RE = /^Msg_[0-9a-f]{32}$/
const busy = ref(false)
const error = ref('')
const result = ref(null)
const asSender = ref('me')
const senderUsername = ref('')

const targetInfo = computed(() => {
  const message = target.value || {}
  const parts = String(message.id || '').split(':')
  if (parts.length >= 3 && TABLE_RE.test(parts[1])) {
    return { table: parts[1], localId: Number(parts[2]) || Number(message.localId || 0) }
  }
  return { table: '', localId: Number(message.localId || 0) }
})
const table = computed(() => targetInfo.value.table)
const sourcePreview = computed(() => {
  const message = target.value || {}
  const type = Number(message.type || 0)
  const label = message.renderType && message.renderType !== 'text' ? `[${message.renderType}]` : ''
  const content = String(message.content || '').trim()
  return `${label} ${content || '（无文本内容，将原样复制媒体引用）'}`.trim()
})
const isGroupChat = computed(() => {
  const username = String(meta.value?.username || '')
  return username.endsWith('@chatroom')
})
const hint = computed(() =>
  table.value
    ? `${table.value} · local_id ${targetInfo.value.localId}`
    : '这条消息缺少表信息，无法复制'
)

const submit = async () => {
  if (busy.value || result.value || !table.value) return
  busy.value = true
  error.value = ''
  try {
    const response = await api.cloneChatMessage({
      account: chatAccounts.selectedAccount,
      table: table.value,
      local_id: targetInfo.value.localId,
      username: String(meta.value?.username || ''),
      as_sender: asSender.value,
      sender_username: asSender.value === 'peer' ? senderUsername.value : '',
      confirm: true
    })
    result.value = response
  } catch (err) {
    error.value = String(err?.data?.detail?.message || err?.message || '复制失败')
  } finally {
    busy.value = false
  }
}

const close = () => {
  if (busy.value) return
  closeDialog()
}

watch(open, (isOpen) => {
  if (!isOpen) return
  busy.value = false
  error.value = ''
  result.value = null
  asSender.value = 'me'
  senderUsername.value = ''
})
</script>
