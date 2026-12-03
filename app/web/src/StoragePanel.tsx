import { useEffect, useState } from 'react'
import { api, fmtB, Storage } from './api'

/** Downloaded flight data, weather and case folders, with delete buttons. */
export function StoragePanel({ onChanged }: { onChanged?: () => void }) {
  const [st, setSt] = useState<Storage | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const load = () => api.storage().then(setSt).catch(e => setMsg(e.message))
  useEffect(() => { load() }, [])
  if (!st) return null
  const flights = st.flight_files.reduce((a, f) => a + f.bytes, 0)
  const del = async (name: string, used: string[]) => {
    const note = used.length ? `It was used by ${used.length} case(s); a new search on that day will download it again.` : ''
    if (!window.confirm(`Delete flight data ${name}? ${note} This cannot be undone.`)) return
    const r = await api.deleteFlightFile(name); setMsg(`Freed ${fmtB(r.freed_bytes)}.`); load(); onChanged?.()
  }
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Downloaded data</h2>
        <span className="muted">{fmtB(flights + st.weather_bytes)} · {fmtB(st.free_bytes)} free on disk</span>
      </div>
      {st.flight_files.length === 0 && <p className="muted">No flight data cached.</p>}
      <table className="cands storage">
        <tbody>
          {st.flight_files.map(f => (
            <tr key={f.name}>
              <td>{f.day}</td>
              <td className="muted">{f.box.map(x => x.toFixed(1)).join(' ')}</td>
              <td>{f.linked ? 'link' : fmtB(f.bytes)}</td>
              <td className="muted">{f.cases.length ? `${f.cases.length} case${f.cases.length > 1 ? 's' : ''}` : 'unused'}</td>
              <td><button className="ghost small" onClick={() => del(f.name, f.cases)}>Delete</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      {msg && <div className="note">{msg}</div>}
      <p className="muted small">Each searched day keeps a cut of the adsb.lol archive for the searched area so another case on the same day is fast. Delete it once a match is confirmed.</p>
    </section>
  )
}
