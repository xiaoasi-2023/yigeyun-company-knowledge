export interface Citation {source_id: string; revision: string; quote: string; title: string; scope: string; offset: number}
export interface Card {id: string; title: string; body: string; kind: string; status: string; stale: boolean; citations: Citation[]; run_id: string; created: string; duplicate_of?: string}
export interface Source {id: string; title: string; scope: string; boundary: string; revision: string; cursor: number; size: number; present: boolean; needs_scan: boolean; path: string; href: string; local_attachment?: string; repository?: string; version?: {branch?: string; head?: string}}
export interface Run {id: string; status: string; kind: string; created: string; updated: string; result: {units?: number; cards?: number; phase?: string; title?: string; error?: string; sources?: number; covered?: number; remaining_sources?: number; usage?: Record<string, number>; scan?: {new: number; changed: number; missing: number; attachments_waiting?: string[]}}}
export interface Activity {id: number; at: string; kind: string; title?: string; source_id?: string; card_id?: string; cards?: number; start?: number; end?: number; total?: number; to?: string}
export interface ReadingCoverage {sources: number; covered: number; partial: number; total_chars: number; read_chars: number; remaining_units: number}
export interface StudioState {counts: {sources: number; covered: number; pending: number; accepted: number; conflicts: number; stale: number}; sources: Source[]; cards: Card[]; runs: Run[]; events: Activity[]; last_scan: string | null; coverage?: ReadingCoverage & {repositories: Record<string, ReadingCoverage>; modules: Record<string, ReadingCoverage>}; inbox: {name: string; bytes: number; state: string; source_id: string | null}[]; schedule?: {enabled: boolean; time: string; last_started?: string}; foundation?: {read_only_sources: boolean; legacy_knowledge_reused: boolean; repositories: Record<string, {branch?: string; head?: string; dirty?: boolean}>; notice: string}}
export interface SourceRead {source: Source; revision: string; text: string; offset: number; next_offset: number | null; total: number; historical: boolean; needs_scan: boolean; original_url: string}
export interface ChatCitation extends Citation {id: string; start_line: number; boundary: string; version?: {branch?: string; head?: string}}
export interface ChatAnswer {claims: {kind: string; text: string; citations: ChatCitation[]}[]; gaps: string[]; completed_at: string; snapshot_set_id: string; notices: string[]; model: string; usage: Record<string, number>; retrieval?: {evidence_count: number; memory_evidence?: number}; stages?: {stage: string; status: string}[]}
export interface ChatTurn {id: string; question: string; status: string; phase: string; created: string; updated: string; answer: Partial<ChatAnswer>; error: string}
export interface Conversation {id: string; title: string; created: string; updated: string; active?: boolean; turns?: ChatTurn[]}
export interface ConversationList {items: Conversation[]; next_offset: number | null; active_id: string | null}
export interface Topic {id: string; title: string; updated: number; group?: string; content?: string; references?: ({href: string; topic: string} | ({href: string} & Citation))[]}
export class ApiError extends Error { constructor(message: string, public status: number) {super(message)} }
type Transport = (path: string, payload?: object) => Promise<unknown>
let transport: Transport | null = null
let originalReader: ((path: string) => Promise<Blob>) | null = null
export function useNativeTransport(value: Transport | null, reader: ((path: string) => Promise<Blob>) | null = null) {transport = value; originalReader = reader}
export async function api<T>(path: string, payload?: object): Promise<T> {
  if (transport) return await transport(path, payload) as T
  const response = await fetch('/studio/api/' + path, {method: payload === undefined ? 'GET' : 'POST', credentials: 'same-origin', headers: payload === undefined ? {} : {'Content-Type': 'application/json', 'X-Studio-Client': '1'}, body: payload === undefined ? undefined : JSON.stringify(payload)})
  const result = await response.json()
  if (!response.ok) throw new ApiError(result.detail || '请求未完成，请重试', response.status)
  return result
}
export async function openOriginal(path: string) {
  if (!path.startsWith('/studio/api/sources/') || !path.endsWith('/original')) throw new Error('原件地址未登记')
  if (!originalReader) {window.open(path, '_blank', 'noopener,noreferrer'); return}
  const file = await originalReader(path)
  const url = URL.createObjectURL(file)
  window.open(url, '_blank', 'noopener,noreferrer')
  setTimeout(() => URL.revokeObjectURL(url), 60000)
}
export function base64(bytes: Uint8Array): string {
  const chunks: string[] = []
  for (let i = 0; i < bytes.length; i += 8192) chunks.push(String.fromCharCode(...bytes.subarray(i, i + 8192)))
  return btoa(chunks.join(''))
}
