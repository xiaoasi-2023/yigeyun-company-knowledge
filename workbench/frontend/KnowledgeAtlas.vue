<template>
  <main class="atlas-app" :class="{ 'is-list': view === 'list' }">
    <svg class="atlas-symbols" aria-hidden="true" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <symbol id="ai-brain" viewBox="0 0 24 24"><path d="M12 20V4m0 1C9 1 5 4 5 7c-4 1-4 7 0 8-1 4 4 7 7 4m0-14c3-4 7-1 7 2 4 1 4 7 0 8 1 4-4 7-7 4M5 7c3-1 4 1 4 3m-4 5c3 1 4-1 4-2m10-6c-3-1-4 1-4 3m4 5c-3 1-4-1-4-2"/></symbol>
        <symbol id="ai-grid" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></symbol>
        <symbol id="ai-book" viewBox="0 0 24 24"><path d="M12 6c-4-3-8-2-9-1v14c3-2 6-1 9 1 3-2 6-3 9-1V5c-3-2-6-1-9 1v14"/></symbol>
        <symbol id="ai-chat" viewBox="0 0 24 24"><path d="M5 4h14a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H9l-6 3V6a2 2 0 0 1 2-2Z"/><path d="M7 9h10M7 13h7"/></symbol>
        <symbol id="ai-search" viewBox="0 0 24 24"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></symbol>
        <symbol id="ai-arrow" viewBox="0 0 24 24"><path d="M5 12h14m-6-6 6 6-6 6"/></symbol>
        <symbol id="ai-link" viewBox="0 0 24 24"><path d="m10 13 4-4m-6 6-2 2a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0m2 2 2-2a4 4 0 0 1 6 6l-5 5a4 4 0 0 1-6 0" transform="translate(1 1)"/></symbol>
        <symbol id="ai-upload" viewBox="0 0 24 24"><path d="M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5"/></symbol>
        <symbol id="ai-reset" viewBox="0 0 24 24"><path d="M4 8a9 9 0 1 1-1 8M4 2v6h6"/></symbol>
        <symbol id="ai-fit" viewBox="0 0 24 24"><path d="M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5"/><circle cx="12" cy="12" r="3"/></symbol>
        <symbol id="ai-close" viewBox="0 0 24 24"><path d="m6 6 12 12M18 6 6 18"/></symbol>
        <symbol id="ai-layers" viewBox="0 0 24 24"><path d="m12 3 10 6-10 6L2 9Zm-9 11 9 5 9-5M3 18l9 5 9-5"/></symbol>
        <symbol id="ai-code" viewBox="0 0 24 24"><path d="m8 7-5 5 5 5m8-10 5 5-5 5M14 4l-4 16"/></symbol>
        <symbol id="ai-nodes" viewBox="0 0 24 24"><circle cx="5" cy="5" r="3"/><circle cx="19" cy="6" r="3"/><circle cx="12" cy="19" r="3"/><path d="m8 5 8 1M6 8l5 8m6-7-4 7"/></symbol>
      </defs>
    </svg>

    <nav class="atlas-rail" aria-label="工作台导航">
      <a href="/platform/atlas" class="atlas-logo" title="项目知识大脑"><svg><use href="#ai-brain"/></svg></a>
      <span class="rail-line"/>
      <a href="/platform/atlas" class="rail-link active" aria-label="3D 知识大脑" aria-current="page"><svg><use href="#ai-nodes"/></svg></a>
      <a href="/platform/knowledge-bases" class="rail-link" aria-label="资料工作台" title="资料工作台"><svg><use href="#ai-book"/></svg></a>
      <a href="/platform/creatChat" class="rail-link" aria-label="知识问答" title="知识问答"><svg><use href="#ai-chat"/></svg></a>
      <div class="rail-bottom"><span class="local-dot"/><span>LOCAL</span><span class="rail-avatar">J</span></div>
    </nav>

    <section class="atlas-workspace">
      <header class="atlas-header">
        <div class="atlas-title"><div class="atlas-eyebrow"><span>CABLE 4.0</span><i/> PROJECT INTELLIGENCE</div><h1>项目知识大脑<span class="version-badge">ATLAS / 01</span></h1></div>
        <div class="header-actions"><span class="snapshot-badge"><i/>本地资料快照</span><a class="workbench-link" href="/platform/knowledge-bases">资料工作台 <svg><use href="#ai-arrow"/></svg></a><a :href="uploadHref" class="upload-button"><svg><use href="#ai-upload"/></svg>添加资料</a></div>
      </header>

      <div v-if="loading" class="atlas-loading" role="status"><div class="loading-orbit"><svg><use href="#ai-brain"/></svg></div><p>正在连接项目知识网络</p><span>读取已登记的模块、来源与关系</span></div>
      <div v-else-if="error" class="atlas-error" role="alert"><h2>暂时无法读取图谱</h2><p>{{ error }}</p><button @click="load">重新读取</button><a href="/platform/knowledge-bases">打开资料工作台</a></div>
      <div v-else-if="graph" class="atlas-body">
        <aside class="atlas-explorer" aria-label="图谱探索与筛选">
          <div class="panel-eyebrow">EXPLORER <span>{{ graph.nodes.length.toLocaleString() }} NODES</span></div>
          <h2>探索知识网络</h2>
          <div class="atlas-search"><svg><use href="#ai-search"/></svg><input ref="searchInput" v-model="query" placeholder="查找模块、需求、表名…" aria-label="搜索知识节点" @keydown.escape="query = ''"/><button v-if="query" @click="query = ''" aria-label="清空搜索"><svg><use href="#ai-close"/></svg></button><kbd v-else>/</kbd></div>
          <template v-if="query.trim()">
            <div class="section-heading">匹配节点 <span>{{ results.length }}</span></div>
            <div class="search-results"><button v-for="node in results.slice(0, 40)" :key="node.id" class="result-row" :class="{ selected: selectedId === node.id }" @click="choose(node.id)"><i :style="{ background: colorFor(node) }"/><span>{{ node.label }}<small>{{ KIND_LABELS[node.kind] }} · {{ node.group }}</small></span><svg><use href="#ai-arrow"/></svg></button><p v-if="!results.length" class="empty-state">没有匹配节点，试试“锁价”或“StockPurchase”。</p><p v-if="results.length > 40" class="small-note">显示前 40 项，可继续输入缩小范围。</p></div>
          </template>
          <template v-else>
            <div class="section-heading">知识层级 <button class="text-action" @click="resetFilters">重置</button></div>
            <div class="kind-filters"><label v-for="filter in filters" :key="filter.label" class="kind-filter"><input type="checkbox" :checked="filter.kinds.every(kind => enabledKinds.includes(kind))" @change="toggleKinds(filter.kinds)"/><i :style="{ background: filter.color }"/><span>{{ filter.label }}</span><b>{{ countKinds(filter.kinds) }}</b></label></div>
            <div class="section-heading">来源状态</div><div class="source-tabs"><button v-for="item in scopeOptions" :key="item.value" :class="{ active: scope === item.value }" @click="scope = item.value">{{ item.label }}</button></div>
            <div class="section-heading">业务域 <span>{{ groups.length }}</span></div>
            <div class="domain-list"><button class="domain-row" :class="{ active: group === 'all' }" @click="group = 'all'"><svg><use href="#ai-grid"/></svg><span>全部业务域</span><span>{{ graph.nodes.filter(n => n.kind === 'module').length }}</span></button><button v-for="domain in groups" :key="domain.name" class="domain-row" :class="{ active: group === domain.name }" @click="group = domain.name"><i :style="{ background: GROUP_COLORS[domain.name] }"/><span>{{ domain.name.replace('目标功能', ' · 规划') }}</span><span>{{ domain.count }}</span></button></div>
            <div v-if="unlinkedCount" class="unlinked-note"><i/>{{ unlinkedCount }} 份入库资料待关联<span>刷新时读取，归属关系待整理</span></div>
          </template>
          <div class="explorer-bottom"><svg><use href="#ai-layers"/></svg><div>有来源的连接，才是知识<small>现状、需求与方案分别标识</small></div></div>
        </aside>

        <section class="atlas-stage" aria-label="项目图谱">
          <div class="stage-top"><div class="stage-breadcrumb"><span>项目全景</span><span>/</span><strong>{{ selected?.label || '知识网络' }}</strong></div><span class="render-badge"><i/>{{ webglFailed || view === 'list' ? 'LIST VIEW' : '3D INTERACTIVE' }}</span></div>
          <div class="stage-stats"><div><strong>{{ visibleNodes.length.toLocaleString() }}</strong><span>可见节点</span></div><i/><div><strong>{{ visibleEdgeCount.toLocaleString() }}</strong><span>可见连接</span></div><i/><div><strong>{{ graph.module_relations }}</strong><span>模块业务关系</span></div></div>
          <div v-if="view !== 'list' && !webglFailed" ref="canvasHost" class="atlas-canvas"/>
          <div v-if="view !== 'list' && !webglFailed" class="node-label-layer"><button v-for="label in labels" :key="label.id" :style="{ left: `${label.x}px`, top: `${label.y}px`, '--label-color': label.color }" class="node-label" :class="{ active: label.active }" @click="choose(label.id)"><i/>{{ label.text }}</button></div>
          <div v-if="hover && view !== 'list'" class="node-tooltip" :style="{ left: `${Math.min(hover.x + 14, stageWidth - 240)}px`, top: `${hover.y - 20}px` }"><span :style="{ color: colorFor(hover.node) }">{{ KIND_LABELS[hover.node.kind] }}</span><strong>{{ hover.node.label }}</strong><small>点击查看关系与出处</small></div>

          <div v-if="view === 'list' || webglFailed" class="atlas-list-view"><p v-if="webglFailed" class="fallback-message">当前环境无法显示 WebGL，已切换为可搜索的节点列表。</p><div class="list-view-header"><span>节点 / 来源</span><span>类型</span><span>业务域</span></div><button v-for="node in listPage" :key="node.id" class="list-view-row" :class="{ active: node.id === selectedId }" @click="choose(node.id)"><span><i :style="{ background: colorFor(node) }"/><span>{{ node.label }}<small>{{ node.path || node.summary }}</small></span></span><span>{{ KIND_LABELS[node.kind] }}</span><span>{{ node.group }}</span></button><div class="list-pagination"><button :disabled="listIndex === 0" @click="listIndex--">上一页</button><span>{{ listIndex + 1 }} / {{ Math.max(1, Math.ceil(listNodes.length / 35)) }}</span><button :disabled="(listIndex + 1) * 35 >= listNodes.length" @click="listIndex++">下一页</button></div></div>
          <div v-if="!visibleNodes.length" class="stage-empty">没有符合筛选条件的节点。<button @click="resetFilters">重置筛选</button></div>

          <div v-if="selected" class="focus-chip"><i :style="{ background: colorFor(selected) }"/><span>{{ selected.label }}</span><button @click="onlyNeighbors = !onlyNeighbors" :class="{ active: onlyNeighbors }">{{ onlyNeighbors ? '查看全部' : '只看关联' }}</button><button @click="clearSelection" aria-label="取消节点选择"><svg><use href="#ai-close"/></svg></button></div>
          <div class="stage-bottom"><div class="view-switch" role="group" aria-label="切换图谱视图"><button :class="{ active: view === 'brain' }" @click="changeView('brain')"><svg><use href="#ai-brain"/></svg>3D 大脑</button><button :class="{ active: view === 'clusters' }" @click="changeView('clusters')"><svg><use href="#ai-nodes"/></svg>关系星图</button><button :class="{ active: view === 'list' }" @click="changeView('list')"><svg><use href="#ai-layers"/></svg>列表</button></div><div v-if="view !== 'list' && !webglFailed" class="camera-controls"><button @click="scene?.zoom(0.85)" aria-label="放大" title="放大">+</button><button @click="scene?.zoom(1.18)" aria-label="缩小" title="缩小">−</button><span/><button @click="scene?.reset()" aria-label="重置视角" title="重置视角"><svg><use href="#ai-fit"/></svg></button><button @click="toggleMotion" :aria-label="motion ? '暂停自动旋转' : '开启自动旋转'" :title="motion ? '暂停自动旋转' : '开启自动旋转'"><span v-if="motion" class="pause-icon">Ⅱ</span><span v-else class="play-icon">▷</span></button></div></div>
          <div class="stage-caption"><span v-if="view !== 'list' && !webglFailed">拖动旋转 <b>·</b> 滚轮缩放 <b>·</b> 点击节点探索</span><span v-else>通过列表选择节点，查看关联与出处</span><small>{{ view === 'brain' ? '脑形轮廓为视觉辅助，连线来自登记资料' : '空间布局用于浏览，不表示语义距离' }}</small></div>
        </section>

        <aside class="atlas-inspector" aria-label="节点详情与来源">
          <template v-if="selected">
            <div class="panel-eyebrow">NODE INSPECTOR<button @click="clearSelection" aria-label="关闭详情"><svg><use href="#ai-close"/></svg></button></div>
            <div class="inspector-kind" :style="{ color: colorFor(selected) }"><i/>{{ KIND_LABELS[selected.kind] }}</div><h2 class="node-title">{{ selected.label }}</h2><span class="status-tag" :class="selected.status">{{ statusFor(selected) }}</span><p class="node-description">{{ selected.summary }}</p>
            <a v-if="selected.href" :href="selected.href" target="_blank" rel="noopener" class="source-open"><svg><use href="#ai-book"/></svg>{{ selected.kind === 'document' ? '查看原文资料' : '查看所属模块资料' }}<svg><use href="#ai-arrow"/></svg></a>
            <div v-if="selected.path" class="source-path"><span>来源定位<button @click="copyPath(selected.path)">{{ copied ? '已复制' : '复制路径' }}</button></span><code>{{ selected.path }}</code></div>
            <div class="section-heading">直接关联 <span>{{ selectedEdges.length }}</span></div>
            <div v-if="!selectedEdges.length" class="empty-state">暂未登记关系，可先查看原文。</div>
            <div class="relation-list"><div v-for="(edge, index) in selectedEdges.slice(0, relationLimit)" :key="index" class="relation-item"><button @click="choose(otherNode(edge).id)"><i :style="{ background: colorFor(otherNode(edge)) }"/><span>{{ otherNode(edge).label }}<small>{{ edge.source === selectedId ? '→' : '←' }} {{ edge.label }}<em v-if="edge.status === 'planned'">方案</em></small></span><svg><use href="#ai-arrow"/></svg></button><button v-if="edge.kind === 'module_relation'" class="relation-evidence-toggle" @click="expandedEdge = expandedEdge === edge ? null : edge">{{ expandedEdge === edge ? '收起依据' : '查看关系依据' }}</button><div v-if="expandedEdge === edge" class="relation-evidence"><p>{{ edge.reason }}</p><template v-for="path in edge.evidence" :key="path"><a v-if="documentFor(path)?.href" :href="documentFor(path)!.href" target="_blank" rel="noopener">{{ path.split('/').pop() }} ↗</a><code v-else>{{ path }}</code></template></div></div></div>
            <button v-if="selectedEdges.length > relationLimit" class="show-more" @click="relationLimit += 30">继续查看 {{ Math.min(30, selectedEdges.length - relationLimit) }} 条关联</button>
            <div v-if="selected.actions?.length" class="action-section"><div class="section-heading">源码注册动作 <span>{{ selected.actions.length }}</span></div><div v-for="action in selected.actions" :key="action.action" class="code-action"><b>{{ action.http_method }}</b><code>{{ action.action }}</code><small>L{{ action.line }}</small></div><p class="small-note">仅为静态注册入口，接口字段与响应以实际契约核对。</p></div>
          </template>
          <template v-else>
            <div class="panel-eyebrow">NETWORK OVERVIEW <svg><use href="#ai-nodes"/></svg></div><h2 class="overview-title">让知识，<br/>彼此相连<span>。</span></h2><p class="overview-description">从一个业务模块出发，追踪功能、需求、代码与资料之间的关系。</p>
            <div class="overview-card"><div class="overview-card-label"><i/>PROJECT SNAPSHOT<svg><use href="#ai-brain"/></svg></div><strong>{{ graph.nodes.length.toLocaleString() }}<small>个知识节点</small></strong><div class="overview-card-bottom"><span>{{ graph.edges.length.toLocaleString() }} 条可追溯连接</span><svg><use href="#ai-nodes"/></svg></div></div>
            <div class="section-heading">资料构成 <span>{{ graph.nodes.filter(n => n.kind === 'document').length }} 份</span></div><div class="composition-bar"><i v-for="segment in composition" :key="segment.label" :style="{ flex: segment.count, background: segment.color }"/></div><div class="composition-list"><div v-for="segment in composition" :key="segment.label"><i :style="{ background: segment.color }"/><span>{{ segment.label }}</span><b>{{ segment.count }}</b></div></div>
            <div class="section-heading explore-heading">从这里开始</div><button v-for="starter in starters" :key="starter.id" class="starter-card" @click="choose(starter.id)"><span class="starter-icon" :style="{ color: starter.color }"><svg><use :href="starter.icon"/></svg></span><span>{{ starter.title }}<small>{{ starter.subtitle }}</small></span><svg><use href="#ai-arrow"/></svg></button>
            <div class="evidence-note"><svg><use href="#ai-link"/></svg><p>连接有依据<small>模块关系可回读代码与文档，<br/>SRM 方案保留独立标识。</small></p></div>
          </template>
        </aside>
      </div>
      <footer v-if="graph" class="atlas-footer"><span><i/>本机知识工作台<span class="footer-divider">/</span>4 个登记仓库</span><span>资料快照 {{ dateText }}<span class="footer-divider">/</span>{{ graph.snapshot_id.slice(0, 10) }}</span><button @click="load"><svg><use href="#ai-reset"/></svg>刷新资料</button></footer>
    </section>
    <div class="atlas-toast" v-if="toast" role="status">{{ toast }}</div>
  </main>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { getWikiPage } from '@/api/wiki'
