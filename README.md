# Faster Whisper Server Recorder

A command-line microphone recorder that sends audio to a local
[faster-whisper-server](https://github.com/andyjjrt/faster-whisper-server)
instance and saves the transcription as a text file.

## Features

- Records from the system's default microphone.
- Stops recording with `Ctrl+D` in an interactive POSIX terminal, after a
  specified duration, or automatically after five minutes.
- Shows recording progress with one `#` every five seconds and a numbered line
  for each minute.
- Saves recordings and transcripts together under `output/` by default.
- Lets you configure the server URL, model, sample rate, duration, and output
  path with command-line options.

## Requirements

- Python 3.10 or later.
- A working microphone and audio input device.
- PortAudio, required by `sounddevice` (on Debian/Ubuntu, install
  `libportaudio2`).
- A running faster-whisper-server instance. GPU support is optional; the
  supplied configuration uses CUDA.

## Installation

From the project directory, create and activate a virtual environment, then
install the Python dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

On Debian/Ubuntu, install the system audio and conversion utilities with:

```bash
sudo apt update
sudo apt install libportaudio2
```

The first server startup may need internet access to download the configured
Whisper model.

## Configuration

The server reads `config.yaml`. The included configuration selects the
`Systran/faster-whisper-base` model and sets the device to CUDA with `float16`
compute.

If CUDA is unavailable, edit the model's `config` in `config.yaml` to use CPU,
for example:

```yaml
config:
  model: base
  device: cpu
  compute_type: int8
```

Use the compute type supported by your hardware and faster-whisper/CTranslate2
installation.

## Usage

Start the server in one terminal:

```bash
source .venv/bin/activate
faster-whisper-server --config config.yaml --host 127.0.0.1 --port 8000
```

In another terminal, activate the same environment and start recording:

```bash
source .venv/bin/activate
python faster-whisper-text.py
```

In an interactive POSIX terminal, the script records until you press `Ctrl+D`,
then uploads the audio for transcription. Recording also stops automatically
after five minutes. By default,
recordings and transcripts are saved under `output/`. After transcription, the
first 32 characters of the recognized text are added to the transcript filename
only, with spaces replaced by underscores. For example, the audio remains
`output/20261109-123456.wav`, and its transcript is saved as
`output/20261109-123456_turn_left_at_the.txt`.

Recordings are written directly as WAV, so FFmpeg is not needed. If
`transcribe_audio` is used with an existing MP3 file, the request uses the
`audio/mpeg` content type; WAV uploads use `audio/wav`.

### Command-line options

Pass `--input` to transcribe an existing WAV or MP3 without recording:

```bash
python faster-whisper-text.py --input "output/meeting.wav"
python faster-whisper-text.py --input "output/meeting.mp3" --model base
```

The transcript is saved beside the input file. Its filename includes up to 32
characters from the transcription; the input audio filename is unchanged.

```text
--input PATH        Existing .wav or .mp3 file to transcribe (default: None)
--output PATH       WAV recording path; otherwise timestamped file in output/
--url URL           Transcription API URL (default:
                    http://127.0.0.1:8000/v1/audio/transcriptions)
--model NAME        Model name configured on the server (default: base)
--language CODE     Language code (for example, ta for Tamil); auto-detect if omitted
--samplerate HZ     Recording sample rate (default: 16000)
--duration SECONDS  Recording duration; default: record until stopped
```

Examples:

```bash
# Record for 30 seconds
python faster-whisper-text.py --duration 30

# Transcribe Tamil audio with language detection forced
python faster-whisper-text.py --input output/tamil.wav --language ta

# Use a custom output file and server URL
python faster-whisper-text.py \
  --output output/meeting.wav \
  --url http://127.0.0.1:8000/v1/audio/transcriptions
```

The requested duration cannot exceed the five-minute recording limit. The
`--output` option changes the WAV recording path; it must end in `.wav`.
The transcript is saved beside the recording with the recognized-text suffix
in its filename; the audio filename is unchanged.

### Web UI

The optional single-page web UI records from the browser microphone, accepts
audio uploads, sends them to the transcription server, and lists audio and
transcript files from `output/`.

Start the Faster Whisper server as described above, then start the web app in a
second terminal:

```bash
source .venv/bin/activate
uvicorn app:app --app-dir web-ui --host 127.0.0.1 --port 8080
```

Open <http://127.0.0.1:8080> in a browser. Microphone recording requires
permission and a secure browser context; `localhost` is treated as secure by
modern browsers. Browser recordings may be saved as WebM or Ogg depending on
browser support. The transcription server must be able to decode the chosen
format. Output files are grouped into audio/transcript pairs and sorted newest
first. The lower-right panel provides audio playback, the corresponding
transcript, and a button to copy the transcript to the clipboard. The paired
file list shows ten pairs per page; pairs without a matching file are shown
with that side marked unavailable.

The web app uses these environment variables:

| Variable | Default | Description |
| --- | --- | --- |
| `TRANSCRIPTION_URL` | `http://127.0.0.1:8000/v1/audio/transcriptions` | Faster Whisper transcription endpoint |
| `OUTPUT_DIR` | Project `output/` directory | Folder for uploaded audio and transcripts |
| `WHISPER_MODEL` | `base` | Model name sent to the transcription server |

Uploads are limited to 100 MB. The web app has no authentication; keep it bound
to `127.0.0.1` unless you add appropriate access controls before exposing it
outside your machine.

## Output

- `output/`: audio recordings and UTF-8 transcription files.

The directory is created automatically when the script starts.

## Troubleshooting

- **Cannot connect to the transcription server:** Confirm the server is
  running and that `--url` matches its host and port.
- **Microphone or PortAudio errors:** Check that an input device is available
  and that PortAudio is installed.
- **Large recordings:** WAV files are uncompressed. A five-minute mono
  16 kHz, 16-bit recording is approximately 9.6 MB.
- **PyAV `metadata_errors` error:** The installed `av` package must remain
  below version 19; `requirements.txt` pins the compatible version.
- **CUDA or compute-type errors:** Adjust `device` and `compute_type` in
  `config.yaml` to match the server's hardware.

## Project files

```text
.
├── config.yaml
├── faster-whisper-text.py
├── requirements.txt
├── web-ui/
│   ├── app.py
│   └── index.html
└── output/
```
