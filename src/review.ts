import { computed, reactive, ref, type InjectionKey } from "vue";
import { invoke } from "@tauri-apps/api/core";

export const reviewLabels = {
  review: "待审核",
  manual: "待手填",
  blocked: "核对失败",
  queued: "排队发送",
  dismissed: "已跳过",
};
export const editable = (status: string) =>
  ["review", "manual", "blocked"].includes(status);

type Row = {
  platform: string;
  video: string;
  cid: string;
  author: string;
  body: string;
  reply: string;
  status: string;
};
type Video = {
  platform: string;
  video: string;
  mode: string;
  revision: number;
  enabled: number;
  title: string;
};
export type Draft = {
  key: string;
  platform: string;
  video: string;
  cid: string;
  title: string;
  author: string;
  body: string;
  revision: number;
  original: string;
  reply: string;
  selected: boolean;
};
export const reviewKey: InjectionKey<ReturnType<typeof createReview>> =
  Symbol("人工审核");
export function createReview(
  videos: () => Video[],
  refresh: () => Promise<void>,
  notify: (s: unknown) => void,
) {
  const drafts = reactive(new Map<string, Draft>());
  const selected = computed(() =>
    Array.from(drafts.values()).filter((d) => d.selected),
  );
  const busy = ref(false);
  const confirmList = ref<Draft[]>([]);
  function videoOf(row: Row | Draft) {
    return videos().find(
      (v) => v.platform === row.platform && v.video === row.video,
    );
  }
  function canSend(row: Row | Draft) {
    const v = videoOf(row);
    return !!v?.enabled && v.mode === "review";
  }
  function draft(row: Row) {
    const key = JSON.stringify([row.platform, row.video, row.cid]);
    const previous = drafts.get(key);
    const video = videoOf(row);
    if (
      !previous ||
      previous.original !== row.reply ||
      previous.revision !== (video?.revision ?? -1)
    ) {
      drafts.set(key, {
        key,
        platform: row.platform,
        video: row.video,
        cid: row.cid,
        title: video?.title || row.video,
        author: row.author,
        body: row.body,
        revision: video?.revision ?? -1,
        original: row.reply,
        reply: row.reply,
        selected: false,
      });
    }
    return drafts.get(key)!;
  }
  function selectPage(rows: Row[], on: boolean) {
    // 只勾选已填好且仍在人工审核中的草稿，待手填的评论留给逐条处理。
    for (const row of rows) {
      if (!editable(row.status)) continue;
      const item = draft(row);
      item.selected = on && !!item.reply.trim() && canSend(item);
    }
  }
  function clear() {
    for (const item of drafts.values()) item.selected = false;
    confirmList.value = [];
  }
  function check() {
    if (selected.value.length > 30)
      return notify("每批最多 30 条，请减少勾选数量");
    if (selected.value.some((d) => !canSend(d) || !d.reply.trim()))
      return notify("请补全回复，并确认视频仍在人工审核中");
    confirmList.value = selected.value.map((d) => ({
      ...d,
      reply: d.reply.trim(),
    }));
  }
  async function apply(op: "save" | "skip" | "send", items: Draft[]) {
    if (
      busy.value ||
      !items.length ||
      (op === "send" && items !== confirmList.value)
    )
      return;
    busy.value = true;
    try {
      await invoke("rpc", {
        payload: {
          op: "comment_review_" + op,
          confirmed: op === "send",
          items: items.map(
            ({ platform, video, cid, revision, original, reply }) => ({
              platform,
              video,
              cid,
              revision,
              original,
              reply,
            }),
          ),
        },
      });
      for (const d of items) {
        if (op === "save") d.original = d.reply = d.reply.trim();
        else drafts.delete(d.key);
      }
      notify(
        op === "send"
          ? items.length + " 条回复已排队，发送结果请看统一评论"
          : op === "skip"
            ? "已跳过，不会发送"
            : "草稿已保存",
      );
    } catch (e) {
      notify(e);
      if (op === "send") clear();
    } finally {
      confirmList.value = [];
      await refresh();
      busy.value = false;
    }
  }
  return {
    draft,
    canSend,
    selectPage,
    selected,
    confirmList,
    busy,
    apply,
    check,
    clear,
  };
}
