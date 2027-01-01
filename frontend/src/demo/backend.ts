/** 試し版のサーバー役。backend/workspace.py と同じ答えを、ブラウザの中だけで作る。
 *  ファイルは読むだけで、通信は 1 つもしない。声はブラウザの読み上げ（Web Speech API）で、
 *  「作る」の進み具合は見本（束ごとに時間を置いて進める）。 */
import { connectHost, createPrefs, ForgeError } from "@forge/kit";
import type { CastRow } from "../cv/api";
import type { ActivityItem, Autocast, Backend, ChapterState, GenerateBody, Progress, Scope, Speaker, UiPrefs, VoiceList, WorkDetail, WorkSummary } from "../api";
import { attentionItems, cleanTitle, guessTitle, importBytes } from "../core/book";
import { ImportFailure, type Book, type Utterance } from "../core/types";
import { splitBook } from "../core/utterances";
import { createDemoCv } from "./cv";
import { createDemoCast } from "./cast";
import { SAMPLE_NAME, SAMPLE_TEXT } from "./sample";

interface DemoWork {
  id: string; title: string; created: number; book: Book; per: Utterance[][];
  made: number[];          // 章ごとの、できた発話の数
  scope: Scope; batch: number; pause: number; voice: string;
  timer: number; stopping: boolean; paused: boolean;
  spent: number; counted: number;  // 実測（秒・発話）
  sample: boolean;                 // 見本の文章（話者の台本がある）
}

const works = new Map<string, DemoWork>();
let sequence = 0;
const fail = (code: string, status = 422): never => { throw new ForgeError(code, "", status); };
const get = (id: string): DemoWork => works.get(id) ?? fail("not_found", 404);
const running = (work: DemoWork): boolean => work.timer !== 0;

function plan(work: DemoWork): void {
  const us = splitBook(work.book);
  work.per = work.book.chapters.map(() => []);
  for (const u of us) work.per[u.chapter].push(u);
  work.made = work.per.map((list, index) => Math.min(work.made[index] ?? 0, list.length));
}

/** 「まず 1 章」の範囲。短い章は累計5発話までまとめ、最終章は残す。 */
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
  const target = work.scope === "first" ? firstTarget(work) : real;
  const pending = target.filter((index) => !done(index));
  const alive = running(work);
  const states: ChapterState[] = work.per.map((list, index) => (!list.length ? "empty" : done(index) ? "done" : "none"));
  if (alive && pending.length) states[pending[0]] = "running";
  const allDone = real.length > 0 && real.every(done);
  const state: Progress["state"] = alive ? (work.stopping ? "stopping" : "running") : allDone ? "done" : work.paused && pending.length ? "paused" : "idle";
  const rate = work.counted && work.spent > 0 ? work.spent / work.counted : null;
  const targetTotal = target.reduce((sum, index) => sum + work.per[index].length, 0);
  const targetDone = target.reduce((sum, index) => sum + work.made[index], 0);
  const allLeft = real.reduce((sum, index) => sum + work.per[index].length - work.made[index], 0);
  const items = attentionItems(work.book);
  const chaptersDone = real.filter(done).length;
  return {
    id: work.id, title: work.title, created: work.created, format: work.book.format,
    state: alive ? "generating" : allDone ? "done" : state === "paused" ? "paused" : chaptersDone ? "partial" : "imported",
    chars: work.book.text.length, ruby_count: work.book.ruby.length,
    chapters_total: real.length, chapters_done: chaptersDone, preview_chapters: firstTarget(work).length,
    utterances_total: real.reduce((sum, index) => sum + work.per[index].length, 0),
    attention: items.filter((item) => !item.resolved).length, attention_items: items,
    chapters: work.book.chapters.map((chapter, index) => ({
      index, title: chapter.title, part: chapter.part, chars: chapter.end - chapter.start, utterances: work.per[index].length, state: states[index],
    })),
    voice_id: work.voice, settings: { batch_size: work.batch, pause_ms: work.pause },
    progress: {
      state, scope: work.scope, chapter_now: pending.length ? pending[0] : null,
      chapters_done: target.filter(done).length, chapters_target: target.length,
      utterances_done: targetDone, utterances_target: targetTotal,
      eta_sec: rate && alive ? Math.round(rate * (targetTotal - targetDone)) : null,
      rest_sec: rate ? Math.round(rate * allLeft) : null, wait: null, error: null,
    },
    m4b_ready: false, fake_audio: false,
  };
}

