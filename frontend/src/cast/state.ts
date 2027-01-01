/** 「人物と声」（M1）の状態と操作。サーバーが正で、ここは写しを持つだけ（操作のたびに読み直す）。 */
import { createStore, describeError, t, toast } from "@forge/kit";
import { backend } from "../api";
import { app, isRunning, refreshAfterCorrection } from "../state";
import { computeProgress } from "./progress";
import type {
  AnalysisProgress, AnalysisStatus, AttentionKind, Character, ContextPiece, CorrectBody, Estimate, Evidence, Impact, LedgerEntry, RawLine, Ref, Series, Stage,
  VoicePlan, VoicePolicy,
} from "./api";

/** 台詞 1 つ（1 つの括弧）。長い台詞は複数の発話に分かれて届くので、qid でまとめる。 */
export interface Line {
  cvIds?: string[];
  qid: string; idx: number; chapter: number; uttId: string; text: string; speaker: Ref | null; persona: Ref | null;
  confidence: number; human: boolean; attention: AttentionKind | null; suspect: boolean; evidence: Evidence[]; subject: string;
}
export function groupLines(raw: RawLine[]): Line[] {
  const out: Line[] = [];
  for (const row of raw) {
    const last = out[out.length - 1];
    if (last && last.qid === row.qid) { last.text += row.text; continue; }
    out.push({
      qid: row.qid, idx: row.idx, chapter: row.chapter, uttId: row.utt_id, text: row.text, speaker: row.speaker, persona: row.persona,
      confidence: row.confidence, human: Boolean(row.human), attention: row.human ? null : row.needs_attention, suspect: Boolean(row.suspect_from) && !row.human,
      cvIds: row.cv_ids, evidence: row.evidence ?? [], subject: row.voice_subject,
    });
  }
  return out;
}

export type LineFilter = "attention" | "all" | "human";
/** 変える前に見せる「読み直しになる量」。確かめてから apply する。 */
export type Pending =
  | { kind: "merge"; from: Ref; into: Ref; impact: Impact }
  | { kind: "split"; who: Ref; parent: Ref; impact: Impact }
  | { kind: "policy"; who: Ref; policy: VoicePolicy; before: VoicePolicy; impact: Impact };
/** 直前の整理（元に戻せる）。 */
export type Undo =
  | { kind: "merge"; from: Ref; into: Ref }
  | { kind: "split"; who: Ref; parent: Ref }
  | { kind: "policy"; who: Ref; policy: VoicePolicy; before: VoicePolicy };
export interface FixNote { qid: string; name: string; rebuild: Impact; suspects: number; reverted?: boolean }
export interface FixState {
  /** 同じ台詞から声作りに移って戻る間だけ、未確定のチェックを保つ。 */
  ensemble?: { open: boolean; ids: string[] };
  fromScript?: { id: string; edited: boolean }; items: Line[]; at: number; note: FixNote | null; fromQueue: boolean; done: number }
export interface SeriesState { open: boolean; list: Series[]; currentId: string | null | undefined; ledger: LedgerEntry[] | null; busy: boolean }

interface CastState {
  /** 「作る」の中の「人物と声」の画面を開いているか。 */
  open: boolean;
  workId: string;
  loaded: boolean;
  status: AnalysisStatus | null;
  estimate: Estimate | null;
  tracking: boolean;
  stopAsked: boolean;
  characters: Character[];
  plan: VoicePlan | null;
  ensembles: number;
  queue: Line[];
  /** 要対応の数（台詞の単位）。 */
  attention: number;
  tab: "people" | "lines";
  personId: string;
  filter: LineFilter;
  filterSpeaker: string;
  filterChapter: number;
  lines: Line[];
  linesTotal: number;
  linesLoaded: number;
  linesBusy: boolean;
  fix: FixState | null;
  context: Record<string, ContextPiece[]>;
  pending: Pending | null;
  undo: Undo | null;
  series: SeriesState;
  error: unknown;
}

const blankSeries = (): SeriesState => ({ open: false, list: [], currentId: undefined, ledger: null, busy: false });
const blank = (): CastState => ({
  open: false, workId: "", loaded: false, status: null, estimate: null, tracking: false, stopAsked: false, characters: [], plan: null,
  queue: [], ensembles: 0, attention: 0, tab: "people", personId: "", filter: "attention", filterSpeaker: "", filterChapter: -1,
  lines: [], linesTotal: 0, linesLoaded: 0, linesBusy: false, fix: null, context: {}, pending: null, undo: null, series: blankSeries(), error: null,
});
export const cast = createStore<CastState>(blank());

