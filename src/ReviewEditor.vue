<script setup lang="ts">
import { computed, inject } from "vue";
import { reviewKey } from "./review";
const props = defineProps<{
  row: {
    platform: string;
    video: string;
    cid: string;
    author: string;
    body: string;
    reply: string;
    status: string;
  };
}>();
const { draft, canSend, busy, apply } = inject(reviewKey)!;
const entry = computed(() => draft(props.row));
</script>
<template>
  <div class="draft">
    <div class="actions">
      <label
        ><input
          type="checkbox"
          aria-label="勾选此回复"
          v-model="entry.selected"
          :disabled="busy || !canSend(row)"
        />回复草稿</label
      >
      <span>{{ entry.reply.length }} / 120</span>
      <button
        class="link"
        :disabled="
          busy || !entry.reply.trim() || entry.original === entry.reply
        "
        @click="apply('save', [entry])"
      >
        保存修改
      </button>
      <button class="border" :disabled="busy" @click="apply('skip', [entry])">
        跳过
      </button>
    </div>
    <textarea
      aria-label="编辑回复草稿"
      maxlength="120"
      rows="2"
      placeholder="请输入回复，勾选并确认后才会发送"
      v-model="entry.reply"
      :disabled="busy"
    />
    <small v-if="!canSend(row)">请先在视频管理中为这条视频开启人工审核。</small>
    <small v-else-if="row.status === 'blocked'"
      >未能核对目标或填写回复，未发送。请检查原评论后重新确认。</small
    >
    <small v-else-if="row.status === 'manual'"
      >模型未生成可用回复，可以手动填写或跳过。</small
    >
    <small v-else-if="entry.original !== entry.reply"
      >修改尚未保存，确认发送时将使用修改后的内容。</small
    >
  </div>
</template>
<style scoped>
.draft {
  margin: 10px 0 4px;
  padding: 10px 14px;
  background: #f0eefe;
  border-radius: 10px;
  color: #5042bc;
  font-size: 13px;
}
.actions,
label {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
label {
  font-weight: 600;
  margin: 0 auto 0 0;
  cursor: pointer;
}
.actions input {
  width: 16px;
  height: 16px;
  margin: 0;
  accent-color: var(--purple);
}
.actions button {
  font-size: 13px;
  padding: 5px 10px;
}
textarea {
  display: block;
  width: 100%;
  height: 66px;
  min-height: 60px;
  margin: 8px 0 3px;
  resize: vertical;
  line-height: 1.5;
  font-size: 14px;
}
small {
  font-size: 12px;
}
</style>
