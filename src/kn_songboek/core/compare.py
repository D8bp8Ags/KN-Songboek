"""What differs between two songs with the same name (the library's "versions").

The library groups byte-identical copies into one song; two songs with the same name whose files
differ are versions of each other. This module says what differs, setting by setting, so the player
sees it instead of only "2 versions":

  * "start": the panel as the song brings it when chosen (the panel memory in its LSW file);
  * "A:1".."C:8": the registration buttons (PMT), and each bank's name;
  * the recording (SQT), composer styles (CMP), pads (MSP), own sounds (TM) and the picture (HMP);
  * a file that only one of the two has.

What we cannot name is still counted: a block of a panel memory, or a file, whose bytes differ while
everything we read from it is the same, is an "unknown" difference (shown, never hidden).
Read only; every file that cannot be read becomes "unknown" rather than an error.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..formats import container, songdata, sqt

Reader = Callable[[str], Optional[bytes]]      # file type -> its raw bytes (None: the song has no such file)

START = "start"


@dataclass
class Difference:
    place: str                  # START, "A:1" (bank A, button 1), "bank A", or a file type ("SQT", "CMP" ...)
    group: str                  # "song", "button", "style", "R1", "keys", ... (panelsettings groups), "file"
    key: str                    # "tempo", "sound", "name", a panelsettings key, "unknown", "present" ...
    a: object = None            # this song's value
    b: object = None            # the other song's value
    fmt: str = "plain"          # as in panelsettings, plus "rhythm", "chord", "sound", "count", "names"
    sure: bool = True           # False: the place is known, its meaning not (show it orange)

    @property
    def topic(self) -> str:
        """The word for it in a short summary ("tempo", "sound", "effects" ...)."""
        k, g = self.key, self.group
        if k == "unknown":
            return "unknown"
        if k in ("tempo", "rhythm", "chord", "name", "sound"):
            return k
        if k == "volume" and g in ("R1", "R2", "L"):
            return "volume"
        if g in TOPIC_OF_GROUP:
            return TOPIC_OF_GROUP[g]
        if g in ("R1", "R2", "L", "CHORD", "BPEDAL"):
            return "midi" if k == "midi_channel" else "effects"
        if g == "keys":
            return "transpose" if k == "transpose" else "keys"
        return "other"


TOPIC_OF_GROUP = {"style": "rhythm", "volumes": "volume", "effects": "effects", "eq": "effects",
                  "pedals": "pedals", "midi": "midi", "seq": "seq", "bank": "name", "recording": "recording",
                  "styles": "styles", "pads": "pads", "own_sounds": "own_sounds", "picture": "picture",
                  "file": "file"}
# the order a summary names them in: what a player hears first
TOPICS = ("tempo", "sound", "rhythm", "chord", "transpose", "volume", "effects", "keys", "pedals", "name",
          "recording", "styles", "pads", "own_sounds", "seq", "midi", "picture", "file", "other", "unknown")


@dataclass
class Comparison:
    diffs: List[Difference] = field(default_factory=list)
    other_song: bool = False    # the buttons carry other names: probably another song under the same name
    cmp_a: Optional[bytes] = None   # the songs' composer styles (unpacked CMP), to name MEMORY rhythms
    cmp_b: Optional[bytes] = None

    def topics(self) -> List[str]:
        have = {d.topic for d in self.diffs}
        return [t for t in TOPICS if t in have]

    @property
    def unknown(self) -> int:
        return sum(int(d.a or 0) for d in self.diffs if d.key == "unknown")


# ---------------------------------------------------------------------------------- panel memories
def _summary(found: Dict[int, bytes]) -> List[Tuple[Tuple[str, str], object, str, bool]]:
    """((group, key), value, fmt, sure) of everything we can name in one panel memory."""
    pm = songdata.memory_summary(found)
    out: List[Tuple[Tuple[str, str], object, str, bool]] = [
        (("button", "name"), pm.name, "plain", True),
        (("song", "tempo"), pm.tempo, "plain", True),
        (("song", "rhythm"), pm.rhythm, "rhythm", True),
        (("song", "chord"), pm.chord, "chord", True)]
    for s in pm.sounds:
        out.append(((s.part, "sound"), "%d/%d/%d" % (s.program, s.lsb, s.msb), "sound", True))
        out.append(((s.part, "volume"), s.volume, "plain", True))
    out += [((x["group"], x["key"]), x["value"], x["fmt"], x["sure"]) for x in pm.settings]
    return out


def _named(found: Dict[int, bytes]) -> Dict[Tuple[str, str], object]:
    return {k: v for k, v, _, _ in _summary(found)}


def compare_memory(place: str, a: Dict[int, bytes], b: Dict[int, bytes]) -> List[Difference]:
    """Setting by setting, then the blocks whose bytes differ while nothing we name differs."""
    sa, sb = _summary(a), _summary(b)
    va, vb = {k: v for k, v, _, _ in sa}, {k: v for k, v, _, _ in sb}
    out: List[Difference] = []
    seen = set()
    for k, _, fmt, sure in sa + sb:              # in reading order; a setting only one has counts too
        if k in seen:
            continue
        seen.add(k)
        x, y = va.get(k), vb.get(k)
        if x != y and not (k[1] == "name" and not (x or y)):
            out.append(Difference(place, k[0], k[1], x, y, fmt, sure))
    unknown = 0
    named_a = _named(a)
    for tag in sorted(set(a) | set(b)):
        if a.get(tag) == b.get(tag):
            continue
        swapped = dict(a)                       # does taking this one block from b change anything named?
        if tag in b:
            swapped[tag] = b[tag]
        else:
            swapped.pop(tag, None)
        if _named(swapped) == named_a:
            unknown += 1
    if unknown:
        out.append(Difference(place, "song", "unknown", unknown, None, "count", sure=False))
    return out


def _bank_names(memories) -> Dict[str, str]:
    return {label: name for label, name, _, _, _ in memories}


def compare_pmt(a: bytes, b: bytes) -> Tuple[List[Difference], bool]:
    """The registration buttons; and whether they look like another song (other button names)."""
    ma, mb = songdata.pmt_memory_blocks(a), songdata.pmt_memory_blocks(b)
    out: List[Difference] = []
    na, nb = _bank_names(ma), _bank_names(mb)
    for label in sorted(set(na) | set(nb), key=lambda x: (len(x), x)):
        if na.get(label, "") != nb.get(label, ""):
            out.append(Difference("bank " + label, "bank", "name", na.get(label), nb.get(label)))
    by_b = {(x[0], x[2]): x for x in mb}
    for label, _, n, blocks_a, raw_a in ma:
        other = by_b.get((label, n))
        if other is None or raw_a == other[4]:
            continue
        out += compare_memory("%s:%d" % (label, n), blocks_a, other[3])
    return out, _names(ma) != _names(mb)


def _names(memories) -> List[str]:
    """The button names, most used first (empty names left out)."""
    count: Dict[str, int] = {}
    for _, _, _, found, _ in memories:
        name = songdata.memory_summary(found).name
        if name:
            count[name.upper()] = count.get(name.upper(), 0) + 1
    return sorted(count, key=lambda n: (-count[n], n))[:1]


# ---------------------------------------------------------------------------------- the other files
def _parts(raw: bytes, ext: str) -> Optional[List[bytes]]:
    try:
        return container.parse(raw, ext).parts
    except Exception:                           # unreadable: its bytes still count as a difference
        return None


def _recording(parts: List[bytes]) -> Dict[str, object]:
    songs = sqt.read_songs(parts[0], parts[1] if len(parts) > 1 else b"")
    played = [q for q in songs if q.has_events]
    return {"recorded": bool(played), "notes": sum(q.notes for q in played),
            "beats": sum(q.beats for q in played),
            "tempo": next((q.tempo for q in played if q.tempo), None)}


def _styles(parts: List[bytes]) -> List[str]:
    return [x.name for x in songdata.read_cmp(parts[0])]


def _pads(parts: List[bytes]) -> List[str]:
    f = songdata.read_msp(parts[0])
    return [x for x in f.user_pads if x] + [b.name for b in f.banks]


def _sounds(parts: List[bytes]) -> List[str]:
    f = songdata.read_tm(parts[0])
    return [x for x in f.sounds if x] + ([f.drum_kit] if f.drum_kit else [])


READERS = {"SQT": ("recording", _recording), "CMP": ("styles", _styles), "MSP": ("pads", _pads),
           "TM": ("own_sounds", _sounds)}
GROUP_OF_FILE = {"SQT": "recording", "CMP": "styles", "MSP": "pads", "TM": "own_sounds", "HMP": "picture",
                 "PMT": "button", "LSW": "song"}


def compare_file(ext: str, a: bytes, b: bytes) -> List[Difference]:
    """One file type of both songs whose bytes differ: what we can name, else one unknown difference."""
    group = GROUP_OF_FILE.get(ext, "file")
    if ext == "HMP":
        return [Difference(ext, "picture", "picture", True, True, "changed")]
    if ext in READERS:
        pa, pb = _parts(a, ext), _parts(b, ext)
        key, read = READERS[ext]
        try:
            va, vb = read(pa), read(pb)
        except Exception:
            va = vb = None
        if va is not None and va != vb:
            if isinstance(va, dict):
                return [Difference(ext, group, k, va[k], vb[k]) for k in va if va[k] != vb[k]]
            return [Difference(ext, group, key, va, vb, "names")]
    return [Difference(ext, group, "unknown", 1, None, "count", sure=False)]


def compare(read_a: Reader, exts_a: Sequence[str], read_b: Reader, exts_b: Sequence[str]) -> Comparison:
    """Everything that differs between song a and song b (read_a/read_b give a file's raw bytes)."""
    out = Comparison()
    for ext, read, exts, side in (("CMP", read_a, exts_a, "cmp_a"), ("CMP", read_b, exts_b, "cmp_b")):
        raw = read(ext) if ext in exts else None
        parts = _parts(raw, ext) if raw else None
        setattr(out, side, parts[0] if parts else None)
    for ext in sorted(set(exts_a) | set(exts_b), key=_file_order):
        ra = read_a(ext) if ext in exts_a else None
        rb = read_b(ext) if ext in exts_b else None
        if ra == rb:
            continue
        if ra is None or rb is None:
            out.diffs.append(Difference(ext, "file", "present", ra is not None, rb is not None, "onoff"))
            continue
        if ext == "LSW":
            out.diffs += _compare_lsw(ra, rb)
        elif ext == "PMT":
            pa, pb = _parts(ra, ext), _parts(rb, ext)
            try:
                diffs, other = compare_pmt(pa[0], pb[0])
            except Exception:
                diffs, other = [Difference(ext, "button", "unknown", 1, None, "count", sure=False)], False
            out.diffs += diffs
            out.other_song = out.other_song or other
        else:
            out.diffs += compare_file(ext, ra, rb)
    return out


def _compare_lsw(a: bytes, b: bytes) -> List[Difference]:
    pa, pb = _parts(a, "LSW"), _parts(b, "LSW")
    if not pa or not pb:
        return [Difference(START, "song", "unknown", 1, None, "count", sure=False)]
    out: List[Difference] = []
    ba, bb = songdata.lsw_blocks(pa[0]), songdata.lsw_blocks(pb[0])
    rest_differs = len(pa) != len(pb) or any(x != y for x, y in zip(pa[1:], pb[1:]))
    if ba is None or bb is None:
        rest_differs = rest_differs or pa[0] != pb[0]
    else:
        out += compare_memory(START, ba, bb)
        end_a = pa[0][songdata.LSW_MEMORY + _blocks_len(pa[0]):]
        end_b = pb[0][songdata.LSW_MEMORY + _blocks_len(pb[0]):]
        rest_differs = rest_differs or end_a != end_b
    if rest_differs:                            # bytes outside the panel memory: count them, unnamed
        known = next((d for d in out if d.key == "unknown"), None)
        if known is not None:
            known.a = int(known.a) + 1
        else:
            out.append(Difference(START, "song", "unknown", 1, None, "count", sure=False))
    return out


def _blocks_len(part: bytes) -> int:
    n = 0
    for _, data in songdata.blocks(part, songdata.LSW_MEMORY):
        n += 2 + len(data)
    return n + 1                                # the FF end mark


def _file_order(ext: str) -> Tuple[int, str]:
    order = ("LSW", "PMT", "SQT", "CMP", "MSP", "TM", "HMP")
    return (order.index(ext) if ext in order else len(order), ext)