const api = () => backend().cast;
export const castRunning = (status: AnalysisStatus | null = cast.get().status): boolean => status?.state === "running" || status?.state === "queued";
export const castDone = (status: AnalysisStatus | null = cast.get().status): boolean => status?.state === "succeeded";
export const isSpecial = (id: string | undefined | null): boolean => id === "_unknown" || id === "_multi" || id === "_none";
/** 人物の名前。不明・大勢・台詞でない・ナレーターは画面の言葉にする。 */
export function nameOf(ref: { id: string; name: string } | null | undefined): string {
  if (!ref) return t("cast.who._unknown");
  if (isSpecial(ref.id) || ref.id === "narrator") return t(`cast.who.${ref.id}`);
  return ref.name;
}

/* ── 読み込み ───────────────────────────────────────────────────────────── */
let token = 0;
/** 本を開いた・切り替えたとき。前の本の写しは捨てる。 */
export async function loadCast(workId: string): Promise<void> {
  const state = cast.get();
  if (state.workId !== workId) { clearTimeout(timer); cast.set({ ...blank(), workId, open: false }); }
  if (!workId) return;
  token += 1;
  const mine = token;
  try {
    const status = await api().status(workId);
    if (mine !== token) return;
    cast.set({ status, loaded: true, error: null, tracking: status.config?.tracking ?? cast.get().tracking });
    if (status.state !== "none") await refreshResults();
    void refreshEstimate();
    void api().seriesOf(workId).then(async (currentId) => {
      const list = currentId ? await api().listSeries() : [];
      if (mine === token) cast.set((s) => ({ series: { ...s.series, currentId, list } }));
    }).catch(() => undefined);
  } catch (error) {
    if (mine === token) cast.set({ loaded: true, error });
  }
  schedule();
}

async function refreshEstimate(): Promise<void> {
  const { workId, tracking } = cast.get();
  try { const estimate = await api().estimate(workId, tracking); if (cast.get().workId === workId) cast.set({ estimate }); }
  catch { /* 見積りが無くても始められる */ }
}

/** 人物・要対応・声の主を読み直す（台詞の一覧は開いているときだけ）。 */
export async function refreshResults(): Promise<void> {
  const { workId } = cast.get();
  if (!workId) return;
  const [people, attention, plan] = await Promise.all([api().characters(workId), api().attention(workId, 200), api().voicePlan(workId).catch(() => null)]);
  if (cast.get().workId !== workId) return;
  const queue = groupLines(attention.lines);
  const characters = [...people.characters].sort((a, b) => b.lines - a.lines || a.name.localeCompare(b.name, "ja"));
  cast.set((s) => ({
    characters, queue, plan,
    // 台詞（括弧）の数はサーバーが数える（200 件を超える分も含む）。
    ensembles: attention.ensembles ?? 0, attention: attention.quotes,
    personId: characters.some((c) => c.id === s.personId) ? s.personId : "",
  }));
  if (cast.get().open && cast.get().tab === "lines") void loadLines(true);
}

/* ── 解析: 始める・続ける・止める ───────────────────────────────────────── */
let timer = 0;
function schedule(): void {
  clearTimeout(timer);
  if (castRunning()) timer = setTimeout(() => { void poll(); }, 1200) as unknown as number;
}

function syncBusy(): void {
  backend().host.setBusy(castRunning() || isRunning(app.get().work));
}

async function poll(): Promise<void> {
  const { workId, status: before } = cast.get();
  try {
    const status = await api().status(workId);
    if (cast.get().workId !== workId) return;
    cast.set({ status });
    if (castRunning(before) && !castRunning(status)) {
      cast.set({ stopAsked: false });
      syncBusy();
      if (status.state === "succeeded") {
        await refreshResults();
        const n = cast.get().attention;
        announce(n ? t("cast.done.attention", { n }) : t("cast.done.clean"), "success");
      } else if (status.state === "failed") announce(t("cast.done.failed"), "error");
      void refreshEstimate();
    }
  } catch { /* 次の回でもう一度読む */ }
  schedule();
}

function announce(message: string, level: "success" | "error"): void {
  toast(message, level === "error" ? "danger" : undefined);
  backend().host.notify(message, level, `taleforge-cast-${cast.get().workId}-${level}`);
}

