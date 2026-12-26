<script setup lang="ts">
import { invoke } from "@tauri-apps/api/core";
import { ref, computed, watch, onMounted, inject } from "vue";
import { Search, RefreshCw, Sparkles } from "lucide-vue-next";
import PlatformIcon from "./PlatformIcon.vue";
import ReviewEditor from "./ReviewEditor.vue";
import { editable, reviewKey, reviewLabels } from "./review";
const props = defineProps<{
  reviewOnly: boolean;
  changes?: number;
  minutes?: number;
  backfill: boolean;
  sync: Partial<
    Record<string, { note: string; running: number; checked: number }>
  >;
  videos: {
    platform: string;
    video: string;
    rules: { context: string; instruction: string; provider: number } | null;
  }[];
  providers: {
    id: number;
    name: string;
    protocol: string;
    version: number;
    model: string;
  }[];
}>();
const emit = defineEmits<{ refresh: []; notify: [text: unknown] }>();
const review = inject(reviewKey)!;
const reviewBusy = review.busy;
const names = { dy: "抖音", xhs: "小红书", bili: "哔哩哔哩" };
const labels = {
  ...reviewLabels,
  pending: "待处理",
  history: "历史评论",
  thread: "楼中楼",
  self: "本人",
  handled: "已处理或存在跟帖",
  sent: "已回复",
  skipped: "AI 跳过",
  unknown: "待核实",
  sending: "发送中",
};
type Entry = {
  platform: keyof typeof names;
  video: string;
  title: string;
  author: string;
  cid: string;
  parent: string;
  created: number;
  body: string;
  reply: string;
  status: keyof typeof labels;
};
const key = ref(""),
  query = ref(""),
  status = ref(""),
  page = ref(0),
  busy = ref(false),
  loading = ref(false);
const feed = ref<{
  rows: Entry[];
  more: boolean;
  counts: Record<string, number>;
}>({ rows: [], more: false, counts: {} });
const total = computed(() =>
  Object.values(feed.value.counts).reduce((a, b) => a + b, 0),
);
const local = computed(() =>
  props.providers.filter((p) => p.protocol === "ollama"),
);
const model = ref(0),
  analysis = ref(""),
  sample = ref(""),
  preview = ref<Entry>(),
  restoring = ref(""),
  syncing = ref(false);
const rowKey = (row: Entry) => row.platform + row.video + row.cid;
const selectable = computed(() =>
  props.reviewOnly
    ? feed.value.rows
        .filter((row) => editable(row.status))
        .map((row) => review.draft(row))
        .filter((item) => !!item.reply.trim() && review.canSend(item))
    : [],
);
const allPage = computed(
  () => !!selectable.value.length && selectable.value.every((d) => d.selected),
);
const somePage = computed(
  () => !allPage.value && selectable.value.some((d) => d.selected),
);
function togglePage(on: boolean) {
  review.selectPage(feed.value.rows, on);
}
async function restore(row: Entry) {
  restoring.value = rowKey(row);
  try {
    await rpc("review_restore", {
      items: [{ platform: row.platform, video: row.video, cid: row.cid }],
    });
    emit("notify", "已恢复到待审核，可继续修改或发送");
    emit("refresh");
  } catch (e) {
    emit("notify", e);
  } finally {
    restoring.value = "";
  }
}
const rpc = <T,>(op: string, args: object = {}) =>
  invoke<T>("rpc", { payload: { op: "comment_" + op, ...args } });
