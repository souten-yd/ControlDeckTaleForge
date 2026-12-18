/** 解析の進み具合と残りの秒。本番の答えは backend/speakers/progress.py（同じ規則）。試し版はこの関数で同じ形を作る。
 *  突き合わせは tests/test_cast_parity.py。 */
import type { AnalysisProgress, Estimate, Stage, StageStats } from "./api";

export function computeProgress(
  stages: Stage[], stage: string | undefined, tracking: boolean, perStage: Record<string, StageStats> | undefined, estimate: Estimate | null,
): AnalysisProgress {
  const active = stages.filter((s) => s !== "tracking" || tracking);
  const now = Math.max(0, active.indexOf((stage ?? "") as Stage));
  const plan = new Map((estimate?.stages ?? []).map((s) => [s.stage, s]));
  const inside = (s: Stage): number => {
    const target = plan.get(s)?.calls ?? 0, made = perStage?.[s]?.calls ?? 0;
    return target > 0 ? Math.min(0.95, made / target) : 0;
  };
  const current = active[now];
  const value = active.length ? Math.min(0.99, (now + (current ? inside(current) : 0)) / active.length) : null;
  let rest: number | null = 0;
  for (const s of active.slice(now)) {
    if (s === "finish") continue;
    const seconds = plan.get(s)?.seconds;
    if (seconds === null || seconds === undefined) { rest = null; break; }
    rest += s === current ? seconds * (1 - inside(s)) : seconds;
  }
  return { value, rest_sec: estimate && rest !== null ? Math.round(rest) : null, step: now + 1, steps: active.length };
}