import { listKnowledgeFiles } from '@/api/knowledge-base'
import config from './atlas-config.json'
import { AtlasScene } from './AtlasScene'
import { colorFor, KIND_COLORS, KIND_LABELS, GROUP_COLORS, graphNeighbors, graphLocator, parseGraph, validateGraph, searchNodes, statusFor, type AtlasGraph, type AtlasNode, type AtlasEdge, type NodeKind } from './atlasModel'
import './atlas.css'

const graph = shallowRef<AtlasGraph | null>(null)
const loading = ref(true), error = ref(''), webglFailed = ref(false)
const view = ref<'brain' | 'clusters' | 'list'>('brain')
const query = ref(''), group = ref('all'), scope = ref('all'), onlyNeighbors = ref(false)
const selectedId = ref(''), relationLimit = ref(18), expandedEdge = shallowRef<AtlasEdge | null>(null)
const canvasHost = ref<HTMLElement>(), searchInput = ref<HTMLInputElement>()
const labels = ref<{ id: string; text: string; color: string; x: number; y: number; active: boolean }[]>([])
const hover = shallowRef<{ node: AtlasNode; x: number; y: number } | null>(null)
const motion = ref(!matchMedia('(prefers-reduced-motion: reduce)').matches)
const stageWidth = ref(800), listIndex = ref(0), copied = ref(false), toast = ref('')
const enabledKinds = ref<NodeKind[]>(['module', 'function', 'document', 'controller', 'model', 'table'])
let scene: AtlasScene | undefined, alive = true, loadVersion = 0
let toastTimer: ReturnType<typeof setTimeout> | undefined
const allKinds: NodeKind[] = ['module', 'function', 'document', 'controller', 'model', 'table']
const filters: { label: string; kinds: NodeKind[]; color: string }[] = [
  { label: '业务模块', kinds: ['module'], color: KIND_COLORS.module },
  { label: '功能条目', kinds: ['function'], color: KIND_COLORS.function },
  { label: '来源文档', kinds: ['document'], color: KIND_COLORS.document },
  { label: '代码入口', kinds: ['controller', 'model'], color: KIND_COLORS.controller },
  { label: '表名引用', kinds: ['table'], color: KIND_COLORS.table },
]
const scopeOptions = [{ value: 'all', label: '全部' }, { value: 'indexed', label: '现有' }, { value: 'requirement', label: '需求' }, { value: 'planned', label: '方案' }]
const uploadHref = computed(() => `/platform/knowledge-bases/${(config as any).knowledge_bases?.discussion || config.knowledge_base_id}?tab=documents`)
const nodeMap = computed(() => new Map(graph.value?.nodes.map(n => [n.id, n]) || []))
const selected = computed(() => nodeMap.value.get(selectedId.value))
const neighbors = computed(() => graph.value && selectedId.value ? graphNeighbors(graph.value, selectedId.value) : new Set<string>())
const results = computed(() => searchNodes(graph.value?.nodes || [], query.value))
const groups = computed(() => [...new Set(graph.value?.nodes.filter(n => n.kind === 'module').map(n => n.group))].map(name => ({ name, count: graph.value!.nodes.filter(n => n.kind === 'module' && n.group === name).length })))
const visibleNodes = computed(() => (graph.value?.nodes || []).filter(node => enabledKinds.value.includes(node.kind)
  && (group.value === 'all' || node.group === group.value)
  && (scope.value === 'all' || (scope.value === 'indexed' ? ['indexed', 'reference', 'review'].includes(node.status) : node.status === scope.value))
  && (!onlyNeighbors.value || !selectedId.value || node.id === selectedId.value || neighbors.value.has(node.id))))
