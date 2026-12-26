<script setup lang="ts">
import { computed, ref, watch } from "vue";
import ReviewEditor from "./ReviewEditor.vue";
import { editable } from "./review";
import { invoke } from "@tauri-apps/api/core";
import { ChevronLeft, ChevronRight, MessagesSquare } from "lucide-vue-next";
const props = defineProps<{
  item: {
    video: string;
    platform: string;
    total: number;
    sent: number;
    checked: number;
    uncertain: number;
  };
  synced?: number;
  changes?: number;
  labels: Record<string, string>;
}>();
const emit = defineEmits<{ open: []; refresh: []; notify: [text: unknown] }>();
type Entry = {
  cid: string;
  created: number;
  status: string;
  author: string;
  body: string;
  reply: string;
};
const rows = ref<Entry[]>([]),
  loading = ref(false),
  failed = ref(false),
  restoring = ref(""),
  page = ref(0);
async function restore(row: Entry) {
  restoring.value = row.cid;
  try {
    await invoke("rpc", {
      payload: {
        op: "comment_review_restore",
        items: [
          { platform: props.item.platform, video: props.item.video, cid: row.cid },
        ],
      },
    });
    emit("notify", "已恢复到待审核，可继续修改或发送");
    emit("refresh");
  } catch (e) {
    emit("notify", e);
  } finally {
    restoring.value = "";
  }
}
const pages = computed(() => Math.ceil(props.item.total / 3));
const time = (s: number) =>
  new Date(s * 1000).toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
let version = 0;
async function load(index: number) {
  const id = ++version;
  const { platform, video, total } = props.item;
  failed.value = false;
  if (!total) {
    rows.value = [];
    page.value = 0;
    loading.value = false;
    return;
  }
  const wanted = Math.max(0, Math.min(index, pages.value - 1));
  loading.value = true;
  try {
    const result = await invoke<{ rows: Entry[] }>("rpc", {
      payload: { op: "comment_video_page", platform, video, page: wanted },
    });
    if (id === version) {
      rows.value = result.rows;
      page.value = wanted;
    }
  } catch {
    if (id === version) failed.value = true;
  } finally {
    if (id === version) loading.value = false;
  }
}
watch(
  () =>
    [
      props.item.total,
      props.item.sent,
      props.item.checked,
      props.item.uncertain,
      props.synced,
      props.changes,
    ] as const,
  (v, old) => {
    if (!old || v.some((n, i) => old[i] !== n)) void load(page.value);
  },
  { immediate: true },
);
</script>
<template>
  <section class="under-video" :aria-label="'作品评论 ' + item.video">
    <div class="heading">
      <button class="link library" @click="emit('open')" title="查看完整评论库">
        <MessagesSquare />评论库 {{ item.total }}
      </button>
      <span v-if="!item.total">暂无入库评论</span>
      <span v-else-if="failed"
        >读取失败，<button class="link" @click="load(page)">重试</button></span
      >
      <span v-else-if="loading">读取中…</span>
      <div v-if="pages > 1" class="pager">
        <button
          aria-label="上一页评论"
          :disabled="loading || page === 0"
          @click="load(page - 1)"
        >
          <ChevronLeft />
        </button>
        <span>{{ page + 1 }} / {{ pages }}</span>
        <button
          aria-label="下一页评论"
          :disabled="loading || page + 1 >= pages"
          @click="load(page + 1)"
        >
          <ChevronRight />
        </button>
      </div>
    </div>
    <div v-for="row in rows" :key="row.cid" class="comment">
      <div class="who">
        <strong>{{ row.author || "昵称未记录" }}</strong><time>{{
          time(row.created)
        }}</time
        ><span :class="{ sent: row.status === 'sent' }">{{
          labels[row.status] || row.status
        }}</span>
      </div>
      <div class="text">{{ row.body }}</div>
      <ReviewEditor
        v-if="editable(row.status)"
        :row="{ ...row, platform: item.platform, video: item.video }"
      />
      <template v-else>
        <div v-if="row.reply" class="reply">
          {{ labels[row.status] || "拟回复" }} · {{ row.reply }}
        </div>
        <button
          v-if="row.status === 'dismissed'"
          class="link restore"
          :disabled="!!restoring"
          @click="restore(row)"
        >
          {{ restoring === row.cid ? "正在恢复…" : "恢复审核" }}
        </button>
      </template>
    </div>
  </section>
</template>
<style scoped>
.under-video {
  margin-top: 12px;
  background: #f7f8fc;
  padding: 8px 15px;
  border-radius: 10px;
  color: var(--quiet);
  font-size: 12px;
}
.heading,
.pager,
.who {
  display: flex;
  align-items: center;
  gap: 12px;
}
.heading {
  min-height: 26px;
}
.library {
  font-size: 13px;
  font-weight: 600;
  color: var(--purple);
  padding: 0;
}
svg {
  width: 16px;
  height: 16px;
}
.pager {
  margin-left: auto;
  gap: 6px;
  font-variant-numeric: tabular-nums;
}
.pager button {
  width: 26px;
  height: 26px;
  padding: 0;
  justify-content: center;
  background: white;
  border: 1px solid var(--line);
  border-radius: 7px;
}
.pager button:disabled {
  opacity: 0.45;
}
.comment {
  padding: 10px 0 7px;
  border-top: 1px solid var(--line);
  margin-top: 5px;
  overflow-wrap: anywhere;
  user-select: text;
}
.who {
  flex-wrap: wrap;
  gap: 5px 12px;
}
.who strong {
  color: #3e4763;
  font-size: 13px;
}
.who span {
  margin-left: auto;
}
.sent {
  color: #058566;
}
.text,
.reply {
  white-space: pre-wrap;
  line-height: 1.6;
  color: #242d43;
  font-size: 14px;
  margin-top: 4px;
}
.reply {
  color: #5141b8;
  font-size: 13px;
}
.restore {
  margin-top: 5px;
  padding: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--purple);
}
</style>
