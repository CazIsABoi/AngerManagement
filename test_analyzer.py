"""
Sanity tests for the analyzer using synthetic "voices" (no microphone needed).

    .venv\\Scripts\\python test_analyzer.py
"""

import numpy as np

from anger_detector import AngerAnalyzer

SR = 44100
BLOCK = 2048
rng = np.random.default_rng(0)


def voice(seconds, f0, amp, brightness, jitter_st=1.0):
    """Glottal-ish pulse train: harmonics with rolloff set by `brightness`
    (higher = more high-frequency energy), slow pitch wander, and noise."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    wander = jitter_st * np.sin(2 * np.pi * 0.7 * t) + 0.3 * jitter_st * np.sin(2 * np.pi * 2.3 * t)
    f = f0 * 2 ** (wander / 12)
    phase = 2 * np.pi * np.cumsum(f) / SR
    sig = np.zeros(n)
    for k in range(1, 40):
        sig += (k ** -(2.2 - brightness)) * np.sin(k * phase)
    # syllable envelope ~4 Hz
    env = 0.55 + 0.45 * np.sin(2 * np.pi * 4 * t) ** 2
    sig = sig / np.max(np.abs(sig)) * amp * env
    return sig + rng.normal(0, 0.0015, n)


def silence(seconds):
    return rng.normal(0, 0.0015, int(seconds * SR))


def run(analyzer, audio, t0):
    scores, pitches = [], []
    t = t0
    for i in range(0, len(audio) - BLOCK, BLOCK):
        r = analyzer.process(audio[i : i + BLOCK], t)
        t += BLOCK / SR
        scores.append(r.score)
        if r.pitch_hz:
            pitches.append(r.pitch_hz)
    return np.array(scores), pitches, t


def main():
    a = AngerAnalyzer(SR)

    # Pitch tracking accuracy
    for f0 in (90, 140, 220, 330):
        _, p, _ = run(AngerAnalyzer(SR), voice(1.0, f0, 0.1, 0.4, jitter_st=0), 0)
        med = np.median(p)
        print(f"pitch {f0:3d} Hz -> detected {med:6.1f} Hz")
        assert abs(med - f0) / f0 < 0.04, "pitch detection off"

    # Calibrate on a calm voice
    _, _, t = run(a, silence(1.0), 0)
    a.start_calibration()
    _, _, t = run(a, voice(8, 130, 0.03, 0.4, jitter_st=1.5), t)
    ok, msg = a.finish_calibration()
    print(msg)
    assert ok

    calm, _, t = run(a, voice(5, 135, 0.032, 0.45, jitter_st=1.5), t)
    print(f"calm speech      : median {np.median(calm):5.1f}  max {calm.max():5.1f}")

    quiet_high, _, t = run(a, voice(4, 190, 0.015, 0.6, jitter_st=1.5), t)
    print(f"quiet, high pitch: median {np.median(quiet_high):5.1f}  max {quiet_high.max():5.1f}")

    raised, _, t = run(a, voice(4, 165, 0.08, 0.7, jitter_st=2.5), t)
    print(f"raised voice     : median {np.median(raised):5.1f}  max {raised.max():5.1f}")

    shout, _, t = run(a, voice(4, 230, 0.35, 1.1, jitter_st=4), t)
    print(f"shouting         : median {np.median(shout):5.1f}  max {shout.max():5.1f}")

    after, _, t = run(a, silence(4), t)
    print(f"silence after    : start {after[0]:5.1f}  end {after[-1]:5.1f}")

    assert calm.max() < 40, "calm speech scored too high"
    assert quiet_high.max() < 50, "quiet speech scored too high"
    assert np.median(shout) > 80, "shouting scored too low"
    assert np.median(calm) < np.median(raised) < np.median(shout)
    assert after[-1] < 15, "score didn't decay in silence"
    print("\nAll checks passed.")


if __name__ == "__main__":
    main()
