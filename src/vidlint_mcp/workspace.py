"""The one directory the server is allowed to read from and write to."""

from __future__ import annotations

from pathlib import Path


class OutsideWorkspace(ValueError):
    pass


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()

    def resolve(self, raw: str) -> Path:
        """Resolve a path given by the model. Symlinks are followed before the check."""
        candidate = Path(raw).expanduser()
        path = (candidate if candidate.is_absolute() else self.root / candidate).resolve()
        if path != self.root and self.root not in path.parents:
            raise OutsideWorkspace(f"{raw} is outside the workspace ({self.root})")
        return path

    def relative(self, path: Path) -> str:
        return str(path.resolve().relative_to(self.root))
