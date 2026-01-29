#!/usr/bin/env python3
import asyncio
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Input, Label, LoadingIndicator, Markdown, Static, TextArea


@dataclass
class TTSParams:
    voice: str = "en-US-JennyNeural"
    rate: str = "+0%"
    pitch: str = "+0Hz"
    out_path: str = "output.mp3"


@dataclass
class WordTiming:
    text: str
    offset: int
    duration: int

    @property
    def start_sec(self) -> float:
        return self.offset / 10_000_000


@dataclass
class AudioState:
    frames: bytes
    sample_rate: int
    channels: int
    sampwidth: int
    words: List[WordTiming]


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def escape_markdown(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .replace("*", "\\*")
        .replace("_", "\\_")
    )


def build_word_markdown(words: List[WordTiming]) -> str:
    if not words:
        return "_No words to display_"
    return " ".join(f"[{escape_markdown(w.text)}](word://{i})" for i, w in enumerate(words))


def ensure_parent(path: str) -> None:
    parent = Path(path).expanduser().resolve().parent
    parent.mkdir(parents=True, exist_ok=True)


def convert_mp3_to_wav(mp3_path: str) -> str:
    wav_path = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
    if sys.platform == "darwin" and shutil.which("afconvert"):
        cmd = ["afconvert", "-f", "WAVE", "-d", "LEI16", mp3_path, wav_path]
    elif shutil.which("ffmpeg"):
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", mp3_path, wav_path]
    else:
        raise RuntimeError("No mp3 decoder found. Install ffmpeg (Linux) or use macOS afconvert.")
    subprocess.run(cmd, check=True)
    return wav_path


def read_wav_frames(path: str) -> tuple[bytes, int, int, int]:
    with wave.open(path, "rb") as w:
        frames = w.readframes(w.getnframes())
        return frames, w.getframerate(), w.getnchannels(), w.getsampwidth()


async def synthesize_edge(text: str, params: TTSParams) -> AudioState:
    try:
        import edge_tts
    except Exception as e:
        raise RuntimeError("edge-tts not installed. Run: pip install edge-tts") from e

    text = normalize_text(text)
    if not text:
        raise ValueError("No input text provided.")

    ensure_parent(params.out_path)
    communicate = edge_tts.Communicate(
        text,
        voice=params.voice,
        rate=params.rate,
        pitch=params.pitch,
        boundary="WordBoundary",
    )

    audio_bytes = bytearray()
    words: List[WordTiming] = []
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio_bytes.extend(chunk["data"])
        elif chunk["type"] == "WordBoundary":
            words.append(WordTiming(chunk["text"], chunk["offset"], chunk["duration"]))

    with open(params.out_path, "wb") as f:
        f.write(audio_bytes)

    wav_path = convert_mp3_to_wav(params.out_path)
    try:
        frames, sample_rate, channels, sampwidth = read_wav_frames(wav_path)
    finally:
        try:
            os.remove(wav_path)
        except OSError:
            pass
    return AudioState(frames, sample_rate, channels, sampwidth, words)


class ParamsScreen(Screen):
    BINDINGS = [("enter", "continue", "Continue")]

    def compose(self) -> ComposeResult:
        yield Label("TTS Params", id="title")
        with Vertical(id="params"):
            yield Label("Voice (Edge TTS)")
            yield Input(value=self.app.params.voice, id="voice")
            yield Label("Rate (+0%)")
            yield Input(value=self.app.params.rate, id="rate")
            yield Label("Pitch (+0Hz)")
            yield Input(value=self.app.params.pitch, id="pitch")
            yield Label("Output file (.mp3)")
            yield Input(value=self.app.params.out_path, id="out")
            yield Button("Continue", id="continue", variant="primary")

    def action_continue(self) -> None:
        self._save_params()
        self.app.push_screen(TextInputScreen())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "continue":
            self.action_continue()

    def _save_params(self) -> None:
        self.app.params.voice = self.query_one("#voice", Input).value.strip() or self.app.params.voice
        self.app.params.rate = self.query_one("#rate", Input).value.strip() or self.app.params.rate
        self.app.params.pitch = self.query_one("#pitch", Input).value.strip() or self.app.params.pitch
        self.app.params.out_path = self.query_one("#out", Input).value.strip() or self.app.params.out_path


