"""OSC codec mirroring MusicBridge.cs (Osc.Encode / Osc.Parse).

Same wire rules as the C# implementation: 4-byte-aligned null-padded
strings, type tags i f s h d T F N b, bundles, and malformed packets
(truncated, unterminated strings, unknown tags) dropped silently.
"""
from __future__ import annotations

import struct


def _pad_string(s: str) -> bytes:
    b = s.encode("utf-8")
    return b + b"\x00" * (4 - (len(b) % 4))


def encode(address: str, *args) -> bytes:
    tags = ","
    payload = b""
    for a in args:
        if isinstance(a, bool):
            tags += "T" if a else "F"
        elif isinstance(a, int):
            tags += "i"; payload += struct.pack(">i", a)
        elif isinstance(a, float):
            tags += "f"; payload += struct.pack(">f", a)
        elif isinstance(a, str):
            tags += "s"; payload += _pad_string(a)
        elif a is None:
            tags += "N"
        else:
            raise TypeError(f"unsupported OSC arg type: {type(a).__name__}")
    return _pad_string(address) + _pad_string(tags) + payload


def _read_string(b: bytes, pos: int, end: int):
    start = pos
    while pos < end and b[pos] != 0:
        pos += 1
    if pos >= end:
        return None, end  # unterminated: truncated packet
    return b[start:pos].decode("utf-8", "replace"), start + ((pos - start + 4) & ~3)


def parse(data: bytes) -> list:
    """Returns [(address, [args...]), ...]; malformed input yields []."""
    out = []
    try:
        _parse_element(data, 0, len(data), out)
    except Exception:
        return out
    return out


def _parse_element(b: bytes, start: int, end: int, out: list) -> None:
    if end - start < 4:
        return
    if b[start:start + 1] == b"#":  # bundle: 16-byte header, then sized elements
        p = start + 16
        while p + 4 <= end:
            (size,) = struct.unpack_from(">i", b, p); p += 4
            if size <= 0 or p + size > end:
                break
            _parse_element(b, p, p + size, out)
            p += size
        return
    pos = start
    addr, pos = _read_string(b, pos, end)
    if not addr or not addr.startswith("/"):
        return
    args = []
    if pos < end:
        tags, pos = _read_string(b, pos, end)
        if tags is None:
            return
        if tags.startswith(","):
            for t in tags[1:]:
                if t == "i":
                    if pos + 4 > end: return
                    args.append(struct.unpack_from(">i", b, pos)[0]); pos += 4
                elif t == "f":
                    if pos + 4 > end: return
                    args.append(struct.unpack_from(">f", b, pos)[0]); pos += 4
                elif t == "s":
                    s, pos = _read_string(b, pos, end)
                    if s is None: return
                    args.append(s)
                elif t == "h":
                    if pos + 8 > end: return
                    args.append(struct.unpack_from(">q", b, pos)[0]); pos += 8
                elif t == "d":
                    if pos + 8 > end: return
                    args.append(struct.unpack_from(">d", b, pos)[0]); pos += 8
                elif t == "T":
                    args.append(True)
                elif t == "F":
                    args.append(False)
                elif t == "N":
                    args.append(None)
                elif t == "b":
                    if pos + 4 > end: return
                    n = struct.unpack_from(">i", b, pos)[0]
                    if n < 0 or pos + 4 + ((n + 3) & ~3) > end: return
                    pos += 4 + ((n + 3) & ~3); args.append(None)
                else:
                    return  # unknown tag: size unknowable, drop message
    out.append((addr, args))