export function setTracking(tracking: boolean): void {
  cast.set({ tracking });
  void refreshEstimate();
}

export async function startAnalysis(options: { fresh?: boolean; threshold?: number; parallel?: number } = {}): Promise<void> {
  const { workId, tracking, status } = cast.get();
  // 続きは、始めたときの設定のまま（サーバーが保存している）。
  const resume = !options.fresh && Boolean(status?.can_resume) && !status?.stale;
  try {
    const next = await api().start(workId, resume ? {} : {
      tracking, fresh: Boolean(options.fresh) || Boolean(status?.stale),
      ...(options.threshold !== undefined ? { attention_threshold: options.threshold } : {}),
      ...(options.parallel !== undefined ? { parallel: options.parallel } : {}),
    });
    cast.set({ status: next, error: null, stopAsked: false, fix: null, pending: null, undo: null });
    syncBusy();
  } catch (error) { cast.set({ error }); }
  schedule();
}

export async function stopAnalysis(): Promise<void> {
  const { workId } = cast.get();
  cast.set({ stopAsked: true });
  try {
    const status = await api().stop(workId);
    // 順番待ちの本は、その場で列から外れる（前の結果に戻る）。
    cast.set({ status, ...(castRunning(status) ? {} : { stopAsked: false }) });
    syncBusy();
  }
  catch (error) { cast.set({ error, stopAsked: false }); }
  schedule();
}

/** 進み具合（0〜1）・段の位置・残りの秒。本番はサーバーの答え（status.progress）をそのまま使う。 */
export function analysisProgress(status: AnalysisStatus): AnalysisProgress {
  return status.progress ?? computeProgress((status.stages ?? []) as Stage[], status.stage, status.config?.tracking !== false, status.per_stage, null);
}

/* ── 画面の出入り ───────────────────────────────────────────────────────── */
export function openCast(tab?: "people" | "lines"): void {
  cast.set({ open: true, ...(tab ? { tab } : {}) });
  if (cast.get().tab === "lines") void loadLines(true);
}
export function openEnsembles(): void {
  cast.set({ open: true, tab: "lines", filter: "attention", filterSpeaker: "_multi", filterChapter: -1,
    pending: null, personId: "", lines: [], linesLoaded: 0, linesTotal: 0 });
  void loadLines(true);
}
export const closeCast = (): void => cast.set({ open: false, fix: null, pending: null });
export function setTab(tab: "people" | "lines"): void {
  cast.set({ tab, pending: null });
  if (tab === "lines") void loadLines(true);
}

/* ── 台詞の一覧 ─────────────────────────────────────────────────────────── */
const PAGE = 100;
export async function loadLines(reset: boolean): Promise<void> {
  const state = cast.get();
  if (!state.workId || state.linesBusy) return;
  const offset = reset ? 0 : state.linesLoaded;
  cast.set({ linesBusy: true });
  try {
    const result = await api().lines(state.workId, {
      offset, limit: PAGE,
      ...(state.filter === "attention" ? { attention: true, human: false } : state.filter === "human" ? { human: true } : {}),
      ...(state.filterSpeaker ? { speaker: state.filterSpeaker } : {}),
      ...(state.filterChapter >= 0 ? { chapter: state.filterChapter } : {}),
    });
    const now = cast.get();
    if (now.workId !== state.workId || now.filter !== state.filter || now.filterSpeaker !== state.filterSpeaker || now.filterChapter !== state.filterChapter) { cast.set({ linesBusy: false }); return void loadLines(true); }
    const page = groupLines(result.lines);
    const lines = reset ? page : [...now.lines.filter((line) => !page.some((other) => other.qid === line.qid)), ...page];
    cast.set({ lines, linesTotal: result.total, linesLoaded: offset + result.lines.length, linesBusy: false });
  } catch (error) { cast.set({ linesBusy: false, error }); }
}
export function setFilter(change: Partial<Pick<CastState, "filter" | "filterSpeaker" | "filterChapter">>): void {
  cast.set(change);
  void loadLines(true);
}
/** 人物の画面から、その人の台詞を見る。 */
export function showLinesOf(id: string): void {
  cast.set({ tab: "lines", filter: "all", filterSpeaker: id, filterChapter: -1, pending: null, personId: "" });
  void loadLines(true);
}

