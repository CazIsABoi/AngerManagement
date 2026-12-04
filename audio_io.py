"""Audio plumbing: device lists, mic input, output sinks, virtual-mic passthrough."""

from __future__ import annotations

import math
import queue
import threading
import time

import numpy as np
import sounddevice as sd

from sounds import REF_SR, resample

DEFAULT_DEVICE = "Default (system)"
_API_PRIORITY = {"MME": 0, "Windows DirectSound": 1, "Windows WASAPI": 2}
_SKIP_PREFIXES = ("Microsoft Sound Mapper", "Primary Sound")


# --------------------------------------------------------------------------- devices
def list_devices(kind: str) -> list[tuple[int, str]]:
    """[(device index, display name)] for 'input' or 'output'. Prefers MME (most
    compatible) but shows the full device name (MME truncates to 31 chars) and
    adds devices that only exist under DirectSound/WASAPI."""
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    apis = sd.query_hostapis()
    cands = []
    for i, d in enumerate(sd.query_devices()):
        api = apis[d["hostapi"]]["name"]
        if d[key] > 0 and api in _API_PRIORITY and not d["name"].startswith(_SKIP_PREFIXES):
            cands.append((_API_PRIORITY[api], i, d["name"]))
    all_names = [n for _, _, n in cands]
    out, seen = [], []
    for prio, i, name in sorted(cands):
        full = name
        if prio == 0 and len(name) >= 31:
            longer = [m for m in all_names if m.startswith(name) and len(m) > len(name)]
            if longer:
                full = min(longer, key=len)
        norm = full.lower()
        if any(norm.startswith(s) or s.startswith(norm) for s in seen):
            continue
        seen.append(norm)
        out.append((i, full))
    return out


def find_device(name: str | None, kind: str) -> int | None:
    """Device index for a saved display name (tolerates truncated names). None = default."""
    if not name or name == DEFAULT_DEVICE:
        return None
    devs = list_devices(kind)
    for i, n in devs:
        if n == name:
            return i
    for i, n in devs:
        if n.startswith(name) or name.startswith(n):
            return i
    return None


def guess_virtual_cable() -> str | None:
    """Name of an installed virtual-cable playback device, if any."""
    keys = ("cable input", "voicemeeter input", "voicemeeter aux input", "vb-audio", "virtual")
    for _, n in list_devices("output"):
        if any(k in n.lower() for k in keys):
            return n
    return None


# --------------------------------------------------------------------------- input helpers
class ChannelPicker:
    """Picks the mic channel on multi-input interfaces, without flapping between
    channels (which would cause glitches in the passthrough)."""

    def __init__(self, channels: int):
        self.energy = np.zeros(channels)
        self.current = 0

    def mono(self, block: np.ndarray) -> np.ndarray:
        if block.shape[1] == 1:
            return block[:, 0]
        e = np.mean(block * block, axis=0)
        self.energy = 0.9 * self.energy + 0.1 * e
        best = int(np.argmax(self.energy))
        if best != self.current and self.energy[best] > 4 * self.energy[self.current] + 1e-9:
            self.current = best
        return block[:, self.current]


class Resampler:
    """Streaming low-pass + linear resampler (e.g. 44.1/48 kHz mic -> 16 kHz for speech)."""

    def __init__(self, src_sr: float, dst_sr: float = 16000, taps: int = 63):
        self.ratio = src_sr / dst_sr
        cutoff = min(0.45 * dst_sr, 0.45 * src_sr) / src_sr
        n = np.arange(taps) - (taps - 1) / 2
        h = 2 * cutoff * np.sinc(2 * cutoff * n) * np.hamming(taps)
        self.h = (h / h.sum()).astype(np.float32)
        self.hist = np.zeros(taps - 1, np.float32)
        self.t = 0.0
        self.prev = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        x = x.astype(np.float32, copy=False)
        if self.ratio == 1:
            return x
        buf = np.concatenate([self.hist, x])
        self.hist = buf[-(len(self.h) - 1):]
        xf = np.convolve(buf, self.h, mode="valid")
        y = np.concatenate([[self.prev], xf])  # y[0] = last sample of previous block
        n_avail = len(y) - 1
        pos = self.t + np.arange(max(0, math.ceil((n_avail - self.t) / self.ratio))) * self.ratio
        pos = pos[pos < n_avail]
        out = np.interp(pos, np.arange(len(y)), y).astype(np.float32)
        self.t = (pos[-1] + self.ratio - n_avail) if len(pos) else (self.t - n_avail)
        self.prev = float(y[-1])
        return out


