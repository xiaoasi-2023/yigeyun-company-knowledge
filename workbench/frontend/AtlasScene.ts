import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { colorFor, type AtlasGraph, type AtlasNode } from './atlasModel'

type Label = { id: string; text: string; color: string; x: number; y: number; active: boolean }
type SceneEvents = {
  select: (id: string) => void
  hover: (node: AtlasNode | null, x: number, y: number) => void
  labels: (labels: Label[]) => void
  failed: () => void
}
const fract = (value: number) => value - Math.floor(value)
function hash(text: string) {
  let value = 2166136261
  for (let i = 0; i < text.length; i++) value = Math.imul(value ^ text.charCodeAt(i), 16777619)
  return (value >>> 0) / 4294967296
}
function brainPoint(u: number, v: number, side: number) {
  const theta = u * Math.PI * 2
  const phi = Math.acos(2 * v - 1)
  const s = Math.sin(phi)
  const fold = 1 + 0.055 * Math.sin(theta * 9 + phi * 8) * Math.sin(phi * 7)
  return new THREE.Vector3(
    side * (17 + 89 * (1 + Math.cos(theta) * s)) * fold,
    149 * Math.cos(phi) * fold + 10,
    137 * Math.sin(theta) * s * fold,
  )
}
function glowTexture() {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 64
  const context = canvas.getContext('2d')!
  const gradient = context.createRadialGradient(32, 32, 0, 32, 32, 32)
  gradient.addColorStop(0, '#ffffff')
  gradient.addColorStop(0.12, 'rgba(255,255,255,.95)')
  gradient.addColorStop(0.3, 'rgba(255,255,255,.32)')
  gradient.addColorStop(1, 'rgba(255,255,255,0)')
  context.fillStyle = gradient
  context.fillRect(0, 0, 64, 64)
  return new THREE.CanvasTexture(canvas)
}

export class AtlasScene {
  private renderer: THREE.WebGLRenderer
  private scene = new THREE.Scene()
  private camera = new THREE.PerspectiveCamera(43, 1, 1, 3000)
  private controls: OrbitControls
  private root = new THREE.Group()
  private content = new THREE.Group()
  private shell = new THREE.Group()
  private texture = glowTexture()
  private positions = new Map<string, THREE.Vector3>()
  private visibleNodes: AtlasNode[] = []
  private graph: AtlasGraph
  private nodeCloud: THREE.Points | null = null
  private selected = ''
  private neighbors = new Set<string>()
  private ring: THREE.Mesh
  private frame = 0
  private last = 0
  private lastLabels = 0
  private observer: ResizeObserver
  private pointer = new THREE.Vector2()
  private ray = new THREE.Raycaster()
  private down = { x: 0, y: 0 }
  private mode: 'brain' | 'clusters' = 'brain'
  private motion = !matchMedia('(prefers-reduced-motion: reduce)').matches
  private pageVisible = true
  private transition: { from: THREE.Vector3; to: THREE.Vector3; time: number } | null = null
  private disposed = false
  private decorations: THREE.Points
  private activity = new Set<string>()

