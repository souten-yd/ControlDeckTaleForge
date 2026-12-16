"""Local, bounded image archive manifest and page reads; no extracted paths."""
from contextlib import contextmanager
import ctypes as c
from dataclasses import dataclass
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import stat
import struct
import zlib
import unicodedata
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, BadZipFile

MAX_ARCHIVE = 128 * 1024**2
MAX_PAGE = 24 * 1024**2
MAX_EXPANDED = 512 * 1024**2
MAX_ENTRIES = 2000
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
NESTED = {".zip", ".rar", ".cbz", ".cbr", ".7z", ".tar", ".gz", ".epub", ".docx"}


class ImageArchiveError(ValueError):
    pass


@dataclass(frozen=True)
class ImagePage:
    name: str
    size: int
    mime_type: str


@dataclass(frozen=True)
class ImageArchive:
    sha256: str
    pages: tuple[ImagePage, ...]


def _name(name, directory):
    if not isinstance(name, str):
        raise ImageArchiveError("Missing archive member name")
    name = name.removesuffix("/") if directory else name
    if (len(name.encode("utf-8")) > 1024 or ":" in name or "\\" in name
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
        or any(p in ("", ".", "..") for p in name.split("/"))):
        raise ImageArchiveError("Unsafe archive member name")
    return name


def _order(name):
    return tuple(tuple((0, int(x)) if x.isascii() and x.isdecimal() else (1, x)
                       for x in re.split(r"([0-9]+)", part))
                 for part in unicodedata.normalize("NFC", name).casefold().split("/"))


def _take_var(data, pos, end):
    value = 0
    for shift in range(0, 70, 7):
        if pos >= end:
            break
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, pos
    raise ImageArchiveError("Malformed RAR header")


def _rar_header(data):
    if data.startswith(b"Rar!\x1a\x07\x00"):
        if len(data) < 20 or data[9] != 0x73:
            raise ImageArchiveError("Malformed RAR header")
        if int.from_bytes(data[10:12], "little") & 0x81:
            raise ImageArchiveError("Encrypted or multi-volume RAR is unsupported")
    elif data.startswith(b"Rar!\x1a\x07\x01\x00"):
        length, p = _take_var(data, 12, len(data))
        end = p + length
        if end > len(data):
            raise ImageArchiveError("Malformed RAR header")
        kind, p = _take_var(data, p, end)
        flags, p = _take_var(data, p, end)
        if kind != 1:
            raise ImageArchiveError("Encrypted or malformed RAR header")
        if flags & 1:
            _, p = _take_var(data, p, end)
        if flags & 2:
            _, p = _take_var(data, p, end)
        arc_flags, _ = _take_var(data, p, end)
        if arc_flags & 1:
            raise ImageArchiveError("Multi-volume RAR is unsupported")
    else:
        raise ImageArchiveError("Not a supported RAR archive")


