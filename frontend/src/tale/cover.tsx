/** 題名から決まる装丁。画像は持たないので、色と模様を題名のハッシュで選ぶ（同じ題名なら、いつも同じ本）。
 *  装丁は「物」なので、明暗どちらのテーマでも同じ色で出す（色は下の表だけ。ほかの所に書かない）。 */
import type { CSSProperties } from "react";

/** [表紙の上, 表紙の下, 箔] */
const CLOTH: [string, string, string][] = [
  ["#22365a", "#0f1828", "#e3c48b"], // 紺
  ["#5a2431", "#2a1018", "#ecc9a0"], // 臙脂
  ["#23483c", "#10211c", "#dcc48a"], // 深緑
  ["#46305a", "#1e1228", "#e2c9a6"], // 紫紺
  ["#1b4c58", "#0b2229", "#d9cfa0"], // 青緑
  ["#5a3f29", "#261a11", "#e8c98e"], // 焦茶
  ["#3d4553", "#1a1e25", "#d5dae2"], // 鈍色（銀箔）
  ["#30377a", "#141737", "#e3c48b"], // 藍
];
const MOTIFS = 5;

/** FNV-1a。題名が長くても記号だらけでも、同じ数になる。 */
export function titleHash(title: string): number {
  let hash = 0x811c9dc5;
  for (let i = 0; i < title.length; i++) { hash ^= title.charCodeAt(i); hash = Math.imul(hash, 0x01000193); }
  return hash >>> 0;
}

/** 表紙の中央に置く 1 字（題名の最初の文字・数字。無ければ飾り）。 */
export function monogram(title: string): string {
  for (const ch of Array.from(title.trim())) if (/[\p{L}\p{N}]/u.test(ch)) return ch.toUpperCase();
  return "✦";
}

function Motif({ kind, seed }: { kind: number; seed: number }) {
  const stroke = { fill: "none", stroke: "currentColor", strokeWidth: 0.6, vectorEffect: "non-scaling-stroke" as const };
  // 60×90 の枠に描く。線は細く、箔の色（currentColor）。
  if (kind === 0) return <g {...stroke}><circle cx="42" cy="22" r="9" fill="currentColor" fillOpacity=".18" /><path d="M6 70h48M12 75h36M20 80h20" /></g>;
  if (kind === 1) return <g {...stroke}>{[14, 22, 30, 38].map((r) => <circle key={r} cx="30" cy="92" r={r} />)}</g>;
  if (kind === 2) return <g {...stroke}><path d="M30 8 52 45 30 82 8 45Z" /><path d="M30 18 45 45 30 72 15 45Z" opacity=".6" /></g>;
  if (kind === 3) {
    const stars = [0, 1, 2, 3, 4, 5, 6].map((i) => [8 + ((seed >>> (i * 4)) & 15) * 2.9, 8 + ((seed >>> (i * 3 + 2)) & 15) * 2.1, 0.5 + ((seed >>> i) & 3) * 0.3]);
    return <g fill="currentColor">{stars.map(([x, y, r], i) => <circle key={i} cx={x} cy={y} r={r} />)}<path d="M4 84 56 62" {...stroke} /></g>;
  }
  return <g {...stroke}><path d="M10 6v78M14 6v78M46 6v78M50 6v78" opacity=".7" /></g>;
}

export function Cover({ title, size = "m" }: { title: string; size?: "s" | "m" | "l" }) {
  const hash = titleHash(title);
  const [top, bottom, foil] = CLOTH[hash % CLOTH.length];
  const style = { "--tf-cloth": top, "--tf-cloth-deep": bottom, "--tf-cover-foil": foil } as CSSProperties;
  return (
    <span className="tf-cover" data-size={size} style={style} aria-hidden="true">
      <svg viewBox="0 0 60 90" preserveAspectRatio="none"><Motif kind={(hash >>> 8) % MOTIFS} seed={hash} /></svg>
      <span className="tf-cover-mark">{monogram(title)}</span>
      {/* 題名は飾り（CSS が出す）。文字としては置かない（本文の題名と二重に読まれない・探されない）。 */}
      {size !== "s" && <span className="tf-cover-title" data-title={title} />}
    </span>
  );
}
