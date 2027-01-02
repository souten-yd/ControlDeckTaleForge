/** 試し版のサーバー役。backend/workspace.py と同じ答えを、ブラウザの中だけで作る。
 *  ファイルは読むだけで、通信は 1 つもしない。声はブラウザの読み上げ（Web Speech API）で、
 *  「作る」の進み具合は見本（束ごとに時間を置いて進める）。工程をつなぐのは demo/flow.ts（サーバー役）。 */
import { connectHost, createPrefs, ForgeError } from "@forge/kit";
import type { CastRow } from "../cv/api";
import type { ActivityItem, Autocast, Backend, ChapterState, Progress, Speaker, UiPrefs, VoiceList, WorkDetail, WorkSummary } from "../api";
import { attentionItems, cleanTitle, guessTitle, importBytes } from "../core/book";
import { ImportFailure, type Book, type Utterance } from "../core/types";
import { splitBook } from "../core/utterances";
import { createDemoCv } from "./cv";
import { createDemoCast } from "./cast";
import { createDemoFlow, type DemoRun, type FlowWork } from "./flow";
import { SAMPLE_NAME, SAMPLE_TEXT } from "./sample";
import { SHELF } from "./shelf";

interface DemoWork extends FlowWork {
  created: number; book: Book; per: Utterance[][];
  voice: string;
  sample: boolean;                 // 見本の文章（話者の台本がある）
}

const works = new Map<string, DemoWork>();
let sequence = 0;
const fail = (code: string, status = 422): never => { throw new ForgeError(code, "", status); };
const get = (id: string): DemoWork => works.get(id) ?? fail("not_found", 404);
/** 動いている間は、本の中身（名前・区切り・読み）を変えない。 */
const moving = (work: DemoWork): boolean => work.run?.state === "running" || work.run?.state === "stopping";

function plan(work: DemoWork): void {
  const us = splitBook(work.book);
  work.per = work.book.chapters.map(() => []);
  for (const u of us) work.per[u.chapter].push(u);
  work.made = work.per.map((list, index) => Math.min(work.made[index] ?? 0, list.length));
}

/** 「冒頭の試し」の範囲。短い章は累計5発話までまとめ、最終章は残す。 */
function firstTarget(work: DemoWork): number[] {
  const out: number[] = [];
  const real = work.per.flatMap((us, i) => us.length ? [i] : []);
  let count = 0;
  for (const index of real.slice(0, Math.max(1, real.length - 1))) {
    out.push(index);
    count += work.per[index].length;
    if (count >= 5) break;
  }
  return out;
}

function detail(work: DemoWork): WorkDetail {
  const real = work.per.map((list, index) => (list.length ? index : -1)).filter((index) => index >= 0);
  const done = (index: number) => work.made[index] >= work.per[index].length;
  const run: DemoRun | null = work.run;
  const states: ChapterState[] = work.per.map((list, index) => (!list.length ? "empty" : work.now?.chapter === index ? "running" : work.failed.has(index) ? "failed" : done(index) ? "done" : "none"));
  const allDone = real.length > 0 && real.every(done);
  const alive = work.now !== null;
  const state: Progress["state"] = alive ? (run?.state === "stopping" ? "stopping" : "running") : allDone ? "done" : "idle";
  const rate = work.counted && work.spent > 0 ? work.spent / work.counted : null;
  const allLeft = real.reduce((sum, index) => sum + work.per[index].length - work.made[index], 0);
  const items = attentionItems(work.book);
  const chaptersDone = real.filter(done).length;
  return {
    id: work.id, title: work.title, created: work.created, format: work.book.format,
    state: run && run.state !== "paused" && run.state !== "failed" ? "generating" : run?.state === "failed" ? "failed" : run?.state === "paused" ? "paused" : allDone ? "done" : chaptersDone ? "partial" : "imported",
    chars: work.book.text.length, ruby_count: work.book.ruby.length,
    chapters_total: real.length, chapters_done: chaptersDone, preview_chapters: firstTarget(work).length,
    utterances_total: real.reduce((sum, index) => sum + work.per[index].length, 0),
    attention: items.filter((item) => !item.resolved).length, attention_items: items,
    chapters: work.book.chapters.map((chapter, index) => ({
      index, title: chapter.title, part: chapter.part, chars: chapter.end - chapter.start, utterances: work.per[index].length, state: states[index],
    })),
    voice_id: work.voice, settings: { batch_size: work.batch, pause_ms: work.pause },
    progress: {
      state, scope: "all", chapter_now: work.now?.chapter ?? null,
      chapters_done: chaptersDone, chapters_target: real.length,
      utterances_done: work.now?.targetDone ?? 0, utterances_target: work.now?.target ?? 0,
      eta_sec: run?.eta_sec ?? null, rest_sec: rate ? Math.round(rate * allLeft) : null, wait: null, error: null,
    },
    m4b_ready: false, fake_audio: false,
  };
}

