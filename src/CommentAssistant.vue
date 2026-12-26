<script setup lang="ts">
import {
  computed,
  ref,
  onMounted,
  onUnmounted,
  watch,
  nextTick,
  provide,
} from "vue";
import { createReview, reviewKey, reviewLabels } from "./review";
import { invoke } from "@tauri-apps/api/core";
import { confirm } from "@tauri-apps/plugin-dialog";
import {
  Cloud,
  RefreshCw,
  Plus,
  Pause,
  Play,
  X,
  Trash2,
  MessagesSquare,
  Sparkles,
  Search,
  ChevronRight,
  Film,
} from "lucide-vue-next";
import PlatformIcon from "./PlatformIcon.vue";
import CommentInbox from "./CommentInbox.vue";
import VideoComments from "./VideoComments.vue";
const props = defineProps<{ accounts: Record<string, string> }>();
const emit = defineEmits<{ notify: [text: unknown]; accounts: [] }>();
const sites = { dy: "抖音", xhs: "小红书", bili: "哔哩哔哩" };
type Key = keyof typeof sites;
type Rule = { context: string; instruction: string; provider: number };
type Item = {
  mode: "review" | "auto";
  published_at: number | null;
  published: number | null;
  id: number;
  platform: Key;
  title: string;
  video: string;
  rules: Rule | null;
  revision: number;
  enabled: number;
  testing: boolean;
  note: string;
  total: number;
  sent: number;
  uncertain: number;
  checked: number;
  legacy?: { keywords: string; reply: string }[];
};
const protocols = {
  ollama: "本机 Ollama",
  chat: "OpenAI Chat Completions",
  responses: "OpenAI Responses",
  claude: "Claude Messages",
  gemini: "Gemini generateContent",
};
const suffix = {
  ollama: "/api/chat",
  chat: "/chat/completions",
  responses: "/responses",
  claude: "/messages",
  gemini: "/models/{模型}:generateContent",
};
type Provider = {
  id: number;
  version: number;
  name: string;
  protocol: keyof typeof protocols;
  base: string;
  model: string;
};
type Meta = {
  reviews?: number;
  changes?: number;
  minutes?: number;
  backfill?: boolean;
  inbox?: Partial<
    Record<Key, { running: number; checked: number; note: string }>
  >;
  mcp?: string;
  providers: Provider[];
  sync: Partial<Record<Key, { running: boolean; note: string }>>;
};
const labels = {
  ...reviewLabels,
  thread: "楼中楼",
  sent: "已回复",
  skipped: "AI 跳过",
  unknown: "待核实",
  sending: "发送中",
  self: "本人",
  handled: "已处理或存在跟帖",
  history: "历史评论",
  pending: "未回复",
};
type Log = {
  cid: string;
  created: number;
  body: string;
  reply: string;
  status: keyof typeof labels;
};
const platform = ref<Key>("dy"),
  items = ref<Item[]>([]),
  meta = ref<Meta>({ providers: [], sync: {} }),
  provider = ref(Number(localStorage.getItem("vp:reply-provider")) || 0);
const replyMode = ref<"review" | "auto">("review");
const reviewOnly = ref(false);
const review = createReview(
  () => items.value,
  refresh,
  (message) => emit("notify", message),
);
provide(reviewKey, review);
const { selected: chosen, confirmList, busy: reviewBusy } = review;
watch(provider, (id) => localStorage.setItem("vp:reply-provider", String(id)));
const search = ref(""),
  filter = ref<
    "all" | "running" | "paused" | "missing" | "inbox" | "published"
  >("all"),
  selected = ref<number[]>([]),
  busy = ref(false),
  offline = ref(false),
  links = ref("");
const dialog = ref<"" | "cloud" | "import" | "edit" | "history" | "mcp">("");
const inboxView = ref(false),
  models = ref<string[]>([]),
  modelLoading = ref(false),
  modelNote = ref("");
let modelVersion = 0;
function clearModels() {
  modelVersion++;
  models.value = [];
  modelLoading.value = false;
  modelNote.value = "";
}
const mcpConfig = computed(() =>
  JSON.stringify(
    {
      mcpServers: {
        VideoPublisher: { command: meta.value.mcp, args: ["--mcp"] },
      },
    },
    null,
    2,
  ),
);
const title = ref(""),
  address = ref(""),
  editing = ref<Item>(),
  sample = ref(""),
  answer = ref("");
const defaultRule = (): Rule => ({
  provider: provider.value,
  context: "",
  instruction: "语气友好，简短直接。",
});
const rule = ref(defaultRule());
const blank = (): Provider => ({
  id: 0,
  version: 0,
  name: "",
  protocol: "chat",
  base: "",
  model: "",
});
const cloud = ref(blank()),
  secret = ref("");
const logs = ref<Log[]>([]),
  logPage = ref(0),
  more = ref(false);
const current = computed(() =>
  items.value.filter((i) => i.platform === platform.value),
);
const visible = computed(() => {
  const query = search.value.trim().toLowerCase();
  return current.value.filter((i) => {
    if (filter.value === "running" && !i.enabled) return false;
    if (filter.value === "paused" && i.enabled) return false;
    if (filter.value === "missing" && i.rules?.context.trim()) return false;
    if (filter.value === "inbox" && !i.total) return false;
    if (filter.value === "published" && !i.published) return false;
    return (i.video + " " + (i.title || "")).toLowerCase().includes(query);
  });
});
const pageSize = 5;
const videoPage = ref(0),
  collection = ref<HTMLElement>();
const pageCount = computed(() =>
  Math.max(1, Math.ceil(visible.value.length / pageSize)),
);
const pageVideos = computed(() =>
  visible.value.slice(
    videoPage.value * pageSize,
    (videoPage.value + 1) * pageSize,
  ),
);
watch([platform, search, filter], () => (videoPage.value = 0));
watch(pageCount, (n) => {
  videoPage.value = Math.min(videoPage.value, n - 1);
});
async function turnPage(index: number) {
  videoPage.value = Math.min(pageCount.value - 1, Math.max(0, index));
  await nextTick();
  collection.value?.scrollIntoView({ block: "start" });
}
const picked = computed(() =>
  visible.value.filter((i) => selected.value.includes(i.id)),
);
const startable = computed(() =>
  picked.value.filter((i) => !i.enabled && !i.testing),
);
const running = computed(() => picked.value.filter((i) => i.enabled));
const all = computed(
  () => !!visible.value.length && picked.value.length === visible.value.length,
);
const initialized = new Set<number>();
function suggest() {
  for (const i of visible.value) {
    if (i.published && !initialized.has(i.id) && !i.enabled && !i.testing) {
      initialized.add(i.id);
      if (
        !localStorage.getItem("vp:exclude:" + i.published) &&
        !selected.value.includes(i.id)
      )
        selected.value.push(i.id);
    }
  }
}
function toggle(i: Item, checked: boolean) {
  if (i.published) {
    const k = "vp:exclude:" + i.published;
    if (checked) localStorage.removeItem(k);
    else localStorage.setItem(k, "1");
  }
  if (checked) {
    if (!selected.value.includes(i.id)) selected.value.push(i.id);
  } else selected.value = selected.value.filter((id) => id !== i.id);
}
function selectAll() {
  const on = !all.value;
  visible.value.forEach((i) => toggle(i, on));
}
const service = (id: number) => meta.value.providers.find((p) => p.id === id);
const sync = computed(() => meta.value.sync[platform.value]);
const clock = (seconds: number) =>
  new Date(seconds * 1000).toLocaleString("zh-CN");
const connected = computed(() =>
  ["已连接", "待检测"].includes(props.accounts[platform.value]),
);
let closed = false,
  version = 0,
  timer = 0;
const rpc = <T = unknown,>(op: string, data: object = {}) =>
  invoke<T>("rpc", { payload: { op: "comment_" + op, ...data } });
async function refresh() {
  const v = ++version;
  try {
    const [rows, info] = await Promise.all([
      rpc<Item[]>("status"),
      rpc<Meta>("providers"),
    ]);
    if (closed || v !== version) return;
    items.value = rows;
    if (!busy.value && !dialog.value && !search.value && filter.value === "all")
      suggest();
    meta.value = info;
    offline.value = false;
    if (!service(provider.value)) provider.value = info.providers[0]?.id || 0;
  } catch {
    if (v === version) offline.value = true;
  }
}
onMounted(() => {
  void refresh();
  timer = window.setInterval(refresh, 3000);
  window.addEventListener("keydown", onKey);
});
onUnmounted(() => {
  closed = true;
  clearInterval(timer);
  window.removeEventListener("keydown", onKey);
});
function onKey(event: KeyboardEvent) {
  if (event.key !== "Escape") return;
  if (confirmList.value.length) {
    if (!reviewBusy.value) confirmList.value = [];
  } else if (dialog.value && !busy.value) close();
}
const replyTitle = (status: string) =>
  status === "sent"
    ? "已回复"
    : status === "dismissed"
      ? "已跳过"
      : status === "unknown"
        ? "待核实"
        : status === "queued" || status === "sending"
          ? "待发送"
          : "回复草稿";