const visibleEdgeCount = computed(() => {
  const ids = new Set(visibleNodes.value.map(n => n.id))
  return (graph.value?.edges || []).filter(e => ids.has(e.source) && ids.has(e.target)
    && (!selectedId.value || view.value === 'list' || e.kind === 'module_relation' || e.source === selectedId.value || e.target === selectedId.value)).length
})
const selectedEdges = computed(() => (graph.value?.edges || []).filter(e => e.source === selectedId.value || e.target === selectedId.value).sort((a, b) => Number(b.kind === 'module_relation') - Number(a.kind === 'module_relation')))
const listNodes = computed(() => query.value.trim() ? visibleNodes.value.filter(n => results.value.some(r => r.id === n.id)) : visibleNodes.value)
const listPage = computed(() => listNodes.value.slice(listIndex.value * 35, (listIndex.value + 1) * 35))
const unlinkedCount = computed(() => (graph.value?.nodes || []).filter(n => n.live).length)
const composition = computed(() => [
  { label: '现有项目资料', count: graph.value?.nodes.filter(n => n.kind === 'document' && n.scope === 'implementation').length || 0, color: '#66d4c0' },
  { label: '正式需求与 Wiki', count: graph.value?.nodes.filter(n => n.kind === 'document' && n.scope === 'requirements').length || 0, color: '#edb77a' },
  { label: '设计方案与验收映射', count: graph.value?.nodes.filter(n => n.kind === 'document' && n.scope === 'plans').length || 0, color: '#b19ae6' },
  ...(unlinkedCount.value ? [{ label: '其他 / 待关联资料', count: unlinkedCount.value, color: '#8c9db6' }] : []),
])
const dateText = computed(() => graph.value?.imported_at.slice(0, 10).replaceAll('-', '.') || '')
const starters = [
  { id: 'module:srm', title: 'SRM 采购协同', subtitle: '需求、方案与现有系统的连接', color: '#c19aee', icon: '#ai-nodes' },
  { id: 'module:stock_purchase', title: '采购履约', subtitle: '从请购到入库、财务与库存', color: '#68c7e5', icon: '#ai-layers' },
  { id: 'module:mes_production', title: 'MES 生产执行', subtitle: '物料、检验与车间库存关系', color: '#65d8b8', icon: '#ai-code' },
]

