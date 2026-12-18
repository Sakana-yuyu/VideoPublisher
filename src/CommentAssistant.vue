<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { confirm } from "@tauri-apps/plugin-dialog";
import {
  MessageCircleReply,
  ListFilter,
  Plus,
  X,
  Trash2,
  Play,
  Pause,
  Pencil,
  Radio,
  ShieldCheck,
  ArrowRight,
  MessagesSquare,
} from "lucide-vue-next";
const props = defineProps<{ accounts: Record<string, string> }>();
const emit = defineEmits<{ notify: [text: unknown]; accounts: [] }>();
const sites = { dy: "抖音", xhs: "小红书", bili: "Bilibili" };
type Key = keyof typeof sites;
const examples = {
  dy: "https://www.douyin.com/video/…",
  xhs: "https://www.xiaohongshu.com/explore/…",
  bili: "https://www.bilibili.com/video/BV…",
};
type Rule = { keywords: string; reply: string };
type Item = {
  id: number;
  platform: Key;
  video: string;
  rules: Rule[];
  enabled: number;
  testing: boolean;
  note: string;
  checked: number;
  sent: number;
  uncertain: number;
  receipts: {
    cid: string;
    stamp: number;
    status: "unknown" | "sending" | "sent";
  }[];
};
const items = ref<Item[]>([]),
  platform = ref<Key>("dy"),
  url = ref(""),
  example = ref(""),
  editing = ref(0),
  busy = ref(false),
  offline = ref(false);
const empty = () => ({ keywords: "", reply: "" });
const rules = ref<Rule[]>([empty()]);
const active = computed(() => items.value.filter((i) => i.enabled).length);
const norm = (s: string) => s.normalize("NFKC").trim().toLowerCase();
const result = computed(() =>
  rules.value.find((r) =>
    r.keywords
      .split(/[,，、\n]/)
      .some((k) => norm(k) && norm(example.value).includes(norm(k))),
  ),
);
const connected = computed(() =>
  ["已连接", "待检测"].includes(props.accounts[platform.value]),
);
const clock = (t: number) =>
  new Date(t * 1000).toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
let timer = 0,
  version = 0;