const summary = (work: DemoWork): WorkSummary => {
  const d = detail(work);
  return { id: d.id, title: d.title, created: d.created, state: d.state, chars: d.chars, chapters_total: d.chapters_total, chapters_done: d.chapters_done, attention: d.attention, fake_audio: false, progress: d.progress };
};

function add(name: string, book: Book, sample = false): DemoWork {
  sequence += 1;
  const work: DemoWork = {
    id: `demo-${sequence}`, title: guessTitle(name, book), created: Date.now() / 1000 + sequence / 1000, book, per: [], made: [],
    batch: 12, pause: 350, voice: "", spent: 0, counted: 0, sample,
    changed: new Set(), failed: new Set(), now: null, m4b: "none", voicesVisited: false, failOnce: null, run: null,
    sizes: () => work.per.map((list) => list.length),
    chapters: () => work.book.chapters.map((chapter) => ({ title: chapter.title, part: chapter.part })),
    preview: () => firstTarget(work),
  };
  plan(work);
  works.set(work.id, work);
  return work;
}

/* ── 試しの声（ブラウザの読み上げ） ─────────────────────────────────────── */
const synth = (): SpeechSynthesis | null => (typeof window !== "undefined" && "speechSynthesis" in window ? window.speechSynthesis : null);
const japaneseVoices = (): SpeechSynthesisVoice[] => (synth()?.getVoices() ?? []).filter((voice) => /^ja([-_]|$)/i.test(voice.lang));

function waitForVoices(): Promise<void> {
  const engine = synth();
  if (!engine || engine.getVoices().length) return Promise.resolve();
  return new Promise((resolve) => {
    const finish = () => { engine.removeEventListener?.("voiceschanged", finish); resolve(); };
    engine.addEventListener?.("voiceschanged", finish);
    setTimeout(finish, 1200);
  });
}

let session = 0;
function say(text: string, voiceId: string, token: number): Promise<"spoken" | "silent" | "stopped"> {
  const engine = synth();
  if (!engine) return Promise.resolve("silent");
  return new Promise((resolve) => {
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "ja-JP";
    const voice = japaneseVoices().find((item) => item.voiceURI === voiceId) ?? japaneseVoices()[0];
    if (voice) utterance.voice = voice;
    let started = false, settled = false;
    const finish = (value: "spoken" | "silent" | "stopped") => { if (settled) return; settled = true; clearTimeout(guard); resolve(token === session ? value : "stopped"); };
    utterance.onstart = () => { started = true; };
    utterance.onend = () => finish(started ? "spoken" : "silent");
    utterance.onerror = (event) => finish(event.error === "interrupted" || event.error === "canceled" ? "stopped" : "silent");
    // 音が出ないブラウザ（声が無い・許可が無い）では onstart が来ない。待ち続けない。
    const guard = setTimeout(() => { if (!started) { engine.cancel(); finish("silent"); } }, 2500);
    engine.speak(utterance);
  });
}
const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** 読み上げが 1 回でも音にならなかったら true（画面に 1 文で知らせる）。 */
const speechState = { silent: false };

