export type NodeKind = 'module' | 'function' | 'document' | 'controller' | 'model' | 'table' | 'card'
export interface AtlasNode {
  id: string; label: string; kind: NodeKind; module: string; group: string
  status: string; summary: string; path: string; href: string
  functions?: string[]; actions?: { http_method: string; action: string; line: number }[]
  knowledge_id?: string; knowledge_base_id?: string; scope?: string; sha256?: string
  live?: boolean
  source_id?: string; card_id?: string; learned?: boolean; coverage?: number; needs_scan?: boolean
}
export interface AtlasEdge {
  source: string; target: string; kind: string; label: string
  status: string; evidence: string[]; reason: string
}
export interface AtlasGraph {
  schema_version: number; nodes: AtlasNode[]; edges: AtlasEdge[]
  counts: Record<NodeKind, number>; snapshot_id: string; imported_at: string
  module_relations: number; provenance: string
  repositories: Record<string, { branch?: string; head?: string }>
}
export const KIND_LABELS: Record<NodeKind, string> = {
  module: '业务模块', function: '功能条目', document: '来源文档',
  controller: '控制器', model: '模型', table: '表名引用', card: '知识卡片',
}
export const KIND_COLORS: Record<NodeKind, string> = {
  module: '#68f0cf', function: '#49d1d7', document: '#efb87d',
  controller: '#70acff', model: '#87a6ed', table: '#b298ec', card: '#f8dca4',
}
export const GROUP_COLORS: Record<string, string> = {
  '平台与系统': '#7faeff', '报价': '#f0c37c', CRM: '#f49a88',
  '进销存': '#57c8ed', MES: '#62e3c2', 'SRM目标功能': '#c59aff', '待核对': '#9aacc2',
}
export function colorFor(node: AtlasNode): string {
  if (node.kind === 'module') return GROUP_COLORS[node.group] || '#68f0cf'
  if (node.status === 'planned') return '#b999f3'
  if (node.status === 'requirement') return '#eeb279'
  return KIND_COLORS[node.kind]
}
export function statusFor(node: AtlasNode) {
  return ({ planned: '设计方案', requirement: '正式需求 · 离线', indexed: '现有资料 · 已索引',
    reference: '静态引用 · 待查证', review: '待关联 / 待核对', pending: '归纳 · 待确认',
    accepted: '归纳 · 已确认', rejected: '归纳 · 已排除', stale: '依据过期' } as Record<string, string>)[node.status] || node.status
}
export function safeHref(href: string) {
  return /^\/platform\/knowledge-bases\/[0-9a-f-]+(?:\?|$)/i.test(href) ? href : ''
}
export function parseGraph(content: string): AtlasGraph {
  const match = content.match(/```project-atlas\n([\s\S]*?)\n```/)
  if (!match) throw new Error('图谱数据格式不正确，请重新编译。')
  return validateGraph(JSON.parse(match[1]))
}
export function graphLocator(content: string): string | null {
  const match = content.match(/```project-atlas\n([\s\S]*?)\n```/)
  if (!match) throw new Error('图谱导航格式不正确。')
  const locator = JSON.parse(match[1])
  if (!('snapshot_slug' in locator)) return null
  if (locator.schema_version !== 1 || !/^atlas\/snapshots\/[0-9a-f]{20}$/.test(locator.snapshot_slug)) throw new Error('图谱快照定位不正确。')
  return locator.snapshot_slug
}
export function validateGraph(graph: AtlasGraph): AtlasGraph {
  if (graph.schema_version !== 1 || !Array.isArray(graph.nodes) || !Array.isArray(graph.edges)) {
    throw new Error('图谱版本不受支持。')
  }
  const ids = new Set(graph.nodes.map(node => node.id))
  if (ids.size !== graph.nodes.length || graph.edges.some(e => !ids.has(e.source) || !ids.has(e.target))) {
    throw new Error('图谱包含重复节点或无法定位的关系。')
  }
  for (const node of graph.nodes) {
    if (!KIND_LABELS[node.kind] || typeof node.label !== 'string') throw new Error('节点格式不正确。')
    node.href = safeHref(node.href)
  }
  return graph
}
export function graphNeighbors(graph: AtlasGraph, id: string) {
  return new Set(graph.edges.flatMap(edge => edge.source === id ? [edge.target] : edge.target === id ? [edge.source] : []))
}
export function searchNodes(nodes: AtlasNode[], query: string) {
  const words = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
  return nodes.filter(node => words.every(word => `${node.label} ${node.path} ${node.group} ${node.summary}`.toLocaleLowerCase().includes(word)))
}
