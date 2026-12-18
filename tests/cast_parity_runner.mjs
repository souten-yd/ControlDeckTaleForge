// tests/test_cast_parity.py の相棒。試し版の「人物と声」（frontend/src/demo/cast.ts）と進み具合の計算（cast/progress.ts）を、
// Python 側と同じ入力で node の中で動かし、答えの形と決まった中身を JSON で返す。使い方: node cast_parity_runner.mjs <in.json> <out.json>
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(join(root, "frontend", "build.mjs"));
const esbuild = require("esbuild");

const entry = `
import { importBytes } from "./core/book";
import { splitBook } from "./core/utterances";
import { createDemoCast } from "./demo/cast";
import { computeProgress } from "./cast/progress";
export { importBytes, splitBook, createDemoCast, computeProgress };`;
// @forge/kit は画面の枠。ここで要るのは ForgeError だけなので、同じ形の代役を置く。
const stub = { name: "kit-stub", setup(build) {
  build.onResolve({ filter: /^@forge\/kit$/ }, (a) => ({ path: a.path, namespace: "kit-stub" }));
  build.onLoad({ filter: /.*/, namespace: "kit-stub" }, () => ({ contents: "export class ForgeError extends Error { constructor(code, message, status) { super(code); this.code = code; this.status = status; } }", loader: "js" }));
} };
const built = await esbuild.build({
  stdin: { contents: entry, resolveDir: join(root, "frontend", "src"), loader: "js" },
  bundle: true, write: false, format: "iife", globalName: "TF", platform: "neutral", target: "es2021", logLevel: "error", plugins: [stub],
});
const TF = new Function(`${built.outputFiles[0].text}; return TF;`)();
// 試し版の 380ms ごとの進みを待たずに済ませる。
globalThis.setTimeout = (fn) => setImmediate(fn);

const input = JSON.parse(readFileSync(process.argv[2], "utf8"));
const bytes = Uint8Array.from(atob(input.b64), (ch) => ch.charCodeAt(0));
const book = await TF.importBytes("story.txt", bytes);
const utterances = TF.splitBook(book);
const cast = TF.createDemoCast(() => ({ book, utterances, rate: null, sample: false }));
const W = "w";
const out = { progress: input.progress.map((c) => TF.computeProgress(c.stages, c.stage, c.tracking, c.per_stage, c.estimate)) };

out.status_none = await cast.status(W);
await cast.start(W, { tracking: true });
for (let i = 0; i < 100000; i += 1) {
  out.status_running ??= (await cast.status(W)).state === "running" && (await cast.status(W)).progress ? await cast.status(W) : undefined;
  if ((await cast.status(W)).state === "succeeded") break;
  await new Promise((r) => setImmediate(r));
}
out.status = await cast.status(W);
out.estimate = await cast.estimate(W, true);
out.overview = cast.overview(W);
const all = await cast.lines(W, { limit: 1000 });
out.lines_shape = all.lines[0];
out.lines_top = Object.keys(all);
out.attention = await cast.attention(W, 200);
out.characters = (await cast.characters(W)).characters;
// 台詞ごとの前後（発話の id で突き合わせる）
out.context = {};
for (const row of all.lines) out.context[row.utt_id] = await cast.context(W, row.utt_id);
// 直し: AI の案のまま確定 → 周りは候補にならない。話者を変える → 周りが候補になり、台詞の数が返る。
const queue = out.attention.lines;
const target = queue[0];
out.confirm = await cast.correct(W, target.utt_id, { speaker: target.speaker.id });
const other = out.characters.find((c) => c.id !== target.speaker.id && c.lines > 0);
const mid = all.lines.find((l) => l.qid === "q0003") ?? all.lines[5];
const mine = out.characters.find((c) => c.id !== mid.speaker.id && c.lines > 0);
out.change = await cast.correct(W, mid.utt_id, { speaker: mine.id });
out.after_attention = await cast.attention(W, 200);
writeFileSync(process.argv[3], JSON.stringify(out));