let version = 0;
async function reload(p = 0) {
  const id = ++version;
  loading.value = true;
  try {
    const result = await rpc<typeof feed.value>("feed", {
      platform: key.value,
      status: props.reviewOnly ? "waiting_review" : status.value,
      query: query.value,
      page: p,
    });
    if (id === version) {
      analysis.value = "";
      feed.value = result;
      if (p > 0 && !result.rows.length) return reload(p - 1);
      page.value = p;
    }
  } catch (e) {
    emit("notify", e);
  } finally {
    if (id === version) loading.value = false;
  }
}
onMounted(() => reload());
watch([key, status], () => reload());
watch(
  () => props.changes,
  () => reload(page.value),
);
watch(
  local,
  (v) => {
    if (!v.find((p) => p.id === model.value)) model.value = v[0]?.id || 0;
  },
  { immediate: true },
);
async function setIntervalMinutes(event: Event) {
  const select = event.target as HTMLSelectElement;
  try {
    await rpc("interval", { minutes: Number(select.value) });
    emit("refresh");
  } catch (e) {
    select.value = String(props.minutes);
    emit("notify", e);
  }
}
async function sync() {
  syncing.value = true;
  try {
    for (const k of key.value ? [key.value] : Object.keys(names)) {
      if (props.sync[k]?.running) continue;
      try {
        await rpc("sync_inbox", { platform: k });
      } catch (e) {
        emit("notify", names[k as keyof typeof names] + " · " + e);
      }
    }
    emit("refresh");
  } finally {
    syncing.value = false;
  }
}
async function historySync() {
  try {
    await rpc(props.backfill ? "stop_backfill" : "backfill");
    emit("refresh");
  } catch (e) {
    emit("notify", e);
  }
}
async function generate(entry?: Entry) {
  const cfg =
    entry &&
    props.videos.find(
      (v) => v.platform === entry.platform && v.video === entry.video,
    )?.rules;
  const p = local.value.find((v) => v.id === model.value);
  if (!p || (entry && !cfg?.context.trim())) {
    emit("notify", "请先配置本机 Ollama 并填写该视频的背景");
    return;
  }
  busy.value = true;
  sample.value = "正在本机生成…";
  const before = feed.value;
  if (!entry) analysis.value = sample.value;
  preview.value = entry;
  try {
    const job = entry
      ? await rpc<string>("preview", {
          rules: { ...cfg, provider: p.id },
          text: entry.body,
          version: p.version,
        })
      : await rpc<string>("analyze", {
          provider: p.id,
          version: p.version,
          text: before.rows.map((r) => r.body),
        });
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      const result = await rpc<{ reply?: string; error?: string } | null>(
        "result",
        { job },
      );
      if (result) {
        sample.value = result.error || result.reply || "模型选择跳过这条评论";
        break;
      }
    }
  } catch (e) {
    sample.value = String(e);
  } finally {
    if (!entry && before === feed.value) analysis.value = sample.value;
    busy.value = false;
  }
}
</script>
<template>
  <section class="card inbox">
    <div class="bar">
      <button class="border" :aria-pressed="!key" @click="key = ''">
        全部平台
      </button>
      <button
        class="border"
        v-for="(name, k) in names"
        :key="k"
        :aria-pressed="key === k"
        @click="key = k"
      >
        <PlatformIcon :k="k" />{{ name }}
      </button>
      <div class="grow"></div>
      <button
        class="border"
        v-if="!reviewOnly && (key === 'bili' || props.backfill)"
        :disabled="!props.backfill && !!props.sync.bili?.running"
        @click="historySync"
      >
        {{ props.backfill ? "停止补录" : "补录历史" }}
      </button>
      <button
        class="primary"
        :disabled="syncing || (key ? !!props.sync[key]?.running : false)"
        @click="sync"
      >
        <RefreshCw />{{ key ? "同步评论" : "同步三站评论" }}
      </button>
    </div>
    <p v-if="reviewOnly">
      勾选要发送的回复，核对最终文字后再公开发送。未勾选的草稿保留在这里。
    </p>
    <template v-else>
      <div class="states">
        <div v-for="(name, k) in names" :key="k">
          <b>{{ name }}</b>
          <p>{{ props.sync[k]?.note || "尚未同步" }}</p>
          <small v-if="props.sync[k]?.checked">{{
            new Date(props.sync[k]!.checked * 1000).toLocaleString("zh-CN")
          }}</small>
        </div>
      </div>
      <div class="bar">
        <b>后台静默同步</b>
        <select
          aria-label="后台静默同步间隔"
          :value="minutes"
          :disabled="minutes === undefined"
          @change="setIntervalMinutes"
        >
          <option :value="0">仅手动同步</option>
          <option v-for="n in [5, 10, 15, 30, 60]" :key="n" :value="n">
            每 {{ n }} 分钟
          </option>
        </select>
        <small
          >适用于三站已登录账号。托盘运行时生效，只归档，不开启回复。</small
        >
      </div>
      <p v-if="key === 'bili' || props.backfill">
        补录历史将依次读取 B
        站评论管理的全部可见分页，可能需要较长时间。可随时停止，已入库记录会保留。
      </p>
    </template>
  </section>
  <section class="card inbox">
    <form class="bar" @submit.prevent="reload()">
      <input
        class="grow"
        placeholder="搜索评论、昵称、标题或回复"
        v-model="query"
        aria-label="搜索评论"
      />
      <select v-if="!reviewOnly" v-model="status" aria-label="处理状态">
        <option value="">全部状态</option>
        <option value="unreplied">未发现回复</option>
        <option v-for="(name, k) in labels" :key="k" :value="k">
          {{ name }}
        </option>
      </select>
      <button class="border" :disabled="loading"><Search />查询</button>
    </form>
    <div v-if="reviewOnly && selectable.length" class="bar meta">
      <label class="check"
        ><input
          type="checkbox"
          :checked="allPage"
          :indeterminate="somePage"
          :disabled="reviewBusy"
          @change="togglePage(($event.target as HTMLInputElement).checked)"
        />全选本页可发送草稿</label
      >
      <small>只勾选已填好回复的草稿；「待手填」需先补全回复。</small>
    </div>
    <div class="bar meta" v-if="!reviewOnly">
      <span>{{ query ? "按关键词筛选 · " : "" }}当前状态共 {{ total }} 条</span>
      <div class="grow"></div>
      <select
        v-if="local.length"
        v-model="model"
        aria-label="预览用本机模型"
        :disabled="busy"
      >
        <option v-for="p in local" :key="p.id" :value="p.id">
          {{ p.name }} · {{ p.model }}
        </option></select
      ><span v-else>在「模型服务」中添加本机 Ollama 后可预览回复</span>
      <button
        v-if="local.length"
        class="border"
        :disabled="busy || !feed.rows.length || loading"
        @click="generate()"
      >
        <Sparkles />本机分析本页
      </button>
    </div>
    <p v-if="analysis" class="sample">
      本机分析 · 仅供参考<br />{{ analysis }}
    </p>
    <p v-if="!feed.rows.length" class="empty">
      {{
        loading
          ? "正在读取…"
          : reviewOnly
            ? "暂无待审核回复。请在视频管理中选好视频和模型，开启人工审核后等待新增评论。"
            : "暂无符合条件的评论"
      }}
    </p>
    <article v-for="row in feed.rows" :key="row.platform + row.video + row.cid">
      <div class="bar">
        <PlatformIcon :k="row.platform" /><strong class="grow">{{
          row.title || row.video
        }}</strong
        ><b>{{ labels[row.status] }}</b>
      </div>
      <p>
        {{ row.author || "昵称未记录" }} ·
        {{ new Date(row.created * 1000).toLocaleString("zh-CN") }}
        <span v-if="row.parent"> · 父评论 {{ row.parent }}</span>
      </p>
      <div class="bar">
        <div class="grow body">{{ row.body }}</div>
        <button
          v-if="local.length && !reviewOnly"
          class="link"
          :disabled="busy"
          @click="generate(row)"
        >
          <Sparkles />本机预览
        </button>
      </div>
      <ReviewEditor v-if="editable(row.status)" :row="row" />
      <template v-else>
        <p v-if="row.reply" class="sample">
          {{ labels[row.status] || "拟回复" }} · {{ row.reply }}
        </p>
        <button
          v-if="row.status === 'dismissed'"
          class="link restore"
          :disabled="!!restoring"
          @click="restore(row)"
        >
          {{ restoring === rowKey(row) ? "正在恢复…" : "恢复审核" }}
        </button>
      </template>
      <p
        v-if="
          preview?.cid === row.cid &&
          preview.video === row.video &&
          preview.platform === row.platform
        "
        class="sample"
      >
        本机预览 · 未发送　{{ sample }}
      </p>
    </article>
    <div class="bar">
      <button
        class="border"
        :disabled="loading || !page"
        @click="reload(page - 1)"
      >
        上一页</button
      >第 {{ page + 1 }} 页<button
        class="border"
        :disabled="loading || !feed.more"
        @click="reload(page + 1)"
      >
        下一页
      </button>
    </div>
  </section>
