/** 取り込みの結果（backend/novel_import.py の result と同じ形）。 */
export interface Ruby { surface: string; reading: string; start: number; end: number }
export interface Heading { level: number; start: number; end: number; title?: string }
export interface Chapter { title: string; start: number; end: number; method: string; part: string | null }
export interface ReadingEntry { surface: string; reading: string; count: number; conflict: boolean }
/** 本の読みの辞書（backend/utterances.py の reading_dict と同じ形）。 */
export interface ReadingDictEntry { surface: string; reading: string; source: string; decided_by: string }
export interface Book {
  format: string;
  text: string;
  ruby: Ruby[];
  reading_entries: ReadingEntry[];
  chapters: Chapter[];
  chapters_need_review: boolean;
  warnings: string[];
  resolved?: string[];
  reading_dict?: ReadingDictEntry[];
}
export interface Utterance {
  id: string; chapter: number; seq: number; start: number; end: number;
  kind: "heading" | "narration" | "dialogue" | "thought"; text: string; speak: string;
}
export class ImportFailure extends Error {
  code: string;
  constructor(code: string) { super(code); this.code = code; }
}