const summary = (work: DemoWork): WorkSummary => {
  const d = detail(work);
  return { id: d.id, title: d.title, created: d.created, state: d.state, chars: d.chars, chapters_total: d.chapters_total, chapters_done: d.chapters_done, attention: d.attention, fake_audio: false, progress: d.progress };
};

function add(name: string, book: Book, sample = false): WorkDetail {
  sequence += 1;
  const work: DemoWork = {
    id: `demo-${sequence}`, title: guessTitle(name, book), created: Date.now() / 1000, book, per: [], made: [],
    scope: "first", batch: 50, pause: 350, voice: "", timer: 0, stopping: false, paused: false, spent: 0, counted: 0, sample,
  };
  plan(work);
  works.set(work.id, work);
  return detail(work);
}

/** 見本の進み具合。束（batch 個の発話）ごとに時間を置く。長い本でも全体が 40 秒ほどで終わる速さにする。 */
function start(work: DemoWork, body: GenerateBody): void {
  if (running(work)) fail("busy", 409);
  work.scope = body.scope;
  if (body.batch_size) work.batch = body.batch_size;
  if (body.pause_ms !== undefined) work.pause = body.pause_ms;
  if (body.voice_id !== undefined) work.voice = body.voice_id;
  work.stopping = false;
  work.paused = false;
  const real = work.per.map((list, index) => (list.length ? index : -1)).filter((index) => index >= 0);
  const target = work.scope === "first" ? firstTarget(work) : real;
  const left = target.reduce((sum, index) => sum + Math.ceil((work.per[index].length - work.made[index]) / work.batch), 0);
  const delay = Math.max(90, Math.min(1100, 40000 / Math.max(1, left)));
  const tick = () => {
    work.timer = 0;
    if (work.stopping) { work.stopping = false; work.paused = true; return; }
    const index = target.find((chapter) => work.made[chapter] < work.per[chapter].length);
    if (index === undefined) return;
    const step = Math.min(work.batch, work.per[index].length - work.made[index]);
    work.made[index] += step;
    work.spent += delay / 1000;
    work.counted += step;
    if (target.some((chapter) => work.made[chapter] < work.per[chapter].length)) work.timer = setTimeout(tick, delay) as unknown as number;
  };
  work.timer = setTimeout(tick, delay) as unknown as number;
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
    if (running(work)) fail("busy", 409);
    change(work);
    plan(work);
    return detail(work);
  };
  const cast = createDemoCast((id) => {
    const work = get(id);
    return { book: work.book, utterances: work.per.flat(), sample: work.sample, rate: work.counted && work.spent > 0 ? work.spent / work.counted : null };
  });
  const cv = createDemoCv(cast);
  // おまかせ配役の見本。本番と同じ形の答えを返し、声は試し版の CV スタジオの口で 1 人ずつ作る（サーバー役が続けて進める）。
  const casts = new Map<string, Autocast & { stop: boolean }>();
  const castTargets = async (id: string) => castDone(id) ? (await cv.castVoices(id)).characters.filter((row) => row.lines > 0 && !row.cv) : [];
  const castDone = (id: string) => cast.overview(id).state === "succeeded";
  const castStatus = async (id: string): Promise<Autocast> => {
    get(id);
    const { stop: _stop, ...now } = casts.get(id) ?? { state: "none" as const, phase: "" as const, done: 0, total: 0, now: "", made: [], skipped: [], targets: 0, next: 0, error: null, stop: false };
    const targets = now.state === "running" || now.state === "stopping" ? now.targets : (await castTargets(id)).length;
    return { ...now, made: [...now.made], skipped: [...now.skipped], targets, next: Math.min(40, targets) };
  };
  async function runCast(id: string, people: CastRow[]): Promise<void> {
    const job = casts.get(id)!;
    for (const person of people) {
      if (job.stop) { job.skipped.push({ character_id: person.id, name: person.name, reason: "stopped" }); continue; }
      Object.assign(job, { phase: "voicing", now: person.name });
      try {
        let draft = await cv.startDraft({ method: "description", description: `${person.name}に合う、聞き取りやすい声。`, name: `${person.name}の声` });
        while (draft.state === "running") { await sleep(250); draft = await cv.draft(draft.id); }
        draft = await cv.saveDraft(draft.id, { name: `${person.name}の声`, assign_to: { work_id: id, character_id: person.id } });
        while (draft.state === "saving") { await sleep(150); draft = await cv.draft(draft.id); }
        if (draft.state !== "saved" || !draft.cv_id) throw new Error("voice_failed");
        job.made.push({ character_id: person.id, name: person.name, cv_id: draft.cv_id, cv_name: `${person.name}の声` });
      } catch { job.skipped.push({ character_id: person.id, name: person.name, reason: "voice_failed" }); }
      job.done += 1;
    }
    Object.assign(job, { state: job.stop ? "interrupted" : "done", phase: "", now: "", stop: false });
  }
  return {
    autocast: {
      get: castStatus,
      async start(id, body = {}) {
        get(id);
        if (casts.get(id)?.state === "running" || casts.get(id)?.state === "stopping") fail("busy", 409);
        const people = (await castTargets(id)).slice(0, Math.max(1, Math.min(40, body.max_people ?? 40)));
        if (!people.length) fail("nothing_to_cast", 409);
        casts.set(id, { state: "running", phase: "profiling", done: 0, total: people.length, now: "", made: [], skipped: [], targets: people.length, next: 0, error: null, stop: false });
        void runCast(id, people);
        return castStatus(id);
      },
      async stop(id) {
        const job = casts.get(id);
        if (job && job.state === "running") Object.assign(job, { state: "stopping", stop: true });
        return castStatus(id);
      },
    },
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
        const d = detail(work);
        if (d.state === "generating" || d.state === "paused" || d.state === "failed") {
          items.push({ kind: "narration", id: work.id, work_id: work.id, title: work.title, state: d.state === "generating" ? "running" : d.state,
            progress: d.progress.utterances_target ? d.progress.utterances_done / d.progress.utterances_target : null, error: d.progress.error });
        }
        const casting = casts.get(work.id);
        if (casting && (casting.state === "running" || casting.state === "stopping")) {
          items.push({ kind: "autocast", id: `autocast-${work.id}`, work_id: work.id, title: work.title, state: "running", phase: casting.phase,
            progress: casting.total ? casting.done / casting.total : null });
        }
        const analysis = cast.overview(work.id).state;
        if (analysis === "running" || analysis === "queued" || analysis === "interrupted" || analysis === "failed") {
          items.push({ kind: "analysis", id: `analysis-${work.id}`, work_id: work.id, title: work.title, progress: null,
            state: analysis === "interrupted" ? "paused" : analysis === "failed" ? "failed" : "running" });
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
    list: async () => [...works.values()].map((work) => ({ ...summary(work), speakers: cast.overview(work.id) })).reverse(),
    async importFile(file) {
      try { return add(file.name, await importBytes(file.name, new Uint8Array(await file.arrayBuffer()))); }
      catch (error) { throw new ForgeError(error instanceof ImportFailure ? error.code : "import_failed", "", 422); }
    },
    importSample: async () => add(SAMPLE_NAME, await importBytes(SAMPLE_NAME, new TextEncoder().encode(SAMPLE_TEXT)), true),
    detail: async (id) => ({ ...detail(get(id)), speakers: cast.overview(id) }),
    renameWork: async (id, title) => { const work = get(id); work.title = cleanTitle(title); return detail(work); },
    deleteWork: async (id) => { const work = get(id); clearTimeout(work.timer); cast.forget(id); works.delete(id); },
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
    }),
    generate: async (id, body) => { const work = get(id); start(work, body); return detail(work); },
    stop: async (id) => { const work = get(id); if (running(work)) work.stopping = true; return detail(work); },
    speaker,
  };
}
