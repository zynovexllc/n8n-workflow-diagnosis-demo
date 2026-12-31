"""Puts filmed pictures together: one caption line above each picture, coloured frames, and a speed mark where time is shortened.

Writes the full recording (WebM) and the short one for the README (GIF).
"""

from __future__ import annotations

import io
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BAND, FPS = 92, 10
GIF_WIDTHS, GIF_SECONDS, GIF_BYTES = (960, 800, 640), 20.0, 5_000_000
RED, AMBER, GREEN = "#d92d20", "#b54708", "#067647"


@dataclass
class Mark:
    """A coloured frame around something in the picture, with an optional label."""
    box: dict
    colour: str
    label: str = ""


@dataclass
class Shot:
    png: bytes
    seconds: float  # how long it really lasted
    marks: list[Mark]
    clock: int  # real seconds since the form was sent


@dataclass
class Scene:
    caption: str
    shots: list[Shot]
    speed: int = 1
    gif_seconds: float | None = None  # the GIF keeps only this much; None keeps all of it


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size)


def compose(scene: Scene, shot: Shot) -> Image.Image:
    picture = Image.open(io.BytesIO(shot.png)).convert("RGB")
    out = Image.new("RGB", (picture.width, picture.height + BAND), "#101828")
    out.paste(picture, (0, BAND))
    draw = ImageDraw.Draw(out)
    room = picture.width - 48
    if scene.speed > 1:
        text = f"{scene.speed}x speed, {shot.clock} s"
        width = draw.textlength(text, font(30))
        left = picture.width - 24 - width - 28
        draw.rounded_rectangle((left, 20, picture.width - 24, BAND - 20), 10, fill="#fdb022")
        draw.text((left + 14, BAND / 2), text, "#101828", font(30), anchor="lm")
        room = left - 24 - 20
    size = 42
    while draw.textlength(scene.caption, font(size)) > room:
        size -= 1
    draw.text((24, BAND / 2), scene.caption, "white", font(size), anchor="lm")
    for mark in shot.marks:
        x, y = mark.box["x"], mark.box["y"] + BAND
        draw.rounded_rectangle((x - 7, y - 7, x + mark.box["width"] + 7, y + mark.box["height"] + 7), 9, outline=mark.colour, width=5)
        if mark.label:
            width = draw.textlength(mark.label, font(26)) + 20
            left = min(max(x + mark.box["width"] / 2 - width / 2, 4), picture.width - width - 4)
            draw.rounded_rectangle((left, y - 52, left + width, y - 12), 8, fill=mark.colour)
            draw.text((left + 10, y - 32), mark.label, "white", font(26), anchor="lm")
    return out


def timeline(scenes: list[Scene], short: bool) -> list[tuple[Image.Image, float]]:
    """(picture, seconds on screen). Nothing is faster than real time unless the speed mark says so."""
    out = []
    for scene in scenes:
        left = scene.gif_seconds if short and scene.gif_seconds else float("inf")
        for shot in scene.shots:
            seconds = min(shot.seconds / scene.speed, left)
            if seconds <= 0:
                break
            out.append((compose(scene, shot), seconds))
            left -= seconds
    return out


def write_webm(scenes: list[Scene], path: Path) -> float:
    # The browser image brings a small ffmpeg that reads JPEG and writes VP9; nothing else is needed.
    ffmpeg = next(Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]).glob("ffmpeg-*/ffmpeg-linux*"))
    command = [str(ffmpeg), "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "pipe:0",
               "-c:v", "libvpx-vp9", "-pix_fmt", "yuv420p", "-crf", "24", "-b:v", "0", "-deadline", "good", "-cpu-used", "4", "-y", str(path)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE)
    end, written = 0.0, 0
    for picture, seconds in timeline(scenes, short=False):
        end += seconds
        jpeg = io.BytesIO()
        picture.save(jpeg, "JPEG", quality=95, subsampling=0)
        while written < round(end * FPS):
            process.stdin.write(jpeg.getvalue())
            written += 1
    process.stdin.close()
    if process.wait() != 0:
        raise RuntimeError(f"ffmpeg failed on {path.name}")
    return written / FPS


def gif_seconds(path: Path) -> float:
    with Image.open(path) as gif:
        total = 0
        for i in range(gif.n_frames):
            gif.seek(i)
            total += gif.info["duration"]
    return total / 1000


def write_gif(scenes: list[Scene], path: Path) -> float:
    pictures = timeline(scenes, short=True)
    for width in GIF_WIDTHS:
        small = [p.resize((width, round(p.height * width / p.width)), Image.Resampling.LANCZOS) for p, _ in pictures]
        # One palette for the whole film, taken from about a dozen of its pictures, so still areas stay identical.
        sample = small[:: max(1, len(small) // 12)]
        sheet = Image.new("RGB", (width, small[0].height * len(sample)))
        for i, p in enumerate(sample):
            sheet.paste(p, (0, i * p.height))
        palette = sheet.quantize(128, dither=Image.Dither.NONE)
        frames, times, end, shown = [], [], 0.0, 0
        for p, (_, seconds) in zip(small, pictures):
            end += seconds
            ms = round(end * 100) * 10 - shown  # GIF counts in hundredths of a second
            shown += ms
            frame = p.quantize(palette=palette, dither=Image.Dither.NONE)
            if frames and frame.tobytes() == frames[-1].tobytes():
                times[-1] += ms
            elif ms:
                frames.append(frame)
                times.append(ms)
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=times, loop=0, optimize=False)
        if path.stat().st_size <= GIF_BYTES:
            break
    seconds, size = gif_seconds(path), path.stat().st_size
    if seconds > GIF_SECONDS or size > GIF_BYTES:
        path.unlink()
        raise RuntimeError(f"{path.name}: {seconds:.1f} s and {size:,} bytes; allowed are {GIF_SECONDS:.0f} s and {GIF_BYTES:,} bytes")
    return seconds
