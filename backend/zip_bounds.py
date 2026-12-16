"""Bound the ZIP directory before constructing Python's entry index."""
from io import BytesIO
import struct
from zipfile import BadZipFile, ZipFile


def bounded_zip(data: bytes, max_entries: int) -> ZipFile:
    at = data.rfind(b"PK\x05\x06", max(0, len(data) - 65557))
    if at < 0 or len(data) - at < 22:
        raise BadZipFile("ZIP end record missing")
    disk, central_disk, here, total, length, offset, comment = struct.unpack_from(
        "<4H2IH", data, at + 4)
    if (disk or central_disk or here != total or total > max_entries
            or length > 4 * 1024**2 or offset + length != at
            or at + 22 + comment != len(data)):
        raise BadZipFile("Split, ZIP64, oversized or malformed ZIP is unsupported")
    bundle = ZipFile(BytesIO(data))
    if len(bundle.infolist()) != total:
        bundle.close()
        raise BadZipFile("ZIP member count mismatch")
    return bundle
