# Dedopplicate

**A demonstrator of an advanced agentic workflow built with [Avalanche](https://pypi.org/project/avalanche-ai/):
it finds where a recording was made from the aircraft you can hear in it, following the method in
colsto's video ["I discovered a sound that leaks your exact location"](https://www.youtube.com/watch?v=UytYrhYLOKI).**

## The video that started it

In ["I discovered a sound that leaks your exact location"](https://www.youtube.com/watch?v=UytYrhYLOKI),
**colsto** takes a raw audio recording of unknown location and works out where it was made.

When a propeller plane or helicopter flies past a microphone, its engine tone slides down as it
goes by (the Doppler effect). In a spectrogram that is a curve, and its shape gives the aircraft's
speed, how close it passed and the exact second it was closest. Aircraft broadcast their
positions (ADS-B), and volunteer networks archive them. So colsto measures the curves, then
searches the flight archive for aircraft that would have made exactly those curves, at those
times, from one spot on the ground. Two matching passes narrow it to a few hundred metres: in
the video, a point in Oyster Bay, Long Island. The video also shows a silence check (no curve where an
aircraft should have been heard rules a place out) and, in two follow-up videos, the same idea
with thunder and lightning-strike data.

The video solves one recording by hand. Dedopplicate turns that investigation into a repeatable
workflow anyone can run on a new recording. The method is colsto's; this project reimplements it
from the videos and contains none of their code or recordings.

## What this project demonstrates

The point is less the geolocation trick than how to build it: an investigation that needs
signal processing, a large data search, judgment calls and a human now and then, expressed as
typed [Avalanche](https://pypi.org/project/avalanche-ai/) workflows.

- **Typed DAGs, readable from one file.** Three workflows (`detect`, `retrack`, `locate`) are
  graphs of steps with Pydantic contracts between them. Each `flow.py` shows the whole topology.
- **Deterministic wherever the algorithm is known.** Spectrograms, curve fitting, the US-wide
  flight search and the final verdict are plain Python steps (`@ava.step`). No LLM is asked to
  do arithmetic or physics.
- **An agent only where judgment is needed.** One step, `review_tracks`, is a PredictRLM agent
  (a main model plus a cheaper one for sub-queries, at most 12 iterations). It decides which
  detected curves are real aircraft passes and which are machine hum, crossings or artefacts,
  gives each a confidence, and writes the ambiguities a person should check in plain language.
  Its instructions are the signature's docstring (`flows/detect/signature.py`).
- **A deterministic gate after the agent.** The agent never starts the expensive search itself.
  `gate_case` reads its labels plus hard measurements (fit quality, contrast, budget) and decides
  *clear*, *ambiguous* or *insufficient*.
- **A human only when needed.** Clear cases start the search on their own after a 10 s
  cancellable countdown. Ambiguous ones open a review screen with the reasons; a person can tick
  curves or draw a box around one, which runs the small `retrack` workflow and returns a fitted
  curve.
- **Parallel branches.** Aircraft curves and thunder are analysed side by side; flight data and
  weather are fetched side by side.
- **Observable.** Every run is visible step by step in the Avalanche operator UI; the review app
  drives the operator through its REST API.

The detect workflow, as written in `flows/detect/flow.py`:

```python
@ava.workflow(
    input=DetectInput,
    agent_defaults={'runtime': ava.runtimes.PredictRLM(lm=make_lm(LM), sub_lm=make_lm(SUB_LM),
                                                       max_iterations=12)},
)
def detect():
    spec = build_spectrogram(open_case())
    tracks = detect_tracks(spec)
    thunder = find_thunder(spec)
    review = review_tracks(tracks)          # the agent step
    return publish_review_packet(spec, tracks, review, thunder, gate_case(tracks, review, thunder))
```

How the pieces connect:

```
upload ──► detect ──► clear?  ──yes──► (10 s cancellable countdown) ──► locate ──► map
                        │
                        no ──► review screen: candidates + why ambiguous; tick / trace curves ──► locate
                                          └── retrack (draw a box, get a fitted curve back)
```

## How Avalanche made it easy

Most of the work in this project is the physics and the search. Avalanche is what kept the rest
small: the plumbing that usually turns a notebook investigation into a service.

- **The graph is just function calls.** A step is a decorated Python function with typed
  arguments. Calling `detect_tracks(spec)` inside `@ava.workflow` adds the node and its edge;
  there is no wiring code, and the workflow input (`request`) reaches any step that asks for it by
  type. The whole locate pipeline is eight lines in `flows/locate/flow.py`.
- **Parallelism comes from the data flow.** `detect_tracks` and `find_thunder` both need only the
  spectrogram, and `fetch_flights` and `fetch_weather` only the plan, so they run side by side
  without any thread or queue code.
- **An agent is a class and a decorator.** The reviewer is an `ava.Signature` (typed inputs, a
  typed output, the instructions as its docstring) plus `@ava.agent_step`. The runtime (PredictRLM
  with a main and a sub model) is declared once on the workflow, so switching from a ChatGPT
  subscription to an API model is a setting, not a code change. The agent's answer comes back as
  the same Pydantic model the rest of the pipeline uses, so the deterministic gate can check it.
- **Typed contracts end to end.** Every step boundary is a Pydantic model, and the review app
  reads and writes those same models (`dedopplicate/contracts.py`). A bad hand-off fails at the
  boundary where it happens, not three steps later.
- **The operator is the backend.** `ava operator` runs the workflows, keeps the run history,
  shows each run step by step in its browser UI, and exposes a REST API to start, watch and cancel
  runs. The review app (`app/server.py`) is a thin layer on that API: no job queue, worker pool or
  run-state database of our own.
- **Fast iteration.** The operator reloads the workflows when a file changes, so editing a step
  and re-running a case took seconds. (It is also why runtime data lives outside the project
  folder: a run started mid-reload fails.)

**Status: research prototype.** It recovers the location of the video's own test clip (Oyster
Bay, NY) and has been tried on a handful of live-cam recordings (see [Evals](#evals)). Expect
false matches, especially when searching the whole US; read the verdict and its reasons, not just
the top pin.

## Responsible use

A tool that locates recordings can locate people. Use it on your own recordings, on material
already public where the location is not sensitive, or for research and verification work
(journalism, OSINT, fact-checking). Do not use it to find, follow or expose private individuals.
If you publish a location found with it, consider who could be harmed.

If you record audio and do not want this done to you: low aircraft noise in the background is the
leak. The same applies to any timed, located sound event (thunder, sirens, train horns).

## What you need

- macOS or Linux, Python 3.13, [uv](https://docs.astral.sh/uv/), Node 18+, ffmpeg.
- Disk and bandwidth: each searched UTC day streams the adsb.lol archive (~3.9 GB) once and keeps a
  ~1.1 GB non-jet cut of it. A US-wide search of one day takes ~25 min on 10 cores.
- An LLM for the reviewer agent (one step that labels the detected curves): either a
  ChatGPT/Codex subscription login or any API model that [LiteLLM](https://docs.litellm.ai/)
  supports. See [Model access](#model-access).
- US recordings only for now: flight, weather and lightning data are cut to the continental US.

## Install and run

```bash
uv sync                                        # Python deps into .venv
(cd app/web && npm ci && npm run build)         # review app front end
cp .env.example .env.local                      # then choose a model in it
./run_operator.sh                               # Avalanche operator: UI + REST on http://127.0.0.1:7535
./run_app.sh                                    # review app on http://127.0.0.1:8765
```

Open http://127.0.0.1:8765, upload a recording, give a timezone and date (an area is optional),
and follow the steps. Runtime data (cases, caches, logs) goes to `../dedopplicate-data/` next to
the repo, or to `DEDOPPLICATE_HOME`.

The workflows run on [Avalanche](https://pypi.org/project/avalanche-ai/), whose operator UI on
port 7535 shows every run step by step. The operator uses ports 7533/7534/7535 so it does not
collide with another Avalanche project on the default 7433/7435. The app talks to it at
`DEDOPPLICATE_OPERATOR` (default `http://127.0.0.1:7535/api/v1`). To work on the front end with
hot reload: `cd app/web && npm run dev` (http://127.0.0.1:5173, proxies to the backend);
`npm run build` refreshes what `run_app.sh` serves.

## The workflows in detail (`flows/`)

**detect** (`detect/flow.py::detect`), input `DetectInput{case_id, media_path, hints, budget}`
1. `open_case`: copy the media into `cases/<id>/`, probe duration.
2. `build_spectrogram`: ffmpeg to 2 kHz mono, whitened STFT (0.244 Hz, 0.5 s), PNG tiles for the app.
3. `detect_tracks`: link spectral peaks into ridges, keep the descending core, fit the ideal
   flyover curve, re-track along the fit, keep spans that stand out from parallel offsets
   (contrast), merge duplicates and harmonics. Flat ridges are reported as steady tones.
4. `review_tracks`: **agent** (PredictRLM; the main model writes the analysis, a cheaper one
   answers its sub-queries; see [Model access](#model-access)). Labels each track
   aircraft_pass / steady_tone / other / unsure with a confidence and reason, and lists
   ambiguities in plain language.
5. `gate_case`: deterministic. **clear** only when two confident (≥ 0.8) aircraft passes at
   different times have tight fits (≤ 1.0 Hz), contrast ≥ 3.5 dB, ≥ 40 s of curve, no rival
   trace on the same curve, and a date + area within budget. Doubts about other curves only
   block when they leave fewer than two confident passes. Otherwise **ambiguous** with the reasons.
6. `publish_review_packet`: writes `cases/<id>/review.json` (with a ready `LocateRequest` when clear).

**retrack** (`retrack/flow.py::retrack`): Viterbi ridge inside a box drawn in the app, then the fit.

**locate** (`locate/flow.py::locate_recording`), input `LocateInput{request: LocateRequest}`
1. `load_confirmed` → 2. `plan_search` (days × area; refuses over budget)
3. `fetch_flights` ‖ `fetch_weather`: each UTC day's adsb.lol archive is streamed (3.9 GB,
   whatever the area) and cut to the continental US, **known jets dropped** (they leave no tonal
   curve), cached in `dedopplicate-data/data/adsb/`. Open-Meteo temperature profiles, one per
   6° block, give the mean-path sound speed.
4. `search_candidates` (`engine.py`, after the video's method): 2° tiles each with its own local
   frame; for every non-jet flight, only lattice points near its path (800 m, 400 m for small
   areas) whose closest approach matches each curve's fitted speed and slant range; pairs whose
   heard closest approaches are the curves' offset apart (±10 s); the **silence filter** (drop
   places where other non-jets would have passed within 2 km between the two events and most of
   those passes match no detected curve; skipped where the sky is busier than the recording has
   curves, as over a helicopter tour route); coarse scoring with the full Doppler model, vectorised; Nelder-Mead
   refinement of position and clock shift in a frame centred on each candidate.
5. `corroborate`: for the 12 best distinct places, check the detected curves not used in the
   search: does a non-jet aircraft in the feed, heard from that place at that clock (±10 s),
   reproduce the curve within 1 Hz? Places whose fit is within 20% of the best are then ranked
   by how many curves they explain. (A brightness z-score along other aircraft is also reported.)
6. `render_evidence`: 100 m heatmap, flight tracks GeoJSON, recorded-vs-model curve plot.
7. `publish_result`: deterministic verdict **strong / plausible / inconclusive / no_match /
   refused**, written to `cases/<id>/result.json`. **strong** needs a fit under 1 Hz and either
   explained extra curves that no other place explains or a clear fit margin. More days demand
   more explained curves.

Hints: a timezone, then a date or date range (local to that timezone) are required to search;
an approximate local start time narrows it further. The area is optional: without one the
whole continental US is searched. The planner turns local dates into the UTC archive days and
the recording-start window it searches, estimates time and download size, and refuses beyond
the limits (7 days, 20 million km², 720 minutes by default; editable under Limits).

## Layout

```
dedopplicate/    library: audio, tracks (detection/fit), data (feeds + caches), engine (search), search (physics, checks, verdict), locate, cases (hints, gate), contracts
flows/           detect, retrack, locate (Avalanche: flow.py / schema.py / util.py / signature.py)
app/server.py    FastAPI backend: uploads, case state, starts runs on the operator, serves files
app/web/         React + Vite + MapLibre review app
../dedopplicate-data/cases/<id>/   media, spectrogram, tiles, tracks.json, review.json, locate/, result.json
../dedopplicate-data/data/         adsb/ (per day, non-jet US cut), wx/, types.json
../dedopplicate-data/logs/         operator.log, app.log
```

Runtime data lives beside the project (`DEDOPPLICATE_HOME`), not inside it: the Avalanche
operator reloads its workflows whenever a file under the project folder changes, and a run
submitted during a reload fails.

## Model access

Only the `review_tracks` step uses an LLM. Set the models in `.env.local`:

- `DEDOPPLICATE_LM` (default `codex:gpt-5.6-sol`) and `DEDOPPLICATE_SUB_LM` (default
  `codex:gpt-5.6-terra`).
- `codex:<model>` goes through a ChatGPT/Codex subscription via `dspy-codex-lm`, on the auth
  profile named by `CODEX_LM_AUTH_PROFILE`. List or log in profiles with
  `.venv/bin/codex-lm auth list` / `.venv/bin/codex-lm auth login NAME`.
- Anything else is a LiteLLM model string passed to `dspy.LM`, for example
  `anthropic/claude-sonnet-5-5` with `ANTHROPIC_API_KEY` set. Only the Codex models have been
  tested.

## Proof run (test recording from the video, 2026-11-17)

Fresh upload of the 1-hour clip, hints: 2026-09-08, box 40.2–41.5 N, 74.6–72.3 W (~28,000 km²).
No human input after upload.

- detect: 9 curves; the agent marked T6 (2152 s) and T2 (773 s) as aircraft passes (97%, 94%),
  T3/T4/T8/T9 unsure, the rest artefacts. Gate: **clear**. The app's 10 s countdown started locate.
- locate (37 min): 141,982 flight pairs matched the 1,379 s offset; 40,000 refined.
  Verdict **strong**: 40.8784, −73.5241 (Oyster Bay, ~300 m from the hand-made answer
  40.8760, −73.5257), recording start 2026-09-08 20:17:32 UTC, PC-12 a1dfeb + Cessna 208 a63e21.
  The fit alone was a tie (0.66 Hz vs 0.65 Hz elsewhere); the place won because T9 is reproduced
  by King Air ace391 (0.93 Hz) and T3 by Twin Comanche aa61d2 (0.29 Hz), and no other place
  explains any curve. Heatmap: ±505 m for cells within 20% of the best.
- Negative control: the same recording searched on 2026-09-07 (wrong day, 148,224 flight pairs)
  first came out **plausible**: a place 14% worse on fit was promoted because a Caravan matched one
  extra curve at 0.88 Hz. Extra curves now reorder only places within 10% of the best fit
  (`search.BAND`); with that, 7 Sept is **inconclusive** and 8 Sept stays **strong**. This
  threshold is calibrated on these two runs only.
- **US-wide, no area given** (path-local engine, continental US, 119,400 non-jet flight segments):
  26 min on 10 cores (18 min scan, 1.5 M place/time matches, silence filter removed 16 %,
  58,885 pairs scored). Before cross-checks the true pair ranks 7th, inside a near-tie
  (0.638-0.664 Hz). After cross-checks Oyster Bay ranks **first** (T3 and T9 explained by a
  Twin Comanche and a King Air); one place in Washington state explains one curve, so the verdict
  is **plausible**, not strong.
- The same search with the auto-tracked 3072 s pass (T9) as the second curve ranks the true
  place 59th: that track starts on a crossing 160 Hz tone. Traced by hand in the app (retrack,
  3044–3140 s), it fits 131 m/s at 5.0 km, matching the hand-made reproduction.

## Evals

| Eval | Source | Result |
|---|---|---|
| Long Island test clip (colsto) | youtu.be/4CxVxuMVkMc, 2026-09-08 | strong with the NY box; US-wide (with terrain and the busy-sky rule): right place first (40.878, -73.522), two other curves explained (PA30 0.33 Hz, B350 0.65 Hz) against at most one elsewhere, plausible |
| Same clip, wrong day | 2026-09-07 | inconclusive (correct) |
| East Hampton Georgica Jetty beach cam | youtube WBlSREEW03w, 2026-09-08 14:00-16:00 UTC | **invalid**: the camera's audio is a 357.5 s loop, not live sound. Detect now flags looped audio (`thunder.loop_period`) and marks the case "not enough clues". Before the check, the looped surf passed as 27 "thunder" bursts. |
| Las Vegas Strip window cam | youtube 27ZcF1BhuMw, 2026-09-20 03:58 UTC, first 2 h | **inconclusive, Las Vegas second** (36.172, -115.139, tour helicopters EC130/AS350, 0.98 Hz) behind a near-tie near Pittsburgh (C172s, 0.99 Hz). The camera's exact position is unknown (a window facing the High Roller), so this eval checks the city, not the spot. |

What the Las Vegas eval changed:

- **Terrain** (`dedopplicate/dem.py`, AWS Terrain Tiles): ADS-B heights are above sea level; Las
  Vegas ground is 600 m up, so without it every aircraft looked 600 m too high.
- **Close helicopters**: the reviewer rejected passes under 300 m; it now accepts 100 m - 15 km.
- **Busy-sky silence rule**: the two curves are 1.8 h apart; over the Strip dozens of tour
  helicopters pass within 2 km in that time, far more than the detector separates. The old filter
  rejected 474 of 492 Las Vegas matches. Silence now counts against a place only where the sky is
  quiet (fewer predicted close passes than curves in the recording).
- **Refinement drift**: a refined point that moves over 5 km from its match is dropped (some went
  300-850 km).
- **Stricter "plausible"**: needs at least one other curve explained and a main fit no more than
  10% worse than the best other place. Before, a 13% better pair fit alone near Atlanta was
  called plausible. It would still call the earlier Cape Canaveral answer plausible (three
  Cessna/Piper curves against two elsewhere): one extra loosely fitting curve (0.8-0.9 Hz) is
  weak evidence over the whole US.

Still to try: Big Bear Lake CA cam (youtube 19pVM7Tfd-o, town-level location). Las Vegas could be
separated from look-alikes by checking that the sound is a helicopter (rotor harmonics) when the
matched aircraft are helicopters.

## Thunder pre-pass (after colsto's two thunder videos)

`find_thunder` (detect) measures the 20-250 Hz loudness envelope and counts rumble-shaped
bursts; four or more make thunder a clue. `thunder_prepass` (locate) downloads that day's NOAA
GOES lightning flashes (GOES-East/West GLM, public on AWS, cached per day, ~380,000 flashes over
the US on 2026-09-08 in 3.5 min) and scores every place within earshot by Pearson correlation
between the recorded envelope and the modelled one (arrival at slant range from a 2 km source,
amplitude ~1/distance, clustered strikes down-weighted, both curves smoothed 5 s), at every start
time, via FFT. Only a confident match (clear margin over places 50 km away) narrows the aircraft
search; with no aircraft curves it gives an area-level answer.

Synthetic tests on real 2026-09-08 flashes (strike positions jittered 4 km, noise and gusts):
- blind over the whole day: the truth scores 0.27-0.40 but look-alikes elsewhere score higher;
- start known to +-2 h, 600 km box: 1 of 3 storms found (3 km off, start within 3 s), 2 of 3
  missed by 330 km. All three were correctly marked not confident, so none narrowed a search.
GOES positions (~8-10 km) are the limit; better strike data (Blitzortung ~3 km, commercial
networks, MET Norway ~200 m for the Nordics) would be the upgrade. No real thunder recording
has been tested yet.

## Limits

- Calibrated on one recording (the video's own clip). The gate thresholds and the verdict
  rules are deliberately strict until more cases are seen.
- Terrain is ~0.5 km cells (zoom 8), nearest cell; microphone 2 m above it. No wind; ground
  speed in the Doppler term.
- Days are UTC archive days. A recording that spans midnight UTC is not handled.
- adsb.lol coverage is community-fed: quiet rural areas may have few or no tracks.
- Map tiles come from tile.openstreetmap.org, which sees the map area being viewed.

## Data sources

- Flight tracks: [adsb.lol](https://adsb.lol) daily history archive (community-fed ADS-B,
  published under the ODbL).
- Aircraft types: [tar1090-db](https://github.com/wiedehopf/tar1090-db).
- Temperature profiles for the speed of sound: [Open-Meteo](https://open-meteo.com) (CC BY 4.0).
- Terrain: [AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) (Terrarium format;
  see their attribution list).
- Lightning: NOAA GOES-16/18/19 Geostationary Lightning Mapper, public on AWS.
- Map: © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.

Each source has its own terms; check them before redistributing derived data.

## Credits

Method: **colsto**, ["I discovered a sound that leaks your exact location"](https://www.youtube.com/watch?v=UytYrhYLOKI),
plus their two thunder videos for the lightning pre-pass. This project reimplements the approach
from the videos; it does not contain their code or recordings.

## License

MIT, see [LICENSE](LICENSE). Recordings used for testing are not included; the
[Evals](#evals) table lists where they came from.
