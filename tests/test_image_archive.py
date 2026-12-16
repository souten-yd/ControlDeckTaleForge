import base64
from pathlib import Path
import sys
import stat
import struct
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile, ZipInfo
from zlib import crc32

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from backend.image_archive import (ImageArchiveError as Error, inspect_archive as inspect,
                                       read_archive_page as read, read_archive_pages as read_many)
finally:
    sys.path.pop(0)
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMB/6X+mfsAAAAASUVORK5CYII=")


def rar4(name, data, flags=0):
    def block(kind, flags, body):
        head = struct.pack("<BHH", kind, flags, 7 + len(body)) + body
        return struct.pack("<H", crc32(head) & 65535) + head
    metadata = struct.pack("<IIBIIBBHI", len(data), len(data), 3, crc32(data), 0,
                           20, 0x30, len(name), stat.S_IFREG | 0o644)
    return (b"Rar!\x1a\x07\x00" + block(0x73, flags, bytes(6))
            + block(0x74, 0x8000, metadata + name) + data + block(0x7B, 0, b""))

def rar5(name, data, flags=0):
    # https://www.rarlab.com/technote.htm — original synthetic stored fixture.
    def vint(value):
        chunks = bytearray()
        while value > 127:
            chunks.append((value & 127) | 128)
            value >>= 7
        return bytes(chunks + bytes((value,)))

    def block(header):
        contents = vint(len(header)) + header
        return struct.pack("<I", crc32(contents)) + contents

    member = (b"\x02\x02" + vint(len(data)) + b"\x04" + vint(len(data))
              + vint(stat.S_IFREG | 0o644) + struct.pack("<I", crc32(data))
              + b"\x00\x01" + vint(len(name)) + name)
    return (b"Rar!\x1a\x07\x01\x00" + block(b"\x01\x00" + vint(flags))
            + block(member) + data + block(b"\x05\x00\x00"))



class ArchiveTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "book.cbz"

    def zip(self, members):
        with ZipFile(self.path, "w") as f:
            for name, data in members:
                f.writestr(name, data)

    def test_order_and_bound_source(self):
        self.zip([("第10章/1.png", PNG), ("第2章/10.png", PNG), ("第2章/2.PNG", PNG)])
        a = inspect(self.path, rights_confirmed=True)
        self.assertEqual([p.name for p in a.pages], ["第2章/2.PNG", "第2章/10.png", "第10章/1.png"])
        self.assertEqual(read(self.path, 1, expected_sha256=a.sha256, rights_confirmed=True), (a.pages[0], PNG))
        self.assertEqual(list(read_many(self.path, (3, 1), expected_sha256=a.sha256, rights_confirmed=True)), [3, 1])
        self.zip([("a.png", PNG)])
        with self.assertRaisesRegex(Error, "manifest"):
            read(self.path, 1, expected_sha256=a.sha256, rights_confirmed=True)

    def test_reject_bad_members(self):
        link = ZipInfo("link.png")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for evil in ("../bad.png", "/bad.png", "foo\\bad.png", "nested.rar", link, "a.PNG"):
            with self.subTest(evil=evil):
                self.zip([("a.png", PNG), (evil, PNG)])
                with self.assertRaises(Error):
                    inspect(self.path, rights_confirmed=True)

    def test_signature_and_rights(self):
        self.zip([("bad.jpg", PNG)])
        with self.assertRaisesRegex(Error, "rights"):
            inspect(self.path)
        a = inspect(self.path, rights_confirmed=True)
        with self.assertRaisesRegex(Error, "type"):
            read(self.path, 1, expected_sha256=a.sha256, rights_confirmed=True)

    def test_rar_local_stored_png_and_multivolume_denial(self):
        import ctypes
        try:
            ctypes.CDLL("libarchive.so.13")
        except OSError:
            self.skipTest("libarchive unavailable")
        path = self.path.with_suffix(".cbr")
        path.write_bytes(rar4(b"one.png", PNG))
        a = inspect(path, rights_confirmed=True)
        self.assertEqual(read(path, 1, expected_sha256=a.sha256, rights_confirmed=True), (a.pages[0], PNG))
        path.write_bytes(rar4(b"one.png", PNG, flags=1))
        with self.assertRaisesRegex(Error, "multi-volume"):
            inspect(path, rights_confirmed=True)
