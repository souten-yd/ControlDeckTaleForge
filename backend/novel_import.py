"""Local novel import: TXT (Aozora notation) and reflowable EPUB -> continuous text + ruby + chapters.

Result (schema 2): text is one string with no reading marks; `ruby` holds (surface, reading, start,
end) into it; `chapters` tile it; `reading_entries` is the per-work reading dictionary to hand to
SonicForge. No network, no shell, no extraction to disk.
"""
from contextlib import contextmanager
import hashlib
import html.entities
import os
from pathlib import Path, PurePosixPath
import re
import stat
import unicodedata
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
import zipfile
import zlib

from . import chapters as chapter_mod
from .ruby import Parsed, parse_aozora, reading_entries
from .zip_bounds import bounded_zip

MAX_BYTES = 100 * 1024**2
MAX_TEXT = 8 * 1024**2          # total decoded text / zip members read
MAX_MEMBER = 2 * 1024**2
MAX_SPINE = 2000
CONTAINER = "{urn:oasis:names:tc:opendocument:xmlns:container}"
OPF = "{http://www.idpf.org/2007/opf}"
XHTML = "http://www.w3.org/1999/xhtml"
BLOCK = frozenset("p div h1 h2 h3 h4 h5 h6 li blockquote section article tr dt dd pre".split())
SKIP = frozenset("script style rt rp svg math noscript iframe template head".split())
HEADINGS = {"h1": 1, "h2": 2, "h3": 3}


class ImportError_(Exception):
    pass


def fail(msg="Unsupported, unsafe or oversized novel document"):
    raise ImportError_(msg)


def read_source(path):
    if not path.is_absolute():
        fail("Specify an absolute input path")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_BYTES:
                fail()
            data = f.read(MAX_BYTES + 1)
    except OSError:
        fail()
    if len(data) > MAX_BYTES:
        fail()
    return data


# ---------------------------------------------------------------- TXT

