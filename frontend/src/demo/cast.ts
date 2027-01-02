/** 試し版の「人物と声」のサーバー役。backend/speakers/service.py と同じ形の答えを、ブラウザの中だけで作る。
 *  モデルは呼ばない。見本の文章には台本（台詞の順番ごとの答え）を当て、ほかの本には地の文の「〜は／が」から
 *  名前を拾うだけの簡単な規則を当てる（どちらも偽の解析。精度の見本ではない）。
 *  決まりは本番と同じ: 人の直しは調べ直しても残る・周りは候補の印だけ・統合と分離はつなぎ替えだけ・
 *  変える前に「別の声で読み直しになる量」を返す。 */
import { ForgeError } from "@forge/kit";
import type {
  AnalysisConfig, AnalysisState, AnalysisStatus, AttentionKind, CastApi, Character, ContextPiece, Estimate, Evidence, Fingerprint,
  Impact, LedgerEntry, LineQuery, RawLine, Ref, Series, SpeakersOverview, Stage, VoicePolicy,
} from "../cast/api";
import { computeProgress } from "../cast/progress";
import type { Book, Utterance } from "../core/types";

export interface DemoBook { book: Book; utterances: Utterance[]; rate: number | null; sample: boolean }

interface Quote { qid: string; idx: number; utts: Utterance[]; chapter: number; text: string; run: number }
interface Char {
  id: string; name: string; aliases: string[]; note: string; origin: "auto" | "human" | "ledger";
  merged_into: string | null; voice_policy: VoicePolicy;
}
interface Label {
  utt_id: string; qid: string; idx: number; speaker: string; surface: string; persona: string | null; reveal_utt: string | null;
  conf: number; source: string; evidence: Evidence[]; attention: AttentionKind | null; suspect_from: string | null;
  human: boolean; auto_speaker: string | null; auto_persona: string | null;
}
interface Run {
  state: AnalysisState; stage: number; ticks: number; calls: number[]; config: Required<AnalysisConfig>; timer: number;
  stopping: boolean; rev: string; summary: AnalysisStatus["summary"];
  /** 章を絞った判定（無ければ本全体）。選んでいない章の答えは変えない。 */
  chapters: number[] | null;
}
interface CastWork { chars: Map<string, Char>; labels: Map<string, Label>; run: Run | null; seriesId: string | null; fixes: Map<string, number>; /** 判定の済んだ章。 */ judged: Set<number> }
/** 試し版のサーバー役（制作の流れ: demo/flow.ts）だけが使う口。画面は呼ばない。 */
export interface DemoCastEngine {
  start(workId: string, body: AnalysisConfig & { fresh?: boolean; part?: string | null; chapters?: number[] | null }): Promise<AnalysisStatus>;
  stop(workId: string): Promise<AnalysisStatus>;
  estimate(workId: string, tracking: boolean): Promise<Estimate>;
  /** 待たずに判定を済ませる（見本の本棚を並べるとき）。 */
  instant(workId: string, chapters?: number[] | null): void;
  judged(workId: string): ReadonlySet<number>;
  /** 台詞（括弧）の数を章ごとに。 */
  quotesIn(workId: string): Map<number, number>;
  forget(workId: string): void;
  overview(workId: string): SpeakersOverview;
}

const STAGES: Stage[] = ["cast", "attribution", "style", "disguise", "tracking", "finish"];
const TICKS = [4, 6, 4, 4, 8, 1];
const TICK_MS = 380;
const SPECIAL = ["_unknown", "_multi", "_none"];
const NARRATOR = "narrator";
const fail = (code: string, status = 422): never => { throw new ForgeError(code, "", status); };

/* ── 見本の文章の台本 ─────────────────────────────────────────────────────
   台詞の順番（1 始まり）ごとの「モデルが書いた名前・確信度」。? は不明、* は大勢。
   p は見かけ（変装）。わざと入れてある間違い: 9（父→本当は汐里）・35（駐在さんの台詞）・
   「兄さん」を那月昴にまとめ損ねている・「駐在さん」を父にまとめてしまっている。 */
