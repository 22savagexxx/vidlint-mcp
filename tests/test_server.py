"""The tools, called through a real MCP client session, on clips made with the real ffmpeg."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from mcp.client.client import Client

from vidlint_mcp.server import build_server
from vidlint_mcp.sheet import SheetError, build_command, clock, contact_sheet, grid, timestamps
from vidlint_mcp.workspace import OutsideWorkspace, Workspace


def make_clip(path: Path, *, size="640x360", vcodec="libx264", acodec="aac") -> Path:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30", "-f", "lavfi", "-i", "sine=frequency=440",
         "-t", "4", "-c:v", vcodec, "-pix_fmt", "yuv420p", "-c:a", acodec, str(path)],
        check=True,
    )
    return path


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("videos")
    make_clip(folder / "plain.mp4")
    make_clip(folder / "tall.webm", size="720x1280", vcodec="libvpx-vp9", acodec="libopus")
    (folder / "notes.txt").write_text("not a video")
    return folder


@pytest.fixture
def server(root):
    return build_server(Workspace(root))


async def call(server, tool, **arguments):
    async with Client(server) as client:
        return await client.call_tool(tool, arguments)


async def test_tools_are_listed_and_read_only_ones_are_marked(server):
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}

    assert set(tools) == {"list_profiles", "check", "fix", "contact_sheet"}
    assert {name for name, tool in tools.items() if tool.annotations.read_only_hint} == {"list_profiles", "check", "contact_sheet"}


async def test_list_profiles_includes_sources_and_the_workspace(server, root):
    result = (await call(server, "list_profiles")).structured_content

    reels = next(p for p in result["profiles"] if p["name"] == "reels")
    assert reels["source"].startswith("https://developers.facebook.com/") and reels["require"]["max_size_mb"] == 300
    assert result["workspace"] == str(root.resolve())


async def test_check_reports_each_profile_separately(server):
    result = (await call(server, "check", path="tall.webm", profiles=["reels", "telegram-bot"])).structured_content

    reels, telegram = result["results"]
    assert result["file"] == "tall.webm" and result["media"]["video"]["codec"] == "vp9"
    assert reels["passed"] is False and {f["key"] for f in reels["findings"]} == {"containers", "video_codecs", "audio_codecs"}
    assert telegram["passed"] is True and telegram["warnings"] == 3


async def test_fix_writes_a_passing_copy_next_to_the_input(server, root):
    result = (await call(server, "fix", path="tall.webm", profile="reels")).structured_content

    assert result["written"] == "tall.reels.mp4" and result["remaining"] == [] and result["unfixable"] == []
    assert "re-encode video as h264" in result["actions"]
    assert (root / "tall.reels.mp4").is_file() and (root / "tall.webm").is_file()
    recheck = (await call(server, "check", path="tall.reels.mp4", profiles=["reels"])).structured_content
    assert recheck["results"][0]["errors"] == 0


async def test_fix_dry_run_and_nothing_to_do_write_no_file(server, root):
    dry = (await call(server, "fix", path="plain.mp4", profile="reels", output="out/dry.mp4", dry_run=True)).structured_content
    assert dry["written"] is None and dry["actions"] == ["rewrite the container without re-encoding"]
    assert not (root / "out").exists()

    nothing = (await call(server, "fix", path="plain.mp4", profile="telegram-bot")).structured_content
    assert nothing["note"] == "nothing to do" and nothing["written"] is None


async def test_fix_refuses_to_overwrite_its_input(server):
    result = (await call(server, "fix", path="plain.mp4", profile="reels", output="plain.mp4")).structured_content
    assert "refusing to overwrite" in result["error"]


async def test_contact_sheet_returns_a_jpeg_with_frame_times(server):
    result = await call(server, "contact_sheet", path="plain.mp4", frames=4)

    image = next(block for block in result.content if block.type == "image")
    assert image.mime_type == "image/jpeg" and len(image.data) > 2000
    caption = next(block for block in result.content if block.type == "text").text
    assert '"frame_times_s": [' in caption and "0.5" in caption and "3.5" in caption


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("check", {"path": "../../etc/passwd", "profiles": ["reels"]}),
        ("check", {"path": "plain.mp4", "profiles": ["/etc/hosts.toml"]}),
        ("fix", {"path": "/etc/hosts", "profile": "reels"}),
        ("fix", {"path": "plain.mp4", "profile": "reels", "output": "../escaped.mp4"}),
    ],
)
async def test_nothing_outside_the_workspace_is_read_or_written(server, root, tool, arguments):
    result = (await call(server, tool, **arguments)).structured_content
    assert "outside the workspace" in result["error"]
    assert not (root.parent / "escaped.mp4").exists()


async def test_bad_inputs_come_back_as_errors_the_model_can_read(server):
    not_video = (await call(server, "check", path="notes.txt", profiles=["reels"])).structured_content
    unknown = (await call(server, "check", path="plain.mp4", profiles=["tiktok"])).structured_content
    assert "error" in not_video
    assert "unknown profile 'tiktok'" in unknown["error"]


def test_workspace_follows_symlinks_before_checking(tmp_path):
    inside = tmp_path / "ws"
    inside.mkdir()
    (tmp_path / "secret.mp4").write_text("x")
    (inside / "link.mp4").symlink_to(tmp_path / "secret.mp4")
    workspace = Workspace(inside)

    assert workspace.resolve("a/b.mp4") == inside.resolve() / "a" / "b.mp4"
    with pytest.raises(OutsideWorkspace):
        workspace.resolve("link.mp4")


def test_sheet_layout_and_sampling():
    assert [grid(n) for n in (1, 4, 9, 10, 16)] == [(1, 1), (2, 2), (3, 3), (4, 3), (4, 4)]
    assert timestamps(8.0, 4) == [1.0, 3.0, 5.0, 7.0]
    assert [clock(t) for t in (7.9, 75, 3725)] == ["0:07", "1:15", "1:02:05"]
    command = build_command(Path("x.mp4"), 8.0, 4)
    assert command.count("-ss") == 4 and "concat=n=4:v=1:a=0,tile=2x2" in command[command.index("-filter_complex") + 1]
    with pytest.raises(SheetError, match="between 1 and 16"):
        contact_sheet(Path("x.mp4"), 4.0, 99)