class PitchShifter:
    """Streaming pitch shifter ("chipmunk") for the voice going to voice chat.

    Two read taps sweep across a short delay line at `ratio` speed, crossfaded so each tap's
    jump back happens while it is silent. Cheap enough for the audio callback. Fades in/out
    smoothly when switched on/off.
    """

    def __init__(self, sr: float, window_s: float = 0.045):
        self.W = max(16, int(sr * window_s))
        self.hist = np.zeros(self.W + 1, np.float32)
        self.phase = 0.0
        self.ratio = 1.0
        self.wet = 0.0
        self.fade = 1.0 / max(1, int(sr * 0.08))   # wet change per sample

    def process(self, x: np.ndarray, ratio: float) -> np.ndarray:
        n = len(x)
        on = ratio > 1.001
        if on:
            self.ratio = ratio
        if not on and self.wet <= 0.0:
            self.hist = np.concatenate([self.hist, x])[-(self.W + 1):]
            return x
        buf = np.concatenate([self.hist, x])
        H = len(self.hist)
        i = np.arange(n)
        ph = (self.phase - (self.ratio - 1.0) / self.W * (i + 1)) % 1.0
        ph2 = (ph + 0.5) % 1.0
        pos = H + i
        grid = np.arange(len(buf))
        a = np.interp(pos - ph * self.W, grid, buf)
        b = np.interp(pos - ph2 * self.W, grid, buf)
        g = np.sin(np.pi * ph) ** 2            # tap b's gain is cos^2 = 1 - g
        shifted = a * g + b * (1.0 - g)
        self.phase = float(ph[-1])
        self.hist = buf[-(self.W + 1):]
        target = 1.0 if on else 0.0
        step = self.fade if target > self.wet else -self.fade
        wet = np.clip(self.wet + step * (i + 1), 0.0, 1.0)
        self.wet = float(wet[-1])
        return (x * (1.0 - wet) + shifted * wet).astype(np.float32)


class Passthrough:
    """Jitter buffer carrying mic audio from the input stream to the virtual-mic output."""

    def __init__(self, sr: float, target_s: float = 0.04):
        self.sr = sr
        self.size = int(sr * 4)
        self.buf = np.zeros(self.size, np.float32)
        self.write_idx = 0
        self.read_idx: int | None = None
        self.target = int(sr * target_s)
        self.lock = threading.Lock()

    def write(self, x: np.ndarray) -> None:
        with self.lock:
            n = len(x)
            p = self.write_idx % self.size
            first = min(n, self.size - p)
            self.buf[p : p + first] = x[:first]
            if first < n:
                self.buf[: n - first] = x[first:]
            self.write_idx += n

    def read(self, n: int) -> np.ndarray:
        with self.lock:
            target = self.write_idx - self.target - n
            if self.read_idx is None or self.read_idx < target - int(0.15 * self.sr) or self.read_idx < self.write_idx - self.size:
                self.read_idx = max(0, target)   # too far behind (clock drift / startup): catch up
            if self.write_idx - self.read_idx < n:
                return np.zeros(n, np.float32)   # underrun: wait for more mic audio
            p = self.read_idx % self.size
            first = min(n, self.size - p)
            out = np.empty(n, np.float32)
            out[:first] = self.buf[p : p + first]
            if first < n:
                out[first:] = self.buf[: n - first]
            self.read_idx += n
            return out


