/** 制作の流れの状態。サーバーが正で、ここは写しを持つだけ。画面は「頼む・止める・読む」しかしない
 *  （工程を進めるのはサーバー。ここのタイマーは状態を読み直すだけ）。 */
import { createStore, t, toast } from "@forge/kit";
import { backend } from "../api";
import { fullRange, runActive, runHalted, sameRange, stepIndex, STEPS, type Flow, type FlowRange, type LineItem, type Plan, type StepId } from "./api";

export type SheetTarget = { kind: "work"; workId: string; title: string } | { kind: "many" };
export interface SheetState {
  target: SheetTarget;
  range: FlowRange;
  /** 「細かく選ぶ」を開いているか。 */
  detail: boolean;
  /** 章の行から開いたとき、その章。 */
  chapter: number | null;
  /** まとめて頼むときに選んでいる本。 */
  picked: string[];
  plan: Plan | null;
  /** まとめて頼むとき: 見込みを出せた本の数と、始められない本の数。 */
  planned: { books: number; blocked: number } | null;
  planBusy: boolean;
  planError: unknown;
  busy: boolean;
  error: unknown;
}
interface FlowState {
  workId: string;
  flow: Flow | null;
  loaded: boolean;
  error: unknown;
  /** 頼んでいる最中（二度押しを防ぐ）。 */
  busy: boolean;
  /** 主のボタンが実行する範囲の見込み。 */
  nextPlan: Plan | null;
  /** 開いている工程（1 つだけ）。 */
  openStep: string;
  sheet: SheetState | null;
  /** 順番待ちの並び（動いている本が先頭）。 */
  line: LineItem[] | null;
}
export const flow = createStore<FlowState>({ workId: "", flow: null, loaded: false, error: null, busy: false, nextPlan: null, openStep: "", sheet: null, line: null });

const api = () => backend().flow;
/** 開いている本が動いている（編集を止める）。順番待ちの間は、まだ編集できる。 */
export const flowBusy = (state: FlowState = flow.get()): boolean => state.flow?.run?.state === "running" || state.flow?.run?.state === "stopping";

/* 流れが動いたとき（工程が移った・章が出来た・終わった）に、ほかの写しを読み直してもらう。 */
let onMoved: (workId: string, ended: boolean) => void = () => {};
export function setFlowMoved(handler: typeof onMoved): void { onMoved = handler; }
let onLineMoved: () => void = () => {};
export function setLineMoved(handler: () => void): void { onLineMoved = handler; }

const mark = (value: Flow | null): string => !value ? "" : [
  value.run?.state ?? "-", value.run?.step ?? "-", value.run?.part ?? "-",
  value.steps.map((step) => `${step.state}${step.done}/${step.total}!${step.attention}`).join(),
  value.chapters.map((chapter) => chapter.speakers[0] + chapter.narration[0]).join(""),
].join("|");

let timer = 0;
let token = 0;
function schedule(): void {
  clearTimeout(timer);
  const { workId, flow: now } = flow.get();
  if (workId && runActive(now?.run)) timer = setTimeout(() => { void poll(); }, 1500) as unknown as number;
}
async function poll(): Promise<void> {
  const { workId } = flow.get();
  const mine = token;
  try {
    const next = await api().get(workId);
    if (mine === token && flow.get().workId === workId) take(workId, next);
  } catch { /* 次の回でもう一度読む（切れている間も画面は残す） */ }
  schedule();
}

function take(workId: string, next: Flow): void {
  const state = flow.get();
  if (state.workId !== workId) return;
  const before = state.flow;
  flow.set({ flow: next, loaded: true, error: null });
  backend().host.setBusy(runActive(next.run));
  if (mark(before) !== mark(next)) {
    const ended = Boolean(before) && runActive(before!.run) && !runActive(next.run);
    if (ended) announce(next);
    onMoved(workId, ended);
    void refreshNextPlan();
    void reloadLine();
  }
  schedule();
}

function announce(now: Flow): void {
  const title = titleOf(now.work_id);
  if (now.run?.state === "failed") { say(t("flow.toast.failed", { title }), "error"); return; }
  if (now.run) return;   // 止めた（利用者が選んだ）。知らせは要らない。
  say(t(now.next.reason === "done" ? "flow.toast.all" : "flow.toast.done", { title }), "success");
}
let titleOf: (workId: string) => string = () => "";
export function setTitleOf(read: typeof titleOf): void { titleOf = read; }
function say(message: string, level: "success" | "error"): void {
  toast(message, level === "error" ? "danger" : undefined);
  backend().host.notify(message, level, `taleforge-flow-${flow.get().workId}-${level}`);
}

