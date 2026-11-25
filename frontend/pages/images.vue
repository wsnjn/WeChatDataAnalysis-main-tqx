<script setup>
import { onMounted, ref, computed } from "vue";
import { useChatAccountsStore } from "~/stores/chatAccounts";

const api = useApi();
const chatAccounts = useChatAccountsStore();

const items = ref([]);
const allTags = ref([]);
const allGroups = ref([]);
const loading = ref(false);
const rebuilding = ref(false);
const importing = ref(false);
const pruning = ref(false);
const favoriteOnly = ref(false);
const sendOpen = ref(false);
const sendChat = ref("");
const sendKind = ref("image");
const sendMd5 = ref("");
const sendText = ref("");
const sendCallStatus = ref("通话时长 00:36");
const sendDuration = ref(36);
const sendAs = ref("me");
const sendTime = ref("");
const sending = ref(false);
const sessions = ref([]);
const keyword = ref("");
const filterTags = ref("");
const filterMode = ref("any");
const filterGroup = ref("");
const message = ref("");
const importFolder = ref("");
const account = ref("");

const splitList = (value) =>
  String(value || "")
    .split(/[,，、;；|]+/)
    .map((v) => v.trim())
    .filter(Boolean);

const resolveAccount = () => {
  const selected = String(chatAccounts.selectedAccount || "").trim();
  if (selected) return selected;
  const list = Array.isArray(chatAccounts.accounts) ? chatAccounts.accounts : [];
  return String(list[0] || "").trim();
};

const load = async () => {
  loading.value = true;
  try {
    const data = await api.imageLibraryList(
      account.value,
      keyword.value,
      filterTags.value,
      filterMode.value,
      filterGroup.value,
      300,
      favoriteOnly.value
    );
    items.value = (data?.items || []).map((it) => ({
      ...it,
      groupsText: (it.groups || []).join("，"),
      tagsText: (it.tags || []).join("，"),
    }));
    allTags.value = data?.all_tags || [];
    allGroups.value = data?.all_groups || [];
  } catch (err) {
    message.value = String(err?.data?.detail?.message || err?.message || "读取图片库失败");
  } finally {
    loading.value = false;
  }
};

const rebuild = async () => {
  rebuilding.value = true;
  message.value = "";
  try {
    const data = await api.imageLibraryRebuild(account.value);
    message.value = `已重建：${data?.count || 0} 张图片`;
    await load();
  } catch (err) {
    message.value = String(err?.data?.detail?.message || err?.message || "重建失败");
  } finally {
    rebuilding.value = false;
  }
};

const importImages = async () => {
  const folder = String(importFolder.value || "").trim();
  if (!folder) {
    message.value = "先填一个本地图片文件夹路径";
    return;
  }
  importing.value = true;
  try {
    const data = await api.imageImportFolder({ folder, account: account.value || "", limit: 300 });
    message.value = `导入 ${data?.imported || 0} 张，库内共 ${data?.count || 0} 张`;
    await load();
  } catch (err) {
    message.value = String(err?.data?.detail?.message || err?.message || "导入失败");
  } finally {
    importing.value = false;
  }
};

const pruneMissing = async () => {
  pruning.value = true;
  try {
    const data = await api.imagePrune(account.value);
    message.value = `清理完成：保留 ${data?.kept || 0} 张，删除 ${data?.removed || 0} 条无文件记录`;
    await load();
  } catch (err) {
    message.value = String(err?.data?.detail?.message || err?.message || "清理失败");
  } finally {
    pruning.value = false;
  }
};

const toggleFavorite = async (item) => {
  const next = !item.favorite;
  try {
    await api.imageLibraryMeta({
      md5: item.md5,
      name: item.name || "",
      note: item.note || "",
      groups: splitList(item.groupsText),
      tags: splitList(item.tagsText),
      favorite: next,
    });
    item.favorite = next;
    message.value = next ? "已收藏，发送时优先展示" : "已取消收藏";
  } catch (err) {
    message.value = String(err?.data?.detail?.message || err?.message || "收藏失败");
  }
};