/* ── 台詞を 1 件ずつ直す ────────────────────────────────────────────────── */
let contextRequest = 0;
async function loadContext(line: Line): Promise<void> {
  const { workId } = cast.get();
  const request = ++contextRequest;
  cast.set({ context: {} });
  let pieces: ContextPiece[];
  try { pieces = await api().context(workId, line.uttId); }
  catch { pieces = []; }
  if (request === contextRequest && cast.get().workId === workId) cast.set({ context: { [line.qid]: pieces } });
}

export function openFix(items: Line[], at: number, fromQueue: boolean, fromScript?: FixState["fromScript"]): void {
  if (!items.length) return;
  cast.set({ fix: { fromScript, items, at: Math.max(0, Math.min(at, items.length - 1)), note: null, fromQueue, done: 0 }, error: null });
  void loadContext(items[cast.get().fix!.at]);
}
/** 要対応を、確信度の低い順に 1 件ずつ。 */
export const openQueue = (): void => openFix(cast.get().queue, 0, true);
export const closeFix = (): void => cast.set({ fix: null });
export function moveFix(at: number): void {
  const fix = cast.get().fix;
  if (!fix || at < 0 || at >= fix.items.length) return;
  cast.set({ fix: { ...fix, at, ensemble: undefined } });
  void loadContext(fix.items[at]);
}

export function refreshFixContext(): void {
  const fix = cast.get().fix;
  if (fix) void loadContext(fix.items[fix.at]);
}

async function afterChange(): Promise<void> {
  cast.set({ context: {} });
  try { await Promise.all([refreshResults(), refreshAfterCorrection(cast.get().workId)]); } catch (error) { cast.set({ error }); }
  refreshFixContext();
}

/** 台詞の話者を決める（その台詞だけが変わる）。済んだら次の未対応へ進む。 */
export async function fixLine(line: Line, body: CorrectBody, advance = true): Promise<boolean> {
  const { workId } = cast.get();
  try {
    const result = await api().correct(workId, line.uttId, body);
    const fixed = { ...groupLines([result.line])[0], text: line.text };
    await afterChange();
    const fix = cast.get().fix;
    if (fix) {
      let items = fix.items.map((item) => (item.qid === line.qid ? fixed : item));
      // 直しで「周りの候補」になった台詞は、列の後ろへ足す（自動では変えていない）。
      if (fix.fromQueue) items = [...items, ...cast.get().queue.filter((item) => !items.some((other) => other.qid === item.qid))];
      const from = items.findIndex((item) => item.qid === line.qid);
      const next = items.findIndex((item, index) => index > from && item.attention && !item.human);
      const any = next >= 0 ? next : items.findIndex((item) => item.attention && !item.human);
      const note: FixNote = { qid: line.qid, name: nameOf(fixed.speaker), rebuild: result.rebuild, suspects: result.suspect_quotes };
      if (advance && fix.fromQueue && any < 0) { cast.set({ fix: null }); toast(t("cast.fix.cleared")); }
      else {
        const at = advance && fix.fromQueue && any >= 0 ? any : from;
        cast.set({ fix: { ...fix, ensemble: undefined, items, at, note, done: fix.done + 1 } });
        void loadContext(items[at]);
      }
    }
    cast.set({ error: null });
    return true;
  } catch (error) { cast.set({ error }); return false; }
}

/** 直しを取り消して、解析の答えへ戻す。 */
export async function revertLine(line: Line): Promise<void> {
  const { workId } = cast.get();
  try {
    const result = await api().revert(workId, line.uttId);
    const fresh = groupLines((await api().lines(workId, { chapter: line.chapter, limit: 1000 })).lines).find((other) => other.qid === line.qid);
    await afterChange();
    const fix = cast.get().fix;
    if (fix && fresh) cast.set({ fix: { ...fix, ensemble: undefined, items: fix.items.map((item) => (item.qid === line.qid ? fresh : item)), note: { qid: line.qid, name: nameOf(fresh.speaker), rebuild: result.rebuild, suspects: 0, reverted: true } } });
    cast.set({ error: null });
  } catch (error) { cast.set({ error }); }
}

/* ── 人物: 名前・別名・足す・まとめる・分ける・声の方針 ─────────────────── */
export async function addPerson(name: string): Promise<string | null> {
  const { workId } = cast.get();
  const clean = name.trim();
  if (!clean) return null;
  try {
    const made = await api().createCharacter(workId, clean);
    await refreshResults();
    return made.id;
  } catch (error) { cast.set({ error }); return null; }
}