watch(platform, () => {
  replyMode.value = "review";
  initialized.clear();
  search.value = "";
  filter.value = "all";
  selected.value = [];
});
watch([search, filter], () => (selected.value = []));
watch(platform, suggest, { flush: "post" });
watch([rule, sample], () => (answer.value = ""), { deep: true });
function close() {
  clearModels();
  dialog.value = "";
  secret.value = "";
  answer.value = "";
  sample.value = "";
  links.value = "";
  logs.value = [];
}
async function run(fn: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  try {
    await fn();
    await refresh();
  } catch (e) {
    emit("notify", e);
  } finally {
    busy.value = false;
  }
}
function manage(p?: Provider) {
  clearModels();
  cloud.value = p ? { ...p } : blank();
  secret.value = "";
  dialog.value = "cloud";
  if (p) void loadModels();
}
function autoDiscover() {
  if (
    dialog.value === "cloud" &&
    !modelLoading.value &&
    !modelNote.value &&
    cloud.value.base.trim() &&
    secret.value.trim()
  )
    void loadModels();
}
function pastedKey() {
  window.setTimeout(autoDiscover, 0);
}
async function loadModels() {
  const id = ++modelVersion;
  modelLoading.value = true;
  modelNote.value = "正在拉取可用模型…";
  try {
    const job = await rpc<string>("models", {
      ...cloud.value,
      secret: secret.value,
    });
    while (!closed && id === modelVersion) {
      await new Promise((resolve) => window.setTimeout(resolve, 250));
      if (closed || id !== modelVersion) return;
      const result = await rpc<{ models?: string[]; error?: string } | null>(
        "models_result",
        { job },
      );
      if (id !== modelVersion) return;
      if (!result) continue;
      if (result.error) throw result.error;
      models.value = result.models || [];
      modelNote.value = models.value.length
        ? "已拉取 " + models.value.length + " 个模型"
        : "未找到可用模型";
      if (cloud.value.protocol === "ollama") {
        if (!cloud.value.model)
          cloud.value.model =
            models.value.find((m) => m === "qwen2.5:3b") ||
            models.value[0] ||
            "";
        if (!cloud.value.name) cloud.value.name = "本机 Ollama";
      }
      if (cloud.value.model && !models.value.includes(cloud.value.model))
        modelNote.value += "，列表未包含当前模型，请确认可用性";
      return;
    }
  } catch (e) {
    if (id === modelVersion) modelNote.value = String(e);
  } finally {
    if (id === modelVersion) modelLoading.value = false;
  }
}
function changeProtocol() {
  clearModels();
  secret.value = "";
  cloud.value.model = "";
  cloud.value.base = "";
  if (cloud.value.protocol === "ollama") void loadModels();
}
function saveCloud() {
  return run(async () => {
    provider.value = await rpc<number>("provider_save", {
      ...cloud.value,
      secret: secret.value,
    });
    close();
    emit("notify", "模型服务已保存");
  });
}
function removeCloud() {
  return run(async () => {
    if (!(await confirm("删除这项模型配置和密钥？视频背景与评论库会保留。")))
      return;
    await rpc("provider_delete", {
      id: cloud.value.id,
      version: cloud.value.version,
    });
    close();
  });
}
function importLinks() {
  return run(async () => {
    const res = await rpc<{ added: number; total: number }>("import", {
      platform: platform.value,
      links: links.value,
    });
    close();
    emit(
      "notify",
      "已新增 " +
        res.added +
        " 条，跳过重复 " +
        (res.total - res.added) +
        " 条",
    );
  });
}
function edit(item: Item) {
  editing.value = item;
  title.value = item.title || "";
  address.value = item.video;
  rule.value = item.rules ? { ...item.rules } : defaultRule();
  if (!service(rule.value.provider)) rule.value.provider = provider.value;
  dialog.value = "edit";
}
function save() {
  return run(async () => {
    await rpc("save", {
      id: editing.value!.id,
      platform: platform.value,
      url: address.value,
      title: title.value,
      rules: rule.value,
    });
    close();
    emit("notify", "已保存这条视频的背景和回复设置");
  });
}
function remove() {
  return run(async () => {
    if (
      !(await confirm(
        "从视频库移除这条视频及其回复设置？已入库的评论与去重记录会保留。",
      ))
    )
      return;
    await rpc("delete", { id: editing.value!.id });
    close();
  });
}
function batch(enable: boolean) {
  return run(async () => {
    const mode = replyMode.value;
    const list = enable ? startable.value : running.value;
    if (!list.length) return;
    const server = service(provider.value);
    if (enable) {
      if (!server) return manage();
      const missing = list.filter((i) => !i.rules?.context.trim());
      if (missing.length)
        throw (
          "请先为 " +
          missing.length +
          " 条视频补充背景，例如 " +
          (missing[0].title || missing[0].video)
        );
      if (
        !(await confirm(
          "将开启" +
            sites[platform.value] +
            "的 " +
            list.length +
            " 条视频。\n" +
            list
              .slice(0, 5)
              .map((i) => (i.title || i.video).slice(0, 45))
              .join("\n") +
            (list.length > 5 ? "\n…" : "") +
            "\n\n每条视频使用各自保存的背景。新评论、视频背景和回复要求会发送到 " +
            server.name +
            "（" +
            server.base +
            "，" +
            server.model +
            (server.protocol === "ollama"
              ? "）。将使用本机模型。"
              : "）。此服务可能产生费用。") +
            (mode === "auto"
              ? "AI 生成的回复将直接公开发送，请确认是自己的作品。"
              : "只为新增一级评论生成草稿，须由你勾选并确认后才会公开发送。"),
          {
            title: mode === "auto" ? "批量开启自动发送" : "开启人工审核",
            okLabel: mode === "auto" ? "确认自动发送" : "开启人工审核",
            cancelLabel: "取消",
          },
        ))
      )
        return;
    }
    const n = await rpc<number>(enable ? "batch_enable" : "batch_pause", {
      mode,
      platform: platform.value,
      selected: list.map((i) => ({
        id: i.id,
        video: i.video,
        revision: i.revision,
      })),
      provider: server?.id,
      version: server?.version,
      confirmed: enable,
    });
    selected.value = [];
    replyMode.value = "review";
    emit(
      "notify",
      (enable
        ? mode === "auto"
          ? "已开启自动发送 "
          : "已开启人工审核 "
        : "已暂停 ") +
        n +
        " 条视频",
    );
  });
}
function preview() {
  return run(async () => {
    const p = service(rule.value.provider);
    if (!p) throw "请先保存并选择模型服务";
    const job = await rpc<string>("preview", {
      rules: rule.value,
      version: p.version,
      text: sample.value,
    });
    answer.value = "正在生成…";
    try {
      while (!closed) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        const res = await rpc<{ error?: string; reply?: string } | null>(
          "result",
          { job },
        );
        if (!res) continue;
        answer.value = res.error || res.reply || "模型选择跳过该评论";
        break;
      }
    } catch (e) {
      answer.value = "";
      throw e;
    }
  });
}
function test(item: Item) {
  return run(async () => {
    const p = service(item.rules?.provider || 0);
    if (!p) throw "请先编辑视频并保存回复模型";
    if (
      !(await confirm(
        "最多读取 3 条已有评论发送给 " +
          p.name +
          "（" +
          p.base +
          (p.protocol === "ollama"
            ? "）在本机生成。"
            : "）进行生成，可能产生费用。") +
          "浏览器会断网试填一条并清空，不发送回复。",
      ))
    )
      return;
    await rpc("test", {
      id: item.id,
      video: item.video,
      rules: item.rules,
      version: p.version,
    });
  });
}
function history(item: Item, page = 0) {
  return run(async () => {
    const res = await rpc<{ rows: Log[]; more: boolean }>("history", {
      platform: item.platform,
      video: item.video,
      page,
    });
    editing.value = item;
    logPage.value = page;
    logs.value = res.rows;
    more.value = res.more;
    dialog.value = "history";
  });
}
</script>
<template>
  <div class="list assistant">
    <div class="line modes">
      <button
        :aria-pressed="!inboxView"
        @click="
          inboxView = false;
          reviewOnly = false;
        "
      >
        <Film />视频管理
      </button>
      <button
        :aria-pressed="inboxView && !reviewOnly"
        @click="
          inboxView = true;
          reviewOnly = false;
        "
      >
        <MessagesSquare />统一评论
      </button>
      <button
        :aria-pressed="reviewOnly"
        @click="
          inboxView = true;
          reviewOnly = true;
        "
      >
        待审核 {{ meta.reviews || 0 }}
      </button>
      <div class="grow"></div>
      <button class="border" @click="dialog = 'mcp'">MCP 服务</button>
      <button class="border" @click="manage(service(provider))">
        <Cloud />模型服务
      </button>
    </div>
    <div v-if="chosen.length" class="line review-bar">
      <b>已勾选 {{ chosen.length }} 条回复</b>
      <button class="link" :disabled="reviewBusy" @click="review.clear">
        取消勾选
      </button>
      <div class="grow"></div>
      <button class="primary" :disabled="reviewBusy" @click="review.check">
        批量确认发送
      </button>
    </div>
    <CommentInbox
      v-if="inboxView"
      :key="String(reviewOnly)"
      :review-only="reviewOnly"
      :changes="meta.changes"
      :sync="meta.inbox || {}"
      :minutes="meta.minutes"
      :backfill="!!meta.backfill"
      :videos="items"
      :providers="meta.providers"
      @refresh="refresh"
      @notify="emit('notify', $event)"
    />
    <template v-else>
      <section class="card toolbar">
        <div class="line">
          <div class="platforms">
            <button
              v-for="(name, k) in sites"
              :key="k"
              :disabled="busy"
              :aria-pressed="platform === k"
              @click="platform = k"
            >
              <PlatformIcon :k="k" />{{ name
              }}<span>{{ items.filter((i) => i.platform === k).length }}</span>
            </button>
          </div>
          <div class="grow"></div>
          <span class="origin">映发投稿自动勾选，默认人工审核</span>
        </div>
        <div class="line tools">
          <div class="search grow">
            <Search /><input
              v-model="search"
              placeholder="搜索视频标题或作品 ID"
              aria-label="搜索视频"
            />
          </div>
          <select v-model="filter" aria-label="筛选视频" :disabled="busy">
            <option value="all">全部视频</option>
            <option value="published">映发投稿</option>
            <option value="running">已开启</option>
            <option value="paused">已暂停</option>
            <option value="missing">待填背景</option>
            <option value="inbox">有评论记录</option>
          </select>
          <button class="border" @click="dialog = 'import'">
            <Plus />批量导入
          </button>
          <button
            class="primary"
            :disabled="busy || sync?.running"
            @click="
              run(async () => {
                await rpc('sync', { platform });
              })
            "
          >
            <RefreshCw />{{ sync?.running ? "同步中…" : "同步作品" }}
          </button>
        </div>
        <p v-if="offline" class="bad">后台服务未连接，请稍后刷新。</p>
        <p v-else-if="!connected">
          <button class="link" @click="emit('accounts')">
            请在账号管理登录{{ sites[platform] }} <ChevronRight />
          </button>
        </p>
        <p v-else-if="sync">{{ sync.note }}</p>
      </section>
      <section ref="collection" class="card collection">
        <div class="line batch">
          <label class="check"
            ><input
              type="checkbox"
              :checked="all"
              :indeterminate="!!picked.length && !all"
              :disabled="!visible.length || busy"
              @change="selectAll"
            />全选筛选结果</label
          >
          <span>已选 {{ picked.length }} / {{ visible.length }} 条</span>
          <div class="grow"></div>
          <select v-model="replyMode" :disabled="busy" aria-label="回复模式">
            <option value="review">人工审核</option>
            <option value="auto">自动发送</option>
          </select>
          <select
            aria-label="批量使用的回复模型"
            v-model="provider"
            :disabled="busy"
          >
            <option :value="0" disabled>请先配置回复模型</option>
            <option v-for="p in meta.providers" :key="p.id" :value="p.id">
              {{ p.name }} · {{ p.model }}
            </option>
          </select>
          <button
            class="border"
            @click="batch(false)"
            :disabled="busy || !running.length"
          >
            <Pause />暂停所选
          </button>
          <button
            class="primary"
            @click="batch(true)"
            :disabled="busy || !startable.length"
          >
            <Play />{{ replyMode === "auto" ? "开启自动发送" : "开启人工审核" }}
          </button>
        </div>
        <div v-if="!visible.length" class="blank">
          <Film />
          <h2>
            {{
              search || filter !== "all"
                ? "没有匹配的视频"
                : "还没有" + sites[platform] + "视频"
            }}
          </h2>
          <p>
            {{
              search || filter !== "all"
                ? "请更换搜索内容或筛选条件。"
                : "同步已登录账号的作品，或批量粘贴视频链接。"
            }}
          </p>
          <p v-if="!search && filter === 'all'">
            选择视频和模型，开启人工审核后只为新增评论生成草稿。
          </p>
        </div>
        <div v-if="visible.length" class="line video-pages">
          <span class="grow"
            >按发布时间从新到旧 · 共 {{ visible.length }} 个视频</span
          >
          <template v-if="pageCount > 1">
            <button
              class="border"
              :disabled="!videoPage || busy"
              @click="turnPage(videoPage - 1)"
            >
              上一页
            </button>
            <span>第 {{ videoPage + 1 }} / {{ pageCount }} 页</span>
            <button
              class="border"
              :disabled="videoPage + 1 >= pageCount || busy"
              @click="turnPage(videoPage + 1)"
            >
              下一页
            </button>
          </template>
        </div>
        <article v-for="item in pageVideos" :key="item.id" class="video">
          <div class="line">
            <input
              type="checkbox"
              :checked="selected.includes(item.id)"
              @change="
                toggle(item, ($event.target as HTMLInputElement).checked)
              "
              :value="item.id"
              :aria-label="'选择 ' + (item.title || item.video)"
              :disabled="busy"
            />
            <div class="grow">
              <span class="badge origin" v-if="item.published">映发投稿</span>
              <b>{{ item.title || item.video }}</b>
              <p class="published">
                {{
                  item.published_at
                    ? clock(item.published_at) + " 发布"
                    : "发布时间待同步"
                }}<span v-if="item.title"> · {{ item.video }}</span>
              </p>
            </div>
            <span
              class="badge"
              :class="{ active: item.enabled, alert: item.uncertain }"
              >{{
                item.testing
                  ? "读取中"
                  : item.enabled
                    ? item.mode === "auto"
                      ? "自动发送中"
                      : "人工审核中"
                    : item.uncertain
                      ? "待核实"
                      : "已暂停"
              }}</span
            >
          </div>
          <div class="detail">
            <p class="summary" :title="item.rules?.context">
              <span>视频背景</span
              >{{ item.rules?.context || "待填写，点击编辑补充" }}
            </p>
            <div class="line">
              <small
                >{{
                  service(item.rules?.provider || 0)?.name || "未选择服务"
                }}
                · 已回复 {{ item.sent }} 条</small
              >
              <div class="grow"></div>
              <button
                class="link"
                :disabled="busy || !!item.enabled || item.testing"
                title="只读取已有评论并入库，不调用模型或发送回复"
                @click="
                  run(async () => {
                    await rpc('collect', { id: item.id, video: item.video });
                  })
                "
              >
                只读入库
              </button>
              <button
                class="link"
                @click="test(item)"
                :disabled="
                  busy || !!item.enabled || item.testing || !item.rules?.context
                "
              >
                试填不发送
              </button>
              <button
                class="border"
                @click="edit(item)"
                :disabled="busy || !!item.enabled || item.testing"
              >
                编辑背景
              </button>
            </div>
            <p>
              {{ item.checked ? clock(item.checked) + " · " : ""
              }}{{ item.note }}
            </p>
            <VideoComments
              :item="item"
              :changes="meta.changes"
              :labels="labels"
              :synced="meta.inbox?.[platform]?.checked"
              @open="history(item)"
              @refresh="refresh"
              @notify="emit('notify', $event)"
            />
          </div>
        </article>
        <div v-if="pageCount > 1" class="line video-pages bottom">
          <button
            class="border"
            :disabled="!videoPage || busy"
            @click="turnPage(videoPage - 1)"
          >
            上一页
          </button>
          <span>第 {{ videoPage + 1 }} / {{ pageCount }} 页</span>
          <button
            class="border"
            :disabled="videoPage + 1 >= pageCount || busy"
            @click="turnPage(videoPage + 1)"
          >
            下一页
          </button>
        </div>
      </section>
      <p>
        人工审核仅为开启后的新增一级评论生成草稿。需勾选并确认后才会发送。切换模式请先暂停对应视频。
      </p>
    </template>
    <div class="veil" v-if="confirmList.length">
      <section role="dialog" aria-modal="true" class="popup card">
        <h2>确认公开发送 {{ confirmList.length }} 条回复</h2>
        <p>将使用以下文字逐条发送。未勾选的草稿不会发送。</p>
        <div v-for="d in confirmList" :key="d.key" class="review-check">
          <b>{{ sites[d.platform as Key] }} · {{ d.title }}</b>
          <p>{{ d.author || "观众" }} · {{ d.body }}</p>
          <strong>{{ d.reply }}</strong>
        </div>
        <div class="line footer">
          <button
            class="border"
            :disabled="reviewBusy"
            @click="confirmList = []"
          >
            返回修改
          </button>
          <div class="grow"></div>
          <button
            class="primary"
            :disabled="reviewBusy"
            @click="review.apply('send', confirmList)"
          >
            确认公开发送 {{ confirmList.length }} 条
          </button>
        </div>
      </section>
    </div>
    <div class="veil" v-if="dialog">
      <section role="dialog" aria-modal="true" class="popup card">
        <button
          class="link close"
          :disabled="busy"
          aria-label="关闭"
          @click="close"
        >
          <X />
        </button>
        <template v-if="dialog === 'mcp'">
          <h2>映发 MCP 服务</h2>
          <p>
            将以下配置添加到可信的 MCP 客户端。客户端按需启动本机 stdio
            服务，读取映发数据库。请求同步时请保持映发运行。
          </p>
          <textarea
            v-if="meta.mcp"
            class="links"
            readonly
            aria-label="MCP 客户端配置"
            :value="mcpConfig"
            @click="($event.target as HTMLTextAreaElement).select()"
          ></textarea>
          <p v-else>
            开发版请使用虚拟环境中的 Python 启动 backend/main.py --mcp。
          </p>
          <p>
            可读取视频背景、评论原文和昵称。支持本机模型预览，不能发布视频、开启自动回复或发送评论。请勿将配置交给不可信的客户端。
          </p>
        </template>
        <template v-else-if="dialog === 'cloud'">
          <h2><Cloud />模型服务</h2>
          <div class="line chips">
            <button
              v-for="p in meta.providers"
              :key="p.id"
              class="border"
              :aria-pressed="p.id === cloud.id"
              @click="manage(p)"
            >
              {{ p.name }}</button><button class="border" @click="manage()">
              <Plus />新增服务
            </button>
          </div>
          <div class="line">
            <label class="grow"
              >服务名称<input
                maxlength="50"
                v-model="cloud.name"
                placeholder="例如 主力中转"
            /></label>
            <label class="grow"
              >接口协议<select
                v-model="cloud.protocol"
                @change="changeProtocol"
              >
                <option v-for="(label, k) in protocols" :key="k" :value="k">
                  {{ label }}
                </option>
              </select></label
            >
          </div>
          <template v-if="cloud.protocol === 'ollama'">
            <label
              >本机模型<select v-model="cloud.model" aria-label="本机模型">
                <option
                  v-if="cloud.model && !models.includes(cloud.model)"
                  :value="cloud.model"
                >
                  {{ cloud.model }}
                </option>
                <option v-for="m in models" :key="m" :value="m">
                  {{ m }}
                </option>
              </select></label
            >
            <p>
              仅连接本机 127.0.0.1:11434。请先启动 Ollama
              并安装模型。服务不可用时不会切换到云端。
            </p>
          </template>
          <template v-else>
            <label
              >接口地址 · Base URL<input
                v-model="cloud.base"
                @input="clearModels"
                @change="autoDiscover"
                autocomplete="off"
                placeholder="https://你的中转域名/v1"
            /></label>
            <p>
              填写包含版本的 HTTPS 地址，程序会补全
              {{ suffix[cloud.protocol] }}。
            </p>
            <label
              >API Key<input
                v-model="secret"
                @input="clearModels"
                @paste="pastedKey"
                @change="autoDiscover"
                type="password"
                autocomplete="new-password"
                :placeholder="
                  cloud.id ? '地址和协议不变时留空保留原密钥' : '粘贴服务商密钥'
                "
            /></label>
            <p>
              密钥由 Windows
              加密保存。填好地址和密钥后自动查询模型列表，不发送评论或视频背景。请只使用可信地址。
            </p>
            <label
              >可用模型
              <select
                aria-label="云端可用模型"
                :disabled="!models.length"
                :value="models.includes(cloud.model) ? cloud.model : ''"
                @change="
                  cloud.model = ($event.target as HTMLSelectElement).value
                "
              >
                <option value="" disabled>选择模型或在下方手动填写</option>
                <option v-for="m in models" :key="m" :value="m">{{ m }}</option>
              </select>
            </label>
            <label
              >模型 ID<input
                v-model="cloud.model"
                placeholder="填写服务商提供的模型标识"
            /></label>
          </template>
          <div class="line">
            <button
              class="link"
              :disabled="modelLoading || busy"
              @click="loadModels"
            >
              <RefreshCw />刷新模型
            </button>
            <small role="status">{{ modelNote }}</small>
          </div>
          <div class="line footer">
            <button
              class="link danger"
              v-if="cloud.id"
              :disabled="busy"
              @click="removeCloud"
            >
              <Trash2 />删除服务
            </button>
            <div class="grow"></div>
            <button
              class="primary"
              :disabled="busy || !cloud.model.trim()"
              @click="saveCloud"
            >
              保存服务
            </button>
          </div>
        </template>
        <template v-else-if="dialog === 'import'">
          <h2>批量导入 · {{ sites[platform] }}</h2>
          <label
            >每行一条完整视频链接或作品 ID<textarea
              class="links"
              v-model="links"
              placeholder="支持一次导入 300 条。短链接请先展开。"
            />
          </label>
          <p>重复视频会自动跳过，不覆盖已保存的背景。导入后请逐条编辑背景。</p>
          <button
            class="primary"
            @click="importLinks"
            :disabled="busy || !links.trim()"
          >
            导入视频
          </button>
        </template>
        <template v-else-if="dialog === 'edit'">
          <h2>编辑视频 · {{ sites[platform] }}</h2>
          <label
            >视频标题<input
              maxlength="160"
              v-model="title"
              placeholder="便于区分作品的名称"
          /></label>
          <label
            >作品 ID 或同一视频的新链接<input
              v-model="address"
              autocomplete="off"
          /></label>
          <details v-if="editing?.legacy">
            <summary>查看旧关键词设置</summary>
            <p v-for="v in editing.legacy" :key="v.keywords">
              {{ v.keywords }} → {{ v.reply }}
            </p>
          </details>
          <label
            >视频背景<span>{{ rule.context.length }} / 3000</span
            ><textarea
              v-model="rule.context"
              maxlength="3000"
              :disabled="busy"
              placeholder="只写这条视频中可公开的事实和常见问题答案。"
            />
          </label>
          <label
            >回复要求<textarea
              class="short"
              v-model="rule.instruction"
              maxlength="600"
              :disabled="busy"
            />
          </label>
          <label
            >回复模型<select v-model="rule.provider" :disabled="busy">
              <option :value="0">稍后选择</option>
              <option v-for="p in meta.providers" :key="p.id" :value="p.id">
                {{ p.name }} · {{ p.model }}
              </option>
            </select></label
          >
          <label
            >模拟评论<input
              v-model="sample"
              maxlength="1500"
              :disabled="busy"
              placeholder="输入观众可能提出的问题"
          /></label>
          <p>
            {{
              service(rule.provider)?.protocol === "ollama"
                ? "预览在本机运行，不会公开发送。"
                : "预览会把背景、要求与模拟评论发给所选服务，可能产生费用。不会公开发送。"
            }}
          </p>
          <p class="sample" v-if="answer">{{ answer }}</p>
          <div class="line footer">
            <button class="link danger" :disabled="busy" @click="remove">
              <Trash2 />移除视频
            </button>
            <div class="grow"></div>
            <button
              class="border"
              :disabled="
                busy || !sample.trim() || !rule.provider || !rule.context.trim()
              "
              @click="preview"
            >
              <Sparkles />生成预览</button
            ><button class="primary" :disabled="busy" @click="save">
              保存设置
            </button>
          </div>
        </template>
        <template v-else-if="dialog === 'history' && editing">
          <h2>评论库</h2>
          <p>{{ editing.title || editing.video }}</p>
          <p v-if="!logs.length" class="sample">
            暂无记录。可在视频列表点击「只读入库」，或开启人工审核后等待下一轮检查。
          </p>
          <article v-for="log in logs" :key="log.cid" class="record">
            <div class="line">
              <small>{{ clock(log.created) }} · {{ log.cid }}</small>
              <div class="grow"></div>
              <strong>{{ labels[log.status] }}</strong>
            </div>
            <p>{{ log.body }}</p>
            <p v-if="log.reply" class="sample">
              {{ replyTitle(log.status) }} · {{ log.reply }}
            </p>
          </article>
          <div class="line footer">
            <button
              class="border"
              :disabled="busy || !logPage"
              @click="history(editing, logPage - 1)"
            >
              上一页</button
            ><span>第 {{ logPage + 1 }} 页</span
            ><button
              class="border"
              :disabled="busy || !more"
              @click="history(editing, logPage + 1)"
            >
              下一页
            </button>
            <div class="grow"></div>
            <button
              class="link"
              :disabled="busy"
              @click="history(editing, logPage)"
            >
              刷新记录
            </button>
          </div>
        </template>
      </section>
    </div>
  </div>
