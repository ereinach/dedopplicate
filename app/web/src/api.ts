export type Region = { south: number; north: number; west: number; east: number }
export type Hints = {
  timezone?: string | null
  date_start?: string | null
  date_end?: string | null
  start_utc_earliest?: string | null
  start_utc_latest?: string | null
  region?: Region | null
}
export type Budget = { max_days: number; max_area_km2: number; max_minutes: number }
export type Track = {
  track_id: string; source: 'auto' | 'manual'; t: number[]; f: number[]
  t_start: number; t_end: number; f_start: number; f_end: number; drop_hz: number
  t0: number; speed_ms: number; slant_m: number; f0: number; fit_rms_hz: number; contrast_db: number
  harmonics: number[]; overlaps: string[]; tone_crossings: number[]
}
export type Tone = { f: number; t_start: number; t_end: number }
export type Proposal = { track_id: string; label: string; confidence: number; reason: string }
export type Cost = {
  days: string[]; area_km2: number; minutes: number; download_gb: number
  cached_days: string[]; over_budget: boolean; reason?: string | null
}
export type Tile = { file: string; t_start: number; t_end: number; width: number }
export type Spectrogram = {
  duration_s: number; f_min: number; f_max: number; df: number; hop_s: number; n_bins: number; tiles: Tile[]
}
export type LocateRequest = { case_id: string; events: Track[]; hints: Hints; budget: Budget; thunder?: boolean }
export type ThunderClues = { usable: boolean; n_bursts: number; bursts: { t: number; db: number; dur: number }[]; note: string }
export type ThunderSummary = { lat: number; lon: number; score: number; start: number; runner_up: number; confident: boolean; region: Region; n_flashes: number }
export type ReviewPacket = {
  case_id: string; decision: 'clear' | 'ambiguous' | 'insufficient' | 'refused'; reasons: string[]
  spectrogram: Spectrogram; tracks: { duration_s: number; tracks: Track[]; tones: Tone[] }
  review: { proposals: Proposal[]; ambiguities: string[]; summary: string }
  cost: Cost | null; locate_request: LocateRequest | null; thunder?: ThunderClues | null
}
export type Candidate = {
  rank: number; lat: number; lon: number; day: string; fit_rms_hz: number; rms_a: number; rms_b: number
  start_utc: string; aircraft_a: string; aircraft_b: string; corroboration_z: number
  corroborating: { z: number; icao: string; type: string; slant_m: number; audio_t: number }[]
  explained: { track: string; rms: number; icao: string; type: string; dt: number }[]
}
export type LocateResult = {
  case_id: string; verdict: 'strong' | 'plausible' | 'inconclusive' | 'no_match' | 'refused'
  reasons: string[]; best: Candidate | null; candidates: Candidate[]
  heatmap: { url: string; west: number; south: number; east: number; north: number; within_20pct_m: number; within_2x_m: number } | null
  tracks_geojson: string | null; curves_png: string | null; searched: Record<string, unknown>; thunder?: ThunderSummary | null
}
export type RunState = { status: string; steps: { node: string; status: string; started_at?: number; ended_at?: number }[]; error?: string | null }
export type Case = {
  case_id: string; created: number; filename: string; hints: Hints; budget: Budget
  runs: Record<string, string>; events: { at: number; what: string; auto?: boolean }[]
  run_state?: Record<string, RunState>; review?: ReviewPacket | null; result?: LocateResult | null; progress?: string[]
}

export type FlightFile = { name: string; day: string; box: number[]; bytes: number; linked: boolean; cases: string[] }
export type Storage = { flight_files: FlightFile[]; weather_bytes: number; cases: { case_id: string; bytes: number }[]; free_bytes: number }
export const fmtB = (b: number) => b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.round(b / 1e6)} MB`

async function j<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let msg = r.statusText
    try { msg = (await r.json()).detail ?? msg } catch { /* not json */ }
    throw new Error(msg)
  }
  return r.json()
}

export const api = {
  list: () => fetch('/api/cases').then(j<{ case_id: string; filename: string; created: number; verdict: string | null }[]>),
  get: (id: string) => fetch(`/api/cases/${id}`).then(j<Case>),
  create: (file: File, hints: Hints, budget: Partial<Budget>) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('hints', JSON.stringify(hints))
    fd.append('budget', JSON.stringify(budget))
    return fetch('/api/cases', { method: 'POST', body: fd }).then(j<Case>)
  },
  hints: (id: string, hints: Hints, budget: Budget) =>
    fetch(`/api/cases/${id}/hints`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hints, budget }) })
      .then(j<{ hints: Hints; cost: Cost | null }>),
  retrack: (id: string, box: { t_start: number; t_end: number; f_start: number; f_end: number; track_id: string }) =>
    fetch(`/api/cases/${id}/retrack`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(box) })
      .then(j<{ ok: boolean; message: string; track: Track | null }>),
  locate: (id: string, request: LocateRequest, auto = false) =>
    fetch(`/api/cases/${id}/locate`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ request, auto }) })
      .then(j<Case>),
  redetect: (id: string) => fetch(`/api/cases/${id}/redetect`, { method: 'POST' }).then(j<Case>),
  storage: () => fetch('/api/storage').then(j<Storage>),
  deleteFlightFile: (name: string) => fetch(`/api/storage/flights/${name}`, { method: 'DELETE' }).then(j<{ freed_bytes: number }>),
  purgeCaseFlights: (id: string) => fetch(`/api/cases/${id}/purge-flight-data`, { method: 'POST' }).then(j<{ deleted: string[]; freed_bytes: number }>),
  deleteCase: (id: string) => fetch(`/api/cases/${id}`, { method: 'DELETE' }).then(j<{ freed_bytes: number }>),
  cancel: (id: string, which: string) => fetch(`/api/cases/${id}/cancel/${which}`, { method: 'POST' }).then(j<{ ok: boolean }>),
}

export const fmtS = (s: number) => {
  const m = Math.floor(s / 60), r = Math.round(s % 60)
  return `${m}:${String(r).padStart(2, '0')}`
}

export const BROWSER_TZ = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC' } catch { return 'UTC' } })()
export const TIMEZONES: string[] = (() => {
  try { const z = (Intl as unknown as { supportedValuesOf: (k: string) => string[] }).supportedValuesOf('timeZone'); return z.includes('UTC') ? z : ['UTC', ...z] }
  catch { return ['UTC', 'America/New_York', 'America/Chicago', 'America/Denver', 'America/Los_Angeles', 'Europe/London', 'Europe/Paris'] }
})()
