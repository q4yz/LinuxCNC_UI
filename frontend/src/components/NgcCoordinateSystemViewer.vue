<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { storeToRefs } from 'pinia'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { useMachineStore } from '../stores/machine'
import { useBaseThreadStore } from '../stores/baseThread'
import { SystemState, useMachineStore as useStateFacade } from '../stores/stateFacade'
import { filesFacade } from '../facades/filesFacade'
import { WORK_COORDINATE_SYSTEMS } from '../config/gcodes'
import { parseGcodeToolpath, workMoves } from '../parsers/gcodeParser'
import { programRelativePath } from '../composables/useLoadedProgram'
import { heightShade } from '../helpers/toolpathShading'
import { NO_PRINTED_LINE, nextPrintedLine, type PrintedLine } from '../helpers/printedLine'
import { formatSpeed } from '../entities/common/Unit'
import { useSpeedUnit } from '../settings/definitions/units'
import type { ParsedSegment } from '../parsers/gcodeParser'
import { MacroButton } from '../ui'
import { macroButtons } from '../settings/definitions/machine'
import { useRenderQuality } from '../composables/useRenderQuality'
import { useViewerGridSetting } from '../composables/useViewerGridSetting'
import { machineModelsFacade } from '../facades/machineModelsFacade'
import { MachineBody, bodyLights } from '../helpers/machineBody'
import { machineParts } from '../settings/definitions/viewer'


// --- Interfaces & Types ---
interface MachineLimits {
  xMin: number
  xMax: number
  yMin: number
  yMax: number
}

interface ToolpathMeta {
  filename: string
  moves: number
}

type CameraMode = 'default' | 'top' | 'front' | 'side' | 'free'

const MAX_JOG_SPEED = 3.3

const activeKeyBindings = computed<Record<string, { axis: number; direction: number }>>(() => {
  const mode = cameraMode.value

  if (mode === 'front') {
    // XZ Plane: Visual Left/Right = X, Visual Up/Down = Z. Depth = Y.
    return {
      ArrowLeft:  { axis: 0, direction: -1 },
      ArrowRight: { axis: 0, direction: +1 },
      ArrowUp:    { axis: 2, direction: +1 },
      ArrowDown:  { axis: 2, direction: -1 },
      Numpad4:    { axis: 0, direction: -1 },
      Numpad6:    { axis: 0, direction: +1 },
      Numpad8:    { axis: 2, direction: +1 },
      Numpad2:    { axis: 2, direction: -1 },

      PageUp:     { axis: 1, direction: -1 }, // Move towards camera
      PageDown:   { axis: 1, direction: +1 }, // Move away from camera
      Numpad9:    { axis: 1, direction: -1 },
      Numpad3:    { axis: 1, direction: +1 },
    }
  }

  if (mode === 'side') {
    // YZ Plane: Visual Left/Right = Y, Visual Up/Down = Z. Depth = X.
    return {
      ArrowLeft:  { axis: 1, direction: -1 },
      ArrowRight: { axis: 1, direction: +1 },
      ArrowUp:    { axis: 2, direction: +1 },
      ArrowDown:  { axis: 2, direction: -1 },
      Numpad4:    { axis: 1, direction: -1 },
      Numpad6:    { axis: 1, direction: +1 },
      Numpad8:    { axis: 2, direction: +1 },
      Numpad2:    { axis: 2, direction: -1 },

      PageUp:     { axis: 0, direction: +1 }, // Move towards camera
      PageDown:   { axis: 0, direction: -1 }, // Move away from camera
      Numpad9:    { axis: 0, direction: +1 },
      Numpad3:    { axis: 0, direction: -1 },
    }
  }

  // Default / Free / Top (XY Plane)
  // Visual Left/Right = X, Visual Up/Down = Y. Depth = Z.
  return {
    ArrowLeft:  { axis: 0, direction: -1 },
    ArrowRight: { axis: 0, direction: +1 },
    ArrowUp:    { axis: 1, direction: +1 },
    ArrowDown:  { axis: 1, direction: -1 },
    Numpad4:    { axis: 0, direction: -1 },
    Numpad6:    { axis: 0, direction: +1 },
    Numpad8:    { axis: 1, direction: +1 },
    Numpad2:    { axis: 1, direction: -1 },

    PageUp:     { axis: 2, direction: +1 }, // Move towards camera (Z up)
    PageDown:   { axis: 2, direction: -1 }, // Move away from camera (Z down)
    Numpad9:    { axis: 2, direction: +1 },
    Numpad3:    { axis: 2, direction: -1 },
  }
})

const SCROLL_KEYS = new Set([
  'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight',
  'PageUp', 'PageDown', 'Space', 'Home', 'End',
  'Numpad8', 'Numpad2', 'Numpad4', 'Numpad6', 'Numpad9', 'Numpad3',
])

// --- Props ---
const props = withDefaults(
    defineProps<{
      applyWorkingOffset?: boolean
      // Whether this viewer is the one currently on screen. A single
      // instance is shared (via Teleport, see App.vue) between the
      // Dashboard and Jogging views instead of each view owning its
      // own WebGL context — ``active`` lets the RAF render loop pause
      // while the instance is parked off-route rather than tearing
      // down and rebuilding the whole Three.js scene on every nav
      // click. Defaults to ``true`` so any other/standalone usage
      // behaves exactly as before.
      active?: boolean
    }>(),
    { applyWorkingOffset: true, active: true }
)

const store = useMachineStore()
const baseThreadStore = useBaseThreadStore()
const { progress: baseThreadProgress, axes: baseThreadAxes } = storeToRefs(baseThreadStore)

const COLOR_CUT_R = 0xf4 / 255
const COLOR_CUT_G = 0x72 / 255
const COLOR_CUT_B = 0xb6 / 255
const COLOR_PENDING_R = 0x60 / 255
const COLOR_PENDING_G = 0xa5 / 255
const COLOR_PENDING_B = 0xfa / 255

// Depth cues for the toolpath lines (one flat colour hid which line is
// in front): each vertex is shaded by its height in the program (lower
// layers darker), and the scene's fog — used by the toolpath material
// only — fades lines away from the camera towards the background.
const FOG_FAR_FADE = 0.5        // how much the farthest line fades (0 none, 1 gone)
const BACKGROUND = '#1f2937'

// The "Printed only" checkbox under the view buttons: only the part of
// the program that already ran, else everything (pending and printed).
const PRINTED_ONLY_KEY = 'ngcViewer.printedOnly'
// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const readPrintedOnly = (): boolean => {
  try { return localStorage.getItem(PRINTED_ONLY_KEY) === '1' } catch { return false }
}
const printedOnly = ref(readPrintedOnly())
watch(printedOnly, (on) => {
  try { localStorage.setItem(PRINTED_ONLY_KEY, on ? '1' : '0') } catch { /* private mode */ }
  if (lastLoadedFilename) redrawToolpath()
})

