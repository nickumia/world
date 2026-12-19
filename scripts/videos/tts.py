#!/usr/bin/env python3
"""Reads lines aloud with Kokoro (hexgrad/Kokoro-82M, Apache 2.0), a free
voice model that runs on an ordinary CPU, for scripts/videos.mjs.

    python3 scripts/videos/tts.py lines.json OUT_DIR [--voice af_heart] [--speed 1]

lines.json is a list of strings; each becomes OUT_DIR/<n>.wav (24 kHz mono),
and OUT_DIR/durations.json lists their lengths in seconds. With
VIDEO_FAKE_VOICE=1 it writes silence of about the right length instead, so
the rest of the video can be tried where the model can't be downloaded.

    python3 scripts/videos/tts.py --samples OUT_DIR "Some text"
writes one short sample per voice in SAMPLE_VOICES, to pick a voice by ear.
Needs: pip install kokoro soundfile, and espeak-ng (apt).
"""
import json
import os
import sys
import wave
from pathlib import Path

RATE = 24000
# Kokoro's English women's voices (its VOICES.md), to find Mia's:
# a = American, b = British. af_heart is the default.
SAMPLE_VOICES = ['af_heart', 'af_bella', 'af_nicole', 'af_sarah', 'af_sky', 'af_aoede', 'af_kore',
                 'af_nova', 'bf_emma', 'bf_isabella', 'bf_lily']


def write_wav(path, samples):
    """samples: floats in -1..1."""
    import array
    pcm = array.array('h', (max(-32768, min(32767, int(x * 32767))) for x in samples))
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def speaker(voice, speed):
    if os.environ.get('VIDEO_FAKE_VOICE') == '1':
        return lambda text: [0.0] * int(RATE * max(1.0, len(text) * 0.065))
    from kokoro import KPipeline
    pipes = {}

    def say(text):
        lang = voice[0]   # 'a' American or 'b' British English
        if lang not in pipes:
            pipes[lang] = KPipeline(lang_code=lang)
        out = []
        for _, _, audio in pipes[lang](text, voice=voice, speed=speed):
            out.extend(audio.tolist())
        return out
    return say


def main(argv):
    if argv[:1] == ['--samples']:
        out, text = Path(argv[1]), argv[2]
        out.mkdir(parents=True, exist_ok=True)
        for v in SAMPLE_VOICES:
            write_wav(out / f'{v}.wav', speaker(v, 1.0)(text))
            print(f'[tts] sample {v}')
        return
    voice, speed = 'af_heart', 1.0
    if '--voice' in argv:
        i = argv.index('--voice'); voice = argv[i + 1]; del argv[i:i + 2]
    if '--speed' in argv:
        i = argv.index('--speed'); speed = float(argv[i + 1]); del argv[i:i + 2]
    lines, out = json.loads(Path(argv[0]).read_text()), Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    say, lengths = speaker(voice, speed), []
    for n, text in enumerate(lines):
        audio = say(text)
        write_wav(out / f'{n}.wav', audio)
        lengths.append(len(audio) / RATE)
        print(f'[tts] {n}: {lengths[-1]:.1f}s  {text[:60]}')
    (out / 'durations.json').write_text(json.dumps(lengths))


if __name__ == '__main__':
    main(sys.argv[1:])