function countKinds(kinds: NodeKind[]) { return graph.value?.nodes.filter(n => kinds.includes(n.kind)).length || 0 }
function toggleKinds(kinds: NodeKind[]) {
  enabledKinds.value = kinds.every(k => enabledKinds.value.includes(k)) ? enabledKinds.value.filter(k => !kinds.includes(k)) : [...new Set([...enabledKinds.value, ...kinds])]
}
function resetFilters() { enabledKinds.value = [...allKinds]; group.value = 'all'; scope.value = 'all'; onlyNeighbors.value = false; query.value = '' }
function choose(id: string) {
  const node = nodeMap.value.get(id)
  if (!node) return
  if (!visibleNodes.value.some(n => n.id === id)) resetFilters()
  selectedId.value = id; relationLimit.value = 18; expandedEdge.value = null
  query.value = ''; hover.value = null
  scene?.focus(id)
}
function clearSelection() { selectedId.value = ''; onlyNeighbors.value = false; expandedEdge.value = null; scene?.reset() }
function otherNode(edge: AtlasEdge) { return nodeMap.value.get(edge.source === selectedId.value ? edge.target : edge.source)! }
function documentFor(path: string) { return graph.value?.nodes.find(n => n.kind === 'document' && n.path === path) }
function changeView(value: 'brain' | 'clusters' | 'list') { view.value = value; hover.value = null; labels.value = [] }
function toggleMotion() { motion.value = !motion.value; scene?.setMotion(motion.value) }
function notify(message: string) { toast.value = message; clearTimeout(toastTimer); toastTimer = setTimeout(() => { toast.value = ''; copied.value = false }, 2400) }
async function copyPath(path: string) {
  try { await navigator.clipboard.writeText(path); copied.value = true; notify('来源路径已复制') }
  catch { notify('复制失败，可在来源定位中选取路径') }
}
function disposeScene() { scene?.dispose(); scene = undefined; labels.value = [] }
async function renderScene() {
  await nextTick()
  if (!alive || !graph.value || !canvasHost.value || view.value === 'list' || webglFailed.value) return
  if (!scene) {
    try {
      stageWidth.value = canvasHost.value.clientWidth
      scene = new AtlasScene(canvasHost.value, graph.value, {
        select: choose, hover: (node, x, y) => { hover.value = node ? { node, x, y } : null },
        labels: value => { labels.value = value }, failed: () => { webglFailed.value = true; disposeScene() },
      })
      scene.setMotion(motion.value)
    } catch { webglFailed.value = true; disposeScene(); return }
  }
  scene.update(visibleNodes.value, selectedId.value, neighbors.value, view.value === 'clusters' ? 'clusters' : 'brain')
}
async function load() {
  const version = ++loadVersion
  loading.value = true; error.value = ''; disposeScene()
  try {
    const page = await getWikiPage(config.knowledge_base_id, config.slug) as unknown as { content: string }
    const snapshotSlug = graphLocator(page.content)
    const snapshot = snapshotSlug ? await getWikiPage(config.knowledge_base_id, snapshotSlug) as any : null
    const data = snapshot ? validateGraph(snapshot.page_metadata?.project_atlas) : parseGraph(page.content)
    // Newly uploaded items are visible without guessing any business relation.
    const known = new Set(data.nodes.map(n => n.knowledge_id).filter(Boolean))
    const spaces = (config as any).knowledge_bases || {}
    const additions: AtlasNode[] = []
    const scans = await Promise.allSettled(Object.entries(spaces).map(async ([scope, kb]) => {
      for (let page = 1; page <= 100; page++) {
        const response = await listKnowledgeFiles(kb as string, { page, page_size: 100 }) as any
        const items = response.data || []
        for (const item of items) {
          if (known.has(item.id)) continue
          known.add(item.id)
          additions.push({ id: 'document:' + item.id, label: item.title || item.file_name || '未命名资料', kind: 'document', module: 'unclassified', group: '待核对', status: 'review', path: '',
            summary: `已入库但尚未登记模块关系。处理状态：${item.parse_status || '未知'}。`, scope: 'unlinked', live: true,
            knowledge_id: item.id, knowledge_base_id: kb as string, href: `/platform/knowledge-bases/${kb}?tab=documents&knowledge_id=${item.id}` })
        }
        if (!items.length || page * 100 >= (response.total || 0)) break
      }
    }))
    if (!alive || version !== loadVersion) return
    data.nodes.push(...additions)
    data.counts.document += additions.length
    graph.value = data
    if (scans.some(r => r.status === 'rejected')) notify('部分空间未读取，当前展示已登记快照及可读取资料')
    if (selectedId.value && !data.nodes.some(n => n.id === selectedId.value)) selectedId.value = ''
  } catch (e) {
    if (alive && version === loadVersion) error.value = e instanceof Error ? e.message : '读取失败，请检查工作台服务。'
  } finally {
    if (alive && version === loadVersion) { loading.value = false; await renderScene() }
  }
}
function onKey(event: KeyboardEvent) {
  if ((event.target as HTMLElement)?.matches('input,textarea,[contenteditable=true]')) return
  if (event.key === '/') { event.preventDefault(); searchInput.value?.focus() }
  if (event.key === 'Escape') clearSelection()
}
watch([visibleNodes, selectedId, view], () => { listIndex.value = 0; if (view.value === 'list') disposeScene(); else void renderScene() })
watch(query, () => { listIndex.value = 0 })
onMounted(() => { document.addEventListener('keydown', onKey); void load() })
onBeforeUnmount(() => { alive = false; loadVersion++; disposeScene(); clearTimeout(toastTimer); document.removeEventListener('keydown', onKey) })
</script>
