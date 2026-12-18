/** backend/ruby.py を移したもの（青空文庫の書式: ルビ《》・｜、見出しの注記［＃…］）。
 *  返す本文に読みと注記は残さない（二度読みを防ぐ）。規則を変えるときは Python 側と一緒に変える。 */
import type { Heading, ReadingEntry, Ruby } from "./types";

export interface Parsed { text: string; ruby: Ruby[]; headings: Heading[]; warnings: string[]; colophon: string }

const NOTATION = /-{20,}\n【テキスト中に現れる記号について】[\s\S]*?\n-{20,}\n/;
const HEADING_REF = /^「(.+)」は(同行|窓)?(大|中|小)見出し$/;
const HEADING_OPEN = /^(?:同行|窓)?(大|中|小)見出し$/;
const HEADING_CLOSE = /^(?:同行|窓)?(大|中|小)見出し終わり$/;
const LEVEL: Record<string, number> = { "大": 1, "中": 2, "小": 3 };
const KANJI = /[一-鿿㐀-䶿豈-﫿\uD840-𯰀-\uDFFF々〆ヶ〇仝]/;
const KATA = /[ァ-ヺー]/;
const ALPHA = /[0-9A-Za-z０-９Ａ-Ｚａ-ｚ]/;

export function charClass(ch: string): string | null {
  if (KANJI.test(ch)) return "kanji";
  if (KATA.test(ch)) return "kata";
  if (ALPHA.test(ch)) return "alpha";
  return null;
}

function implicitBaseStart(buf: string[], lineStart: number): number | null {
  if (buf.length <= lineStart) return null;
  const cls = charClass(buf[buf.length - 1]);
  if (cls === null) return null;
  let i = buf.length - 1;
  while (i - 1 >= lineStart && charClass(buf[i - 1]) === cls) i -= 1;
  return i;
}

function stripColophon(src: string): [string, string] {
  let last: RegExpExecArray | null = null;
  const pattern = /\n+(?=底本[：:])/g;
  for (let m = pattern.exec(src); m; m = pattern.exec(src)) last = m;
  if (last && last.index > src.length * 0.7) return [src.slice(0, last.index) + "\n", src.slice(last.index + last[0].length)];
  return [src, ""];
}

export function parseAozora(input: string): Parsed {
  let src = input.replace(NOTATION, "");
  let colophon = "";
  [src, colophon] = stripColophon(src);
  const out: Parsed = { text: "", ruby: [], headings: [], warnings: [], colophon };
  const buf: string[] = [];
  const open: [number, number][] = [];
  let lineStart = 0;
  let i = 0;
  const n = src.length;
  while (i < n) {
    const ch = src[i];
    if (ch === "\n") {
      buf.push(ch); lineStart = buf.length; i += 1;
    } else if (ch === "｜") {
      const j = src.indexOf("《", i + 1);
      const k = j >= 0 ? src.indexOf("》", j + 1) : -1;
      const nl = src.indexOf("\n", i + 1);
      if (j > i + 1 && k > j + 1 && (nl < 0 || k < nl) && !src.slice(i + 1, j).includes("｜")) {
        const base = src.slice(i + 1, j);
        const start = buf.length;
        for (const c of base.split("")) buf.push(c);
        out.ruby.push({ surface: base, reading: src.slice(j + 1, k), start, end: buf.length });
        i = k + 1;
      } else {
        out.warnings.push(`stray_ruby_bar@${buf.length}`); i += 1;
      }
    } else if (ch === "《") {
      const k = src.indexOf("》", i + 1);
      const nl = src.indexOf("\n", i + 1);
      if (k < 0 || (nl >= 0 && nl < k)) { buf.push(ch); i += 1; continue; }
      const reading = src.slice(i + 1, k);
      const s = implicitBaseStart(buf, lineStart);
      if (s === null || !reading) out.warnings.push(`ruby_without_base@${buf.length}`);
      else out.ruby.push({ surface: buf.slice(s).join(""), reading, start: s, end: buf.length });
      i = k + 1;
    } else if (src.startsWith("［＃", i)) {
      const k = src.indexOf("］", i + 2);
      const nl = src.indexOf("\n", i);
      if (k < 0 || (nl >= 0 && nl < k)) { buf.push(ch); i += 1; continue; }
      handleHeading(out, buf, open, src.slice(i + 2, k), lineStart);
      i = k + 1;
      if (buf.length === lineStart && (i >= n || src[i] === "\n")) i += 1;
    } else {
      if (ch === "※") out.warnings.push(`gaiji_unresolved@${buf.length}`);
      buf.push(ch); i += 1;
    }
  }
  out.text = buf.join("");
  for (const h of out.headings) h.title = out.text.slice(h.start, h.end).split(/\s+/).filter(Boolean).join(" ");
  return out;
}

function handleHeading(out: Parsed, buf: string[], open: [number, number][], ann: string, lineStart: number): void {
  const pos = buf.length;
  let m = HEADING_REF.exec(ann);
  if (m) {
    const at = buf.slice(lineStart).join("").lastIndexOf(m[1]);
    if (at >= 0) out.headings.push({ level: LEVEL[m[3]], start: lineStart + at, end: lineStart + at + m[1].length });
    else out.warnings.push(`heading_target_missing@${pos}`);
    return;
  }
  m = HEADING_CLOSE.exec(ann);
  if (m) {
    const top = open.pop();
    if (top) out.headings.push({ level: top[0], start: top[1], end: pos });
    else out.warnings.push(`heading_close_without_open@${pos}`);
    return;
  }
  m = HEADING_OPEN.exec(ann);
  if (m) open.push([LEVEL[m[1]], pos]);
}

/** (表記, 読み) → 回数。同じ表記で読みが割れたら conflict を立てる（推測しない）。 */
export function readingEntries(ruby: Ruby[]): ReadingEntry[] {
  const counts = new Map<string, ReadingEntry>();
  for (const r of ruby) {
    const key = `${r.surface}\u0000${r.reading}`;
    const entry = counts.get(key);
    if (entry) entry.count += 1;
    else counts.set(key, { surface: r.surface, reading: r.reading, count: 1, conflict: false });
  }
  const entries = [...counts.values()];
  const bySurface = new Map<string, number>();
  for (const e of entries) bySurface.set(e.surface, (bySurface.get(e.surface) ?? 0) + 1);
  for (const e of entries) e.conflict = (bySurface.get(e.surface) ?? 0) > 1;
  return entries.sort((a, b) => b.count - a.count || byCodePoint(a.surface, b.surface) || byCodePoint(a.reading, b.reading));
}

/** Python の文字列比較（コードポイント順）と同じ順。JS の < は UTF-16 の単位順で、BMP 外の字（𠮷 など）の並びがずれる。 */
function byCodePoint(a: string, b: string): number {
  const x = Array.from(a), y = Array.from(b);
  for (let i = 0; i < Math.min(x.length, y.length); i += 1) {
    const d = x[i].codePointAt(0)! - y[i].codePointAt(0)!;
    if (d) return d;
  }
  return x.length - y.length;
}
