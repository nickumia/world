#!/usr/bin/env python3
"""Original retro game-style background music for the guide videos.

Every note is made here, in code: square and pulse waves, a triangle bass,
noise drums and a little echo, like a game console's sound chip. Nothing is
sampled, and no tune is borrowed; each theme's melody comes from its own
chords, rhythm and seed below.

    python3 scripts/videos/music.py <theme> <seconds> <out.wav>
    python3 scripts/videos/music.py --list

scripts/videos.mjs calls it for a tool whose JSON names a theme in "music",
then mixes it quietly under the voice. The file comes out at a set level;
videos.mjs sets how far below the voice it sits.

Themes, one per tool, matched to its story:
  tidy   Checklist: bright and steady, peace of mind, a small "I did this thing"
  share  Handout: warm and easygoing, friendly with strangers
  tide   Energy: slow and rising and falling, like the cycles on its graph
"""
import sys
import wave
from pathlib import Path

import numpy as np

RATE = 48000

# Scales as semitones above the key note.
MAJOR = [0, 2, 4, 5, 7, 9, 11]
DORIAN = [0, 2, 3, 5, 7, 9, 10]

THEMES = {
    'tidy': {
        'bpm': 104, 'key': 60, 'scale': MAJOR,
        # Chords as scale degrees (0 = I): I, V, vi, IV, then I, iii, IV, V.
        'chords': [0, 4, 5, 3, 0, 2, 3, 4],
        'lead': 0.25, 'arp': 0.125, 'arp_shape': 'up', 'swing': 0.0,
        # Melody rhythm per bar, in eighth notes (each bar adds up to 8).
        'rhythm': [[2, 1, 1, 2, 2], [1, 1, 2, 3, 1], [2, 2, 1, 1, 2], [3, 1, 4]],
        'drums': 'steady', 'bass': 'root-fifth', 'seed': 11, 'echo': 0.25,
    },
    'share': {
        'bpm': 94, 'key': 65, 'scale': MAJOR,
        # I, vi, IV, V, then I, ii, IV, V.
        'chords': [0, 5, 3, 4, 0, 1, 3, 4],
        'lead': 0.5, 'arp': 0.25, 'arp_shape': 'updown', 'swing': 0.16,
        'rhythm': [[3, 1, 2, 2], [1, 1, 1, 1, 4], [2, 1, 1, 3, 1], [2, 2, 4]],
        'drums': 'bounce', 'bass': 'walk', 'seed': 23, 'echo': 0.3,
    },
    'tide': {
        'bpm': 76, 'key': 62, 'scale': DORIAN,
        # i, VII, VI, VII, then i, IV, VI, VII: a slow rise and fall.
        'chords': [0, 6, 5, 6, 0, 3, 5, 6],
        'lead': 0.5, 'arp': 0.25, 'arp_shape': 'wave', 'swing': 0.0,
        'rhythm': [[4, 4], [3, 1, 4], [2, 2, 4], [8]],
        'drums': 'breath', 'bass': 'long', 'seed': 37, 'echo': 0.4,
    },
}


def midi_hz(n):
    return 440.0 * 2 ** ((n - 69) / 12)


def pulse(f, t, duty):
    return np.where((f * t) % 1.0 < duty, 1.0, -1.0)


def triangle(f, t):
    return 2 * np.abs(2 * ((f * t) % 1.0) - 1) - 1


def env(n, attack=0.004, decay=0.12, sustain=0.6, release=0.05):
    """A simple ADSR over n samples."""
    t = np.arange(n) / RATE
    dur = n / RATE
    e = np.minimum(1.0, t / max(attack, 1e-4))
    e = np.where(t > attack, sustain + (1 - sustain) * np.exp(-(t - attack) / decay), e)
    rel = np.clip((dur - t) / release, 0, 1)
    return e * rel


def lowpass(x, cutoff):
    """One-pole low-pass, to take the edge off the square waves."""
    a = np.exp(-2 * np.pi * cutoff / RATE)
    b = 1 - a
    out, acc = [], 0.0
    for v in x.tolist():
        acc = b * v + a * acc
        out.append(acc)
    return np.array(out)


def echo(x, delay_s, feedback, mix):
    d = int(delay_s * RATE)
    y = x.copy()
    for k in range(1, 5):
        shift = d * k
        if shift >= len(x):
            break
        y[shift:] += x[:-shift] * (feedback ** k) * mix
    return y