class _Rar:
    def __init__(self, archive):
        _rar_header(archive)
        try:
            lib = c.CDLL("libarchive.so.13")
            P, I = c.c_void_p, c.c_int
            for name, result, args in (
                ("read_new", P, ()), ("read_free", I, (P,)),
                ("read_support_format_rar", I, (P,)),
                ("read_support_format_rar5", I, (P,)),
                ("read_open_memory", I, (P, P, c.c_size_t)),
                ("read_next_header", I, (P, c.POINTER(P))),
                ("read_data_skip", I, (P,)),
                ("read_data", c.c_ssize_t, (P, P, c.c_size_t)),
                ("entry_pathname_utf8", c.c_char_p, (P,)),
                ("entry_filetype", I, (P,)), ("entry_hardlink", c.c_char_p, (P,)),
                ("entry_size", c.c_int64, (P,)), ("entry_size_is_set", I, (P,)),
                ("entry_is_encrypted", I, (P,)),
            ):
                fn = getattr(lib, "archive_" + name)
                fn.restype, fn.argtypes = result, args
                setattr(self, name, fn)
        except (OSError, AttributeError) as exc:
            raise ImageArchiveError("RAR reader (libarchive) is unavailable") from exc
        self.data = archive
        self.arc = None

    def __enter__(self):
        self.arc = self.read_new()
        if not self.arc:
            raise ImageArchiveError("Could not create RAR reader")
        try:
            self.check(self.read_support_format_rar(self.arc))
            self.check(self.read_support_format_rar5(self.arc))
            self.check(self.read_open_memory(self.arc, c.cast(c.c_char_p(self.data), c.c_void_p),
                                             len(self.data)))
        except BaseException:
            self.read_free(self.arc)
            raise
        return self

    def __exit__(self, *_):
        self.read_free(self.arc)

    @staticmethod
    def check(result):
        if result != 0:
            raise ImageArchiveError("Malformed or unsupported RAR archive")

    def members(self):
        entry = c.c_void_p()
        for i in range(MAX_ENTRIES + 1):
            status = self.read_next_header(self.arc, c.byref(entry))
            if status == 1:
                return
            self.check(status)
            mode = self.entry_filetype(entry)
            if mode not in (stat.S_IFREG, stat.S_IFDIR) or self.entry_hardlink(entry) is not None:
                raise ImageArchiveError("Archive links and special members are unsupported")
            if self.entry_is_encrypted(entry) != 0 or not self.entry_size_is_set(entry):
                raise ImageArchiveError("Encrypted or unsized RAR member")
            raw = self.entry_pathname_utf8(entry)
            if raw is None:
                raise ImageArchiveError("Invalid RAR member name encoding")
            yield i, raw.decode("utf-8"), mode == stat.S_IFDIR, self.entry_size(entry)
            self.check(self.read_data_skip(self.arc))

    def read(self, size):
        parts = bytearray()
        buf = c.create_string_buffer(65536)
        while len(parts) <= size:
            n = self.read_data(self.arc, buf, min(len(buf), size + 1 - len(parts)))
            if n < 0:
                raise ImageArchiveError("Could not decode RAR member")
            if n == 0:
                return bytes(parts)
            parts.extend(buf.raw[:n])
        raise ImageArchiveError("RAR member exceeds declared size")


def _zip(data):
    # Bound the central directory before ZipFile builds its entry index.
    at = data.rfind(b"PK\x05\x06", max(0, len(data) - 65557))
    if at < 0 or len(data) - at < 22:
        raise ImageArchiveError("ZIP end record missing")
    disk, central_disk, here, total, length, offset, comment = struct.unpack_from(
        "<4H2IH", data, at + 4)
    if (disk or central_disk or here != total or total > MAX_ENTRIES
        or length > 4 * 1024**2 or offset + length != at or at + 22 + comment != len(data)):
        raise ImageArchiveError("Split, ZIP64, oversized or malformed ZIP is unsupported")
    z = ZipFile(BytesIO(data))
    if len(z.infolist()) != total:
        z.close()
        raise ImageArchiveError("ZIP member count mismatch")
    return z


def _zip_members(z):
    for i, item in enumerate(z.infolist()):
        kind = stat.S_IFMT(item.external_attr >> 16)
        if (item.flag_bits & 0x41 or item.volume or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
            or kind not in (0, stat.S_IFREG, stat.S_IFDIR)
            or (kind != 0 and (kind == stat.S_IFDIR) != item.is_dir())):
            raise ImageArchiveError("Encrypted, split, linked or special ZIP member")
        if item.orig_filename != item.filename:
            raise ImageArchiveError("Unsafe ZIP member name")
        yield i, item.filename, item.is_dir(), item.file_size


def _inventory(members):
    all_names, pages, total = set(), [], 0
    for idx, raw, directory, size in members:
        if idx >= MAX_ENTRIES or size < 0 or size > MAX_PAGE:
            raise ImageArchiveError("Archive exceeds member limits")
        total += size
        if total > MAX_EXPANDED:
            raise ImageArchiveError("Archive exceeds expanded size limit")
        name = _name(raw, directory)
        key = unicodedata.normalize("NFC", name).casefold()
        if key in all_names:
            raise ImageArchiveError("Duplicate archive member name")
        all_names.add(key)
        suffix = Path(name).suffix.lower()
        if not directory and suffix in NESTED:
            raise ImageArchiveError("Nested archives are unsupported")
        if not directory and suffix in MIME:
            pages.append((idx, ImagePage(name, size, MIME[suffix])))
    if not pages:
        raise ImageArchiveError("No PNG or JPEG pages in archive")
    return sorted(pages, key=lambda p: (_order(p[1].name), p[1].name))