const REVEAL = "老人の正体は、怪盗クロだった。";
const CAST: (Omit<Char, "origin" | "voice_policy" | "merged_into"> & { into?: string })[] = [
  { id: "c001", name: "汐里", aliases: ["娘"], note: "灯台守の娘" },
  { id: "c002", name: "父", aliases: ["灯台守", "父さん"], note: "灯台守。汐里と昴の父" },
  { id: "c003", name: "那月昴", aliases: [], note: "汐里の兄。町の学校から帰ってきた" },
  { id: "c004", name: "怪盗クロ", aliases: ["クロ"], note: "灯台のレンズを狙う怪盗" },
  { id: "c005", name: "老人", aliases: ["行商の老人"], note: "時計の行商" },
  { id: "c006", name: "兄さん", aliases: [], note: "汐里が「兄さん」と呼ぶ人" },
  { id: "c007", name: "駐在さん", aliases: [], note: "村の巡査", into: "c002" },
  { id: "c008", name: "昴", aliases: [], note: "", into: "c003" },
  { id: "c009", name: "スバル", aliases: [], note: "", into: "c003" },
];
type Scripted = [name: string, conf: number, stage?: string];
const SCRIPT: Scripted[] = [
  ["汐里", 0.95], ["汐里", 0.95],
  ["汐里", 0.97], ["父", 0.96], ["汐里", 0.93], ["父", 0.82], ["汐里", 0.95],
  ["汐里", 0.92], ["父", 0.62], ["汐里", 0.96], ["父", 0.97],
  ["昴", 0.97], ["汐里", 0.95], ["老人", 0.93], ["?", 0], ["老人", 0.95], ["老人", 0.94], ["スバル", 0.74], ["父", 0.95], ["老人", 0.95],
  ["汐里", 0.95], ["兄さん", 0.9], ["汐里", 0.85, "tracking"], ["兄さん", 0.85, "tracking"], ["汐里", 0.85, "tracking"], ["昴", 0.93],
  ["汐里", 0.85, "tracking"], ["兄さん", 0.8, "tracking"], ["?", 0], ["*", 0.9], ["*", 0.7], ["駐在さん", 0.9], ["汐里", 0.78], ["父", 0.96],
  ["駐在さん", 0.55], ["父", 0.9], ["汐里", 0.95],
  ["スバル", 0.7], ["老人", 0.95], ["昴", 0.9], ["老人", 0.93], ["怪盗クロ", 0.97], ["昴", 0.92], ["汐里", 0.96], ["怪盗クロ", 0.95],
  ["駐在さん", 0.9], ["怪盗クロ", 0.6], ["汐里", 0.93], ["父", 0.97],
];
const REVEAL_QUOTE = 42;   // 明かされた後の最初の台詞

/* ── 本を台詞（1 つの括弧）の単位で見る ──────────────────────────────────── */
function quotesOf(book: Book, utterances: Utterance[]): Quote[] {
  const out: Quote[] = [];
  let prev: Utterance | null = null, run = 0;
  for (const u of utterances) {
    if (u.kind !== "dialogue" && u.kind !== "thought") { prev = null; run += 1; continue; }
    const joined = prev !== null && prev.chapter === u.chapter && !book.text.slice(prev.end, u.start).trim();
    if (joined) { const q = out[out.length - 1]; q.utts.push(u); q.text += u.text; }
    else out.push({ qid: `q${String(out.length + 1).padStart(4, "0")}`, idx: out.length, utts: [u], chapter: u.chapter, text: u.text, run });
    prev = u;
  }
  return out;
}
const revOf = (quotes: Quote[]): string => quotes.map((q) => q.utts.map((u) => u.id).join("+")).join("|");

function resolve(chars: Map<string, Char>, id: string | null): string | null {
  const seen = new Set<string>();
  while (id && chars.get(id)?.merged_into && !seen.has(id)) { seen.add(id); id = chars.get(id)!.merged_into; }
  return id;
}

/** その台詞を読む声の主（backend/speakers/voice.py と同じ）。 */
function subject(label: Label, chars: Map<string, Char>, order: Map<string, number>): string {
  if (label.speaker === "_unknown" || label.speaker === "_none") return NARRATOR;
  if (label.speaker === "_multi") return "_multi";
  const speaker = resolve(chars, label.speaker)!;
  const persona = resolve(chars, label.persona);
  if (!persona || persona === speaker) return speaker;
  const policy = chars.get(speaker)?.voice_policy ?? "identity";
  if (policy === "per_persona") return persona;
  if (policy === "appearance_then_identity" && label.reveal_utt && order.has(label.reveal_utt)
    && (order.get(label.utt_id) ?? 0) < order.get(label.reveal_utt)!) return persona;
  return speaker;
}

function fingerprint(texts: string[]): Fingerprint | null {
  if (texts.length < 3) return null;
  const top = (values: string[], n: number) => {
    const counts = new Map<string, number>();
    for (const value of values) if (value) counts.set(value, (counts.get(value) ?? 0) + 1);
    return [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, n).map(([value]) => value);
  };
  const first = texts.flatMap((text) => text.match(/ぼく|おれ|わたし|あたし|わし|僕|俺|私/g) ?? []);
  const endings = texts.map((text) => text.replace(/[。！？!?…、 　]+$/u, "").slice(-2));
  return { first_person: top(first, 2), endings: top(endings, 3), example: [...texts].sort((a, b) => a.length - b.length)[texts.length >> 1].slice(0, 25), lines: texts.length };
}

