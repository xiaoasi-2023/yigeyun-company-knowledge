<template><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path v-for="(path, index) in paths[name] || paths.network" :key="index" :d="path"/></svg></template>
<script setup lang="ts">
defineProps<{name: string}>()
const paths: Record<string, string[]> = {
  chat: ['M4 4h16v12H9l-5 4V4Zm4 4h8m-8 4h5'],
  book: ['M3 4h7l2 2 2-2h7v16h-7l-2 2-2-2H3V4Zm9 2v16'],
  plus: ['M12 5v14M5 12h14'],
  edit: ['m15 4 5 5M4 20l5-1L21 7l-5-5L4 14v6Z'],
  trash: ['M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7'],
  network: ['M12 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM5 22a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM19 22a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM10 8l-4 8m8-8 4 8M8 19h8'],
  learn: ['m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3Z'],
  library: ['M4 3h6v18H4ZM14 3h6v18h-6ZM6 7h2m8 0h2M6 17h2m8 0h2'],
  review: ['M9 3H5v18h14V3h-4M9 2h6v4H9ZM8 13l3 3 5-6'],
  upload: ['M12 16V3m-5 5 5-5 5 5M4 15v6h16v-6'],
  search: ['M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 6 6'],
  arrow: ['M4 12h16m-6-6 6 6-6 6'],
  close: ['m6 6 12 12M18 6 6 18'],
  refresh: ['M3 10a9 9 0 1 1 2 8M3 3v7h7'],
  play: ['m8 4 12 8-12 8V4Z'],
  pause: ['M8 4v16M16 4v16'],
  fit: ['M3 9V3h6m6 0h6v6M3 15v6h6m6 0h6v-6'],
  clock: ['M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2'],
  source: ['M6 2h8l5 5v15H6V2Zm8 0v6h5M9 12h7m-7 4h7'],
  check: ['m5 12 4 4L20 5'],
  link: ['m9 15 6-6m-8 5-3 3a4 4 0 0 0 6 6l5-5m-1-8 3-3a4 4 0 0 0-6-6L6 6'],
}
</script>
