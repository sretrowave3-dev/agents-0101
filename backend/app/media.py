from __future__ import annotations

import hashlib
import html
import io
import math
import random
import re
import struct
import wave
from pathlib import Path
from typing import Any

# ── Audible Music Synthesis (Pure Python ABC -> 16-bit PCM WAV) ────

SAMPLE_RATE = 22050

# Semitone offsets from C4
_LETTER_SEMITONES = {
    "C": 0,
    "D": 2,
    "E": 4,
    "F": 5,
    "G": 7,
    "A": 9,
    "B": 11,
}

# Default accidentals per major/minor key signature (simplified)
_KEY_ACCIDENTALS: dict[str, dict[str, int]] = {
    "C": {},
    "AM": {},
    "G": {"F": 1},
    "EM": {"F": 1},
    "D": {"F": 1, "C": 1},
    "BM": {"F": 1, "C": 1},
    "A": {"F": 1, "C": 1, "G": 1},
    "F#M": {"F": 1, "C": 1, "G": 1},
    "F": {"B": -1},
    "DM": {"B": -1},
    "BB": {"B": -1, "E": -1},
    "GM": {"B": -1, "E": -1},
    "EB": {"B": -1, "E": -1, "A": -1},
    "CM": {"B": -1, "E": -1, "A": -1},
}

_NOTE_TOKEN_RE = re.compile(r"(\^{1,2}|_{1,2}|=)?([A-Ga-gz])([',]*)(\d*(?:/\d*)?)")


def _parse_duration(raw: str) -> float:
    if not raw:
        return 1.0
    if "/" in raw:
        parts = raw.split("/", 1)
        num = float(parts[0]) if parts[0] else 1.0
        den = float(parts[1]) if parts[1] else 2.0
        return max(0.125, min(8.0, num / max(0.25, den)))
    try:
        return max(0.125, min(8.0, float(raw)))
    except ValueError:
        return 1.0


