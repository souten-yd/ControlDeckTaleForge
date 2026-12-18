/** backend/novel_import.py の EPUB 取り込みを移したもの（ブラウザの中だけで展開する）。
 *  ZIP は自前で読み、圧縮は DecompressionStream("deflate-raw") で解く。外部の部品は使わない。 */
import { detect, tile } from "./chapters";
import { ImportFailure, type Chapter, type Heading, type Ruby } from "./types";

const MAX_TEXT = 8 * 1024 ** 2;
const MAX_MEMBER = 2 * 1024 ** 2;
const MAX_SPINE = 2000;
const BLOCK = new Set("p div h1 h2 h3 h4 h5 h6 li blockquote section article tr dt dd pre".split(" "));
const SKIP = new Set("script style rt rp svg math noscript iframe template head".split(" "));
const HEADINGS: Record<string, number> = { h1: 1, h2: 2, h3: 3 };
const WIDE = /[ᄀ-ᅟ⺀-꓏가-힣豈-﫿︰-﹏＀-｠￠-￦\uD840-𯰀-\uDFFF]/;
const fail = (): never => { throw new ImportFailure("import_failed"); };

interface Entry { method: number; compressed: number; size: number; offset: number; flags: number }

function readDirectory(bytes: Uint8Array): Map<string, Entry> {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let eocd = -1;
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 22 - 65535); i -= 1) {
    if (view.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) fail();
  const count = view.getUint16(eocd + 10, true);
  let at = view.getUint32(eocd + 16, true);
  if (count > 4096) fail();
  const entries = new Map<string, Entry>();
  const utf8 = new TextDecoder("utf-8");
  for (let n = 0; n < count; n += 1) {
    if (at + 46 > bytes.length || view.getUint32(at, true) !== 0x02014b50) fail();
    const flags = view.getUint16(at + 8, true);
    const nameLength = view.getUint16(at + 28, true);
    const name = utf8.decode(bytes.subarray(at + 46, at + 46 + nameLength));
    const entry: Entry = {
      flags, method: view.getUint16(at + 10, true), compressed: view.getUint32(at + 20, true),
      size: view.getUint32(at + 24, true), offset: view.getUint32(at + 42, true),
    };
    if (entries.has(name) || flags & 0x41 || (entry.method !== 0 && entry.method !== 8)) fail();
    if (name.includes("\\") || name.includes(":") || name.split("/").some((p) => p === "." || p === "..")) fail();
    entries.set(name, entry);
    at += 46 + nameLength + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
  }
  return entries;
}

async function inflate(data: Uint8Array, limit: number): Promise<Uint8Array> {
  if (typeof DecompressionStream === "undefined") throw new ImportFailure("epub_unsupported_browser");
  const stream = new Blob([data as BlobPart]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.length;
    if (total > limit) { void reader.cancel(); fail(); }
    chunks.push(value);
  }
  const out = new Uint8Array(total);
  let pos = 0;
  for (const chunk of chunks) { out.set(chunk, pos); pos += chunk.length; }
  return out;
}

function resolvePath(baseFile: string, href: string): string {
  if (/^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith("//") || href.includes("?")) fail();
  const parts = baseFile.split("/").slice(0, -1);
  for (const part of decodeURIComponent(href.split("#")[0]).split("/")) {
    if (part === "" || part === ".") continue;
    if (part === "..") { if (!parts.length) fail(); parts.pop(); } else parts.push(part);
  }
  return parts.join("/");
}