</template>
<style scoped>
.inbox {
  margin-bottom: 16px;
  font-size: 14px;
}
.bar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.bar :deep(.logo) {
  zoom: 0.75;
}
.bar svg {
  width: 16px;
  height: 16px;
}
.bar input,
.bar select {
  margin: 0;
  width: auto;
}
.bar input {
  min-width: 180px;
}
.bar button {
  padding: 9px 12px;
}
[aria-pressed="true"],
.sample {
  background: #efedff;
  color: var(--purple);
}
.states {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
  margin: 16px 0;
}
.states > div,
.sample {
  background: #f6f7fc;
  padding: 12px;
  border-radius: 10px;
}
.inbox p,
.meta,
small {
  color: var(--quiet);
  line-height: 1.6;
  font-size: 13px;
  margin: 6px 0;
}
.meta {
  margin: 15px 0;
}
.check {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  color: #212436;
  font-weight: 600;
  cursor: pointer;
}
.bar .check input {
  width: 16px;
  height: 16px;
  min-width: 0;
  margin: 0;
  accent-color: var(--purple);
}
.restore {
  margin-top: 4px;
  padding: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--purple);
}
.inbox article {
  border-top: 1px solid var(--line);
  padding: 16px 0;
  overflow-wrap: anywhere;
}
.body,
.sample {
  white-space: pre-wrap;
  user-select: text;
}
.inbox b {
  color: var(--purple);
  font-size: 13px;
}
.empty {
  text-align: center;
  padding: 42px;
}
</style>
