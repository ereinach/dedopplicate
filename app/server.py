"""Review app backend: uploads, case state, and wiring between the Avalanche workflows.

Runs on 127.0.0.1:8765. Starts runs on the local operator's REST API (127.0.0.1:7535).
Serves the built React app from app/web/dist and case files under /files/<case_id>/.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from dedopplicate import cases
from dedopplicate import data as D
from dedopplicate.contracts import Budget, Hints, LocateRequest

OPERATOR = os.environ.get('DEDOPPLICATE_OPERATOR', 'http://127.0.0.1:7535/api/v1')
FLOWS = {'detect': 'detect/flow.py::detect', 'retrack': 'retrack/flow.py::retrack',
         'locate': 'locate/flow.py::locate_recording'}
ROOT = Path(__file__).resolve().parent
DIST = ROOT / 'web' / 'dist'

api = FastAPI(title='Dedopplicate review app')


# ------------------------------------------------------------------ helpers
def _case_json(cid) -> Path:
    return cases.case_dir(cid) / 'case.json'


def _load(cid) -> dict:
    p = _case_json(cid)
    if not p.exists():
        raise HTTPException(404, f'unknown case {cid}')
    return json.loads(p.read_text())


def _save(c: dict):
    _case_json(c['case_id']).write_text(json.dumps(c, indent=1))


def _start(flow: str, payload: dict, attempts: int = 4) -> str:
    """Submit a run and make sure it actually starts. The operator reloads its workflows whenever
    a source file in the project changes; a run submitted during a reload fails before its first
    step. Such runs are resubmitted after a short wait."""
    for k in range(attempts):
        r = httpx.post(f'{OPERATOR}/runs', json={'workflow_selector': FLOWS[flow], 'input_json': payload}, timeout=30)
        if r.status_code >= 300:
            raise HTTPException(502, f'operator refused the run: {r.text[:400]}')
        rid = r.json()['run_id']
        for _ in range(40):                       # up to ~10 s to see the first step start
            try:
                s = httpx.get(f'{OPERATOR}/runs/{rid}', timeout=10).json()
            except (httpx.HTTPError, ValueError):
                time.sleep(0.25); continue
            summ = s.get('summary') or {}
            started = any(n.get('status') not in (None, 'pending') for n in s.get('nodes') or [])
            if started or summ.get('status') in ('running', 'succeeded'):
                return rid
            if summ.get('status') == 'failed':
                break
            time.sleep(0.25)
        else:
            return rid                            # still queued: leave it to the operator
        time.sleep(3 + 3 * k)                     # failed before starting: wait out the reload, retry
    raise HTTPException(502, 'the operator kept failing to start the run; see its log')


def _run(run_id: str) -> dict:
    try:
        r = httpx.get(f'{OPERATOR}/runs/{run_id}', timeout=10)
        if r.status_code != 200:
            return dict(status='unknown')
        s = r.json()
    except httpx.HTTPError:
        return dict(status='operator_unreachable')
    summ = s.get('summary') or {}
    steps, err = [], None
    for v in s.get('nodes') or []:
        steps.append(dict(node=v.get('name') or v.get('node_id'), status=v.get('status'),
                          started_at=v.get('started_at'), ended_at=v.get('ended_at')))
        e = v.get('error') or v.get('failure')
        if e and err is None:
            err = e if isinstance(e, str) else json.dumps(e)[:800]
    return dict(status=str(summ.get('status') or 'unknown').lower(), steps=steps, error=err)


def _decode(n):
    """Operator output value tree -> plain JSON. Scalars are {kind, value}; mappings are
    {items: [[key, node], ...]}; sequences are {items: [node, ...]}."""
    if isinstance(n, dict):
        if 'kind' in n and 'value' in n and 'items' not in n:
            return n['value']
        if 'items' in n:
            it = n['items']
            if all(isinstance(x, list) and len(x) == 2 and isinstance(x[0], str) for x in it) and it:
                return {k: _decode(v) for k, v in it}
            return [_decode(x) for x in it]
        if 'value' in n:
            return _decode(n['value'])
    return n


def _output(run_id: str):
    r = httpx.get(f'{OPERATOR}/runs/{run_id}/output', timeout=10)
    if r.status_code != 200:
        return None
    return _decode(json.loads(r.json()['value']['value_json']))


def _start_detect(c: dict):
    c['runs']['detect'] = _start('detect', dict(case_id=c['case_id'], media_path=c['media_path'],
                                                hints=c['hints'], budget=c['budget']))
    c['events'].append(dict(at=time.time(), what='detect started'))


def _new_case(filename: str, hints: dict, budget: dict) -> dict:
    cid = dt.datetime.now().strftime('%Y%m%d-%H%M%S-') + secrets.token_hex(2)
    d = cases.case_dir(cid); d.mkdir(parents=True)
    Hints.model_validate(hints); Budget.model_validate(budget)
    return dict(case_id=cid, created=time.time(), filename=filename, hints=hints, budget=budget,
                runs={}, events=[], media_path=None)


# ------------------------------------------------------------------ cases
@api.post('/api/cases')
def create_case(file: UploadFile = File(...), hints: str = Form('{}'), budget: str = Form('{}')):
    c = _new_case(file.filename or 'upload', json.loads(hints or '{}'), json.loads(budget or '{}'))
    ext = Path(file.filename or '').suffix.lower()[:8]
    dst = cases.case_dir(c['case_id']) / f'media{ext}'
    with open(dst, 'wb') as fh:
        shutil.copyfileobj(file.file, fh, length=1 << 20)
    c['media_path'] = str(dst)
    _start_detect(c); _save(c)
    return c


@api.post('/api/cases/from-path')
def create_case_from_path(body: dict):
    """Local convenience for large files already on this machine."""
    src = Path(body['path']).expanduser()
    if not src.is_file():
        raise HTTPException(400, f'not a file: {src}')
    c = _new_case(src.name, body.get('hints') or {}, body.get('budget') or {})
    dst = cases.case_dir(c['case_id']) / f'media{src.suffix.lower()}'
    shutil.copyfile(src, dst)
    c['media_path'] = str(dst)
    _start_detect(c); _save(c)
    return c


@api.get('/api/cases')
def list_cases():
    out = []
    if cases.CASES_DIR.exists():
        for p in sorted(cases.CASES_DIR.glob('*/case.json'), reverse=True):
            c = json.loads(p.read_text())
            res = p.parent / 'result.json'
            v = json.loads(res.read_text()).get('verdict') if res.exists() else None
            out.append(dict(case_id=c['case_id'], filename=c['filename'], created=c['created'], verdict=v))
    return out


@api.get('/api/cases/{cid}')
def get_case(cid: str):
    c = _load(cid)
    d = cases.case_dir(cid)
    c['run_state'] = {k: _run(v) for k, v in c['runs'].items() if k in ('detect', 'locate')}
    for name in ('review', 'result'):
        p = d / f'{name}.json'
        c[name] = json.loads(p.read_text()) if p.exists() else None
    lg = d / 'locate' / 'progress.log'
    c['progress'] = lg.read_text().splitlines()[-12:] if lg.exists() else []
    return c


@api.post('/api/cases/{cid}/hints')
def update_hints(cid: str, body: dict):
    """Change hints in the review screen; returns the new cost estimate."""
    c = _load(cid)
    h = Hints.model_validate(body.get('hints') or c['hints'])
    b = Budget.model_validate(body.get('budget') or c['budget'])
    c['hints'] = h.model_dump(); c['budget'] = b.model_dump(); _save(c)
    est = cases.estimate_cost(h, b)
    return dict(hints=c['hints'], cost=est.model_dump() if est else None)


@api.post('/api/cases/{cid}/retrack')
def retrack(cid: str, body: dict):
    _load(cid)
    rid = _start('retrack', dict(case_id=cid, **{k: body[k] for k in ('t_start', 't_end', 'f_start', 'f_end')},
                                 track_id=body.get('track_id', 'M1')))
    for _ in range(120):
        st = _run(rid)['status']
        if st in ('succeeded', 'success', 'completed'):
            return _output(rid)
        if any(x in st for x in ('fail', 'cancel', 'error')):
            raise HTTPException(500, f'retrack {st}')
        time.sleep(0.5)
    raise HTTPException(504, 'retrack timed out')


@api.post('/api/cases/{cid}/locate')
def start_locate(cid: str, body: dict):
    c = _load(cid)
    req = LocateRequest.model_validate(body['request'])
    if req.case_id != cid:
        raise HTTPException(400, 'case id mismatch')
    c['hints'] = req.hints.model_dump(); c['budget'] = req.budget.model_dump()
    c['runs']['locate'] = _start('locate', dict(request=req.model_dump()))
    c['events'].append(dict(at=time.time(), what='locate started', auto=bool(body.get('auto'))))
    res = cases.case_dir(cid) / 'result.json'
    if res.exists():
        res.unlink()
    _save(c)
    return c


@api.post('/api/cases/{cid}/cancel/{which}')
def cancel(cid: str, which: str):
    c = _load(cid)
    rid = c['runs'].get(which)
    if not rid:
        raise HTTPException(404, 'no such run')
    r = httpx.post(f'{OPERATOR}/runs/{rid}/cancel', timeout=10)
    return JSONResponse(dict(ok=r.status_code < 300))


@api.post('/api/cases/{cid}/redetect')
def redetect(cid: str):
    """Run detection again (e.g. after a detector change); the review packet is replaced."""
    c = _load(cid)
    for name in ('review.json', 'tracks.json'):
        p = cases.case_dir(cid) / name
        if p.exists():
            p.unlink()
    c['runs'].pop('locate', None)
    if c.get('budget', {}).get('max_area_km2') == 40000:      # old default; the area limit is now time-based
        c['budget'] = Budget().model_dump()
    _start_detect(c); _save(c)
    return c


# ------------------------------------------------------------------ storage
def _size(p: Path) -> int:
    if p.is_symlink() or not p.exists():
        return 0
    if p.is_file():
        return p.stat().st_size
    return sum(x.stat().st_size for x in p.rglob('*') if x.is_file() and not x.is_symlink())


def _flight_files():
    d = D.DATA_DIR / 'adsb'
    out = []
    for p in sorted(d.glob('*.pkl')) if d.exists() else []:
        day, s, n, w, e = p.stem.split('_')[:5]
        out.append(dict(name=p.name, day=day, box=[float(s), float(n), float(w), float(e)],
                        bytes=_size(p), linked=p.is_symlink()))
    return out


def _uses(cid: str):
    """Flight-data files a case's search read: same days, box covering the case's area."""
    res = cases.case_dir(cid) / 'result.json'
    if not res.exists():
        return []
    sr = json.loads(res.read_text()).get('searched') or {}
    days, box = set(sr.get('days') or []), sr.get('box')
    if not box:
        return []
    return [f for f in _flight_files() if f['day'] in days and f['box'][0] <= box[0] and f['box'][1] >= box[1]
            and f['box'][2] <= box[2] and f['box'][3] >= box[3]]


@api.get('/api/storage')
def storage():
    files = _flight_files()
    users = {}
    if cases.CASES_DIR.exists():
        for p in cases.CASES_DIR.glob('*/case.json'):
            for f in _uses(p.parent.name):
                users.setdefault(f['name'], []).append(p.parent.name)
    for f in files:
        f['cases'] = sorted(users.get(f['name'], []))
    case_sizes = [dict(case_id=p.parent.name, bytes=_size(p.parent)) for p in
                  sorted(cases.CASES_DIR.glob('*/case.json'))] if cases.CASES_DIR.exists() else []
    return dict(flight_files=files, weather_bytes=_size(D.DATA_DIR / 'wx'), cases=case_sizes,
                free_bytes=shutil.disk_usage(D.DATA_DIR if D.DATA_DIR.exists() else ROOT).free)


@api.delete('/api/storage/flights/{name}')
def delete_flight_file(name: str):
    p = (D.DATA_DIR / 'adsb' / name)
    if p.parent.resolve() != (D.DATA_DIR / 'adsb').resolve() or not p.name.endswith('.pkl') or not (p.exists() or p.is_symlink()):
        raise HTTPException(404)
    freed = _size(p)
    p.unlink()          # a symlink is removed, never its target
    return dict(deleted=name, freed_bytes=freed)


@api.post('/api/cases/{cid}/purge-flight-data')
def purge_case_flight_data(cid: str):
    """Delete the downloaded flight data this case's search used, once the match is confirmed."""
    _load(cid)
    gone = [delete_flight_file(f['name']) for f in _uses(cid)]
    return dict(deleted=[g['deleted'] for g in gone], freed_bytes=sum(g['freed_bytes'] for g in gone))


