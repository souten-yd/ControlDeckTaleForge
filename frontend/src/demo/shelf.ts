/** 試し版の「見本の本棚」。いろいろな進み具合の本を並べて、画面を確かめるための短い文章。
 *  すべて TaleForge の試し版のために書いた自作で、実在の作品ではない（青空文庫の書式だけを真似る）。 */
export interface ShelfScene {
  title: string; text: string;
  /** 話者を調べ終えた章の数（"all" は全部）。 */
  judged: "all" | number;
  /** 音声のできた章の数（頭から）。 */
  made: number;
  /** 声や話者が変わって、作り直しが要る章（できた章の中の番号）。 */
  changed?: number[];
  m4b?: "none" | "ready" | "stale";
  /** 読み上げの途中で止まっている（止めた・失敗）。 */
  halt?: "paused" | "failed";
  /** この章（本文のある章の番号）で 1 回だけ失敗する。 */
  failAt?: number;
}

const DIGITS = ["", "一", "二", "三", "四", "五", "六", "七", "八", "九"];
function kanji(n: number): string {
  const hundreds = Math.floor(n / 100), tens = Math.floor((n % 100) / 10), ones = n % 10;
  return `${hundreds ? `${hundreds > 1 ? DIGITS[hundreds] : ""}百` : ""}${tens ? `${tens > 1 ? DIGITS[tens] : ""}十` : ""}${DIGITS[ones]}`;
}

const SCENES = ["朝の支度", "届いた手紙", "坂の上の店", "雨やどり", "古い地図", "約束の時刻", "川べりの道", "灯りの消えた窓", "遠い汽笛", "帰り道"];
/** 章 1 つぶんの本文。2 人が短く話し、地の文がはさまる。4 章に 1 つ、話し手の書かれていない台詞がある。 */
function chapterBody(a: string, b: string, n: number): string {
  const place = SCENES[n % SCENES.length];
  return [
    `　${place}のことを、${a}はまだよく覚えている。`,
    `「${b}、もう出かける時間だよ」と${a}が声をかけた。`,
    `　窓の外では、雲がゆっくりと流れていた。`,
    `「あと少しだけ。雲が切れるのを待っているんだ」と${b}が答えた。`,
    `　遠くで鐘の音。通りはまだ静かだった。`,
    n % 4 === 3 ? `「それなら、${n + 1}つ数えるあいだだけ待つよ」` : `「それなら、${n + 1}つ数えるあいだだけ待つよ」と${a}は笑った。`,
    `　ふたりはようやく上着を手に取った。`,
  ].join("\n");
}

function story(a: string, b: string, chapters: number, parts: string[] = []): string {
  const out: string[] = [];
  const perPart = parts.length ? Math.ceil(chapters / parts.length) : 0;
  for (let n = 0; n < chapters; n += 1) {
    if (perPart && n % perPart === 0) {
      const part = `第${kanji(n / perPart + 1)}部　${parts[n / perPart]}`;
      out.push(`${part}［＃「${part}」は大見出し］`, "");
    }
    const head = `第${kanji(n + 1)}章　${SCENES[n % SCENES.length]}`;
    out.push(`${head}［＃「${head}」は中見出し］`, "", chapterBody(a, b, n), "");
  }
  return out.join("\n");
}

export const SHELF: ShelfScene[] = [
  { title: "百二十の小さな話", text: story("千尋", "航", 119, ["春", "夏", "秋", "冬"]), judged: 60, made: 35, changed: [3, 4, 5, 20] },
  { title: "砂時計の町", text: story("紬", "理人", 6), judged: "all", made: 6, changed: [1, 3], m4b: "stale" },
  { title: "夜行列車の車掌", text: story("綾", "湊", 5), judged: "all", made: 5, m4b: "ready" },
  { title: "硝子の温室", text: story("葵", "蓮", 6), judged: "all", made: 2, halt: "failed" },
  { title: "雨音の図書室", text: story("栞", "陸", 6), judged: "all", made: 2, halt: "paused" },
  { title: "峠の茶屋", text: story("小春", "隼", 4), judged: 0, made: 0, failAt: 1 },
];