// The "Machine" checkbox (only with parts in Settings > 3D machine model):
// the machine's own parts, moving with the axes. Per browser: a weak tablet
// may leave them out.
const SHOW_MACHINE_KEY = 'ngcViewer.showMachine'
// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
const readShowMachine = (): boolean => {
  try { return localStorage.getItem(SHOW_MACHINE_KEY) !== '0' } catch { return true }
}
const showMachine = ref(readShowMachine())
watch(showMachine, (on) => {
  try { localStorage.setItem(SHOW_MACHINE_KEY, on ? '1' : '0') } catch { /* private mode */ }
})
const hasMachineParts = computed(() => (machineParts.value ?? []).some((part) => part.visible))
const shownParts = computed(() => (showMachine.value ? machineParts.value ?? [] : []))

// The printed (pink) part: only forward while a program runs — LinuxCNC's
// motion_line reads 0 during M-codes, waits and sub-programs, which
// flipped the whole toolpath blue and back (helpers/printedLine.ts).
const printed = ref<PrintedLine>(NO_PRINTED_LINE)
watch(baseThreadProgress, (p) => {
  if (!p) return
  printed.value = nextPrintedLine(printed.value, {
    file: p.file, motionLine: p.motionLine, totalLines: p.totalLines, interpState: p.interpState,
  })
}, { immediate: true })
const motionLine = computed<number>(() => (printed.value.line > 0 ? printed.value.line : -1))

const container = ref<HTMLDivElement | null>(null)

// --- Three.js Instances ---
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let renderer: THREE.WebGLRenderer | null = null
let controls: OrbitControls | null = null
let toolheadGroup: THREE.Group | null = null
let toolheadMesh: THREE.Mesh | null = null
let limitsGroup: THREE.Group | null = null
// What lies on the bed: toolpath, grid, origins. Moves with the part that
// carries the print; stays put without one.
let workGroup: THREE.Group | null = null
let machineBody: MachineBody | null = null
let bodyFramed = false
let gridMesh: THREE.LineSegments | null = null
let toolpathLine: THREE.LineSegments | null = null
let wcsMarkerGroup: THREE.Group | null = null
let animationFrameId: number = 0
let resizeObserver: ResizeObserver | null = null

// Render-on-demand: the WebGL canvas is only redrawn when something
// actually changed (camera moved/damping settling, toolhead moved,
// toolpath/limits rebuilt, a camera-mode tween in flight, or a
// resize) instead of unconditionally every animation frame. This is
// the standard Three.js "render on demand" pattern — see
// OrbitControls' own docs — and it is the single biggest win on a
// GPU-less target: most of the time this viewer is on screen,
// nothing is moving, so the RAF loop below does almost no work.
let needsRender = true
// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
function requestRender(): void {
  needsRender = true
}

const { quality: renderQuality, rendererOptions, pixelRatioFor, renderScaleFor } = useRenderQuality()
const { showGrid } = useViewerGridSetting()

const machineLimits = ref<MachineLimits | null>(null)
const toolpathMeta = ref<ToolpathMeta>({ filename: '', moves: 0 })

let lastLoadedFilename = ''
const parsedCache = new Map<string, ParsedSegment[]>()

// --- Coordinate-system helpers ---
// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const formatOffset = (axis: number[] | null | undefined): string => {
  if (!Array.isArray(axis) || axis.length < 3) return '0,0,0'
  // @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
  const fmt = (n: number) => (Number.isFinite(n) ? n.toFixed(2) : '0')
  return `${fmt(axis[0])},${fmt(axis[1])},${fmt(axis[2])}`
}

const activeWcsIdx = computed<number>(() => {
  const n = Number(store.status.g5xIndex)
  if (!Number.isFinite(n) || n < 1 || n > 9) return 1
  return Math.floor(n)
})

const activeWcsName = computed(() => {
  const sys = WORK_COORDINATE_SYSTEMS.find((s) => s.index === activeWcsIdx.value)
  return sys ? sys.name : 'G54'
})

const activeWcsOffset = computed<[number, number, number]>(() => {
  const t = store.status.g5xOffset
  if (!Array.isArray(t)) return [0, 0, 0]
  return [Number(t[0]) || 0, Number(t[1]) || 0, Number(t[2]) || 0]
})

const liveG92 = computed<[number, number, number]>(() => {
  const t = store.status.g92Offset
  if (!Array.isArray(t)) return [0, 0, 0]
  return [Number(t[0]) || 0, Number(t[1]) || 0, Number(t[2]) || 0]
})

// --- Custom macro buttons (viewer.1 / viewer.2 / viewer.3) ---
//
// Same ``machine.macro_buttons`` UI setting as ``DroPanel.vue``; the
// slot id disambiguates the DRO rows from the viewer's three slots.
// ``MacroButton`` enforces the visibility contract (missing / disabled
// / empty rows render nothing) so we just hand the descriptor down.
const buttonsBySlot = computed(() => macroButtons.bySlot)

// --- Camera-mode & jog state ---
const { defaultJogVelocity } = storeToRefs(store)
const cameraMode = ref<CameraMode>('default')
const isFocused = ref(false)
const sliderPos = ref(2)
const sliderTouched = ref(false)
const activeJogAxes = ref<Set<number>>(new Set())
const keysHeldForJog = ref<Set<string>>(new Set())

watch(defaultJogVelocity, (velocity) => {
  if (sliderTouched.value || !Number.isFinite(velocity) || velocity <= 0) return
  sliderPos.value = Math.min(MAX_JOG_SPEED, Math.max(-1, Math.log10(velocity)))
}, { immediate: true })

const jogSpeed = computed(() => Math.pow(10, sliderPos.value))  // mm/s
// shown in the chosen unit (Settings → Machine → Speed unit)
const speedUnit = useSpeedUnit()

const isPlanarView = computed(() =>
  cameraMode.value === 'top' ||
  cameraMode.value === 'front' ||
  cameraMode.value === 'side',
)

const cameraModes: ReadonlyArray<{ id: CameraMode; label: string }> = [
  { id: 'default', label: 'Default' },
  { id: 'top',     label: 'Top' },
  { id: 'front',   label: 'Front' },
  { id: 'side',    label: 'Side' },
  { id: 'free',    label: 'Free' },
]

interface JogPadBinding {
  edge: 'top' | 'bottom' | 'left' | 'right'
  glyph: string
  label: string
  axis: number
  direction: number
}

