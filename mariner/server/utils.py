import io
import os
import time
from typing import Callable, Tuple, Type, TypeVar, Union

import png
from flask_caching import Cache

from mariner import config
from mariner.file_formats import SlicedModelFile
from mariner.file_formats.utils import get_file_format
from mariner.server.app import app


cache = Cache(app)

StrPath = Union[str, "os.PathLike[str]"]


def read_sliced_model_file(filename: StrPath) -> SlicedModelFile:
    assert os.path.isabs(filename)
    assert os.path.isfile(filename)
    file_format = get_file_format(str(filename))
    return file_format.read(config.get_files_directory() / filename)


def read_preview(filename: StrPath) -> bytes:
    assert os.path.isabs(filename)
    assert os.path.isfile(filename)
    bytes = io.BytesIO()
    file_format = get_file_format(str(filename))
    preview_image: png.Image = file_format.read_preview(
        config.get_files_directory() / filename
    )
    preview_image.write(bytes)
    return bytes.getvalue()


# These entries never expire, so the file's version is part of the key. The name
# alone would keep serving the old model after a file is replaced by another one
# with the same name, however it got there (web, SDCP, UVTools or scp).
def _file_version(filename: StrPath) -> Tuple[int, int]:
    stat = os.stat(filename)
    return (stat.st_mtime_ns, stat.st_size)


@cache.memoize(timeout=0)
def _cached_sliced_model_file(
    filename: str, version: Tuple[int, int]
) -> SlicedModelFile:
    return read_sliced_model_file(filename)


@cache.memoize(timeout=0)
def _cached_preview(filename: str, version: Tuple[int, int]) -> bytes:
    return read_preview(filename)


def read_cached_sliced_model_file(filename: StrPath) -> SlicedModelFile:
    return _cached_sliced_model_file(str(filename), _file_version(filename))


def read_cached_preview(filename: StrPath) -> bytes:
    return _cached_preview(str(filename), _file_version(filename))


TReturn = TypeVar("TReturn")


def retry(
    func: Callable[[], TReturn],
    exception_type: Union[Type[Exception], Tuple[Type[Exception], ...]],
    *,
    num_retries: int,
    delay_ms: int = 100,
) -> TReturn:
    attempts_left = num_retries
    while attempts_left > 0:
        try:
            return func()
        except exception_type:
            attempts_left -= 1
            time.sleep(delay_ms / 1000.0)
    return func()
