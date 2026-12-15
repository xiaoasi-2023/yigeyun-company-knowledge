<template><div class="markdown-text" v-html="html" @click="link"/></template>
<script setup lang="ts">
import {computed} from 'vue'
import {marked} from 'marked'
import DOMPurify from 'dompurify'
const props = defineProps<{text: string}>()
const emit = defineEmits<{link: [href: string]}>()
const html = computed(() => DOMPurify.sanitize(marked.parse(props.text, {async: false}), {
  ALLOWED_TAGS: ['p','h1','h2','h3','h4','h5','h6','ul','ol','li','strong','em','del','pre','code','blockquote','table','thead','tbody','tr','td','th','br','hr','a'],
  ALLOWED_ATTR: ['href','title'],
}))
function link(event: MouseEvent) {
  const anchor = (event.target as HTMLElement).closest('a')
  if (anchor) {event.preventDefault(); emit('link', anchor.getAttribute('href') || '')}
}
</script>
<style scoped>
.markdown-text{font-size:13px;line-height:1.95;overflow-wrap:anywhere;min-width:0;color:inherit}.markdown-text :deep(p){margin:0 0 12px}.markdown-text :deep(p:last-child){margin-bottom:0}.markdown-text :deep(h1){font-size:25px;font-weight:500;margin:0 0 22px;line-height:1.6}.markdown-text :deep(h2){font-size:17px;font-weight:500;margin:30px 0 13px}.markdown-text :deep(h3){font-size:14px;margin:23px 0 10px}.markdown-text :deep(ul),.markdown-text :deep(ol){padding-left:23px;margin:12px 0}.markdown-text :deep(li){margin:5px 0}.markdown-text :deep(strong){color:#d6e6d4;font-weight:600}.markdown-text :deep(code){font:11px/1.8 StudioMono,monospace;background:#0d191c;color:#b6d2b5;padding:2px 5px;border-radius:3px;white-space:pre-wrap}.markdown-text :deep(pre){background:#0b1619;border:1px solid #2c4237;padding:17px;border-radius:5px;overflow:auto;margin:15px 0}.markdown-text :deep(pre code){padding:0;white-space:pre;background:none}.markdown-text :deep(blockquote){border-left:2px solid #708b64;padding:6px 16px;color:#8eab98;margin:15px 0;background:#1c302622}.markdown-text :deep(table){display:block;max-width:100%;overflow-x:auto;border-collapse:collapse;margin:17px 0;font-size:11px}.markdown-text :deep(th),.markdown-text :deep(td){border:1px solid #30493c;padding:10px 12px;min-width:110px;vertical-align:top;text-align:left}.markdown-text :deep(th){background:#213128;color:#c6d6bc;font-weight:500}.markdown-text :deep(a){color:#bbd69e;text-decoration:underline;text-underline-offset:4px;cursor:pointer}.markdown-text :deep(hr){border:0;border-top:1px solid #2e4239;margin:25px 0}
</style>
