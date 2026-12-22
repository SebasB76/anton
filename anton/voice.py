from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path

from . import settings

log = logging.getLogger("anton")

MAX_SECONDS = 300
CONVERT_TIMEOUT = 60
GROQ_TIMEOUT = 45
GROQ_API = "https://api.groq.com/openai/v1"
GROQ_MODEL = "whisper-large-v3-turbo"
SPELLING_HINT = "Anton:"
PROVIDERS = {"auto": ("groq", "local"), "groq": ("groq",), "local": ("local",)}
LANGUAGES = {"en": "en inglés", "english": "en inglés", "pt": "en portugués", "portuguese": "en portugués",
             "fr": "en francés", "french": "en francés", "it": "en italiano", "italian": "en italiano",
             "de": "en alemán", "german": "en alemán"}
_LOCAL_WHISPER = threading.Lock()
_last: dict = {}


class VoiceError(Exception):
    pass


@dataclass(frozen=True)
class Heard:
    text: str = ""
    seconds: float = 0
    language: str = ""
    problem: str = ""

    def written(self, label: str = "audio") -> str:
        if self.problem:
            return f"[{label} sin transcribir: {self.problem}]"
        length = max(1, round(self.seconds))
        details = [f"{length // 60}:{length % 60:02d}", LANGUAGES.get(self.language.lower(), "")]
        return f"[{label} transcrito, {', '.join(filter(None, details))}] {self.text}"


def providers() -> tuple[str, ...]:
    chosen = PROVIDERS.get(settings.whisper_provider(), PROVIDERS["auto"])
    return tuple(name for name in chosen if name != "groq" or settings.groq_key())


def status() -> dict:
    return {"providers": providers(), "groq_key": bool(settings.groq_key()), "local_model": settings.whisper_model(),
            "last": dict(_last)}


def hear(path: str) -> Heard:
    started, used, seconds = time.monotonic(), "", 0.0
    try:
        with tempfile.TemporaryDirectory(prefix="anton-voice-") as folder:
            sound = Path(folder) / "voice.wav"
            seconds = _convert(path, sound)
            text, language, used = _transcribe(sound)
        heard = Heard(text, seconds, language) if text else Heard(seconds=seconds, problem="no se entiende ninguna voz")
    except VoiceError as exc:
        heard = Heard(seconds=seconds, problem=str(exc))
    except Exception:
        log.exception("no pude transcribir un audio")
        heard = Heard(seconds=seconds, problem="falló la transcripción")
    took = round(time.monotonic() - started, 1)
    _last.update(provider=used, audio_seconds=round(seconds, 1), took_seconds=took, problem=heard.problem,
                 at=settings.now().isoformat(timespec="seconds"))
    log.info("audio de %.0f s con %s en %.1f s%s", seconds, used or "nadie", took,
             f": {heard.problem}" if heard.problem else "")
    return heard


def _convert(path: str, sound: Path) -> float:
    if not path or not Path(path).is_file():
        raise VoiceError("no se pudo descargar")
    try:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path, "-t", str(MAX_SECONDS + 1), "-vn",
                        "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(sound)],
                       check=True, capture_output=True, timeout=CONVERT_TIMEOUT)
        with wave.open(str(sound)) as audio:
            seconds = audio.getnframes() / audio.getframerate()
    except (OSError, subprocess.SubprocessError, wave.Error, EOFError) as exc:
        log.warning("audio ilegible: %s %s", exc, (getattr(exc, "stderr", None) or b"")[-300:])
        raise VoiceError("no se pudo leer el archivo") from exc
    if seconds > MAX_SECONDS:
        raise VoiceError(f"dura más de {MAX_SECONDS // 60} minutos")
    return seconds


def _transcribe(sound: Path) -> tuple[str, str, str]:
    for name in providers():
        try:
            text, language = {"groq": _groq, "local": _local}[name](sound)
            return text, language, name
        except (OSError, ValueError, LookupError, subprocess.SubprocessError) as exc:
            log.warning("la transcripción con %s falló: %s %s", name, exc, _detail(exc))
    raise VoiceError("la transcripción no está disponible ahora")


def _detail(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.read(300).decode(errors="replace")
    return str(getattr(exc, "stderr", None) or "")[-300:]


def _groq(sound: Path) -> tuple[str, str]:
    boundary = uuid.uuid4().hex
    fields = {"model": GROQ_MODEL, "response_format": "verbose_json", "temperature": "0", "prompt": SPELLING_HINT}
    body = b"".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
                    for name, value in fields.items())
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="voice.wav"\r\n'
             "Content-Type: audio/wav\r\n\r\n").encode() + sound.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(f"{settings.groq_api(GROQ_API)}/audio/transcriptions", data=body, headers={
        "Authorization": f"Bearer {settings.groq_key()}", "User-Agent": "anton",
        "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=GROQ_TIMEOUT) as response:
        answer = json.load(response)
    segments = answer.get("segments")
    spoken = " ".join(s["text"].strip() for s in segments if not _is_silence(s)) if segments else answer["text"]
    return spoken.strip(), str(answer.get("language") or "")


def _is_silence(segment: dict) -> bool:
    return segment.get("no_speech_prob", 0) > 0.6 and segment.get("avg_logprob", 0) < -1


def _local(sound: Path) -> tuple[str, str]:
    env = {name: os.environ[name] for name in ("PATH", "HOME", "HF_HOME", "LANG") if name in os.environ}
    with _LOCAL_WHISPER:
        done = subprocess.run([settings.whisper_python(), str(settings.PACKAGE / "local_whisper.py"), str(sound),
                               settings.whisper_model(), SPELLING_HINT], check=True, capture_output=True, text=True,
                              timeout=settings.seconds("ANTON_WHISPER_TIMEOUT", 240).total_seconds(), env=env)
    answer = json.loads(done.stdout.splitlines()[-1])
    return answer["text"], answer["language"]