export async function editPerson(id: string, body: { name?: string; aliases?: string[]; note?: string }): Promise<boolean> {
  try { await api().updateCharacter(cast.get().workId, id, body); await afterChange(); cast.set({ error: null }); return true; }
  catch (error) { cast.set({ error }); return false; }
}

async function preview(make: (dryRun: boolean) => Promise<Impact>, build: (impact: Impact) => Pending): Promise<void> {
  try { cast.set({ pending: build(await make(true)), error: null }); }
  catch (error) { cast.set({ pending: null, error }); }
}
export const previewMerge = (from: Ref, into: Ref): Promise<void> =>
  preview((dry) => api().merge(cast.get().workId, into.id, from.id, dry), (impact) => ({ kind: "merge", from, into, impact }));
export const previewSplit = (who: Ref, parent: Ref): Promise<void> =>
  preview((dry) => api().split(cast.get().workId, who.id, dry), (impact) => ({ kind: "split", who, parent, impact }));
export const previewPolicy = (who: Ref, policy: VoicePolicy, before: VoicePolicy): Promise<void> =>
  preview((dry) => api().setPolicy(cast.get().workId, who.id, policy, dry), (impact) => ({ kind: "policy", who, policy, before, impact }));
export const cancelPending = (): void => cast.set({ pending: null });

export async function applyPending(): Promise<void> {
  const { pending, workId } = cast.get();
  if (!pending) return;
  try {
    if (pending.kind === "merge") await api().merge(workId, pending.into.id, pending.from.id, false);
    else if (pending.kind === "split") await api().split(workId, pending.who.id, false);
    else await api().setPolicy(workId, pending.who.id, pending.policy, false);
    const { impact: _impact, ...undo } = pending;
    cast.set({ pending: null, undo: undo as Undo, error: null, ...(pending.kind === "merge" ? { personId: pending.into.id } : pending.kind === "split" ? { personId: pending.who.id } : {}) });
    await afterChange();
  } catch (error) { cast.set({ pending: null, error }); }
}

/** 直前の整理を元へ戻す（統合 ⇄ 分離はつなぎ替えだけなので、人物は消えていない）。 */
export async function undoLast(): Promise<void> {
  const { undo, workId } = cast.get();
  if (!undo) return;
  try {
    if (undo.kind === "merge") await api().split(workId, undo.from.id, false);
    else if (undo.kind === "split") await api().merge(workId, undo.parent.id, undo.who.id, false);
    else await api().setPolicy(workId, undo.who.id, undo.before, false);
    cast.set({ undo: null, error: null });
    await afterChange();
    toast(t("cast.undo.done"));
  } catch (error) { cast.set({ error }); }
}

/* ── シリーズの台帳 ─────────────────────────────────────────────────────── */
const patchSeries = (change: Partial<SeriesState>): void => cast.set((s) => ({ series: { ...s.series, ...change } }));
async function loadLedger(): Promise<void> {
  const id = cast.get().series.currentId;
  if (!id) { patchSeries({ ledger: null }); return; }
  try { patchSeries({ ledger: (await api().ledger(id)).characters }); } catch { patchSeries({ ledger: null }); }
}
export async function openSeries(): Promise<void> {
  patchSeries({ open: true, busy: true });
  try { patchSeries({ list: await api().listSeries() }); await loadLedger(); }
  catch (error) { toast(describeError(error), "danger"); }
  patchSeries({ busy: false });
}
export const closeSeries = (): void => patchSeries({ open: false });
export async function chooseSeries(seriesId: string | null): Promise<void> {
  patchSeries({ busy: true });
  try {
    await api().setSeries(cast.get().workId, seriesId);
    patchSeries({ currentId: seriesId });
    await loadLedger();
  } catch (error) { toast(describeError(error), "danger"); }
  patchSeries({ busy: false });
}
export async function createSeries(title: string, author: string): Promise<void> {
  if (!title.trim()) return;
  patchSeries({ busy: true });
  try {
    const made = await api().createSeries(title.trim(), author.trim(), cast.get().workId);
    patchSeries({ list: [...cast.get().series.list, made], currentId: made.id });
    await loadLedger();
  } catch (error) { toast(describeError(error), "danger"); }
  patchSeries({ busy: false });
}
export async function syncLedger(): Promise<void> {
  patchSeries({ busy: true });
  try {
    const result = await api().syncLedger(cast.get().workId);
    await loadLedger();
    toast(t("cast.series.synced", { n: result.characters }));
  } catch (error) { toast(describeError(error), "danger"); }
  patchSeries({ busy: false });
}
