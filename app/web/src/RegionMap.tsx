import maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { useEffect, useRef, useState } from 'react'
import { Region } from './api'

export const OSM_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {
    osm: {
      type: 'raster', tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'], tileSize: 256,
      attribution: '© OpenStreetMap contributors', maxzoom: 19,
    },
  },
  layers: [{ id: 'osm', type: 'raster', source: 'osm', paint: { 'raster-saturation': -0.6, 'raster-opacity': 0.9 } }],
}

const boxGeo = (r: Region) => ({
  type: 'Feature' as const, properties: {},
  geometry: { type: 'Polygon' as const, coordinates: [[[r.west, r.south], [r.east, r.south], [r.east, r.north], [r.west, r.north], [r.west, r.south]]] },
})

/** Small map to draw the search area: click "Draw area", then drag a rectangle. */
export function RegionMap({ value, onChange }: { value: Region | null; onChange: (r: Region) => void }) {
  const el = useRef<HTMLDivElement>(null)
  const map = useRef<maplibregl.Map | null>(null)
  const [drawing, setDrawing] = useState(false)
  const start = useRef<maplibregl.LngLat | null>(null)

  useEffect(() => {
    const m = new maplibregl.Map({ container: el.current!, style: OSM_STYLE, center: [-96, 39], zoom: 3 })
    m.on('load', () => {
      m.addSource('box', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } })
      m.addLayer({ id: 'box-fill', type: 'fill', source: 'box', paint: { 'fill-color': '#1c7ed6', 'fill-opacity': 0.12 } })
      m.addLayer({ id: 'box-line', type: 'line', source: 'box', paint: { 'line-color': '#1c7ed6', 'line-width': 2 } })
      if (value) {
        (m.getSource('box') as maplibregl.GeoJSONSource).setData(boxGeo(value))
        m.fitBounds([[value.west, value.south], [value.east, value.north]], { padding: 30, duration: 0 })
      }
    })
    map.current = m
    return () => m.remove()
  }, [])

  useEffect(() => {
    const m = map.current
    if (!m || !m.isStyleLoaded() || !value) return
    (m.getSource('box') as maplibregl.GeoJSONSource)?.setData(boxGeo(value))
  }, [value])

  useEffect(() => {
    const m = map.current
    if (!m) return
    if (!drawing) { m.dragPan.enable(); return }
    m.dragPan.disable()
    const down = (e: maplibregl.MapMouseEvent) => { start.current = e.lngLat }
    const move = (e: maplibregl.MapMouseEvent) => {
      if (!start.current) return
      const a = start.current, b = e.lngLat
      const r = { south: Math.min(a.lat, b.lat), north: Math.max(a.lat, b.lat), west: Math.min(a.lng, b.lng), east: Math.max(a.lng, b.lng) }
      ;(m.getSource('box') as maplibregl.GeoJSONSource).setData(boxGeo(r))
    }
    const up = (e: maplibregl.MapMouseEvent) => {
      if (!start.current) return
      const a = start.current, b = e.lngLat
      start.current = null; setDrawing(false)
      const rnd = (x: number) => Math.round(x * 100) / 100
      onChange({ south: rnd(Math.min(a.lat, b.lat)), north: rnd(Math.max(a.lat, b.lat)), west: rnd(Math.min(a.lng, b.lng)), east: rnd(Math.max(a.lng, b.lng)) })
    }
    m.on('mousedown', down); m.on('mousemove', move); m.on('mouseup', up)
    return () => { m.off('mousedown', down); m.off('mousemove', move); m.off('mouseup', up) }
  }, [drawing])

  return (
    <div className="region-map">
      <div ref={el} className="map small" />
      <button type="button" className={drawing ? 'primary' : 'ghost'} onClick={() => setDrawing(d => !d)}>
        {drawing ? 'Drag on the map…' : 'Draw area'}
      </button>
    </div>
  )
}
