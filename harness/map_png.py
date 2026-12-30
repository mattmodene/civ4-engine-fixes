"""A standard-library PNG writer, a small RGB canvas and a 5x7 bitmap font, for the map render and diff (CEF-005 item 21).

Standard library only. Deterministic by construction: the PNG holds the signature, IHDR, one IDAT and IEND and nothing
else (no tIME, tEXt, gAMA or other ancillary chunk, no timestamp), every scanline uses filter 0, and the zlib stream is
made with a fixed compression level, window size and memory level. The same pixels therefore give the same bytes on one
machine; across machines the bytes can differ only if the installed zlib library compresses differently (the PNG still
decodes to the same pixels).
"""

from __future__ import annotations

import struct
import zlib

Color = tuple[int, int, int]

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ZLIB_LEVEL = 9


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def encode_png(width: int, height: int, rows: list[bytearray], level: int = ZLIB_LEVEL) -> bytes:
    """An 8-bit RGB PNG of ``rows`` (``height`` lines of ``3 * width`` bytes). ``level`` is the zlib level (default 9; the
    rendered-capture frames use a lower one for speed); a fixed level still gives the same bytes for the same pixels."""
    if width < 1 or height < 1 or len(rows) != height or any(len(r) != 3 * width for r in rows):
        raise ValueError("the pixel rows do not match the stated size")
    comp = zlib.compressobj(level, zlib.DEFLATED, 15, 8, zlib.Z_DEFAULT_STRATEGY)
    parts = [comp.compress(b"\x00" + bytes(r)) for r in rows]
    parts.append(comp.flush())
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", b"".join(parts)) + _chunk(b"IEND", b"")


def decode_png(data: bytes) -> tuple[int, int, list[bytes]]:
    """The inverse for what ``encode_png`` writes (filter 0, 8-bit RGB): (width, height, rows). Used by the tests and by
    anyone who wants to check a picture without an image library; it raises ValueError on anything else."""
    if data[:8] != PNG_SIGNATURE:
        raise ValueError("not a PNG")
    pos, idat, size = 8, b"", None
    chunks: list[str] = []
    while pos < len(data):
        (n,) = struct.unpack(">I", data[pos:pos + 4])
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        (crc,) = struct.unpack(">I", data[pos + 8 + n:pos + 12 + n])
        if crc != zlib.crc32(kind + body) & 0xFFFFFFFF:
            raise ValueError(f"bad CRC in {kind!r}")
        chunks.append(kind.decode("ascii"))
        if kind == b"IHDR":
            size = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    if size is None or size[2:] != (8, 2, 0, 0, 0):
        raise ValueError("not an 8-bit RGB PNG")
    width, height = size[0], size[1]
    raw = zlib.decompress(idat)
    stride = 3 * width + 1
    if len(raw) != stride * height or any(raw[y * stride] != 0 for y in range(height)):
        raise ValueError("unexpected scanline filter or size")
    return width, height, [raw[y * stride + 1:(y + 1) * stride] for y in range(height)]


def chunk_names(data: bytes) -> list[str]:
    """The chunk types of a PNG in order (the tests assert there is no ancillary chunk, hence no timestamp or text)."""
    pos, out = 8, []
    while pos < len(data):
        (n,) = struct.unpack(">I", data[pos:pos + 4])
        out.append(data[pos + 4:pos + 8].decode("ascii"))
        pos += 12 + n
    return out