</template>
<style scoped>
.assistant {
  font-size: 14px;
}
.modes {
  flex-wrap: wrap;
  margin: 0 0 16px;
}
.modes button {
  padding: 10px 15px;
  border-radius: 10px;
  font-weight: 600;
}
.origin {
  font-size: 12px;
  color: var(--purple);
}
.video .origin {
  margin-right: 6px;
  background: #efedff;
}
.toolbar,
.collection {
  margin-bottom: 16px;
}
.line,
.platforms,
.check {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.platforms {
  gap: 6px;
}
.platforms button {
  border-radius: 10px;
  padding: 8px 11px;
  font-weight: 600;
}
.platforms span {
  font-size: 12px;
  color: var(--quiet);
}
[aria-pressed="true"] {
  color: var(--purple);
  background: #efedff;
}
.platforms :deep(.logo) {
  zoom: 0.8;
}
.tools,
.chips,
.footer {
  margin-top: 17px;
}
.search {
  position: relative;
  min-width: 200px;
}
.search input {
  margin: 0;
  padding-left: 38px;
}
.search svg {
  position: absolute;
  left: 12px;
  top: 13px;
  color: var(--quiet);
}
.assistant p,
.assistant small {
  font-size: 13px;
  line-height: 1.65;
  color: var(--quiet);
  margin: 6px 0 0;
  overflow-wrap: anywhere;
}
.assistant .bad,
.danger {
  color: #be364b;
}
.collection {
  padding-block: 0;
}
.review-bar {
  position: sticky;
  top: 0;
  z-index: 3;
  background: #f0eefe;
  color: #5042bc;
  border: 1px solid #dfdafd;
  border-radius: 12px;
  padding: 10px 16px;
  margin-bottom: 12px;
  font-size: 14px;
}
.review-check {
  margin: 12px 0;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 10px;
  overflow-wrap: anywhere;
  font-size: 14px;
}
.review-check strong {
  display: block;
  margin-top: 10px;
  color: var(--purple);
}
.batch {
  flex-wrap: wrap;
  position: sticky;
  top: 0;
  z-index: 1;
  background: white;
  box-shadow: 0 1px var(--line);
  padding: 16px 0;
  color: var(--quiet);
  font-size: 13px;
}
.review-bar ~ .collection .batch {
  position: static;
}
.tools select {
  width: auto;
  margin: 0;
}
.video {
  scroll-margin-top: 112px;
}
.video-pages {
  font-size: 13px;
  color: var(--quiet);
  padding: 12px 0;
}
.assistant .video-pages .border {
  padding: 5px 11px;
  font-size: 13px;
}
.video-pages.bottom {
  border-top: 1px solid var(--line);
  justify-content: center;
}
.assistant .published {
  color: #535f7f;
}
.published span {
  color: var(--quiet);
}
.batch select {
  margin: 0;
  width: auto;
  max-width: 235px;
  min-width: 150px;
}
.check {
  margin: 0;
  color: #353b54;
}
input[type="checkbox"] {
  width: 16px;
  height: 16px;
  accent-color: var(--purple);
  cursor: pointer;
  margin: 0;
  flex: none;
}
.assistant .border,
.assistant .primary {
  padding: 9px 15px;
}
.line svg {
  width: 16px;
  height: 16px;
}
.blank {
  padding: 55px 0;
  text-align: center;
  border-top: 1px solid var(--line);
}
.blank svg {
  width: 40px;
  height: 40px;
  color: #9887ec;
}
.blank h2 {
  justify-content: center;
  margin: 12px 0;
  font-size: 17px;
}
article {
  border-top: 1px solid var(--line);
  padding: 18px 0;
  overflow-wrap: anywhere;
}
.video b {
  font-size: 15px;
}
.video p {
  margin-top: 3px;
}
.detail {
  margin-left: 28px;
}
.summary {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  padding: 4px 0;
}
.summary span {
  margin-right: 10px;
  color: #444c64;
}
.badge {
  border-radius: 8px;
  padding: 4px 10px;
  background: #f4f5f9;
  color: #646b80;
  font-size: 12px;
}
.active {
  background: #e6f8ef;
  color: #058566;
}
.alert {
  color: #be364b;
  background: #fff0f1;
}
.popup {
  width: min(650px, 92vw);
}
.popup h2 {
  justify-content: flex-start;
}
.popup label {
  margin-top: 14px;
}
.popup textarea {
  height: 102px;
}
.popup .links {
  height: 200px;
}
.popup .short {
  height: 62px;
}
.popup .primary {
  margin: 0;
}
.popup > .primary,
.popup details {
  margin-top: 14px;
}
.sample {
  padding: 12px;
  background: #f5f3ff;
  border-radius: 8px;
  color: #413667 !important;
  user-select: text;
}
.record {
  margin-top: 12px;
  user-select: text;
}
.record p {
  color: #303450;
  white-space: pre-wrap;
}
@media (max-width: 1010px) {
  .line {
    gap: 8px;
  }
  .assistant .border,
  .assistant .primary {
    padding: 9px 10px;
  }
  .batch select {
    max-width: 175px;
  }
  .platforms button {
    padding: 7px;
  }
  .toolbar,
  .collection {
    padding-inline: 14px;
  }
}
</style>