const loadSessions = async () => {
  try {
    const data = await api.listChatSessions({ account: account.value, limit: 300 });
    sessions.value = Array.isArray(data?.sessions) ? data.sessions : [];
    if (!sendChat.value && sessions.value.length) {
      sendChat.value = sessions.value[0].username || "";
    }
  } catch {
    sessions.value = [];
  }
};

const openSend = async (item) => {
  sendOpen.value = true;
  sendKind.value = "image";
  sendMd5.value = item?.md5 || "";
  if (sessions.value.length === 0) await loadSessions();
};

const toTs = () => {
  const raw = String(sendTime.value || "").trim();
  if (!raw) return Math.floor(Date.now() / 1000);
  const ts = new Date(raw.replace(" ", "T")).getTime();
  return Number.isFinite(ts) ? Math.floor(ts / 1000) : Math.floor(Date.now() / 1000);
};

const doSend = async () => {
  if (!sendChat.value) {
    message.value = "先选一个会话";
    return;
  }
  sending.value = true;
  try {
    const body = {
      account: account.value,
      username: sendChat.value,
      action: "send",
      kind: sendKind.value,
      md5: sendKind.value === "image" || sendKind.value === "sticker" ? sendMd5.value : "",
      text: sendKind.value === "text" ? sendText.value : "",
      call_status: sendKind.value === "call" ? sendCallStatus.value : "",
      call_duration: sendKind.value === "call" ? Number(sendDuration.value || 0) : 0,
      as_sender: sendAs.value,
      create_time: toTs(),
      confirm: true,
    };
    const res = await api.imageWriteMessage(body);
    message.value = `已写入 ${sendKind.value}：local ${res?.local_id}，时间 ${new Date((res?.create_time || 0) * 1000).toLocaleString()}`;
    sendOpen.value = false;
  } catch (err) {
    message.value = String(err?.data?.detail?.message || err?.message || "写入失败（微信需退出）");
  } finally {
    sending.value = false;
  }
};

const save = async (item) => {
  try {
    await api.imageLibraryMeta({
      md5: item.md5,
      name: item.name || "",
      note: item.note || "",
      groups: splitList(item.groupsText),
      tags: splitList(item.tagsText),
    });
    item.groups = splitList(item.groupsText);
    item.tags = splitList(item.tagsText);
    message.value = `已保存：${item.name || item.md5.slice(0, 8)}`;
    await load();
  } catch (err) {
    message.value = String(err?.data?.detail?.message || err?.message || "保存失败");
  }
};

const previewUrl = (item) => {
  const params = new URLSearchParams();
  params.set("account", account.value || "");
  params.set("md5", item.md5);
  return `/api/images/preview?${params.toString()}`;
};

const applyTag = (tag) => {
  filterTags.value = tag;
  void load();
};

const applyGroup = (group) => {
  filterGroup.value = group;
  void load();
};

const groupCounts = computed(() => {
  const map = {};
  for (const it of items.value) {
    for (const g of it.groups || []) map[g] = (map[g] || 0) + 1;
  }
  return map;
});

const init = async () => {
  try {
    if (chatAccounts.accounts.length === 0 && typeof chatAccounts.ensureLoaded === "function") {
      await chatAccounts.ensureLoaded();
    }
  } catch {
    // ignore
  }
  account.value = resolveAccount();
  await load();
};

onMounted(() => {
  void init();
});
</script>

