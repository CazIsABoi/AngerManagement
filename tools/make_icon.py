"""Generate icon.ico (red circle with white sound bars) using only numpy + zlib."""

import struct
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent


def render(size: int) -> np.ndarray:
    ss = 4  # supersample for smooth edges
    n = size * ss
    y, x = np.mgrid[0:n, 0:n] / (n - 1)
    r = np.hypot(x - 0.5, y - 0.5)
    img = np.zeros((n, n, 4))
    circle = r <= 0.48
    t = np.clip(y, 0, 1)[..., None]
    top, bottom = np.array([0.98, 0.42, 0.30]), np.array([0.80, 0.12, 0.18])
    img[..., :3] = top * (1 - t) + bottom * t
    img[..., 3] = circle
    # Five white rounded bars like a sound meter
    heights = [0.22, 0.40, 0.56, 0.40, 0.22]
    bw = 0.075
    for i, h in enumerate(heights):
        cx = 0.5 + (i - 2) * 0.13
        bar = (np.abs(x - cx) <= bw / 2) & (np.abs(y - 0.5) <= h / 2)
        cap = (np.hypot(x - cx, y - (0.5 - h / 2)) <= bw / 2) | (np.hypot(x - cx, y - (0.5 + h / 2)) <= bw / 2)
        m = (bar | cap) & circle
        img[m, :3] = 1.0
    img = img.reshape(size, ss, size, ss, 4).mean(axis=(1, 3))
    # premultiplied average -> straight alpha
    a = img[..., 3:4]
    img[..., :3] = np.where(a > 0, img[..., :3], 0)
    return (np.clip(img, 0, 1) * 255).astype(np.uint8)


def png_bytes(rgba: np.ndarray) -> bytes:
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[row].tobytes() for row in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def build(path: Path) -> Path:
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [png_bytes(render(s)) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    for s, data in zip(sizes, images):
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    path.write_bytes(header + entries + b"".join(images))
    return path


if __name__ == "__main__":
    print("Wrote", build(ROOT / "icon.ico"))