/* ── 見本でない本: 地の文の「名前＋は／が」から拾うだけの規則 ───────────── */
const NAME = /([一-鿿々]{1,4}|[ァ-ヶー]{2,8})(?:は|が)/gu;
function guess(book: Book, quotes: Quote[]): { names: string[]; rows: Scripted[] } {
  const near = quotes.map((q) => {
    const last = q.utts[q.utts.length - 1];
    const lineEnd = book.text.indexOf("\n", last.end);
    const after = book.text.slice(last.end, lineEnd < 0 ? book.text.length : lineEnd).slice(0, 40);
    const before = book.text.slice(Math.max(0, q.utts[0].start - 60), q.utts[0].start).split("\n").slice(-2).join("");
    return { after: [...after.matchAll(NAME)].map((m) => m[1]), before: [...before.matchAll(NAME)].map((m) => m[1]) };
  });
  const counts = new Map<string, number>();
  for (const side of near) for (const name of [...side.after, ...side.before]) counts.set(name, (counts.get(name) ?? 0) + 1);
  const names = [...counts.entries()].filter(([, n]) => n >= 2).sort((a, b) => b[1] - a[1]).slice(0, 12).map(([name]) => name);
  const known = new Set(names);
  const rows = near.map((side): Scripted => {
    const after = side.after.find((name) => known.has(name));
    if (after) return [after, 0.92];
    const before = [...side.before].reverse().find((name) => known.has(name));
    return before ? [before, 0.7] : ["?", 0];
  });
  return { names, rows };
}

/* ── シリーズの台帳（試し版には、前の巻のぶんを 1 つ入れてある） ────────── */
const seriesList: Series[] = [{ id: "demo-series-1", title: "灯台の町", author: "見本" }];
const ledgers = new Map<string, LedgerEntry[]>([["demo-series-1", [
  { name: "汐里", aliases: ["娘"], note: "灯台守の娘", voice_policy: "identity", personas: [], corrections: 2 },
  { name: "父", aliases: ["灯台守"], note: "灯台守", voice_policy: "identity", personas: [], corrections: 0 },
]]]);
let seriesSeq = 1;

