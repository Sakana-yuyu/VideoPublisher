<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from "vue";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { open, confirm } from "@tauri-apps/plugin-dialog";
import {
  Send,
  PanelTop,
  FolderOpen,
  Users,
  History,
  Layers,
  ImagePlus,
  ScanLine,
  ChevronRight,
  ChevronDown,
  ShieldCheck,
  Trash2,
  ArrowLeft,
  RefreshCw,
  BookmarkPlus,
  X,
  Eye,
  SlidersHorizontal,
  Info,
  Clapperboard,
  FilePenLine,
  MessageSquareText,
} from "lucide-vue-next";
import CommentAssistant from "./CommentAssistant.vue";
import PlatformIcon from "./PlatformIcon.vue";

const names: Record<string, string> = {
  dy: "抖音",
  xhs: "小红书",
  bili: "哔哩哔哩",
  wx: "微信视频号",
  ks: "快手",
  bjh: "百家号",
  tk: "TikTok",
  yt: "YouTube",
};
const keys = Object.keys(names);
const historyPlatform = ref("");
const historyGroups = computed(() =>
  keys
    .map((key) => ({
      key,
      tasks: state.value.tasks
        .filter((t) => t.platform === key)
        .sort((a, b) => b.created - a.created || b.id - a.id),
    }))
    .filter((group) => group.tasks.length),
);
const shownGroups = computed(() =>
  historyGroups.value.filter(
    (g) => !historyPlatform.value || historyPlatform.value === g.key,
  ),
);
const pages = [
  "新建发布",
  "发布记录",
  "草稿箱",
  "发布模板",
  "账号管理",
  "评论助手",
];
const icons = [PanelTop, History, FolderOpen, Layers, Users, MessageSquareText];
const page = ref(0),
  msg = ref(""),
  busy = ref(""),
  dialog = ref(""),
  online = ref(false),
  drag = ref(false);
const time = ref(""),
  templateName = ref(""),
  advanced = ref(false);
const empty = () => ({
  video: "",
  cover: "",
  wideCover: "",
  ratioCover: "",
  declaration: "",
  showBrowser: false,
  biliStrictTags: false,
  second: 0,
  title: "",
  desc: "",
  tagText: "",
  mode: "blur",
  platforms: ["dy", "xhs", "bili"],
  wxShort: "",
  audience: "",
  visibility: "",
  copyright: "",
  origin: "",
  category: "",
});
type Form = ReturnType<typeof empty>;
type Entry = { name: string; data: Form; id: string };
type Task = {
  id: number;
  created: number;
  platform: string;
  title: string;
  label: string;
  status: string;
  note: string;
  due: number;
  rehearsal: number;
};
type Media = {
  url: string;
  digest: string;
  dimensions: string;
  size: number;
  seconds: number;
};
type Cover = Record<string, { url: string; hash: string }>;
const form = ref<Form>({
  ...empty(),
  ...JSON.parse(localStorage.getItem("editor") || "{}"),
});
const saved = ref<Entry[]>(JSON.parse(localStorage.getItem("drafts") || "[]"));
const templates = ref<Entry[]>(
  JSON.parse(localStorage.getItem("templates") || "[]"),
);
const media = ref<Media>(),
  images = ref<Cover>({}),
  error = ref(""),
  rendering = ref(false);