/** 本を開いた・切り替えた・つながり直したとき。 */
export async function loadFlow(workId: string): Promise<void> {
  token += 1;
  const mine = token;
  if (flow.get().workId !== workId) { clearTimeout(timer); flow.set({ workId, flow: null, loaded: false, error: null, nextPlan: null, openStep: "", busy: false }); }
  if (!workId) return;
  try {
    const next = await api().get(workId);
    if (mine === token) take(workId, next);
  } catch (error) {
    if (mine === token) flow.set({ loaded: true, error });
  }
}

async function refreshNextPlan(): Promise<void> {
  const { workId, flow: now } = flow.get();
  const range = now?.next.range;
  if (!workId || !range || runActive(now?.run)) { flow.set({ nextPlan: null }); return; }
  try {
    const plan = await api().plan(workId, range);
    if (flow.get().workId === workId && sameRange(flow.get().flow?.next.range ?? null, range)) flow.set({ nextPlan: plan });
  } catch { flow.set({ nextPlan: null }); }
}

/* ── 頼む・止める ───────────────────────────────────────────────────────── */
async function ask(run: (workId: string) => Promise<Flow>): Promise<boolean> {
  const { workId, busy } = flow.get();
  if (!workId || busy) return false;
  flow.set({ busy: true, error: null });
  try { take(workId, await run(workId)); return true; }
  catch (error) { if (flow.get().workId === workId) flow.set({ error }); return false; }
  finally { flow.set({ busy: false }); void reloadLine(); }
}
/** 主のボタン。サーバーが言う「次の範囲」を、そのまま 1 回で頼む。 */
export function runNext(): Promise<boolean> {
  const now = flow.get().flow;
  if (runHalted(now?.run)) return ask((id) => api().resume(id));
  const range = now?.next.range;
  return range ? ask((id) => api().start(id, range)) : Promise.resolve(false);
}
export const startRange = (range: FlowRange): Promise<boolean> => ask((id) => api().start(id, range));
export const stopFlow = (): Promise<boolean> => ask((id) => api().stop(id));
/** 止まっている実行を忘れる（できた物は残る）。 */
export const forgetRun = (): Promise<boolean> => ask((id) => api().forget(id));
export const toggleStep = (id: string): void => flow.set((state) => ({ openStep: state.openStep === id ? "" : id }));

/* ── 順番待ち ───────────────────────────────────────────────────────────── */
const lineMark = (line: LineItem[] | null): string => (line ?? []).map((item) => item.work_id + item.state).join();
export async function reloadLine(): Promise<void> {
  try {
    const line = await api().line();
    const moved = lineMark(flow.get().line) !== lineMark(line);
    flow.set({ line });
    if (moved) onLineMoved();
  } catch { /* 次の読み直しで分かる */ }
}
async function lineAct(workId: string, run: () => Promise<unknown>): Promise<void> {
  try { await run(); } catch { /* もう始まった・終わった。次の読み直しで分かる */ }
  await reloadLine();
  onLineMoved();
  if (flow.get().workId === workId) void loadFlow(workId);
}
export const leaveLine = (workId: string): Promise<void> => lineAct(workId, () => api().stop(workId));
export const moveFirst = (workId: string): Promise<void> => lineAct(workId, () => api().first(workId));
/** 止まっている本を、開かずに続きから進める（状況・本棚から）。 */
export const resumeWork = (workId: string): Promise<void> => lineAct(workId, () => api().resume(workId));

/* ── 範囲を選ぶシート ───────────────────────────────────────────────────── */
let planTimer = 0;
let planToken = 0;
const MANY_PLAN_LIMIT = 12;

export function openSheet(target: SheetTarget, range: FlowRange = fullRange(), options: { detail?: boolean; chapter?: number | null; picked?: string[] } = {}): void {
  flow.set({ sheet: { target, range, detail: Boolean(options.detail), chapter: options.chapter ?? null, picked: options.picked ?? [], plan: null, planned: null, planBusy: false, planError: null, busy: false, error: null } });
  schedulePlan(0);
}
export function closeSheet(): void { clearTimeout(planTimer); planToken += 1; flow.set({ sheet: null }); }
const patchSheet = (change: Partial<SheetState>): void => flow.set((state) => ({ sheet: state.sheet && { ...state.sheet, ...change } }));

