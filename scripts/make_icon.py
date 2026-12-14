#!/usr/bin/env python3
"""Draw vscode/media/icon.png (128x128): an inbox tray with a badge. Standard library only.

Each pixel is the average of 4x4 samples of a few signed-distance shapes, then written as a PNG.
"""
import math
import struct
import zlib
from pathlib import Path

SIZE, SS = 128, 4
BG = (30, 42, 74)          # deep blue
TRAY = (236, 241, 250)     # near white
BADGE = (255, 140, 60)     # orange


def rounded_rect(x, y, x0, y0, x1, y1, r):
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    hx, hy = (x1 - x0) / 2 - r, (y1 - y0) / 2 - r
    dx, dy = abs(x - cx) - hx, abs(y - cy) - hy
    return math.hypot(max(dx, 0), max(dy, 0)) + min(max(dx, dy), 0) - r


def segment(x, y, ax, ay, bx, by):
    px, py, vx, vy = x - ax, y - ay, bx - ax, by - ay
    t = max(0.0, min(1.0, (px * vx + py * vy) / (vx * vx + vy * vy)))
    return math.hypot(px - vx * t, py - vy * t)


LINE = [(24, 74), (44, 74), (52, 86), (76, 86), (84, 74), (104, 74)]


def color_at(x, y):
    if rounded_rect(x, y, 0, 0, 128, 128, 28) > 0:
        return None
    c = BG
    tray = abs(rounded_rect(x, y, 24, 40, 104, 100, 12)) < 3.6
    line = min(segment(x, y, *LINE[i], *LINE[i + 1]) for i in range(len(LINE) - 1)) < 3.6
    if tray or line:
        c = TRAY
    d = math.hypot(x - 100, y - 36)
    if d < 21:
        c = BG
    if d < 16:
        c = BADGE
    return c


def main():
    rows = []
    for py in range(SIZE):
        row = bytearray([0])
        for px in range(SIZE):
            acc, n = [0, 0, 0], 0
            for sy in range(SS):
                for sx in range(SS):
                    c = color_at(px + (sx + 0.5) / SS, py + (sy + 0.5) / SS)
                    if c:
                        acc = [a + b for a, b in zip(acc, c)]
                        n += 1
            if n:
                row += bytes([round(a / n) for a in acc]) + bytes([round(255 * n / SS / SS)])
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))
    out = Path(__file__).resolve().parent.parent / "vscode" / "media" / "icon.png"
    out.write_bytes(png)
    print(f"wrote {out} ({len(png)} bytes)")


if __name__ == "__main__":
    main()
