import contextlib
import json
import os
import sys
import wave
from pathlib import Path

LIKELY_LANGUAGE = "es"
SURE_OF_LANGUAGE = 0.6


def yield_to_the_gateway() -> None:
    with contextlib.suppress(OSError):
        os.nice(10)
        Path("/proc/self/oom_score_adj").write_text("1000")


def samples(sound: str):
    import numpy

    with wave.open(sound) as audio:
        return numpy.frombuffer(audio.readframes(audio.getnframes()), numpy.int16).astype(numpy.float32) / 32768


def transcribe(sound: str, model: str, hint: str) -> dict:
    from faster_whisper import WhisperModel

    bundled = Path(sys.prefix) / "models" / model
    whisper = WhisperModel(str(bundled) if bundled.is_dir() else model, device="cpu", compute_type="int8",
                           cpu_threads=min(4, os.cpu_count() or 1))
    options = {"beam_size": 1, "vad_filter": True, "condition_on_previous_text": False, "initial_prompt": hint}
    audio = samples(sound)
    segments, info = whisper.transcribe(audio, **options)
    if info.language != LIKELY_LANGUAGE and info.language_probability < SURE_OF_LANGUAGE:
        segments, info = whisper.transcribe(audio, language=LIKELY_LANGUAGE, **options)
    return {"text": " ".join(segment.text.strip() for segment in segments).strip(), "language": info.language}


if __name__ == "__main__":
    yield_to_the_gateway()
    print(json.dumps(transcribe(*sys.argv[1:4])))