/** 選べない組み合わせを直す（「どこまで」は「どこから」より前にならない・段と人物は合う工程のときだけ）。 */
export function tidy(range: FlowRange, many = false): FlowRange {
  const from = stepIndex(range.from) < 0 ? "speakers" : range.from;
  const to = STEPS[Math.max(stepIndex(from), stepIndex(range.to))] as StepId;
  const chapters = many && Array.isArray(range.chapters) ? "all" : range.chapters;
  return {
    ...range, from, to, chapters,
    part: from === "speakers" && range.mode === "redo" ? range.part : null,
    people: from === "voices" && !many && range.people?.length ? range.people : null,
  };
}
export function setRange(change: Partial<FlowRange>): void {
  const sheet = flow.get().sheet;
  if (!sheet) return;
  let next = { ...sheet.range, ...change };
  // 「どこから」を後ろへ動かしたら、「どこまで」も付いていく。
  if (change.from && stepIndex(next.to) < stepIndex(change.from)) next.to = change.from;
  next = tidy(next, sheet.target.kind === "many");
  patchSheet({ range: next, error: null });
  schedulePlan();
}
export function setSheet(change: Partial<Pick<SheetState, "detail" | "picked">>): void {
  patchSheet(change);
  if (change.picked) schedulePlan();
}

function schedulePlan(delay = 250): void {
  clearTimeout(planTimer);
  planToken += 1;
  const mine = planToken;
  patchSheet({ planBusy: true });
  planTimer = setTimeout(() => { void loadPlan(mine); }, delay) as unknown as number;
}
async function loadPlan(mine: number): Promise<void> {
  const sheet = flow.get().sheet;
  if (!sheet) return;
  try {
    if (sheet.target.kind === "work") {
      const plan = await api().plan(sheet.target.workId, sheet.range);
      if (mine === planToken) patchSheet({ plan, planned: null, planBusy: false, planError: null });
      return;
    }
    // 何冊も: 本ごとの見込みを足す（読むだけ。多すぎるときは出さない）。
    const ids = sheet.picked.slice(0, MANY_PLAN_LIMIT);
    if (!ids.length || sheet.picked.length > MANY_PLAN_LIMIT) { if (mine === planToken) patchSheet({ plan: null, planned: null, planBusy: false, planError: null }); return; }
    const plans = await Promise.all(ids.map((id) => api().plan(id, sheet.range).catch(() => null)));
    if (mine !== planToken) return;
    const good = plans.filter((plan): plan is Plan => plan !== null && !plan.blocked);
    patchSheet({ plan: good.length ? sumPlans(sheet.range, good) : null, planned: { books: good.length, blocked: plans.length - good.length }, planBusy: false, planError: null });
  } catch (error) {
    if (mine === planToken) patchSheet({ plan: null, planned: null, planBusy: false, planError: error });
  }
}
function sumPlans(range: FlowRange, plans: Plan[]): Plan {
  const add = (a: number | null, b: number | null): number | null => (a === null || b === null ? null : a + b);
  const steps = new Map<string, Plan["steps"][number]>();
  for (const plan of plans) for (const step of plan.steps) {
    const have = steps.get(step.id);
    if (!have) { steps.set(step.id, { ...step }); continue; }
    if (step.action === "skip") continue;
    if (have.action === "skip") { steps.set(step.id, { ...step }); continue; }
    steps.set(step.id, { ...have, count: have.count + step.count, seconds: add(have.seconds, step.seconds), basis: have.basis === step.basis ? have.basis : "estimate" });
  }
  return {
    range, steps: [...steps.values()], seconds: plans.reduce<number | null>((sum, plan) => add(sum, plan.seconds), 0),
    keeps: { human_lines: plans.reduce((n, p) => n + (p.keeps?.human_lines ?? 0), 0), chosen_voices: plans.reduce((n, p) => n + (p.keeps?.chosen_voices ?? 0), 0), audio: plans.reduce((n, p) => n + (p.keeps?.audio ?? 0), 0) },
    changes: { lines: plans.reduce((n, p) => n + (p.changes?.lines ?? 0), 0), voices: plans.reduce((n, p) => n + (p.changes?.voices ?? 0), 0), audio: plans.reduce<number | null>((n, p) => add(n, p.changes?.audio ?? null), 0) },
    notes: [...new Set(plans.flatMap((plan) => plan.notes ?? []))], blocked: null,
  };
}

/** シートの「この範囲で作る」。1 回の要求で頼み、続きはサーバーが進める。 */
export async function submitSheet(): Promise<void> {
  const sheet = flow.get().sheet;
  if (!sheet || sheet.busy) return;
  patchSheet({ busy: true, error: null });
  try {
    if (sheet.target.kind === "work") {
      const next = await api().start(sheet.target.workId, sheet.range);
      take(sheet.target.workId, next);
      closeSheet();
    } else {
      const got = await api().lineUp(sheet.picked, sheet.range);
      if (got.refused?.length) patchSheet({ busy: false, picked: got.refused.map((item) => item.work_id), error: { code: "line_refused" } });
      else { const n = sheet.picked.length; closeSheet(); toast(t("flow.many.added", { n })); }
    }
  } catch (error) { patchSheet({ busy: false, error }); }
  void reloadLine();
  onLineMoved();
}
