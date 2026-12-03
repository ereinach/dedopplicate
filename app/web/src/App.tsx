import { useEffect, useState } from 'react'
import { api, BROWSER_TZ, Budget, Case, Hints } from './api'
import { HintsForm } from './HintsForm'
import { Result } from './Result'
import { Review } from './Review'
import { StoragePanel } from './StoragePanel'

const useHash = () => {
  const [h, setH] = useState(window.location.hash)
  useEffect(() => { const f = () => setH(window.location.hash); window.addEventListener('hashchange', f); return () => window.removeEventListener('hashchange', f) }, [])
  return h
}

export default function App() {
  const hash = useHash()
  const m = hash.match(/^#\/case\/([\w-]+)/)
  return (
    <div className="app">
      <header>
        <a href="#/" className="brand"><span className="dot" />Dedopplicate</a>
        <span className="muted">Where was this recorded? Aircraft curves matched against open flight data.</span>
      </header>
      <main>{m ? <CasePage id={m[1]} /> : <Home />}</main>
    </div>
  )
}

function Home() {
  const [list, setList] = useState<Awaited<ReturnType<typeof api.list>>>([])
  const [file, setFile] = useState<File | null>(null)
  const [hints, setHints] = useState<Hints>({ timezone: BROWSER_TZ })
  const [budget, setBudget] = useState<Budget>({ max_days: 7, max_area_km2: 20000000, max_minutes: 720 })
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [tick, setTick] = useState(0)
  useEffect(() => { api.list().then(setList).catch(() => {}) }, [])
  return (
    <div className="home">
      <section className="panel">
        <h2>New case</h2>
        <label className={`drop ${file ? 'has' : ''}`}
          onDragOver={e => e.preventDefault()}
          onDrop={e => { e.preventDefault(); if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]) }}>
          <input type="file" accept="audio/*,video/*" onChange={e => setFile(e.target.files?.[0] ?? null)} />
          {file ? <><b>{file.name}</b><span>{(file.size / 1e6).toFixed(1)} MB</span></> :
            <><b>Drop an audio or video file</b><span>or click to choose. Longer recordings with two or more aircraft overhead work best.</span></>}
        </label>
        <h3>What you know <span className="muted">(all optional now; a date is needed to search)</span></h3>
        <HintsForm hints={hints} budget={budget} onChange={setHints} onBudget={setBudget} />
        {err && <div className="note bad">{err}</div>}
        <button className="primary wide" disabled={!file || busy} onClick={async () => {
          setBusy(true); setErr(null)
          try { const c = await api.create(file!, hints, budget); window.location.hash = `#/case/${c.case_id}` }
          catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
        }}>{busy ? 'Uploading…' : 'Next step: evaluate content'}</button>
      </section>
      <div className="stack">
        <section className="panel">
          <h2>Cases</h2>
          {list.length === 0 && <p className="muted">None yet.</p>}
          <ul className="cases">
            {list.map(c => (
              <li key={c.case_id}><a href={`#/case/${c.case_id}`}>{c.filename}</a>
                <span className="muted">{new Date(c.created * 1000).toLocaleString()}</span>
                {c.verdict && <span className={`pill v-${c.verdict}`}>{c.verdict.replace('_', ' ')}</span>}
                <button className="ghost small push" onClick={async () => {
                  if (!window.confirm(`Delete case ${c.filename} (${c.case_id}) and its files? Flight data is kept. This cannot be undone.`)) return
                  await api.deleteCase(c.case_id); setList(l => l.filter(x => x.case_id !== c.case_id)); setTick(t => t + 1)
                }}>Delete</button></li>
            ))}
          </ul>
        </section>
        <StoragePanel key={tick} />
      </div>
    </div>
  )
}

const STEP_LABEL: Record<string, string> = {
  open_case: 'Open the file', build_spectrogram: 'Build the spectrogram', detect_tracks: 'Find descending curves',
  find_thunder: 'Listen for thunder', review_tracks: 'AI review of the curves', gate_case: 'Decide: clear or needs review', publish_review_packet: 'Prepare the review',
  load_confirmed: 'Load confirmed curves', plan_search: 'Plan the search', thunder_prepass: 'Match thunder to lightning', fetch_flights: 'Get flight data',
  fetch_weather: 'Get weather', search_candidates: 'Match flight pairs', corroborate: 'Check with other aircraft',
  render_evidence: 'Draw the heatmap', publish_result: 'Verdict',
}

