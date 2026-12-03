import { BROWSER_TZ, Budget, Cost, Hints, Region, TIMEZONES } from './api'
import { RegionMap } from './RegionMap'

const num = (s: string) => (s === '' ? NaN : Number(s))

export function HintsForm({ hints, budget, cost, onChange, onBudget }: {
  hints: Hints; budget: Budget; cost?: Cost | null
  onChange: (h: Hints) => void; onBudget?: (b: Budget) => void
}) {
  const r = hints.region
  const setR = (k: keyof Region, v: string) => {
    const base: Region = r ?? { south: NaN, north: NaN, west: NaN, east: NaN }
    const nr = { ...base, [k]: num(v) }
    onChange({ ...hints, region: Object.values(nr).every(x => Number.isFinite(x)) ? nr : (nr as Region) })
  }
  const toLocal = (iso?: string | null) => (iso ? iso.slice(0, 16) : '')
  const fromLocal = (s: string) => (s ? `${s}:00` : null)        // local to the chosen timezone
  const tz = hints.timezone ?? 'UTC'
  return (
    <div className="hints">
      <label className="tz">Timezone of the dates and times below
        <select value={tz} onChange={e => onChange({ ...hints, timezone: e.target.value })}>
          {!TIMEZONES.includes(tz) && <option value={tz}>{tz}</option>}
          {TIMEZONES.map(z => <option key={z} value={z}>{z.replace(/_/g, ' ')}{z === BROWSER_TZ ? ' (this computer)' : ''}</option>)}
        </select>
      </label>
      <div className="row2">
        <label>First possible date<input type="date" value={hints.date_start ?? ''} onChange={e => onChange({ ...hints, date_start: e.target.value || null })} /></label>
        <label>Last possible date<input type="date" value={hints.date_end ?? ''} onChange={e => onChange({ ...hints, date_end: e.target.value || null })} /></label>
      </div>
      <div className="row2">
        <label>Recording started after (optional)<input type="datetime-local" value={toLocal(hints.start_utc_earliest)} onChange={e => onChange({ ...hints, start_utc_earliest: fromLocal(e.target.value) })} /></label>
        <label>…and before (UTC, optional)<input type="datetime-local" value={toLocal(hints.start_utc_latest)} onChange={e => onChange({ ...hints, start_utc_latest: fromLocal(e.target.value) })} /></label>
      </div>
      <div className="label">Search area <span className="muted">(optional: leave empty to search the whole continental US)</span></div>
      <RegionMap value={r && Object.values(r).every(x => Number.isFinite(x)) ? r : null} onChange={nr => onChange({ ...hints, region: nr })} />
      <div className="row4">
        {(['south', 'north', 'west', 'east'] as const).map(k => (
          <label key={k}>{k}<input type="number" step="0.01" value={r && Number.isFinite(r[k]) ? r[k] : ''} onChange={e => setR(k, e.target.value)} /></label>
        ))}
      </div>
      {r && <button type="button" className="ghost small" onClick={() => onChange({ ...hints, region: null })}>Clear area (search the whole US)</button>}
      {onBudget && (
        <details>
          <summary>Limits</summary>
          <div className="row3">
            <label>Max days<input type="number" value={budget.max_days} onChange={e => onBudget({ ...budget, max_days: +e.target.value })} /></label>
            <label>Max area km²<input type="number" value={budget.max_area_km2} onChange={e => onBudget({ ...budget, max_area_km2: +e.target.value })} /></label>
            <label>Max minutes<input type="number" value={budget.max_minutes} onChange={e => onBudget({ ...budget, max_minutes: +e.target.value })} /></label>
          </div>
        </details>
      )}
      {cost && (
        <div className={`cost ${cost.over_budget ? 'bad' : ''}`}>
          {cost.days.length} day{cost.days.length > 1 ? 's' : ''} · {Math.round(cost.area_km2).toLocaleString()} km² ·
          about {Math.round(cost.minutes)} min{cost.download_gb > 0 ? ` · ${cost.download_gb} GB to download` : ' · flight data cached'}
          {cost.over_budget && <div>{cost.reason}</div>}
        </div>
      )}
    </div>
  )
}
