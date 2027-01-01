/** backend/utterances.py を移したもの。規則だけで発話に切る（LLM は使わない）。
 *  段落 → 「」『』 → 地の文／台詞 → 長いものは文末、次に読点、最後に強制で切る。 */
import { charClass } from "./aozora";
import type { Book, ReadingDictEntry, Ruby, Utterance } from "./types";

export const MAX_CHARS = 120;
const OPEN: Record<string, string> = { "「": "」", "『": "』" };
const CLOSE = new Set(Object.values(OPEN));
const SENTENCE_END = /[。！？!?…]+[」』）)]*/g;
const THOUGHT = /^[（(][^（）()]+[）)]$/;   // 行の全体が丸括弧: 心の声
const READABLE = /[\p{L}\p{N}_]/u;
const TRIM = " \t　\r";

function trim(text: string, s: number, e: number): [number, number] {
  while (s < e && TRIM.includes(text[s])) s += 1;
  while (e > s && TRIM.includes(text[e - 1])) e -= 1;
  return [s, e];
}

function pieces(text: string, s: number, e: number): [Utterance["kind"], number, number][] {
  const out: [Utterance["kind"], number, number][] = [];
  let mark = s, depth = 0, dstart = s;
  for (let i = s; i < e; i += 1) {
    const ch = text[i];
    if (ch in OPEN) {
      if (depth === 0) { if (i > mark) out.push(["narration", mark, i]); dstart = i + 1; }
      depth += 1;
    } else if (CLOSE.has(ch) && depth) {
      depth -= 1;
      if (depth === 0) { out.push(["dialogue", dstart, i]); mark = i + 1; }
    }
  }
  if (depth) out.push(["dialogue", dstart, e]);
  else if (mark < e) out.push(["narration", mark, e]);
  return out;
}

function splitSoft(text: string, s: number, e: number, limit: number): [number, number][] {
  const out: [number, number][] = [];
  while (e - s > limit) {
    let cut = text.lastIndexOf("、", s + limit - 1);
    cut = cut > s ? cut + 1 : s + limit;
    out.push([s, cut]);
    s = cut;
  }
  out.push([s, e]);
  return out;
}

function splitLong(text: string, s: number, e: number, limit: number): [number, number][] {
  if (e - s <= limit) return [[s, e]];
  const sentences: [number, number][] = [];
  const slice = text.slice(s, e);
  let cur = s;
  SENTENCE_END.lastIndex = 0;
  for (let m = SENTENCE_END.exec(slice); m; m = SENTENCE_END.exec(slice)) {
    sentences.push([cur, s + m.index + m[0].length]);
    cur = s + m.index + m[0].length;
  }
  if (cur < e) sentences.push([cur, e]);
  const parts: [number, number][] = [];
  let start: number | null = null, end = 0;
  for (const [ss, se] of sentences) {
    if (se - ss > limit) {
      if (start !== null) { parts.push([start, end]); start = null; }
      parts.push(...splitSoft(text, ss, se, limit));
    } else if (start !== null && se - start > limit) {
      parts.push([start, end]); start = ss; end = se;
    } else {
      start = start === null ? ss : start; end = se;
    }
  }
  if (start !== null) parts.push([start, end]);
  return parts;
}

export type ReadingTable = Map<string, [string, string][]>;

/** 本の読みの辞書 → 先頭の 1 字ごとの表（長い表記が先）。backend/utterances.py の reading_dictionary と同じ。 */
export function readingTable(entries: ReadingDictEntry[] | undefined): ReadingTable {
  const table: ReadingTable = new Map();
  for (const e of entries || []) {
    if (!e.surface || !e.reading) continue;
    const key = [...e.surface][0];
    table.set(key, [...(table.get(key) || []), [e.surface, e.reading]]);
  }
  for (const pairs of table.values()) pairs.sort((x, y) => [...y[0]].length - [...x[0]].length);
  return table;
}

/** 表記の前後が、接する端と同じ文字種でないこと（暗黙のルビの親文字と同じ規則。「台風」の中の「風」は対象外）。 */
function wholeWord(text: string, i: number, j: number): boolean {
  const edges: [string, string][] = [[text[i], i > 0 ? text[i - 1] : ""], [text[j - 1], j < text.length ? text[j] : ""]];
  for (const [edge, near] of edges) {
    const cls = charClass(edge);
    if (cls && near && charClass(near) === cls) return false;
  }
  return true;
}

function applyDictionary(text: string, a: number, b: number, table: ReadingTable): string {
  if (!table.size || a >= b) return text.slice(a, b);
  let out = "", i = a;
  while (i < b) {
    let hit = false;
    for (const [surface, reading] of table.get(text[i]) || []) {
      const j = i + surface.length;
      if (j <= b && text.startsWith(surface, i) && wholeWord(text, i, j)) { out += reading; i = j; hit = true; break; }
    }
    if (!hit) { out += text[i]; i += 1; }
  }
  return out;
}