/** One or two plain sentences per workflow step, shown under its name. */
const STEP_HELP: Record<string, string> = {
  open_case: 'Copies your file into its own case folder and reads how long it is.',
  build_spectrogram: 'Turns the sound into a picture of pitch over time (40–400 Hz), where propeller hum shows up as lines, and evens out the background so faint lines stand out.',
  detect_tracks: 'Follows every line that slides down in pitch, the "smile" an aircraft makes as it flies past, and fits the ideal flyover curve to each. That fit gives its speed and how close it came.',
  find_thunder: 'Measures loudness in the 20–250 Hz band, where thunder rumbles, and counts rumble-shaped bursts. Four or more make thunder a usable clue.',
  review_tracks: 'An AI reviewer (GPT-5.6) looks at each curve and decides whether it is an aircraft, a steady machine hum or something else, and says what a person should double-check.',
  gate_case: 'If two curves are clearly aircraft heard at different times, the search can start on its own; otherwise you are asked to review them.',
  publish_review_packet: 'Saves the curves, the reviewer\'s notes and the decision for the review screen.',
  load_confirmed: 'Loads the two aircraft curves to search with, plus the others used to double-check.',
  plan_search: 'Turns your timezone and dates into the flight-data days to search and the window the recording could have started in, then estimates the time it will take.',
  thunder_prepass: 'If the recording has thunder: downloads that day\'s lightning flashes from NOAA\'s GOES satellites and finds where, and when, the rumbles would have been heard in that order and loudness. A confident match narrows the aircraft search to that area and a 3-minute start window.',
  fetch_flights: 'Downloads that day\'s public flight-tracking archive (adsb.lol, 3.9 GB per day) and keeps propeller and unknown aircraft over the search area. Cached for later cases.',
  fetch_weather: 'Gets air temperatures by altitude for that day: the speed of sound depends on them.',
  search_candidates: 'For every pair of flights, finds the places that would have heard them exactly as far apart in time as your two curves, drops places where another aircraft should have been heard but was not, then replays the sound each place would hear and keeps the best matches.',
  corroborate: 'At the 12 best places, checks whether other aircraft in the flight data explain other curves in your recording. A real place usually explains more than the two it was found with.',
  render_evidence: 'Draws the 100 m heatmap of how well each spot matches, the two flight tracks, and the recorded curves against the predicted ones.',
  publish_result: 'Gives the verdict (strong, plausible, inconclusive or no match) with the reasons.',
}

function CasePage({ id }: { id: string }) {
  const [c, setC] = useState<Case | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [showReview, setShowReview] = useState(false)
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let alive = true
    let retry: number | undefined
    api.get(id).then(x => { if (alive) { setC(x); setErr(null) } }).catch(e => {
      if (!alive) return
      setErr(e.message)                     // keep the last good state and try again
      retry = window.setTimeout(() => setTick(x => x + 1), 4000)
    })
    return () => { alive = false; if (retry) clearTimeout(retry) }
  }, [id, tick])
  const running = (w: string) => ['running', 'pending', 'queued', 'scheduled'].some(s => c?.run_state?.[w]?.status.includes(s))
  useEffect(() => {
    if (!c) return
    const needPoll = running('detect') || running('locate') || (c.runs.locate && !c.result)
    if (!needPoll) return
    const t = window.setTimeout(() => setTick(x => x + 1), 2500)
    return () => clearTimeout(t)
  }, [c])
  if (!c) return <div className={`panel ${err ? 'bad' : 'muted'}`}>{err ? `${err} (retrying…)` : 'Loading…'}</div>

  const failed = (w: string) => ['fail', 'error', 'cancel'].some(s => c.run_state?.[w]?.status.includes(s))
  const title = <div className="case-title"><h2>{c.filename}</h2><span className="muted">case {c.case_id}</span></div>

  if (!c.review) {
    return <>{title}<Steps label="Finding aircraft curves" state={c.run_state?.detect} failed={failed('detect')} /></>
  }
  if (c.runs.locate && !c.result && !showReview) {
    return <>{title}
      <Steps label="Searching flight data" state={c.run_state?.locate} failed={failed('locate')} log={c.progress}
        onCancel={() => api.cancel(c.case_id, 'locate').then(() => setTick(x => x + 1))} />
      <button className="ghost" onClick={() => setShowReview(true)}>Show the curves</button></>
  }
  if (c.result && !showReview) return <>{title}<Result c={c} res={c.result} onReview={() => setShowReview(true)} /></>
  return <>{title}
    {(c.result || c.runs.locate) && <button className="ghost" onClick={() => setShowReview(false)}>{c.result ? 'Back to the result' : 'Back to progress'}</button>}
    <Review c={c} packet={c.review} onStarted={() => { setShowReview(false); setTick(x => x + 1) }} /></>
}

function Steps({ label, state, failed, log, onCancel }: {
  label: string; state?: Case['run_state'] extends Record<string, infer R> | undefined ? R : never; failed: boolean; log?: string[]; onCancel?: () => void
}) {
  return (
    <section className="panel progress">
      <div className="panel-head"><h3>{label}</h3>{onCancel && !failed && <button className="ghost" onClick={onCancel}>Cancel</button>}</div>
      <ol className="steps">
        {(state?.steps ?? []).map(s => (
          <li key={s.node} className={s.status}>
            <i />
            <div className="step-text">
              <div>{STEP_LABEL[s.node] ?? s.node}
                {s.started_at && s.ended_at && s.ended_at > s.started_at ? <span className="muted"> · {Math.round(s.ended_at - s.started_at)} s</span> : null}</div>
              {STEP_HELP[s.node] && <div className="step-help">{STEP_HELP[s.node]}</div>}
            </div>
          </li>
        ))}
      </ol>
      {failed && <div className="note bad">The run {state?.status}. {state?.error ?? 'See the operator UI at http://127.0.0.1:7535 for details.'}</div>}
      {log && log.length > 0 && <pre className="log">{log.join('\n')}</pre>}
    </section>
  )
}
