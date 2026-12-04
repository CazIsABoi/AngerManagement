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
    """Streaming pitch shifter (chipmunk up, demon down) for the voice going to voice chat.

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
        on = abs(ratio - 1.0) > 0.001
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


FX_MODES = ("off", "chipmunk", "demon", "robot", "echo")


class _Smooth:
    """A 0..1 gain that ramps instead of jumping (no clicks)."""

    def __init__(self, sr: float, seconds: float = 0.08):
        self.v = 0.0
        self.step = 1.0 / max(1, int(sr * seconds))

    def ramp(self, n: int, on: bool) -> np.ndarray:
        target = 1.0 if on else 0.0
        if self.v == target:
            return np.full(n, target)
        step = self.step if target > self.v else -self.step
        g = np.clip(self.v + step * np.arange(1, n + 1), 0.0, 1.0)
        self.v = float(g[-1])
        return g


class VoiceFX:
    """Voice effects for the voice going to voice chat: chipmunk, demon, robot, echo."""

    def __init__(self, sr: float):
        self.sr = sr
        self.ps = PitchShifter(sr)
        self.robot = _Smooth(sr)
        self.echo = _Smooth(sr)
        self.ring_phase = 0.0
        self.delay = int(sr * 0.22)
        self.echo_hist = np.zeros(self.delay, np.float32)

    def process(self, x: np.ndarray, mode: str = "off", intensity: float = 0.0) -> np.ndarray:
        n = len(x)
        ratio = {"chipmunk": 1.45 + 0.4 * intensity, "demon": 0.68}.get(mode, 1.0)
        y = self.ps.process(x, ratio)
        if mode == "robot" or self.robot.v > 0:
            g = self.robot.ramp(n, mode == "robot")
            ph = self.ring_phase + 2 * np.pi * 55.0 * np.arange(1, n + 1) / self.sr
            self.ring_phase = float(ph[-1] % (2 * np.pi))
            robot = np.tanh(2.2 * y * np.sin(ph))
            y = y * (1 - g) + robot * g
        if mode == "echo" or self.echo.v > 0:
            g = self.echo.ramp(n, mode == "echo")
            out = np.empty(n, np.float32)
            hist = self.echo_hist
            d = self.delay
            k = 0
            while k < n:                       # y[t] = x[t] + 0.45 * y[t - d], in chunks shorter than d
                m = min(n - k, d)
                out[k:k + m] = y[k:k + m] + 0.45 * hist[:m]
                hist = np.concatenate([hist[m:], out[k:k + m]])
                k += m
            self.echo_hist = hist
            y = y * (1 - g) + out * g
        else:
            self.echo_hist[:] = 0
        return y.astype(np.float32)


class EchoMeter:
    """Measures how long our own sound takes to come back into the mic (output latency + room).

    Each clip played on the speakers is compared with the mic's loudness afterwards; the delay
    with the best match is the echo delay. The mic is ignored for that long after a clip, so
    the app can't hear its own beeps/voices (which made the alarm and bleeps go on and on)."""

    FRAME = 0.01

    def __init__(self, log=None, default: float = 0.25):
        self.log = log
        self.lag = default
        self.measured: list[float] = []
        self._clips: list[tuple[float, np.ndarray]] = []
        self._mic_t: list[float] = []
        self._mic_db: list[float] = []
        self._lock = threading.Lock()

    @staticmethod
    def _env_db(x: np.ndarray, sr: float) -> np.ndarray:
        n = max(1, int(sr * EchoMeter.FRAME))
        k = len(x) // n
        if k == 0:
            return np.zeros(0)
        rms = np.sqrt(np.mean(x[: k * n].reshape(k, n).astype(np.float64) ** 2, axis=1))
        return 20 * np.log10(rms + 1e-6)

    def played(self, t0: float, clip_ref: np.ndarray) -> None:
        env = self._env_db(clip_ref, REF_SR)
        if 15 <= len(env) <= 400:            # 0.15 - 4 s clips only
            with self._lock:
                self._clips.append((t0, env))

    def mic(self, t_end: float, block: np.ndarray, sr: float) -> None:
        env = self._env_db(block, sr)
        if not len(env):
            return
        t_start = t_end - len(block) / sr
        with self._lock:
            self._mic_t += list(t_start + (np.arange(len(env)) + 0.5) * self.FRAME)
            self._mic_db += list(env)
            if len(self._mic_t) > 800:
                del self._mic_t[:-600], self._mic_db[:-600]
            ready = [c for c in self._clips if c[0] + len(c[1]) * self.FRAME + 1.1 < t_end]
            done = {id(c) for c in ready}   # by identity: comparing the tuples would compare the arrays
            self._clips = [c for c in self._clips if id(c) not in done]
            mt, md = np.array(self._mic_t), np.array(self._mic_db)
        for t0, env in ready:
            self._analyze(t0, env, mt, md)

    def _analyze(self, t0: float, env: np.ndarray, mt: np.ndarray, md: np.ndarray) -> None:
        if len(mt) < 10 or mt[0] > t0 - 0.2:
            return
        ref = np.maximum(env, env.max() - 40)
        ref = ref - ref.mean()
        if ref.std() < 1.0:
            return
        best, best_lag = -1.0, None
        for lag in np.arange(0.0, 1.0, self.FRAME):
            m = np.interp(t0 + lag + np.arange(len(env)) * self.FRAME, mt, md)
            m = m - m.mean()
            if m.std() < 0.5:
                continue
            c = float(np.dot(ref, m) / (np.linalg.norm(ref) * np.linalg.norm(m) + 1e-9))
            if c > best:
                best, best_lag = c, lag
        before = np.interp(t0 - 0.1, mt, md)
        during = np.interp(t0 + (best_lag or 0) + 0.5 * len(env) * self.FRAME, mt, md)
        if best_lag is not None and best > 0.6 and during > before + 6:
            self.measured.append(float(best_lag))
            self.measured = self.measured[-7:]
            new = float(np.median(self.measured))
            if self.log and abs(new - self.lag) > 0.03:
                self.log.info("Speaker-to-mic delay measured: %.2f s (match %.2f)", new, best)
            self.lag = new