<template>
  <div class="img-page">
    <header class="img-head">
      <div>
        <h2>图片库</h2>
        <p>
          共 {{ items.length }} 张 · 每张可打多个标签、可归入多个「同图分组」（同组视为同一张照片，不算重复使用）
        </p>
      </div>
      <div class="img-actions">
        <input v-model="keyword" placeholder="搜索 md5 / 备注 / 标签" @keyup.enter="load" />
        <input v-model="filterTags" placeholder="按标签筛选，逗号分隔" @keyup.enter="load" />
        <select v-model="filterMode" @change="load">
          <option value="any">任一标签</option>
          <option value="all">全部标签</option>
        </select>
        <select v-model="filterGroup" @change="load">
          <option value="">全部分组</option>
          <option v-for="g in allGroups" :key="g" :value="g">{{ g }}</option>
        </select>
        <label class="img-fav-toggle">
          <input v-model="favoriteOnly" type="checkbox" @change="load" /> 只看收藏
        </label>
        <button type="button" @click="load">筛选</button>
        <button type="button" :disabled="rebuilding" @click="rebuild">
          {{ rebuilding ? "扫描中…" : "重建图片库" }}
        </button>
        <button type="button" :disabled="pruning" @click="pruneMissing">
          {{ pruning ? "清理中…" : "清理无文件条目" }}
        </button>
      </div>
    </header>

    <div class="img-import">
      <input v-model="importFolder" class="img-folder" placeholder="本地图片文件夹，如 D:\图片" />
      <button type="button" :disabled="importing" @click="importImages">
        {{ importing ? "导入中…" : "导入文件夹" }}
      </button>
      <span class="img-hint">导入的图片会用账号密钥加密成 .dat 放进库，可直接用于生成/换图</span>
    </div>

    <p v-if="message" class="img-msg">{{ message }}</p>
    <p v-if="loading" class="img-msg">加载中…</p>

    <div v-if="allTags.length" class="img-chipbar">
      <span class="img-chip-label">标签：</span>
      <button v-for="tag in allTags" :key="tag" type="button" class="img-chip" @click="applyTag(tag)">
        {{ tag }}
      </button>
    </div>
    <div v-if="Object.keys(groupCounts).length" class="img-chipbar">
      <span class="img-chip-label">同图分组：</span>
      <button v-for="(n, g) in groupCounts" :key="g" type="button" class="img-chip" @click="applyGroup(g)">
        {{ g }}（{{ n }}）
      </button>
    </div>

    <div v-if="sendOpen" class="img-sendpanel">
      <div class="img-sendrow">
        <select v-model="sendChat">
          <option value="">选择会话…</option>
          <option v-for="s in sessions" :key="s.username" :value="s.username">
            {{ s.displayName || s.name || s.username }}
          </option>
        </select>
        <select v-model="sendKind">
          <option value="image">图片</option>
          <option value="sticker">表情</option>
          <option value="call">通话</option>
          <option value="text">文字</option>
        </select>
        <select v-model="sendAs">
          <option value="me">我发的</option>
          <option value="peer">对方发的</option>
        </select>
        <input v-model="sendTime" class="img-time" placeholder="时间 2026-11-20 21:30（留空=现在）" />
      </div>
      <div class="img-sendrow">
        <input v-if="sendKind === 'image' || sendKind === 'sticker'" v-model="sendMd5" class="img-md5" placeholder="md5（点卡片「发送…」自动带入）" />
        <input v-if="sendKind === 'text'" v-model="sendText" class="img-md5" placeholder="文本内容" />
        <template v-if="sendKind === 'call'">
          <input v-model="sendCallStatus" class="img-md5" placeholder="状态文案，如 通话时长 00:36 / 已取消" />
          <input v-model="sendDuration" class="img-time" type="number" placeholder="时长秒" />
        </template>
        <button type="button" :disabled="sending" @click="doSend">{{ sending ? "写入中…" : "写入消息" }}</button>
        <button type="button" @click="sendOpen = false">取消</button>
      </div>
      <p class="img-hint">写入前请完全退出微信；图片/表情会直接复用库里的真实载荷与文件。</p>
    </div>

    <div class="img-grid">
      <div v-for="item in items" :key="item.md5" class="img-card">
        <div class="img-thumb">
          <img
            v-if="!item.broken"
            :src="previewUrl(item)"
            :alt="item.md5"
            loading="lazy"
            @error="item.broken = true"
          />
          <span v-else class="img-broken">无预览文件</span>
        </div>
        <div class="img-meta">
          <div class="img-cardhead">
            <button type="button" class="img-star" :class="{ on: item.favorite }" @click="toggleFavorite(item)">
              {{ item.favorite ? "★ 已收藏" : "☆ 收藏" }}
            </button>
            <button type="button" class="img-sendbtn" @click="openSend(item)">发送…</button>
          </div>
          <input v-model="item.name" class="img-input" placeholder="备注名，如：复盘1" />
          <input v-model="item.groupsText" class="img-input" placeholder="同图分组，多个用逗号：重复照片1" />
          <input v-model="item.tagsText" class="img-input" placeholder="标签，多个用逗号：六六，工作，复盘" />
          <input v-model="item.note" class="img-input" placeholder="什么时候用？（一句话）" />
          <div v-if="(item.tags || []).length" class="img-taglist">
            <span v-for="tag in item.tags" :key="tag" class="img-tag">{{ tag }}</span>
          </div>
          <div class="img-info">
            <code>{{ item.md5.slice(0, 12) }}</code>
            <code class="img-aes">aeskey {{ (item.aeskey || "").slice(0, 10) }}…</code>
          </div>
          <div class="img-chats">
            {{ item.imported ? "本地导入" : `出现于 ${(item.chats || []).length} 个会话` }}
          </div>
          <button type="button" class="img-save" @click="save(item)">保存</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.img-page { padding: 16px; max-width: 1400px; margin: 0 auto; }
