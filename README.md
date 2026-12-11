# vidlint-mcp

An MCP server that lets an agent check a video against a platform's upload
rules, fix it, and look at it. It is a thin layer over
[vidlint](https://github.com/22savagexxx/vidlint), which does the checking
and fixing.

> "Is `teaser.webm` ready for Reels? If not, fix it and show me the result."

The agent calls `check`, learns the file is VP9 in WebM at 2160 px wide,
calls `fix`, gets back `teaser.reels.mp4` with the list of what was changed,
and calls `contact_sheet` to confirm the picture survived.

## Tools

| Tool | What it does | Writes? |
|---|---|---|
| `list_profiles` | The built-in platform profiles, their limits and the official page each was read from. | no |
| `check` | Checks a file against one or more profiles. Returns the file's properties and, per profile, errors (the platform rejects this) and warnings (it advises against it). | no |
| `fix` | Writes a corrected copy, changing as little as possible: a remux when only the container is wrong, audio-only or video-only re-encoding when one stream is, a computed two-pass encode to fit a size limit. Reports what it did, what it could not fix and why, and what still fails in the output. | a new file |
| `contact_sheet` | Evenly spaced frames tiled into one JPEG, with their timestamps. | no |

### Why a contact sheet

A model cannot watch a video, but it can read an image. Nine frames in a
grid are enough to answer "what is this clip", "where does the scene
change", or "did the crop cut the subject off". Without it, an agent
editing video is working blind and can only trust that ffmpeg exited zero.

## Setup

Requires Python 3.11+ and FFmpeg on `PATH`.

```bash
pip install git+https://github.com/22savagexxx/vidlint-mcp
```

Claude Code:

```bash
claude mcp add vidlint --env VIDLINT_ROOT=/path/to/videos -- vidlint-mcp
```

Any other MCP client:

```json
{
  "mcpServers": {
    "vidlint": {
      "command": "vidlint-mcp",
      "env": { "VIDLINT_ROOT": "/path/to/videos" }
    }
  }
}
```

## What the server will not do

The design assumes the model on the other end can be wrong, or can be
talked into something by the content it is processing.

- **One directory.** `VIDLINT_ROOT` is required, and every path the model
  supplies (input, output, custom profile) is resolved, symlinks included,
  and refused if it lands outside. There is no default to the home
  directory.
- **No overwriting.** `fix` always writes a new file and refuses an output
  path equal to its input.
- **No arbitrary ffmpeg.** The model chooses a profile and a few switches;
  it never supplies filter strings or command-line arguments. That is a
  deliberate difference from servers that expose ffmpeg wholesale.
- **No silent creative changes.** Padding, cropping and trimming change what
  the viewer sees, so they happen only when `reframe` or `trim` is passed,
  and the server's instructions tell the model to pass them only when the
  user asked.
- **No network.** The server reads and writes local files and nothing else.

Failures (not a video, unknown profile, path outside the workspace) come
back as a readable `error` in the tool result, so the model can correct
itself instead of seeing a protocol fault.

## Limits

- Frame labels on the contact sheet need an ffmpeg built with `drawtext`
  (libfreetype). Without it the sheet is returned unlabelled; the frame
  times are in the accompanying text either way.
- `fix` runs synchronously. A long 4K re-encode can outlast a client's tool
  timeout; use the `vidlint` CLI for those.
- Everything in vidlint's own
  [limits](https://github.com/22savagexxx/vidlint#limits) applies.

## Development

```bash
pip install -e '.[dev]'
ruff check .
pytest          # needs ffmpeg; drives the tools through a real MCP client session
```

## License

MIT
