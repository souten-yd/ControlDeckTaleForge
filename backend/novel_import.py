"""Local novel text intake; no filesystem extraction or network access."""
from contextlib import contextmanager
import hashlib
import io
import os
from pathlib import PurePosixPath
import re
import stat
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
import zipfile

if __package__:
    from .extract import ExtractionError, MAX_PDF, MAX_PAGES, MAX_TEXT, source_chunks
else:
    from extract import ExtractionError, MAX_PDF, MAX_PAGES, MAX_TEXT, source_chunks

BLOCK = frozenset("p div h1 h2 h3 h4 h5 h6 li blockquote section article tr hr".split())
SKIP = frozenset("script style rt rp svg math noscript iframe template".split())
CONTAINER = "{urn:oasis:names:tc:opendocument:xmlns:container}"
OPF = "{http://www.idpf.org/2007/opf}"
HTML = "{http://www.w3.org/1999/xhtml}"


def fail():
    raise ExtractionError("Unsupported, unsafe or oversized novel document")


def source_bytes(source):
    if not source.is_absolute():
        raise ExtractionError("Specify an absolute input path")
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as inp:
            st = os.fstat(inp.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_PDF:
                fail()
            content = inp.read(MAX_PDF + 1)
    except OSError:
        fail()
    if len(content) > MAX_PDF:
        fail()
    return content


def safe_member(name):
    if not name or any(x in name for x in ("\\", ":", "\x00")):
        fail()
    if any(x in ("", ".", "..") for x in name.split("/")):
        fail()
    return name


def href_path(opf_name, href):
    parts = urlsplit(href)
    if parts.scheme or parts.netloc or parts.query or parts.fragment:
        fail()
    name = safe_member(unquote(parts.path, encoding="utf-8", errors="strict"))
    parent = PurePosixPath(opf_name).parent
    return safe_member(str(parent / name))


def xml(data):
    # Decode before checking to avoid a UTF-16 or legacy-encoding DTD bypass.
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        value = data.decode("utf-16")
    else:
        value = data.decode("utf-8-sig")
    if "\x00" in value or re.search(r"<!\s*(DOCTYPE|ENTITY)\b", value, re.I):
        fail()
    return ET.fromstring(value)


def chapter_text(body):
    out = []
    # Iterative traversal avoids recursion on unusually deep source markup.
    stack = [(body, False)]
    while stack:
        element, closing = stack.pop()
        tag = element.tag.removeprefix(HTML)
        if closing:
            if tag in BLOCK:
                out.append("\n")
            if element is not body:
                out.append(re.sub(r"[ \t\r\n]+", " ", element.tail or ""))
        elif not element.tag.startswith(HTML) or tag in SKIP or "hidden" in element.attrib:
            out.append(re.sub(r"[ \t\r\n]+", " ", element.tail or ""))
        else:
            if tag in BLOCK or tag == "br":
                out.append("\n")
            out.append(re.sub(r"[ \t\r\n]+", " ", element.text or ""))
            stack.append((element, True))
            stack.extend((child, False) for child in reversed(element))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" *\n *", "\n", "".join(out))).strip()


