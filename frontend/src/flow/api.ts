/** 制作の流れ（docs/08-production-flow.md）が使うサーバーの口。形は契約のまま写す。
 *  画面は「頼む・止める・状態を読む」だけで、工程をつなぐのはサーバー。 */
import type { Transport } from "@forge/kit";

export const STEPS = ["speakers", "voices", "narration", "export"] as const;
export type StepId = (typeof STEPS)[number];
export const PARTS = ["cast", "attribution", "style", "disguise"] as const;
export type PartId = (typeof PARTS)[number];
export type Mode = "continue" | "redo";
export type Chapters = "all" | "preview" | number[];
/** 細かい設定（エキスパート）。変えたときだけ送る。サーバーは知らない項目を無視する。 */
export interface FlowOptions { tracking?: boolean; attention_threshold?: number; parallel?: number; batch_size?: number; pause_ms?: number }
export interface FlowRange { from: StepId; to: StepId; mode: Mode; part: PartId | null; chapters: Chapters; people: string[] | null; options?: FlowOptions }

/** 知らない値が来ても壊れないように、状態は文字列で受ける（画面は知っている物だけ言葉にする）。 */
export interface FlowStep {
  id: StepId | string; state: string; done: number; total: number; unit: string; attention: number; can_redo?: boolean;
  parts?: { id: string; state: string }[];
}
export interface FlowChapter { index: number; title: string; part: string | null; speakers: string; narration: string; lines: number; utterances: number; playable?: boolean; outdated?: boolean }
export interface FlowWait { reason?: string | null; queue_position?: number | null; eta_sec?: number | null; eta_confidence?: "measured" | "estimated" | "low" | null; blocking?: string[] | null; retry_in_sec?: number | null; name?: string | null }
export interface FlowRun {
  id: string; state: string; range: FlowRange; step: string; part: string | null; ahead: number; progress: number | null; eta_sec: number | null;
  wait: FlowWait | string | null; error: { code: string; message?: string } | string | null; started: number;
}
export type NextReason = "start" | "continue" | "changed" | "resume" | "done";
export interface Flow {
  work_id: string; steps: FlowStep[]; chapters: FlowChapter[]; run: FlowRun | null;
  next: { range: FlowRange | null; reason: NextReason | string };
}
/** 本棚に付く要約（章の一覧は持たない）。 */
export type FlowBrief = Pick<Flow, "steps" | "run" | "next">;
export interface PlanStep { id: string; action: string; count: number; unit: string; seconds: number | null; basis: string | null }
export interface Plan {
  range: FlowRange; steps: PlanStep[]; seconds: number | null;
  keeps: { human_lines: number; chosen_voices: number; audio: number };
  changes: { lines: number; voices: number; audio: number | null };
  notes: string[]; blocked: string | null;
}
export interface LineItem { work_id: string; title: string; position: number; from: string; to: string; state: string }
export interface LineUp { line: LineItem[]; refused: { work_id: string; code: string }[] }

export interface FlowApi {
  get(workId: string): Promise<Flow>;
  /** 押す前の見込み。何も変えない。 */
  plan(workId: string, range: FlowRange): Promise<Plan>;
  start(workId: string, range: FlowRange): Promise<Flow>;
  resume(workId: string): Promise<Flow>;
  /** 順番待ちなら列から抜ける。動いていれば区切りで止まる。 */
  stop(workId: string): Promise<Flow>;
  /** 止まっている実行を忘れる（できた物は消えない）。 */
  forget(workId: string): Promise<Flow>;
  line(): Promise<LineItem[]>;
  lineUp(workIds: string[], range: FlowRange): Promise<LineUp>;
  first(workId: string): Promise<unknown>;
}

export function createRestFlow(api: Transport): FlowApi {
  const base = (id: string) => `/works/${encodeURIComponent(id)}/flow`;
  return {
    get: (id) => api.get(base(id)),
    plan: (id, range) => api.post(`${base(id)}/plan`, range),
    start: (id, range) => api.post(base(id), range),
    resume: (id) => api.post(`${base(id)}/resume`),
    stop: (id) => api.post(`${base(id)}/stop`),
    forget: (id) => api.del(base(id)),
    line: async () => (await api.get<{ line: LineItem[] }>("/flow/line")).line ?? [],
    lineUp: (ids, range) => api.post("/flow/line", { work_ids: ids, range }),
    first: (id) => api.post(`/flow/line/${encodeURIComponent(id)}/first`),
  };
}

/* ── 読むための小さな道具（状態の意味は 1 か所に置く） ─────────────────── */
export const isStep = (id: string): id is StepId => (STEPS as readonly string[]).includes(id);
export const stepIndex = (id: string): number => (STEPS as readonly string[]).indexOf(id);
/** 動いている・順番を待っている（利用者が待てばよい）。 */
export const runActive = (run: Pick<FlowRun, "state"> | null | undefined): boolean => run?.state === "queued" || run?.state === "running" || run?.state === "stopping";
/** 止まっていて、1 回の操作で続きから進められる。 */
export const runHalted = (run: Pick<FlowRun, "state"> | null | undefined): boolean => run?.state === "paused" || run?.state === "failed";
const same = (a: unknown, b: unknown): boolean => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
/** 同じ範囲か（細かい設定は比べない）。 */
export const sameRange = (a: FlowRange | null, b: FlowRange | null): boolean =>
  a === b || (Boolean(a) && Boolean(b) && a!.from === b!.from && a!.to === b!.to && a!.mode === b!.mode && same(a!.part, b!.part) && same(a!.chapters, b!.chapters) && same(a!.people, b!.people));
export const fullRange = (): FlowRange => ({ from: "speakers", to: "export", mode: "continue", part: null, chapters: "all", people: null });
export function errorOf(run: FlowRun): { code: string; message?: string } {
  if (run.error && typeof run.error === "object") return run.error;
  const code = typeof run.error === "string" ? /^([a-z][a-z0-9_]{2,63})/.exec(run.error)?.[1] : null;
  return { code: code ?? "flow_failed" };
}
export function waitOf(run: FlowRun): FlowWait | null {
  if (!run.wait) return null;
  return typeof run.wait === "string" ? { reason: run.wait } : run.wait;
}
/** やり直しの既定の「どこまで」: いま出来ている所まで（やり直しても、本の出来具合が後ろへ下がらない）。 */
export function redoRange(now: Pick<Flow, "steps">, from: StepId): FlowRange {
  const reached = Math.max(stepIndex(from), ...now.steps.filter((step) => step.state !== "todo").map((step) => stepIndex(step.id)));
  return { ...fullRange(), from, to: STEPS[reached] ?? from, mode: "redo" };
}
