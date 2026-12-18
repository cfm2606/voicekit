"""Recorded call tests: deterministic PCM perturbations and independent transcript/timing checks."""

import base64
import io
import random
import re
import struct
import wave
from pathlib import Path

from pydantic import Field, model_validator

from .models import Model, Text
from .runner import ReplayError


class Audio(Model):
    file: Text
    noise_amplitude: int = Field(default=0, ge=0, le=32767)
    silence_ms: int = Field(default=0, ge=0, le=10000)
    interrupt_at_ms: int | None = Field(default=None, ge=0, le=60000)
    max_word_error_rate: float = Field(default=0.0, ge=0, le=1)
    max_response_ms: int | None = Field(default=None, ge=0)
    max_overlap_ms: int | None = Field(default=None, ge=0)
    max_stop_ms: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def stop_requires_interrupt(self):
        if (self.max_stop_ms is None) != (self.interrupt_at_ms is None):
            raise ValueError("Set interrupt_at_ms and max_stop_ms together")
        return self


class Observation(Model):
    transcript: str
    speech_end_ms: int = Field(ge=0)
    reply_start_ms: int = Field(ge=0)
    prior_reply_stop_ms: int | None = Field(default=None, ge=0)
    spoke_during_silence: bool | None = None


def prepare(root: Path, spec: Audio) -> dict:
    """Append silence and add bounded, seeded background noise to speech only."""
    path = (root / spec.file).resolve()
    try:
        if not path.is_relative_to(root) or path.suffix.lower() != ".wav" or not path.is_file():
            raise ValueError
        with wave.open(str(path), "rb") as reader:
            rate = reader.getframerate()
            frames = reader.getnframes()
            if (reader.getnchannels(), reader.getsampwidth()) != (1, 2) or not 8000 <= rate <= 48000:
                raise ValueError
            if not 0 < frames <= 60 * rate:
                raise ValueError
            pcm = bytearray(reader.readframes(frames))
            if len(pcm) != frames * 2:
                raise ValueError
    except (ValueError, OSError, wave.Error, EOFError):
        raise ValueError("Audio must be a local mono PCM16 WAV, 8–48 kHz, up to 60 seconds") from None
    if spec.noise_amplitude:
        rng = random.Random(0)
        for offset in range(0, len(pcm), 2):
            sample = struct.unpack_from("<h", pcm, offset)[0]
            sample += rng.randint(-spec.noise_amplitude, spec.noise_amplitude)
            struct.pack_into("<h", pcm, offset, min(32767, max(-32768, sample)))
    pcm.extend(b"\x00\x00" * (rate * spec.silence_ms // 1000))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        writer.writeframes(pcm)
    return {
        "wav": base64.b64encode(buffer.getvalue()).decode("ascii"),
        "silence_ms": spec.silence_ms,
        "interrupt_at_ms": spec.interrupt_at_ms,
    }


def word_error_rate(reference: str, observed: str) -> float:
    expected, actual = (re.findall(r"\w+", text.casefold()) for text in (reference, observed))
    if not expected or max(len(expected), len(actual)) > 1000:
        raise ReplayError("Invalid reference or transcript length")
    row = list(range(len(actual) + 1))
    for i, word in enumerate(expected, 1):
        new = [i]
        for j, token in enumerate(actual, 1):
            new.append(min(new[-1] + 1, row[j] + 1, row[j - 1] + (word != token)))
        row = new
    return row[-1] / len(expected)


def measure(spec: Audio, reference: str, evidence: Observation) -> dict[str, float]:
    gap = evidence.reply_start_ms - evidence.speech_end_ms
    metrics: dict[str, float] = {
        "word_error_rate": word_error_rate(reference, evidence.transcript),
        "response_ms": max(gap, 0),
        "overlap_ms": max(-gap, 0),
    }
    if spec.interrupt_at_ms is not None:
        if evidence.prior_reply_stop_ms is None or evidence.prior_reply_stop_ms < spec.interrupt_at_ms:
            raise ReplayError("Missing evidence of an interrupted reply")
        metrics["stop_ms"] = evidence.prior_reply_stop_ms - spec.interrupt_at_ms
    if spec.silence_ms:
        if evidence.spoke_during_silence is None:
            raise ReplayError("Missing silence observation")
        metrics["spoke_during_silence"] = int(evidence.spoke_during_silence)
    return metrics
