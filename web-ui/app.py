#!/usr/bin/env python3

import os
import re
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

import requests
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse


PROJECT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", PROJECT_DIR / "output")).resolve()
TRANSCRIPTION_URL = os.environ.get(
    "TRANSCRIPTION_URL",
    "http://127.0.0.1:8000/v1/audio/transcriptions",
)
DEFAULT_MODEL = os.environ.get("WHISPER_MODEL", "base")
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
TRANSCRIPT_FILENAME_LENGTH = 32
AUDIO_CONTENT_TYPES = {
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".webm": "audio/webm",
}

app = FastAPI(title="Faster Whisper Web UI")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def _safe_filename_part(value: str, max_length: int) -> str:
    value = "".join(
        char
        if char.isalnum() or unicodedata.category(char).startswith("M") or char in "_-"
        else "_"
        for char in value.strip()
    )
    value = re.sub(r"_+", "_", value).strip("_-")
    return value[:max_length].rstrip("_-")


def _transcription_suffix(text: str) -> str:
    return _safe_filename_part(text[:TRANSCRIPT_FILENAME_LENGTH], TRANSCRIPT_FILENAME_LENGTH)


def _list_output_pairs():
    files = []
    for path in OUTPUT_DIR.iterdir():
        if not path.is_file() or path.suffix.lower() not in {*AUDIO_CONTENT_TYPES, ".txt"}:
            continue
        if path.resolve().parent != OUTPUT_DIR:
            continue
        stat = path.stat()
        files.append(
            {
                "name": path.name,
                "kind": "transcript" if path.suffix.lower() == ".txt" else "audio",
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
                "modified_timestamp": stat.st_mtime,
                "url": f"/files/{path.name}",
            }
        )

    audio_files = [item for item in files if item["kind"] == "audio"]
    transcript_files = [item for item in files if item["kind"] == "transcript"]
    pairs_by_audio = {
        item["name"]: {"audio": item, "transcript": None, "modified_timestamp": item["modified_timestamp"]}
        for item in audio_files
    }
    unmatched_transcripts = []

    for transcript in transcript_files:
        transcript_stem = Path(transcript["name"]).stem
        matching_audio = [
            audio for audio in audio_files
            if transcript_stem == Path(audio["name"]).stem
            or transcript_stem.startswith(f"{Path(audio['name']).stem}_")
            or transcript_stem.startswith(f"{Path(audio['name']).stem}-")
        ]
        if not matching_audio:
            unmatched_transcripts.append(transcript)
            continue

        audio = max(matching_audio, key=lambda item: len(Path(item["name"]).stem))
        pair = pairs_by_audio[audio["name"]]
        current = pair["transcript"]
        is_exact_match = transcript_stem == Path(audio["name"]).stem
        current_is_exact_match = current is not None and Path(current["name"]).stem == Path(audio["name"]).stem
        if (
            current is None
            or (is_exact_match and not current_is_exact_match)
            or (is_exact_match == current_is_exact_match and transcript["modified_timestamp"] > current["modified_timestamp"])
        ):
            pair["transcript"] = transcript
            pair["modified_timestamp"] = max(audio["modified_timestamp"], transcript["modified_timestamp"])

    pairs = list(pairs_by_audio.values())
    pairs.extend(
        {"audio": None, "transcript": item, "modified_timestamp": item["modified_timestamp"]}
        for item in unmatched_transcripts
    )
    pairs.sort(key=lambda pair: pair["modified_timestamp"], reverse=True)

    for pair in pairs:
        pair["id"] = pair["audio"]["name"] if pair["audio"] else pair["transcript"]["name"]
        pair["modified"] = datetime.fromtimestamp(pair["modified_timestamp"]).astimezone().isoformat(timespec="seconds")
        del pair["modified_timestamp"]
        for item in (pair["audio"], pair["transcript"]):
            if item is not None:
                del item["modified_timestamp"]
    return pairs


@app.get("/")
def index():
    return FileResponse(Path(__file__).with_name("index.html"))


@app.get("/api/files")
def list_files():
    return {"pairs": _list_output_pairs()}


@app.get("/files/{filename}")
def get_file(filename: str):
    if Path(filename).name != filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
    path = (OUTPUT_DIR / filename).resolve()
    if path.parent != OUTPUT_DIR or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    if path.suffix.lower() not in {*AUDIO_CONTENT_TYPES, ".txt"}:
        raise HTTPException(status_code=404, detail="File type not found")
    media_type = "text/plain; charset=utf-8" if path.suffix.lower() == ".txt" else AUDIO_CONTENT_TYPES[path.suffix.lower()]
    return FileResponse(path, media_type=media_type)


@app.post("/api/transcribe")
def transcribe(file: UploadFile = File(...)):
    original_name = file.filename or "recording"
    extension = Path(original_name).suffix.lower()
    content_type = AUDIO_CONTENT_TYPES.get(extension)
    if content_type is None:
        supported = ", ".join(sorted(AUDIO_CONTENT_TYPES))
        raise HTTPException(status_code=400, detail=f"Unsupported audio type. Use: {supported}")

    stem = _safe_filename_part(Path(original_name).stem, 80) or "recording"
    unique_name = f"{datetime.now():%Y%m%d-%H%M%S-%f}-{uuid.uuid4().hex[:8]}-{stem}{extension}"
    audio_path = OUTPUT_DIR / unique_name
    size = 0
    try:
        with audio_path.open("wb") as saved_file:
            while chunk := file.file.read(1024 * 1024):
                if size + len(chunk) > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Audio upload exceeds the 100 MB limit")
                size += len(chunk)
                saved_file.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="Uploaded audio file is empty")
    except HTTPException:
        audio_path.unlink(missing_ok=True)
        raise
    finally:
        file.file.close()

    try:
        with audio_path.open("rb") as audio_file:
            response = requests.post(
                TRANSCRIPTION_URL,
                files={"file": (audio_path.name, audio_file, content_type)},
                data={"model_name": DEFAULT_MODEL, "response_format": "json"},
                timeout=(10, 300),
            )
        response.raise_for_status()
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"Transcription server request failed: {exc}") from exc

    try:
        payload = response.json()
    except requests.exceptions.JSONDecodeError as exc:
        raise HTTPException(status_code=502, detail="Transcription server returned invalid JSON") from exc
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        raise HTTPException(status_code=502, detail="Transcription server response did not contain text")

    suffix = _transcription_suffix(text)
    transcript_stem = f"{audio_path.stem}_{suffix}" if suffix else audio_path.stem
    transcript_path = OUTPUT_DIR / f"{transcript_stem}.txt"
    transcript_path.write_text(text, encoding="utf-8")
    return {
        "text": text,
        "audio": audio_path.name,
        "transcript": transcript_path.name,
    }