@api.delete('/api/cases/{cid}')
def delete_case(cid: str):
    """Delete a case folder (its media copy, spectrogram, results). Flight data is shared and kept."""
    _load(cid)
    d = cases.case_dir(cid)
    freed = _size(d)
    shutil.rmtree(d)
    return dict(deleted=cid, freed_bytes=freed)


_listen_locks: dict[str, threading.Lock] = {}


def _audio_codec(src: Path) -> str:
    r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=codec_name',
                        '-of', 'default=nw=1:nk=1', str(src)], capture_output=True, text=True)
    return r.stdout.strip()


@api.get('/api/cases/{cid}/listen')
def listen(cid: str):
    """A listenable copy of the recording's audio, made once. AAC audio (phones, YouTube MP4) is
    copied without re-encoding (about a second for an hour); anything else is converted to AAC."""
    _load(cid)
    d = cases.case_dir(cid)
    out = d / 'listen.m4a'
    with _listen_locks.setdefault(cid, threading.Lock()):
        if not out.exists():
            src = next(iter(sorted(d.glob('media.*'))), None)
            if src is None:
                raise HTTPException(404, 'no media')
            tmp = d / 'listen.tmp.m4a'
            codec = ['-c:a', 'copy'] if _audio_codec(src) == 'aac' else ['-ac', '1', '-c:a', 'aac', '-b:a', '96k']
            r = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(src), '-vn', *codec,
                                '-movflags', '+faststart', str(tmp)], capture_output=True)
            if r.returncode != 0:
                raise HTTPException(500, r.stderr.decode()[-400:])
            tmp.rename(out)
    return FileResponse(out, media_type='audio/mp4')


@api.get('/files/{cid}/{path:path}')
def case_file(cid: str, path: str):
    base = cases.case_dir(cid).resolve()
    p = (base / path).resolve()
    if base not in p.parents or not p.is_file() or p.name.startswith('media'):
        raise HTTPException(404)
    return FileResponse(p)


if DIST.exists():
    api.mount('/', StaticFiles(directory=DIST, html=True), name='web')
