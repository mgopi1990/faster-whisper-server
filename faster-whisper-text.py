#!/usr/bin/env python3

import argparse
import math
import os
import re
import select
import sys
import unicodedata
import wave
from datetime import datetime
from pathlib import Path

import requests
import sounddevice as sd


# Start the server with:
#   cd /home/gopi/gopi/faster-whisper-text
#   . .venv/bin/activate
#   faster-whisper-server --config config.yaml --host 127.0.0.1 --port 8000
#

DEFAULT_URL = "http://127.0.0.1:8000/v1/audio/transcriptions"
SERVER_START_COMMAND = "faster-whisper-server --config config.yaml --host 127.0.0.1 --port 8000"
DEFAULT_FILE_FORMAT = "%Y%m%d-%H%M%S"
MAX_RECORDING_TIME_SECONDS = 5 * 60
RECORDING_PROGRESS_INTERVAL_SECONDS = 5
TRANSCRIPT_FILENAME_ADDITIONAL_LENGTH = 32
AUDIO_CONTENT_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg"}

OUTPUT_DIR = Path("output")

OUTPUT_DIR.mkdir(exist_ok=True)


class ArgumentDefaultsRawDescriptionHelpFormatter(
    argparse.ArgumentDefaultsHelpFormatter,
    argparse.RawDescriptionHelpFormatter,
):
    pass


def _ctrl_d_pressed(fd: int) -> bool:
    readable, _, _ = select.select([fd], [], [], 0)
    return bool(readable and not os.read(fd, 1))


