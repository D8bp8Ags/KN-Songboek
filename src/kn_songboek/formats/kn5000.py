"""Song files of the KN5000, an older model: not packed, and laid out otherwise. Read-only.

Own implementation from measurements on 6 songs of a diskette and 17 sets from downloads (2026-12-25); no
code copied (ADR-0004). What is read here comes out in the same shapes as KN6000/KN7000 files, so the
rest of the app does not need to know the model.

  PMT  76,976 bytes: "HK \\0", +0x10 names of 10 banks (16 each), +0xB0 80 panel memories of 0x3C0 bytes:
       78 12, name (16), 2 bytes, then tag/length blocks as on the later models, with other tags:
       0x10/0x11/0x12 RIGHT 1, RIGHT 2, LEFT: u16le sound number, 1 byte, volume
       0x48 rhythm: u8 number, u8 group (number 0x80 and up: variation 0-29 of the song's own .CMP);
            u16le tempo at +8
  CMP  "H\\0K\\0", +0x60 30 variations of 0x60 bytes: +0x0C meter (METERS), +0x0D bars - 1, +0x40 name (16)
  TM   29,354 bytes: "KN5000 SOUND RAM", 40 sounds of 0x1D6 bytes starting with a 16-char name, then the
       user drum kit (16-char name)
  LSW  "ZZ\\0\\0HK"
  SQT  10 song records of 0x800 bytes ("ZZZZ", signature 01 08; track directory and name where the KN7000 has
       them, panel memory blocks at +0x314), then the KN7000's cells of 256 bytes. The events are written
       {status, tick, data} instead of {tick, status, data}; every byte of an event after its status is
       below 0x80.

Not known: the names of the built-in rhythms and sounds, which are numbered otherwise than on later models."""
from __future__ import annotations

import struct
from typing import List, Optional, Tuple

from .songdata import FormatError, PanelBank, PanelMemory, PartSound, SoundFile, Style, _text, blocks

MODEL = "KN5000"
PMT_SIZE, PMT_BANKS, PMT_MEMORIES, PMT_MEMORY = 76976, 10, 0xB0, 0x3C0
CMP_VARS, CMP_VAR_SIZE, CMP_N_VARS, CMP_CELLS = 0x60, 0x60, 30, 0x1F00
TM_SIZE, TM_SOUND, TM_SOUNDS = 29354, 0x1D6, 40
SQT_SIGNATURE, SQT_RECORD, SQT_RECORDS, SQT_PANEL = b"\x01\x08", 0x800, 10, 0x314
OWN_SOUND = 0x80                     # sound numbers from here on: the song's own sounds (.TM)
# Meter byte -> beats in a bar. 9 counts six in a bar; all rhythms that have it are waltzes ("German 3/4").
METERS = {6: 3, 7: 4, 9: 3}
PARTS = {0x10: "R1", 0x11: "R2", 0x12: "L"}


def is_kn5000(data: bytes, ext: str) -> bool:
    """Whether this is a KN5000's file of this type, by its first bytes."""
    ext = ext.upper().strip(". ")
    return (ext == "PMT" and data[:4] == b"HK \0" or ext == "CMP" and data[:4] == b"H\0K\0"
            or ext == "TM" and data[:6] == b"KN5000" or ext == "LSW" and data[:6] == b"ZZ\0\0HK"
            or ext == "SQT" and data[:4] == b"ZZZZ" and data[5:7] == SQT_SIGNATURE)


def split(data: bytes, ext: str) -> List[bytes]:
    """The parts of a KN5000 file, as container.parse gives them; ValueError when it is cut short."""
    ext = ext.upper().strip(". ")
    need = {"PMT": PMT_SIZE, "TM": TM_SIZE, "CMP": CMP_CELLS, "SQT": SQT_RECORDS * SQT_RECORD}.get(ext, 0)
    if len(data) < need:
        raise ValueError("KN5000 file cut short: %d of %d bytes" % (len(data), need))
    return [bytes(data[:need]), bytes(data[need:])] if ext == "SQT" else [bytes(data)]


