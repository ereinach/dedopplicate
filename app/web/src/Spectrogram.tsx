import { useEffect, useMemo, useRef, useState } from 'react'
import { fmtS, Proposal, Spectrogram as Spec, Tone, Track } from './api'

export const LABEL_COLOR: Record<string, string> = {
  aircraft_pass: '#1c7ed6', steady_tone: '#e8590c', other: '#868e96', unsure: '#c2255c', manual: '#2b8a3e',
}

/** Brighter line colours for drawing on the dark coloured spectrogram. */
const OVERLAY_COLOR: Record<string, string> = {
  aircraft_pass: '#4dd4ff', steady_tone: '#ffb347', other: '#c9ced6', unsure: '#ff6bd6', manual: '#7dff8a',
}

const STOPS: Record<string, number[][]> = {
  roseus: [[16, 18, 66], [26, 24, 100], [52, 28, 132], [96, 30, 148], [146, 36, 146], [196, 56, 118], [232, 96, 74], [248, 146, 42], [253, 202, 82], [255, 246, 206]],
  magma: [[0, 0, 4], [28, 16, 68], [79, 18, 123], [129, 37, 129], [181, 54, 122], [229, 80, 100], [251, 135, 97], [254, 194, 135], [252, 253, 191]],
  viridis: [[68, 1, 84], [72, 40, 120], [62, 74, 137], [49, 104, 142], [38, 130, 142], [31, 158, 137], [53, 183, 121], [110, 206, 88], [181, 222, 43], [253, 231, 37]],
  turbo: [[48, 18, 59], [70, 107, 227], [41, 187, 236], [49, 242, 153], [163, 253, 61], [237, 208, 58], [251, 128, 34], [208, 47, 5], [122, 4, 3]],
  grey: [[255, 255, 255], [0, 0, 0]],
}
export type Cmap = keyof typeof STOPS

const GAMMA: Record<string, number> = { roseus: 1.0, magma: 0.85, viridis: 0.85, turbo: 0.9, grey: 0.85 }
const BG: Record<string, string> = { roseus: '#101242', magma: '#000004', viridis: '#440154', turbo: '#30123b', grey: '#fff' }

function lut(name: Cmap, gamma = GAMMA[name] ?? 0.85): Uint8ClampedArray {
  const st = STOPS[name], out = new Uint8ClampedArray(256 * 3)
  for (let i = 0; i < 256; i++) {
    const x = Math.pow(i / 255, gamma) * (st.length - 1), k = Math.min(st.length - 2, Math.floor(x)), u = x - k
    for (let c = 0; c < 3; c++) out[i * 3 + c] = st[k][c] + (st[k + 1][c] - st[k][c]) * u
  }
  return out
}

/** Tiles are stored as grey (dark = strong); map strength through the colour scale. */
function colorize(im: HTMLImageElement, table: Uint8ClampedArray): HTMLCanvasElement {
  const c = document.createElement('canvas'); c.width = im.width; c.height = im.height
  const g = c.getContext('2d')!; g.drawImage(im, 0, 0)
  const d = g.getImageData(0, 0, c.width, c.height), px = d.data
  for (let i = 0; i < px.length; i += 4) {
    const v = 255 - px[i]
    px[i] = table[v * 3]; px[i + 1] = table[v * 3 + 1]; px[i + 2] = table[v * 3 + 2]
  }
  g.putImageData(d, 0, 0)
  return c
}

type View = { t0: number; span: number; fLo: number; fHi: number }
type Box = { t_start: number; t_end: number; f_start: number; f_end: number }

