/** 流れの状態を画面の言葉にする所（1 か所に置く）。知らない値は、黙って控えめな表示にする。 */
import { hasMessage, t } from "@forge/kit";
import { count, formatRest } from "../format";
import { isStep, stepIndex, STEPS, type FlowBrief, type FlowRange, type FlowRun, type FlowStep, type Plan, type PlanStep } from "./api";

const known = (key: string, vars?: Record<string, string | number>): string => (hasMessage(key) ? t(key, vars) : "");
export const stepLabel = (id: string): string => known(`flow.step.${id}`) || id;
export const partLabel = (id: string | null | undefined): string => (id ? known(`flow.part.${id}`) : "");

/** 工程の印の形。 */
export type Glyph = "todo" | "part" | "done" | "now" | "warn" | "fail" | "hold";
const GLYPH: Record<string, Glyph> = { todo: "todo", partial: "part", done: "done", stale: "warn", running: "now", waiting: "now", failed: "fail", paused: "hold" };
export const glyphOf = (state: string): Glyph => GLYPH[state] ?? "todo";

export function unitText(unit: string, n: number): string {
  return known(`flow.unit.${unit}`, { n: count(n) }) || count(n);
}
/** 工程の 1 行: 状態と数（例: 「途中まで・12 / 40 章」）。 */
export function stepLine(step: FlowStep): string {
  const state = known(`flow.state.${step.state}`);
  const amount = step.total > 0
    ? (step.state === "done" ? unitText(step.unit, step.total) : known(`flow.count.${step.unit}`, { done: count(step.done), total: count(step.total) }) || `${count(step.done)} / ${count(step.total)}`)
    : "";
  return [state, amount].filter(Boolean).join(t("list.dot"));
}

/** 章の番号の並びを「1–5, 8, 10–12」の形に縮める。 */
export function spans(indexes: number[], limit = 4): string {
  const sorted = [...new Set(indexes)].sort((a, b) => a - b);
  const groups: [number, number][] = [];
  for (const index of sorted) {
    const last = groups[groups.length - 1];
    if (last && last[1] === index - 1) last[1] = index; else groups.push([index, index]);
  }
  const text = groups.slice(0, limit).map(([a, b]) => (a === b ? `${a + 1}` : `${a + 1}–${b + 1}`)).join(", ");
  return groups.length > limit ? `${text}, …` : text;
}

export function chaptersText(range: Pick<FlowRange, "chapters">, titles?: (index: number) => string | undefined): string {
  if (range.chapters === "all") return t("flow.chapters.allText");
  if (range.chapters === "preview") return t("flow.chapters.previewText");
  if (!Array.isArray(range.chapters)) return "";
  const title = range.chapters.length === 1 ? titles?.(range.chapters[0]) : undefined;
  return title ? t("flow.chapters.oneText", { title }) : t("flow.chapters.someText", { n: range.chapters.length, list: spans(range.chapters) });
}
export function stepsText(from: string, to: string): string {
  return from === to ? stepLabel(from) : t("flow.range.span", { from: stepLabel(from), to: stepLabel(to) });
}
/** 範囲を 1 行で（例: 「だれが話すか → 1 冊にまとめる・全部の章」）。 */
export function rangeText(range: FlowRange, titles?: (index: number) => string | undefined): string {
  return [range.mode === "redo" ? t("flow.mode.redoShort") : "", stepsText(range.from, range.to), chaptersText(range, titles)].filter(Boolean).join(t("list.dot"));
}

/** 見込み時間。測れていない工程があれば、分かっている分だけを「少なくとも」で言う（数字を作らない）。 */
export function planTime(plan: Plan): string {
  const running = plan.steps.filter((step) => step.action !== "skip");
  if (!running.length) return "";
  if (plan.seconds !== null && plan.seconds !== undefined) {
    const rough = running.some((step) => step.basis && step.basis !== "measured");
    return t(rough ? "flow.plan.timeRough" : "flow.plan.time", { eta: formatRest(plan.seconds) });
  }
  const knownSeconds = running.reduce((sum, step) => sum + (step.seconds ?? 0), 0);
  return knownSeconds > 0 ? t("flow.plan.timeAtLeast", { eta: formatRest(knownSeconds) }) : t("flow.plan.timeUnknown");
}
/** 下の帯に出す短い見込み。 */
export function planTimeShort(plan: Plan): string {
  const running = plan.steps.filter((step) => step.action !== "skip");
  if (!running.length) return "";
  if (plan.seconds !== null && plan.seconds !== undefined) return formatRest(plan.seconds);
  const knownSeconds = running.reduce((sum, step) => sum + (step.seconds ?? 0), 0);
  return knownSeconds > 0 ? t("flow.sum.atLeast", { eta: formatRest(knownSeconds) }) : t("flow.sum.timeUnknown");
}
export function planStepText(step: PlanStep): string {
  if (step.action === "skip") return t("flow.plan.skip");
  const amount = step.count > 0 ? unitText(step.unit, step.count) : "";
  const time = step.seconds !== null && step.seconds !== undefined ? formatRest(step.seconds) : "";
  return [amount, time].filter(Boolean).join(t("list.dot")) || t("flow.plan.run");
}

/** 実行が、頼んだ範囲の何番めの工程にいるか。 */
export function runPosition(run: FlowRun): { i: number; n: number } {
  const from = stepIndex(run.range?.from ?? ""), to = stepIndex(run.range?.to ?? ""), at = stepIndex(run.step);
  if (from < 0 || to < from || at < from) return { i: 1, n: 1 };
  return { i: Math.min(at, to) - from + 1, n: to - from + 1 };
}

/** 本棚の 1 行: いまの様子を短く。 */
export function briefLine(brief: FlowBrief): string {
  const run = brief.run;
  if (run?.state === "queued") return t("flow.run.queued", { n: count(run.ahead ?? 0) });
  if (run?.state === "running" || run?.state === "stopping") return t("flow.brief.running", { step: stepLabel(run.step) });
  if (run?.state === "failed") return t("flow.brief.failed", { step: stepLabel(run.step) });
  if (run?.state === "paused") return t("flow.brief.paused", { step: stepLabel(run.step) });
  const reason = brief.next?.reason;
  if (reason === "done") return t("flow.brief.done");
  if (reason === "changed") return t("flow.brief.changed");
  // 出来ている所まで: 最後に手の付いた工程を言う。
  const touched = [...brief.steps].reverse().find((step) => isStep(step.id) && step.state !== "todo");
  return touched ? `${stepLabel(touched.id)}${t("list.dot")}${stepLine(touched)}` : t("flow.brief.fresh");
}
export const orderedSteps = (steps: FlowStep[]): FlowStep[] => STEPS.map((id) => steps.find((step) => step.id === id)).filter((step): step is FlowStep => Boolean(step));