def _print_recording_progress(elapsed: float, last_tick: int):
    current_tick = int(elapsed // RECORDING_PROGRESS_INTERVAL_SECONDS)
    ticks_per_minute = 60 // RECORDING_PROGRESS_INTERVAL_SECONDS
    while last_tick < current_tick:
        last_tick += 1
        print("#", end="", flush=True)
        if last_tick % ticks_per_minute == 0:
            print()
            if last_tick * RECORDING_PROGRESS_INTERVAL_SECONDS < MAX_RECORDING_TIME_SECONDS:
                print(f"{last_tick // ticks_per_minute + 1:02d} ", end="", flush=True)
    return last_tick


def _server_is_running(url: str) -> bool:
    try:
        with requests.get(url, timeout=(2, 2), stream=True):
            return True
    except (requests.ConnectionError, requests.Timeout):
        return False


def _record_wav(output_path: Path, samplerate: int = 16000, channels: int = 1, duration: float | None = None):
    frames = []
    stream = sd.InputStream(samplerate=samplerate, channels=channels, dtype="int16")
    stream.start()
    started = datetime.now()
    last_tick = 0
    total_seconds = 0.0
    keyboard_fd = sys.stdin.fileno() if duration is None and sys.stdin.isatty() else None
    print(f"input file: {output_path}")
    try:
        if duration is not None:
            total = 0.0
            print("01 ", end="", flush=True)
            while total < duration:
                block, overflow = stream.read(4096)
                frames.append(block.copy())
                total += len(block) / samplerate / channels
                total_seconds = total
                elapsed = (datetime.now() - started).total_seconds()
                last_tick = _print_recording_progress(elapsed, last_tick)
                if elapsed >= MAX_RECORDING_TIME_SECONDS:
                    print(f"\nMaximum recording time reached ({MAX_RECORDING_TIME_SECONDS // 60} minutes). Stopping automatically.")
                    break
        else:
            if keyboard_fd is not None:
                print(f"recording continuously: {output_path}. Press Ctrl+D to stop, or it will stop after {MAX_RECORDING_TIME_SECONDS // 60} minutes.")
            else:
                print(f"recording continuously: {output_path}. It will stop after {MAX_RECORDING_TIME_SECONDS // 60} minutes.")
            print("01 ", end="", flush=True)
            while True:
                block, overflow = stream.read(4096)
                frames.append(block.copy())
                total_seconds += len(block) / samplerate / channels
                elapsed = (datetime.now() - started).total_seconds()
                last_tick = _print_recording_progress(elapsed, last_tick)
                if elapsed >= MAX_RECORDING_TIME_SECONDS:
                    print(f"\nMaximum recording time reached ({MAX_RECORDING_TIME_SECONDS // 60} minutes). Stopping automatically.")
                    break
                if keyboard_fd is not None and _ctrl_d_pressed(keyboard_fd):
                    print("\nStopping recording.")
                    break
    finally:
        stream.stop()
        stream.close()
        print()

    if not frames:
        raise RuntimeError("No audio captured before stopping.")

    audio = b"".join(frame.tobytes() for frame in frames)
    with wave.open(str(output_path), "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(samplerate)
        wav_file.writeframes(audio)

    return total_seconds


def _audio_file_stats(path: Path):
    with wave.open(str(path), "rb") as wav:
        frames = wav.getnframes()
        rate = wav.getframerate()
        duration = frames / float(rate)
    size = path.stat().st_size
    return size, duration


def _format_file_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        unit = "byte" if size_bytes == 1 else "bytes"
        return f"{size_bytes} {unit}"

    size = float(size_bytes)
    for unit in ("K", "M"):
        size /= 1024
        if size < 1024:
            formatted_size = f"{size:.1f}".rstrip("0").rstrip(".") if size < 10 else str(math.ceil(size))
            return f"{formatted_size}{unit}"
    size /= 1024
    formatted_size = f"{size:.1f}".rstrip("0").rstrip(".") if size < 10 else str(math.ceil(size))
    return f"{formatted_size}G"


def _transcription_suffix(text: str):
    snippet = text[:TRANSCRIPT_FILENAME_ADDITIONAL_LENGTH]
    suffix = "".join(
        char
        if char.isalnum() or unicodedata.category(char).startswith("M") or char in "_-"
        else "_"
        for char in snippet
    )
    return re.sub(r"_+", "_", suffix).strip("_-")


def record_push_to_talk(output_path: Path, samplerate: int = 16000, channels: int = 1, duration: float | None = None):
    if output_path.suffix.lower() != ".wav":
        raise ValueError("Recording output must use the .wav extension.")

    recorded_seconds = _record_wav(output_path, samplerate=samplerate, channels=channels, duration=duration)
    size_bytes, audio_seconds = _audio_file_stats(output_path)
    print(f"stopped after: {recorded_seconds:.2f}s | saved audio: {output_path.name} | size: {_format_file_size(size_bytes)} | duration: {audio_seconds:.2f}s")
    return output_path


def transcribe_audio(
    file_path: Path,
    url: str = DEFAULT_URL,
    model_name: str = "base",
    language: str | None = None,
):
    if not file_path.exists():
        raise FileNotFoundError(f"Audio file not found: {file_path}")
    try:
        content_type = AUDIO_CONTENT_TYPES[file_path.suffix.lower()]
    except KeyError:
        supported_types = ", ".join(sorted(AUDIO_CONTENT_TYPES))
        raise ValueError(f"Unsupported audio file extension {file_path.suffix!r}; expected one of: {supported_types}") from None

    print("sending to server...")
    with open(file_path, "rb") as f:
        files = {"file": (file_path.name, f, content_type)}
        data = {"model_name": model_name, "response_format": "json"}
        if language is not None:
            data["language"] = language
        response = requests.post(url, files=files, data=data, timeout=300)

    payload = response.json() if response.headers.get("Content-Type", "").startswith("application/json") else {"text": response.text}
    text = payload.get("text", "")
    suffix = _transcription_suffix(text)
    text_stem = f"{file_path.stem}-{suffix}" if suffix else file_path.stem
    text_out = file_path.with_name(f"{text_stem}.txt")
    text_out.write_text(text, encoding="utf-8")
    print(f"saved transcript: {text_out}")
    print("Transcript:")
    print(text if text else "[no speech detected]")
    return text


def main():
    parser = argparse.ArgumentParser(
        description="Record microphone input or transcribe an audio file with Faster Whisper.",
        formatter_class=ArgumentDefaultsRawDescriptionHelpFormatter,
        epilog=(
            "Prerequisite:\n"
            "Start the server before recording,\n"
            f"  {SERVER_START_COMMAND}"
        ),
    )
    parser.add_argument("--input", default=None, help="Existing .wav or .mp3 file to transcribe instead of recording")
    parser.add_argument("--output", default=None, help="WAV recording path (recording mode only)")
    parser.add_argument("--url", default=DEFAULT_URL, help="Transcription API URL")
    parser.add_argument("--model", default="base", help="Model name as configured on the server")
    parser.add_argument("--language", default=None, help="Language code (for example, ta for Tamil); auto-detect if omitted")
    parser.add_argument("--samplerate", type=int, default=16000, help="Recording sample rate")
    parser.add_argument("--duration", type=float, default=None, help="Optional recording duration in seconds; otherwise record until stopped")
    args = parser.parse_args()

    try:
        if args.input is not None:
            if args.output is not None or args.duration is not None:
                parser.error("--output and --duration can only be used when recording")
        if not _server_is_running(args.url):
            parser.error(
                f"Faster Whisper server is not running at {args.url}.\n"
                f"Start it in another terminal with:\n  {SERVER_START_COMMAND}"
            )
        if args.input is not None:
            transcribe_audio(Path(args.input), url=args.url, model_name=args.model, language=args.language)
            return

        timestamp = datetime.now().strftime(DEFAULT_FILE_FORMAT)
        if args.output is None:
            audio_file = OUTPUT_DIR / f"{timestamp}.wav"
        else:
            audio_file = Path(args.output)
            audio_file.parent.mkdir(parents=True, exist_ok=True)

        print(f"Recording until stopped. Output: {audio_file}")
        record_push_to_talk(audio_file, samplerate=args.samplerate, duration=args.duration)
        transcribe_audio(audio_file, url=args.url, model_name=args.model, language=args.language)
    except KeyboardInterrupt:
        return
    except Exception as exc:
        print(f"Error: {exc}")
        raise


if __name__ == "__main__":
    main()
