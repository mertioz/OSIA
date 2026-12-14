"""Short, private, same-directory staging files for OSIA's local journals."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Any, Iterator, Mapping


@contextmanager
def staged_json(
    path: Path,
    value: Mapping[str, Any],
    *,
    sort_keys: bool = True,
    compact: bool = False,
) -> Iterator[Path]:
    """Yield a complete, closed file and remove it on any failed publication.

    The stable destination may already be near the Windows path limit.
    Never repeat a conversation or attempt identifier in the temporary name.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, filename = tempfile.mkstemp(
        dir=path.parent, prefix=".o", suffix=".tmp",
    )
    temporary = Path(filename)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            descriptor = -1
            if compact:
                # The per-turn journal uses the fast encoder. Larger history
                # files retain their streamed, indented representation.
                handle.write(json.dumps(
                    value, ensure_ascii=False, sort_keys=sort_keys, separators=(",", ":"),
                ))
            else:
                json.dump(value, handle, ensure_ascii=False, sort_keys=sort_keys, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        yield temporary
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def publish_json(temporary: Path, destination: Path) -> None:
    """Only retry replacement of these same bytes during a Windows share violation."""
    for delay in (0.02, 0.05, 0.10, 0.20, None):
        try:
            os.replace(temporary, destination)
            break
        except PermissionError as exc:
            if (sys.platform != "win32" or delay is None
                    or getattr(exc, "winerror", None) not in (5, 32, 33)):
                raise
            time.sleep(delay)
    if os.name != "nt":
        try:
            directory = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError:
            pass  # Some filesystems do not support syncing a directory.
