// TF-I08 (d) の相棒。取り込み・発話の分割・要対応の印の TypeScript 版（frontend/src/core）を、
// Python 側と同じ入力で動かして結果を JSON で返す。使い方: node parity_runner.mjs <cases.json> <out.json>
// TXT は node の中で、EPUB は DOMParser が要るので Chrome（headless）の中で動かす。
// Chrome が無ければ EPUB の件は動かさず、その旨を out.json の "epub_skipped" に書く（黙って通さない）。
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");
const require = createRequire(join(root, "frontend", "build.mjs"));
const esbuild = require("esbuild");

const entry = `
import { importBytes, attentionItems, guessTitle } from "./core/book";
import { splitBook } from "./core/utterances";
export async function run(c) {
  const bytes = Uint8Array.from(atob(c.b64), (ch) => ch.charCodeAt(0));
  const out = { name: c.name };
  try {
    const book = await importBytes(c.filename, bytes);
    if (c.reading_dict) book.reading_dict = c.reading_dict;
    out.book = { format: book.format, text: book.text, ruby: book.ruby, reading_entries: book.reading_entries,
      chapters: book.chapters, chapters_need_review: book.chapters_need_review, warnings: book.warnings };
    out.title = guessTitle(c.filename, book);
    out.utterances = splitBook(book, c.max_chars || undefined);
    out.attention = attentionItems(book);
  } catch (error) { out.error = String(error && error.code || error); }
  return out;
}`;
const built = await esbuild.build({
  stdin: { contents: entry, resolveDir: join(root, "frontend", "src"), loader: "js" },
  bundle: true, write: false, format: "iife", globalName: "TF", platform: "neutral", target: "es2021", logLevel: "error",
});
const code = built.outputFiles[0].text;

const cases = JSON.parse(readFileSync(process.argv[2], "utf8"));
const results = [];
let epubSkipped = null;
const node = new Function(`${code}; return TF;`)();
const epub = cases.filter((c) => c.filename.endsWith(".epub"));
for (const c of cases) if (!c.filename.endsWith(".epub")) results.push(await node.run(c));

if (epub.length) {
  const chrome = process.env.TF_CHROME || ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"].find(existsSync);
  if (!chrome) epubSkipped = "no Chrome found (set TF_CHROME)";
  else {
    const { chromium } = require("playwright-core");
    const browser = await chromium.launch({ executablePath: chrome, headless: true, args: ["--no-sandbox"] });
    try {
      const page = await browser.newPage();
      await page.setContent("<!doctype html><title>parity</title>");
      await page.addScriptTag({ content: code });
      for (const c of epub) results.push(await page.evaluate((arg) => TF.run(arg), c));
    } finally { await browser.close(); }
  }
}
writeFileSync(process.argv[3], JSON.stringify({ results, epub_skipped: epubSkipped }));
