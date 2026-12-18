<script setup lang="ts">
defineProps<{ k: string }>();
const marks: Record<string, string> = {
  wx: "微",
  ks: "快",
  bjh: "百",
  tk: "♪",
  yt: "▶",
};
</script>
<template>
  <div aria-hidden="true" :class="['logo', k]">
    <span v-if="k === 'xhs'">小红书</span><span v-else-if="k === 'dy'">♪</span
    ><svg
      v-else-if="k === 'bili'"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
    >
      <path d="M7 3l3 3m7-3-3 3" />
      <rect x="2" y="6" width="20" height="15" rx="4" />
      <path d="M8 12v3m8-3v3" />
    </svg>
    <span v-else>{{ marks[k] }}</span>
  </div>
</template>
