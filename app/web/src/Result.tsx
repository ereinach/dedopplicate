import maplibregl from 'maplibre-gl'
import { useEffect, useRef, useState } from 'react'
import { api, Case, fmtB, LocateResult } from './api'
import { OSM_STYLE } from './RegionMap'

const VERDICT: Record<string, { label: string; cls: string; text: string }> = {
  strong: { label: 'Strong match', cls: 'ok', text: 'One place explains the curves clearly better than any other.' },
  plausible: { label: 'Plausible match', cls: 'warn', text: 'The best place leads, but not by a wide margin.' },
  inconclusive: { label: 'Inconclusive', cls: 'warn', text: 'Several places explain the curves about equally well.' },
  no_match: { label: 'No match', cls: 'bad', text: 'Nothing in the searched area and dates reproduces the curves.' },
  refused: { label: 'Not searched', cls: 'bad', text: 'The search was refused before it started.' },
}

export function Result({ c, res, onReview }: { c: Case; res: LocateResult; onReview: () => void }) {
  const el = useRef<HTMLDivElement>(null)
  const v = VERDICT[res.verdict]
  useEffect(() => {
    const th = res.thunder
    const center = res.best ? [res.best.lon, res.best.lat] : th ? [th.lon, th.lat] : null
    if (!center || !el.current) return
    const m = new maplibregl.Map({ container: el.current, style: OSM_STYLE, center: center as [number, number], zoom: res.best ? 13 : 9 })
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }))
    m.addControl(new maplibregl.ScaleControl({ unit: 'metric' }))
    m.on('load', async () => {
      if (res.heatmap) {
        const h = res.heatmap
        m.addSource('heat', { type: 'image', url: `/files/${c.case_id}/${h.url}?v=${c.runs.locate}`,
          coordinates: [[h.west, h.north], [h.east, h.north], [h.east, h.south], [h.west, h.south]] })
        m.addLayer({ id: 'heat', type: 'raster', source: 'heat', paint: { 'raster-opacity': 0.8, 'raster-resampling': 'nearest' } })
      }
      if (res.tracks_geojson) {
        const gj = await fetch(`/files/${c.case_id}/${res.tracks_geojson}`).then(r => r.json())
        m.addSource('tr', { type: 'geojson', data: gj })
        m.addLayer({ id: 'tr-line', type: 'line', source: 'tr', filter: ['==', '$type', 'LineString'],
          paint: { 'line-color': ['match', ['get', 'role'], 'A', '#1c7ed6', '#2b8a3e'], 'line-width': 2.5, 'line-dasharray': [2, 1] } })
        m.addLayer({ id: 'cand', type: 'circle', source: 'tr', filter: ['==', '$type', 'Point'],
          paint: { 'circle-radius': 4, 'circle-color': '#fff', 'circle-stroke-color': '#495057', 'circle-stroke-width': 1.5 } })
      }
      if (th) {
        const r = th.region
        m.addSource('thunder', { type: 'geojson', data: { type: 'Feature', properties: {}, geometry: { type: 'Polygon',
          coordinates: [[[r.west, r.south], [r.east, r.south], [r.east, r.north], [r.west, r.north], [r.west, r.south]]] } } })
        m.addLayer({ id: 'thunder-fill', type: 'fill', source: 'thunder', paint: { 'fill-color': '#f59f00', 'fill-opacity': 0.08 } })
        m.addLayer({ id: 'thunder-line', type: 'line', source: 'thunder', paint: { 'line-color': '#f59f00', 'line-width': 2, 'line-dasharray': [3, 2] } })
        new maplibregl.Marker({ color: '#f59f00' }).setLngLat([th.lon, th.lat]).setPopup(new maplibregl.Popup().setText('Thunder best match')).addTo(m)
        if (!res.best) m.fitBounds([[r.west, r.south], [r.east, r.north]], { padding: 40, duration: 0 })
      }
      if (res.best) new maplibregl.Marker({ color: '#e03131' }).setLngLat([res.best.lon, res.best.lat]).addTo(m)
    })
    return () => m.remove()
  }, [res])

  const b = res.best
  const [purged, setPurged] = useState<string | null>(null)
  return (
    <div className="result">
      <div className="result-map">
        {b || res.thunder ? <div ref={el} className="map" /> : <div className="map empty">No location to show.</div>}
      </div>
      <aside className="panel side">
        <div className={`verdict ${v.cls}`}><b>{v.label}</b><span>{v.text}</span></div>
        {b && (
          <>
            <div className="coords">
              <div className="big">{b.lat.toFixed(5)}, {b.lon.toFixed(5)}</div>
              <a href={`https://www.openstreetmap.org/?mlat=${b.lat}&mlon=${b.lon}#map=16/${b.lat}/${b.lon}`} target="_blank" rel="noreferrer">Open in OpenStreetMap</a>
            </div>
            <dl className="kv">
              <dt>Recording start</dt><dd>{b.start_utc.replace('T', ' ').slice(0, 19)} UTC</dd>
              <dt>First aircraft</dt><dd>{b.aircraft_a} · {b.rms_a.toFixed(2)} Hz</dd>
              <dt>Second aircraft</dt><dd>{b.aircraft_b} · {b.rms_b.toFixed(2)} Hz</dd>
              <dt>Curve mismatch</dt><dd>{b.fit_rms_hz.toFixed(2)} Hz rms</dd>
              {res.heatmap && <><dt>Precision</dt><dd>±{Math.round(res.heatmap.within_20pct_m)} m (cells within 20% of best)</dd></>}
              <dt>Other curves explained</dt>
              <dd>{b.explained.length ? b.explained.map(e => `${e.track} by ${e.icao} (${e.type ?? '?'}, ${e.rms.toFixed(2)} Hz)`).join('; ') : 'none'}</dd>
            </dl>
          </>
        )}
        {res.thunder && (
          <dl className="kv thunder-kv">
            <dt>Thunder match</dt><dd>{res.thunder.lat.toFixed(3)}, {res.thunder.lon.toFixed(3)} · similarity {res.thunder.score.toFixed(2)}</dd>
            <dt>Thunder area</dt><dd>dashed orange box ({res.thunder.confident ? 'confident' : 'not confident'})</dd>
          </dl>
        )}
        <h4>Why</h4>
        <ul className="why">{res.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
        {res.candidates.length > 1 && (
          <>
            <h4>Other candidates</h4>
            <table className="cands">
              <thead><tr><th>#</th><th>Place</th><th>Hz</th><th>explained</th></tr></thead>
              <tbody>
                {res.candidates.slice(0, 8).map(k => (
                  <tr key={k.rank}><td>{k.rank}</td><td>{k.lat.toFixed(3)}, {k.lon.toFixed(3)}</td><td>{k.fit_rms_hz.toFixed(2)}</td><td>{k.explained.length}</td></tr>
                ))}
              </tbody>
            </table>
          </>
        )}
        {res.curves_png && (
          <>
            <h4>Recorded curves vs flight data</h4>
            <img className="curves" src={`/files/${c.case_id}/${res.curves_png}?v=${c.runs.locate}`} alt="Recorded curves with the model predicted from flight data" />
          </>
        )}
        <button className="ghost wide" onClick={onReview}>Back to the curves</button>
        <button className="ghost wide" disabled={!!purged} onClick={async () => {
          if (!window.confirm('Delete the flight data downloaded for this search? The result and map stay; a new search on these days would download it again. This cannot be undone.')) return
          try { const r = await api.purgeCaseFlights(c.case_id); setPurged(r.deleted.length ? `Deleted ${r.deleted.length} file(s), freed ${fmtB(r.freed_bytes)}.` : 'Nothing to delete: no cached flight data for this search.') }
          catch (e) { setPurged((e as Error).message) }
        }}>Match confirmed: delete this search's flight data</button>
        {purged && <div className="note">{purged}</div>}
      </aside>
    </div>
  )
}