function parseXml(data: Uint8Array): Document {
  let value = data[0] === 0xff || data[0] === 0xfe ? new TextDecoder("utf-16").decode(data) : new TextDecoder("utf-8").decode(data);
  if (value.includes("\u0000") || /<!\s*ENTITY/i.test(value)) fail();
  const doctype = /<!DOCTYPE[^>[]*(\[)?[^>]*>/i.exec(value);
  if (doctype) {
    if (doctype[1]) fail();
    value = value.slice(0, doctype.index) + value.slice(doctype.index + doctype[0].length);
  }
  // 名前つきの文字参照（&nbsp; など）は XML に無いので、先に文字へ直す。
  const holder = document.createElement("textarea");
  value = value.replace(/&([A-Za-z][A-Za-z0-9]*);/g, (all, name: string) => {
    if (["amp", "lt", "gt", "quot", "apos"].includes(name)) return all;
    holder.innerHTML = all;
    const decoded = holder.value;
    return decoded === all ? all : `&#${decoded.codePointAt(0)};`;
  });
  const doc = new DOMParser().parseFromString(value, "application/xml");
  if (doc.getElementsByTagName("parsererror").length) fail();
  return doc;
}

class Builder {
  chars: string[] = [];
  ruby: Ruby[] = [];
  private pendingSpace = false;
  get length(): number { return this.chars.length; }
  text(s: string): void {
    for (const ch of s.split("")) {
      if (" \t\r\n\f".includes(ch)) { this.pendingSpace = true; continue; }
      const last = this.chars[this.chars.length - 1];
      if (this.pendingSpace && this.chars.length && last !== "\n" && !(WIDE.test(last) && WIDE.test(ch))) this.chars.push(" ");
      this.pendingSpace = false;
      this.chars.push(ch);
    }
  }
  brk(n = 1): void {
    this.pendingSpace = false;
    if (!this.chars.length) return;
    while (this.chars.length && this.chars[this.chars.length - 1] === " ") this.chars.pop();
    let have = 0;
    while (have < this.chars.length && this.chars[this.chars.length - 1 - have] === "\n") have += 1;
    if (have < n) for (let i = 0; i < Math.min(n, 2) - have; i += 1) this.chars.push("\n");
  }
}

const tailOf = (el: Element): string => {
  let out = "";
  for (let node = el.nextSibling; node && node.nodeType !== 1; node = node.nextSibling) if (node.nodeType === 3 || node.nodeType === 4) out += node.nodeValue ?? "";
  return out;
};
const leadOf = (el: Element): string => {
  let out = "";
  for (let node = el.firstChild; node && node.nodeType !== 1; node = node.nextSibling) if (node.nodeType === 3 || node.nodeType === 4) out += node.nodeValue ?? "";
  return out;
};

function rubyPairs(el: Element): [string, string][] {
  const rbs: string[] = [], rts: string[] = [], loose: string[] = [];
  for (const c of Array.from(el.children)) {
    const tag = c.localName;
    if (tag === "rt") rts.push(c.textContent ?? "");
    else if (tag === "rb") rbs.push((c.textContent ?? "") + tailOf(c));
    else if (tag !== "rp") loose.push((c.textContent ?? "") + tailOf(c));
  }
  const lead = leadOf(el);
  if (rbs.length && rbs.length === rts.length && !loose.length && !lead.trim()) return rbs.map((rb, i) => [rb, rts[i]]);
  return [[lead + rbs.join("") + loose.join(""), rts.join("")]];
}

function walk(el: Element, builder: Builder, headings: Heading[], root = true): void {
  const tag = el.localName;
  const xhtml = !el.namespaceURI || el.namespaceURI === "http://www.w3.org/1999/xhtml";
  if (!xhtml || SKIP.has(tag) || el.hasAttribute("hidden")) { if (!root) builder.text(tailOf(el)); return; }
  if (tag === "ruby") {
    for (const [base, reading] of rubyPairs(el)) {
      const start = builder.length;
      builder.text(base);
      if (reading && builder.length > start) builder.ruby.push({ surface: base, reading, start, end: builder.length });
    }
    builder.text(tailOf(el));
    return;
  }
  if (tag === "br") builder.brk(1);
  else if (tag === "hr") builder.brk(2);
  else if (BLOCK.has(tag)) builder.brk(1);
  if (tag in HEADINGS) headings.push({ level: HEADINGS[tag], start: builder.length, end: builder.length });
  const mine = tag in HEADINGS ? headings[headings.length - 1] : null;
  builder.text(leadOf(el));
  for (const child of Array.from(el.children)) walk(child, builder, headings, false);
  if (BLOCK.has(tag)) builder.brk(1);
  if (mine) mine.end = builder.length;
  if (!root) builder.text(tailOf(el));
}

const squash = (value: string): string => value.split(/\s+/).filter(Boolean).join(" ");

function navTitles(read: (name: string) => Uint8Array, opfPath: string, manifest: Map<string, Element>): Map<string, string> {
  const titles = new Map<string, string>();
  try {
    const items = [...manifest.values()];
    const nav = items.find((i) => (i.getAttribute("properties") || "").split(/\s+/).includes("nav"));
    const ncx = items.find((i) => i.getAttribute("media-type") === "application/x-dtbncx+xml");
    if (nav) {
      const path = resolvePath(opfPath, nav.getAttribute("href") || "");
      for (const el of Array.from(parseXml(read(path)).getElementsByTagNameNS("*", "nav"))) {
        if (!(el.getAttributeNS("http://www.idpf.org/2007/ops", "type") || "").includes("toc")) continue;
        for (const a of Array.from(el.getElementsByTagNameNS("*", "a"))) {
          const href = a.getAttribute("href");
          if (!href) continue;
          const target = href.split("#")[0];
          const key = target ? resolvePath(path, target) : path;
          if (!titles.has(key)) titles.set(key, squash(a.textContent ?? ""));
        }
      }
    } else if (ncx) {
      const path = resolvePath(opfPath, ncx.getAttribute("href") || "");
      for (const point of Array.from(parseXml(read(path)).getElementsByTagNameNS("*", "navPoint"))) {
        const label = point.getElementsByTagNameNS("*", "text")[0];
        const content = Array.from(point.children).find((c) => c.localName === "content");
        const src = (content?.getAttribute("src") || "").split("#")[0];
        if (label && src) { const key = resolvePath(path, src); if (!titles.has(key)) titles.set(key, squash(label.textContent ?? "")); }
      }
    }
  } catch { return new Map(); }
  return titles;
}

export async function importEpub(bytes: Uint8Array): Promise<{ text: string; ruby: Ruby[]; chapters: Chapter[]; needsReview: boolean }> {
  const entries = readDirectory(bytes);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let remaining = MAX_TEXT;
  const cache = new Map<string, Uint8Array>();
  const load = async (name: string): Promise<void> => {
    const entry = entries.get(name) ?? fail();
    if (cache.has(name)) return;
    if (entry.size <= 0 || entry.size > Math.min(MAX_MEMBER, remaining)) fail();
    if (view.getUint32(entry.offset, true) !== 0x04034b50) fail();
    const start = entry.offset + 30 + view.getUint16(entry.offset + 26, true) + view.getUint16(entry.offset + 28, true);
    const raw = bytes.subarray(start, start + entry.compressed);
    const data = entry.method === 0 ? raw : await inflate(raw, entry.size);
    if (data.length !== entry.size) fail();
    remaining -= data.length;
    cache.set(name, data);
  };
  const read = (name: string): Uint8Array => cache.get(name) ?? fail();

  if (entries.has("META-INF/encryption.xml")) fail();
  await load("mimetype");
  if (new TextDecoder().decode(read("mimetype")).trim() !== "application/epub+zip") fail();
  await load("META-INF/container.xml");
  const roots = parseXml(read("META-INF/container.xml")).getElementsByTagNameNS("urn:oasis:names:tc:opendocument:xmlns:container", "rootfile");
  if (roots.length !== 1) fail();
  const opfPath = roots[0].getAttribute("full-path") || fail();
  await load(opfPath);
  const pkg = parseXml(read(opfPath));
  const OPF = "http://www.idpf.org/2007/opf";
  const manifest = new Map<string, Element>();
  for (const item of Array.from(pkg.getElementsByTagNameNS(OPF, "item"))) {
    const id = item.getAttribute("id") || fail();
    if (manifest.has(id)) fail();
    manifest.set(id, item);
  }
  const spine = Array.from(pkg.getElementsByTagNameNS(OPF, "itemref")).filter((r) => r.getAttribute("linear") !== "no");
  if (spine.length < 1 || spine.length > MAX_SPINE) fail();
  // 目次の文書と本文を先にすべて解いておく（以降の読み取りは同期）。
  const wanted: string[] = [];
  for (const item of manifest.values()) {
    const type = item.getAttribute("media-type");
    const isNav = (item.getAttribute("properties") || "").split(/\s+/).includes("nav") || type === "application/x-dtbncx+xml";
    const inSpine = spine.some((r) => r.getAttribute("idref") === item.getAttribute("id")) && type === "application/xhtml+xml";
    if (isNav || inSpine) wanted.push(resolvePath(opfPath, item.getAttribute("href") || ""));
  }
  for (const name of wanted) if (entries.has(name)) await load(name);
  const titles = navTitles(read, opfPath, manifest);

  const builder = new Builder();
  const headings: Heading[] = [];
  const docs: [string, number, number][] = [];
  const used = new Set<string>();
  for (const ref of spine) {
    const item = manifest.get(ref.getAttribute("idref") || "") ?? fail();
    if (item.getAttribute("media-type") !== "application/xhtml+xml") continue;
    const path = resolvePath(opfPath, item.getAttribute("href") || "");
    if (used.has(path)) fail();
    used.add(path);
    const root = parseXml(read(path)).documentElement;
    const body = Array.from(root.children).find((c) => c.localName === "body") ?? fail();
    builder.brk(2);
    const start = builder.length;
    walk(body, builder, headings);
    builder.brk(1);
    if (builder.length > start) docs.push([path, start, builder.length]);
    if (builder.length > MAX_TEXT) fail();
  }
  const text = builder.chars.join("");
  const inNav = docs.filter((d) => titles.has(d[0]));
  if (inNav.length) return { text, ruby: builder.ruby, chapters: tile(text, inNav.map((d) => d[1]), inNav.map((d) => titles.get(d[0])), "epub_nav"), needsReview: false };
  if (docs.length >= 2) {
    const names = docs.map(([, s, e]) => {
      const first = headings.find((h) => s <= h.start && h.start < e && h.end > h.start);
      return first ? squash(text.slice(first.start, first.end)) : null;
    });
    return { text, ruby: builder.ruby, chapters: tile(text, docs.map((d) => d[1]), names, "epub_spine"), needsReview: false };
  }
  const hs = headings.filter((h) => h.end > h.start).map((h) => ({ ...h, title: squash(text.slice(h.start, h.end)) }));
  let levels: Heading[] = [];
  for (const level of [1, 2, 3]) {
    const same = hs.filter((h) => h.level === level);
    if (same.length >= 2) { levels = same.map((h) => ({ ...h, level: 2 })); break; }
  }
  const [chapters, needsReview] = detect(text, levels);
  return { text, ruby: builder.ruby, chapters, needsReview };
}
