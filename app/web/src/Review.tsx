import { useEffect, useMemo, useRef, useState } from 'react'
import { api, Budget, Case, Cost, fmtS, Hints, LocateRequest, Proposal, ReviewPacket, Track } from './api'
import { HintsForm } from './HintsForm'
import { LABEL_COLOR, SpectrogramView } from './Spectrogram'

const AUTO_SECONDS = 10
const quality = (t: Track) => t.contrast_db * Math.sqrt(Math.max(1, t.t_end - t.t_start))

/** Same ordering as the detect gate: best pass, then the best one heard at a different time, then the rest. */
export function orderEvents(sel: Track[]): Track[] {
  const s = [...sel].sort((a, b) => quality(b) - quality(a))
  if (s.length < 2) return s
  const second = s.slice(1).find(t => Math.abs(t.t0 - s[0].t0) >= 60)
  if (!second) return s
  return [s[0], second, ...s.filter(t => t !== s[0] && t !== second)]
}

export function Review({ c, packet, onStarted }: { c: Case; packet: ReviewPacket; onStarted: () => void }) {
  const props: Record<string, Proposal> = useMemo(
    () => Object.fromEntries(packet.review.proposals.map(p => [p.track_id, p])), [packet])
  const [manual, setManual] = useState<Track[]>([])
  const tracks = useMemo(() => [...packet.tracks.tracks, ...manual], [packet, manual])
  const [selected, setSelected] = useState<Set<string>>(() => new Set(
    packet.locate_request?.events.map(e => e.track_id) ??
    packet.review.proposals.filter(p => p.label === 'aircraft_pass' && p.confidence >= 0.5).map(p => p.track_id)))
  const [focus, setFocus] = useState<string | null>(null)
  const [drawMode, setDrawMode] = useState(false)
  const [hints, setHints] = useState<Hints>(c.hints)
  const [budget, setBudget] = useState<Budget>(() => Object.assign({ max_days: 7, max_area_km2: 20000000, max_minutes: 720 }, c.budget))
  const [cost, setCost] = useState<Cost | null>(packet.cost)
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const auto = packet.decision === 'clear' && !c.runs.locate
  const [countdown, setCountdown] = useState<number | null>(auto ? AUTO_SECONDS : null)
  const timer = useRef<number | null>(null)

  useEffect(() => {
    const id = window.setTimeout(() => {
      api.hints(c.case_id, hints, budget).then(r => setCost(r.cost)).catch(() => {})
    }, 400)
    return () => clearTimeout(id)
  }, [hints, budget])

  const start = async (req: LocateRequest, isAuto: boolean) => {
    setBusy(true); setMsg(null)
    try { await api.locate(c.case_id, req, isAuto); onStarted() } catch (e) { setMsg(String((e as Error).message)) } finally { setBusy(false) }
  }

  useEffect(() => {
    if (countdown === null) return
    if (countdown <= 0) { if (packet.locate_request) start(packet.locate_request, true); return }
    timer.current = window.setTimeout(() => setCountdown(n => (n === null ? null : n - 1)), 1000)
    return () => { if (timer.current) clearTimeout(timer.current) }
  }, [countdown])

  const events = orderEvents(tracks.filter(t => selected.has(t.track_id)))
  const regionOk = !hints.region || Object.values(hints.region).every(x => Number.isFinite(x as number))
  const thunderOk = !!packet.thunder?.usable
  const aircraftOk = events.length >= 2 && Math.abs(events[0].t0 - events[1].t0) >= 60
  const canStart = (aircraftOk || thunderOk) && regionOk &&
    !!(hints.date_start || hints.date_end) && !!cost && !cost.over_budget
  // the search only opens once there are clues to search with
  const insufficient = packet.decision === 'insufficient' && events.length < 2 && !packet.thunder?.usable
  const toggle = (id: string) => setSelected(s => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n })

  return (
    <div className="review">
      <div className="actions right">
        <button className="ghost small" onClick={async () => {
          if (!window.confirm('Run detection again? Curves you traced and ticks are discarded.')) return
          await api.redetect(c.case_id); onStarted()
        }}>Re-run detection</button>
      </div>
      {countdown !== null && (
        <div className="banner clear">
          <div>
            <strong>Clear case.</strong> {packet.review.summary} Starting the search in {countdown} s with{' '}
            {packet.locate_request?.events.slice(0, 2).map(e => e.track_id).join(' and ')}.
          </div>
          <div className="actions">
            <button className="ghost" onClick={() => setCountdown(null)}>Cancel, let me review</button>
            <button className="primary" onClick={() => setCountdown(0)}>Start now</button>
          </div>
        </div>
      )}
      {countdown === null && insufficient && (
        <div className="banner insufficient">
          <strong>Not enough clues to locate this recording.</strong> {packet.review.summary}
          <ul>{packet.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
          <div className="muted">If you can see an aircraft curve the detector missed, use <b>Trace a curve</b>; the search opens once two are traced or ticked. Otherwise try a longer recording, ideally outdoors, an hour or more.</div>
        </div>
      )}
      {countdown === null && packet.decision === 'ambiguous' && (
        <div className="banner ambiguous">
          <strong>Needs your review.</strong> {packet.review.summary}
          <ul>{packet.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
        </div>
      )}
      <div className="review-grid">
        <section className="panel">
          <div className="panel-head">
            <h3>Spectrogram</h3>
            <div className="actions">
              <span className="muted">Scroll to zoom · drag to pan · click a curve to select it</span>
              <button className={drawMode ? 'primary' : 'ghost'} onClick={() => setDrawMode(d => !d)}>
                {drawMode ? 'Drag a box from the start of the curve…' : 'Trace a curve'}
              </button>
            </div>
          </div>
          <SpectrogramView caseId={c.case_id} spec={packet.spectrogram} tracks={tracks} tones={packet.tracks.tones}
            thunder={packet.thunder?.bursts ?? []}
            proposals={props} selected={selected} focus={focus} drawMode={drawMode}
            onPick={id => { setFocus(id) }}
            onBox={async b => {
              setDrawMode(false); setMsg('Following the curve…')
              try {
                const r = await api.retrack(c.case_id, { ...b, track_id: `M${manual.length + 1}` })
                setMsg(r.message)
                if (r.ok && r.track) {
                  setManual(m => [...m, r.track!]); setSelected(s => new Set(s).add(r.track!.track_id)); setFocus(r.track.track_id)
                }
              } catch (e) { setMsg(String((e as Error).message)) }
            }} />
          {msg && <div className="note">{msg}</div>}
          <div className="legend">
            {Object.entries({ aircraft_pass: 'aircraft pass', unsure: 'unsure', other: 'other', steady_tone: 'steady tone', manual: 'traced by you' })
              .map(([k, v]) => <span key={k}><i style={{ background: LABEL_COLOR[k] }} />{v}</span>)}
            <span><i className="dash" />steady tone (interference)</span>
          </div>
        </section>
        <aside className="panel side">
          <div className="clues">
            <span><b>{tracks.filter(t => ['aircraft_pass', 'unsure'].includes(props[t.track_id]?.label ?? (t.source === 'manual' ? 'aircraft_pass' : ''))).length}</b> possible aircraft curves</span>
            <span title={packet.thunder?.note ?? ''}><b>{packet.thunder?.n_bursts ?? 0}</b> thunder bursts{packet.thunder?.usable ? ' · usable' : ''}</span>
          </div>
          <h3>Curves</h3>
          <p className="muted">Tick the aircraft passes to search with. The best two heard at different times are matched against flight data; the others are used to check the answer.</p>
          <div className="tracks">
            {tracks.map(t => {
              const p = props[t.track_id]
              const lab = t.source === 'manual' ? 'manual' : p?.label ?? 'unsure'
              const role = events[0]?.track_id === t.track_id ? 'primary 1' : events[1]?.track_id === t.track_id ? 'primary 2' : selected.has(t.track_id) ? 'check' : ''
              return (
                <div key={t.track_id} className={`track ${focus === t.track_id ? 'focus' : ''}`} onClick={() => setFocus(t.track_id)}>
                  <div className="track-head">
                    <input type="checkbox" checked={selected.has(t.track_id)} onClick={e => e.stopPropagation()} onChange={() => toggle(t.track_id)} />
                    <b style={{ color: LABEL_COLOR[lab] }}>{t.track_id}</b>
                    <span className="pill" style={{ borderColor: LABEL_COLOR[lab], color: LABEL_COLOR[lab] }}>
                      {lab.replace('_', ' ')}{p && t.source !== 'manual' ? ` · ${Math.round(p.confidence * 100)}%` : ''}
                    </span>
                    {role && <span className="pill role">{role}</span>}
                  </div>
                  <div className="facts">
                    {fmtS(t.t_start)}–{fmtS(t.t_end)} · {t.f_start.toFixed(0)}→{t.f_end.toFixed(0)} Hz ·
                    {' '}{t.speed_ms.toFixed(0)} m/s · closest {(t.slant_m / 1000).toFixed(1)} km · fit {t.fit_rms_hz.toFixed(2)} Hz · {t.contrast_db.toFixed(1)} dB
                  </div>
                  {p && t.source !== 'manual' && <div className="reason">{p.reason}</div>}
                </div>
              )
            })}
          </div>
          {insufficient ? (
            <div className="note">The search stays closed until there are two aircraft curves to search with.</div>
          ) : <>
          <h3>What you know</h3>
          <HintsForm hints={hints} budget={budget} cost={cost} onChange={setHints} onBudget={setBudget} />
          <button className="primary wide" disabled={!canStart || busy} onClick={() => {
            setCountdown(null)
            start({ case_id: c.case_id, events: aircraftOk ? events : [], hints, budget, thunder: thunderOk }, false)
          }}>
            {busy ? 'Starting…' : aircraftOk ? `Search with ${events.slice(0, 2).map(e => e.track_id).join(' + ')}${thunderOk ? ' + thunder' : ''}`
              : thunderOk ? 'Search with thunder only (rough area)' : 'Search with …'}
          </button>
          {!canStart && <p className="muted small">Needs two ticked passes at least a minute apart (or usable thunder), a date, and a search within the limits.</p>}
          </>}
        </aside>
      </div>
    </div>
  )
}