def decode_text(data):
    """UTF-8 (with/without BOM) and UTF-16 with BOM, else cp932 (Shift_JIS family). Strict."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp932"), "cp932"


def import_txt(data):
    try:
        raw, encoding = decode_text(data)
    except UnicodeDecodeError:
        fail("Unknown text encoding (expected UTF-8, UTF-16 with BOM, or Shift_JIS/cp932)")
    if len(raw) > MAX_TEXT or any(ord(c) < 32 and c not in "\n\r\t\f" for c in raw):
        fail()
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    parsed = parse_aozora(raw)
    return parsed, encoding, None


# ---------------------------------------------------------------- EPUB

def safe_member(name):
    if not name or any(x in name for x in ("\\", ":", "\x00")) or any(p in ("", ".", "..") for p in name.split("/")):
        fail()
    return name


def resolve(base_file, href):
    parts = urlsplit(href)
    if parts.scheme or parts.netloc or parts.query:
        fail()
    name = safe_member(unquote(parts.path, encoding="utf-8", errors="strict"))
    return safe_member(str(PurePosixPath(base_file).parent / name))


def parse_xml(data):
    value = data.decode("utf-16") if data.startswith((b"\xff\xfe", b"\xfe\xff")) else data.decode("utf-8-sig")
    if "\x00" in value or re.search(r"<!\s*ENTITY", value, re.I):
        fail()
    # A plain DOCTYPE (EPUB 2 XHTML) is dropped; one with an internal subset is refused.
    m = re.search(r"<!DOCTYPE[^>\[]*(\[)?[^>]*>", value, re.I)
    if m:
        if m.group(1):
            fail()
        value = value[:m.start()] + value[m.end():]
    value = re.sub(r"&([A-Za-z][A-Za-z0-9]*);",
                   lambda mm: mm.group(0) if mm.group(1) in ("amp", "lt", "gt", "quot", "apos")
                   else (f"&#{html.entities.name2codepoint[mm.group(1)]};"
                         if mm.group(1) in html.entities.name2codepoint else mm.group(0)), value)
    return ET.fromstring(value)


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


class Builder:
    """Accumulates continuous text with HTML-like whitespace rules; offsets stay exact."""

    def __init__(self):
        self.chars = []
        self.pending_space = False

    def __len__(self):
        return len(self.chars)

    def text(self, s):
        for ch in s:
            if ch in " \t\r\n\f":
                self.pending_space = True
                continue
            if self.pending_space and self.chars and self.chars[-1] != "\n":
                if not (wide(self.chars[-1]) and wide(ch)):  # no space between two Japanese chars
                    self.chars.append(" ")
            self.pending_space = False
            self.chars.append(ch)

    def brk(self, n=1):
        """Ensure the text ends with at least n newlines (never more than 2)."""
        self.pending_space = False
        if not self.chars:
            return
        while self.chars and self.chars[-1] == " ":
            self.chars.pop()
        have = 0
        while have < len(self.chars) and self.chars[-1 - have] == "\n":
            have += 1
        self.chars.extend("\n" * (min(n, 2) - have) if have < n else "")

    def value(self):
        return "".join(self.chars)


def wide(ch):
    return unicodedata.east_asian_width(ch) in ("W", "F")


def ruby_pairs(el):
    """(base, reading) pairs of one <ruby>; pairs rb/rt one-to-one when the counts agree."""
    rbs, rts = [], []
    loose = []
    for c in el:
        t = local(c.tag)
        if t == "rt":
            rts.append("".join(c.itertext()))
        elif t == "rb":
            rbs.append("".join(c.itertext()) + (c.tail or ""))
        elif t == "rp":
            continue
        else:
            loose.append("".join(c.itertext()) + (c.tail or ""))
    if rbs and len(rbs) == len(rts) and not loose and not (el.text or "").strip():
        return list(zip(rbs, rts))
    base = (el.text or "") + "".join(rbs) + "".join(loose)
    return [(base, "".join(rts))]


def walk(body, builder, headings):
    """Document order walk; returns nothing, writes text/ruby/headings through builder.ruby list."""
    stack = [(body, False)]
    while stack:
        el, closing = stack.pop()
        tag = local(el.tag)
        ns = el.tag[1:].split("}")[0] if el.tag.startswith("{") else XHTML
        if closing:
            if tag in BLOCK:
                builder.brk(1)
            if tag in HEADINGS:
                headings[-1]["end"] = len(builder)
            if el is not body:
                builder.text(el.tail or "")
            continue
        if ns != XHTML or tag in SKIP or "hidden" in el.attrib:
            builder.text(el.tail or "")
            continue
        if tag == "ruby":
            for base, reading in ruby_pairs(el):
                start = len(builder)
                builder.text(base)
                if reading and len(builder) > start:
                    builder.ruby.append({"surface": base, "reading": reading, "start": start, "end": len(builder)})
            builder.text(el.tail or "")
            continue
        if tag == "br":
            builder.brk(1)
        elif tag == "hr":
            builder.brk(2)
        elif tag in BLOCK:
            builder.brk(1)
        if tag in HEADINGS:
            headings.append({"level": HEADINGS[tag], "start": len(builder), "end": len(builder)})
        builder.text(el.text or "")
        stack.append((el, True))
        stack.extend((c, False) for c in reversed(el))


def nav_titles(read, opf_path, manifest):
    """href(path) -> title from the EPUB 3 nav document or the EPUB 2 NCX; {} if neither."""
    titles = {}
    nav = [i for i in manifest.values() if "nav" in (i.get("properties") or "").split()]
    ncx = [i for i in manifest.values() if i.get("media-type") == "application/x-dtbncx+xml"]
    try:
        if nav:
            path = resolve(opf_path, nav[0].attrib["href"])
            root = parse_xml(read(path))
            for navel in root.iter():
                if local(navel.tag) == "nav" and "toc" in (navel.attrib.get("{http://www.idpf.org/2007/ops}type") or ""):
                    for a in navel.iter():
                        if local(a.tag) == "a" and a.get("href"):
                            target = a.attrib["href"].split("#")[0]
                            titles.setdefault(resolve(path, target) if target else path,
                                              " ".join("".join(a.itertext()).split()))
        elif ncx:
            path = resolve(opf_path, ncx[0].attrib["href"])
            root = parse_xml(read(path))
            for point in root.iter():
                if local(point.tag) == "navPoint":
                    label = next((t for t in point.iter() if local(t.tag) == "text"), None)
                    content = next((c for c in point if local(c.tag) == "content"), None)
                    if label is not None and content is not None and content.get("src", "").split("#")[0]:
                        titles.setdefault(resolve(path, content.attrib["src"].split("#")[0]),
                                          " ".join("".join(label.itertext()).split()))
    except (KeyError, ET.ParseError):
        return {}
    return titles


@contextmanager
def zip_reader(content):
    with bounded_zip(content, 4096) as bundle:
        entries = bundle.infolist()
        if sum(x.file_size for x in entries) > 256 * 1024**2:
            fail()
        seen = set()
        for e in entries:
            name = safe_member(e.orig_filename.rstrip("/") if e.is_dir() else e.orig_filename)
            kind = stat.S_IFMT(e.external_attr >> 16)
            if (name in seen or e.flag_bits & 0x41 or e.volume
                    or kind not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or e.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                fail()
            seen.add(name)
        remaining = MAX_TEXT

        def read(name):
            nonlocal remaining
            item = bundle.getinfo(name)
            if item.is_dir() or not 0 < item.file_size <= min(MAX_MEMBER, remaining):
                fail()
            with bundle.open(item) as src:
                data = src.read(item.file_size + 1)
            if len(data) != item.file_size:
                fail()
            remaining -= len(data)
            return data

        yield read, seen


def import_epub(data):
    with zip_reader(data) as (read, seen):
        if "META-INF/encryption.xml" in seen or read("mimetype").strip() != b"application/epub+zip":
            fail()
        roots = parse_xml(read("META-INF/container.xml")).findall(f"{CONTAINER}rootfiles/{CONTAINER}rootfile")
        if len(roots) != 1:
            fail()
        opf_path = safe_member(roots[0].attrib["full-path"])
        package = parse_xml(read(opf_path))
        if package.tag != OPF + "package":
            fail()
        manifest = {}
        for item in package.findall(f"{OPF}manifest/{OPF}item"):
            if item.attrib["id"] in manifest:
                fail()
            manifest[item.attrib["id"]] = item
        spine = [r for r in package.findall(f"{OPF}spine/{OPF}itemref") if r.get("linear") != "no"]
        if not 1 <= len(spine) <= MAX_SPINE:
            fail()
        titles = nav_titles(read, opf_path, manifest)

        builder = Builder()
        builder.ruby = []
        headings = []
        docs = []  # (path, start, end)
        used = set()
        for ref in spine:
            item = manifest[ref.attrib["idref"]]
            if item.get("media-type") != "application/xhtml+xml":
                continue  # images, SVG covers: not text
            path = resolve(opf_path, item.attrib["href"])
            if path in used:
                fail()
            used.add(path)
            root = parse_xml(read(path))
            body = next((c for c in root if local(c.tag) == "body"), None)
            if body is None:
                fail()
            builder.brk(2)
            start = len(builder)
            walk(body, builder, headings)
            builder.brk(1)
            if len(builder) > start:
                docs.append((path, start, len(builder)))
            if len(builder) > MAX_TEXT:
                fail()
    text = builder.value()
    # trailing newline normalisation keeps offsets: only strip leading blank at 0 (none emitted by brk)
    return build_epub_result(text, builder.ruby, headings, docs, titles)


def build_epub_result(text, ruby, headings, docs, titles):
    warnings = []
    in_nav = [d for d in docs if d[0] in titles]
    if in_nav:
        starts = [d[1] for d in in_nav]
        chapters = chapter_mod.tile(text, starts, [titles[d[0]] for d in in_nav], "epub_nav")
        needs_review = False
    elif len(docs) >= 2:
        names = []
        for path, s, e in docs:
            first = next((h for h in headings if s <= h["start"] < e and h["end"] > h["start"]), None)
            names.append(" ".join(text[first["start"]:first["end"]].split()) if first else None)
        chapters = chapter_mod.tile(text, [d[1] for d in docs], names, "epub_spine")
        needs_review = False
    else:
        hs = [{**h, "title": " ".join(text[h["start"]:h["end"]].split())} for h in headings if h["end"] > h["start"]]
        chapters, needs_review = chapter_mod.detect(text, hs and _as_levels(hs))
    return Parsed(text=text, ruby=ruby, warnings=warnings), chapters, needs_review


def _as_levels(hs):
    """h1 is usually the book title; chapters are the shallowest *repeated* level."""
    for level in (1, 2, 3):
        same = [h for h in hs if h["level"] == level]
        if len(same) >= 2:
            return [{**h, "level": 2} for h in same]
    return []


# ---------------------------------------------------------------- entry points

def import_bytes(data, suffix):
    suffix = suffix.lower()
    if suffix == ".txt":
        parsed, encoding, chapters = import_txt(data)
    elif suffix == ".epub":
        try:
            parsed, chapters, needs_review = import_epub(data)
        except (KeyError, ValueError, ET.ParseError, zipfile.BadZipFile, OSError, RuntimeError,
                NotImplementedError, EOFError, zlib.error):
            fail()
        encoding = "epub"
    else:
        fail("Unsupported format (TXT and EPUB only)")
    if suffix == ".txt":
        chapters, needs_review = chapter_mod.detect(parsed.text, parsed.headings)
    if not parsed.text.strip():
        fail("No text found")
    return {
        "schema": 2,
        "classification": "local_only",
        "rights": "user_attested",
        "source_sha256": hashlib.sha256(data).hexdigest(),
        "format": suffix[1:],
        "encoding": encoding,
        "text": parsed.text,
        "ruby": parsed.ruby,
        "reading_entries": reading_entries(parsed.ruby),
        "chapters": chapters,
        "chapters_need_review": needs_review,
        "annotations": parsed.annotations,
        "colophon": parsed.colophon,
        "warnings": parsed.warnings,
    }


def import_novel(path, *, rights_confirmed):
    if rights_confirmed is not True:
        fail("Confirm the right to use this source")
    path = Path(path)
    return import_bytes(read_source(path), path.suffix)


def summary(result):
    """Everything except the body, for the CLI and the confirmation screen."""
    out = {k: v for k, v in result.items() if k not in ("text", "ruby", "annotations", "colophon")}
    out["chars"] = len(result["text"])
    out["ruby_count"] = len(result["ruby"])
    out["reading_entries"] = result["reading_entries"][:20]
    out["chapters"] = [{**c, "chars": c["end"] - c["start"]} for c in result["chapters"]]
    out["colophon_chars"] = len(result["colophon"])
    out["annotation_count"] = len(result["annotations"])
    return out
