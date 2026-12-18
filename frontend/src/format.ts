import { t } from "@forge/kit";

/** 残りの見込み。「約 40 秒」「約 12 分」「約 5 時間 10 分」。 */
export function formatRest(seconds: number): string {
  if (seconds < 90) return t("eta.seconds", { n: Math.max(5, Math.round(seconds / 5) * 5) });
  const minutes = Math.round(seconds / 60);
  if (minutes < 90) return t("eta.minutes", { n: minutes });
  return t("eta.hours", { h: Math.floor(minutes / 60), m: minutes % 60 });
}
export const count = (value: number): string => value.toLocaleString();
