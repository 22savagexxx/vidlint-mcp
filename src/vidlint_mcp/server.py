"""MCP tools over vidlint: check a video, fix it, and look at it."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field
from vidlint import deep
from vidlint.fix import FixError, FixOptions, plan_fix, remaining_findings, run_plan
from vidlint.probe import ProbeError, probe
from vidlint.profile import ProfileError, bundled_names, load_profile
from vidlint.report import Result, as_dict
from vidlint.rules import DEEP_KEYS, lint

from vidlint_mcp.sheet import MAX_FRAMES, SheetError, contact_sheet, timestamps
from vidlint_mcp.workspace import OutsideWorkspace, Workspace

INSTRUCTIONS = (
    "Tools for getting a video ready for a platform. Call `check` before uploading "
    "or after editing: it reports exactly which upload requirements a file breaks. "
    "Call `fix` to write a corrected copy; it changes as little as possible and "
    "never overwrites the input. Changing the aspect ratio or cutting the video "
    "short alters what the viewer sees, so pass `reframe` or `trim` only when the "
    "user asked for that. Call `contact_sheet` when you need to see the video."
)
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITES_FILE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
ERRORS = (ProbeError, ProfileError, FixError, SheetError, OutsideWorkspace)


def build_server(workspace: Workspace) -> MCPServer:
    server = MCPServer("vidlint", version="0.1.0", instructions=INSTRUCTIONS)

    def profile_for(name: str):
        # A profile path is a file the model asks us to read, so it gets the same boundary as a video.
        return load_profile(str(workspace.resolve(name)) if name.endswith(".toml") else name)

    @server.tool(annotations=READ_ONLY)
    def list_profiles() -> dict[str, Any]:
        """List the built-in platform profiles and where their numbers come from."""
        profiles = []
        for name in bundled_names():
            profile = load_profile(name)
            profiles.append({
                "name": name, "title": profile.title, "source": profile.source, "verified": profile.verified,
                "notes": profile.notes, "require": profile.require, "recommend": profile.recommend,
            })
        return {"profiles": profiles, "workspace": str(workspace.root)}

    @server.tool(annotations=READ_ONLY)
    def check(
        path: Annotated[str, Field(description="Video file, relative to the workspace.")],
        profiles: Annotated[
            list[str], Field(min_length=1, description="Profile names from `list_profiles`, or paths to custom .toml profiles in the workspace.")
        ],
    ) -> dict[str, Any]:
        """Check a video against one or more platform profiles.

        Errors are things the platform rejects; warnings are things it advises
        against. `media` describes the file itself (codecs, size, duration).
        """
        try:
            loaded = [profile_for(name) for name in profiles]
            info = probe(workspace.resolve(path))
            if any(DEEP_KEYS & (set(p.require) | set(p.recommend)) for p in loaded):
                info = deep.measure(info)
            reports = [as_dict(Result(info, p, lint(info, p.require, p.recommend))) for p in loaded]
        except ERRORS as exc:
            return {"error": str(exc)}
        media = reports[0]["media"]
        for report in reports:
            del report["media"], report["file"]
        return {"file": workspace.relative(info.path), "media": media, "results": reports}

    @server.tool(annotations=WRITES_FILE)
    def fix(
        path: Annotated[str, Field(description="Video file to fix, relative to the workspace.")],
        profile: Annotated[str, Field(description="Profile to satisfy.")],
        output: Annotated[str | None, Field(description="Where to write the result. Default: next to the input as <name>.<profile>.<ext>.")] = None,
        strict: Annotated[bool, Field(description="Also fix warnings, not only errors.")] = False,
        reframe: Annotated[
            Literal["pad", "crop"] | None,
            Field(description="Allow changing the aspect ratio: 'pad' adds black bars, 'crop' cuts from the centre."),
        ] = None,
        trim: Annotated[bool, Field(description="Allow cutting the end off a video that is too long.")] = False,
        dry_run: Annotated[bool, Field(description="Report what would be done without writing anything.")] = False,
    ) -> dict[str, Any]:
        """Write a copy of a video that passes a profile, changing as little as possible.

        Returns what was done, what could not be fixed and why, and any
        findings that remain in the output. The input file is never modified.
        """
        try:
            source = workspace.resolve(path)
            loaded = profile_for(profile)
            info = probe(source)
            if DEEP_KEYS & (set(loaded.require) | set(loaded.recommend)):
                info = deep.measure(info)
            options = FixOptions(strict=strict, reframe=reframe, trim=trim)
            draft = plan_fix(info, loaded, source.with_suffix(".tmp"), options)
            target = workspace.resolve(output) if output else source.with_name(f"{source.stem}.{loaded.name}{draft.output_suffix}")
            if target == source:
                return {"error": "refusing to overwrite the input file; choose another output"}
            plan = plan_fix(info, loaded, target, options)
            result: dict[str, Any] = {"actions": plan.actions, "unfixable": plan.unfixable, "written": None}
            if not plan.needed:
                result["note"] = "nothing to do" if not plan.unfixable else "nothing could be fixed"
                return result
            if dry_run:
                result["note"] = "dry run: nothing was written"
                return result
            target.parent.mkdir(parents=True, exist_ok=True)
            run_plan(plan, target)
            fixed = probe(target)
            result["written"] = workspace.relative(target)
            result["remaining"] = [f.message for f in remaining_findings(fixed, loaded, strict)]
            result["size_mb"] = round(fixed.size_mb, 2)
            return result
        except ERRORS as exc:
            return {"error": str(exc)}

    # An image cannot be part of a structured result, so this tool returns plain content blocks.
    @server.tool(name="contact_sheet", annotations=READ_ONLY, structured_output=False)
    def contact_sheet_frames(
        path: Annotated[str, Field(description="Video file, relative to the workspace.")],
        frames: Annotated[int, Field(ge=1, le=MAX_FRAMES, description="How many evenly spaced frames to include.")] = 9,
    ) -> list[Any]:
        """Look at a video: evenly spaced, timestamped frames tiled into one image.

        Use it to see what a clip contains, to find where scenes change, or to
        confirm that a crop or a fix did not cut off the subject.
        """
        try:
            source = workspace.resolve(path)
            info = probe(source)
            if info.video is None:
                return [{"error": "the file has no video stream"}]
            image = contact_sheet(source, info.duration_s, frames)
        except ERRORS as exc:
            return [{"error": str(exc)}]
        caption = {
            "file": workspace.relative(source),
            "frame_times_s": timestamps(info.duration_s, frames),
            "reading_order": "left to right, top to bottom",
        }
        return [caption, Image(data=image, format="jpeg")]

    return server


def main() -> None:
    root = os.environ.get("VIDLINT_ROOT", "").strip()
    if not root or not Path(root).expanduser().is_dir():
        # stdout carries the protocol, so the complaint goes to stderr.
        sys.exit("vidlint-mcp: set VIDLINT_ROOT to the directory holding your videos")
    build_server(Workspace(Path(root))).run("stdio")


if __name__ == "__main__":
    main()
