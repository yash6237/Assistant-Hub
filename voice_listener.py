"""
Always-on microphone listener (Phase 2 foundation).

Listens in short chunks, skips silence, transcribes with Groq Whisper
(free tier), and forwards commands that start with a wake word to Assistant Hub.

Default wake word: "hey buddy"

Usage:
    python voice_listener.py
    python voice_listener.py --wake "computer" --chunk 4
"""

from __future__ import annotations

import argparse
import io
import time
import wave
from pathlib import Path

import numpy as np
import requests
import sounddevice as sd

ENV_PATH = Path(r"C:\Users\Yash\.agent-config\api-keys.env")
HUB_URL = "http://127.0.0.1:8765"
GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
SAMPLE_RATE = 16000


def load_key(name: str) -> str:
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError(f"missing key {name}")


def record_chunk(seconds: float) -> np.ndarray:
    audio = sd.rec(
        int(seconds * SAMPLE_RATE),
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype="int16",
    )
    sd.wait()
    return audio.reshape(-1)


def to_wav(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(audio.tobytes())
    return buf.getvalue()


def transcribe(audio: np.ndarray, api_key: str) -> str:
    try:
        r = requests.post(
            GROQ_STT_URL,
            headers={"Authorization": "Bearer " + api_key},
            files={"file": ("chunk.wav", to_wav(audio), "audio/wav")},
            data={"model": "whisper-large-v3-turbo"},
            timeout=30,
        )
        if r.status_code != 200:
            print(f"[stt error {r.status_code}] {r.text[:200]}")
            return ""
        return (r.json().get("text") or "").strip()
    except Exception as exc:  # noqa: BLE001
        print(f"[stt exception] {exc}")
        return ""


def queue_command(text: str, source: str = "voice") -> int | None:
    try:
        r = requests.post(
            HUB_URL + "/api/command",
            json={"text": text, "source": source},
            timeout=10,
        )
        if r.status_code == 200:
            cmd_id = r.json()["id"]
            print(f"[queued #{cmd_id}] {text}")
            return cmd_id
        print(f"[hub error {r.status_code}] {r.text[:200]}")
    except Exception as exc:  # noqa: BLE001
        print(f"[hub unreachable] {exc}")
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wake", default="hey buddy", help="wake word phrase")
    ap.add_argument("--chunk", type=float, default=5.0, help="seconds per listen chunk")
    ap.add_argument("--silence", type=int, default=250, help="RMS threshold to skip silence")
    args = ap.parse_args()

    key = load_key("GROQ_API_KEY")
    wake = args.wake.lower().strip()
    print(f"Listening... wake word: '{wake}'. Ctrl+C to stop.")

    try:
        while True:
            audio = record_chunk(args.chunk)
            rms = float(np.sqrt(np.mean(audio.astype(np.float32) ** 2)))
            if rms < args.silence:
                continue
            text = transcribe(audio, key)
            if not text:
                continue
            print(f"[heard] {text}")
            low = text.lower().strip()
            if low.startswith(wake):
                command = text.strip()[len(wake):].strip(" ,.!?\n")
                if command:
                    queue_command(command)
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