# --------------------------------------------------------------------------- output
class OutputSink:
    """An output device that can play alarm clips, optionally mixed over mic passthrough."""

    def __init__(self, device: int | None, samplerate: float | None = None, passthrough: Passthrough | None = None):
        info = sd.query_devices(device, "output") if device is not None else sd.query_devices(kind="output")
        self.name = info["name"]
        self.channels = max(1, min(2, int(info["max_output_channels"])))
        self.passthrough = passthrough
        self.lock = threading.Lock()
        self.clip: np.ndarray | None = None
        self.pos = 0
        self.fade_left = 0
        self.fade_len = 1
        self.errors = 0
        rates = [samplerate] if samplerate else []
        rates.append(float(info["default_samplerate"]))
        last_err = None
        for sr in rates:
            try:
                self.sr = float(sr)
                self.stream = sd.OutputStream(device=device, samplerate=self.sr, channels=self.channels,
                                              dtype="float32", callback=self._cb, latency="low")
                break
            except Exception as e:  # rate not supported: try the device default
                last_err = e
        else:
            raise last_err
        self.resample_pt = passthrough is not None and passthrough.sr != self.sr
        self.stream.start()

    @property
    def latency(self) -> float:
        try:
            return float(self.stream.latency)
        except Exception:
            return 0.1

    def play(self, clip_ref: np.ndarray, gain: float) -> float:
        x = (resample(clip_ref, REF_SR, self.sr) * gain).astype(np.float32)
        with self.lock:
            self.clip, self.pos, self.fade_left = x, 0, 0
        return len(x) / self.sr

    def stop(self, fade_s: float = 0.06) -> None:
        with self.lock:
            if self.clip is not None and self.fade_left == 0:
                self.fade_len = self.fade_left = max(1, int(fade_s * self.sr))

    @property
    def playing(self) -> bool:
        return self.clip is not None

    def _cb(self, outdata, frames, time_info, status):
        if status.output_underflow:
            self.errors += 1
        out = np.zeros(frames, np.float32)
        pt = self.passthrough
        if pt is not None:
            if self.resample_pt:
                n_in = max(1, int(round(frames * pt.sr / self.sr)))
                out += resample(pt.read(n_in), n_in, frames)[:frames]
            else:
                out += pt.read(frames)
        with self.lock:
            clip = self.clip
            if clip is not None:
                seg = clip[self.pos : self.pos + frames]
                if self.fade_left:
                    k = min(len(seg), self.fade_left)
                    ramp = np.linspace(self.fade_left / self.fade_len, (self.fade_left - k) / self.fade_len, k, dtype=np.float32)
                    seg = seg[:k] * ramp
                    self.fade_left -= k
                    if self.fade_left <= 0:
                        self.clip = None
                out[: len(seg)] += seg
                self.pos += frames
                if self.clip is not None and self.pos >= len(clip):
                    self.clip = None
        np.clip(out, -1.0, 1.0, out=out)
        outdata[:] = out[:, None]

    def close(self) -> None:
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- engine
class AudioEngine:
    """Mic input -> analyzer worker (+ speech feed), plus speaker and virtual-mic sinks."""

    def __init__(self, log):
        self.log = log
        self.stream: sd.InputStream | None = None
        self.speaker: OutputSink | None = None
        self.vmic: OutputSink | None = None
        self.passthrough: Passthrough | None = None
        self.pitch = 1.0              # >1 pitches the voice sent to voice chat up (chipmunk mode)
        self.sr = 44100.0
        self.on_block = None          # callable(t, mono_block) run on the worker thread
        self.last_block_time = 0.0
        self.input_name = ""
        self._q: queue.Queue = queue.Queue(maxsize=200)
        self._worker: threading.Thread | None = None
        self._running = False

    @property
    def running(self) -> bool:
        return self.stream is not None

    def start(self, input_dev: int | None, speaker_dev: int | None | bool, vmic_dev: int | None | bool) -> None:
        """speaker_dev/vmic_dev: device index, None for system default, False for off."""
        self.stop()
        info = sd.query_devices(input_dev, "input") if input_dev is not None else sd.query_devices(kind="input")
        self.input_name = info["name"]
        self.sr = float(info["default_samplerate"])
        channels = max(1, min(4, int(info["max_input_channels"])))
        blocksize = 1 << math.ceil(math.log2(self.sr * 0.045))   # ~46 ms
        picker = ChannelPicker(channels)
        shifter = PitchShifter(self.sr)

        if vmic_dev is not False:
            self.passthrough = Passthrough(self.sr)
            try:
                self.vmic = OutputSink(vmic_dev, samplerate=self.sr, passthrough=self.passthrough)
                self.log.info("Virtual mic output: %s @ %.0f Hz", self.vmic.name, self.vmic.sr)
            except Exception as e:
                self.passthrough = None
                self.log.error("Couldn't open virtual mic output: %s", e)
                raise RuntimeError(f"Couldn't open the virtual mic output device:\n{e}")
        if speaker_dev is not False:
            try:
                self.speaker = OutputSink(speaker_dev)
                self.log.info("Speaker output: %s", self.speaker.name)
            except Exception as e:
                self.log.error("Couldn't open speaker output: %s", e)

        self._running = True
        self._worker = threading.Thread(target=self._work, daemon=True, name="analysis")
        self._worker.start()

        def callback(indata, frames, t, status):
            mono = picker.mono(indata).copy()
            pt = self.passthrough
            if pt is not None:
                try:
                    pt.write(shifter.process(mono, self.pitch))
                except Exception:
                    pt.write(mono)
            try:
                self._q.put_nowait((time.monotonic(), mono))
            except queue.Full:
                pass

        self.stream = sd.InputStream(device=input_dev, samplerate=self.sr, channels=channels,
                                     blocksize=blocksize, dtype="float32", callback=callback)
        self.stream.start()
        self.last_block_time = time.monotonic()
        self.log.info("Listening on: %s @ %.0f Hz, %d ch", self.input_name, self.sr, channels)

    def _work(self) -> None:
        while self._running:
            try:
                t, block = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            self.last_block_time = t
            cb = self.on_block
            if cb is not None:
                try:
                    cb(t, block)
                except Exception:
                    self.log.exception("Error processing audio block")

    def sinks(self) -> tuple[OutputSink | None, OutputSink | None]:
        return self.speaker, self.vmic

    def stop(self) -> None:
        self._running = False
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        for s in (self.speaker, self.vmic):
            if s is not None:
                s.close()
        self.speaker = self.vmic = None
        self.passthrough = None
        if self._worker is not None:
            self._worker.join(timeout=1)
            self._worker = None