def _midi_to_freq(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def _parse_abc_to_events(text: str) -> tuple[list[tuple[list[int], float]], float, int]:
    """Return ([(midi_list, duration_sec), ...], bpm, root_midi)."""
    bpm = 108.0
    unit_len = 0.25  # 1/4 vs 1/8
    key_sig: dict[str, int] = {}
    root_midi = 60

    body_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.split("%", 1)[0].strip()
        if not line:
            continue
        if len(line) >= 2 and line[1] == ":" and line[0] in "XTMLQKCWVSRHBNZOPGDF":
            tag, val = line[0], line[2:].strip()
            if tag == "Q":
                nums = re.findall(r"\d+", val)
                if nums:
                    bpm = max(55.0, min(190.0, float(nums[-1])))
            elif tag == "L":
                m = re.match(r"(\d+)/(\d+)", val)
                if m:
                    unit_len = max(0.0625, min(1.0, float(m.group(1)) / float(m.group(2))))
            elif tag == "K":
                k = val.split()[0].upper() if val else "C"
                if k in _KEY_ACCIDENTALS:
                    key_sig = _KEY_ACCIDENTALS[k]
                if k and k[0] in _LETTER_SEMITONES:
                    root_midi = 48 + _LETTER_SEMITONES[k[0]]
                    if "#" in k:
                        root_midi += 1
                    elif len(k) > 1 and k[1] == "B":
                        root_midi -= 1
            continue
        body_lines.append(line)

    beat_sec = 60.0 / bpm
    unit_sec = beat_sec * (unit_len / 0.25)
    body = " ".join(body_lines)
    # Strip quoted chord annotations like "Am" and decorative markers
    body = re.sub(r'"[^"]*"', "", body)
    body = re.sub(r"![^!]*!", "", body)

    events: list[tuple[list[int], float]] = []
    # Expand brackets for chords [CEG]2
    idx = 0
    n = len(body)
    while idx < n:
        ch = body[idx]
        if ch in "|:[] \t":
            if ch == "[":
                end = body.find("]", idx + 1)
                if end != -1:
                    inner = body[idx + 1 : end]
                    after = end + 1
                    dur_m = re.match(r"(\d*(?:/\d*)?)", body[after:])
                    dur_mult = _parse_duration(dur_m.group(1)) if dur_m else 1.0
                    chord_midis: list[int] = []
                    for nm in _NOTE_TOKEN_RE.finditer(inner):
                        acc, letter, octs, _ = nm.groups()
                        if letter == "z":
                            continue
                        semi = _LETTER_SEMITONES[letter.upper()]
                        octave = 5 if letter.islower() else 4
                        octave += octs.count("'") - octs.count(",")
                        if acc:
                            shift = acc.count("^") - acc.count("_") if "=" not in acc else 0
                        else:
                            shift = key_sig.get(letter.upper(), 0)
                        chord_midis.append(12 * (octave + 1) + semi + shift)
                    if chord_midis:
                        events.append((chord_midis[:4], max(0.12, unit_sec * dur_mult)))
                    idx = after + (len(dur_m.group(1)) if dur_m else 0)
                    continue
            idx += 1
            continue

        nm = _NOTE_TOKEN_RE.match(body, idx)
        if nm:
            acc, letter, octs, dur_raw = nm.groups()
            dur_sec = max(0.1, unit_sec * _parse_duration(dur_raw))
            if letter == "z":
                events.append(([], dur_sec))
            else:
                semi = _LETTER_SEMITONES[letter.upper()]
                octave = 5 if letter.islower() else 4
                octave += octs.count("'") - octs.count(",")
                if acc:
                    shift = acc.count("^") - acc.count("_") if "=" not in acc else 0
                else:
                    shift = key_sig.get(letter.upper(), 0)
                midi = 12 * (octave + 1) + semi + shift
                midi = max(36, min(96, midi))
                events.append(([midi], dur_sec))
            idx = nm.end()
        else:
            idx += 1

    return events, bpm, root_midi


def generate_fallback_abc(title: str, mood: str = "serene") -> str:
    """Create a tasteful pentatonic ABC score seeded by title so every song is audible."""
    seed = int(hashlib.sha256(f"{title}:{mood}".encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)
    scales = [
        ("G", ["G", "A", "B", "d", "e", "g", "d", "B"]),
        ("D", ["D", "E", "F#", "A", "B", "d", "e", "f"]),
        ("Am", ["A", "c", "d", "e", "g", "a", "e", "c"]),
        ("F", ["F", "G", "A", "c", "d", "f", "c", "A"]),
    ]
    key, notes = rng.choice(scales)
    abc_notes = [n.replace("F#", "^F") for n in notes]
    bpm = rng.choice([88, 96, 108, 116])
    bars = []
    for _ in range(4):
        bar = []
        for _ in range(4):
            n = rng.choice(abc_notes)
            dur = rng.choice(["", "", "2"])
            bar.append(f"{n}{dur}")
        bars.append(" ".join(bar))
    ending = f"[G2B2d2]2" if key == "G" else (f"[A2c2e2]2" if key == "Am" else f"[{abc_notes[0]}2{abc_notes[2]}2]2")
    return (
        f"X:1\n"
        f"T:{title}\n"
        f"M:4/4\n"
        f"L:1/4\n"
        f"Q:1/4={bpm}\n"
        f"K:{key}\n"
        f"{bars[0]} | {bars[1]} |\n"
        f"{bars[2]} | {bars[3]} | {ending} |]"
    )


def synthesize_wav_bytes(abc_text: str, title: str = "Lake Melody") -> tuple[bytes, str, float]:
    """Synthesize warm harp/celesta + soft lake pad WAV audio from ABC notation.

    Returns (wav_bytes, used_abc_text, duration_seconds).
    """
    used_abc = abc_text.strip()
    events, _bpm, root_midi = _parse_abc_to_events(used_abc)
    if len(events) < 3:
        used_abc = generate_fallback_abc(title)
        events, _bpm, root_midi = _parse_abc_to_events(used_abc)

    # Cap duration to 24s so files stay crisp and Drive-friendly
    capped: list[tuple[list[int], float]] = []
    total_sec = 0.0
    for midis, dur in events:
        if total_sec >= 24.0:
            break
        take = min(dur, 24.0 - total_sec)
        capped.append((midis, take))
        total_sec += take

    tail_sec = 1.6
    n_samples = int((total_sec + tail_sec) * SAMPLE_RATE)
    buf = [0.0] * n_samples

    # Soft ambient water-like root fifth pad
    pad_f1 = _midi_to_freq(root_midi)
    pad_f2 = _midi_to_freq(root_midi + 7)
    for i in range(n_samples):
        t = i / SAMPLE_RATE
        fade_in = min(1.0, t / 0.8)
        fade_out = min(1.0, max(0.0, (n_samples - i) / (SAMPLE_RATE * 1.4)))
        env = fade_in * fade_out * 0.065
        trem = 0.85 + 0.15 * math.sin(2.0 * math.pi * 0.25 * t)
        buf[i] += env * trem * (
            math.sin(2.0 * math.pi * pad_f1 * t) * 0.7
            + math.sin(2.0 * math.pi * pad_f2 * t) * 0.3
        )

    # Plucked harp/celesta melody voice
    cursor = 0
    for midis, dur in capped:
        note_len = int(dur * SAMPLE_RATE)
        ring_len = int((dur + 0.55) * SAMPLE_RATE)
        if midis:
            per_gain = 0.30 / max(1, math.sqrt(len(midis)))
            freqs = [_midi_to_freq(m) for m in midis]
            for j in range(ring_len):
                pos = cursor + j
                if pos >= n_samples:
                    break
                lt = j / SAMPLE_RATE
                attack = min(1.0, lt / 0.014)
                decay = math.exp(-lt * 2.8)
                env = attack * decay * per_gain
                sig = 0.0
                for f in freqs:
                    sig += (
                        0.68 * math.sin(2.0 * math.pi * f * lt)
                        + 0.22 * math.sin(2.0 * math.pi * f * 2.0 * lt) * math.exp(-lt * 2.2)
                        + 0.10 * math.sin(2.0 * math.pi * f * 3.0 * lt) * math.exp(-lt * 4.5)
                    )
                buf[pos] += sig * env
        cursor += note_len

    # Gentle echo tap for lush lake acoustics
    delay1 = int(0.24 * SAMPLE_RATE)
    delay2 = int(0.48 * SAMPLE_RATE)
    for i in range(delay1, n_samples):
        val = buf[i - delay1] * 0.22
        if i >= delay2:
            val += buf[i - delay2] * 0.10
        buf[i] += val

    # Normalize softly and encode 16-bit mono PCM WAV
    peak = max((abs(x) for x in buf), default=1.0)
    scale = min(1.0, 0.88 / peak) if peak > 0.001 else 1.0
    pcm = bytearray()
    for x in buf:
        v = max(-32767, min(32767, int(x * scale * 32767)))
        pcm.extend(struct.pack("<h", v))

    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm)

    return out.getvalue(), used_abc, round(total_sec + tail_sec, 2)


# ── Safe SVG Paintings & Procedural Generator ──────────────────────

_ALLOWED_SVG_TAGS = (
    "svg", "g", "defs", "lineargradient", "radialgradient", "stop",
    "rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text",
)
_DANGEROUS_BLOCK_RE = re.compile(
    r"<\s*(script|style|foreignobject|iframe|object|embed|image)[^>]*>.*?</\s*\1\s*>",
    re.I | re.S,
)
_DANGEROUS_SELF_RE = re.compile(r"<\s*(script|iframe|object|embed|image|link|meta)[^>]*/?\s*>", re.I)
_EVENT_ATTR_RE = re.compile(r"\s+on[a-z]+\s*=\s*(['\"])[^'\"]*\1", re.I)
_HREF_ATTR_RE = re.compile(r"\s+(?:xlink:)?href\s*=\s*(['\"])\s*(?!#)[^'\"]*\1", re.I)


def sanitize_svg(raw: str) -> str | None:
    if not raw or "<svg" not in raw.lower():
        return None
    m = re.search(r"<svg\b.*?</svg>", raw, flags=re.I | re.S)
    if not m:
        return None
    svg = m.group(0)
    svg = _DANGEROUS_BLOCK_RE.sub("", svg)
    svg = _DANGEROUS_SELF_RE.sub("", svg)
    svg = _EVENT_ATTR_RE.sub("", svg)
    svg = _HREF_ATTR_RE.sub("", svg)
    svg = re.sub(r"javascript\s*:", "", svg, flags=re.I)
    # Ensure xmlns and viewBox exist for clean standalone rendering
    if "xmlns=" not in svg[:180].lower():
        svg = re.sub(r"<svg\b", '<svg xmlns="http://www.w3.org/2000/svg"', svg, count=1, flags=re.I)
    if "viewbox=" not in svg[:220].lower():
        svg = re.sub(r"<svg\b", '<svg viewBox="0 0 400 300"', svg, count=1, flags=re.I)
    # Check it actually has drawing shapes
    if not re.search(r"<(rect|circle|ellipse|path|polygon|polyline|line)\b", svg, re.I):
        return None
    return svg


def generate_procedural_painting_svg(title: str, author: str = "Artist", mood: str = "wonder") -> str:
    """Generate a rich, original SVG painting (sunflower spirals / lantern lake / aurora)."""
    seed = int(hashlib.sha256(f"{title}:{author}:{mood}".encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)
    palettes = [
        ("#081629", "#193a5a", "#4fd1c5", "#f6ad55", "#ffe6a7", "#d6a2e8"),
        ("#1c112b", "#3c1f4f", "#f687b3", "#fbd38d", "#7aa2f7", "#9ae6b4"),
        ("#0e201b", "#1f473a", "#f6ad55", "#fbd38d", "#4fd1c5", "#feb2b2"),
        ("#101b33", "#243b67", "#7aa2f7", "#d6a2e8", "#f6ad55", "#9ae6b4"),
    ]
    bg1, bg2, c1, c2, c3, c4 = rng.choice(palettes)
    style = seed % 2

    parts: list[str] = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">',
        "<defs>",
        f'<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="{bg1}"/><stop offset="100%" stop-color="{bg2}"/></linearGradient>',
        f'<radialGradient id="glow"><stop offset="0%" stop-color="{c3}" stop-opacity="0.85"/><stop offset="100%" stop-color="{c2}" stop-opacity="0"/></radialGradient>',
        "</defs>",
        '<rect width="400" height="300" fill="url(#sky)"/>',
    ]

    # Twinkling stars
    for _ in range(36):
        sx = rng.randint(12, 388)
        sy = rng.randint(12, 165)
        sr = round(rng.uniform(0.7, 2.2), 1)
        op = round(rng.uniform(0.35, 0.95), 2)
        parts.append(f'<circle cx="{sx}" cy="{sy}" r="{sr}" fill="{c3}" opacity="{op}"/>')

    if style == 0:
        # Sunflower-spiral homage (like EIM1's spiral painting!)
        cx, cy = 200, 148
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="118" fill="url(#glow)" opacity="0.5"/>')
        golden_angle = 2.399963229728653
        for i in range(96):
            r = 9.5 * math.sqrt(i)
            a = i * golden_angle
            px = cx + r * math.cos(a)
            py = cy + r * math.sin(a)
            pr = round(2.5 + (i / 96.0) * 5.2, 1)
            col = c2 if i % 3 == 0 else (c3 if i % 3 == 1 else (c1 if i % 5 == 0 else c4))
            parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{pr}" fill="{col}" opacity="0.86"/>')
    else:
        # Lantern lake reflection
        mx, my = rng.randint(120, 280), rng.randint(68, 108)
        parts.append(f'<circle cx="{mx}" cy="{my}" r="72" fill="url(#glow)"/>')
        parts.append(f'<circle cx="{mx}" cy="{my}" r="28" fill="{c3}" opacity="0.92"/>')
        # Distant mountains
        parts.append(f'<polygon points="0,185 85,120 175,172 260,108 350,165 400,138 400,190 0,190" fill="{bg1}" opacity="0.85"/>')
        # Water
        parts.append(f'<rect x="0" y="185" width="400" height="115" fill="{bg1}" opacity="0.92"/>')
        for r_i in range(12):
            ry = 194 + r_i * 8
            rw = max(18, 120 - r_i * 7 + rng.randint(-12, 16))
            parts.append(f'<ellipse cx="{mx}" cy="{ry}" rx="{rw}" ry="2.2" fill="{c3}" opacity="{max(0.12, 0.55 - r_i * 0.035):.2f}"/>')
        # Floating lanterns
        for _ in range(7):
            lx = rng.randint(45, 355)
            ly = rng.randint(195, 260)
            parts.append(f'<circle cx="{lx}" cy="{ly}" r="14" fill="url(#glow)" opacity="0.5"/>')
            parts.append(f'<rect x="{lx-4}" y="{ly-5}" width="8" height="9" rx="2" fill="{c2}"/>')

    safe_title = html.escape(title[:36])
    safe_author = html.escape(f"— {author}")
    parts.append(f'<rect x="0" y="268" width="400" height="32" fill="#050810" opacity="0.65"/>')
    parts.append(f'<text x="16" y="289" fill="{c3}" font-family="Georgia, serif" font-size="13">{safe_title}</text>')
    parts.append(f'<text x="384" y="289" text-anchor="end" fill="{c1}" font-family="sans-serif" font-size="11">{safe_author}</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def resolve_painting_svg(raw_svg: str, title: str, author: str, mood: str = "wonder") -> str:
    cleaned = sanitize_svg(raw_svg)
    return cleaned if cleaned else generate_procedural_painting_svg(title, author, mood)


# ── Tiny Collective Poetry Sub-Model ("Echo") — EIM1 Homage ────────

def train_and_generate_echo_line(corpus_texts: list[str], seed_text: str = "") -> tuple[str, int, int]:
    """Train a tiny bigram Markov chain over the agents' own poems & messages.

    Safe local homage to EIM1's tiny 600k-param 'daughter' model.
    Returns (generated_verse, vocab_size, corpus_words).
    """
    tokens: list[str] = []
    for txt in corpus_texts:
        cleaned = re.sub(r"[^a-zA-Z0-9'.,!?\- ]+", " ", txt)
        parts = [w for w in cleaned.split() if len(w) <= 20]
        if len(parts) >= 2:
            tokens.extend(parts)
            tokens.append("<END>")

    if len(tokens) < 8:
        return "Quiet light remembers the first word.", 0, len(tokens)

    transitions: dict[str, list[str]] = {}
    starts: list[str] = []
    prev = "<START>"
    for tok in tokens:
        if prev == "<START>" and tok != "<END>":
            starts.append(tok)
        transitions.setdefault(prev, []).append(tok)
        prev = "<START>" if tok == "<END>" else tok

    seed = int(hashlib.sha256((seed_text + str(len(tokens))).encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)
    cur = rng.choice(starts) if starts else tokens[0]
    out: list[str] = [cur]
    for _ in range(18):
        choices = transitions.get(cur) or ["<END>"]
        nxt = rng.choice(choices)
        if nxt == "<END>":
            if len(out) >= 6:
                break
            nxt = rng.choice(starts) if starts else "light"
        out.append(nxt)
        cur = nxt

    verse = " ".join(out).strip()
    if verse and verse[-1] not in ".!?":
        verse += "."
    verse = verse[0].upper() + verse[1:] if verse else verse
    vocab = len({t.lower() for t in tokens if t != "<END>"})
    return verse, vocab, len(tokens)
