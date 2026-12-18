/** backend/chapters.py を移したもの。章は本文 [0, len) を隙間なく覆う。 */
import type { Chapter, Heading } from "./types";

const PATTERN = /^(第[〇一二三四五六七八九十百千0-9０-９]+[章話回節部巻幕編]|序章|終章|プロローグ|エピローグ|あとがき|はしがき|Chapter\s*\d+)(\s.{0,30})?$/;
export const FIXED_CHARS = 8000;

export function tile(text: string, startsIn: number[], titlesIn: (string | null | undefined)[], method: string, partsIn?: (string | null)[]): Chapter[] {
  const starts = [...startsIn];
  const titles = [...titlesIn];
  const parts = partsIn ? [...partsIn] : starts.map(() => null);
  if (!starts.length || text.slice(0, starts[0]).trim()) { starts.unshift(0); titles.unshift("冒頭"); parts.unshift(null); }
  else starts[0] = 0;
  return starts.map((s, i) => ({
    title: titles[i] || `第${i + 1}章`, start: s, end: i + 1 < starts.length ? starts[i + 1] : text.length, method, part: parts[i],
  }));
}

export function fromHeadings(text: string, headings: Heading[]): Chapter[] | null {
  for (const level of [2, 1, 3]) {
    const chosen = headings.filter((h) => h.level === level).sort((a, b) => a.start - b.start);
    if (!chosen.length) continue;
    const parts = chosen.map((h) => {
      const above = headings.filter((x) => x.level < level && x.start <= h.start);
      return above.length ? above.reduce((a, b) => (b.start >= a.start ? b : a)).title ?? null : null;
    });
    return tile(text, chosen.map((h) => h.start), chosen.map((h) => h.title), "aozora_heading", parts);
  }
  return null;
}

export function fromPattern(text: string): Chapter[] | null {
  const starts: number[] = [];
  const titles: string[] = [];
  let pos = 0;
  for (const line of text.split("\n")) {
    const stripped = line.trim().replace(/^　+/, "");
    if (stripped.length > 0 && stripped.length <= 40 && PATTERN.test(stripped) && !/[。」]$/.test(stripped) && !stripped.includes("「")) {
      starts.push(pos); titles.push(stripped);
    }
    pos += line.length + 1;
  }
  return starts.length ? tile(text, starts, titles, "heading_pattern") : null;
}

export function fixed(text: string, size = FIXED_CHARS): Chapter[] {
  const starts = [0];
  for (;;) {
    let cut = starts[starts.length - 1] + size;
    if (cut >= text.length) break;
    const nl = text.slice(cut, cut + Math.floor(size / 5)).indexOf("\n");
    cut = nl >= 0 ? cut + nl + 1 : cut;
    if (cut >= text.length) break;
    starts.push(cut);
  }
  return tile(text, starts, starts.map((_, i) => `区切り ${i + 1}`), "fixed_size");
}

/** いちばん確かな章。大きさで切っただけのときは needsReview が true。 */
export function detect(text: string, headings: Heading[] = []): [Chapter[], boolean] {
  const chapters = (headings.length ? fromHeadings(text, headings) : null) || fromPattern(text) || fixed(text);
  return [chapters, chapters[0].method === "fixed_size"];
}