def chord_notes(theme, degree):
    s, key = theme['scale'], theme['key']
    idx = [degree, degree + 2, degree + 4]
    return [key + s[i % 7] + 12 * (i // 7) for i in idx]


def scale_note(theme, step):
    s, key = theme['scale'], theme['key']
    return key + s[step % 7] + 12 * (step // 7)


def melody(theme, rng):
    """Notes for the 8 chords: (bar, start in eighths, length in eighths, midi)."""
    out = []
    step = 7 + theme['chords'][0]   # start an octave above the key, on the chord
    for bar, deg in enumerate(theme['chords']):
        rhythm = theme['rhythm'][bar % len(theme['rhythm'])]
        tones = [deg % 7, (deg + 2) % 7, (deg + 4) % 7]
        pos = 0
        for j, length in enumerate(rhythm):
            last_of_phrase = bar % 4 == 3 and j == len(rhythm) - 1
            if last_of_phrase:
                # Phrases end at home: on the chord's root, near where we are.
                target = deg
                step = min((target + 7 * o for o in range(0, 3)), key=lambda s2: abs(s2 - step))
            else:
                move = rng.choice([-2, -1, -1, 1, 1, 2, 0, 3, -3])
                cand = step + move
                # Lean on chord tones on strong beats.
                if pos % 4 == 0 and cand % 7 not in tones:
                    cand += 1 if (cand + 1) % 7 in tones else -1
                step = int(np.clip(cand, 5, 15))
            out.append((bar, pos, length, scale_note(theme, step)))
            pos += length
    return out


def render(name, seconds):
    theme = THEMES[name]
    rng = np.random.default_rng(theme['seed'])
    eighth = 60 / theme['bpm'] / 2
    bar_len = eighth * 8
    loop_bars = len(theme['chords'])
    loop_n = int(round(bar_len * loop_bars * RATE))
    lead = np.zeros(loop_n)
    arp = np.zeros(loop_n)
    bass = np.zeros(loop_n)
    drums = np.zeros(loop_n)

    def at(bar, eighths):
        # Swing pushes each off-beat eighth a little late.
        off = abs(eighths % 2 - 1) < 1e-9
        shift = theme['swing'] * eighth if off else 0
        return int(round((bar * bar_len + eighths * eighth + shift) * RATE))

    def add(buf, start, sig):
        end = min(loop_n, start + len(sig))
        if start < loop_n:
            buf[start:end] += sig[:end - start]

    # Lead melody: a pulse wave with a little vibrato.
    for bar, pos, length, note in melody(theme, rng):
        n = int(length * eighth * RATE * 0.92)
        t = np.arange(n) / RATE
        vib = 1 + 0.004 * np.sin(2 * np.pi * 5.5 * t) * np.clip(t / 0.25, 0, 1)
        sig = pulse(midi_hz(note) * vib, t, theme['lead']) * env(n, decay=0.25, sustain=0.55, release=0.06)
        add(lead, at(bar, pos), sig)

    # Arpeggio: sixteenth notes over the chord, quiet and short.
    for bar, deg in enumerate(theme['chords']):
        tones = chord_notes(theme, deg)
        tones = tones + [tones[0] + 12]
        shape = theme['arp_shape']
        if shape == 'up':
            seq = tones
        elif shape == 'updown':
            seq = tones + tones[-2:0:-1]
        else:   # 'wave': up for a bar, down the next, like a tide
            seq = tones if bar % 2 == 0 else tones[::-1]
        for k in range(16):
            note = seq[k % len(seq)]
            n = int(eighth / 2 * RATE)
            t = np.arange(n) / RATE
            sig = pulse(midi_hz(note), t, theme['arp']) * env(n, decay=0.05, sustain=0.2, release=0.02)
            add(arp, at(bar, k / 2), sig)

    # Bass: a triangle wave, two octaves down.
    for bar, deg in enumerate(theme['chords']):
        root = chord_notes(theme, deg)[0] - 24
        fifth = root + 7
        style = theme['bass']
        if style == 'root-fifth':
            hits = [(0, 2, root), (2, 2, fifth), (4, 2, root), (6, 2, fifth)]
        elif style == 'walk':
            nxt = chord_notes(theme, theme['chords'][(bar + 1) % loop_bars])[0] - 24
            approach = nxt - 1 if nxt > root else nxt + 1
            hits = [(0, 3, root), (3, 1, root), (4, 2, fifth), (6, 2, approach)]
        else:   # 'long'
            hits = [(0, 6, root), (6, 2, fifth)]
        for pos, length, note in hits:
            n = int(length * eighth * RATE * 0.95)
            t = np.arange(n) / RATE
            add(bass, at(bar, pos), triangle(midi_hz(note), t) * env(n, decay=0.3, sustain=0.7, release=0.05))

    # Drums: a sine kick, a noise snare and noise hats, all soft.
    def kick():
        n = int(0.18 * RATE)
        t = np.arange(n) / RATE
        f = 110 * np.exp(-t * 22) + 42
        return np.sin(2 * np.pi * np.cumsum(f) / RATE) * np.exp(-t * 18)

    def noise(length, decay, color):
        n = int(length * RATE)
        t = np.arange(n) / RATE
        x = rng.uniform(-1, 1, n)
        if color == 'hat':
            x = x - np.concatenate(([0], x[:-1]))   # brighter
        return x * np.exp(-t * decay)

    style = theme['drums']
    for bar in range(loop_bars):
        if style == 'steady':
            for b in (0, 4):
                add(drums, at(bar, b), kick() * 0.9)
            for b in (2, 6):
                add(drums, at(bar, b), noise(0.14, 30, 'snare') * 0.35)
            for b in range(8):
                add(drums, at(bar, b), noise(0.04, 120, 'hat') * (0.22 if b % 2 else 0.12))
        elif style == 'bounce':
            for b in (0, 3, 4):
                add(drums, at(bar, b), kick() * 0.8)
            for b in (2, 6):
                add(drums, at(bar, b), noise(0.12, 32, 'snare') * 0.28)
            for b in range(8):
                add(drums, at(bar, b), noise(0.035, 130, 'hat') * 0.14)
        else:   # 'breath': only a soft shaker, every beat, swelling with the bar
            for b in range(0, 8, 2):
                add(drums, at(bar, b), noise(0.09, 40, 'hat') * (0.06 + 0.03 * (b // 2)))

    lead = echo(lowpass(lead, 3200), eighth * 1.5, 0.45, theme['echo'])
    arp = echo(lowpass(arp, 2600), eighth * 3, 0.35, theme['echo'])
    bass = lowpass(bass, 900)
    mix = 0.32 * lead + 0.16 * arp + 0.30 * bass + 0.24 * drums
    if name == 'tide':
        # A soft triangle pad under it all, holding each chord.
        pad = np.zeros(loop_n)
        for bar, deg in enumerate(theme['chords']):
            n = int(bar_len * RATE)
            t = np.arange(n) / RATE
            sig = sum(triangle(midi_hz(x - 12), t) for x in chord_notes(theme, deg)) / 3
            add(pad, at(bar, 0), sig * env(n, attack=0.6, decay=1.0, sustain=0.8, release=0.5))
        mix += 0.22 * lowpass(pad, 1200)

    # Loop to the length asked, fade in and out.
    total = int(seconds * RATE)
    reps = int(np.ceil(total / loop_n)) + 1
    out = np.tile(mix, reps)[:total]
    fade_in, fade_out = int(1.0 * RATE), int(min(2.5, seconds / 4) * RATE)
    out[:fade_in] *= np.linspace(0, 1, fade_in)
    out[-fade_out:] *= np.linspace(1, 0, fade_out)

    # A set level: about -20 dBFS RMS, peaks kept under -3 dBFS.
    rms = np.sqrt(np.mean(out ** 2)) or 1.0
    out *= 10 ** (-20 / 20) / rms
    peak = np.max(np.abs(out)) or 1.0
    if peak > 0.7:
        out = np.tanh(out / 0.7) * 0.7
    return out


def write_wav(path, samples):
    pcm = (np.clip(samples, -1, 1) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def main(argv):
    if argv[:1] == ['--list']:
        print('\n'.join(THEMES))
        return 0
    if len(argv) != 3 or argv[0] not in THEMES:
        print(__doc__.strip().split('\n\n')[1], file=sys.stderr)
        return 1
    name, seconds, out = argv[0], float(argv[1]), Path(argv[2])
    out.parent.mkdir(parents=True, exist_ok=True)
    write_wav(out, render(name, seconds))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
