<template>
  <section class="neural-stage" aria-label="项目知识三维图谱">
    <div class="stage-grid" aria-hidden="true"/>
    <div class="graph-topline"><span><i class="status-light"/>{{ view === 'list' || failed ? 'KNOWLEDGE INDEX' : 'NEURAL MAP / LIVE DATA' }}</span><span>{{ visible.length }} 节点 <b>·</b> {{ edgeCount }} 连接</span></div>
    <div v-if="view !== 'list' && !failed" ref="host" class="neural-canvas"/>
    <div v-if="view !== 'list' && !failed" class="map-labels"><button v-for="label in labels" :key="label.id" :style="{left: label.x + 'px', top: label.y + 'px', '--node-color': label.color}" :class="{chosen: selected === label.id}" @click="emit('select', label.id)"><i/>{{ label.text }}</button></div>
    <div v-if="hover && view !== 'list' && !failed" class="map-tooltip" :style="{left: Math.min(hover.x + 12, width - 230) + 'px', top: Math.max(60, hover.y - 16) + 'px'}"><small>{{ KIND_LABELS[hover.node.kind] }}</small><strong>{{ hover.node.label }}</strong></div>
    <div v-if="view === 'list' || failed" class="map-index"><p v-if="failed" class="muted">此环境暂不支持 WebGL，已保留完整目录检索。</p><button v-for="node in visible.slice(page * 45, (page + 1) * 45)" :key="node.id" :class="{chosen: node.id === selected}" @click="emit('select', node.id)"><i :style="{background: colorFor(node)}"/><span>{{ node.label }}<small>{{ KIND_LABELS[node.kind] }} · {{ node.group }}</small></span><Icon name="arrow"/></button><div class="pagination"><button :disabled="!page" @click="page--">上一页</button><span>{{ page + 1 }} / {{ Math.max(1, Math.ceil(visible.length / 45)) }}</span><button :disabled="(page + 1) * 45 >= visible.length" @click="page++">下一页</button></div></div>
    <div v-if="!visible.length" class="graph-empty">当前筛选没有节点</div>
    <div class="graph-controls"><div class="segmented"><button v-for="item in views" :key="item.id" :class="{active: view === item.id}" @click="view = item.id"><Icon :name="item.icon"/>{{ item.label }}</button></div><div v-if="view !== 'list' && !failed" class="camera-buttons"><button @click="scene?.zoom(.85)" aria-label="放大">+</button><button @click="scene?.zoom(1.18)" aria-label="缩小">−</button><button @click="scene?.reset()" aria-label="重置视角"><Icon name="fit"/></button><button @click="toggleMotion" :aria-label="motion ? '暂停旋转' : '开启旋转'"><Icon :name="motion ? 'pause' : 'play'"/></button></div></div>
    <div class="graph-footnote"><span>拖动旋转 · 滚轮缩放 · 选择节点查证</span><span>布局用于导航，连接来自登记关系与原文引证</span></div>
  </section>
</template>
<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from 'vue'
import {AtlasScene} from '../atlas/AtlasScene'
import {colorFor, graphNeighbors, KIND_LABELS, type AtlasGraph, type AtlasNode} from '../atlas/atlasModel'
import Icon from './Icon.vue'
const props = defineProps<{graph: AtlasGraph; selected: string; group: string; layer: string; activity: Set<string>}>()
const emit = defineEmits<{select: [id: string]}>()
const host = ref<HTMLElement>(), failed = ref(false), page = ref(0), width = ref(800)
const view = ref<'brain' | 'clusters' | 'list'>('brain'), motion = ref(!matchMedia('(prefers-reduced-motion: reduce)').matches)
const labels = ref<{id: string; text: string; color: string; x: number; y: number}[]>([])
const hover = ref<{node: AtlasNode; x: number; y: number} | null>(null)
const views = [{id: 'brain', label: '知识脑图', icon: 'learn'}, {id: 'clusters', label: '业务星系', icon: 'network'}, {id: 'list', label: '节点目录', icon: 'library'}] as const
const visible = computed(() => props.graph.nodes.filter(n => (props.group === 'all' || n.group === props.group) && (props.layer === 'all' || props.layer === n.kind || props.layer === 'code' && ['controller', 'model', 'table'].includes(n.kind))))
const neighbors = computed(() => graphNeighbors(props.graph, props.selected))
const edgeCount = computed(() => {const ids = new Set(visible.value.map(n => n.id)); return props.graph.edges.filter(e => ids.has(e.source) && ids.has(e.target)).length})
let scene: AtlasScene | undefined, alive = true, generation = 0
function dispose() {scene?.dispose(); scene = undefined; labels.value = []; hover.value = null}
async function render() {
  const version = ++generation
  await nextTick()
  if (!alive || version !== generation || !host.value || view.value === 'list' || failed.value) return
  if (!scene) {
    try {
      width.value = host.value.clientWidth
      scene = new AtlasScene(host.value, props.graph, {select: id => emit('select', id), labels: value => labels.value = value, hover: (node, x, y) => hover.value = node ? {node, x, y} : null, failed: () => {failed.value = true; dispose()}}, .78)
      scene.setMotion(motion.value)
    } catch {failed.value = true; dispose(); return}
  }
  scene.update(visible.value, props.selected, neighbors.value, view.value === 'clusters' ? 'clusters' : 'brain')
  scene.highlightActivity(props.activity)
}
function toggleMotion() {motion.value = !motion.value; scene?.setMotion(motion.value)}
watch(() => props.graph, () => {dispose(); void render()})
watch([visible, () => props.selected, view], () => {page.value = 0; if (view.value === 'list') dispose(); else void render()})
watch(() => props.selected, id => scene?.focus(id))
watch(() => props.activity, value => scene?.highlightActivity(value))
onMounted(() => void render())
onBeforeUnmount(() => {alive = false; generation++; dispose()})
</script>