  constructor(private host: HTMLElement, graph: AtlasGraph, private events: SceneEvents, private fitScale = 1) {
    this.graph = graph
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' })
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 1.65))
    this.renderer.setClearColor(0x000000, 0)
    this.renderer.outputColorSpace = THREE.SRGBColorSpace
    this.renderer.domElement.setAttribute('aria-label', '三维知识图谱，拖动旋转，滚轮缩放。可通过左侧目录用键盘选择节点。')
    this.renderer.domElement.setAttribute('role', 'img')
    host.appendChild(this.renderer.domElement)
    this.camera.position.set(285, 135, 640)
    this.controls = new OrbitControls(this.camera, this.renderer.domElement)
    this.controls.enableDamping = true
    this.controls.dampingFactor = 0.065
    this.controls.minDistance = 180
    this.controls.maxDistance = 1900
    this.controls.enablePan = true
    this.controls.autoRotate = this.motion
    this.controls.autoRotateSpeed = 0.32
    this.controls.target.set(0, 0, 0)
    this.scene.add(this.root)
    this.root.add(this.shell, this.content)
    this.makeShell()
    const stars = []
    for (let i = 0; i < 420; i++) {
      const h = fract(i * 0.61803398875)
      stars.push(Math.cos(i * 2.4) * (550 + 470 * h), (fract(i * 0.754877) - 0.5) * 850, Math.sin(i * 2.4) * (550 + 470 * h))
    }
    const starsGeo = new THREE.BufferGeometry()
    starsGeo.setAttribute('position', new THREE.Float32BufferAttribute(stars, 3))
    this.decorations = new THREE.Points(starsGeo, new THREE.PointsMaterial({ color: '#728bba', size: 1.1, transparent: true, opacity: 0.36, depthWrite: false }))
    this.scene.add(this.decorations)
    this.ring = new THREE.Mesh(new THREE.TorusGeometry(9, 0.5, 6, 48), new THREE.MeshBasicMaterial({ color: '#cefff4', transparent: true, opacity: 0.85, depthTest: false }))
    this.ring.visible = false
    this.root.add(this.ring)
    this.ray.params.Points = { threshold: 4 }
    this.computePositions()
    this.observer = new ResizeObserver(() => this.resize())
    this.observer.observe(host)
    this.resize()
    this.renderer.domElement.addEventListener('pointerdown', this.onDown)
    this.renderer.domElement.addEventListener('pointerup', this.onUp)
    this.renderer.domElement.addEventListener('pointermove', this.onMove)
    this.renderer.domElement.addEventListener('pointerleave', this.onLeave)
    this.renderer.domElement.addEventListener('webglcontextlost', this.onContextLost)
    document.addEventListener('visibilitychange', this.onVisibility)
    this.frame = requestAnimationFrame(this.animate)
  }

  private makeShell() {
    const points: number[] = []
    for (let side of [-1, 1]) {
      for (let i = 0; i < 3400; i++) {
        const p = brainPoint(fract(i * 0.61803398875), (i + 0.5) / 3400, side)
        points.push(p.x, p.y, p.z)
      }
    }
    const geo = new THREE.BufferGeometry()
    geo.setAttribute('position', new THREE.Float32BufferAttribute(points, 3))
    this.shell.add(new THREE.Points(geo, new THREE.PointsMaterial({ color: '#348d99', size: 1.05, transparent: true, opacity: 0.4, depthWrite: false })))
    // Anatomical contour lines are visual scaffolding, never graph edges.
    const contours: number[] = []
    for (const side of [-1, 1]) {
      for (let row = 1; row < 18; row++) {
        let previous: THREE.Vector3 | null = null
        for (let j = 0; j <= 150; j++) {
          const u = j / 150
          const v = row / 18 + 0.012 * Math.sin(u * Math.PI * 12 + row)
          const p = brainPoint(u, v, side)
          if (previous) contours.push(previous.x, previous.y, previous.z, p.x, p.y, p.z)
          previous = p
        }
      }
    }
    const lines = new THREE.BufferGeometry()
    lines.setAttribute('position', new THREE.Float32BufferAttribute(contours, 3))
    this.shell.add(new THREE.LineSegments(lines, new THREE.LineBasicMaterial({ color: '#386c88', transparent: true, opacity: 0.19, depthWrite: false })))
  }

  private computePositions() {
    const modules = this.graph.nodes.filter(n => n.kind === 'module')
    const groupOrder = ['平台与系统', '报价', 'CRM', '进销存', 'MES', 'SRM目标功能', '待核对']
    const anchors: Record<string, [number, number, number]> = {
      '平台与系统': [-97, 90, -30], '报价': [-135, 25, 72], CRM: [-115, -68, 22],
      '进销存': [115, -40, 62], MES: [100, 78, -8], 'SRM目标功能': [-47, -30, 125], '待核对': [45, -108, -55],
    }
    for (const module of modules) {
      const peers = modules.filter(n => n.group === module.group)
      const i = peers.findIndex(n => n.id === module.id)
      const a = (i / Math.max(peers.length, 1)) * Math.PI * 2
      const anchor = anchors[module.group] || [0, 0, 0]
      const g = groupOrder.indexOf(module.group)
      const cluster = new THREE.Vector3(Math.cos(g * Math.PI * 2 / 7) * 195, Math.sin(g * Math.PI * 2 / 7) * 155, Math.sin(g * 2.2) * 65)
      const center = this.mode === 'brain' ? new THREE.Vector3(...anchor) : cluster
      const radius = peers.length > 1 ? (this.mode === 'brain' ? 42 : 48) : 0
      this.positions.set(module.id, center.add(new THREE.Vector3(Math.cos(a) * radius, Math.sin(a) * radius * 0.9, Math.sin(a * 1.5) * 25)))
    }
    for (const node of this.graph.nodes) {
      if (node.kind === 'module') continue
      const h = hash(node.id)
      const base = this.positions.get('module:' + node.module) || new THREE.Vector3()
      const direction = new THREE.Vector3(Math.cos(h * Math.PI * 2), (fract(h * 13.7) - 0.5) * 2, Math.sin(h * Math.PI * 2)).normalize()
      const radius = (node.kind === 'function' ? 23 : 30) + fract(h * 43.9) * (this.mode === 'brain' ? 49 : 32)
      const p = base.clone().add(direction.multiplyScalar(radius))
      if (this.mode === 'brain') {
        // Keep actual entities within the two anatomical lobes.
        const side = p.x < 0 ? -1 : 1
        const d = new THREE.Vector3((p.x - side * 105) / 110, (p.y - 10) / 150, p.z / 137)
        if (d.length() > 0.98) {
          d.normalize().multiplyScalar(0.97)
          p.set(side * 105 + d.x * 110, 10 + d.y * 150, d.z * 137)
        }
      }
      this.positions.set(node.id, p)
    }
  }

  update(nodes: AtlasNode[], selected: string, neighbors: Set<string>, mode: 'brain' | 'clusters') {
    if (mode !== this.mode) { this.mode = mode; this.computePositions(); this.reset() }
    this.selected = selected
    this.neighbors = neighbors
    this.shell.visible = mode === 'brain'
    this.clearGroup(this.content)
    this.visibleNodes = nodes
    const ids = new Set(nodes.map(n => n.id))
    const positions: number[] = [], colors: number[] = [], sizes: number[] = [], heat: number[] = []
    for (const node of nodes) {
      const p = this.positions.get(node.id)!
      positions.push(p.x, p.y, p.z)
      const color = new THREE.Color(colorFor(node))
      if (selected && node.id !== selected && !neighbors.has(node.id)) color.multiplyScalar(0.22)
      colors.push(color.r, color.g, color.b)
      sizes.push(node.kind === 'module' ? 15 : node.kind === 'card' ? 13 : node.kind === 'function' ? 6.5 : 4.5)
      heat.push(this.activity.has(node.id) ? 1 : 0)
    }
    const geo = new THREE.BufferGeometry()
    geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
    geo.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3))
    geo.setAttribute('size', new THREE.Float32BufferAttribute(sizes, 1))
    geo.setAttribute('heat', new THREE.Float32BufferAttribute(heat, 1))
    const material = new THREE.ShaderMaterial({
      uniforms: { pointTexture: { value: this.texture }, scale: { value: 390 }, clock: { value: 0 } },
      vertexShader: `attribute float size; attribute float heat; varying vec3 vColor; varying float vHeat; uniform float scale; uniform float clock;
        void main() { vColor = color; vHeat = heat; vec4 mv = modelViewMatrix * vec4(position, 1.0);
          gl_PointSize = clamp(size * (1.0 + heat * (1.8 + .5 * sin(clock))) * (scale / -mv.z), 2.0, 50.0); gl_Position = projectionMatrix * mv; }`,
      fragmentShader: `uniform sampler2D pointTexture; varying vec3 vColor; varying float vHeat;
        void main() { vec4 t = texture2D(pointTexture, gl_PointCoord); if(t.a < .03) discard;
          gl_FragColor = vec4(mix(vColor * 1.4, vec3(1.0, .8, .4), vHeat), t.a); }`,
      transparent: true, vertexColors: true, blending: THREE.AdditiveBlending, depthWrite: false,
    })
    this.nodeCloud = new THREE.Points(geo, material)
    this.content.add(this.nodeCloud)
    const dim: number[] = [], bright: number[] = [], planned: number[] = []
    for (const edge of this.graph.edges) {
      if (!ids.has(edge.source) || !ids.has(edge.target)) continue
      const connected = selected && (edge.source === selected || edge.target === selected)
      if (selected && !connected && edge.kind !== 'module_relation') continue
      const from = this.positions.get(edge.source)!, to = this.positions.get(edge.target)!
      const middle = from.clone().add(to).multiplyScalar(0.5)
      if (edge.kind === 'module_relation') middle.z += 28
      const curve = new THREE.QuadraticBezierCurve3(from, middle, to)
      const dest = connected ? bright : edge.status === 'planned' ? planned : dim
      const samples = curve.getPoints(edge.kind === 'module_relation' ? 15 : 2)
      for (let i = 1; i < samples.length; i++) dest.push(...samples[i - 1].toArray(), ...samples[i].toArray())
    }
    for (const [vertices, color, opacity] of [[dim, '#4c969e', selected ? 0.11 : 0.15], [bright, '#8dffe2', 0.78], [planned, '#bb89ec', 0.32]] as [number[], string, number][]) {
      const g = new THREE.BufferGeometry()
      g.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3))
      this.content.add(new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color, transparent: true, opacity, depthWrite: false, blending: THREE.AdditiveBlending })))
    }
    this.ring.visible = Boolean(selected && ids.has(selected))
    if (this.ring.visible) this.ring.position.copy(this.positions.get(selected)!)
    this.lastLabels = 0
  }

  setMotion(value: boolean) { this.motion = value; this.controls.autoRotate = value }
  highlightActivity(ids: Set<string>) {
    this.activity = ids
    if (!this.nodeCloud) return
    const attribute = this.nodeCloud.geometry.getAttribute('heat') as THREE.BufferAttribute
    this.visibleNodes.forEach((node, index) => attribute.setX(index, ids.has(node.id) ? 1 : 0))
    attribute.needsUpdate = true
  }
  focus(id: string) {
    const target = this.positions.get(id)
    if (!target) return
    this.transition = { from: this.controls.target.clone(), to: target.clone().multiplyScalar(0.42), time: performance.now() }
  }
  reset() {
    const extent = (this.mode === 'brain' ? 230 : 320) * this.fitScale
    const fit = extent / (Math.tan(THREE.MathUtils.degToRad(this.camera.fov / 2)) * Math.min(this.camera.aspect, 1))
    this.camera.position.set(285, 135, 640).normalize().multiplyScalar(Math.max(710 * this.fitScale, fit))
    this.controls.target.set(0, 0, 0)
    this.transition = null
  }
  zoom(factor: number) {
    const direction = this.camera.position.clone().sub(this.controls.target)
    direction.multiplyScalar(factor)
    if (direction.length() >= 180 && direction.length() <= 1900) this.camera.position.copy(this.controls.target).add(direction)
  }
  private resize() {
    const width = this.host.clientWidth, height = this.host.clientHeight
    this.renderer.setSize(width, height)
    this.camera.aspect = width / Math.max(height, 1)
    this.camera.updateProjectionMatrix()
    this.reset()
  }
  private pick(event: PointerEvent) {
    if (!this.nodeCloud) return null
    const rect = this.renderer.domElement.getBoundingClientRect()
    this.pointer.set(((event.clientX - rect.left) / rect.width) * 2 - 1, -((event.clientY - rect.top) / rect.height) * 2 + 1)
    this.ray.setFromCamera(this.pointer, this.camera)
    const hits = this.ray.intersectObject(this.nodeCloud)
    return hits.length ? this.visibleNodes[hits[0].index!] : null
  }
  private onDown = (e: PointerEvent) => { this.down = { x: e.clientX, y: e.clientY } }
  private onUp = (e: PointerEvent) => {
    if (Math.hypot(e.clientX - this.down.x, e.clientY - this.down.y) < 5) {
      const node = this.pick(e)
      if (node) this.events.select(node.id)
    }
  }
  private onMove = (e: PointerEvent) => {
    if (e.buttons) { this.events.hover(null, 0, 0); return }
    const node = this.pick(e)
    this.renderer.domElement.style.cursor = node ? 'pointer' : 'grab'
    const rect = this.host.getBoundingClientRect()
    this.events.hover(node, e.clientX - rect.left, e.clientY - rect.top)
  }
  private onLeave = () => this.events.hover(null, 0, 0)
  private onVisibility = () => { this.pageVisible = !document.hidden }
  private onContextLost = (event: Event) => { event.preventDefault(); this.events.failed() }
  private animate = (now: number) => {
    if (this.disposed) return
    this.frame = requestAnimationFrame(this.animate)
    if (!this.pageVisible || now - this.last < 30) return
    this.last = now
    if (this.transition) {
      const progress = Math.min((now - this.transition.time) / (this.motion ? 650 : 1), 1)
      this.controls.target.lerpVectors(this.transition.from, this.transition.to, 1 - Math.pow(1 - progress, 3))
      if (progress === 1) this.transition = null
    }
    this.controls.update()
    if (this.nodeCloud) (this.nodeCloud.material as THREE.ShaderMaterial).uniforms.clock.value = this.motion ? now / 280 : 0
    this.ring.quaternion.copy(this.camera.quaternion)
    this.ring.scale.setScalar(this.motion ? 1 + Math.sin(now / 650) * 0.12 : 1)
    this.renderer.render(this.scene, this.camera)
    if (now - this.lastLabels > 100) {
      this.lastLabels = now
      const labels: Label[] = []
      const width = this.host.clientWidth, height = this.host.clientHeight
      for (const node of this.visibleNodes) {
        if (node.kind !== 'module' && node.id !== this.selected) continue
        if (this.selected && node.id !== this.selected && !this.neighbors.has(node.id)) continue
        const p = this.positions.get(node.id)!.clone().project(this.camera)
        if (p.z < -1 || p.z > 1) continue
        const x = (p.x * 0.5 + 0.5) * width, y = (-p.y * 0.5 + 0.5) * height
        if (x < 10 || x > width - 20 || y < 10 || y > height - 20) continue
        if (node.id !== this.selected && labels.some(l => Math.abs(l.x - x) < 115 && Math.abs(l.y - y) < 30)) continue
        labels.push({ id: node.id, text: node.label.replace('（方案）', ''), color: colorFor(node), x, y, active: node.id === this.selected })
      }
      this.events.labels(labels)
    }
  }
  private clearGroup(group: THREE.Group) {
    for (const object of [...group.children]) {
      group.remove(object)
      const drawable = object as THREE.Mesh
      drawable.geometry?.dispose()
      const materials = Array.isArray(drawable.material) ? drawable.material : [drawable.material]
      for (const material of materials) material?.dispose()
    }
  }
  dispose() {
    this.disposed = true
    cancelAnimationFrame(this.frame)
    this.observer.disconnect()
    this.controls.dispose()
    this.renderer.domElement.removeEventListener('pointerdown', this.onDown)
    this.renderer.domElement.removeEventListener('pointerup', this.onUp)
    this.renderer.domElement.removeEventListener('pointermove', this.onMove)
    this.renderer.domElement.removeEventListener('pointerleave', this.onLeave)
    this.renderer.domElement.removeEventListener('webglcontextlost', this.onContextLost)
    document.removeEventListener('visibilitychange', this.onVisibility)
    this.clearGroup(this.content)
    this.clearGroup(this.shell)
    this.decorations.geometry.dispose()
    ;(this.decorations.material as THREE.Material).dispose()
    this.ring.geometry.dispose()
    ;(this.ring.material as THREE.Material).dispose()
    this.texture.dispose()
    this.renderer.dispose()
    this.renderer.domElement.remove()
  }
}