async function refresh() {
  if (!isTauri()) return;
  const v = ++version;
  try {
    const data = await invoke<Item[]>("rpc", {
      payload: { op: "comment_status" },
    });
    if (v === version) {
      items.value = data;
      offline.value = false;
    }
  } catch {
    if (v === version) offline.value = true;
  }
}
onMounted(() => {
  void refresh();
  timer = window.setInterval(refresh, 3000);
});
onUnmounted(() => clearInterval(timer));
function edit(item?: Item) {
  editing.value = item?.id || 0;
  platform.value = item?.platform || platform.value;
  url.value = item?.video || "";
  rules.value = item?.rules.map((r) => ({ ...r })) || [empty()];
  example.value = "";
  document.querySelector(".scroll")?.scrollTo(0, 0);
}
async function act(action: string, item?: Item) {
  if (busy.value) return;
  if (!isTauri()) {
    emit("notify", "请在 Windows 客户端保存规则");
    return;
  }
  busy.value = true;
  try {
    if (
      action === "enable" &&
      item &&
      !(await confirm(
        "将使用已登录的" +
          sites[item.platform] +
          "账号，在作品 " +
          item.video +
          " 下公开回复开启后新增的一级评论。请确认是自己的作品且符合平台规则。\n\n" +
          item.rules
            .map((r, i) => i + 1 + ". " + r.keywords + " → " + r.reply)
            .join("\n"),
        { title: "开启后台自动回复", okLabel: "确认开启", cancelLabel: "取消" },
      ))
    )
      return;
    if (
      action === "delete" &&
      !(await confirm("删除此视频的规则？本机仍保留去重记录。", {
        title: "删除监控任务",
        okLabel: "删除",
        cancelLabel: "取消",
      }))
    )
      return;
    const args =
      action === "save"
        ? {
            id: editing.value,
            platform: platform.value,
            url: url.value,
            rules: rules.value,
          }
        : {
            id: item?.id,
            video: item?.video,
            rules: item?.rules,
            confirmed: action === "enable",
          };
    await invoke("rpc", { payload: { op: "comment_" + action, ...args } });
    if (action === "save") {
      edit();
      emit("notify", "已保存规则，点击「开启」后生效");
    }
    if (item?.id === editing.value) edit();
    await refresh();
  } catch (e) {
    emit("notify", e);
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <div class="content assistant">
    <section class="card">
      <h2>
        <span
          ><MessageCircleReply />{{
            editing ? "编辑回复规则" : "新建回复规则"
          }}</span
        ><button v-if="editing" class="link" @click="edit()">取消编辑</button>
      </h2>
      <div class="tabs">
        <button
          v-for="(name, key) in sites"
          :key="key"
          :aria-pressed="platform === key"
          :disabled="!!editing"
          @click="
            platform = key;
            url = '';
          "
        >
          {{ name }}
        </button>
      </div>
      <label
        >指定视频
        <span
          ><button v-if="!connected" class="link" @click="emit('accounts')">
            前往登录 <ArrowRight /></button
          ><template v-else>{{ accounts[platform] }}</template></span
        >
        <input
          v-model="url"
          autocomplete="off"
          :placeholder="examples[platform]"
          maxlength="4096"
      /></label>
      <p>
        {{
          editing
            ? "仅可更新同一作品的链接。"
            : "粘贴自己的作品完整链接或 ID，短链接请先在浏览器中展开。"
        }}
      </p>
      <div v-for="(r, n) in rules" :key="n" class="group">
        <label
          ><span v-if="rules.length > 1"
            ><button
              class="link"
              @click="rules.splice(n, 1)"
              :aria-label="'移除第' + (n + 1) + '组'"
            >
              <X /></button></span
          >关键词{{ rules.length > 1 ? " · " + (n + 1) : "" }}
          <input
            v-model="r.keywords"
            placeholder="例如 教程，怎么做，求步骤"
            maxlength="820"
        /></label>
        <p>多个词用逗号分隔，包含任意一个即可。按顺序只匹配第一组。</p>
        <label
          >回复内容<span>{{ r.reply.length }} / 200</span>
          <textarea
            v-model="r.reply"
            rows="3"
            maxlength="200"
            placeholder="输入命中关键词后要公开回复的内容"
            @keydown.enter.prevent
          />
        </label>
      </div>
      <button
        class="link add"
        :disabled="rules.length >= 12"
        @click="rules.push(empty())"
      >
        <Plus />添加一组关键词和回复
      </button>
      <div class="actions">
        <span><ShieldCheck />保存后手动开启</span
        ><button class="primary" :disabled="busy" @click="act('save')">
          保存规则
        </button>
      </div>
    </section>
    <div class="side">
      <section class="card">
        <h2>
          <span><Radio />视频监控</span><strong>{{ active }} 运行中</strong>
        </h2>
        <p v-if="offline" role="alert">后台连接异常，状态可能过期</p>
        <div v-if="!items.length" class="blank">
          <MessagesSquare /><b>还没有监控视频</b>
          <p>保存规则后，在这里开启自动回复。</p>
        </div>
        <article v-for="item in items" :key="item.id">
          <div class="line">
            <b>{{ sites[item.platform] }}</b><code>{{ item.video }}</code>
          </div>
          <p
            class="summary"
            v-for="r in item.rules"
            :key="r.keywords"
            :title="r.keywords + ' → ' + r.reply"
          >
            {{ r.keywords }} → {{ r.reply }}
          </p>
          <div class="note" :class="{ on: item.enabled }">{{ item.note }}</div>
          <p>
            {{ item.checked ? clock(item.checked) + " · " : "" }}已回复
            {{ item.sent }} 条
            <em v-if="item.uncertain"> · 待核实 {{ item.uncertain }} 条</em>
          </p>
          <details v-if="item.receipts.length">
            <summary>最近回复记录</summary>
            <p v-for="rec in item.receipts" :key="rec.cid">
              {{ clock(rec.stamp) }} ·
              {{
                { sent: "已回复", unknown: "待核实", sending: "发送中" }[
                  rec.status
                ]
              }}
              · 评论 {{ rec.cid }}
            </p>
          </details>
          <div class="line">
            <button
              v-if="item.enabled"
              class="border"
              :disabled="busy"
              @click="act('pause', item)"
            >
              <Pause />暂停
            </button>
            <template v-else-if="!item.testing">
              <button
                class="border"
                :disabled="busy || item.id === editing"
                @click="act('test', item)"
                title="使用已有一级评论，匹配后断网试填并清空"
              >
                试填不发送
              </button>
              <button
                class="border"
                :disabled="busy || item.id === editing"
                @click="act('enable', item)"
              >
                <Play />开启
              </button>
              <button class="link" :disabled="busy" @click="edit(item)">
                <Pencil />编辑
              </button>
              <button
                class="link remove"
                :disabled="busy"
                @click="act('delete', item)"
                aria-label="删除规则"
              >
                <Trash2 />
              </button>
            </template>
          </div>
        </article>
        <p class="info">
          「试填不发送」用已有评论测试第一条匹配，填入前断网，检查后清空。正式开启后
          仅处理新增的一级评论。每轮结束约 90
          秒后再检查，关闭窗口后托盘继续运行。验证异常时自动暂停。
        </p>
      </section>
      <section class="card">
        <h2>
          <span><ListFilter />试一试匹配</span>
        </h2>
        <input
          v-model="example"
          placeholder="输入一条模拟评论"
          aria-label="模拟评论"
        />
        <p class="preview" aria-live="polite">
          {{
            !example.trim()
              ? "使用左侧规则在本地预览，不会发送。"
              : result
                ? result.reply.trim() || "匹配成功，请填写回复内容"
                : "未命中关键词，不会回复。"
          }}
        </p>
      </section>
    </div>
  </div>
</template>
<style scoped>
.assistant {
  grid-template-columns: minmax(0, 1.32fr) minmax(310px, 1fr);
}
.side {
  min-width: 0;
  display: grid;
  gap: 18px;
}
h2 span,
.actions,
.actions span,
.line {
  display: flex;
  align-items: center;
  gap: 9px;
}
h2 svg,
.add,
.actions svg,
.line .border {
  color: var(--purple);
}
.tabs {
  display: flex;
  padding: 4px;
  background: #f3f4f9;
  border-radius: 10px;
  margin-top: 21px;
}
.tabs button {
  flex: 1;
  padding: 8px;
  border-radius: 7px;
  color: #606779;
  font-weight: 500;
}
.tabs [aria-pressed="true"] {
  background: white;
  color: var(--purple);
  box-shadow: 0 1px 5px #26234c16;
  font-weight: 600;
}
p,
.actions span {
  color: var(--quiet);
  font-size: 12px;
  margin: 7px 0 0;
  line-height: 1.65;
  overflow-wrap: anywhere;
}
.link {
  padding: 0;
}
.group {
  border-top: 1px solid var(--line);
  margin-top: 18px;
}
.group label {
  margin-top: 16px;
}
.group textarea {
  height: 94px;
  min-height: 70px;
}
.add {
  margin: 15px 0 19px;
}
.actions {
  border-top: 1px solid var(--line);
  padding-top: 17px;
  justify-content: space-between;
}
.actions span {
  margin: 0;
}
strong {
  font-size: 12px;
  background: #efedff;
  padding: 4px 10px;
  border-radius: 20px;
  color: var(--purple);
  font-weight: 500;
}
.blank {
  text-align: center;
  padding: 32px 0 25px;
}
.blank svg {
  width: 37px;
  height: 37px;
  color: #958de6;
  display: block;
  margin: 0 auto 12px;
}
.info {
  padding: 13px;
  background: #f7f7fc;
  border-radius: 9px;
}
.side input {
  margin-top: 18px;
}
details {
  margin: 8px 0 12px;
  user-select: text;
}
summary {
  font-size: 12px;
  color: var(--purple);
  cursor: pointer;
}
.preview {
  white-space: pre-wrap;
  margin-top: 12px;
}
article {
  margin: 18px 0;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}
.line {
  gap: 14px;
  flex-wrap: wrap;
}
.line code {
  font-size: 12px;
  color: #616782;
  overflow-wrap: anywhere;
}
.line .border {
  padding: 6px 13px;
  font-size: 13px;
}
.line svg {
  width: 15px;
  height: 15px;
}
.summary {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}
.note {
  margin-top: 10px;
  font-size: 13px;
  color: #805624;
}
.on {
  color: #12745c;
}
article .line:last-child {
  margin-top: 10px;
}
.remove {
  margin-left: auto;
}
em,
[role="alert"] {
  color: #b8452a;
  font-style: normal;
}
@media (max-width: 940px) {
  .assistant {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