class Passthrough:
    """Jitter buffer carrying mic audio from the input stream to the virtual-mic output."""

    def __init__(self, sr: float, target_s: float = 0.04):
        self.sr = sr
        self.size = int(sr * 8)
        self.delay = 0                      # extra delay in samples ("censor delay")
        self.censored: list[tuple[int, int]] = []   # mic sample ranges replaced by a bleep
        self.mute_until = 0.0               # monotonic time: voice muted until then (time-out)
        self._mute = _Smooth(sr, 0.05)
        self.buf = np.zeros(self.size, np.float32)
        self.write_idx = 0
        self.read_idx: int | None = None
        self._holding = False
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

    def censor(self, a: int, b: int) -> bool:
        """Bleep out mic samples a..b in the outgoing (delayed) voice. False if it was already sent."""
        with self.lock:
            if self.read_idx is None or b <= self.read_idx:
                return False
            self.censored.append((a, b))
            return a >= self.read_idx

    def set_delay(self, seconds: float) -> None:
        with self.lock:
            self.delay = int(max(0.0, min(4.0, seconds)) * self.sr)

    def read(self, n: int) -> np.ndarray:
        out = self._read(n)
        muted = time.monotonic() < self.mute_until
        if muted or self._mute.v > 0:
            out = out * (1.0 - self._mute.ramp(n, muted))
        return out.astype(np.float32)

    def _read(self, n: int) -> np.ndarray:
        with self.lock:
            target = self.write_idx - self.target - self.delay - n
            if self.read_idx is None or self.read_idx < target - int(0.15 * self.sr) or self.read_idx < self.write_idx - self.size:
                self.read_idx = max(0, target)   # too far behind (clock drift / startup): catch up
            if self.read_idx > target + int(0.15 * self.sr):
                self._holding = True             # the delay was just raised: hold back until it's reached
            if self._holding:
                if self.read_idx > target:
                    return np.zeros(n, np.float32)
                self._holding = False
            if self.write_idx - self.read_idx < n:
                return np.zeros(n, np.float32)   # underrun: wait for more mic audio
            p = self.read_idx % self.size
            first = min(n, self.size - p)
            out = np.empty(n, np.float32)
            out[:first] = self.buf[p : p + first]
            if first < n:
                out[first:] = self.buf[: n - first]
            start = self.read_idx
            self.read_idx += n
            if self.censored:
                self.censored = [(a, b) for a, b in self.censored if b > start]
                for a, b in self.censored:
                    lo, hi = max(a, start) - start, min(b, start + n) - start
                    if lo < hi:
                        k = np.arange(start + lo, start + hi)
                        out[lo:hi] = 0.25 * np.sin(2 * np.pi * 1000.0 * k / self.sr)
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
        self.loop: np.ndarray | None = None
        self.loop_pos = 0
        self.loop_gain = 0.0
        self.loop_target = 0.0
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

    def start_loop(self, clip_ref: np.ndarray, gain: float) -> None:
        """Loop a clip (hold music) quietly under everything else, fading in."""
        x = resample(clip_ref, REF_SR, self.sr).astype(np.float32)
        with self.lock:
            if self.loop is None or len(self.loop) != len(x):
                self.loop, self.loop_pos = x, 0
            self.loop_target = gain

    def stop_loop(self) -> None:
        with self.lock:
            self.loop_target = 0.0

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
            loop = self.loop
            if loop is not None:
                idx = (self.loop_pos + np.arange(frames)) % len(loop)
                self.loop_pos = int((self.loop_pos + frames) % len(loop))
                g = np.linspace(self.loop_gain, self.loop_target, frames, dtype=np.float32) if self.loop_gain != self.loop_target \
                    else np.float32(self.loop_gain)
                step = 1.0 / max(1.0, 0.5 * self.sr / frames)   # ~0.5 s fade
                if self.loop_gain < self.loop_target:
                    self.loop_gain = min(self.loop_target, self.loop_gain + step)
                elif self.loop_gain > self.loop_target:
                    self.loop_gain = max(self.loop_target, self.loop_gain - step)
                out += loop[idx] * g
                if self.loop_gain <= 0 and self.loop_target <= 0:
                    self.loop = None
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
        self.fx_mode = "off"          # voice effect for voice chat (see FX_MODES)
        self.fx_intensity = 0.0
        self.echo = EchoMeter(log)
        self.sr = 44100.0
        self.on_block = None          # callable(t, mono_block, sample_index) run on the worker thread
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
        fx = VoiceFX(self.sr)
        counter = [0]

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
            idx = counter[0]
            counter[0] += len(mono)
            pt = self.passthrough
            if pt is not None:
                try:
                    pt.write(fx.process(mono, self.fx_mode, self.fx_intensity))
                except Exception:
                    pt.write(mono)
            try:
                self._q.put_nowait((time.monotonic(), mono, idx))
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
                t, block, idx = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            self.last_block_time = t
            cb = self.on_block
            if cb is not None:
                try:
                    cb(t, block, idx)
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