const state = ref<{
  accounts: Record<string, string>;
  tasks: Task[];
  active: string[];
}>({ accounts: {}, tasks: [], active: [] });
const running = computed(
  () =>
    state.value.tasks.filter((t) =>
      ["waiting", "running", "sending"].includes(t.status),
    ).length,
);
const accounts = (k: string) => state.value.accounts[k] || "未登录";
const tags = computed(() => [
  ...new Set(form.value.tagText.split(/[\s,，#、]+/).filter(Boolean)),
]);
const payload = () => ({ ...form.value, tags: tags.value });
const entries = computed(() =>
  page.value === 2 ? saved.value : templates.value,
);
const titleLen = computed(() => [...form.value.title].length);
const channelName = computed(() =>
  form.value.platforms.map((k) => names[k]).join("、"),
);
watch(advanced, async (open) => {
  if (open) {
    await nextTick();
    document
      .querySelector(".extra")
      ?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
});
watch(page, async () => {
  await nextTick();
  document.querySelector(".scroll")?.scrollTo(0, 0);
});
const limit = computed(() =>
  form.value.platforms.includes("xhs")
    ? 20
    : form.value.platforms.some((k) => k === "bjh" || k === "dy")
      ? 30
      : 80,
);
const previewKeys = computed(() =>
  form.value.platforms.filter((k) => images.value[k]),
);
const fileName = (path: string) => path.split(/[\\/]/).pop() || "";
let timer: number,
  interval: number,
  coverTimer: number,
  generation = 0,
  videoRequest = 0;
function show(text: unknown) {
  msg.value = String(text);
  clearTimeout(timer);
  timer = window.setTimeout(() => (msg.value = ""), 6000);
}
async function rpc<T = unknown>(op: string, args: object = {}): Promise<T> {
  if (!isTauri()) throw Error("请使用 Windows 客户端");
  return invoke<T>("rpc", { payload: { op, ...args } });
}
let refreshing = false;
async function refresh() {
  if (refreshing || !isTauri()) return;
  refreshing = true;
  try {
    state.value = await rpc<typeof state.value>("status");
    online.value = true;
  } catch {
    online.value = false;
  } finally {
    refreshing = false;
  }
}
async function act(op: string, args: object = {}) {
  try {
    await rpc(op, args);
    await refresh();
  } catch (e) {
    show(e);
  }
}
async function account(k: string, op: string) {
  if (
    op === "remove" &&
    !(await confirm("清除该平台在映发中的本机登录数据？发布记录将保留。", {
      title: "移除账号",
    }))
  )
    return;
  await act(op, { key: k });
}
async function resolve(t: Task, sent: boolean) {
  if (
    await confirm(
      sent
        ? "确定已在平台查到本次投稿？"
        : "请先确认平台无本次投稿。标记后将允许手动重试。",
      { title: "核对投稿状态" },
    )
  )
    await act("resolve", { id: t.id, sent });
}
async function loadVideo(path: string, replace = true) {
  const req = ++videoRequest;
  media.value = undefined;
  if (!path) return;
  busy.value = "正在分析视频";
  try {
    const result = await rpc<Media>("video", { video: path });
    if (req !== videoRequest) return;
    if (replace) {
      const prev = form.value.video;
      if (
        !form.value.title ||
        form.value.title === fileName(prev).replace(/\.\w+$/, "")
      )
        form.value.title = fileName(path).replace(/\.\w+$/, "");
      form.value.video = path;
      if (prev && prev !== path) {
        form.value.audience = "";
        form.value.visibility = "";
        form.value.wxShort = "";
        form.value.declaration = "";
        form.value.ratioCover = "";
        form.value.wideCover = "";
      }
      form.value.second = 0;
    }
    media.value = result;
  } catch (e) {
    if (req === videoRequest) {
      show(e);
      form.value.video = "";
    }
  } finally {
    if (req === videoRequest) busy.value = "";
  }
}
async function choose(image = false, wide = false, ratio = false) {
  if (busy.value) return;
  try {
    const path = await open({
      multiple: false,
      filters: [
        {
          name: image ? "封面图片" : "视频文件",
          extensions: image
            ? ["jpg", "jpeg", "png", "webp"]
            : ["mp4", "mov", "m4v", "webm", "mkv", "avi"],
        },
      ],
    });
    if (path) {
      if (ratio) form.value.ratioCover = path;
      else if (wide) form.value.wideCover = path;
      else if (image) form.value.cover = path;
      else await loadVideo(path);
    }
  } catch (e) {
    show(e);
  }
}
let externalDraft = false;
watch(
  form,
  () =>
    !externalDraft &&
    localStorage.setItem("editor", JSON.stringify(form.value)),
  {
    deep: true,
  },
);
watch(
  () => [
    form.value.video,
    form.value.cover,
    form.value.wideCover,
    form.value.ratioCover,
    form.value.second,
    form.value.mode,
    form.value.platforms.join(),
    media.value?.digest,
  ],
  () => {
    const id = ++generation;
    clearTimeout(coverTimer);
    images.value = {};
    error.value = "";
    rendering.value = false;
    if ((!media.value && !form.value.cover) || !form.value.platforms.length)
      return;
    rendering.value = true;
    coverTimer = window.setTimeout(async () => {
      try {
        const data = await rpc<Cover>("preview", { form: payload() });
        if (id === generation) images.value = data;
      } catch (e) {
        if (id === generation) error.value = String(e);
      } finally {
        if (id === generation) rendering.value = false;
      }
    }, 280);
  },
  { immediate: true },
);
function clearEditor() {
  form.value = empty();
  media.value = undefined;
  time.value = "";
  advanced.value = false;
  dialog.value = "";
}
function save(template = false) {
  const data = structuredClone(JSON.parse(JSON.stringify(form.value))) as Form;
  if (template) {
    data.video = "";
    data.cover = "";
    data.wideCover = "";
    data.ratioCover = "";
    data.declaration = "";
    data.second = 0;
    data.title = "";
    data.wxShort = "";
    data.audience = "";
    data.visibility = "";
  }
  const name = template
    ? templateName.value.trim()
    : data.title || fileName(data.video) || "未命名草稿";
  if (!name) return show("请填写模板名称");
  const items = template ? templates : saved;
  items.value.unshift({ name, data, id: crypto.randomUUID() });
  localStorage.setItem(
    template ? "templates" : "drafts",
    JSON.stringify(items.value),
  );
  show(template ? "已保存文案、话题、平台及投稿设置" : "已保存到本地草稿箱");
  dialog.value = "";
  templateName.value = "";
}
async function remove(id: string) {
  if (!(await confirm("确认移除此条记录？不会删除素材文件。"))) return;
  entries.value.splice(
    entries.value.findIndex((x) => x.id === id),
    1,
  );
  localStorage.setItem(
    page.value === 2 ? "drafts" : "templates",
    JSON.stringify(entries.value),
  );
}
async function restore(e: Entry) {
  const draft = page.value === 2;
  if (
    (form.value.title || form.value.desc) &&
    !(await confirm(
      draft
        ? "载入草稿将替换当前编辑内容，是否继续？"
        : "应用模板将替换简介、话题和发布设置，是否继续？",
    ))
  )
    return;
  const f = form.value;
  form.value = {
    ...empty(),
    ...JSON.parse(JSON.stringify(e.data)),
    ...(draft
      ? {}
      : {
          video: f.video,
          cover: f.cover,
          wideCover: f.wideCover,
          ratioCover: f.ratioCover,
          title: f.title,
          second: f.second,
        }),
  };
  page.value = 0;
  time.value = "";
  if (draft) await loadVideo(form.value.video, false);
}
async function submit(rehearsal: boolean) {
  const f = form.value;
  if (busy.value || rendering.value) return;
  if (!media.value) return show("请先选择视频");
  if (!f.platforms.length) return show("请选择发布平台");
  if (!f.title.trim() || !f.desc.trim()) return show("请填写视频标题和简介");
  if (titleLen.value > limit.value) return show("请精简标题，避免平台截断");
  if (f.platforms.includes("yt") && (!f.audience || !f.visibility)) {
    advanced.value = true;
    document.querySelector(".extra")?.scrollIntoView({ block: "nearest" });
    return show("请确认 YouTube 受众和可见性");
  }
  if (f.platforms.includes("bili") && (!f.copyright || !tags.value.length)) {
    advanced.value = true;
    document.querySelector(".extra")?.scrollIntoView({ block: "nearest" });
    return show("请填写至少一个话题，并选择 B 站稿件类型");
  }
  if (
    f.platforms.includes("bili") &&
    f.copyright === "自制" &&
    !f.declaration
  ) {
    advanced.value = true;
    return show("请选择 B 站创作声明");
  }
  if (previewKeys.value.length !== f.platforms.length)
    return show("请检查封面预览");
  if (f.platforms.some((k) => !["已连接", "待检测"].includes(accounts(k)))) {
    page.value = 4;
    return show("请先登录所选平台，完成后返回新建发布");
  }
  if (
    rehearsal &&
    !(await confirm(
      "将向" +
        channelName.value +
        "真实上传视频、封面并填写文案，可能留下平台草稿。不会点击发布。",
      { title: "仅检查投稿页" },
    ))
  )
    return;
  const due =
    time.value && !rehearsal ? new Date(time.value).getTime() / 1000 : 0;
  busy.value = "校验素材并创建任务";
  try {
    await rpc("enqueue", {
      form: payload(),
      due,
      rehearsal,
      digest: media.value.digest,
      covers: Object.fromEntries(
        Object.keys(images.value).map((k) => [k, images.value[k].hash]),
      ),
    });
    await refresh();
    historyPlatform.value = "";
    page.value = 1;
    show(rehearsal ? "已开始检查，不会提交" : "任务已加入后台队列");
  } catch (e) {
    show(e);
  } finally {
    busy.value = "";
  }
}
let off: (() => void) | undefined;
function onKey(event: KeyboardEvent) {
  if (event.key === "Escape" && dialog.value && !busy.value) dialog.value = "";
}
onMounted(async () => {
  window.addEventListener("keydown", onKey);
  await refresh();
  interval = window.setInterval(refresh, 2000);
  if (!isTauri()) return;
  off = await getCurrentWebview().onDragDropEvent(async ({ payload: p }) => {
    drag.value = p.type === "enter" || p.type === "over";
    if (p.type !== "drop" || busy.value || dialog.value) return;
    const v = p.paths.filter((s) => /\.(mp4|mov|m4v|webm|mkv|avi)$/i.test(s)),
      c = p.paths.filter((s) => /\.(jpg|jpeg|png|webp)$/i.test(s));
    if (v.length > 1 || c.length > 1 || (!v.length && !c.length))
      return show("一次可拖入一个视频和一张封面");
    page.value = 0;
    if (v.length) await loadVideo(v[0]);
    if (c.length) form.value.cover = c[0];
  });
  try {
    const draft = await invoke<Partial<Form> | null>("startup_draft");
    if (draft) {
      const next = empty();
      for (const [key, value] of Object.entries(draft)) {
        if (!Object.hasOwn(next, key)) continue;
        if (
          key === "platforms"
            ? !Array.isArray(value) ||
              !value.length ||
              value.some((k) => !keys.includes(k))
            : typeof value !== typeof next[key as keyof Form]
        )
          throw new Error("草稿字段不正确");
        Object.assign(next, { [key]: value });
      }
      externalDraft = true;
      form.value = next;
      advanced.value = true;
      show("已打开外部草稿，修改后请手动保存草稿");
    }
  } catch (e) {
    show(e);
    return;
  }
  if (form.value.video) await loadVideo(form.value.video, false);
});
onUnmounted(() => {
  window.removeEventListener("keydown", onKey);
  off?.();
  clearInterval(interval);
});
</script>

<template>
  <aside>
    <div class="brand">
      <img src="../src-tauri/icons/icon.png" width="35" />
      <div>映发<small>VideoPublisher</small></div>
    </div>
    <div class="nav-label">工作台</div>
    <button
      v-for="(item, i) in pages"
      :key="item"
      class="nav"
      :class="{ selected: page === i }"
      @click="page = i"
    >
      <component :is="icons[i]" />{{ item
      }}<b v-if="(i === 1 && running) || (i === 2 && saved.length)">{{
        i === 1 ? running : saved.length
      }}</b>
    </button>
    <div class="grow"></div>
    <button class="nav" @click="dialog = 'help'"><Info />使用说明</button>
    <div class="connection">
      <i :class="{ green: online }"></i
      >{{ online ? "后台服务运行中" : "后台未连接" }}
    </div>
  </aside>
  <main>
    <header>
      <h1>{{ pages[page] }}</h1>
      <span class="grow"></span>
      <template v-if="page === 0">
        <button class="link" @click="dialog = 'clear'">
          <RefreshCw />清空
        </button>
        <button class="border" @click="page = 3"><Layers />使用模板</button>
      </template>
      <button v-else class="border" @click="page = 0">
        <ArrowLeft />返回编辑
      </button>
    </header>
    <div class="scroll">
      <div class="content" v-if="page === 0">
        <section class="card editor">
          <h2>
            视频内容
            <button class="link" @click="dialog = 'save'">
              <BookmarkPlus />存为模板
            </button>
          </h2>
          <button
            class="drop"
            :class="{ drag, filled: media }"
            @click="choose()"
            :disabled="!!busy"
          >
            <template v-if="media"
              ><img :src="media.url" /><span
                >{{ fileName(form.video)
                }}<small
                  >{{ media.dimensions }} ·
                  {{ (media.size / 1048576).toFixed(1) }} MB ·
                  {{ media.seconds.toFixed(1) }} 秒</small
                ></span
              ><strong>更换视频</strong></template
            >
            <template v-else>
              <div class="art">
                <div></div>
                <div></div>
                <span><Clapperboard /></span>
              </div>
              <span
                >{{ busy || "拖放视频到这里，"
                }}<strong v-if="!busy">点击选择</strong></span
              >
              <small>支持 MP4、MOV、M4V、WebM、MKV、AVI</small>
            </template>
          </button>
          <label
            >视频标题<span :class="{ bad: titleLen > limit }"
              >{{ titleLen }} / {{ limit }}</span
            ><input v-model="form.title" placeholder="给视频起个标题"
          /></label>
          <label
            >视频简介<span>{{ form.desc.length }} 字</span
            ><textarea
              v-model="form.desc"
              placeholder="写下视频介绍，所选平台将共用这段内容…"
            ></textarea>
          </label>
          <label
            >话题标签<span :class="{ bad: tags.length > 10 }"
              >{{ tags.length }} / 10</span
            ><input
              v-model="form.tagText"
              placeholder="输入话题，用空格或逗号分隔"
          /></label>
          <div class="tags">
            <span v-for="tag in tags" :key="tag"># {{ tag }}</span>
          </div>
        </section>
        <div class="right">
          <section class="card targets">
            <h2>
              发布平台
              <button class="link" @click="page = 4">
                管理账号<ChevronRight />
              </button>
            </h2>
            <div class="channel-grid">
              <div
                v-for="k in keys"
                class="target"
                :key="k"
                :class="{ chosen: form.platforms.includes(k) }"
              >
                <PlatformIcon :k="k" />
                <div class="channel-text">
                  <b>{{ names[k] }}</b><button
                    class="status"
                    :title="accounts(k)"
                    :class="{ ok: accounts(k) === '已连接' }"
                    @click="page = 4"
                  >
                    {{ accounts(k).length > 6 ? "请检查" : accounts(k) }}
                  </button>
                </div>
                <label class="switch"
                  ><input
                    type="checkbox"
                    v-model="form.platforms"
                    :value="k"
                    :aria-label="names[k]" /><span></span
                ></label>
              </div>
            </div>
          </section>
          <section class="card cover">
            <h2>
              统一封面
              <button
                class="link"
                @click="dialog = 'preview'"
                :disabled="!previewKeys.length"
              >
                <Eye />查看预览
              </button>
            </h2>
            <button class="coverbox" @click="choose(true)">
              <template v-if="previewKeys.length"
                ><img :src="images[previewKeys[0]].url" /><span
                  >{{
                    previewKeys[0] === "xhs" && form.ratioCover
                      ? "4:3 横图 · " + fileName(form.ratioCover)
                      : ["bili", "bjh", "yt"].includes(previewKeys[0]) &&
                          form.wideCover
                        ? "横版图 · " + fileName(form.wideCover)
                        : form.cover
                          ? fileName(form.cover)
                          : "视频截帧"
                  }}<small>点击更换图片 · 独立横图在投稿设置更换</small></span
                ></template
              >
              <template v-else
                ><ImagePlus /><span
                  >{{ rendering ? "生成预览中…" : "选择封面图片"
                  }}<small>JPG、PNG、WebP</small></span
                ></template
              >
            </button>
            <p v-if="error" class="bad">{{ error }}</p>
            <div class="inline" v-if="media">
              <button class="link" @click="form.cover = ''">
                <ScanLine />使用截帧
              </button>
              <input
                v-if="!form.cover"
                aria-label="截帧时间"
                type="range"
                min="0"
                :max="Math.max(media.seconds - 0.1, 0)"
                step="0.1"
                v-model.number="form.second"
              /><small v-if="!form.cover">{{ form.second }} 秒</small>
            </div>
            <div class="options">
              <button
                v-for="(n, k) in {
                  blur: '模糊填充',
                  crop: '居中裁剪',
                  original: '保持原图',
                }"
                :class="{ on: form.mode === k }"
                @click="form.mode = k"
              >
                {{ n }}
              </button>
            </div>
          </section>
          <section class="card extra">
            <label class="inline" style="margin: 0 0 14px"
              ><input
                type="checkbox"
                v-model="form.showBrowser"
              />显示投稿窗口</label
            >
            <button class="wide" @click="advanced = !advanced">
              <SlidersHorizontal />投稿设置 <span class="grow"></span
              ><small>{{ time ? "定时发布" : "立即发布" }}</small
              ><ChevronDown :class="{ up: advanced }" />
            </button>
            <template v-if="advanced">
              <label
                >本机定时 · 留空立即发布<input
                  type="datetime-local"
                  v-model="time"
              /></label>
              <small v-if="time">到点开始上传，请保持开机及程序运行。</small>
              <template
                v-if="
                  form.platforms.some((k) => ['dy', 'bili', 'xhs'].includes(k))
                "
              >
                <label>4:3 横图 · 抖音横封面 / 小红书横屏 / B 站首页</label>
                <div class="inline">
                  <button class="link" @click="choose(true, false, true)">
                    <ImagePlus />{{
                      form.ratioCover ? "更换 4:3 图" : "选择 4:3 图"
                    }}
                  </button>
                  <button
                    class="link"
                    v-if="form.ratioCover"
                    @click="form.ratioCover = ''"
                  >
                    移除
                  </button>
                </div>
                <small style="overflow-wrap: anywhere">{{
                  fileName(form.ratioCover) || "可选，适用于横屏视频"
                }}</small>
              </template>
              <template
                v-if="
                  form.platforms.some((k) => ['bili', 'bjh', 'yt'].includes(k))
                "
              >
                <label>横版封面 · B 站 / 百家号 / YouTube</label>
                <div class="inline">
                  <button class="link" @click="choose(true, true)">
                    <ImagePlus />{{
                      form.wideCover ? "更换横版图" : "单独选择横版图"
                    }}
                  </button>
                  <button
                    class="link"
                    v-if="form.wideCover"
                    @click="form.wideCover = ''"
                  >
                    恢复统一封面
                  </button>
                </div>
                <small style="overflow-wrap: anywhere">{{
                  fileName(form.wideCover) || "留空时使用统一封面"
                }}</small>
              </template>
              <label v-if="form.platforms.includes('wx')"
                >视频号短标题
                <input
                  v-model="form.wxShort"
                  placeholder="可选，6 至 16 字，留空使用适合的标题"
                />
                <small>完整标题始终保留在正文第一行。</small>
              </label>
              <template v-if="form.platforms.includes('yt')">
                <label
                  >YouTube 受众<select v-model="form.audience">
                    <option value="">请确认是否面向儿童</option>
                    <option value="general">不是专为儿童制作</option>
                    <option value="kids">专为儿童制作</option>
                  </select></label
                >
                <label
                  >YouTube 可见性<select v-model="form.visibility">
                    <option value="">请选择可见范围</option>
                    <option value="PRIVATE">私享</option>
                    <option value="UNLISTED">不公开列出（有链接可看）</option>
                    <option value="PUBLIC">公开</option>
                  </select></label
                >
              </template>
              <template v-if="form.platforms.includes('bili')">
                <label
                  >B 站稿件类型<select v-model="form.copyright">
                    <option value="">请选择</option>
                    <option>自制</option>
                    <option>转载</option>
                  </select></label
                >
                <label v-if="form.copyright === '自制'"
                  >B 站创作声明<select v-model="form.declaration">
                    <option value="">请按实际情况选择</option>
                    <option
                      v-for="d in [
                        '内容无需标注',
                        '含AI生成内容',
                        '含虚构演绎内容',
                        '内容含营销信息',
                        '个人观点，仅供参考',
                      ]"
                      :key="d"
                    >
                      {{ d }}
                    </option>
                  </select></label
                >
                <label v-if="form.copyright === '转载'"
                  >转载来源<input v-model="form.origin"
                /></label>
                <label
                  >B 站分区<input
                    v-model="form.category"
                    placeholder="留空使用推荐，或输入主区/子区"
                /></label>
                <label class="inline">
                  <input type="checkbox" v-model="form.biliStrictTags" />
                  B 站严格匹配全部标签
                </label>
                <small>
                  {{
                    form.biliStrictTags
                      ? "有标签未被接受时停止投稿。"
                      : "自动补填一次。仍未生效的标签会记入发布记录，至少保留一个已接受的标签才会投稿。"
                  }}
                </small>
              </template>
            </template>
          </section>
        </div>
      </div>
      <CommentAssistant
        v-else-if="page === 5"
        :accounts="state.accounts"
        @notify="show"
        @accounts="page = 4"
      />
      <div class="list" v-else>
        <p class="hint">
          {{
            [
              "",
              "按平台查看投稿进度。已提交表示平台已收到稿件，审核结果以创作者中心为准。",
              "草稿只保存在本机。载入时请确保原视频和封面仍在原位置。",
              "模板保存简介、话题、平台、封面比例策略与稿件设置。",
              "登录信息和上次连接状态保存在本机，重启无需重复检测。若平台要求验证，请重新登录。",
            ][page]
          }}
        </p>
        <template v-if="page === 4">
          <div class="row card" v-for="k in keys">
            <div class="grow">
              <b>{{ names[k] }}</b><small>{{ accounts(k) }}</small>
            </div>
            <button
              class="link"
              :disabled="state.active.includes(k)"
              @click="account(k, 'check')"
            >
              检测
            </button>
            <button
              class="border"
              :disabled="state.active.includes(k)"
              @click="account(k, 'login')"
            >
              {{
                accounts(k) === "已连接"
                  ? "打开登录页"
                  : ["yt", "tk", "bjh"].includes(k)
                    ? "登录账号"
                    : "扫码登录"
              }}
            </button>
            <button
              class="link"
              title="移除本地登录"
              :disabled="state.active.includes(k)"
              @click="account(k, 'remove')"
            >
              <Trash2 />
            </button>
          </div>
        </template>
        <template v-else-if="page === 1">
          <div
            class="history-filter"
            role="group"
            aria-label="按平台筛选"
            v-if="historyGroups.length"
          >
            <button
              :aria-pressed="!historyPlatform"
              @click="historyPlatform = ''"
            >
              全部平台 <span>{{ state.tasks.length }}</span>
            </button>
            <button
              v-for="group in historyGroups"
              :key="group.key"
              :aria-pressed="historyPlatform === group.key"
              @click="historyPlatform = group.key"
            >
              {{ names[group.key] }} <span>{{ group.tasks.length }}</span>
            </button>
          </div>
          <section
            class="history-group card"
            v-for="group in shownGroups"
            :key="group.key"
          >
            <h2>
              <PlatformIcon :k="group.key" />{{ names[group.key]
              }}<small>{{ group.tasks.length }} 条记录</small>
            </h2>
            <div v-for="t in group.tasks" :key="t.id" class="row">
              <div class="grow">
                <b>{{ t.rehearsal ? "[仅检查] " : "" }}{{ t.title }}</b
                ><small
                  >{{ new Date(t.due * 1000).toLocaleString() }} ·
                  {{ t.note }}</small
                >
              </div>
              <span
                class="history-status"
                :class="{
                  bad: ['unknown', 'failed'].includes(t.status),
                  ok: ['submitted', 'checked'].includes(t.status),
                }"
                >{{ t.label }}</span
              >
              <button
                v-if="t.status === 'waiting'"
                class="border"
                @click="act('cancel', { id: t.id })"
              >
                取消
              </button>
              <button
                v-if="t.status === 'failed'"
                class="border"
                @click="act('retry', { id: t.id })"
              >
                {{ t.rehearsal ? "再检查" : "重试发布" }}
              </button>
              <template v-if="t.status === 'unknown'"
                ><button class="border" @click="resolve(t, true)">已提交</button
                ><button class="border" @click="resolve(t, false)">
                  未提交
                </button></template
              >
            </div>
          </section>
        </template>
        <template v-else>
          <div class="row card" v-for="e in entries" :key="e.id">
            <div class="grow">
              <b>{{ e.name }}</b><small
                >{{ e.data.platforms.map((k) => names[k]).join(" · ") }}　{{
                  e.data.desc.slice(0, 60)
                }}</small
              >
            </div>
            <button class="border" @click="restore(e)">
              {{ page === 2 ? "载入" : "应用" }}</button><button
              class="link"
              title="删除"
              @click="remove(e.id)"
            >
              <Trash2 />
            </button>
          </div>
        </template>
        <div
          class="empty"
          v-if="page !== 4 && !(page === 1 ? state.tasks : entries).length"
        >
          <component :is="icons[page]" />
          <h2>
            {{
              ["", "暂无发布记录", "还没有保存的草稿", "还没有发布模板"][page]
            }}
          </h2>
          <button class="border" @click="page = 0">去编辑视频</button>
        </div>
      </div>
    </div>
    <footer v-if="page === 0">
      <span class="inline"
        ><ShieldCheck />已选 {{ form.platforms.length }} 个平台</span
      >
      <div class="grow"></div>
      <button class="link" @click="save()"><FilePenLine />保存草稿</button>
      <button
        class="border"
        title="真实上传素材并检查表单，不提交发布"
        :disabled="!!busy || rendering"
        @click="submit(true)"
      >
        仅检查
      </button>
      <button
        class="primary"
        :disabled="!!busy || rendering"
        @click="submit(false)"
      >
        <Send />{{ busy ? "处理中…" : time ? "定时发布" : "一键发布" }}
      </button>
    </footer>
  </main>
  <div v-if="dialog" class="veil" @click.self="dialog = ''">
    <section class="card popup">
      <button class="close" @click="dialog = ''" aria-label="关闭">
        <X />
      </button>
      <template v-if="dialog === 'preview'"
        ><h2>各平台封面预览</h2>
        <div class="previews">
          <div v-if="images.ratio">
            <img :src="images.ratio.url" alt="4:3 横版封面" />4:3 横版封面
          </div>
          <div v-for="k in previewKeys" :key="k">
            <img :src="images[k].url" :alt="names[k] + '封面'" />{{ names[k] }}
          </div>
        </div>
        <p>预览为本地生成的上传图片，平台可能再次裁剪。</p></template
      >
      <template v-if="dialog === 'save'"
        ><h2>保存发布模板</h2>
        <p>保存简介、话题和投稿设置。具体视频、封面图片与标题留给下次填写。</p>
        <input
          v-model="templateName"
          placeholder="模板名称"
          @keyup.enter="save(true)"
        /><button class="primary" @click="save(true)">
          保存模板
        </button></template
      >
      <template v-if="dialog === 'clear'"
        ><h2>清空当前编辑内容？</h2>
        <p>原始素材和已保存的草稿会保留。</p>
        <button class="primary" @click="clearEditor">确认清空</button></template
      >
      <template v-if="dialog === 'help'"
        ><h2>使用说明</h2>
        <p>
          1.
          在账号管理分别登录，每个平台使用独立的浏览器配置。新平台默认关闭，可逐个勾选。
        </p>
        <p>
          2.
          拖入一个视频和一张封面，或直接使用视频截帧。统一填写标题、简介与话题，在投稿设置确认
          B 站版权类型、YouTube 受众和可见性。
        </p>
        <p>
          3.
          “仅检查”会向所选平台上传素材并填写表单，可能产生草稿，不点击发布。“一键发布”会直接提交，请先核对账号、内容和平台要求。
        </p>
        <p>
          4.
          遇到安全验证或特殊声明，请在平台处理。关闭窗口后可从系统托盘恢复。定时任务依赖电脑开机和软件运行。
        </p>
        <p>
          5.
          评论助手默认人工审核。选择视频和模型并开启后，新评论会生成草稿，只有勾选并确认后才公开发送。另选「自动发送」并确认会直接回复。云端模型会收到背景和评论，可能产生费用。
        </p>
        <p style="user-select: text">
          映发 · AGPL-3.0-only · 不提供担保。源码与许可全文可在
          https://github.com/Sakana-yuyu/VideoPublisher 获取。
        </p>
      </template>
    </section>
  </div>
  <div v-if="msg" class="toast" role="status" @click="msg = ''">{{ msg }}</div>
</template>