const jogPadBindings = computed<JogPadBinding[]>(() => {
  switch (cameraMode.value) {
    case 'top':
      return [
        { edge: 'top',    glyph: '▲', label: 'Y+', axis: 1, direction: +1 },
        { edge: 'left',   glyph: '◀', label: 'X-', axis: 0, direction: -1 },
        { edge: 'right',  glyph: '▶', label: 'X+', axis: 0, direction: +1 },
        { edge: 'bottom', glyph: '▼', label: 'Y-', axis: 1, direction: -1 },
      ]
    case 'front':
      return [
        { edge: 'top',    glyph: '▲', label: 'Z+', axis: 2, direction: +1 },
        { edge: 'left',   glyph: '◀', label: 'X-', axis: 0, direction: -1 },
        { edge: 'right',  glyph: '▶', label: 'X+', axis: 0, direction: +1 },
        { edge: 'bottom', glyph: '▼', label: 'Z-', axis: 2, direction: -1 },
      ]
    case 'side':
      return [
        { edge: 'top',    glyph: '▲', label: 'Z+', axis: 2, direction: +1 },
        { edge: 'left',   glyph: '◀', label: 'Y-', axis: 1, direction: -1 },
        { edge: 'right',  glyph: '▶', label: 'Y+', axis: 1, direction: +1 },
        { edge: 'bottom', glyph: '▼', label: 'Z-', axis: 2, direction: -1 },
      ]
    default:
      return []
  }
})

interface CameraTween {
  startTime: number
  duration: number
  fromPos: THREE.Vector3
  toPos: THREE.Vector3
  fromTarget: THREE.Vector3
  toTarget: THREE.Vector3
}
let cameraTween: CameraTween | null = null

onMounted(async () => {
  initThreeJS()
  setupWatchers()
  if (props.active) animate()

  if (typeof store.status.file === 'string' && store.status.file.length > 0) {
    await loadProgramToolpath(store.status.file)
  }

  window.addEventListener('keydown', handleKeyDown)
  window.addEventListener('keyup', handleKeyUp)
  window.addEventListener('blur', handleWindowBlur)

})