class Canvas:
    """A ``width`` x ``height`` RGB picture held as one bytearray per line."""

    def __init__(self, width: int, height: int, background: Color = (255, 255, 255)):
        self.width, self.height = width, height
        line = bytes(background) * width
        self.rows = [bytearray(line) for _ in range(height)]

    def pixel(self, x: int, y: int) -> Color:
        r = self.rows[y]
        return r[3 * x], r[3 * x + 1], r[3 * x + 2]

    def fill_rect(self, x0: int, y0: int, w: int, h: int, color: Color) -> None:
        x1, y1 = min(self.width, x0 + w), min(self.height, y0 + h)
        x0, y0 = max(0, x0), max(0, y0)
        if x1 <= x0 or y1 <= y0:
            return
        seg = bytes(color) * (x1 - x0)
        for y in range(y0, y1):
            self.rows[y][3 * x0:3 * x1] = seg

    def blend_rect(self, x0: int, y0: int, w: int, h: int, color: Color, alpha_256: int) -> None:
        """Mix ``color`` over the rectangle with integer weight ``alpha_256``/256 (integers only: no float rounding)."""
        x1, y1 = min(self.width, x0 + w), min(self.height, y0 + h)
        x0, y0 = max(0, x0), max(0, y0)
        for y in range(y0, y1):
            r = self.rows[y]
            for x in range(x0, x1):
                i = 3 * x
                r[i] = (r[i] * (256 - alpha_256) + color[0] * alpha_256) >> 8
                r[i + 1] = (r[i + 1] * (256 - alpha_256) + color[1] * alpha_256) >> 8
                r[i + 2] = (r[i + 2] * (256 - alpha_256) + color[2] * alpha_256) >> 8

    def hline(self, x0: int, x1: int, y: int, color: Color, dash: int = 0) -> None:
        """A horizontal 1 px line over x0..x1-1; ``dash`` n draws n px on, n px off (0: solid)."""
        if not 0 <= y < self.height:
            return
        r = self.rows[y]
        for x in range(max(0, x0), min(self.width, x1)):
            if dash and (x // dash) % 2:
                continue
            r[3 * x:3 * x + 3] = bytes(color)

    def vline(self, x: int, y0: int, y1: int, color: Color, dash: int = 0) -> None:
        if not 0 <= x < self.width:
            return
        for y in range(max(0, y0), min(self.height, y1)):
            if dash and (y // dash) % 2:
                continue
            self.rows[y][3 * x:3 * x + 3] = bytes(color)

    def text(self, x: int, y: int, text: str, color: Color = (0, 0, 0), scale: int = 1) -> int:
        """Draw ``text`` (upper-cased; a character the font lacks is drawn as ``?``) with the 5x7 font; returns the x after it."""
        for ch in text.upper():
            glyph = FONT.get(ch, FONT["?"])
            for gy, line in enumerate(glyph):
                for gx, bit in enumerate(line):
                    if bit == "#":
                        self.fill_rect(x + gx * scale, y + gy * scale, scale, scale, color)
            x += 6 * scale
        return x

    def to_png(self) -> bytes:
        return encode_png(self.width, self.height, self.rows)


TEXT_HEIGHT = 7
TEXT_ADVANCE = 6


def text_width(text: str, scale: int = 1) -> int:
    return len(text) * TEXT_ADVANCE * scale

# fmt: off
FONT: dict[str, tuple[str, ...]] = {
    " ": (".....", ".....", ".....", ".....", ".....", ".....", "....."),
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "C": (".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."),
    "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": (".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": (".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "J": ("..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": ("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"),
    "N": ("#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "Q": (".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "S": (".####", "#....", "#....", ".###.", "....#", "....#", "####."),
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "W": ("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
    "X": ("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
    "Y": ("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."),
    "Z": ("#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
    "0": (".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."),
    "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": (".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"),
    "3": ("####.", "....#", "....#", ".###.", "....#", "....#", "####."),
    "4": ("...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."),
    "5": ("#####", "#....", "####.", "....#", "....#", "#...#", ".###."),
    "6": (".###.", "#....", "#....", "####.", "#...#", "#...#", ".###."),
    "7": ("#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": (".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."),
    "9": (".###.", "#...#", "#...#", ".####", "....#", "....#", ".###."),
    "_": (".....", ".....", ".....", ".....", ".....", ".....", "#####"),
    "-": (".....", ".....", ".....", "#####", ".....", ".....", "....."),
    ".": (".....", ".....", ".....", ".....", ".....", ".##..", ".##.."),
    ":": (".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."),
    ",": (".....", ".....", ".....", ".....", ".##..", "..#..", ".#..."),
    "/": ("....#", "....#", "...#.", "..#..", ".#...", "#....", "#...."),
    "=": (".....", ".....", "#####", ".....", "#####", ".....", "....."),
    "(": ("...#.", "..#..", ".#...", ".#...", ".#...", "..#..", "...#."),
    ")": (".#...", "..#..", "...#.", "...#.", "...#.", "..#..", ".#..."),
    "<": ("...#.", "..#..", ".#...", "#....", ".#...", "..#..", "...#."),
    ">": (".#...", "..#..", "...#.", "....#", "...#.", "..#..", ".#..."),
    "%": ("##..#", "##..#", "...#.", "..#..", ".#...", "#..##", "#..##"),
    "+": (".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."),
    "?": (".###.", "#...#", "....#", "...#.", "..#..", ".....", "..#.."),
}
# fmt: on
