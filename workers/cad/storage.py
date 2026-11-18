"""Design package I/O and local transaction primitives."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import stat
import tempfile


class FactoryError(ValueError):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise FactoryError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise FactoryError(f"Non-finite JSON number: {value}")
    return number


def parse_json(stream):
    return json.load(
        stream, object_pairs_hook=unique_object,
        parse_float=finite_float, parse_constant=finite_float,
    )


def read_json(path):
    with path.open("rb") as stream:
        return parse_json(stream)


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, indent=2) + "\n").encode()


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(json_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise FactoryError(f"Unsafe workspace directory: {path}")
    return path


def path_parts(relative):
    parts = relative.split("/")
    if any(part in {"", ".", ".."} for part in parts) or "\\" in relative or any(
        ord(char) < 32 or ord(char) == 127 for char in relative
    ):
        raise FactoryError(f"Expected a safe relative path: {relative!r}")
    return parts


@contextmanager
def open_file(root, parts):
    # Open each component relative to a pinned directory, refusing symlinks
    # even when an inbox upload is being modified concurrently.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory_fd = os.open(root, flags)
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, flags, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        with os.fdopen(file_fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise FactoryError(f"Expected a regular file: {'/'.join(parts)}")
            yield stream
    finally:
        os.close(directory_fd)


def copy_source(root, parts, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with open_file(root, parts) as source, target.open("xb") as dest:
        before = os.fstat(source.fileno())
        shutil.copyfileobj(source, dest)
        after = os.fstat(source.fileno())
    if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        after.st_size, after.st_mtime_ns, after.st_ctime_ns,
    ):
        raise FactoryError(f"Source changed during intake: {'/'.join(parts)}")
    return {"sha256": sha256(target), "bytes": target.stat().st_size}


@contextmanager
def revision_lock(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield
