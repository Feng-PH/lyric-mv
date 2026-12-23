"""Small, dependency-free helpers shared by the local MV commands."""
import hashlib
import json
import os
from fractions import Fraction
from pathlib import Path
import tempfile


def read(path):
    return path.read_text(encoding="utf-8-sig")


def load_json(path):
    return json.loads(read(path))


def dump_json(path, value):
    """Publish a complete JSON document or leave the last one intact."""
    encoded = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if path.is_file() and path.read_bytes() == encoded:
        return
    staging = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix="." + path.name,
                                         suffix=".tmp", delete=False) as handle:
            staging = Path(handle.name)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staging, path)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1048576), b""):
            digest.update(chunk)
    return digest.hexdigest()


def local_name(path, root):
    """Use a portable path for files copied into the project by the launcher."""
    path = path.resolve()
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def frame_number(seconds, fps):
    """Use the same half-up rounding of absolute cue times as timeline.py."""
    return int(Fraction(str(seconds)) * fps + Fraction(1, 2))
