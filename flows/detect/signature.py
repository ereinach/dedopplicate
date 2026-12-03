import avalanche as ava

from dedopplicate.contracts import Tone, TrackEvidence, TrackReview


class ReviewTracks(ava.Signature):
    """Decide which automatically detected spectrogram ridges are aircraft flyovers.

    Context. The recording was turned into a whitened spectrogram (40-400 Hz). A detector
    followed descending ridges and fitted each with the ideal straight-line flyover curve
    f(t) = f0 * c / (c + v^2 (t - t0) / sqrt(d^2 + v^2 (t - t0)^2)), where v is speed,
    d the closest slant distance and t0 the moment of closest approach. Two confirmed
    flyovers at different times are later matched against public flight-tracking data to
    find where the recording was made, so a wrong "aircraft_pass" label wastes a long search
    and a missed one can make the case unsolvable.

    Label every track exactly once:
    - aircraft_pass: a propeller, turboprop or helicopter flyover. Expect a smooth S-shaped
      descent, speed 25-200 m/s, slant distance 100 m to 15 km, f0 roughly 40-250 Hz, a fit
      within about 1 Hz rms with no systematic residual, and a contrast of several dB.
      Harmonics at 2x/3x the same curve strongly support a real engine. Helicopters often fly
      low (150-500 m) over cities and along tour routes, so several similar curves a few
      minutes apart, with the same f0 and a short slant distance, are usually real separate
      helicopters, not artefacts: label them aircraft_pass when each one is clean on its own.
    - steady_tone: the ridge is mostly a flat machine or mains-related tone (many flat steps,
      tiny drop, or it rides on a listed steady tone).
    - other: anything else (birds, vehicles, wind, a trace that only exists where two other
      ridges cross, a slant distance under 100 m with a step-like shape, implausible speed).
    - unsure: you cannot tell from the evidence.

    Method: compare the numbers against the physical expectations above; check overlaps
    (two tracks sharing one curve usually means one is an artefact of the other or a tone
    crossing); check tone_crossings (a ridge touching a steady tone may have been dragged
    along it, which shows as a large residual at the start or end); prefer the longer,
    higher-contrast track of an overlapping set. Confidence is your probability that the
    label is right. Use 0.8 or more only when the evidence is unambiguous.

    In ambiguities, write one short plain-language sentence per issue that a person should
    look at before a search starts (name the track ids and the times in seconds). Leave it
    empty when the aircraft passes are clear. Do not invent tracks or change measurements.
    """

    tracks: list[TrackEvidence] = ava.InputField(desc='Every detected ridge with its fit and context.')
    tones: list[Tone] = ava.InputField(desc='Long flat ridges (machine hum, mains, engines idling).')
    duration_s: float = ava.InputField(desc='Recording length in seconds.')
    review: TrackReview = ava.OutputField(desc='One proposal per track, ambiguities, and a two-sentence summary.')
