# Minimal TTS (TUI)

Natural-sounding, minimal text-to-speech with long-input support. Uses Microsoft Edge TTS voices. Output is MP3 (native on macOS, Ubuntu, Android). The TUI lets you click words to seek playback.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Requires `edge-tts` for synthesis and `simpleaudio` for playback/seek.

## Usage

```bash
python3 tts.py
```

## Voices

Edge TTS voices:

```bash
python3 -m edge_tts --list-voices | head
```

Example voice: `en-US-AriaNeural`, `en-US-JennyNeural`

## Notes

- Playback seek uses `simpleaudio` with WAV decoded from MP3.
- macOS uses built-in `afconvert` for MP3 → WAV. On Linux, install `ffmpeg`.