@contextmanager
def _snapshot(path, rights_confirmed):
    if rights_confirmed is not True:
        raise ImageArchiveError("Confirm rights before reading the archive")
    path = Path(path)
    if path.suffix.lower() not in {".zip", ".cbz", ".rar", ".cbr"}:
        raise ImageArchiveError("Unsupported archive suffix")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE:
                raise ImageArchiveError("Archive must be a bounded regular file")
            data = source.read(MAX_ARCHIVE + 1)
        if len(data) != info.st_size:
            raise ImageArchiveError("Archive size changed while reading")
        yield data, path.suffix.lower() in {".rar", ".cbr"}
    except (OSError, BadZipFile, NotImplementedError, RuntimeError, UnicodeError, zlib.error, EOFError, struct.error) as exc:
        raise ImageArchiveError("Archive cannot be read safely") from exc


def inspect_archive(path, *, rights_confirmed=False):
    with _snapshot(path, rights_confirmed) as (data, rar):
        if rar:
            with _Rar(data) as source:
                pages = _inventory(source.members())
        else:
            with _zip(data) as source:
                pages = _inventory(_zip_members(source))
        return ImageArchive(hashlib.sha256(data).hexdigest(), tuple(p for _, p in pages))


def _verified(page, payload):
    marker = b"\x89PNG\r\n\x1a\n" if page.mime_type == "image/png" else b"\xff\xd8\xff"
    if len(payload) != page.size or not payload.startswith(marker):
        raise ImageArchiveError("Page bytes do not match the declared type or size")
    return page, payload


def _selected(pages, numbers):
    if max(numbers) > len(pages):
        raise ImageArchiveError("Page number is out of range")
    result = {n: pages[n - 1] for n in numbers}
    if sum(page.size for _, page in result.values()) > 48 * 1024**2:
        raise ImageArchiveError("Selected pages exceed batch size limit")
    return result


def read_archive_pages(path, page_numbers, *, expected_sha256, rights_confirmed=False):
    """Return {page_number: (ImagePage, bytes)} from one digest-bound snapshot."""
    if not isinstance(page_numbers, (list, tuple)) or not 1 <= len(page_numbers) <= 8:
        raise ImageArchiveError("Select one to eight pages")
    numbers = tuple(page_numbers)
    if (any(type(n) is not int or n < 1 for n in numbers)
        or len(set(numbers)) != len(numbers)):
        raise ImageArchiveError("Page number is invalid or duplicated")
    with _snapshot(path, rights_confirmed) as (data, rar):
        if expected_sha256 != hashlib.sha256(data).hexdigest():
            raise ImageArchiveError("Archive no longer matches the reviewed manifest")
        result = {}
        if rar:
            with _Rar(data) as source:
                wanted = _selected(_inventory(source.members()), numbers)
            by_index = {idx: (n, page) for n, (idx, page) in wanted.items()}
            with _Rar(data) as source:
                for i, _, _, _ in source.members():
                    if i in by_index:
                        n, page = by_index[i]
                        result[n] = _verified(page, source.read(page.size))
                    if len(result) == len(wanted):
                        break
                else:
                    raise ImageArchiveError("RAR page missing from snapshot")
        else:
            with _zip(data) as source:
                wanted = _selected(_inventory(_zip_members(source)), numbers)
                for n, (index, page) in wanted.items():
                    with source.open(source.infolist()[index]) as member:
                        result[n] = _verified(page, member.read(page.size + 1))
        return {n: result[n] for n in numbers}


def read_archive_page(path, page_number, *, expected_sha256, rights_confirmed=False):
    return read_archive_pages(path, (page_number,), expected_sha256=expected_sha256,
                              rights_confirmed=rights_confirmed)[page_number]