const speaker: Speaker = {
  supported: () => synth() !== null,
  async play(workId, chapter, voiceId, onLine) {
    const work = get(workId);
    const lines = work.per[chapter] ?? [];
    session += 1;
    const token = session;
    synth()?.cancel();
    speechState.silent = false;
    for (let index = 0; index < lines.length; index += 1) {
      if (token !== session) return;
      onLine(lines[index].text, index, lines.length);
      const result = speechState.silent ? "silent" : await say(lines[index].speak, voiceId, token);
      if (result === "stopped" || token !== session) return;
      if (result === "silent") { speechState.silent = true; await sleep(Math.min(4000, 400 + lines[index].speak.length * 90)); }
      else await sleep(work.pause);
    }
  },
  preview(voiceId) {
    session += 1;
    synth()?.cancel();
    void say("こんにちは。この声で、本を読み上げます。", voiceId, session);
  },
  stop() { session += 1; synth()?.cancel(); },
  silent: () => speechState.silent,
};

export function createDemoBackend(): Backend {
  const host = connectHost({ title: "TaleForge", standaloneGraceMs: 300 });
  let saved: UiPrefs = { expert: false, locale: "", narrator_voice_id: "", llm_model: "" };
  const edit = (id: string, change: (work: DemoWork) => void): WorkDetail => {
    const work = get(id);
    if (moving(work)) fail("busy", 409);
    change(work);
    plan(work);
    return detail(work);
  };
  // 話者が変わった行は別の声で読み直しになる: できている章は「作り直しが要る」になる（前の音は残る）。
  const restale = (id: string, chapters: number[]): void => {
    const work = works.get(id);
    if (!work) return;
    for (const index of chapters) if (work.made[index] >= work.per[index].length && work.per[index].length) { work.changed.add(index); if (work.m4b === "ready") work.m4b = "stale"; }
  };
  const cast = createDemoCast((id) => {
    const work = get(id);
    return { book: work.book, utterances: work.per.flat(), sample: work.sample, rate: work.counted && work.spent > 0 ? work.spent / work.counted : null };
  }, restale);
  const cv = createDemoCv(cast);
  // おまかせ配役の見本。本番と同じ形の答えを返し、声は試し版の CV スタジオの口で 1 人ずつ作る（サーバー役の流れが続けて進める）。
  const casts = new Map<string, Autocast & { stop: boolean }>();
  const castJob = (id: string) => {
    let job = casts.get(id);
    if (!job) { job = { state: "none", phase: "", done: 0, total: 0, now: "", made: [], skipped: [], targets: 0, next: 0, error: null, stop: false }; casts.set(id, job); }
    return job;
  };
  const castDone = (id: string) => cast.overview(id).state === "succeeded";
  const castTargets = async (id: string) => castDone(id) ? (await cv.castVoices(id)).characters.filter((row) => row.lines > 0 && !row.cv) : [];
  const castStatus = async (id: string): Promise<Autocast> => {
    get(id);
    const { stop: _stop, ...now } = castJob(id);
    const targets = now.state === "running" ? now.total - now.done : (await castTargets(id)).length;
    return { ...now, made: [...now.made], skipped: [...now.skipped], targets, next: Math.min(40, targets) };
  };
  async function makeVoice(id: string, person: CastRow): Promise<string | null> {
    try {
      let draft = await cv.startDraft({ method: "description", description: `${person.name}に合う、聞き取りやすい声。`, name: `${person.name}の声` });
      while (draft.state === "running") { await sleep(250); draft = await cv.draft(draft.id); }
      draft = await cv.saveDraft(draft.id, { name: `${person.name}の声`, assign_to: { work_id: id, character_id: person.id } });
      while (draft.state === "saving") { await sleep(150); draft = await cv.draft(draft.id); }
      return draft.state === "saved" && draft.cv_id ? draft.cv_id : null;
    } catch { return null; }
  }
  const flow = createDemoFlow({ get, all: () => [...works.values()], cast, cv, autocast: castJob, voice: makeVoice });
  const listed = async (work: DemoWork): Promise<WorkSummary> => ({ ...summary(work), speakers: cast.overview(work.id), flow: await flow.brief(work) });

  /** 見本の本棚: いろいろな進み具合の本を、待たずに並べる（画面の確認用）。 */
  async function seedShelf(): Promise<void> {
    for (const scene of SHELF) {
      if ([...works.values()].some((work) => work.title === scene.title)) continue;
      const work = add(`${scene.title}.txt`, await importBytes(`${scene.title}.txt`, new TextEncoder().encode(scene.text)));
      work.title = scene.title;   // 本文は章から始まる（題は別に付ける）
      const real = work.per.flatMap((list, index) => (list.length ? [index] : []));
      const judged = scene.judged === "all" ? real : real.slice(0, scene.judged);
      if (judged.length) cast.instant(work.id, judged.length < real.length ? judged : null);
      // 読み上げまで進んだ本は、人物の声も決めてある（声を付けると章が「変わった」になるので、先に付ける）。
      if (scene.made && scene.judged === "all") {
        const people = (await cv.castVoices(work.id)).characters.filter((row) => row.lines > 0 && !row.cv);
        await Promise.all(people.map((person) => makeVoice(work.id, person)));
        work.changed.clear();
      }
      for (const index of real.slice(0, scene.made)) work.made[index] = work.per[index].length;
      for (const index of scene.changed ?? []) work.changed.add(real[index]);
      if (scene.made) { work.spent = 30; work.counted = 100; work.voicesVisited = true; }
      work.m4b = scene.m4b ?? "none";
      if (scene.halt) {
        const at = real[scene.made];
        if (scene.halt === "failed" && at !== undefined) work.failed.add(at);
        work.run = {
          id: `demo-seed-${work.id}`, state: scene.halt, range: { from: "speakers", to: "export", mode: "continue", part: null, chapters: "all", people: null },
          step: "narration", part: null, ahead: 0, progress: scene.made / real.length, eta_sec: null, wait: null,
          error: scene.halt === "failed" ? { code: "chapter_failed" } : null, started: Date.now() / 1000, stop: false, finished: ["speakers", "voices"], left: null, resumedFrom: null,
        };
      }
      if (scene.failAt !== undefined) work.failOnce = real[scene.failAt] ?? null;
    }
  }
  return {
    seedShelf,
    flow,
    autocast: { get: castStatus },
    demo: true,
    host,
    cast,
    cv,
    // 試し版はブラウザの中だけで動く（読み取りはその場で終わる）。「状況」は本番と同じ形で出す。
    imports: async () => [],
    importStatus: async () => fail("not_found", 404),
    dismissImport: async () => ({}),
    async activity() {
      const items: ActivityItem[] = [];
      for (const work of works.values()) {
        const run = work.run;
        if (run) {
          items.push({ kind: "flow", id: run.id, work_id: work.id, title: work.title, state: run.state === "stopping" ? "running" : run.state,
            progress: run.progress, step: run.step, from: run.range.from, to: run.range.to, stopping: run.state === "stopping",
            error: run.state === "failed" && run.error && typeof run.error === "object" ? run.error : null });
        }
      }
      for (const draft of await cv.drafts()) {
        items.push({ kind: "voice", id: draft.id, draft_id: draft.id, title: draft.input.name ?? draft.context.for_person?.name ?? "", progress: null,
          phase: draft.state === "saving" ? "saving" : draft.progress?.phase,
          state: draft.state === "ready" ? "waiting_choice" : draft.state === "failed" ? "failed" : "running", error: draft.error });
      }
      return { items, running: items.filter((item) => item.state === "running").length, attention: items.filter((item) => item.state === "failed" || item.state === "waiting_choice").length };
    },
    prefs: createPrefs<UiPrefs>({ defaults: saved, load: async () => saved, save: async (value) => { saved = { ...value }; } }),
    // 試し版は LLM を呼ばない。選ぶ欄の形だけを見せる（見本の 2 つ）。
    llmModels: async () => ({ source: "demo", selected: saved.llm_model, recommended: "sample-large", removed: null, reason: null, models: [
      { alias: "sample-large", display_name: "見本の LLM（大）", runtime: "llama.cpp", loaded: true, thinking: true, vision: false, context_tokens: 131072, accuracy: 0.95 },
      { alias: "sample-small", display_name: "見本の LLM（小）", runtime: "strata", loaded: false, thinking: false, vision: false, context_tokens: 32768 },
    ] }),
    async voices(): Promise<VoiceList> {
      await waitForVoices();
      const list = japaneseVoices().map((voice) => ({ id: voice.voiceURI, name: voice.name }));
      return { source: "browser", voices: list, default: list[0]?.id ?? "" };
    },
    list: async () => Promise.all([...works.values()].reverse().map(listed)),
    async importFile(file) {
      try { return detail(add(file.name, await importBytes(file.name, new Uint8Array(await file.arrayBuffer())))); }
      catch (error) { throw new ForgeError(error instanceof ImportFailure ? error.code : "import_failed", "", 422); }
    },
    importSample: async () => detail(add(SAMPLE_NAME, await importBytes(SAMPLE_NAME, new TextEncoder().encode(SAMPLE_TEXT)), true)),
    detail: async (id) => ({ ...detail(get(id)), speakers: cast.overview(id) }),
    renameWork: async (id, title) => { const work = get(id); work.title = cleanTitle(title); return detail(work); },
    deleteWork: async (id) => { const work = get(id); if (flow.active(work)) fail("busy", 409); work.run = null; flow.forgetWork(id); cast.forget(id); works.delete(id); },
    async resolve(id, itemId, options = {}) {
      const work = get(id);
      const items = attentionItems(work.book);
      const item = items.find((candidate) => candidate.id === itemId) ?? fail("not_found", 404);
      const resolved = new Set(work.book.resolved || []);
      if (item.kind === "reading_conflict") {
        if (!options.reading || !item.readings?.some((reading) => reading.reading === options.reading)) fail("invalid_request");
        const surface = item.surface ?? "";
        work.book.reading_dict = [...(work.book.reading_dict || []).filter((entry) => entry.surface !== surface),
          { surface, reading: options.reading!, source: "ruby_conflict", decided_by: "local" }];
        plan(work);  // 読みが変わると発話の speak も変わる
      } else if (options.sameKind) {
        for (const other of items) if (other.kind === item.kind) resolved.add(other.id);
      } else resolved.add(itemId);
      work.book.resolved = [...resolved];
      return detail(work);
    },
    renameChapter: async (id, index, title) => edit(id, (work) => {
      if (!work.book.chapters[index]) fail("not_found", 404);
      work.book.chapters[index].title = cleanTitle(title, `第${index + 1}章`);
    }),
    mergeChapter: async (id, index) => edit(id, (work) => {
      const chapters = work.book.chapters;
      if (index < 1 || index >= chapters.length) fail("not_found", 404);
      chapters[index - 1].end = chapters[index].end;
      chapters.splice(index, 1);
      // つなげた章は作り直し（本番と同じ）。
      work.made.splice(index, 1);
      work.made[index - 1] = 0;
      work.changed.clear(); work.failed.clear();
    }),
    // 行ごとの取り直しは、台本つきの再生（本番の音）から頼む。試し版には台本が無いので、何もしない。
    generate: async (id) => detail(get(id)),
    stop: async (id) => detail(get(id)),
    speaker,
  };
}
