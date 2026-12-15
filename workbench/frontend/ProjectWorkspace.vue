<template>
  <section class="project-integration" aria-label="项目知识与持续学习">
    <header class="project-integration-nav">
      <div><span class="project-integration-mark">知</span><strong>{{ company ? '企业知识' : '项目知识' }}</strong></div>
      <nav aria-label="项目知识页面"><RouterLink v-for="item in tabs" :key="item.id" :to="'/platform/project/' + item.id" :aria-current="selected === item.id ? 'page' : undefined">{{ item.label }}</RouterLink></nav>
      <button class="mirror-button" :disabled="syncing" @click="syncLibrary">{{ syncing ? '同步中…' : '同步到资料库与 Wiki' }}</button>
    </header>
    <div class="project-workspace"><ProjectApp embedded :initial-tab="selected" @navigate="navigate"/></div>
  </section>
</template>

<script setup lang="ts">
import {computed, onBeforeUnmount, ref} from 'vue'
import {useRoute, useRouter} from 'vue-router'
import ProjectApp from '../../project-studio/src/App.vue'
import {ApiError, api, useNativeTransport} from '../../project-studio/src/api'
import {get, getDown, post} from '@/utils/request'
import '../../project-studio/project-scoped.css'
import {MessagePlugin} from 'tdesign-vue-next'
const route = useRoute(), router = useRouter()
const company = import.meta.env.VITE_YIGE_KNOWLEDGE_COMPANY === '1'
const tabs = [{id: 'topics', label: '知识专题'}, {id: 'network', label: '3D 知识网络'}, {id: 'learning', label: '持续学习'}, {id: 'library', label: '来源与版本'}, {id: 'review', label: '知识复核'}, {id: 'chat', label: company ? '原文查证' : '项目查证'}] as const
type Tab = typeof tabs[number]['id']
const selected = computed<Tab>(() => tabs.find(item => item.id === route.params.section)?.id || 'network')
function navigate(tab: Tab) {if (tab !== selected.value) void router.push('/platform/project/' + tab)}
const syncing = ref(false)
async function syncLibrary() {syncing.value = true; try {const result = await api<{topics:number;original_sources:number;documents?:number;pages?:number}>('native-sync', {}); MessagePlugin.success(company ? `已同步 ${result.documents ?? 0} 份资料，保留 ${result.pages ?? 0} 张知识卡片` : `已同步 ${result.topics} 篇专题及 ${result.original_sources} 份原文，不调用模型`)} catch(e) {MessagePlugin.error(e instanceof Error ? e.message : '同步未完成')} finally {syncing.value = false}}
// Use the platform's JWT and refresh flow. No second login, iframe or provider key.
useNativeTransport(async (path, payload) => {
  try {
    return payload === undefined ? await get('/studio/api/' + path) : await post('/studio/api/' + path, payload, {headers: {'X-Studio-Client': '1'}, ...(path === 'native-sync' ? {timeout: 300000} : {})})
  } catch (error: any) {throw new ApiError(error.detail || error.message || '项目知识请求未完成', error.status || error.$httpStatus || 500)}
}, path => getDown(path))
onBeforeUnmount(() => useNativeTransport(null))
</script>

<style scoped>
.project-integration{height:100%;min-height:0;display:flex;flex-direction:column;min-width:0;overflow:hidden}
.project-integration-nav{min-height:64px;display:flex;align-items:center;gap:24px;padding:12px 26px;background:var(--td-bg-color-container);border-bottom:1px solid var(--td-component-border);color:var(--td-text-color-primary);flex-shrink:0;flex-wrap:wrap}
.project-integration-nav>div{display:flex;align-items:center;gap:10px;white-space:nowrap;font-size:15px}
.project-integration-mark{width:28px;height:28px;display:grid;place-items:center;border-radius:8px;background:var(--td-brand-color-light);color:var(--td-brand-color);font-size:15px;font-weight:600}
.project-integration-nav nav{display:flex;align-items:center;gap:5px;flex-wrap:wrap}
.project-integration-nav a{font-size:13px;line-height:20px;padding:8px 12px;border-radius:7px;color:var(--td-text-color-secondary);text-decoration:none}
.project-integration-nav a:hover,.project-integration-nav a[aria-current=page]{background:var(--td-brand-color-light);color:var(--td-brand-color)}
.mirror-button{margin-left:auto;border:1px solid var(--td-component-border);background:var(--td-bg-color-container);color:var(--td-text-color-secondary);padding:7px 11px;border-radius:6px;cursor:pointer;font-size:12px;white-space:nowrap}.mirror-button:disabled{opacity:.5;cursor:wait}
.project-workspace{flex:1;min-height:0;min-width:0;overflow:auto;position:relative;isolation:isolate}
@media(max-width:1000px){.project-integration-nav{gap:10px;padding:12px 16px}.project-integration-nav nav{gap:0}.project-integration-nav a{padding:7px 9px;font-size:12px}}
</style>
