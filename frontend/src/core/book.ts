/** 取り込みの入口と「要対応」の印（backend/novel_import.py の import_bytes・backend/workspace.py と同じ規則）。 */
import { parseAozora, readingEntries } from "./aozora";
import { detect } from "./chapters";
import { importEpub } from "./epub";
import { ImportFailure, type Book, type Chapter } from "./types";

export const MAX_BYTES = 100 * 1024 ** 2;
const MAX_TEXT = 8 * 1024 ** 2;
const WARNING_KINDS = new Set(["gaiji_unresolved", "stray_ruby_bar", "ruby_without_base", "heading_target_missing", "heading_close_without_open"]);
const CONTEXT = 36;

/** UTF-8（BOM あり／なし）・BOM つき UTF-16・それ以外は Shift_JIS。厳密に読む。 */
export function decodeText(data: Uint8Array): string {
  const strict = (label: string) => new TextDecoder(label, { fatal: true }).decode(data);
  try {
    if ((data[0] === 0xff && data[1] === 0xfe) || (data[0] === 0xfe && data[1] === 0xff)) return strict(data[0] === 0xff ? "utf-16le" : "utf-16be");
    try { return strict("utf-8"); } catch { return strict("shift_jis"); }
  } catch { throw new ImportFailure("unknown_encoding"); }
}

export async function importBytes(name: string, data: Uint8Array): Promise<Book> {
  if (data.length > MAX_BYTES) throw new ImportFailure("too_large");
  const suffix = (/\.[^.]+$/.exec(name)?.[0] || "").toLowerCase();
  let book: Book;
  if (suffix === ".txt") {
    let raw = decodeText(data);
    // eslint-disable-next-line no-control-regex
    if (raw.length > MAX_TEXT || /[\u0000-\u0008\u000b\u000e-\u001f]/.test(raw)) throw new ImportFailure("import_failed");
    raw = raw.replace(/\r\n?/g, "\n");
    const parsed = parseAozora(raw);
    const [chapters, needsReview] = detect(parsed.text, parsed.headings);
    book = { format: "txt", text: parsed.text, ruby: parsed.ruby, reading_entries: readingEntries(parsed.ruby), chapters, chapters_need_review: needsReview, warnings: parsed.warnings };
  } else if (suffix === ".epub") {
    let result;
    try { result = await importEpub(data); }
    catch (error) { throw error instanceof ImportFailure ? error : new ImportFailure("import_failed"); }
    book = { format: "epub", text: result.text, ruby: result.ruby, reading_entries: readingEntries(result.ruby), chapters: result.chapters, chapters_need_review: result.needsReview, warnings: [] };
  } else {
    throw new ImportFailure("unsupported_format");
  }
  if (!book.text.trim()) throw new ImportFailure("no_text");
  return book;
}

export function cleanTitle(value: string, fallback = "無題"): string {
  // eslint-disable-next-line no-control-regex
  const out = String(value).replace(/[\u0000-\u001f\u007f\\]/g, "").split(/\s+/).filter(Boolean).join(" ").slice(0, 160);
  return out || fallback;
}

export function guessTitle(name: string, book: Book): string {
  if (book.format === "txt") {
    const first = book.text.replace(/^\n+/, "").split("\n", 1)[0].replace(/^[ 　\t]+|[ 　\t]+$/g, "");
    if (first.length > 0 && first.length <= 40 && !/[。」]$/.test(first)) return cleanTitle(first);
  }
  return cleanTitle(name.replace(/\.[^.]+$/, ""));
}

export interface AttentionItem {
  id: string;
  kind: string;
  chapter: number | null;
  resolved: boolean;
  count?: number;
  surface?: string;
  readings?: { reading: string; count: number }[];
  chosen?: string | null;
  context?: { before: string; mark: string; after: string };
}

function context(text: string, start: number, end: number): { before: string; mark: string; after: string } {
  const ls = text.lastIndexOf("\n", start - 1) + 1;
  let le = text.indexOf("\n", end);
  if (le < 0) le = text.length;
  return { before: text.slice(Math.max(ls, start - CONTEXT), start), mark: text.slice(start, end), after: text.slice(end, Math.min(le, end + CONTEXT)) };
}

function chapterAt(chapters: Chapter[], pos: number): number {
  const found = chapters.findIndex((c) => c.start <= pos && pos < c.end);
  return found >= 0 ? found : Math.max(0, chapters.length - 1);
}

export function attentionItems(book: Book): AttentionItem[] {
  const resolved = new Set(book.resolved || []);
  const choices: Record<string, string> = Object.fromEntries((book.reading_dict || []).map((e) => [e.surface, e.reading]));
  const items: (AttentionItem & { pos: number })[] = [];
  if (book.chapters_need_review) items.push({ id: "chapters", kind: "chapters_guessed", pos: -1, chapter: null, count: book.chapters.length, resolved: false });
  const surfaces = new Map<string, { reading: string; count: number }[]>();
  for (const e of book.reading_entries) {
    if (!e.conflict) continue;
    if (!surfaces.has(e.surface)) surfaces.set(e.surface, []);
    surfaces.get(e.surface)!.push({ reading: e.reading, count: e.count });
  }
  const firstAt = new Map<string, [number, number]>();
  for (const r of book.ruby) if (surfaces.has(r.surface) && !firstAt.has(r.surface)) firstAt.set(r.surface, [r.start, r.end]);
  for (const [surface, readings] of surfaces) {
    const [s, e] = firstAt.get(surface) ?? [0, 0];
    items.push({ id: `reading:${surface}`, kind: "reading_conflict", pos: s, chapter: chapterAt(book.chapters, s), surface, readings, chosen: choices[surface] ?? null, context: context(book.text, s, e), resolved: false });
  }
  for (const w of book.warnings) {
    const [kind, at] = w.split("@");
    if (!WARNING_KINDS.has(kind) || !/^\d+$/.test(at || "")) continue;
    const pos = Math.min(Number(at), Math.max(0, book.text.length - 1));
    items.push({ id: w, kind, pos, chapter: chapterAt(book.chapters, pos), context: context(book.text, pos, Math.min(book.text.length, pos + 1)), resolved: false });
  }
  for (const item of items) item.resolved = resolved.has(item.id) || Boolean(item.chosen);
  items.sort((a, b) => a.pos - b.pos);
  return items.slice(0, 300).map(({ pos: _pos, ...rest }) => rest);
}
