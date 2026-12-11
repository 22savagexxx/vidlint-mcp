"""A contact sheet: frames sampled evenly across a video, tiled into one image.

Most models cannot watch a video, but all of them can read an image. A grid
of timestamped frames is enough to answer "what is in this clip", "where
does the scene change" or "is the subject still in frame after the crop".
"""

from __future__ import annotations

import math
import subprocess
from pathlib import Path

MAX_FRAMES = 16
CELL_WIDTH = 320


class SheetError(RuntimeError):
    pass


def grid(frames: int) -> tuple[int, int]:
    """Columns and rows for a near-square grid holding `frames` cells."""
    columns = math.ceil(math.sqrt(frames))
    return columns, math.ceil(frames / columns)


def timestamps(duration_s: float, frames: int) -> list[float]:
    """The middle of each of `frames` equal slices, so the first and last frames are not black fades."""
    step = duration_s / frames
    return [round(step * (index + 0.5), 2) for index in range(frames)]


def clock(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}" if hours else f"{minutes}:{rest:02}"


def build_command(path: Path, duration_s: float, frames: int, labels: bool = True) -> list[str]:
    """Seek to each timestamp separately: exact frame count, and no need to decode the whole file."""
    columns, rows = grid(frames)
    inputs: list[str] = []
    chains: list[str] = []
    for index, moment in enumerate(timestamps(duration_s, frames)):
        inputs += ["-ss", f"{moment:.2f}", "-i", str(path)]
        cell = f"[{index}:v]trim=end_frame=1,scale={CELL_WIDTH}:-2,setsar=1"
        if labels:
            text = clock(moment).replace(":", r"\:")
            cell += f",drawtext=text='{text}':x=8:y=8:fontsize=22:fontcolor=white:box=1:boxcolor=black@0.7:boxborderw=5"
        chains.append(f"{cell}[f{index}]")
    joined = "".join(f"[f{index}]" for index in range(frames))
    graph = ";".join(chains) + f";{joined}concat=n={frames}:v=1:a=0,tile={columns}x{rows}"
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", *inputs,
        "-filter_complex", graph, "-frames:v", "1", "-q:v", "4", "-f", "image2pipe", "-vcodec", "mjpeg", "-",
    ]


def contact_sheet(path: Path, duration_s: float, frames: int) -> bytes:
    """JPEG bytes of the sheet."""
    if not 1 <= frames <= MAX_FRAMES:
        raise SheetError(f"frames must be between 1 and {MAX_FRAMES}")
    if duration_s <= 0:
        raise SheetError("the file has no duration, so there are no frames to sample")
    command = build_command(path, duration_s, frames)
    try:
        completed = subprocess.run(command, capture_output=True, timeout=300, check=False)
    except FileNotFoundError:
        raise SheetError("ffmpeg was not found on PATH; install FFmpeg") from None
    if completed.returncode != 0 and b"drawtext" in completed.stderr:
        # Builds of ffmpeg without libfreetype have no drawtext; the frames still help unlabelled.
        command = build_command(path, duration_s, frames, labels=False)
        completed = subprocess.run(command, capture_output=True, timeout=300, check=False)
    if completed.returncode != 0 or not completed.stdout:
        detail = completed.stderr.decode(errors="replace").strip().splitlines()[-1:] or ["no frames produced"]
        raise SheetError(detail[0])
    return completed.stdout