export function createDemoCast(lookup: (workId: string) => DemoBook, onVoiceChange: (workId: string, chapters: number[]) => void = () => {}): CastApi & DemoCastEngine {
  const store = new Map<string, CastWork>();
  const cast = (id: string): CastWork => {
    lookup(id);
    let work = store.get(id);
    if (!work) { work = { chars: new Map(), labels: new Map(), run: null, seriesId: null, fixes: new Map(), judged: new Set() }; store.set(id, work); }
    return work;
  };
  const view = (id: string) => {
    const source = lookup(id), work = cast(id);
    const quotes = quotesOf(source.book, source.utterances);
    const order = new Map(source.utterances.map((u, index) => [u.id, index]));
    const byUtt = new Map<string, Quote>();
    for (const q of quotes) for (const u of q.utts) byUtt.set(u.id, q);
    const labels = [...work.labels.values()].filter((label) => byUtt.has(label.utt_id)).sort((a, b) => (order.get(a.utt_id) ?? 0) - (order.get(b.utt_id) ?? 0));
    return { source, work, quotes, order, byUtt, labels };
  };
  type View = ReturnType<typeof view>;

  const ref = (chars: Map<string, Char>, id: string | null): Ref | null => {
    if (!id) return null;
    if (SPECIAL.includes(id)) return { id, name: { _unknown: "不明", _multi: "大勢", _none: "台詞でない" }[id as "_unknown"] };
    const c = chars.get(resolve(chars, id) ?? "");
    return c ? { id: c.id, name: c.name } : null;
  };
  const line = (v: View, label: Label): RawLine => {
    const u = v.source.utterances[v.order.get(label.utt_id)!];
    return {
      utt_id: u.id, qid: label.qid, idx: label.idx, chapter: u.chapter, text: u.text, speaker: ref(v.work.chars, label.speaker),
      persona: ref(v.work.chars, label.persona), reveal_utt: label.reveal_utt, confidence: label.conf, source: label.source, human: label.human,
      needs_attention: label.attention, suspect_from: label.suspect_from, evidence: label.evidence, cv_ids: [], voice_subject: subject(label, v.work.chars, v.order),
    };
  };
  const subjects = (v: View, labels: Label[], chars: Map<string, Char>) => new Map(labels.map((label) => [label.utt_id, subject(label, chars, v.order)]));
  const impact = (v: View, before: Map<string, string>, after: Map<string, string>, applied: boolean): Impact => {
    const changed = [...after.keys()].filter((id) => before.get(id) !== after.get(id));
    const chars = changed.reduce((sum, id) => sum + (v.source.utterances[v.order.get(id)!]?.speak.length ?? 0), 0);
    return { lines: changed.length, chars, seconds: v.source.rate ? Math.round(changed.length * v.source.rate) : null, applied };
  };
  const copy = (chars: Map<string, Char>) => new Map([...chars].map(([id, c]) => [id, { ...c }]));
  const nextId = (chars: Map<string, Char>) => `c${String(Math.max(0, ...[...chars.keys()].map((id) => Number(id.slice(1)) || 0)) + 1).padStart(3, "0")}`;

  /* ── 解析（見本の進み具合） ───────────────────────────────────────────── */
  const plan = (v: View, tracking: boolean): Estimate => {
    const n = v.quotes.length, k = Math.max(1, Math.ceil(v.source.book.text.length / 4000));
    const runs = new Map<number, number>();
    for (const q of v.quotes) runs.set(q.run, (runs.get(q.run) ?? 0) + 1);
    const long = [...runs.values()].filter((size) => size >= 3).length;
    const att = k + Math.floor(0.12 * n) + 1;
    const calls: Record<string, number> = { cast: 2 * k + 4, attribution: att, style: att + Math.floor(0.05 * n), disguise: 3 * k + 2 + Math.floor(n / 10) + 1, tracking: tracking ? 2 * long + Math.floor(0.3 * n) : 0 };
    // 1 回でも走らせた後は「この機械の実測」がある（試し版では 1 回の呼び出しを 7 秒とみなす）。
    const measured = [...store.values()].some((work) => work.run?.state === "succeeded");
    let total = 0, unknown = false;
    const stages = (["cast", "attribution", "style", "disguise", "tracking"] as Stage[]).map((stage) => {
      let seconds: number | null = measured ? calls[stage] * 7 : null, basis: string | null = measured ? "measured" : null;
      if (seconds === null && calls[stage] && (stage === "disguise" || stage === "tracking")) { seconds = Math.round((stage === "disguise" ? 2.2 : 5.3) * n); basis = "evaluation_2026-12-18"; }
      if (seconds === null && calls[stage]) unknown = true;
      total += seconds ?? 0;
      return { stage, calls: calls[stage], seconds, basis };
    });
    return { quotes: n, chunks: k, tracking, stages, calls: stages.reduce((sum, s) => sum + s.calls, 0), seconds: unknown ? null : Math.round(total) };
  };

  const persist = (id: string): void => {
    const v = view(id), { work } = v, run = work.run!;
    const scripted = v.source.sample && v.quotes.length === SCRIPT.length;
    const answer = scripted ? { names: [], rows: SCRIPT } : guess(v.source.book, v.quotes);
    const byName = () => new Map([...work.chars.values()].flatMap((c) => [[c.name, c.id] as [string, string]]));
    const ledger = new Set((work.seriesId ? ledgers.get(work.seriesId) ?? [] : []).map((entry) => entry.name));
    if (scripted) {
      for (const c of CAST) if (!work.chars.has(c.id)) work.chars.set(c.id, { id: c.id, name: c.name, aliases: [...c.aliases], note: c.note, origin: ledger.has(c.name) ? "ledger" : "auto", merged_into: c.into ?? null, voice_policy: "identity" });
    } else {
      for (const name of answer.names) if (!byName().has(name)) { const cid = nextId(work.chars); work.chars.set(cid, { id: cid, name, aliases: [], note: "", origin: "auto", merged_into: null, voice_policy: "identity" }); }
    }
    // シリーズの台帳にいる人は、最初から一覧に入れる。
    for (const entry of work.seriesId ? ledgers.get(work.seriesId) ?? [] : []) {
      if (byName().has(entry.name)) continue;
      const cid = nextId(work.chars);
      work.chars.set(cid, { id: cid, name: entry.name, aliases: [...entry.aliases], note: entry.note, origin: "ledger", merged_into: null, voice_policy: entry.voice_policy });
    }
    const names = byName();
    const reveal = scripted ? v.quotes[REVEAL_QUOTE - 1].utts[0].id : null;
    const revealAt = v.source.book.text.indexOf(REVEAL);
    const only = run.chapters ? new Set(run.chapters) : null;
    const chapterOf = new Map(v.source.utterances.map((u) => [u.id, u.chapter]));
    for (const [id0, label] of [...work.labels]) if (!label.human && (!only || only.has(chapterOf.get(id0) ?? -1))) work.labels.delete(id0);
    for (const chapter of only ?? new Set(v.source.book.chapters.map((_, index) => index))) work.judged.add(chapter);
    v.quotes.forEach((q, index) => {
      if (only && !only.has(q.chapter)) return;
      const [name, conf, stage] = answer.rows[index] ?? ["?", 0];
      const disguised = scripted && name === "老人";
      const own = name === "?" ? "_unknown" : name === "*" ? "_multi" : names.get(disguised ? "怪盗クロ" : name) ?? "_unknown";
      const speaker = SPECIAL.includes(own) ? own : resolve(work.chars, own)!;
      const attention: AttentionKind | null = speaker === "_unknown" ? "unknown" : conf < run.config.attention_threshold ? "low_confidence" : null;
      for (const u of q.utts) {
        if (work.labels.get(u.id)?.human) continue;
        work.labels.set(u.id, {
          utt_id: u.id, qid: q.qid, idx: q.idx, speaker, surface: name, persona: disguised ? names.get("老人")! : null, reveal_utt: disguised ? reveal : null,
          conf: speaker === "_unknown" ? 0 : conf, source: stage ?? (disguised ? "disguise" : "attribution"),
          evidence: disguised && revealAt >= 0 ? [{ quote: REVEAL, pos: revealAt }] : [], attention, suspect_from: null, human: false, auto_speaker: null, auto_persona: null,
        });
      }
    });
    const labels = [...work.labels.values()];
    const total = run.calls.reduce((sum, n) => sum + n, 0);
    run.summary = { lines: labels.length, attention: labels.filter((label) => label.attention).length, attention_quotes: new Set(labels.filter((label) => label.attention).map((label) => label.qid)).size, calls: total, sec: total * 7 };
    if (work.seriesId) sync(id);
  };

  /* 本番と同じく、調べるのは 1 冊ずつ。残りは順番を待つ。 */
  const queue: string[] = [];
  const before = new Map<string, Run | null>();   // 列に入る前の解析（外したら戻す）
  const next = (): void => {
    if ([...store.values()].some((work) => work.run?.state === "running")) return;
    const id = queue.shift(), run = id ? store.get(id)?.run : null;
    if (!id) return;
    if (!run) { next(); return; }
    run.state = "running";
    run.timer = setTimeout(() => tick(id), TICK_MS) as unknown as number;
  };
  const tick = (id: string): void => {
    const work = store.get(id), run = work?.run;
    if (!work || !run) return;
    run.timer = 0;
    if (run.stopping) { run.stopping = false; run.state = "interrupted"; next(); return; }
    const targets = plan(view(id), run.config.tracking).stages.map((s) => s.calls);
    const stage = run.stage;
    run.ticks += 1;
    // 呼び出しの数は上限の見積り（8 割ほどで終わる、という見本）。
    run.calls[stage] = Math.min(Math.round((targets[stage] ?? 0) * 0.8), Math.round(((targets[stage] ?? 0) * 0.8 * run.ticks) / TICKS[stage]));
    if (run.ticks >= TICKS[stage]) {
      run.ticks = 0;
      run.stage += 1;
      if (STAGES[run.stage] === "tracking" && !run.config.tracking) run.stage += 1;
      if (run.stage >= STAGES.length) { run.stage = STAGES.length - 1; persist(id); run.state = "succeeded"; next(); return; }
    }
    run.timer = setTimeout(() => tick(id), TICK_MS) as unknown as number;
  };

  const status = (id: string): AnalysisStatus => {
    const v = view(id), run = v.work.run;
    if (!run) return { work_id: id, state: "none" };
    const per = Object.fromEntries(STAGES.map((stage, index) => [stage, { calls: run.calls[index] ?? 0, sec: (run.calls[index] ?? 0) * 7 }]).filter(([, value]) => (value as { calls: number }).calls > 0));
    const calls = run.calls.reduce((sum, n) => sum + n, 0);
    return {
      work_id: id, run_id: "demo-run", state: run.state, stage: STAGES[run.stage], stage_index: run.stage, stages: [...STAGES], calls, seconds: calls * 7,
      per_stage: per, error: null, can_resume: run.state === "interrupted" || run.state === "failed", stop_requested: run.state === "running" && run.stopping,
      stale: run.rev !== revOf(v.quotes), config: run.config, summary: run.summary,
      ...(run.state === "queued" ? { ahead: queue.indexOf(id) + 1 } : {}),
      ...(run.state === "running" ? { progress: computeProgress([...STAGES], STAGES[run.stage], run.config.tracking, per, plan(v, run.config.tracking)) } : {}),
    };
  };

  /* ── 直しの周り・台帳 ─────────────────────────────────────────────────── */
  const markSuspects = (v: View, q: Quote, speakers: (string | null)[], uttId: string): string[] => {
    const involved = new Set(speakers.map((id) => resolve(v.work.chars, id)).filter(Boolean));
    const picked = v.labels.filter((label) => {
      const other = v.byUtt.get(label.utt_id)!;
      const close = other.qid !== q.qid && (Math.abs(other.idx - q.idx) <= 3 || other.run === q.run);
      return close && !label.human && involved.has(resolve(v.work.chars, label.speaker));
    });
    for (const label of picked) { label.suspect_from = uttId; if (!label.attention) label.attention = "neighbor_of_correction"; }
    return picked.map((label) => label.utt_id);
  };
  const sync = (id: string): { characters: number } => {
    const v = view(id), sid = v.work.seriesId ?? fail("no_series");
    const have = new Map((ledgers.get(sid) ?? []).map((entry) => [entry.name, entry]));
    const lines = new Map<string, number>(), personas = new Map<string, Set<string>>();
    for (const label of v.labels) {
      const cid = resolve(v.work.chars, label.speaker)!;
      lines.set(cid, (lines.get(cid) ?? 0) + 1);
      const persona = v.work.chars.get(resolve(v.work.chars, label.persona) ?? "");
      if (persona) personas.set(cid, (personas.get(cid) ?? new Set()).add(persona.name));
    }
    for (const c of v.work.chars.values()) {
      if (c.merged_into || (!lines.get(c.id) && c.origin === "auto")) continue;
      const old = have.get(c.name);
      const members = [...v.work.chars.values()].filter((m) => m.merged_into === c.id);
      const aliases = new Set([...(old?.aliases ?? []), ...c.aliases, ...members.flatMap((m) => [m.name, ...m.aliases])]);
      aliases.delete(c.name);
      have.set(c.name, { name: c.name, aliases: [...aliases].sort(), note: c.note || old?.note || "", voice_policy: c.voice_policy,
        personas: [...new Set([...(old?.personas ?? []), ...(personas.get(c.id) ?? [])])].sort(), corrections: (old?.corrections ?? 0) + (v.work.fixes.get(c.id) ?? 0) });
    }
    v.work.fixes.clear();
    ledgers.set(sid, [...have.values()].sort((a, b) => a.name.localeCompare(b.name, "ja")));
    return { characters: have.size };
  };

  return {
    forget(id) { const work = store.get(id); if (work?.run) clearTimeout(work.run.timer); store.delete(id); const at = queue.indexOf(id); if (at >= 0) queue.splice(at, 1); next(); },
    status: async (id) => status(id),
    estimate: async (id, tracking) => plan(view(id), tracking),
    async start(id, body) {
      const v = view(id), work = v.work, rev = revOf(v.quotes);
      if (work.run?.state === "running" || work.run?.state === "queued") return status(id);
      const same = work.run && !body.fresh && work.run.rev === rev;
      if (same && work.run!.state === "succeeded" && !body.chapters?.some((chapter) => !work.judged.has(chapter))) return status(id);
      if (same && work.run!.state === "interrupted") work.run!.state = "queued";   // 続きから（済んだ呼び出しは送り直さない）
      else { before.set(id, work.run); work.run = { state: "queued", stage: Math.max(0, STAGES.indexOf((body.part ?? "cast") as Stage)), ticks: 0, calls: STAGES.map(() => 0), timer: 0, stopping: false, rev, summary: null,
        chapters: body.chapters ?? null,
        config: { tracking: body.tracking ?? false, attention_threshold: body.attention_threshold ?? 0.9, parallel: body.parallel ?? 1 } }; }
      queue.push(id);
      next();
      return status(id);
    },
    instant(id, chapters = null) {
      const v = view(id);
      v.work.run = { state: "succeeded", stage: STAGES.length - 1, ticks: 0, calls: plan(v, false).stages.map((stage) => Math.round(stage.calls * 0.8)).concat(0), timer: 0, stopping: false,
        rev: revOf(v.quotes), summary: null, chapters, config: { tracking: false, attention_threshold: 0.9, parallel: 1 } };
      persist(id);
    },
    judged: (id) => cast(id).judged,
    quotesIn(id) {
      const out = new Map<number, number>();
      for (const q of view(id).quotes) out.set(q.chapter, (out.get(q.chapter) ?? 0) + 1);
      return out;
    },
    async stop(id) {
      const work = cast(id), run = work.run;
      if (run?.state === "running") run.stopping = true;
      if (run?.state === "queued") {
        queue.splice(queue.indexOf(id), 1);
        if (run.ticks || run.stage) run.state = "interrupted"; else work.run = before.get(id) ?? null;
      }
      return status(id);
    },

    async lines(id, query: LineQuery = {}) {
      const v = view(id);
      const rows = v.labels.filter((label) => {
        const u = v.source.utterances[v.order.get(label.utt_id)!];
        if (query.chapter !== undefined && u.chapter !== query.chapter) return false;
        if (query.attention !== undefined && Boolean(label.attention) !== query.attention) return false;
        if (query.human !== undefined && label.human !== query.human) return false;
        return !query.speaker || resolve(v.work.chars, label.speaker) === query.speaker;
      });
      const offset = Math.max(0, query.offset ?? 0);
      return { total: rows.length, quotes: new Set(rows.map((label) => label.qid)).size, offset, lines: rows.slice(offset, offset + Math.max(1, Math.min(query.limit ?? 200, 1000))).map((label) => line(v, label)) };
    },
    async attention(id, limit = 200) {
      const v = view(id);
      const rows = v.labels.filter((label) => label.attention && !label.human)
        .sort((a, b) => Number(a.speaker !== "_unknown") - Number(b.speaker !== "_unknown") || a.conf - b.conf || a.idx - b.idx);
      return { ensembles: new Set(rows.filter(l => l.speaker === "_multi").map(l => l.qid)).size, total: rows.length, quotes: new Set(rows.map((label) => label.qid)).size, lines: rows.slice(0, Math.max(1, Math.min(limit, 1000))).map((label) => line(v, label)) };
    },
    async correct(id, uttId, body) {
      const v = view(id), chars = v.work.chars;
      const q = v.byUtt.get(uttId) ?? fail("not_a_line", 404);
      if (!SPECIAL.includes(body.speaker) && !chars.has(body.speaker)) fail("unknown_character", 404);
      if (body.persona && !chars.has(body.persona)) fail("unknown_character", 404);
      const speaker = SPECIAL.includes(body.speaker) ? body.speaker : resolve(chars, body.speaker)!;
      const old = v.work.labels.get(q.utts[0].id) ?? null;
      let persona = body.clear_persona ? null : body.persona ? resolve(chars, body.persona) : old?.persona ?? null;
      if (persona === speaker || SPECIAL.includes(speaker)) persona = null;
      const before = subjects(v, v.labels, chars);
      for (const u of q.utts) {
        const cur = v.work.labels.get(u.id);
        v.work.labels.set(u.id, {
          utt_id: u.id, qid: q.qid, idx: q.idx, speaker, surface: "", persona, reveal_utt: persona ? cur?.reveal_utt ?? null : null, conf: 1, source: "human",
          evidence: [], attention: null, suspect_from: null, human: true,
          auto_speaker: cur ? (cur.human ? cur.auto_speaker : cur.speaker) : null, auto_persona: cur ? (cur.human ? cur.auto_persona : cur.persona) : null,
        });
      }
      const after = view(id);
      const all = subjects(after, after.labels, chars);
      const rebuild = impact(after, before, new Map(q.utts.map((u) => [u.id, all.get(u.id)!])), true);
      // 話者が変わったときだけ周りを候補にする（AI の案のまま確定しても、周りについて新しいことは分からない）。
      const changed = !old || resolve(chars, old.speaker) !== speaker;
      const suspects = changed ? markSuspects(after, q, [old?.speaker ?? null, speaker], uttId) : [];
      if (!SPECIAL.includes(speaker)) v.work.fixes.set(speaker, (v.work.fixes.get(speaker) ?? 0) + 1);
      const asked = new Set(suspects);
      if (rebuild.lines > 0) onVoiceChange(id, [q.chapter]);   // 別の声で読む行ができた（その章は作り直しが要る）
      return { line: line(after, after.work.labels.get(uttId)!), rebuild, suspects, suspect_quotes: new Set(after.labels.filter((label) => asked.has(label.utt_id)).map((label) => label.qid)).size };
    },
    async revert(id, uttId) {
      const v = view(id), q = v.byUtt.get(uttId);
      const mine = q ? q.utts.map((u) => v.work.labels.get(u.id)).filter((label): label is Label => Boolean(label)) : [];
      if (!mine.length || !mine[0].human) fail("not_corrected", 409);
      const before = subjects(v, v.labels, v.work.chars);
      for (const label of mine) {
        const speaker = label.auto_speaker ?? "_unknown";
        Object.assign(label, { speaker, persona: label.auto_persona, human: false, source: "analysis", conf: speaker === "_unknown" ? 0 : Math.min(label.conf, 0.5),
          attention: speaker === "_unknown" ? "unknown" : "low_confidence" });
      }
      const all = subjects(v, v.labels, v.work.chars);
      const rebuild = impact(v, before, new Map(q!.utts.map((u) => [u.id, all.get(u.id)!])), true);
      if (rebuild.lines > 0) onVoiceChange(id, [q!.chapter]);
      return { rebuild };
    },

    async characters(id) {
      const v = view(id), chars = v.work.chars;
      const count = new Map<string, number>(), human = new Map<string, number>(), attention = new Map<string, number>(), attentionQuotes = new Map<string, Set<string>>(), personas = new Map<string, Set<string>>();
      const texts = new Map<string, string[]>();
      for (const label of v.labels) {
        const cid = resolve(chars, label.speaker)!;
        count.set(cid, (count.get(cid) ?? 0) + 1);
        human.set(cid, (human.get(cid) ?? 0) + Number(label.human));
        attention.set(cid, (attention.get(cid) ?? 0) + Number(Boolean(label.attention)));
        if (label.attention && !label.human) attentionQuotes.set(cid, (attentionQuotes.get(cid) ?? new Set()).add(label.qid));
        if (label.persona) personas.set(cid, (personas.get(cid) ?? new Set()).add(resolve(chars, label.persona)!));
        const q = v.byUtt.get(label.utt_id)!;
        if (q.utts[0].id === label.utt_id && (label.human || label.conf >= 0.9)) texts.set(cid, [...(texts.get(cid) ?? []), q.text]);
      }
      const characters: Character[] = [...chars.values()].filter((c) => !c.merged_into).map((c) => ({
        ...c, aliases: [...c.aliases], fingerprint: fingerprint(texts.get(c.id) ?? []),
        merged: [...chars.values()].filter((m) => m.merged_into === c.id).map((m) => ({ id: m.id, name: m.name })),
        lines: count.get(c.id) ?? 0, human_lines: human.get(c.id) ?? 0, attention_lines: attention.get(c.id) ?? 0, attention_quotes: attentionQuotes.get(c.id)?.size ?? 0,
        personas: [...(personas.get(c.id) ?? [])].sort().map((pid) => ref(chars, pid)),
      }));
      return { characters };
    },
    async createCharacter(id, name) {
      const work = cast(id), cid = nextId(work.chars);
      work.chars.set(cid, { id: cid, name: name.trim().slice(0, 100) || "名無し", aliases: [], note: "", origin: "human", merged_into: null, voice_policy: "identity" });
      return { id: cid, name: work.chars.get(cid)!.name };
    },
    async updateCharacter(id, cid, body) {
      const c = cast(id).chars.get(cid) ?? fail("unknown_character", 404);
      if (body.name !== undefined) c.name = body.name.trim().slice(0, 100) || c.name;
      if (body.aliases !== undefined) c.aliases = body.aliases.map((alias) => alias.trim()).filter(Boolean);
      if (body.note !== undefined) c.note = body.note;
      c.origin = "human";
      return c;
    },
    async merge(id, into, from, dryRun) {
      const v = view(id), chars = v.work.chars;
      if (!chars.has(into) || !chars.has(from)) fail("unknown_character", 404);
      if (resolve(chars, into) === resolve(chars, from)) fail("already_same");
      const target = resolve(chars, into)!;
      const after = copy(chars);
      after.get(from)!.merged_into = target;
      const result = impact(v, subjects(v, v.labels, chars), subjects(v, v.labels, after), !dryRun);
      if (!dryRun) chars.get(from)!.merged_into = target;
      return result;
    },
    async split(id, cid, dryRun) {
      const v = view(id), chars = v.work.chars;
      const c = chars.get(cid) ?? fail("unknown_character", 404);
      if (!c.merged_into) fail("not_merged");
      const parent = c.merged_into, names = new Set([c.name, ...c.aliases]);
      const moved = new Set(v.labels.filter((label) => !label.human && label.speaker === parent && names.has(label.surface)).map((label) => label.utt_id));
      const after = copy(chars);
      after.get(cid)!.merged_into = null;
      const labels = v.labels.map((label) => (moved.has(label.utt_id) ? { ...label, speaker: cid } : label));
      const result = impact(v, subjects(v, v.labels, chars), subjects(v, labels, after), !dryRun);
      if (!dryRun) { c.merged_into = null; for (const label of v.labels) if (moved.has(label.utt_id)) label.speaker = cid; }
      return result;
    },
    async setPolicy(id, cid, policy, dryRun) {
      if (!["identity", "appearance_then_identity", "per_persona"].includes(policy)) fail("invalid_policy");
      const v = view(id), chars = v.work.chars;
      if (!chars.has(cid)) fail("unknown_character", 404);
      const after = copy(chars);
      after.get(cid)!.voice_policy = policy;
      const result = impact(v, subjects(v, v.labels, chars), subjects(v, v.labels, after), !dryRun);
      if (!dryRun) chars.get(cid)!.voice_policy = policy;
      return result;
    },
    async voicePlan(id) {
      const v = view(id), counts = new Map<string, number>();
      for (const label of v.labels) { const s = subject(label, v.work.chars, v.order); counts.set(s, (counts.get(s) ?? 0) + 1); }
      return { subjects: [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([sid, lines]) => ({ id: sid, name: v.work.chars.get(sid)?.name ?? sid, lines })) };
    },

    listSeries: async () => [...seriesList],
    async createSeries(title, author, workId) {
      seriesSeq += 1;
      const made = { id: `demo-series-${seriesSeq}`, title: title.trim().slice(0, 200), author: author.trim().slice(0, 200) };
      seriesList.push(made);
      ledgers.set(made.id, []);
      if (workId) cast(workId).seriesId = made.id;
      return made;
    },
    async setSeries(id, seriesId) {
      if (seriesId && !seriesList.some((s) => s.id === seriesId)) fail("unknown_series", 404);
      cast(id).seriesId = seriesId;
      return { work_id: id, series_id: seriesId };
    },
    async ledger(seriesId) {
      const series = seriesList.find((s) => s.id === seriesId) ?? fail("unknown_series", 404);
      return { series, characters: ledgers.get(seriesId) ?? [] };
    },
    syncLedger: async (id) => sync(id),
    seriesOf: async (id) => cast(id).seriesId,
    overview(id) {
      const v = view(id), run = v.work.run;
      if (!run) return { state: "none", stale: false, attention: 0, lines: 0 };
      return { state: run.state, stale: run.rev !== revOf(v.quotes), lines: new Set(v.labels.map((label) => label.qid)).size,
        attention: new Set(v.labels.filter((label) => label.attention && !label.human).map((label) => label.qid)).size };
    },
    async context(id, uttId) {
      const v = view(id), q = v.byUtt.get(uttId) ?? fail("not_a_line", 404);
      const from = v.order.get(q.utts[0].id)!, to = v.order.get(q.utts[q.utts.length - 1].id)!;
      const out: ContextPiece[] = [];
      const push = (u: Utterance) => {
        if (u.kind === "heading" || u.chapter !== q.chapter) return;
        const own = v.byUtt.get(u.id);
        if (!own) { out.push({ kind: "narration", text: u.text }); return; }
        if (own.utts[0].id !== u.id) return;
        const label = v.work.labels.get(u.id);
        const who = label && !SPECIAL.includes(label.speaker) ? ref(v.work.chars, label.persona ?? label.speaker)?.name : undefined;
        out.push({ kind: "line", text: own.text, speaker: who, target: own.qid === q.qid });
      };
      // 前は 4 つ、後ろは 2 つの発話（地の文も 1 つと数える）。
      for (let i = Math.max(0, from - 4); i <= Math.min(v.source.utterances.length - 1, to + 2); i += 1) push(v.source.utterances[i]);
      return out;
    },
  };
}