.img-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 10px; }
.img-head h2 { margin: 0 0 4px; font-size: 18px; }
.img-head p { margin: 0; font-size: 12px; color: var(--app-text-muted); }
.img-actions { display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; }
.img-actions input, .img-actions select, .img-import input {
  padding: 6px 8px; border: 1px solid var(--app-border); border-radius: 6px; font-size: 12px;
}
.img-actions input { width: 170px; }
.img-import { display: flex; gap: 8px; align-items: center; margin: 8px 0; }
.img-folder { width: 260px; }
.img-hint { font-size: 11px; color: var(--app-text-muted); }
.img-msg { font-size: 12px; color: #0f766e; margin: 6px 0; }
.img-chipbar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 6px 0; }
.img-chip-label { font-size: 12px; color: var(--app-text-muted); }
.img-chip {
  border: 1px solid var(--app-border); background: #f8fafc; border-radius: 999px;
  padding: 2px 10px; font-size: 12px; cursor: pointer;
}
.img-chip:hover { background: #0f766e; color: #fff; }
.img-fav-toggle { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; color: var(--app-text-muted); }
.img-cardhead { display: flex; justify-content: space-between; gap: 6px; }
.img-star { border: 1px solid var(--app-border); background: #fff; border-radius: 6px; font-size: 12px; padding: 3px 8px; cursor: pointer; }
.img-star.on { background: #fff7e6; border-color: #f0b429; color: #b45309; }
.img-sendbtn { border: 1px solid var(--app-border); background: #f8fafc; border-radius: 6px; font-size: 12px; padding: 3px 8px; cursor: pointer; }
.img-sendpanel { border: 1px solid var(--app-border); border-radius: 10px; padding: 10px; margin: 10px 0; background: #fbfcfd; }
.img-sendrow { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 8px; align-items: center; }
.img-sendrow select, .img-sendrow input { padding: 5px 8px; border: 1px solid var(--app-border); border-radius: 6px; font-size: 12px; }
.img-time { width: 230px; }
.img-md5 { width: 300px; }
.img-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 12px; margin-top: 8px; }
.img-card { border: 1px solid var(--app-border); border-radius: 10px; overflow: hidden; background: #fff; display: flex; flex-direction: column; }
.img-thumb { height: 150px; background: #f5f5f5; display: flex; align-items: center; justify-content: center; overflow: hidden; }
.img-thumb img { max-width: 100%; max-height: 100%; object-fit: contain; }
.img-broken { font-size: 12px; color: var(--app-text-muted); }
.img-meta { padding: 8px; display: flex; flex-direction: column; gap: 6px; }
.img-input { width: 100%; padding: 5px 7px; border: 1px solid var(--app-border); border-radius: 6px; font-size: 12px; }
.img-taglist { display: flex; flex-wrap: wrap; gap: 4px; }
.img-tag { background: #eef7f6; color: #0f766e; border-radius: 999px; padding: 1px 8px; font-size: 11px; }
.img-info { display: flex; justify-content: space-between; gap: 6px; font-size: 11px; }
.img-info code { background: #f3f4f6; padding: 1px 4px; border-radius: 4px; }
.img-aes { color: #6b7280; }
.img-chats { font-size: 11px; color: var(--app-text-muted); }
.img-save { align-self: flex-start; padding: 4px 10px; font-size: 12px; border-radius: 6px; border: 1px solid var(--app-border); background: #0f766e; color: #fff; }
</style>
