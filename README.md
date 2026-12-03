# Dedopplicate

**Find where a recording was made, from the aircraft you can hear in it.**

An open-source demonstrator of an agentic workflow built with
[Avalanche](https://pypi.org/project/avalanche-ai/), based on colsto's video
[“I discovered a sound that leaks your exact location”](https://www.youtube.com/watch?v=UytYrhYLOKI).

![MIT license](https://img.shields.io/badge/license-MIT-blue)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![Built with Avalanche](https://img.shields.io/badge/built%20with-Avalanche-6f42c1)
![Status: research prototype](https://img.shields.io/badge/status-research%20prototype-orange)

<br>

| | |
|---|---|
| **You give it** | An audio or video recording, and roughly when it was made |
| **It gives you** | A place on a map, a verdict (*strong*, *plausible*, *inconclusive*) and the reasons behind it |
| **How** | It matches the engine sound of passing aircraft against public flight-tracking data |
| **First result** | Located the video's test clip in Oyster Bay, NY, about 300 m from the known spot, with no human input |
| **Limits** | Research prototype · US recordings only · small planes and helicopters only |

<br>

## The idea

When a propeller plane or a helicopter flies past a microphone, its engine tone slides down as it
goes by. That is the Doppler effect, the same thing you hear when an ambulance passes.

In a spectrogram, that slide is a curve. Its shape tells you how fast the aircraft was going, how
close it came, and the exact second it was closest.

Most aircraft broadcast their position (ADS-B), and volunteers archive it. So the question
becomes: *which aircraft, flying over which spot, would have made exactly these curves at exactly
these moments?* Two matching passes are usually enough to narrow the answer to a few hundred metres.

> **Credit where it's due.** The idea and the method are colsto's. Watch
> [the video](https://www.youtube.com/watch?v=UytYrhYLOKI): it solves one recording by hand.
> Dedopplicate turns that investigation into a workflow anyone can run on a new recording.

<br>

## How it works

Four stages. Three are plain code; one is an AI agent, used only where judgment is needed.

| | Stage | What happens | Done by |
|---|---|---|---|
| 1 | **Listen** | Turn the recording into a spectrogram and find the falling-pitch curves | Code |
| 2 | **Judge** | Decide which curves are real aircraft, and flag anything a person should check | AI agent |
| 3 | **Search** | Test every small plane and helicopter in the air that day, across the US | Code |
| 4 | **Decide** | Cross-check the best places against the other curves and give a verdict | Code |

Clear cases run from upload to map on their own. Unclear ones stop and ask a person:

```
upload ──► detect ──► clear?  ──yes──► (10 s cancellable countdown) ──► locate ──► map
                        │
                        no ──► review screen: why it's unclear; tick or trace curves ──► locate
                                          └── retrack (draw a box, get a fitted curve back)
```

<br>

## Built with Avalanche

Dedopplicate is a showcase of how to build an agentic workflow that is more than a chat loop: it
mixes signal processing, a large data search, one judgment call by an AI agent, and a human only
when needed.

It runs on [Avalanche](https://pypi.org/project/avalanche-ai/). Here is the whole first workflow,
from `flows/detect/flow.py`:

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
    review = review_tracks(tracks)          # the only AI agent step
    return publish_review_packet(spec, tracks, review, thunder, gate_case(tracks, review, thunder))
```

### How Avalanche made it easy

- **The graph is just function calls.** A step is a decorated Python function. Calling it inside
  the workflow adds the node and its connections. No wiring code: the whole search pipeline is
  eight lines.

- **Parallel for free.** Steps that don't depend on each other run side by side, with no thread
  or queue code. Here: curve detection and thunder detection; flight data and weather downloads.

- **An agent is a class and a decorator.** The reviewer agent is a typed signature whose
  docstring is its instructions. Its model is declared once, so moving from a ChatGPT
  subscription to an API model is a setting, not a code change.

- **Typed from end to end.** Every hand-off between steps is a typed data model, and the review
  app uses the same models. A bad hand-off fails where it happens, not three steps later.

- **The operator is the backend.** Avalanche's operator runs the workflows, keeps the run
  history, shows each run step by step in a browser UI, and exposes a REST API. The review app
  is a thin layer on top: no job queue or worker pool of its own.

- **Fast iteration.** The operator reloads the workflows when a file changes, so editing a step
  and re-running a case takes seconds.

### Design choices worth copying

- **Code where the answer is known.** Physics, curve fitting and the search are plain Python.
  No AI is asked to do arithmetic.
- **An agent only for judgment.** One step decides which curves are real aircraft and explains
  its doubts in plain language.
- **A rule after the agent.** The agent never starts the expensive search itself. A
  deterministic gate reads its labels plus hard measurements and decides: *clear*, *ambiguous*
  or *not enough clues*.
- **A human only when needed.** Clear cases go straight through; ambiguous ones get a review
  screen with the reasons.

<br>

## Use it responsibly

A tool that locates recordings can locate people.

- ✅ Your own recordings, public material where the location isn't sensitive, research,
  journalism, fact-checking.
- ❌ Finding, following or exposing private individuals.

If you publish a location found with it, think about who could be harmed.

And if you record audio and don't want this done to you: low aircraft noise in the background is
the leak. Any timed, located sound (thunder, sirens, train horns) can be one too.

<br>

## Try it

**You need**

- macOS or Linux, Python 3.13, [uv](https://docs.astral.sh/uv/), Node 18+, ffmpeg
- About 4 GB of download and 1.1 GB of disk per day searched
- An AI model for the agent step: a ChatGPT/Codex subscription, or an API model such as Claude
  (see *Model settings* under [Going deeper](#going-deeper))

**Install and start**

```bash
uv sync                                    # Python dependencies
(cd app/web && npm ci && npm run build)     # review app
cp .env.example .env.local                  # then pick a model in it
./run_operator.sh                           # Avalanche operator  → http://127.0.0.1:7535
./run_app.sh                                # review app          → http://127.0.0.1:8765
```

**Use**

1. Open http://127.0.0.1:8765 and upload a recording.
2. Give a timezone and a date. An area is optional: without one, the whole continental US is
   searched (about 25 minutes per day on 10 cores).
3. Follow the steps. Clear cases search on their own; unclear ones ask you first.

To watch the workflows run step by step, open the Avalanche operator UI on
http://127.0.0.1:7535.

<br>

## Results so far

| Recording | Result |
|---|---|
| The video's test clip, Long Island | ✅ **Found.** *Strong* when searching the NY area; first place but only *plausible* when searching the whole US |
| Same clip, wrong day | ✅ *Inconclusive*, as it should be |
| East Hampton beach cam | ⚠️ **Invalid input**: the cam plays a 6-minute audio loop, not live sound. Now detected and refused |
| Las Vegas Strip window cam | ❌ **Not found yet**: Las Vegas ranks second, tied with a look-alike near Pittsburgh |

Sources and details are in [Going deeper](#going-deeper).

**Known limits**

- Calibrated on very few recordings. Verdict rules are deliberately strict.
- US only: flight, weather and lightning data are cut to the continental US.
- Jets are ignored: they leave no clean tonal curve.
- Busy skies (helicopter tour routes) create look-alikes.
- Flight coverage is community-fed: quiet rural areas may have few aircraft.
- A recording that spans midnight UTC is not handled.
- No wind; terrain at ~0.5 km resolution.

<br>

## Going deeper

<details>
<summary><b>The workflows, step by step</b></summary>

<br>

**detect** (`flows/detect/flow.py::detect`), input `DetectInput{case_id, media_path, hints, budget}`

1. `open_case`: copy the media into `cases/<id>/`, probe duration.
2. `build_spectrogram`: ffmpeg to 2 kHz mono, whitened STFT (0.244 Hz, 0.5 s), PNG tiles for the app.
3. `detect_tracks`: link spectral peaks into ridges, keep the descending core, fit the ideal
   flyover curve, re-track along the fit, keep spans that stand out from parallel offsets
   (contrast), merge duplicates and harmonics. Flat ridges are reported as steady tones.
4. `find_thunder` (in parallel): the 20–250 Hz loudness envelope, rumble-shaped bursts, and a
   check for looped audio.
5. `review_tracks`: **agent** (PredictRLM; the main model writes the analysis, a cheaper one
   answers its sub-queries). Labels each track aircraft_pass / steady_tone / other / unsure with
   a confidence and reason, and lists ambiguities in plain language.
6. `gate_case`: deterministic. **clear** only when two confident (≥ 0.8) aircraft passes at
   different times have tight fits (≤ 1.0 Hz), contrast ≥ 3.5 dB, ≥ 40 s of curve, no rival
   trace on the same curve, and a date and area within budget. Otherwise **ambiguous** (with the
   reasons) or **insufficient**.
7. `publish_review_packet`: writes `cases/<id>/review.json`, with a ready `LocateRequest` when clear.

**retrack** (`flows/retrack/flow.py::retrack`): Viterbi ridge inside a box drawn in the app, then the fit.

**locate** (`flows/locate/flow.py::locate_recording`), input `LocateInput{request: LocateRequest}`

1. `load_confirmed`, then `plan_search` (days × area; refuses over budget).
2. `thunder_prepass`: only if thunder was heard (see below).
3. `fetch_flights` ‖ `fetch_weather`: each UTC day's adsb.lol archive is streamed (3.9 GB,
   whatever the area), cut to the continental US with **known jets dropped**, and cached.
   Open-Meteo temperature profiles, one per 6° block, give the mean-path sound speed.
4. `search_candidates` (`dedopplicate/engine.py`): 2° tiles, each with its own local frame. For
   every non-jet flight, only lattice points near its path (800 m, 400 m for small areas) whose
   closest approach matches each curve's speed and distance. Pairs whose heard closest approaches
   are the curves' offset apart (±10 s). Then the **silence filter**: drop places where other
   non-jets would have passed within 2 km between the two events and most of those passes match no
   detected curve (skipped where the sky is busier than the recording has curves). Coarse scoring
   with the full Doppler model, then Nelder-Mead refinement of position and clock shift. Ground
   height comes from a terrain model.
5. `corroborate`: for the 12 best distinct places, does a non-jet aircraft heard from that place
   reproduce any of the other detected curves within 1 Hz? Places close on fit are reranked by
   how many curves they explain.
6. `render_evidence`: 100 m heatmap, flight tracks GeoJSON, recorded-vs-model curve plot.
7. `publish_result`: deterministic verdict **strong / plausible / inconclusive / no_match /
   refused**, written to `cases/<id>/result.json`.

**Hints.** A timezone and a local date or date range are required; an approximate start time
narrows the search. The area is optional. The planner turns local dates into UTC archive days,
estimates time and download size, and refuses beyond the limits (7 days, 20 million km²,
720 minutes by default, editable in the app).

</details>

<details>
<summary><b>Model settings</b></summary>

<br>

Only the `review_tracks` step uses an AI model. Set it in `.env.local` (see `.env.example`):

- `DEDOPPLICATE_LM` (default `codex:gpt-5.6-sol`) and `DEDOPPLICATE_SUB_LM` (default
  `codex:gpt-5.6-terra`).
- `codex:<model>` goes through a ChatGPT/Codex subscription via `dspy-codex-lm`, on the auth
  profile named by `CODEX_LM_AUTH_PROFILE`. Manage profiles with
  `.venv/bin/codex-lm auth list` and `.venv/bin/codex-lm auth login NAME`.
- Anything else is a [LiteLLM](https://docs.litellm.ai/) model string passed to `dspy.LM`, for
  example `anthropic/claude-sonnet-5-5` with `ANTHROPIC_API_KEY` set.

Only the Codex models have been tested.

</details>

<details>
<summary><b>Project layout, ports and data folder</b></summary>

<br>

```
dedopplicate/    library: audio, tracks (detection, fit), data (feeds, caches), engine (search),
                 search (physics, checks, verdict), dem (terrain), thunder, lightning, locate,
                 cases (hints, gate), contracts (shared data models)
flows/           the three Avalanche workflows: flow.py / schema.py / util.py / signature.py
app/server.py    FastAPI backend: uploads, case state, starts runs on the operator, serves files
app/web/         React + Vite + MapLibre review app
```

**Runtime data** goes to `../dedopplicate-data/` next to the repo, or to `DEDOPPLICATE_HOME`:
`cases/<id>/` (media, spectrogram, tracks, review, result), `data/` (flight, weather, terrain and
lightning caches) and `logs/`. It lives outside the project because the operator reloads its
workflows whenever a project file changes, and a run started during a reload fails.

**Ports.** The operator uses 7533/7534/7535, so it does not collide with another Avalanche
project on the default 7433/7435. The app reaches it at `DEDOPPLICATE_OPERATOR` (default
`http://127.0.0.1:7535/api/v1`).

**Front-end development.** `cd app/web && npm run dev` serves on http://127.0.0.1:5173 with hot
reload and proxies to the backend; `npm run build` refreshes what `run_app.sh` serves.

</details>

<details>
<summary><b>Proof run on the video's clip</b></summary>

<br>

Fresh upload of the 1-hour clip ([youtu.be/4CxVxuMVkMc](https://youtu.be/4CxVxuMVkMc)); hints:
2026-09-08, box 40.2–41.5 N, 74.6–72.3 W (~28,000 km²). No human input after upload.

- **detect:** 9 curves. The agent marked T6 (2152 s) and T2 (773 s) as aircraft passes (97%,
  94%), T3/T4/T8/T9 unsure, the rest artefacts. Gate: **clear**; the 10 s countdown started locate.
- **locate (37 min):** 141,982 flight pairs matched the 1,379 s offset; 40,000 refined. Verdict
  **strong**: 40.8784, −73.5241 (Oyster Bay, ~300 m from the hand-made answer 40.8760,
  −73.5257), recording start 2026-09-08 20:17:32 UTC, a PC-12 and a Cessna 208.
- **Why it won:** the fit alone was a tie (0.66 Hz vs 0.65 Hz elsewhere). The place won because
  two other curves are reproduced by aircraft flying near it (a King Air at 0.93 Hz, a Twin
  Comanche at 0.29 Hz), and no other place explains any curve.
- **Negative control:** the same clip searched on the wrong day (2026-09-07) is **inconclusive**.
  It first came out *plausible*, which led to the rule that extra curves only rerank places within
  10% of the best fit.
- **US-wide, no area given:** ~25 min on 10 cores. With terrain and the busy-sky rule, Oyster Bay
  ranks **first**, two other curves explained (Twin Comanche 0.33 Hz, King Air 0.65 Hz) against at
  most one elsewhere: **plausible**.
- A pass that starts on a crossing 160 Hz tone was tracked badly by the detector; traced by hand
  in the app (retrack), it fits 131 m/s at 5.0 km, matching the hand-made reproduction.

</details>

<details>
<summary><b>Evals: sources and what they changed</b></summary>

<br>

| Recording | Source | Result |
|---|---|---|
| Long Island test clip (colsto) | [youtu.be/4CxVxuMVkMc](https://youtu.be/4CxVxuMVkMc), 2026-09-08 | Strong with the NY box; first place, plausible, US-wide |
| Same clip, wrong day | 2026-09-07 | Inconclusive (correct) |
| East Hampton Georgica Jetty beach cam | youtube WBlSREEW03w, 2026-09-08 14:00–16:00 UTC | Invalid: the audio is a 357.5 s loop. Before the loop check, the looped surf passed as 27 "thunder" bursts |
| Las Vegas Strip window cam | youtube 27ZcF1BhuMw, 2026-09-20 03:58 UTC, first 2 h | Inconclusive: Las Vegas second (tour helicopters, 0.98 Hz) behind a near-tie near Pittsburgh (Cessnas, 0.99 Hz). The camera's exact position is unknown, so this checks the city, not the spot |

**What the Las Vegas eval changed**

- **Terrain** (`dedopplicate/dem.py`): ADS-B heights are above sea level, and Las Vegas sits
  600 m up. Without terrain, every aircraft looked 600 m too high.
- **Close helicopters:** the reviewer rejected passes under 300 m; it now accepts 100 m to 15 km.
- **Busy-sky silence rule:** the two curves are 1.8 h apart, and over the Strip dozens of tour
  helicopters pass within 2 km in that time. The old filter rejected 474 of 492 Las Vegas matches.
  Silence now counts against a place only where the sky is quiet.
- **Refinement drift:** a refined point that moves more than 5 km is dropped (some went 300–850 km).
- **Stricter "plausible":** needs at least one other curve explained and a main fit no more than
  10% worse than the best other place. It still lets through one known false answer (three
  loosely fitting curves against two elsewhere).

**Next ideas:** the Big Bear Lake CA cam (youtube 19pVM7Tfd-o); checking that the sound is a
helicopter (rotor harmonics) when the matched aircraft are helicopters, which would break the
Las Vegas tie.

</details>

<details>
<summary><b>Thunder pre-pass</b></summary>

<br>

After colsto's two thunder videos. `find_thunder` (detect) counts rumble-shaped bursts in the
20–250 Hz loudness envelope; four or more make thunder a clue. `thunder_prepass` (locate)
downloads that day's NOAA GOES lightning flashes and scores every place within earshot by
correlating the recorded loudness with the modelled one (arrival at slant range from a 2 km
source, loudness ~1/distance, clustered strikes down-weighted), at every start time. Only a
confident match narrows the aircraft search.

On synthetic tests with real lightning data, it found 1 storm of 3 when the start was known to
±2 hours, and correctly marked all three results as not confident. GOES positions (~8–10 km) are
the limit; finer strike networks would be the upgrade. No real thunder recording has been tested.

</details>

<br>

## Data sources

| Data | Source | Terms |
|---|---|---|
| Flight tracks | [adsb.lol](https://adsb.lol) daily history archive | ODbL |
| Aircraft types | [tar1090-db](https://github.com/wiedehopf/tar1090-db) | see repo |
| Temperature profiles | [Open-Meteo](https://open-meteo.com) | CC BY 4.0 |
| Terrain | [AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) | see attribution list |
| Lightning | NOAA GOES Geostationary Lightning Mapper, on AWS | public |
| Map | © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors | ODbL |

Check each source's terms before redistributing derived data.

## Credits

The method is **colsto**'s:
[“I discovered a sound that leaks your exact location”](https://www.youtube.com/watch?v=UytYrhYLOKI),
plus their two thunder videos for the lightning pre-pass. This project reimplements the approach
from the videos; it contains none of their code or recordings.

## License

MIT, see [LICENSE](LICENSE). Test recordings are not included; their sources are listed under
[Going deeper](#going-deeper).