onBeforeUnmount(() => {
  if (animationFrameId) cancelAnimationFrame(animationFrameId)
  if (resizeObserver && container.value) resizeObserver.unobserve(container.value)
  if (renderer) renderer.dispose()
  machineBody?.dispose()
  machineBody = null

  if (scene) {
    scene.traverse((object: THREE.Object3D) => {
      const mesh = object as THREE.Mesh
      if (!mesh.isMesh && !(object instanceof THREE.Line) && !(object instanceof THREE.LineSegments)) return
      if (mesh.geometry) mesh.geometry.dispose()
      if (mesh.material) {
        if (Array.isArray(mesh.material)) mesh.material.forEach(cleanMaterial)
        else cleanMaterial(mesh.material)
      }
    })
  }

  if (controls) {
    controls.removeEventListener('change', requestRender)
    controls.dispose()
  }

  cameraTween = null
  window.removeEventListener('keydown', handleKeyDown)
  window.removeEventListener('keyup', handleKeyUp)
  window.removeEventListener('blur', handleWindowBlur)
  isFocused.value = false
  stopAllJogging()
})

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const cleanMaterial = (material: THREE.Material) => {
  material.dispose()
  for (const key of Object.keys(material)) {
    const value = (material as unknown as Record<string, unknown>)[key]
    if (value && typeof value === 'object' && 'minFilter' in value && 'dispose' in value) {
      (value as unknown as { dispose: () => void }).dispose()
    }
  }
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const initThreeJS = () => {
  if (!container.value) return
  // DIAGNOSTIC: WebGL context creation is the single most expensive
  // one-time operation this component does. This must log exactly
  // ONCE for the lifetime of the shared instance (see App.vue) — if
  // it logs again later, the viewer is being torn down and rebuilt
  // somewhere it shouldn't be, instead of just parked/reactivated.
  console.log('[NgcViewer] initThreeJS() — creating WebGL renderer + scene')

  const width = container.value.clientWidth
  const height = container.value.clientHeight

  scene = new THREE.Scene()
  scene.background = new THREE.Color(BACKGROUND)
  // near / far follow the camera every frame (updateFog)
  scene.fog = new THREE.Fog(BACKGROUND, 1, 1000)

  const cncSpace = new THREE.Group()
  cncSpace.rotation.x = -Math.PI / 2
  scene.add(cncSpace, ...bodyLights())
  workGroup = new THREE.Group()
  machineBody = new MachineBody(machineModelsFacade.load, onBodyChanged)
  cncSpace.add(workGroup, machineBody.group)

  const initialFrame = cameraFrameFor(cameraMode.value, cameraDistance.value)

  camera = new THREE.PerspectiveCamera(45, width / height, 1, 10000)
  camera.position.set(200, 200, 200)
  camera.lookAt(0, 0, 0)

  renderer = new THREE.WebGLRenderer(rendererOptions())
  // ``false`` keeps the canvas's on-screen box at the container's full
  // size (enforced below via inline style, since Three.js only writes
  // that style itself when this flag is left true) while the drawing
  // buffer beneath it shrinks by renderScaleFor() — this viewer fills
  // most of the screen, so a weak GPU's fill-rate cost (which scales
  // with on-screen pixel count, not scene complexity) is the thing
  // this saves; see useRenderQuality.ts.
  renderer.setSize(width * renderScaleFor(), height * renderScaleFor(), false)
  renderer.setPixelRatio(pixelRatioFor(window.devicePixelRatio))
  renderer.domElement.style.width = '100%'
  renderer.domElement.style.height = '100%'
  renderer.domElement.style.display = 'block'
  container.value.appendChild(renderer.domElement)

  controls = new OrbitControls(camera, renderer.domElement)
  controls.enableDamping = true
  // Damping keeps animating the camera for a bit after the operator
  // releases the mouse/touch; ``change`` fires on every one of those
  // steps (and on every direct drag/zoom/pan), which is exactly the
  // signal the render-on-demand loop needs — but it also means a low
  // damping factor forces many extra renders in the tail of every
  // gesture just to settle an already-imperceptible glide. This
  // viewer's canvas fills most of the screen, so on a GPU-less Pi
  // that's real cost for no visible benefit; 0.2 stops the glide in a
  // fraction of a second instead of 2-3s while still feeling like
  // damping rather than an abrupt snap.
  controls.dampingFactor = 0.2
  controls.addEventListener('change', requestRender)

  controls.enableRotate = initialFrame.enableRotate

  // Three.js OrbitControls hardcodes ``touch-action: none`` on the
  // canvas in its constructor to swallow page scroll. Override it
  // here so vertical pan reaches the page scroller in every mode
  // that doesn't need the full touch surface. ``Free`` mode
  // re-applies ``none`` via ``setCameraMode`` so OrbitControls
  // owns single-finger rotation. ``touch-action`` is not
  // inherited, so writing it on a parent element wouldn't help —
  // it has to go on the canvas itself.
  renderer.domElement.style.touchAction = 'pan-y'

  const axesHelper = new THREE.AxesHelper(100)
  workGroup.add(axesHelper)

  toolheadGroup = new THREE.Group()
  const geometry = new THREE.ConeGeometry(5, 20, 16)
  geometry.rotateX(-Math.PI / 2)
  geometry.translate(0, 0, 10)

  const material = new THREE.MeshBasicMaterial({
    fog: false,
    color: 0xef4444,
    wireframe: false,
    transparent: true,
    opacity: 0.8
  })

  toolheadMesh = new THREE.Mesh(geometry, material)
  toolheadGroup.add(toolheadMesh)
  cncSpace.add(toolheadGroup)

  updateToolheadPosition()

  limitsGroup = new THREE.Group()
  workGroup.add(limitsGroup)

  wcsMarkerGroup = new THREE.Group()
  workGroup.add(wcsMarkerGroup)

  resizeObserver = new ResizeObserver(entries => {
    if (!renderer || !camera) return
    for (const entry of entries) {
      const newWidth = entry.contentRect.width
      const newHeight = entry.contentRect.height
      renderer.setSize(newWidth * renderScaleFor(), newHeight * renderScaleFor(), false)
      camera.aspect = newWidth / newHeight
      camera.updateProjectionMatrix()
    }
    requestRender()
  })
  resizeObserver.observe(container.value)
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const updateToolheadPosition = () => {
  if (!toolheadGroup || !store.status.position) return
  const [x, y, z] = store.status.position
  // a part that carries the print takes the toolpath along, and the head
  // stands where it does on the machine: with a bed at -Z it stays at one
  // height, with the nozzle still on the print
  machineBody?.setPosition([x, y, z])
  const [dx, dy, dz] = machineBody?.printOffset() ?? [0, 0, 0]
  workGroup?.position.set(dx, dy, dz)
  toolheadGroup.position.set(x + dx, y + dy, z + dz)
  // DIAGNOSTIC: no dead-zone/throttle any more — this fires on every
  // position update the servo thread delivers (up to 10 Hz), exactly
  // as often as requestRender() gets called for it. console.count
  // aggregates in devtools instead of spamming one line per call —
  // watch how fast this climbs relative to the render() log below.
  console.count('[NgcViewer] updateToolheadPosition (position update)')
  requestRender()
}

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
function onBodyChanged(loaded: boolean): void {
  requestRender()
  // all models are there: step back so the whole machine is in the picture
  if (loaded && !bodyFramed && machineBody?.settled() && machineBody.bounds()) {
    bodyFramed = true
    setCameraMode(cameraMode.value)
  }
}

// @intent:INT-0112 The machine body: uploaded models that move by the axis directions the operator picks
const syncMachineBody = () => {
  // the models are only fetched once the viewer is on screen
  if (!machineBody || !props.active) return
  machineBody.setParts(shownParts.value)
  updateToolheadPosition()
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const setupWatchers = () => {
  watch([shownParts, () => props.active], syncMachineBody, { immediate: true })
  // Not `{ deep: true }` — ServoThreadState.patch() always reassigns
  // `position` as a whole new array on change (`[...delta.position]`),
  // never mutates it in place, so a shallow reference-change watch
  // already catches every real update without the cost of deep
  // traversal (negligible for 9 numbers, but pointless all the same).
  watch(() => store.status.position, updateToolheadPosition)
  watch(() => store.status.file, async (newFile) => {
    if (typeof newFile === 'string' && newFile.length > 0) {
      // a file loaded again may have been rewritten (a test print is
      // generated anew each time): read it, not the cached parse
      parsedCache.delete(programRelativePath(newFile))
      await loadProgramToolpath(newFile)
    } else clearToolpath()
  })
  watch(motionLine, (line) => {
    // DIAGNOSTIC: source-tagged so it's obvious which watcher asked
    // for the rebuild below, not just that one happened.
    console.log('[NgcViewer] motionLine watch fired ->', line)
    if (lastLoadedFilename) redrawToolpath()
  })
  watch(
      () => [store.status.g5xIndex, store.status.g5xOffset?.slice(0, 3), store.status.g92Offset?.slice(0, 3)],
      (val) => {
        // DIAGNOSTIC: this getter is only re-evaluated when
        // g5xIndex/g5xOffset/g92Offset are reassigned (Vue's
        // per-property dependency tracking) — normally only on an
        // actual WCS/offset change, since the backend only includes
        // a field in a telemetry delta when it's genuinely different.
        // BUT the getter itself builds a brand-new array every time
        // it runs (.slice() always copies), so if it ever DOES
        // re-evaluate without a real value change (any code path that
        // reassigns these fields to an unchanged value), Vue's
        // object-identity comparison can't tell — a new array is
        // never "equal" to the old one, so the callback fires
        // regardless. If this logs during a plain jog (no WCS change,
        // no program running), that mismatch is happening somewhere
        // and this is the confirmation, not just a suspicion.
        console.log('[NgcViewer] g5x/g92-offset watch fired ->', val)
        if (lastLoadedFilename) redrawToolpath()
      },
      { deep: true },
  )
  watch(() => axisLimits.value, setMachineLimits, { immediate: true })
}

const axisLimits = computed<MachineLimits | null>(() => {
  const axes = baseThreadAxes.value || {}
  const x = axes['x']
  const y = axes['y']
  if (!x || !y) return null
  const xMin = Number(x.minLimit)
  const xMax = Number(x.maxLimit)
  const yMin = Number(y.minLimit)
  const yMax = Number(y.maxLimit)
  if (!Number.isFinite(xMin) || !Number.isFinite(xMax)) return null
  if (!Number.isFinite(yMin) || !Number.isFinite(yMax)) return null
  if (xMax <= xMin || yMax <= yMin) return null
  return { xMin, xMax, yMin, yMax }
})

// ---------------------------------------------------------------------- //
// Camera view modes                                                       //
// ---------------------------------------------------------------------- //

const cameraDistance = computed<number>(() => {
  const lim = axisLimits.value
  if (!lim) return 600
  const span = Math.max(lim.xMax - lim.xMin, lim.yMax - lim.yMin)
  return Math.max(600, span * 1.4)
})

const cameraFrameFor = (mode: CameraMode, distance: number): {
  pos: THREE.Vector3
  up: THREE.Vector3
  enableRotate: boolean
} => {
  switch (mode) {
    case 'top':
      return {
        pos: new THREE.Vector3(0, distance, 0),
        up: new THREE.Vector3(0, 0, -1),
        enableRotate: false,
      }
    case 'front':
      // CNC +Y is depth. Camera at +distance looks back at -Z (CNC +Y).
      return {
        pos: new THREE.Vector3(0, 0, distance),
        up: new THREE.Vector3(0, 1, 0),
        enableRotate: false,
      }
    case 'side':
      // CNC +X is right. Camera at +distance looks back at -X (CNC -X).
      // This correctly puts +Y (CNC depth) to the right side of the screen.
      return {
        pos: new THREE.Vector3(distance, 0, 0),
        up: new THREE.Vector3(0, 1, 0),
        enableRotate: false,
      }
    case 'free':
      return {
        pos: new THREE.Vector3(200, 200, 200),
        up: new THREE.Vector3(0, 1, 0),
        enableRotate: true,
      }
    case 'default':
    default:
      return {
        pos: new THREE.Vector3(200, 200, 200),
        up: new THREE.Vector3(0, 1, 0),
        enableRotate: false,
      }
  }
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const easeInOutCubic = (t: number): number =>
  t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const setCameraMode = (mode: CameraMode) => {
  if (!camera || !controls) return
  cameraMode.value = mode
  const frame = cameraFrameFor(mode, cameraDistance.value)
  camera.up.copy(frame.up)
  controls.enableRotate = frame.enableRotate
  // Re-apply the touch-action override here too so ``Free`` mode
  // can flip the canvas back to OrbitControls' hardcoded ``none``
  // (single-finger rotates the camera) without re-instantiating
  // the controls. ``initThreeJS`` does the initial write so the
  // first paint already has the right value.
  if (renderer) {
    renderer.domElement.style.touchAction = mode === 'free' ? 'none' : 'pan-y'
  }
  const target = new THREE.Vector3(0, 0, 0)
  const body = machineBody?.bounds()?.getBoundingSphere(new THREE.Sphere())
  if (body) {
    // the whole machine, seen from the same direction (45 degree lens)
    target.copy(body.center)
    frame.pos.setLength(Math.max(frame.pos.length(), body.radius * 2.6)).add(target)
  }
  cameraTween = {
    startTime: performance.now(),
    duration: 400,
    fromPos: camera.position.clone(),
    toPos: frame.pos,
    fromTarget: controls.target.clone(),
    toTarget: target,
  }
  requestRender()
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const advanceCameraTween = () => {
  if (!cameraTween || !camera || !controls) return
  const elapsed = performance.now() - cameraTween.startTime
  const t = Math.min(1, elapsed / cameraTween.duration)
  const eased = easeInOutCubic(t)
  camera.position.lerpVectors(cameraTween.fromPos, cameraTween.toPos, eased)
  controls.target.lerpVectors(cameraTween.fromTarget, cameraTween.toTarget, eased)
  camera.lookAt(controls.target)
  if (t >= 1) {
    cameraTween = null
    controls.update()
  }
}

// ---------------------------------------------------------------------- //
// Jog controls (on-screen pad + keyboard hotkeys)                         //
// ---------------------------------------------------------------------- //

// No jogging from here while a program runs (or is paused) or the machine
// is busy (MDI, homing, a macro): the pad and the keys are locked.
const { systemState } = storeToRefs(useStateFacade())
const jogLocked = computed(() =>
  systemState.value === SystemState.RUNNING ||
  systemState.value === SystemState.PAUSED ||
  systemState.value === SystemState.BUSY)
watch(jogLocked, (locked) => { if (locked) stopAllJogging() })

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const jogStart = (axis: number, direction: number) => {
  if (jogLocked.value) return
  if (!isFocused.value && !jogPadBindings.value.some(b => b.axis === axis)) return
  const velocity = direction * jogSpeed.value
  activeJogAxes.value = new Set([...activeJogAxes.value, axis])
  void store.jogContinuous(axis, velocity)
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const jogStop = (axis: number) => {
  if (!activeJogAxes.value.has(axis)) return
  const next = new Set(activeJogAxes.value)
  next.delete(axis)
  activeJogAxes.value = next
  void store.jogStop(axis)
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const stopAllJogging = () => {
  const axes = Array.from(activeJogAxes.value)
  activeJogAxes.value = new Set()
  keysHeldForJog.value = new Set()
  for (const axis of axes) void store.jogStop(axis)
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const isTypingInField = (): boolean => {
  if (typeof document === 'undefined') return false
  const element = document.activeElement as HTMLElement
  if (!element) return false

  if (element.tagName === 'INPUT') {
    const type = (element as HTMLInputElement).type
    if (type === 'range' || type === 'checkbox' || type === 'radio') {
      return false
    }
    return true
  }

  return element.tagName === 'TEXTAREA' || element.isContentEditable
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const handleKeyDown = (event: KeyboardEvent) => {
  if (isTypingInField()) return
  if (!isFocused.value) return

  if (event.code === 'NumpadAdd' || event.key === '+') {
    event.preventDefault()
    sliderTouched.value = true
    sliderPos.value = Math.min(MAX_JOG_SPEED, sliderPos.value + 0.1)
    return
  }
  if (event.code === 'NumpadSubtract' || event.key === '-') {
    event.preventDefault()
    sliderTouched.value = true
    sliderPos.value = Math.max(-1, sliderPos.value - 0.1)
    return
  }

  if (SCROLL_KEYS.has(event.code)) event.preventDefault()
  if (event.repeat) return

  const binding = activeKeyBindings.value[event.code]
  if (!binding) return

  event.preventDefault()
  keysHeldForJog.value = new Set([...keysHeldForJog.value, event.code])
  jogStart(binding.axis, binding.direction)
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const handleKeyUp = (event: KeyboardEvent) => {
  if (!keysHeldForJog.value.has(event.code)) return
  const next = new Set(keysHeldForJog.value)
  next.delete(event.code)
  keysHeldForJog.value = next

  const binding = activeKeyBindings.value[event.code]
  if (!binding) return
  event.preventDefault()
  jogStop(binding.axis)
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const handleWindowBlur = () => stopAllJogging()

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const onFocusOut = (event: FocusEvent) => {
  const containerEl = container.value?.parentElement
  if (containerEl && !containerEl.contains(event.relatedTarget as Node | null)) {
    isFocused.value = false
    stopAllJogging()
  }
}

// ---------------------------------------------------------------------- //
// Machine limits box & Custom Rectangular Grid                           //
// ---------------------------------------------------------------------- //

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const setMachineLimits = (limits: MachineLimits | null) => {
  // DIAGNOSTIC: disposes and rebuilds the grid + outline geometry —
  // axis limits are entirely static machine config (fetched once,
  // see stores/baseThread.ts), so this should log exactly ONCE per
  // session. Repeated logs here mean the static-axes fix regressed
  // or something else is still feeding this a fresh object every tick.
  console.log('[NgcViewer] setMachineLimits() — grid/outline rebuilt', limits)
  machineLimits.value = limits
  requestRender()
  if (!limitsGroup) return

  while (limitsGroup.children.length) {
    const child = limitsGroup.children.pop() as THREE.Mesh | THREE.LineSegments
    if (child.geometry) child.geometry.dispose()
    if (child.material) {
      if (Array.isArray(child.material)) child.material.forEach((m: THREE.Material) => m.dispose())
      else child.material.dispose()
    }
  }
  gridMesh = null

  if (!limits) return

  const { xMin, xMax, yMin, yMax } = limits
  const OUTLINE_Z = 0.1
  const outlineGeom = new THREE.BufferGeometry()
  outlineGeom.setAttribute(
      'position',
      new THREE.Float32BufferAttribute([xMin, yMin, OUTLINE_Z, xMax, yMin, OUTLINE_Z, xMax, yMax, OUTLINE_Z, xMin, yMax, OUTLINE_Z], 3),
  )
  const outlineMat = new THREE.LineBasicMaterial({ color: 0xef4444, fog: false })
  const outline = new THREE.LineLoop(outlineGeom, outlineMat)
  limitsGroup.add(outline)

  const GRID_Z = 0.05
  const xSize = Math.max(xMax - xMin, 1)
  const ySize = Math.max(yMax - yMin, 1)
  const xDivisions = Math.max(1, Math.ceil(xSize / 10))
  const yDivisions = Math.max(1, Math.ceil(ySize / 10))
  const gridPoints: THREE.Vector3[] = []
  const stepX = xSize / xDivisions
  const stepY = ySize / yDivisions

  for (let i = 0; i <= xDivisions; i++) {
    const x = xMin + (i * stepX)
    gridPoints.push(new THREE.Vector3(x, yMin, GRID_Z))
    gridPoints.push(new THREE.Vector3(x, yMax, GRID_Z))
  }
  for (let j = 0; j <= yDivisions; j++) {
    const y = yMin + (j * stepY)
    gridPoints.push(new THREE.Vector3(xMin, y, GRID_Z))
    gridPoints.push(new THREE.Vector3(xMax, y, GRID_Z))
  }

  const gridGeometry = new THREE.BufferGeometry().setFromPoints(gridPoints)
  const gridMaterial = new THREE.LineBasicMaterial({ color: 0x334155, depthWrite: false, fog: false })
  const grid = new THREE.LineSegments(gridGeometry, gridMaterial)
  // Optional (Settings > 3D Viewer): the outline above stays visible
  // either way — this only hides the finer grid lines, both to give
  // an uncluttered view on request and to shave one more thing off
  // every frame's render on weak hardware.
  grid.visible = showGrid.value
  limitsGroup.add(grid)
  gridMesh = grid
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const loadProgramToolpath = async (filename: string) => {
  if (!scene || !filename) return
  // the path under nc_files/ (a test print is calibration/<name>.ngc):
  // the base name alone read a top-level file — or nothing
  const basename = programRelativePath(String(filename))
  if (!basename) return
  // DIAGNOSTIC: fires once per distinct loaded/switched program —
  // should never repeat for the same filename without an intervening
  // unload.
  console.log('[NgcViewer] loadProgramToolpath()', basename)

  if (!parsedCache.has(basename)) {
    try {
      const text = await filesFacade.readFile(basename)
      if (typeof text !== 'string') return clearToolpath()
      const parsed = workMoves(parseGcodeToolpath(text))
      parsedCache.set(basename, parsed)
    } catch (err) {
      return clearToolpath()
    }
  }

  const segments = parsedCache.get(basename) || []
  lastLoadedFilename = basename
  toolpathMeta.value = { filename: basename, moves: segments.length }
  redrawToolpath()
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const redrawToolpath = () => {
  if (!scene || !lastLoadedFilename) return
  const segments = parsedCache.get(lastLoadedFilename)
  if (!segments) return
  // DIAGNOSTIC: triggered by the motionLine watch (program execution
  // progress) or the g5x/g92-offset watch (WCS/work-offset changes).
  // Should be rare — a real program-progress tick or an actual WCS
  // switch, not a per-telemetry-tick event. If this fires
  // continuously (e.g. during a plain jog with no program running
  // and no WCS change), one of those two watches is re-triggering
  // spuriously — see the g5x/g92 watch below, which builds a fresh
  // array on every evaluation.
  console.log('[NgcViewer] redrawToolpath() — full toolpath mesh rebuild triggered')
  replaceToolpathMesh(segments)
  updateWcsMarker()
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const replaceToolpathMesh = (segments: ParsedSegment[], motion: number = motionLine.value) => {
  console.log(`[NgcViewer] replaceToolpathMesh() — rebuilding ${segments.length} segments`)
  clearToolpathMesh()

  const activeIdx = activeWcsIdx.value
  const runtimeG5x = props.applyWorkingOffset ? activeWcsOffset.value : [0, 0, 0]
  const runtimeG92 = props.applyWorkingOffset ? liveG92.value : [0, 0, 0]

  // the program's height range, for the height shading
  let zMin = Infinity, zMax = -Infinity
  for (const seg of segments) {
    zMin = Math.min(zMin, seg.from[2], seg.to[2])
    zMax = Math.max(zMax, seg.from[2], seg.to[2])
  }
  // @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
  const shade = (z: number): number => heightShade(z, zMin, zMax)

  const flat = new Float32Array(segments.length * 6)
  const colors = new Float32Array(segments.length * 6)
  let count = 0
  for (let k = 0; k < segments.length; k++) {
    const seg = segments[k]
    const isCut = motion > 0 && seg.sourceLine < motion
    if (printedOnly.value && !isCut) continue
    const i = count++
    const r = isCut ? COLOR_CUT_R : COLOR_PENDING_R
    const g = isCut ? COLOR_CUT_G : COLOR_PENDING_G
    const b = isCut ? COLOR_CUT_B : COLOR_PENDING_B

    let g5xX = 0, g5xY = 0, g5xZ = 0
    if (seg.wcsIndex === activeIdx) {
      g5xX = runtimeG5x[0]
      g5xY = runtimeG5x[1]
      g5xZ = runtimeG5x[2]
    }

    const dx = g5xX + seg.g92[0] + runtimeG92[0]
    const dy = g5xY + seg.g92[1] + runtimeG92[1]
    const dz = g5xZ + seg.g92[2] + runtimeG92[2]

    const base = i * 6
    flat[base + 0] = seg.from[0] + dx
    flat[base + 1] = seg.from[1] + dy
    flat[base + 2] = seg.from[2] + dz
    flat[base + 3] = seg.to[0] + dx
    flat[base + 4] = seg.to[1] + dy
    flat[base + 5] = seg.to[2] + dz
    const s0 = shade(seg.from[2])
    const s1 = shade(seg.to[2])
    colors[base + 0] = r * s0; colors[base + 1] = g * s0; colors[base + 2] = b * s0
    colors[base + 3] = r * s1; colors[base + 4] = g * s1; colors[base + 5] = b * s1
  }

  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(flat.subarray(0, count * 6), 3))
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(colors.subarray(0, count * 6), 3))
  geometry.computeBoundingSphere()
  const material = new THREE.LineBasicMaterial({ vertexColors: true, fog: true })
  toolpathLine = new THREE.LineSegments(geometry, material)
  workGroup?.add(toolpathLine)
  requestRender()
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const clearToolpathMesh = () => {
  if (!toolpathLine) return
  if (toolpathLine.geometry) toolpathLine.geometry.dispose()
  if (toolpathLine.material) {
    if (Array.isArray(toolpathLine.material)) toolpathLine.material.forEach((m: THREE.Material) => m.dispose())
    else toolpathLine.material.dispose()
  }
  if (toolpathLine.parent) toolpathLine.parent.remove(toolpathLine)
  toolpathLine = null
  requestRender()
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const clearToolpath = () => {
  clearToolpathMesh()
  if (lastLoadedFilename) parsedCache.delete(lastLoadedFilename)
  if (wcsMarkerGroup) {
    while (wcsMarkerGroup.children.length) {
      const child = wcsMarkerGroup.children.pop() as THREE.Mesh | undefined
      if (child?.geometry) child.geometry.dispose()
      if (child?.material) {
        if (Array.isArray(child.material)) child.material.forEach((m: THREE.Material) => m.dispose())
        else child.material.dispose()
      }
    }
  }
  lastLoadedFilename = ''
  toolpathMeta.value = { filename: '', moves: 0 }
}

const WCS_MARKER_ARM_LENGTH = 12

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const updateWcsMarker = () => {
  // DIAGNOSTIC: only ever called from redrawToolpath() — see the log
  // there for the full "why did this fire" context.
  console.log('[NgcViewer] updateWcsMarker() — WCS origin marker rebuilt')
  if (!wcsMarkerGroup) return
  while (wcsMarkerGroup.children.length) {
    const child = wcsMarkerGroup.children.pop() as THREE.Mesh | undefined
    if (child?.geometry) child.geometry.dispose()
    if (child?.material) {
      if (Array.isArray(child.material)) child.material.forEach((m: THREE.Material) => m.dispose())
      else child.material.dispose()
    }
  }

  if (!props.applyWorkingOffset) { requestRender(); return }
  const [ox, oy, oz] = activeWcsOffset.value
  const arms: Array<{ dx: number; dy: number; dz: number; color: number }> = [
    { dx: WCS_MARKER_ARM_LENGTH, dy: 0, dz: 0, color: 0xef4444 },
    { dx: 0, dy: WCS_MARKER_ARM_LENGTH, dz: 0, color: 0x22c55e },
    { dx: 0, dy: 0, dz: WCS_MARKER_ARM_LENGTH, color: 0x3b82f6 },
  ]

  for (const arm of arms) {
    const g = new THREE.BufferGeometry()
    g.setAttribute('position', new THREE.Float32BufferAttribute([ox, oy, oz, ox + arm.dx, oy + arm.dy, oz + arm.dz], 3))
    const m = new THREE.LineBasicMaterial({ color: arm.color, fog: false })
    wcsMarkerGroup.add(new THREE.LineSegments(g, m))
  }
  requestRender()
}

// The fog spans the toolpath as seen from the camera now: its nearest
// point full colour, its farthest FOG_FAR_FADE towards the background.
const fogCenter = new THREE.Vector3()
// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const updateFog = () => {
  const fog = scene?.fog
  if (!(fog instanceof THREE.Fog) || !camera) return
  const sphere = toolpathLine?.geometry.boundingSphere
  if (!toolpathLine || !sphere || sphere.radius <= 0) {
    fog.near = 1e9; fog.far = 1e9 + 1   // nothing to shade
    return
  }
  fogCenter.copy(sphere.center).applyMatrix4(toolpathLine.matrixWorld)
  const scale = toolpathLine.matrixWorld.getMaxScaleOnAxis()
  const radius = sphere.radius * scale
  const distance = camera.position.distanceTo(fogCenter)
  fog.near = Math.max(0, distance - radius)
  // the farthest point (distance + radius) at FOG_FAR_FADE of the way
  fog.far = fog.near + (2 * radius) / FOG_FAR_FADE
}

// @intent:INT-0104 The 3D viewers render a parsed toolpath; the passive one has no stores or network
const animate = () => {
  if (!props.active) {
    // Parked off-route (see App.vue's shared-instance Teleport):
    // stop scheduling frames entirely rather than rendering an
    // invisible canvas. The ``active`` watcher below restarts the
    // loop the moment this instance is teleported back on screen.
    animationFrameId = 0
    return
  }
  animationFrameId = requestAnimationFrame(animate)
  if (cameraTween) {
    advanceCameraTween()
    needsRender = true
  }
  // ``update()`` is cheap when damping has nothing left to settle
  // (an early-out inside Three.js) and is what fires the ``change``
  // listener above while it does — call it unconditionally so a
  // still-decelerating drag keeps marking frames dirty.
  if (controls) controls.update()
  if (!needsRender) return
  needsRender = false
  if (renderer && scene && camera) {
    updateFog()
    // DIAGNOSTIC: the actual, ground-truth "the canvas redrew this
    // frame" signal — every requestRender() call above only sets a
    // flag; this is the one place that flag turns into real WebGL
    // work. Logs with a timestamp so the interval between entries in
    // the console (not just the count) shows the true redraw rate —
    // e.g. two entries 100ms apart means it's redrawing at 10fps.
    console.log(`[NgcViewer] renderer.render() at t=${performance.now().toFixed(1)}ms`)
    renderer.render(scene, camera)
  }
}

// Resume/suspend the RAF loop as this shared instance is handed
// between routes. Reactivating forces a fresh render immediately —
// the toolhead position, loaded program, or WCS offsets may well
// have changed while parked (the underlying stores never stop
// updating; only this viewer's own render loop was paused).
watch(() => props.active, (isActive) => {
  if (isActive) {
    requestRender()
    if (!animationFrameId) animate()
  } else if (animationFrameId) {
    cancelAnimationFrame(animationFrameId)
    animationFrameId = 0
  }
})

// The render-quality toggle can change ``pixelRatioFor``/``renderScaleFor``
// live — unlike ``antialias`` (fixed at WebGL context creation), both
// the pixel ratio and the drawing-buffer scale can be updated on an
// existing renderer.
watch(renderQuality, () => {
  if (!renderer || !container.value) return
  renderer.setPixelRatio(pixelRatioFor(window.devicePixelRatio))
  renderer.setSize(container.value.clientWidth * renderScaleFor(), container.value.clientHeight * renderScaleFor(), false)
  requestRender()
})

// The grid-visibility toggle (Settings > 3D Viewer) applies live —
// no rebuild needed, just flip the existing mesh's visibility.
watch(showGrid, (visible) => {
  if (gridMesh) gridMesh.visible = visible
  requestRender()
})
</script>

<template>
  <div
    class="w-full h-full relative overflow-hidden rounded-lg outline-none border transition-all duration-200"
    :class="isFocused ? 'border-blue-400 ring-2 ring-blue-400/30' : 'border-transparent'"
    tabindex="0"
    @focusin="isFocused = true"
    @focusout="onFocusOut"
  >
    <div ref="container" class="absolute inset-0"></div>

    <!-- UI Overlay for Viewer Info -->
    <div class="absolute top-4 right-4 flex flex-col items-end gap-1 pointer-events-none">
      <div class="bg-gray-900/80 backdrop-blur text-xs text-gray-300 px-3 py-1.5 rounded border border-gray-700 font-mono">
        <div class="font-semibold text-gray-100">Ngc Coordinate System Viewer</div>

      </div>
      <!-- Render quality + grid visibility are controlled from
           Settings > 3D Viewer now (see ViewerSettingsPanel.vue) —
           this toggle used to live here as an overlay button, but it
           sat directly under EStopHeader's fixed top-right header,
           which is always on top for a much better reason (E-Stop
           must always be reachable) and made the button unclickable. -->
    </div>

    <!-- Camera-mode toolbar -->
    <div class="absolute top-4 left-4 flex gap-1 bg-gray-900/80 backdrop-blur border border-gray-700 rounded-lg p-1 pointer-events-auto">
      <button
        v-for="m in cameraModes"
        :key="m.id"
        type="button"
        tabindex="-1"
        @click="setCameraMode(m.id)"
        :class="cameraMode === m.id
          ? 'bg-blue-600 text-white'
          : 'bg-gray-800 text-gray-300 hover:bg-gray-700'"
        class="px-2.5 py-1 text-xs rounded transition-colors focus:outline-none"
      >{{ m.label }}</button>
    </div>

    <!-- Below the view buttons: printed part only, or everything -->
    <label
      class="absolute top-14 left-4 flex items-center gap-2 bg-gray-900/80 backdrop-blur border border-gray-700 rounded-lg px-2.5 py-1 text-xs text-gray-300 cursor-pointer select-none pointer-events-auto"
      data-test="viewer-printed-only"
    >
      <input v-model="printedOnly" type="checkbox" tabindex="-1" class="h-3.5 w-3.5 accent-blue-500">
      Printed only
    </label>
    <label
      v-if="hasMachineParts"
      class="absolute top-[5.5rem] left-4 flex items-center gap-2 bg-gray-900/80 backdrop-blur border border-gray-700 rounded-lg px-2.5 py-1 text-xs text-gray-300 cursor-pointer select-none pointer-events-auto"
      data-test="viewer-show-machine"
    >
      <input v-model="showMachine" type="checkbox" tabindex="-1" class="h-3.5 w-3.5 accent-blue-500">
      Machine
    </label>

    <!-- Direction buttons (bigger touch targets) -->
    <template v-if="isPlanarView">
      <button
        v-for="b in jogPadBindings"
        :key="b.edge"
        type="button"
        tabindex="-1"
        :title="jogLocked ? `Jog ${b.label}: locked while the machine is ${systemState.toLowerCase()}` : `Jog ${b.label}`"
        :aria-label="`Jog ${b.label}`"
        :disabled="jogLocked"
        :class="[
          b.edge === 'top'    ? 'absolute top-6 left-1/2 -translate-x-1/2'
          : b.edge === 'bottom' ? 'absolute bottom-6 left-1/2 -translate-x-1/2'
          : b.edge === 'left'   ? 'absolute left-6 top-1/2 -translate-y-1/2'
          :                        'absolute right-6 top-1/2 -translate-y-1/2',
          jogLocked
            ? 'bg-gray-900/60 text-gray-600 cursor-not-allowed opacity-60'
            : activeJogAxes.has(b.axis)
              ? 'bg-blue-600 text-white'
              : 'bg-gray-900/80 text-gray-200 hover:bg-gray-700',
        ]"
        @mousedown.prevent="jogStart(b.axis, b.direction)"
        @touchstart.prevent="jogStart(b.axis, b.direction)"
        @mouseup="jogStop(b.axis)"
        @mouseleave="jogStop(b.axis)"
        @touchend="jogStop(b.axis)"
        @touchcancel="jogStop(b.axis)"
        class="w-16 h-16 backdrop-blur border border-gray-700 rounded-lg text-2xl font-bold leading-none transition-colors touch-none select-none focus:outline-none pointer-events-auto flex items-center justify-center"
      >
        <!-- The visual glyph (▲, ▼, etc.) -->
        <span>{{ b.glyph }}</span>
        <!-- Small axis label badge so you don't have to guess -->
        <span class="absolute bottom-1 right-1 text-[9px] font-mono text-gray-400 bg-gray-900/80 rounded px-1">{{ b.label }}</span>
      </button>
    </template>

    <!-- Speed-only widget -->
    <div
      v-if="isPlanarView"
      class="absolute bottom-4 right-4 bg-gray-900/80 backdrop-blur border border-gray-700 rounded-lg px-3 py-2 pointer-events-auto"
    >
      <div class="flex items-center gap-3">
        <span class="text-[10px] text-gray-400 uppercase tracking-wider">
          Speed
        </span>
        <input
          type="range"
          min="0"
          :max="MAX_JOG_SPEED"
          step="0.001"
          tabindex="-1"
          v-model.number="sliderPos"
          @input="sliderTouched = true"
          @keydown.prevent
          class="w-28 h-1.5 bg-gray-600 rounded-lg appearance-none cursor-pointer focus:outline-none"
        />
        <span class="text-xs font-mono text-blue-300 w-24 text-right">
          {{ formatSpeed(jogSpeed, speedUnit) }}
        </span>
      </div>
    </div>

    <!-- Macro buttons (bottom-left). Three configurable slots that
         route through the shared macros store. MacroButton renders
         nothing when the descriptor is missing / disabled / empty. -->
    <div class="absolute bottom-4 left-4 flex gap-2 pointer-events-auto">
      <MacroButton
        v-if="buttonsBySlot?.['viewer.1']"
        :descriptor="buttonsBySlot['viewer.1']"
        variant="secondary"
        size="sm"
        class="px-2 py-1 text-xs backdrop-blur bg-gray-900/80 border-gray-700"
      />
      <MacroButton
        v-if="buttonsBySlot?.['viewer.2']"
        :descriptor="buttonsBySlot['viewer.2']"
        variant="secondary"
        size="sm"
        class="px-2 py-1 text-xs backdrop-blur bg-gray-900/80 border-gray-700"
      />
      <MacroButton
        v-if="buttonsBySlot?.['viewer.3']"
        :descriptor="buttonsBySlot['viewer.3']"
        variant="secondary"
        size="sm"
        class="px-2 py-1 text-xs backdrop-blur bg-gray-900/80 border-gray-700"
      />
    </div>
  </div>
</template>

<style scoped>
input[type="range"]::-webkit-slider-thumb {
  -webkit-appearance: none;
  height: 16px;
  width: 16px;
  border-radius: 50%;
  background: #3b82f6;
  cursor: pointer;
  margin-top: -5px;
}
input[type="range"]::-webkit-slider-runnable-track {
  width: 100%;
  height: 6px;
  cursor: pointer;
  background: #4b5563;
  border-radius: 3px;
}
input[type="range"]::-moz-range-thumb {
  height: 16px;
  width: 16px;
  border-radius: 50%;
  background: #3b82f6;
  cursor: pointer;
  border: none;
}
input[type="range"]::-moz-range-track {
  width: 100%;
  height: 6px;
  cursor: pointer;
  background: #4b5563;
  border-radius: 3px;
}
</style>