# ---------------------------------------------------------------- panel memories
def _rhythm(block: bytes) -> Optional[Tuple[int, Optional[int]]]:
    """(rhythm number for formats/rhythm.py, tempo) from a 0x48 block."""
    from .rhythm import SOURCE_KN5000, SOURCE_KN5000_MEMORY
    if len(block) < 10:
        return None
    own = block[0] >= 0x80
    number = block[0] & 0x7F if own else block[0] | block[1] << 8
    bpm = struct.unpack_from("<H", block, 8)[0]
    return (SOURCE_KN5000_MEMORY if own else SOURCE_KN5000) << 20 | number, bpm if 20 <= bpm <= 300 else None


def read_pmt(d: bytes) -> List[PanelBank]:
    if d[:4] != b"HK \0" or len(d) < PMT_SIZE:
        raise FormatError("not a KN5000 panel memory file (%d bytes)" % len(d))
    banks = []
    for b in range(PMT_BANKS):
        bank = PanelBank(b + 1, _text(d[0x10 + 16 * b:0x20 + 16 * b]), label=str(b + 1))
        for m in range(8):
            o = PMT_MEMORIES + (8 * b + m) * PMT_MEMORY
            pm = PanelMemory(m + 1, _text(d[o + 2:o + 18]))
            for tag, data in blocks(d, o + 0x14, o + PMT_MEMORY):
                if tag in PARTS and len(data) >= 4:
                    pm.sounds.append(PartSound(PARTS[tag], data[0], data[1], 0, data[3] & 0x7F, MODEL))
                elif tag == 0x48:
                    pm.rhythm, pm.tempo = _rhythm(data) or (None, None)
            bank.memories.append(pm)
        banks.append(bank)
    return banks


# ---------------------------------------------------------------- composer rhythms, own sounds
def variation(cmp: bytes, number: int) -> Optional[Tuple[Optional[str], Optional[int]]]:
    """(name, beats in a bar) of variation 0-29 in a .CMP."""
    if cmp[:4] != b"H\0K\0" or not 0 <= number < CMP_N_VARS or len(cmp) < CMP_CELLS:
        return None
    r = cmp[CMP_VARS + number * CMP_VAR_SIZE:][:CMP_VAR_SIZE]
    return _text(r[0x40:0x50]) or None, METERS.get(r[0x0C])


def read_cmp(d: bytes) -> List[Style]:
    """The variations with a name of their own; an emptied one is called "Clear" by the keyboard."""
    if d[:4] != b"H\0K\0" or len(d) < CMP_CELLS:
        raise FormatError("not a KN5000 composer file")
    names = [(variation(d, v) or (None, None))[0] for v in range(CMP_N_VARS)]
    return [Style(v + 1, n) for v, n in enumerate(names) if n and n != "Clear"]


def read_tm(d: bytes) -> SoundFile:
    if d[:16] != b"KN5000 SOUND RAM" or len(d) < TM_SIZE:
        raise FormatError("not a KN5000 sound file")
    names = [_text(d[0x10 + k * TM_SOUND:][:16]) for k in range(TM_SOUNDS + 1)]
    return SoundFile(MODEL, names[:TM_SOUNDS], names[TM_SOUNDS])


# ---------------------------------------------------------------- recordings
def song_panel(record: bytes) -> Tuple[Optional[int], Optional[int]]:
    """(rhythm number, tempo) in the panel memory of an SQT song record."""
    try:
        for tag, data in blocks(record, SQT_PANEL):
            if tag == 0x48:
                return _rhythm(data) or (None, None)
    except FormatError:
        pass
    return None, None


# The events that mean the same on later models, with the number of data bytes after the tick: note, tempo,
# rhythm starts, rhythm stops. The others (part and expression settings) are left out.
_KEEP = {0x90: 4, 0x80: 2, 0x85: 0, 0x86: 0}


def track_events(data: bytes) -> bytes:
    """A track's events rewritten in the KN7000's order, so formats/sqt.py reads them. A byte that cannot be
    there is passed on as it is: sqt.parse_track then stops and says the track is not complete."""
    out, i = bytearray(), 0
    while i < len(data):
        status = data[i]
        i += 1
        if status in (0x81, 0x82):
            out.append(status)
            if status == 0x82:
                break
            continue
        end = i
        while end < len(data) and data[end] < 0x80:
            end += 1
        args = data[i:end]
        if status < 0x80 or not args or (status in _KEEP and len(args) != _KEEP[status] + 1):
            out.append(0xFF)
            break
        if status in _KEEP:
            out += bytes([args[0], status]) + args[1:]
        i = end
    return bytes(out)
