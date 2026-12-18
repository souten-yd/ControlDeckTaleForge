/** backend/utterances.py を移したもの。規則だけで発話に切る（LLM は使わない）。
 *  段落 → 「」『』 → 地の文／台詞 → 長いものは文末、次に読点、最後に強制で切る。 */
import type { Book, Ruby, Utterance } from "./types";

export const MAX_CHARS = 120;
const OPEN: Record<string, string> = { "「": "」", "『": "』" };
const CLOSE = new Set(Object.values(OPEN));
const SENTENCE_END = /[。！？!?…]+[」』）)]*/g;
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

/** [s, e) の本文。中に収まるルビは読みに置き換える（位置は取り込みが決めたもの）。 */
export function speakText(text: string, s: number, e: number, sorted: Ruby[], from = 0): string {
  let out = "", pos = s;
  for (let i = from; i < sorted.length; i += 1) {
    const r = sorted[i];
    if (r.start >= e) break;
    if (r.start >= s && r.end <= e && r.start >= pos) { out += text.slice(pos, r.start) + r.reading; pos = r.end; }
  }
  return out + text.slice(pos, e);
}

const squash = (value: string): string => value.split(/\s+/).filter(Boolean).join(" ");

export function splitBook(book: Book, maxChars = MAX_CHARS): Utterance[] {
  const text = book.text;
  const ruby = [...(book.ruby || [])].sort((a, b) => a.start - b.start);
  const out: Utterance[] = [];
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
      const kinds: [Utterance["kind"], number, number][] = heading ? [["heading", ls, le]] : pieces(text, ls, le);
      while (rubyFrom < ruby.length && ruby[rubyFrom].end <= ls) rubyFrom += 1;
      for (const [kind, ps0, pe0] of kinds) {
        const [ps, pe] = trim(text, ps0, pe0);
        for (const [s0, e0] of splitLong(text, ps, pe, maxChars)) {
          const [s, e] = trim(text, s0, e0);
          if (s >= e || !READABLE.test(text.slice(s, e))) continue;
          out.push({
            id: `c${String(ci + 1).padStart(3, "0")}-u${String(seq + 1).padStart(5, "0")}-p${s}`, chapter: ci, seq,
            start: s, end: e, kind, text: text.slice(s, e), speak: speakText(text, s, e, ruby, rubyFrom),
          });
          seq += 1;
        }
      }
    }
  });
  return out;
}