@contextmanager
def zip_reader(content):
    with zipfile.ZipFile(io.BytesIO(content)) as bundle:
        entries = bundle.infolist()
        if len(entries) > 4096 or sum(x.file_size for x in entries) > 256 * 1024**2:
            fail()
        seen = set()
        for entry in entries:
            name = safe_member(entry.orig_filename.rstrip("/") if entry.is_dir() else entry.orig_filename)
            file_type = stat.S_IFMT(entry.external_attr >> 16)
            if (name in seen or entry.flag_bits & 1
                    or file_type not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                fail()
            seen.add(name)
        remaining = MAX_TEXT

        def read(name):
            nonlocal remaining
            item = bundle.getinfo(name)
            if item.is_dir() or not 0 < item.file_size <= min(2 * 1024**2, remaining):
                fail()
            with bundle.open(item) as source:
                result = source.read(item.file_size + 1)
            if len(result) != item.file_size:
                fail()
            remaining -= len(result)
            return result

        yield read, seen


def epub_text(content):
    with zip_reader(content) as (read, seen):
        if "META-INF/encryption.xml" in seen:
            fail()
        if read("mimetype") != b"application/epub+zip":
            fail()
        root = xml(read("META-INF/container.xml"))
        roots = root.findall(f"{CONTAINER}rootfiles/{CONTAINER}rootfile")
        if len(roots) != 1:
            fail()
        opf_path = safe_member(roots[0].attrib["full-path"])
        package = xml(read(opf_path))
        if package.tag != OPF + "package":
            fail()
        manifest = {}
        for item in package.findall(f"{OPF}manifest/{OPF}item"):
            ident = item.attrib["id"]
            if ident in manifest:
                fail()
            manifest[ident] = item
        spine = package.findall(f"{OPF}spine/{OPF}itemref")
        if not 1 <= len(spine) <= MAX_PAGES:
            fail()
        used = set()
        for ref in spine:
            if ref.get("linear") == "no":
                continue
            item = manifest[ref.attrib["idref"]]
            if item.get("media-type") != "application/xhtml+xml":
                fail()
            path = href_path(opf_path, item.attrib["href"])
            if path in used:
                fail()
            used.add(path)
            body = xml(read(path)).find(HTML + "body")
            if body is None:
                fail()
            yield chapter_text(body), "epub_spine"


def docx_text(content):
    types_ns = "{http://schemas.openxmlformats.org/package/2006/content-types}"
    word = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    rel_type = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
    with zip_reader(content) as (read, seen):
        if any(name.casefold().endswith("vbaproject.bin") for name in seen):
            fail()
        types = xml(read("[Content_Types].xml"))
        if types.tag != types_ns + "Types":
            fail()
        declarations = [item.get("ContentType") for item in types.findall(types_ns + "Override")
                        if item.get("PartName") == "/word/document.xml"]
        if declarations != ["application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"]:
            fail()
        rels = xml(read("_rels/.rels"))
        if rels.tag != rel_ns + "Relationships":
            fail()
        docs = [rel for rel in rels.findall(rel_ns + "Relationship") if rel.get("Type") == rel_type]
        if len(docs) != 1 or docs[0].get("TargetMode", "Internal") != "Internal" or docs[0].get("Target") not in (
                "word/document.xml", "/word/document.xml"):
            fail()
        tree = xml(read("word/document.xml"))
    if tree.tag != word + "document":
        fail()
    body = tree.find(word + "body")
    if body is None:
        fail()

    out = []
    stack = [(body, False)]
    skip = {word + name for name in ("del", "moveFrom", "drawing", "pict", "rubyPr", "rt", "object")}
    supported_structure = {word + name for name in (
        "body", "p", "r", "tbl", "tr", "tc", "hyperlink", "ins", "moveTo", "ruby", "rubyBase",
        "sdt", "sdtContent", "smartTag")}
    while stack:
        node, closing = stack.pop()
        if node.tag in skip:
            continue
        if node.tag == word + "altChunk" or node.tag.endswith("}AlternateContent"):
            fail()
        if closing:
            if node.tag == word + "p":
                out.append("\n")
        elif node.tag == word + "t":
            out.append(node.text or "")
        elif node.tag == word + "tab":
            out.append("\t")
        elif node.tag in (word + "br", word + "cr"):
            out.append("\n")
        elif node.tag in supported_structure:
            stack.append((node, True))
            stack.extend((child, False) for child in reversed(node))
    yield "".join(out), "docx_body"


def plain_text(content):
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        value = content.decode("utf-16")
    else:
        try:
            value = content.decode("utf-8-sig" if content.startswith(b"\xef\xbb\xbf") else "utf-8")
        except UnicodeDecodeError:
            if content.startswith(b"\xef\xbb\xbf"):
                raise
            value = content.decode("cp932")
    if any(ord(char) < 32 and char not in "\n\r\t\f" for char in value):
        fail()
    yield value, "plain_text"


def extract_novel(source, *, rights_confirmed, chunk_chars=None):
    if rights_confirmed is not True:
        raise ExtractionError("Confirm the right to use this source")
    if chunk_chars is not None and (type(chunk_chars) is not int or not 64 <= chunk_chars <= 4000):
        raise ExtractionError("Chunk limit must be between 64 and 4000 code points")
    reader = {".txt": plain_text, ".epub": epub_text, ".docx": docx_text}.get(source.suffix.lower())
    if reader is None:
        fail()
    content = source_bytes(source)
    if len(content) > MAX_TEXT and reader is plain_text:
        fail()
    try:
        pages = [{"page": index, "offset_start": 0, "offset_end": len(value),
                  "text": value, "method": method,
                  "review": "check_reading_order" if value.strip() else "needs_review"}
                 for index, (value, method) in enumerate(reader(content), 1)]
    except (KeyError, ValueError, ET.ParseError, zipfile.BadZipFile, OSError, RuntimeError,
            NotImplementedError, EOFError):
        fail()
    if not any(page["text"].strip() for page in pages):
        fail()
    result = {"schema": 1, "classification": "local_only", "rights": "user_attested",
              "source_sha256": hashlib.sha256(content).hexdigest(), "pages": pages}
    if chunk_chars is not None:
        result["chunking"] = {"offset_unit": "unicode_code_point", "max_chars": chunk_chars,
                              "source": "embedded_text", "chunks": list(source_chunks(pages, chunk_chars))}
    return result
