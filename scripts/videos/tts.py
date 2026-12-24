#!/usr/bin/env python3
"""Reads lines aloud with Kokoro (hexgrad/Kokoro-82M, Apache 2.0), a free
voice model that runs on an ordinary CPU, for scripts/videos.mjs.

    python3 scripts/videos/tts.py lines.json OUT_DIR [--voice af_heart] [--speed 1] [--opening 0.8]

lines.json is a list of strings; each becomes OUT_DIR/<n>.wav (24 kHz mono),
and OUT_DIR/durations.json lists their lengths in seconds. With
VIDEO_FAKE_VOICE=1 it writes silence of about the right length instead, so
the rest of the video can be tried where the model can't be downloaded.

Kokoro rushes some lines, so a video can start fast and then settle. The
opening line is always read more slowly (OPENING), and any other line clearly
faster than the rest is read again until it fits in (even_pace).

    python3 scripts/videos/tts.py --samples OUT_DIR "Some text"
writes one short sample per voice in SAMPLE_VOICES, to pick a voice by ear.
Needs: pip install kokoro soundfile, and espeak-ng (apt).
"""
import json
import os
import statistics
import sys
import wave
from pathlib import Path

RATE = 24000
# Kokoro's English women's voices (its VOICES.md), to find Mia's:
# a = American, b = British. af_heart is the default.
SAMPLE_VOICES = ['af_heart', 'af_bella', 'af_nicole', 'af_sarah', 'af_sky', 'af_aoede', 'af_kore',
                 'af_nova', 'bf_emma', 'bf_isabella', 'bf_lily']


# The opening line's speed. Its pace measures normal, but it comes out 15 to 20%
# more syllables a second than the rest, and sounds it. The voice follows only
# about two thirds of a change, so 0.8 is roughly 14% slower. A video whose
# first line then drags sets its own (`opening` in its JSON).
OPENING = 0.8
TOO_FAST = 1.06    # over this times the video's usual pace, a line is read again
SLOWEST = 0.7      # never ask for less than this speed: it starts to drag
PACE_TRIES = 4


def write_wav(path, samples):
    """samples: floats in -1..1."""
    import array
    pcm = array.array('h', (max(-32768, min(32767, int(x * 32767))) for x in samples))
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def pace(audio, phonemes):
    """Speech sounds per second, leaving out pauses (0.12 s or more of quiet),
    so a line with many commas doesn't count as slow. 0 if there's no speech."""
    step = RATE // 100
    peaks = [max(abs(x) for x in audio[i:i + step]) for i in range(0, len(audio), step)]
    quiet = 0.04 * max(peaks, default=0)
    talking, gap = 0, 0
    for p in peaks:
        if p > quiet:
            talking += 1 + (gap if gap < 12 else 0)
            gap = 0
        else:
            gap += 1
    return sum(c.isalpha() and c != 'ː' for c in phonemes) / (talking / 100) if talking else 0


def even_pace(say, lines, speed, opening=OPENING):
    """Read every line, the opening one slower, then any that rushed again. The voice only
    partly follows the speed it's given, so measure and adjust each time."""
    speeds = [speed * opening if n == 0 and len(lines) > 1 else speed for n in range(len(lines))]
    takes = [say(text, s) for text, s in zip(lines, speeds, strict=True)]
    paces = [pace(*take) for take in takes]
    usual = statistics.median(paces[1:] or paces or [0])
    for n, text in enumerate(lines):
        first, asked = paces[n], speeds[n]
        for _ in range(PACE_TRIES):
            if paces[n] <= usual * TOO_FAST or asked <= SLOWEST * speed:
                break
            asked = max(SLOWEST * speed, asked * usual / paces[n])
            takes[n] = say(text, asked)
            paces[n] = pace(*takes[n])
        note = f', slowed from {first:.1f}' if asked != speeds[n] else ''
        print(f'[tts] {n}: {len(takes[n][0]) / RATE:.1f}s, pace {paces[n]:.1f} (usual {usual:.1f}), speed {asked:.2f}{note}  {text[:60]}')
    return [audio for audio, _ in takes]


def speaker(voice):
    """say(text, speed) -> (samples, the phonemes it read)."""
    if os.environ.get('VIDEO_FAKE_VOICE') == '1':
        return lambda text, speed: ([0.0] * int(RATE * max(1.0, len(text) * 0.065)), '')
    from kokoro import KPipeline
    pipes = {}

    def say(text, speed):
        lang = voice[0]   # 'a' American or 'b' British English
        if lang not in pipes:
            pipes[lang] = KPipeline(lang_code=lang)
        out, said = [], ''
        for _, phonemes, audio in pipes[lang](text, voice=voice, speed=speed):
            out.extend(audio.tolist())
            said += phonemes
        return out, said
    return say


def main(argv):
    if argv[:1] == ['--samples']:
        out, text = Path(argv[1]), argv[2]
        out.mkdir(parents=True, exist_ok=True)
        for v in SAMPLE_VOICES:
            write_wav(out / f'{v}.wav', speaker(v)(text, 1.0)[0])
            print(f'[tts] sample {v}')
        return
    voice, speed, opening = 'af_heart', 1.0, OPENING
    if '--voice' in argv:
        i = argv.index('--voice'); voice = argv[i + 1]; del argv[i:i + 2]
    if '--speed' in argv:
        i = argv.index('--speed'); speed = float(argv[i + 1]); del argv[i:i + 2]
    if '--opening' in argv:
        i = argv.index('--opening'); opening = float(argv[i + 1]); del argv[i:i + 2]
    lines, out = json.loads(Path(argv[0]).read_text()), Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    lengths = []
    for n, audio in enumerate(even_pace(speaker(voice), lines, speed, opening)):
        write_wav(out / f'{n}.wav', audio)
        lengths.append(len(audio) / RATE)
    (out / 'durations.json').write_text(json.dumps(lengths))


if __name__ == '__main__':
    main(sys.argv[1:])