/** [s, e) の声に読ませる本文。中に収まるルビは読みに置き換え（辞書より優先）、端で切れたルビは本文のまま。
 *  それ以外には本の読みの辞書を効かせる。backend/utterances.py の speak_text と同じ。 */
export function speakText(text: string, s: number, e: number, sorted: Ruby[], table: ReadingTable = new Map(), from = 0): string {
  let out = "", pos = s;
  for (let i = from; i < sorted.length; i += 1) {
    const r = sorted[i];
    if (r.end <= pos) continue;
    if (r.start >= e) break;
    if (r.start < pos) { const to = Math.min(r.end, e); out += text.slice(pos, to); pos = to; continue; }
    out += applyDictionary(text, pos, r.start, table);
    if (r.end <= e) { out += r.reading; pos = r.end; }
    else { out += text.slice(r.start, e); pos = e; }
  }
  return out + applyDictionary(text, pos, e, table);
}

const plain = (reading: string): string => reading.replace(/\s/g, "").replace(/[ァ-ヶ]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0x60));

/** 読みを人が決める語。backend/utterances.py の reading_conflicts と同じ: 1 字ずつのルビは語につなぎ、
 *  ルビなしでも出てくる 2 字以上の語だけ（1 字の漢字は語や送り仮名で読みが変わるので、本全体で 1 つに決めない）。 */
export function readingConflicts(text: string, ruby: Ruby[]): Map<string, { reading: string; count: number }[]> {
  const words = new Map<string, Map<string, number>>(), covered = new Set<number>();
  const add = (span: [number, number, string]) => {
    const surface = text.slice(span[0], span[1]);
    const seen = words.get(surface) ?? new Map<string, number>();
    const reading = [...seen.keys()].find((r) => plain(r) === plain(span[2])) ?? span[2];
    seen.set(reading, (seen.get(reading) ?? 0) + 1);
    words.set(surface, seen);
  };
  let cur: [number, number, string] | null = null;
  for (const r of [...ruby].sort((a, b) => a.start - b.start)) {
    for (let i = r.start; i < r.end; i += 1) covered.add(i);
    if (cur && cur[1] === r.start) { cur = [cur[0], r.end, cur[2] + r.reading]; continue; }
    if (cur) add(cur);
    cur = [r.start, r.end, r.reading];
  }
  if (cur) add(cur);
  const out = new Map<string, { reading: string; count: number }[]>();
  for (const [surface, seen] of words) {
    if ([...surface].length < 2 || seen.size < 2) continue;
    let at = text.indexOf(surface);
    while (at >= 0 && (covered.has(at) || !wholeWord(text, at, at + surface.length))) at = text.indexOf(surface, at + 1);
    if (at >= 0) out.set(surface, [...seen].sort((a, b) => b[1] - a[1]).map(([reading, count]) => ({ reading, count })));
  }
  return out;
}

const squash = (value: string): string => value.split(/\s+/).filter(Boolean).join(" ");

export function splitBook(book: Book, maxChars = MAX_CHARS): Utterance[] {
  const text = book.text;
  const ruby = [...(book.ruby || [])].sort((a, b) => a.start - b.start);
  const out: Utterance[] = [];
  const table = readingTable(book.reading_dict);
  let rubyFrom = 0;
  book.chapters.forEach((ch, ci) => {
    let seq = 0, pos = ch.start, firstLine = true;
    while (pos < ch.end) {
      const nl = text.indexOf("\n", pos);
      const lineEnd = nl < 0 || nl >= ch.end ? ch.end : nl;
      const [ls, le] = trim(text, pos, lineEnd);
      pos = lineEnd + 1;
      if (ls >= le) continue;
      const heading = firstLine && squash(text.slice(ls, le)) === squash(String(ch.title));
      firstLine = false;
      const kinds: [Utterance["kind"], number, number][] = heading ? [["heading", ls, le]]
        : THOUGHT.test(text.slice(ls, le)) ? [["thought", ls, le]] : pieces(text, ls, le);
      while (rubyFrom < ruby.length && ruby[rubyFrom].end <= ls) rubyFrom += 1;
      for (const [kind, ps0, pe0] of kinds) {
        const [ps, pe] = trim(text, ps0, pe0);
        for (const [s0, e0] of splitLong(text, ps, pe, maxChars)) {
          const [s, e] = trim(text, s0, e0);
          if (s >= e || !READABLE.test(text.slice(s, e))) continue;
          out.push({
            id: `c${String(ci + 1).padStart(3, "0")}-u${String(seq + 1).padStart(5, "0")}-p${s}`, chapter: ci, seq,
            start: s, end: e, kind, text: text.slice(s, e), speak: speakText(text, s, e, ruby, table, rubyFrom),
          });
          seq += 1;
        }
      }
    }
  });
  return out;
}
