import test from 'node:test'
import assert from 'node:assert/strict'
import { graphLocator, parseGraph, safeHref, searchNodes, type AtlasNode } from './atlasModel'

const node: AtlasNode = { id: 'module:srm', label: '供应商登录', kind: 'module', module: 'srm', group: 'SRM', status: 'planned', summary: '需求与方案', path: 'CrmGuest.php', href: '/platform/knowledge-bases/abcdef?tab=documents' }
const content = (nodes: unknown[], edges: unknown[] = []) => '```project-atlas\n' + JSON.stringify({ schema_version: 1, nodes, edges }) + '\n```'

test('source links cannot navigate to external or executable URLs', () => {
  for (const value of ['javascript:alert(1)', '//example.com', 'https://example.com', '/platform/settings', '/api/v1/auth/login']) assert.equal(safeHref(value), '')
  assert.equal(parseGraph(content([{ ...node, href: 'javascript:alert(1)' }])).nodes[0].href, '')
  assert.equal(safeHref(node.href), node.href)
})
test('invalid topology fails visibly instead of drawing invented nodes', () => {
  assert.throws(() => parseGraph(content([node, node])), /重复节点/)
  assert.throws(() => parseGraph(content([node], [{ source: node.id, target: 'missing' }])), /无法定位/)
})
test('snapshot locators stay inside the authenticated graph namespace', () => {
  const pointer = (snapshot_slug: string) => '```project-atlas\n' + JSON.stringify({ schema_version: 1, snapshot_slug }) + '\n```'
  assert.equal(graphLocator(pointer('atlas/snapshots/0123456789abcdef0123')), 'atlas/snapshots/0123456789abcdef0123')
  assert.throws(() => graphLocator(pointer('../../auth/login')), /定位不正确/)
  assert.throws(() => graphLocator(pointer('https://example.com')), /定位不正确/)
})
test('Chinese and code searches preserve planned status and literal source text', () => {
  const data = parseGraph(content([{ ...node, summary: '<script>source text</script>' }]))
  assert.equal(searchNodes(data.nodes, '供应商 CRMguest').length, 1)
  assert.equal(data.nodes[0].status, 'planned')
  assert.equal(data.nodes[0].summary, '<script>source text</script>')
})