export function SpectrogramView(props: {
  caseId: string; spec: Spec; tracks: Track[]; tones: Tone[]; proposals: Record<string, Proposal>
  thunder?: { t: number; db: number; dur: number }[]
  selected: Set<string>; focus: string | null; drawMode: boolean
  onBox: (b: Box) => void; onPick: (id: string) => void
}) {
  const { caseId, spec, tracks, tones, proposals, selected, focus, drawMode, onBox, onPick } = props
  const thunder = props.thunder ?? []
  const wrap = useRef<HTMLDivElement>(null)
  const cv = useRef<HTMLCanvasElement>(null)
  const [size, setSize] = useState({ w: 900, h: 380 })
  const [view, setView] = useState<View>({ t0: 0, span: Math.min(600, spec.duration_s), fLo: 40, fHi: 260 })
  const [imgs, setImgs] = useState<Record<string, HTMLImageElement>>({})
  const [cmap, setCmap] = useState<Cmap>(() => { try { const v = localStorage.getItem('dd-cmap2') as Cmap; return v && v in STOPS ? v : 'roseus' } catch { return 'roseus' } })
  const colored = useMemo(() => {
    const table = lut(cmap), out: Record<string, HTMLCanvasElement> = {}
    for (const [k, im] of Object.entries(imgs)) out[k] = colorize(im, table)
    return out
  }, [imgs, cmap])
  const dark = cmap !== 'grey'
  const LINE = dark ? OVERLAY_COLOR : LABEL_COLOR
  const [drag, setDrag] = useState<null | { x0: number; y0: number; x1: number; y1: number; t0: number; mode: 'pan' | 'box' }>(null)
  const pad = { l: 44, b: 22, t: 6, r: 6 }

  useEffect(() => {
    const ro = new ResizeObserver(() => {
      if (wrap.current) setSize({ w: wrap.current.clientWidth, h: 380 })
    })
    if (wrap.current) ro.observe(wrap.current)
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    spec.tiles.forEach(tl => {
      const im = new Image()
      im.onload = () => setImgs(m => ({ ...m, [tl.file]: im }))
      im.src = `/files/${caseId}/tiles/${tl.file}?v=2`
    })
  }, [caseId, spec])

  // jump to a focused track
  useEffect(() => {
    const tr = tracks.find(t => t.track_id === focus)
    if (!tr) return
    const span = Math.max(120, (tr.t_end - tr.t_start) * 2.2)
    setView(v => ({ ...v, t0: Math.max(0, (tr.t_start + tr.t_end) / 2 - span / 2), span,
      fLo: Math.max(spec.f_min, Math.min(...tr.f) - 30), fHi: Math.min(spec.f_max, Math.max(...tr.f) + 30) }))
  }, [focus])

  const W = size.w - pad.l - pad.r, H = size.h - pad.t - pad.b
  const X = (t: number) => pad.l + ((t - view.t0) / view.span) * W
  const Y = (f: number) => pad.t + ((view.fHi - f) / (view.fHi - view.fLo)) * H
  const T = (x: number) => view.t0 + ((x - pad.l) / W) * view.span
  const F = (y: number) => view.fHi - ((y - pad.t) / H) * (view.fHi - view.fLo)

  useEffect(() => {
    const c = cv.current
    if (!c) return
    const dpr = window.devicePixelRatio || 1
    c.width = size.w * dpr; c.height = size.h * dpr
    const g = c.getContext('2d')!
    g.setTransform(dpr, 0, 0, dpr, 0, 0)
    g.fillStyle = '#fff'; g.fillRect(0, 0, size.w, size.h)
    g.save(); g.beginPath(); g.rect(pad.l, pad.t, W, H); g.clip()
    g.fillStyle = BG[cmap] ?? '#000'; g.fillRect(pad.l, pad.t, W, H)
    g.imageSmoothingEnabled = true
    const rowTop = (spec.f_max - view.fHi) / spec.df, rowBot = (spec.f_max - view.fLo) / spec.df
    for (const tl of spec.tiles) {
      const im = colored[tl.file]
      if (!im || tl.t_end < view.t0 || tl.t_start > view.t0 + view.span) continue
      const a = Math.max(view.t0, tl.t_start), b = Math.min(view.t0 + view.span, tl.t_end + spec.hop_s)
      const sx = (a - tl.t_start) / spec.hop_s, sw = (b - a) / spec.hop_s
      g.drawImage(im, sx, rowTop, sw, rowBot - rowTop, X(a), pad.t, X(b) - X(a), H)
    }
    for (const b of thunder) {            // thunder bursts: a soft band across the bottom (20-250 Hz lives there)
      const x0 = X(b.t - b.dur / 2), x1 = X(b.t + b.dur / 2)
      if (x1 < pad.l || x0 > pad.l + W) continue
      g.fillStyle = 'rgba(255, 230, 120, 0.18)'; g.fillRect(x0, pad.t, Math.max(2, x1 - x0), H)
      g.fillStyle = '#ffe680'; g.font = '600 10px ui-sans-serif, system-ui'; g.fillText('⚡', X(b.t) - 4, pad.t + 12)
    }
    g.setLineDash([4, 4]); g.lineWidth = 1; g.strokeStyle = dark ? 'rgba(255,179,71,0.6)' : 'rgba(232,89,12,0.55)'
    for (const tn of tones) { g.beginPath(); g.moveTo(X(tn.t_start), Y(tn.f)); g.lineTo(X(tn.t_end), Y(tn.f)); g.stroke() }
    g.setLineDash([])
    for (const tr of tracks) {
      const lab = tr.source === 'manual' ? 'manual' : proposals[tr.track_id]?.label ?? 'unsure'
      const sel = selected.has(tr.track_id)
      g.strokeStyle = LINE[lab] ?? '#555'
      g.globalAlpha = sel || tr.track_id === focus ? 1 : 0.6
      if (dark) { g.shadowColor = 'rgba(0,0,0,0.85)'; g.shadowBlur = 4 }
      g.lineWidth = tr.track_id === focus ? 3.5 : sel ? 2.5 : 1.5
      g.beginPath()
      tr.t.forEach((t, i) => (i ? g.lineTo(X(t), Y(tr.f[i])) : g.moveTo(X(t), Y(tr.f[i]))))
      g.stroke(); g.globalAlpha = 1; g.shadowBlur = 0
      const xm = X(tr.t0), ym = Y(tr.f[Math.floor(tr.f.length / 2)]) - 10
      if (xm > pad.l && xm < pad.l + W) {
        g.font = '600 11px ui-sans-serif, system-ui'; g.fillStyle = LINE[lab] ?? '#555'
        g.fillText(tr.track_id, xm + 4, ym)
      }
    }
    if (drag && drag.mode === 'box') {
      g.strokeStyle = dark ? '#7dff8a' : '#2b8a3e'; g.lineWidth = 1.5; g.setLineDash([5, 3])
      g.strokeRect(drag.x0, drag.y0, drag.x1 - drag.x0, drag.y1 - drag.y0); g.setLineDash([])
      g.beginPath(); g.moveTo(Math.min(drag.x0, drag.x1), Math.min(drag.y0, drag.y1))
      g.lineTo(Math.max(drag.x0, drag.x1), Math.max(drag.y0, drag.y1)); g.stroke()
    }
    g.restore()
    // axes
    g.fillStyle = '#495057'; g.font = '11px ui-sans-serif, system-ui'; g.strokeStyle = '#dee2e6'
    const tStep = [10, 15, 30, 60, 120, 300, 600].find(s => view.span / s <= 10) ?? 900
    for (let t = Math.ceil(view.t0 / tStep) * tStep; t <= view.t0 + view.span; t += tStep) {
      g.fillText(fmtS(t), X(t) - 12, size.h - 6)
    }
    const fStep = [5, 10, 20, 25, 50, 100].find(s => (view.fHi - view.fLo) / s <= 8) ?? 100
    for (let f = Math.ceil(view.fLo / fStep) * fStep; f <= view.fHi; f += fStep) g.fillText(`${f}`, 8, Y(f) + 4)
    g.save(); g.translate(10, pad.t + H / 2 + 10); g.rotate(-Math.PI / 2); g.restore()
  }, [colored, view, size, tracks, tones, proposals, selected, focus, drag, dark, thunder])

  const nearest = (x: number, y: number) => {
    let best: string | null = null, bd = 8
    for (const tr of tracks) tr.t.forEach((t, i) => {
      const d = Math.hypot(X(t) - x, Y(tr.f[i]) - y)
      if (d < bd) { bd = d; best = tr.track_id }
    })
    return best
  }

  const pos = (e: React.MouseEvent) => {
    const r = cv.current!.getBoundingClientRect()
    return { x: e.clientX - r.left, y: e.clientY - r.top }
  }

  // ---------------------------------------------------------------- playback
  const audio = useRef<HTMLAudioElement | null>(null)
  const graph = useRef<null | { ctx: AudioContext; src: MediaElementAudioSourceNode; nodes: AudioNode[] }>(null)
  const [playing, setPlaying] = useState(false)
  const [now, setNow] = useState<number | null>(null)
  const [boost, setBoost] = useState(false)
  const [loadingAudio, setLoadingAudio] = useState(false)
  const [audioErr, setAudioErr] = useState<string | null>(null)

  useEffect(() => {
    const a = new Audio(`/api/cases/${caseId}/listen`)
    a.preload = 'none'
    const stop = () => setPlaying(false)
    a.addEventListener('pause', stop); a.addEventListener('ended', stop)
    a.addEventListener('waiting', () => setLoadingAudio(true)); a.addEventListener('playing', () => setLoadingAudio(false))
    audio.current = a
    return () => { a.pause(); a.removeAttribute('src'); a.load(); graph.current?.ctx.close() }
  }, [caseId])

  useEffect(() => {          // move the playhead and keep it in view
    if (!playing) return
    let id = 0
    const tick = () => {
      const a = audio.current
      if (a) {
        const t = a.currentTime
        setNow(t)
        setView(v => (t > v.t0 + v.span * 0.92 || t < v.t0)
          ? { ...v, t0: Math.max(0, Math.min(spec.duration_s - v.span, t - v.span * 0.08)) } : v)
      }
      id = requestAnimationFrame(tick)
    }
    id = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(id)
  }, [playing])

  /** Low band only, amplified: two low-pass filters at 450 Hz, gain, then a limiter. */
  const route = (on: boolean) => {
    const g = graph.current
    if (!g) return
    g.src.disconnect(); g.nodes.forEach(n => n.disconnect())
    if (!on) { g.src.connect(g.ctx.destination); return }
    let prev: AudioNode = g.src
    for (const n of g.nodes) { prev.connect(n); prev = n }
    prev.connect(g.ctx.destination)
  }
  useEffect(() => route(boost), [boost])

  const ensureGraph = () => {
    if (graph.current || !audio.current) return
    const ctx = new AudioContext()
    const src = ctx.createMediaElementSource(audio.current)
    const lp = (q: number) => { const b = ctx.createBiquadFilter(); b.type = 'lowpass'; b.frequency.value = 450; b.Q.value = q; return b }
    const hp = ctx.createBiquadFilter(); hp.type = 'highpass'; hp.frequency.value = 35
    const gain = ctx.createGain(); gain.gain.value = 14
    const lim = ctx.createDynamicsCompressor(); lim.threshold.value = -6; lim.ratio.value = 20
    graph.current = { ctx, src, nodes: [hp, lp(0.7), lp(0.7), gain, lim] }
    route(boost)
  }

  const togglePlay = async () => {
    const a = audio.current
    if (!a) return
    ensureGraph()
    await graph.current?.ctx.resume()
    if (a.paused) {
      if (now === null || now < view.t0 || now > view.t0 + view.span) a.currentTime = view.t0
      setLoadingAudio(true); setAudioErr(null)
      try { await a.play(); setPlaying(true) }
      catch (e) { setAudioErr(`Could not play: ${(e as Error).message}`) }
      finally { setLoadingAudio(false) }
    } else a.pause()
  }

  const seek = (t: number) => {
    const a = audio.current
    if (!a) return
    a.currentTime = Math.max(0, Math.min(spec.duration_s, t)); setNow(a.currentTime)
  }

  return (
    <div className="spec" ref={wrap}>
      <div className="spec-canvas">
      <canvas
        ref={cv}
        style={{ width: size.w, height: size.h, cursor: drawMode ? 'crosshair' : drag ? 'grabbing' : 'grab' }}
        onWheel={e => {
          const { x } = pos(e); const tc = T(x)
          const span = Math.min(spec.duration_s, Math.max(30, view.span * (e.deltaY > 0 ? 1.25 : 0.8)))
          setView(v => ({ ...v, span, t0: Math.max(0, Math.min(spec.duration_s - span, tc - ((x - pad.l) / W) * span)) }))
        }}
        onMouseDown={e => {
          const { x, y } = pos(e)
          setDrag({ x0: x, y0: y, x1: x, y1: y, t0: view.t0, mode: drawMode || e.shiftKey ? 'box' : 'pan' })
        }}
        onMouseMove={e => {
          if (!drag) return
          const { x, y } = pos(e)
          if (drag.mode === 'pan') {
            const dt = ((x - drag.x0) / W) * view.span
            setView(v => ({ ...v, t0: Math.max(0, Math.min(spec.duration_s - v.span, drag.t0 - dt)) }))
          }
          setDrag({ ...drag, x1: x, y1: y })
        }}
        onMouseUp={e => {
          if (!drag) return
          const { x, y } = pos(e)
          if (drag.mode === 'box' && Math.abs(x - drag.x0) > 10) {
            const xa = Math.min(drag.x0, x), xb = Math.max(drag.x0, x), ya = Math.min(drag.y0, y), yb = Math.max(drag.y0, y)
            onBox({ t_start: T(xa), t_end: T(xb), f_start: F(ya), f_end: F(yb) })
          } else if (Math.abs(x - drag.x0) < 3) {
            const id = y <= pad.t + H ? nearest(x, y) : null
            if (id) onPick(id)
            else if (x >= pad.l) seek(T(x))          // click empty space or the time axis: jump there
          }
          setDrag(null)
        }}
        onMouseLeave={() => setDrag(null)}
      />
      {now !== null && X(now) >= pad.l && X(now) <= pad.l + W &&
        <div className="playhead" style={{ left: X(now), top: pad.t, height: H }} />}
      </div>
      <div className="spec-tools">
        <button className="play" onClick={togglePlay} aria-label={playing ? 'Pause' : 'Play'}>
          {loadingAudio ? '…' : playing ? '❚❚' : '▶'}
        </button>
        <span className="time">{fmtS(now ?? view.t0)}</span>
        {loadingAudio && <span className="muted small">Preparing audio…</span>}
        {audioErr && <span className="bad small">{audioErr}</span>}
        <label className="boost" title="Keep only 35-450 Hz and amplify it: the band where propeller hum lives">
          <input type="checkbox" checked={boost} onChange={e => setBoost(e.target.checked)} />Amplify the low band
        </label>
        <span className="muted">{fmtS(view.t0)} – {fmtS(view.t0 + view.span)} · {view.fLo.toFixed(0)}–{view.fHi.toFixed(0)} Hz</span>
        <button className="ghost" onClick={() => setView(v => ({ ...v, fHi: Math.min(spec.f_max, v.fHi + 40) }))}>Hz +</button>
        <button className="ghost" onClick={() => setView(v => ({ ...v, fHi: Math.max(v.fLo + 40, v.fHi - 40) }))}>Hz −</button>
        <button className="ghost" onClick={() => setView({ t0: 0, span: spec.duration_s, fLo: 40, fHi: 260 })}>Whole recording</button>
        <select value={cmap} aria-label="Colour scale" onChange={e => {
          const v = e.target.value as Cmap; setCmap(v); try { localStorage.setItem('dd-cmap2', v) } catch { /* private mode */ }
        }}>
          {Object.keys(STOPS).map(k => <option key={k} value={k}>{k === 'roseus' ? 'Roseus (Audacity)' : k[0].toUpperCase() + k.slice(1)}</option>)}
        </select>
      </div>
      <Overview duration={spec.duration_s} tracks={tracks} proposals={proposals} view={view}
        onJump={t => setView(v => ({ ...v, t0: Math.max(0, Math.min(spec.duration_s - v.span, t - v.span / 2)) }))} />
    </div>
  )
}

function Overview(p: { duration: number; tracks: Track[]; proposals: Record<string, Proposal>; view: View; onJump: (t: number) => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const pct = (t: number) => `${(t / p.duration) * 100}%`
  const ticks = useMemo(() => p.tracks.map(tr => ({ id: tr.track_id, l: pct(tr.t_start), w: pct(tr.t_end - tr.t_start),
    c: LABEL_COLOR[tr.source === 'manual' ? 'manual' : p.proposals[tr.track_id]?.label ?? 'unsure'] })), [p.tracks, p.proposals])
  return (
    <div className="overview" ref={ref} onClick={e => {
      const r = ref.current!.getBoundingClientRect(); p.onJump(((e.clientX - r.left) / r.width) * p.duration)
    }}>
      {ticks.map(k => <div key={k.id} className="ov-tick" style={{ left: k.l, width: k.w, background: k.c }} title={k.id} />)}
      <div className="ov-view" style={{ left: pct(p.view.t0), width: pct(p.view.span) }} />
    </div>
  )
}