class TextInputScreen(Screen):
    BINDINGS = [
        ("ctrl+enter", "generate", "Generate & Play"),
        ("ctrl+s", "stop", "Stop"),
        ("ctrl+b", "back", "Back"),
    ]

    def compose(self) -> ComposeResult:
        yield Label("Insert Text", id="title")
        with Vertical():
            yield TextArea(id="text", placeholder="Paste or type text here…")
            with Horizontal(id="actions"):
                yield Button("Generate & Play", id="generate", variant="primary")
                yield Button("Stop", id="stop")
                yield Button("Back", id="back")
                yield LoadingIndicator(id="loading")
                yield Static("", id="status")
            yield Label("Click a word to seek playback", id="words-label")
            with VerticalScroll(id="words-scroll"):
                yield Markdown("", id="words", open_links=False)

    def on_mount(self) -> None:
        self.query_one("#loading", LoadingIndicator).display = False
        self.query_one("#text", TextArea).focus()

    async def action_generate(self) -> None:
        text = self.query_one("#text", TextArea).text
        await self._generate_and_play(text)

    def action_stop(self) -> None:
        self.app.stop_playback()

    def action_back(self) -> None:
        self.app.pop_screen()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "generate":
            await self.action_generate()
        elif event.button.id == "stop":
            self.action_stop()
        elif event.button.id == "back":
            self.action_back()

    async def _generate_and_play(self, text: str) -> None:
        status = self.query_one("#status", Static)
        loading = self.query_one("#loading", LoadingIndicator)
        words_md = self.query_one("#words", Markdown)

        status.update("Generating…")
        loading.display = True
        self.app.stop_playback()

        try:
            self.app.audio_state = await synthesize_edge(text, self.app.params)
            await words_md.update(build_word_markdown(self.app.audio_state.words))
            status.update(f"Wrote {self.app.params.out_path}")
            self.app.play_from_seconds(0.0)
        except Exception as e:
            status.update(f"Error: {e}")
        finally:
            loading.display = False

    def on_markdown_link_clicked(self, event: Markdown.LinkClicked) -> None:
        href = event.href
        if href.startswith("word://"):
            try:
                index = int(href.split("word://", 1)[1])
            except ValueError:
                return
            self.app.play_from_word(index)
            event.stop()


class TTSTuiApp(App):
    CSS = """
    Screen {
        padding: 1 2;
    }
    #title {
        text-style: bold;
        margin-bottom: 1;
    }
    #params Input {
        width: 1fr;
        margin-bottom: 1;
    }
    #text {
        height: 1fr;
        min-height: 6;
        margin-bottom: 1;
    }
    #actions {
        height: auto;
        margin-bottom: 1;
        align: left middle;
    }
    #actions Button {
        margin-right: 1;
    }
    #status {
        margin-left: 1;
    }
    #words-label {
        margin: 1 0 0 0;
    }
    #words-scroll {
        height: 1fr;
        border: solid $surface;
        padding: 1;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self.params = TTSParams()
        self.audio_state: Optional[AudioState] = None
        self._play_obj = None

    def on_mount(self) -> None:
        self.push_screen(ParamsScreen())

    def stop_playback(self) -> None:
        if self._play_obj is not None:
            try:
                self._play_obj.stop()
            except Exception:
                pass
            self._play_obj = None

    def play_from_word(self, index: int) -> None:
        if not self.audio_state:
            return
        if index < 0 or index >= len(self.audio_state.words):
            return
        self.play_from_seconds(self.audio_state.words[index].start_sec)

    def play_from_seconds(self, seconds: float) -> None:
        if not self.audio_state:
            return
        try:
            import simpleaudio as sa
        except Exception:
            return
        self.stop_playback()
        frame_size = self.audio_state.channels * self.audio_state.sampwidth
        start_frame = int(seconds * self.audio_state.sample_rate)
        start_byte = max(0, start_frame * frame_size)
        data = self.audio_state.frames[start_byte:]
        if not data:
            return
        self._play_obj = sa.play_buffer(
            data,
            num_channels=self.audio_state.channels,
            bytes_per_sample=self.audio_state.sampwidth,
            sample_rate=self.audio_state.sample_rate,
        )


if __name__ == "__main__":
    TTSTuiApp().run()
