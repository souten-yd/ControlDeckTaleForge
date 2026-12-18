// 画面のビルド。TaleForge の画面（app.js / app.css）を作る。Forge UI Kit（vendor/forge-kit.*）は
// SonicForge 正本の写しで、ここでは作らない（版と sha256 を確かめるだけ）。
//
// 取得はしない。esbuild・typescript はリポジトリ直下の node_modules から読む
// （ControlDeck 本体の frontend/node_modules への symlink で足りる）。成果物はコミットする。
//
//   node frontend/build.mjs               作る
//   node frontend/build.mjs --check       型・辞書（日英の過不足）・キットの写しを確かめ、コミット済みの成果物と比べる
//   node frontend/build.mjs --demo <out>  1 枚で完結する試し版の HTML を <out> へ書く（ブラウザの中だけで動く）
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(join(here, "build.mjs"));
let esbuild;
try { esbuild = require("esbuild"); }
catch {
  console.error("esbuild が見つかりません。リポジトリ直下に node_modules を置いてください（ControlDeck の frontend/node_modules への symlink で足ります。取得は不要です）。");
  process.exit(2);
}
const check = process.argv.includes("--check");
const demoAt = process.argv.indexOf("--demo");
const demoOut = demoAt >= 0 ? process.argv[demoAt + 1] : null;
const read = (name) => readFileSync(join(here, name), "utf8");
const outputs = ["app.js", "app.css"];
const before = Object.fromEntries(outputs.map((name) => [name, existsSync(join(here, name)) ? read(name) : null]));

// キットの写しが正本の版と同じ中身か（写した側では編集しない）。
const kit = JSON.parse(read("vendor/forge-kit.json"));
for (const [name, expected] of Object.entries(kit.files)) {
  const actual = createHash("sha256").update(readFileSync(join(here, "vendor", name))).digest("hex");
  if (actual !== expected) { console.error(`vendor/${name} が forge-kit.json の sha256 と合いません（正本から写し直してください）`); process.exit(1); }
}

if (check) {
  const tsc = spawnSync(process.execPath, [require.resolve("typescript/bin/tsc"), "-p", join(here, "tsconfig.json")], { stdio: "inherit" });
  if (tsc.status !== 0) process.exit(tsc.status ?? 1);
}

const fromKit = {
  name: "forge-kit-globals",
  setup(build) {
    const map = { "react": "ForgeKit.React", "react-dom/client": "ForgeKit.ReactDOMClient", "react/jsx-runtime": "ForgeKit.ReactJsxRuntime", "@forge/kit": "ForgeKit" };
    build.onResolve({ filter: /^(react|react-dom\/client|react\/jsx-runtime|@forge\/kit)$/ }, (args) => ({ path: args.path, namespace: "forge-kit" }));
    build.onLoad({ filter: /.*/, namespace: "forge-kit" }, (args) => ({ contents: `module.exports = ${map[args.path]};`, loader: "js" }));
  },
};
const common = {
  bundle: true, minify: true, legalComments: "none", target: ["es2021", "safari15"], charset: "utf8",
  logLevel: "warning", define: { "process.env.NODE_ENV": '"production"' }, jsx: "automatic", format: "iife", plugins: [fromKit],
};
const inlineSafe = (name, text) => {
  // サーバーは <script> / <style> の中へそのまま差し込む。閉じタグが混ざると HTML が壊れる。
  if (/<\/script|<!--|<\/style/i.test(text)) { console.error(`${name} に </script・<!--・</style が含まれています`); process.exit(1); }
  return text;
};

await esbuild.build({ ...common, entryPoints: [join(here, "src/main.tsx")], outfile: join(here, "app.js") });
await esbuild.build({ ...common, plugins: [], entryPoints: [join(here, "src/app.css")], outfile: join(here, "app.css") });
for (const name of outputs) inlineSafe(name, read(name));

if (demoOut) {
  const built = await esbuild.build({ ...common, entryPoints: [join(here, "src/demo/main.tsx")], write: false });
  const page = read("index.html")
    .replace(/<!--[\s\S]*?-->\s*/g, "")
    .replace("<title>TaleForge</title>", "<title>TaleForge 試し版</title>")
    .replace('<link rel="stylesheet" href="vendor/forge-kit.css">', () => `<style>${inlineSafe("forge-kit.css", read("vendor/forge-kit.css"))}</style>`)
    .replace('<link rel="stylesheet" href="app.css">', () => `<style>${read("app.css")}</style>`)
    .replace('<script src="vendor/forge-kit.js"></script>', () => `<script>${inlineSafe("forge-kit.js", read("vendor/forge-kit.js"))}</script>`)
    .replace('<script src="app.js"></script>', () => `<script>${inlineSafe("demo.js", built.outputFiles[0].text)}</script>`);
  if (/(src|href)\s*=\s*["'](https?:)?\/\//i.test(page) || /<link|<script src/i.test(page)) { console.error("試し版の HTML に外部の読み込みが残っています"); process.exit(1); }
  writeFileSync(demoOut, page);
  console.log(`${demoOut}\t${Buffer.byteLength(page)} bytes`);
}

if (check) {
  // 辞書の検査: 日英の過不足と、画面が文字列で直接使っているのに辞書に無いキー。
  const used = new Set();
  const walk = (dir) => { for (const name of readdirSync(join(here, dir), { withFileTypes: true })) {
    if (name.isDirectory()) walk(join(dir, name.name));
    else if (/\.tsx?$/.test(name.name)) for (const match of read(join(dir, name.name)).matchAll(/\bt\(\s*"([^"]+)"/g)) used.add(match[1]);
  } };
  walk("src");
  const probe = `globalThis.fetch=()=>Promise.reject(new Error("no network in the dictionary probe"));\n` +
    read("vendor/forge-kit.js") + "\n;" + read("app.js") +
    `\n;setTimeout(()=>process.exit(0),0);const m=ForgeKit.missingMessages();if(m.ja.length||m.en.length){console.error("辞書の過不足",JSON.stringify(m));process.exit(1)}` +
    `const miss=${JSON.stringify([...used])}.filter((k)=>!ForgeKit.hasMessage(k));if(miss.length){console.error("辞書に無いキー: "+miss.join(", "));process.exit(1)}`;
  const scratch = mkdtempSync(join(tmpdir(), "taleforge-ui-check-"));
  writeFileSync(join(scratch, "probe.cjs"), probe);
  const run = spawnSync(process.execPath, [join(scratch, "probe.cjs")], { stdio: "inherit" });
  rmSync(scratch, { recursive: true, force: true });
  if (run.status !== 0) process.exit(run.status ?? 1);
  const stale = outputs.filter((name) => before[name] !== read(name));
  if (stale.length) { console.error(`コミット済みの成果物がソースと合っていません: ${stale.join(", ")}（node frontend/build.mjs を実行してコミットしてください）`); process.exit(1); }
}
for (const name of outputs) console.log(`${name}\t${readFileSync(join(here, name)).length} bytes`);
