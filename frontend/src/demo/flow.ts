/** 試し版のサーバー役: 制作の流れ（docs/08-production-flow.md）。本番と同じ形の答えを、ブラウザの中だけで作る。
 *  工程をつなぐのは、ここ（サーバー役）。画面は頼む・止める・読むだけで、本番と同じ口しか使わない。
 *  状態の移り変わり（順番待ち → 実行 → 止める → 続きから → 完了）・失敗・章や声が変わった本を再現できる。 */
import { ForgeError } from "@forge/kit";
import type { Autocast } from "../api";
import type { CastRow, CvApi } from "../cv/api";
import { PARTS, STEPS, stepIndex, type Flow, type FlowApi, type FlowBrief, type FlowChapter, type FlowRange, type FlowRun, type FlowStep, type LineItem, type Plan, type PlanStep, type StepId } from "../flow/api";
import type { CastApi } from "../cast/api";
import type { DemoCastEngine } from "./cast";

/** 流れが読み書きする、本 1 冊ぶんの見本の状態（demo/backend.ts の DemoWork の一部）。 */
export interface FlowWork {
  id: string; title: string;
  /** 章ごとの発話の数と、できた発話の数。 */
  sizes(): number[]; made: number[];
  chapters(): { title: string; part: string | null }[];
  /** 声や話者が変わって、作り直しが要る章。 */
  changed: Set<number>;
  failed: Set<number>;
  /** いま作っている章と、その中の進み。 */
  now: { chapter: number; done: number; target: number; targetDone: number } | null;
  m4b: "none" | "ready" | "stale";
  voicesVisited: boolean;
  /** 見本: この章で 1 回だけ失敗する。 */
  failOnce: number | null;
  batch: number; pause: number; spent: number; counted: number;
  preview(): number[];
  run: DemoRun | null;
}
export interface DemoRun extends FlowRun { stop: boolean; finished: StepId[]; left: number[] | null; resumedFrom: string | null }

const fail = (code: string, status = 409): never => { throw new ForgeError(code, "", status); };
const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
const PART_OF: Record<string, string | null> = { cast: "cast", attribution: "attribution", style: "style", disguise: "disguise", tracking: "disguise", finish: null };
const QUOTE_SEC = 0.4, VOICE_SEC = 4, EXPORT_SEC = 2;

export interface DemoFlowDeps {
  get(id: string): FlowWork;
  all(): FlowWork[];
  cast: CastApi & DemoCastEngine;
  cv: CvApi;
  autocast(id: string): Autocast & { stop: boolean };
  /** 声を 1 人ずつ作って割り当てる。 */
  voice(id: string, person: CastRow): Promise<string | null>;
}

export function createDemoFlow(deps: DemoFlowDeps): FlowApi & { brief(work: FlowWork): Promise<FlowBrief>; active(work: FlowWork): boolean; forgetWork(id: string): void } {
  const line: string[] = [];
  let current = "";
  let sequence = 0;
  let measured = false;   // 1 回でも話者を調べ終えたか（見込み時間の根拠）

  const real = (work: FlowWork): number[] => work.sizes().map((size, index) => (size ? index : -1)).filter((index) => index >= 0);
  const target = (work: FlowWork, range: FlowRange): number[] => {
    const all = real(work);
    if (range.chapters === "preview") return work.preview();
    if (Array.isArray(range.chapters)) { const want = new Set(range.chapters); return all.filter((index) => want.has(index)); }
    return all;
  };
  const complete = (work: FlowWork, index: number): boolean => work.made[index] >= work.sizes()[index];
  const castDone = (work: FlowWork): boolean => deps.cast.overview(work.id).state === "succeeded";
  const rate = (work: FlowWork): number | null => (work.counted && work.spent > 0 ? work.spent / work.counted : null);
  const inRange = (range: FlowRange, step: StepId): boolean => stepIndex(step) >= stepIndex(range.from) && stepIndex(step) <= stepIndex(range.to);
  const redoing = (range: FlowRange, step: StepId): boolean => range.mode === "redo" && range.from === step;

  /* ── 何をするか（見込みと実行で同じ決まりを使う） ─────────────────────── */
  const speakersTodo = (work: FlowWork, range: FlowRange): number[] => {
    const chapters = target(work, range);
    if (redoing(range, "speakers")) return chapters;
    const judged = deps.cast.judged(work.id);
    return castDone(work) && !deps.cast.overview(work.id).stale ? chapters.filter((index) => !judged.has(index)) : chapters;
  };
  const narrationTodo = (work: FlowWork, range: FlowRange): number[] => {
    const chapters = target(work, range);
    if (redoing(range, "narration")) return chapters;
    return chapters.filter((index) => !complete(work, index) || work.changed.has(index) || work.failed.has(index));
  };
  const voiceTargets = async (work: FlowWork, range: FlowRange): Promise<CastRow[]> => {
    if (!castDone(work)) return [];
    const rows = (await deps.cv.castVoices(work.id)).characters.filter((row) => row.lines > 0);
    if (range.from === "voices" && range.people?.length) { const want = new Set(range.people); return rows.filter((row) => want.has(row.id)); }
    if (redoing(range, "voices")) { const auto = new Set(deps.autocast(work.id).made.map((item) => item.character_id)); return rows.filter((row) => auto.has(row.id) || !row.cv); }
    return rows.filter((row) => !row.cv).slice(0, 40);
  };

  /* ── 状態 ─────────────────────────────────────────────────────────────── */
  const runView = (work: FlowWork): FlowRun | null => {
    const run = work.run;
    if (!run) return null;
    const { stop: _stop, finished: _finished, left: _left, resumedFrom: _from, ...rest } = run;
    return { ...rest, ahead: run.state === "queued" ? line.indexOf(work.id) + (current ? 1 : 0) : 0 };
  };
  const stepsOf = async (work: FlowWork): Promise<FlowStep[]> => {
    const all = real(work), overview = deps.cast.overview(work.id), judged = deps.cast.judged(work.id);
    const judgedCount = all.filter((index) => judged.has(index)).length;   // 止めても、済んだ章は済んだまま
    const status = work.run?.step === "speakers" ? work.run.part : null;
    const made = all.filter((index) => complete(work, index));
    const changed = all.filter((index) => work.changed.has(index) && complete(work, index)).length;
    const rows = overview.state === "succeeded" ? (await deps.cv.castVoices(work.id)).characters.filter((row) => row.lines > 0) : [];
    const voices = { cast: rows.filter((row) => row.cv).length, total: rows.length };
    const base: Record<StepId, FlowStep> = {
      speakers: {
        id: "speakers", unit: "chapters", done: judgedCount, total: all.length, attention: overview.attention, can_redo: true,
        state: overview.state !== "succeeded" ? (judgedCount > 0 || overview.state === "interrupted" || overview.state === "failed" ? "partial" : "todo") : overview.stale ? "stale" : judgedCount >= all.length ? "done" : "partial",
        parts: PARTS.map((id, index) => ({ id, state: status === id ? "running" : overview.state === "succeeded" || (status && PARTS.indexOf(status as typeof PARTS[number]) > index) ? "done" : "todo" })),
      },
      voices: {
        id: "voices", unit: "people", done: voices.cast, total: voices.total, attention: 0, can_redo: overview.state === "succeeded",
        state: voices.total === 0 ? (work.voicesVisited ? "done" : "todo") : voices.cast >= voices.total ? "done" : voices.cast > 0 || work.voicesVisited ? "partial" : "todo",
      },
      narration: {
        id: "narration", unit: "chapters", done: made.length, total: all.length, attention: 0, can_redo: true,
        state: made.length === 0 ? (work.made.some((n) => n > 0) ? "partial" : "todo") : work.failed.size ? "partial" : made.length < all.length ? "partial" : changed ? "stale" : "done",
      },
      export: {
        id: "export", unit: "chapters", done: work.m4b === "none" ? 0 : made.length, total: all.length, attention: 0, can_redo: made.length > 0,
        state: work.m4b === "ready" ? "done" : work.m4b === "stale" ? "stale" : "todo",
      },
    };
    const run = work.run;
    return STEPS.map((id) => {
      const step = base[id];
      if (!run || run.step !== id || run.state === "queued") return step;
      return { ...step, state: run.state === "paused" ? "paused" : run.state === "failed" ? "failed" : run.wait ? "waiting" : "running" };
    });
  };
  const nextOf = (work: FlowWork, steps: FlowStep[]): Flow["next"] => {
    const full: FlowRange = { from: "speakers", to: "export", mode: "continue", part: null, chapters: "all", people: null };
    if (work.run && (work.run.state === "paused" || work.run.state === "failed")) return { range: work.run.range, reason: "resume" };
    if (work.run) return { range: work.run.range, reason: "continue" };
    const [speakers, , narration, exported] = steps;
    if (steps.every((step) => step.state === "done")) return { range: null, reason: "done" };
    if (speakers.state === "todo" && narration.state === "todo") return { range: full, reason: "start" };
    const allMade = narration.done >= narration.total && !work.failed.size;
    if (speakers.state === "done" && allMade && (narration.state === "stale" || exported.state === "stale")) return { range: { ...full, from: "narration" }, reason: "changed" };
    return { range: full, reason: "continue" };
  };
  const chaptersOf = (work: FlowWork): FlowChapter[] => {
    const sizes = work.sizes(), overview = deps.cast.overview(work.id), judged = deps.cast.judged(work.id), quotes = deps.cast.quotesIn(work.id);
    return work.chapters().map((chapter, index) => ({
      index, title: chapter.title, part: chapter.part, lines: quotes.get(index) ?? 0, utterances: sizes[index],
      speakers: !sizes[index] ? "empty" : overview.state === "succeeded" && judged.has(index) ? (overview.stale ? "stale" : "done") : "none",
      narration: !sizes[index] ? "empty" : work.now?.chapter === index ? "running" : work.failed.has(index) ? "failed" : complete(work, index) ? (work.changed.has(index) ? "changed" : "done") : "none",
    }));
  };
  const brief = async (work: FlowWork): Promise<FlowBrief> => { const steps = await stepsOf(work); return { steps, run: runView(work), next: nextOf(work, steps) }; };
  const view = async (work: FlowWork): Promise<Flow> => ({ work_id: work.id, chapters: chaptersOf(work), ...(await brief(work)) });

  /* ── 見込み ───────────────────────────────────────────────────────────── */
  const planOf = async (work: FlowWork, range: FlowRange): Promise<Plan> => {
    const quotes = deps.cast.quotesIn(work.id);
    const sizes = work.sizes();
    const steps: PlanStep[] = [];
    const notes: string[] = [];
    const judge = inRange(range, "speakers") ? speakersTodo(work, range) : [];
    if (inRange(range, "speakers")) {
      const count = judge.reduce((sum, index) => sum + (quotes.get(index) ?? 0), 0);
      steps.push({ id: "speakers", action: judge.length ? "run" : "skip", count, unit: "lines", seconds: judge.length ? (measured ? Math.round(count * QUOTE_SEC) + 2 : null) : 0, basis: judge.length && measured ? "measured" : null });
    }
    const people = inRange(range, "voices") ? await voiceTargets(work, range) : [];
    if (inRange(range, "voices")) {
      const unknown = judge.length > 0 && !castDone(work);   // 人物は、調べ終わるまで分からない
      steps.push({ id: "voices", action: people.length || unknown ? "run" : "skip", count: people.length, unit: "people", seconds: unknown ? null : people.length * VOICE_SEC, basis: people.length ? "estimate" : null });
      if (!castDone(work) && !judge.length) notes.push("narrator_only");
    }
    const read = inRange(range, "narration") ? narrationTodo(work, range) : [];
    const upstream = judge.length > 0 || people.length > 0;
    if (inRange(range, "narration")) {
      const utterances = read.reduce((sum, index) => sum + sizes[index], 0);
      const per = rate(work);
      steps.push({ id: "narration", action: read.length || (upstream && target(work, range).length) ? "run" : "skip", count: read.length, unit: "chapters", seconds: read.length ? (per ? Math.round(per * utterances) : null) : 0, basis: read.length && per ? "measured" : null });
    }
    const madeAfter = real(work).filter((index) => complete(work, index) || read.includes(index)).length;
    if (inRange(range, "export")) {
      const needed = work.m4b !== "ready" || redoing(range, "export") || read.length > 0 || upstream;
      steps.push({ id: "export", action: needed && madeAfter ? "run" : "skip", count: madeAfter, unit: "chapters", seconds: needed && madeAfter ? EXPORT_SEC : 0, basis: needed && madeAfter ? "estimate" : null });
      if (needed && madeAfter && madeAfter < real(work).length) notes.push("partial_export");
    }
    const running = steps.filter((step) => step.action === "run");
    const human = (await deps.cast.characters(work.id)).characters.reduce((sum, person) => sum + person.human_lines, 0);
    const auto = new Set(deps.autocast(work.id).made.map((item) => item.character_id));
    const rows = castDone(work) ? (await deps.cv.castVoices(work.id)).characters.filter((row) => row.cv) : [];
    const remade = new Set(people.filter((row) => row.cv).map((row) => row.id));
    const redoAudio = redoing(range, "narration") ? read.filter((index) => complete(work, index)).length : read.filter((index) => complete(work, index) && work.changed.has(index)).length;
    return {
      range, steps, notes,
      seconds: running.some((step) => step.seconds === null) ? null : running.reduce((sum, step) => sum + (step.seconds ?? 0), 0),
      keeps: { human_lines: human, chosen_voices: rows.filter((row) => !auto.has(row.id) && !remade.has(row.id)).length, audio: real(work).filter((index) => complete(work, index)).length - redoAudio },
      changes: {
        lines: redoing(range, "speakers") ? judge.reduce((sum, index) => sum + (quotes.get(index) ?? 0), 0) : 0,
        voices: remade.size,
        audio: inRange(range, "narration") && upstream ? null : redoAudio,
      },
      blocked: work.run && work.run.state !== "paused" && work.run.state !== "failed" ? "busy" : !running.length ? (range.from === "export" && !madeAfter ? "nothing_to_export" : "nothing_to_do") : null,
    };
  };

  /* ── 実行（サーバー役が工程をつなぐ） ─────────────────────────────────── */
  type Outcome = "ok" | "stopped" | "failed";
  const stopped = (run: DemoRun): boolean => run.stop;

  async function runSpeakers(work: FlowWork, run: DemoRun): Promise<Outcome> {
    const chapters = speakersTodo(work, run.range);
    const halted = deps.cast.overview(work.id).state === "interrupted";
    if (!chapters.length && !halted) return "ok";
    if (!measured) {   // 止まっていた LLM を起こす待ち（失敗ではない）
      run.wait = { reason: "waking_llm", name: "見本の LLM" };
      for (let i = 0; i < 8 && !stopped(run); i += 1) await sleep(200);
      run.wait = null;
      if (stopped(run)) return "stopped";
    }
    const all = real(work);
    await deps.cast.start(work.id, {
      fresh: !halted && (redoing(run.range, "speakers") || deps.cast.overview(work.id).stale), part: run.range.part,
      chapters: chapters.length < all.length ? chapters : null, tracking: run.range.options?.tracking,
    });
    for (;;) {
      const status = await deps.cast.status(work.id);
      run.part = PART_OF[status.stage ?? ""] ?? null;
      run.progress = status.progress?.value ?? run.progress;
      run.eta_sec = status.progress?.rest_sec ?? null;
      if (status.state === "succeeded") { measured = true; return "ok"; }
      if (status.state === "interrupted" || status.state === "none") return "stopped";
      if (status.state === "failed") { run.error = { code: "analysis_failed" }; return "failed"; }
      if (stopped(run) && !status.stop_requested) await deps.cast.stop(work.id);
      await sleep(200);
    }
  }

  async function runVoices(work: FlowWork, run: DemoRun): Promise<Outcome> {
    const people = await voiceTargets(work, run.range);
    const job = deps.autocast(work.id);
    Object.assign(job, { state: "running", phase: "profiling", done: 0, total: people.length, now: "", error: null });
    let made = 0;
    for (const [index, person] of people.entries()) {
      if (stopped(run)) { Object.assign(job, { state: "interrupted", phase: "", now: "" }); return "stopped"; }
      Object.assign(job, { phase: "voicing", now: person.name });
      run.progress = index / people.length;
      run.eta_sec = (people.length - index) * VOICE_SEC;
      const cvId = await deps.voice(work.id, person);
      job.skipped = job.skipped.filter((item) => item.character_id !== person.id);
      job.made = job.made.filter((item) => item.character_id !== person.id);
      if (cvId) { made += 1; job.made.push({ character_id: person.id, name: person.name, cv_id: cvId, cv_name: `${person.name}の声` }); }
      else job.skipped.push({ character_id: person.id, name: person.name, reason: "voice_failed" });
      job.done = index + 1;
    }
    Object.assign(job, { state: "done", phase: "", now: "" });
    work.voicesVisited = true;
    // 声が変わった人物の行は、別の声で読み直しになる（できている章は「作り直しが要る」になる）。
    if (made) for (const index of real(work)) if (complete(work, index)) { work.changed.add(index); if (work.m4b === "ready") work.m4b = "stale"; }
    return "ok";
  }

  async function runNarration(work: FlowWork, run: DemoRun): Promise<Outcome> {
    run.left ??= narrationTodo(work, run.range);
    const sizes = work.sizes();
    const redo = redoing(run.range, "narration");
    const total = run.left.reduce((sum, index) => sum + sizes[index], 0);
    const batches = run.left.reduce((sum, index) => sum + Math.ceil(sizes[index] / work.batch), 0);
    const delay = Math.max(90, Math.min(1100, 40000 / Math.max(1, batches)));
    let done = 0;
    while (run.left.length) {
      const index = run.left[0];
      const whole = complete(work, index);   // 前の音がある章は、新しい音が出来るまでそのまま聞ける
      let at = whole || redo ? 0 : work.made[index];
      done += at;
      if (work.failOnce === index) {
        work.failOnce = null;
        work.failed.add(index);
        run.error = { code: "chapter_failed" };
        return "failed";
      }
      while (at < sizes[index]) {
        work.now = { chapter: index, done: at, target: total, targetDone: done };
        run.progress = total ? done / total : null;
        const per = rate(work);
        run.eta_sec = per ? Math.round(per * (total - done)) : null;
        await sleep(delay);
        if (stopped(run)) { if (!whole) work.made[index] = Math.max(work.made[index], at); work.now = null; return "stopped"; }
        const step = Math.min(work.batch, sizes[index] - at);
        at += step; done += step;
        work.spent += delay / 1000; work.counted += step;
      }
      work.made[index] = sizes[index];
      work.changed.delete(index);
      work.failed.delete(index);
      if (work.m4b === "ready") work.m4b = "stale";
      run.left.shift();
    }
    work.now = null;
    return "ok";
  }

  async function runExport(work: FlowWork, run: DemoRun): Promise<Outcome> {
    if (!real(work).some((index) => complete(work, index))) { run.error = { code: "nothing_to_export" }; return "failed"; }
    if (work.m4b === "ready" && !redoing(run.range, "export")) return "ok";
    for (let i = 0; i < 8; i += 1) {
      run.progress = i / 8;
      run.eta_sec = Math.ceil(((8 - i) * EXPORT_SEC) / 8);
      await sleep((EXPORT_SEC * 1000) / 8);
      if (stopped(run)) return "stopped";
    }
    work.m4b = "ready";
    return "ok";
  }
  const STEP: Record<StepId, (work: FlowWork, run: DemoRun) => Promise<Outcome>> = { speakers: runSpeakers, voices: runVoices, narration: runNarration, export: runExport };

  async function drive(work: FlowWork): Promise<void> {
    const run = work.run!;
    for (const id of STEPS.slice(stepIndex(run.range.from), stepIndex(run.range.to) + 1)) {
      if (run.finished.includes(id)) continue;
      Object.assign(run, { step: id, part: null, progress: 0, eta_sec: null, wait: null, error: null });
      let outcome: Outcome;
      try { outcome = await STEP[id](work, run); }
      catch { run.error = { code: "flow_failed" }; outcome = "failed"; }
      work.now = null;
      if (work.run !== run) return;   // 本が消えた
      if (outcome !== "ok") { Object.assign(run, { state: outcome === "stopped" ? "paused" : "failed", stop: false, wait: null }); return; }
      run.finished.push(id);
      run.left = null;
    }
    work.run = null;
  }
  function kick(): void {
    if (current) return;
    const id = line.shift();
    if (!id) return;
    let work: FlowWork;
    try { work = deps.get(id); } catch { kick(); return; }
    if (!work.run) { kick(); return; }
    current = id;
    work.run.state = "running";
    void drive(work).finally(() => { current = ""; kick(); });
  }
  function enqueue(work: FlowWork, range: FlowRange): void {
    sequence += 1;
    work.run = {
      id: `demo-flow-${sequence}`, state: "queued", range, step: range.from, part: null, ahead: 0, progress: null, eta_sec: null, wait: null, error: null,
      started: Date.now() / 1000, stop: false, finished: [], left: null, resumedFrom: null,
    };
    line.push(work.id);
    kick();
  }
  const active = (work: FlowWork): boolean => Boolean(work.run) && work.run!.state !== "paused" && work.run!.state !== "failed";
  const check = (range: FlowRange): FlowRange => {
    if (stepIndex(range?.from) < 0 || stepIndex(range?.to) < stepIndex(range.from) || (range.mode !== "continue" && range.mode !== "redo")) fail("invalid_request", 422);
    return range;
  };

  return {
    brief, active,
    forgetWork(id) { const at = line.indexOf(id); if (at >= 0) line.splice(at, 1); },
    get: (id) => view(deps.get(id)),
    plan: async (id, range) => planOf(deps.get(id), check(range)),
    async start(id, range) {
      const work = deps.get(id);
      if (active(work)) fail("busy");
      enqueue(work, check(range));
      return view(work);
    },
    async resume(id) {
      const work = deps.get(id), run = work.run;
      if (!run || active(work)) fail("nothing_to_resume");
      Object.assign(run!, { resumedFrom: run!.state, state: "queued", stop: false, error: null });
      line.push(id);
      kick();
      return view(work);
    },
    async stop(id) {
      const work = deps.get(id), run = work.run;
      if (run?.state === "queued") {
        line.splice(line.indexOf(id), 1);
        if (run.resumedFrom) run.state = run.resumedFrom; else work.run = null;   // 続きからを待っていた本は、止まっている状態へ戻る
      } else if (run?.state === "running") Object.assign(run, { state: "stopping", stop: true });
      return view(work);
    },
    async forget(id) {
      const work = deps.get(id);
      if (work.run && !active(work)) work.run = null;
      return view(work);
    },
    async line(): Promise<LineItem[]> {
      const ids = [...(current ? [current] : []), ...line];
      return ids.flatMap((id, position) => {
        let work: FlowWork;
        try { work = deps.get(id); } catch { return []; }
        return work.run ? [{ work_id: id, title: work.title, position: current ? position : position + 1, from: work.run.range.from, to: work.run.range.to, state: work.run.state }] : [];
      });
    },
    async lineUp(ids, range) {
      check(range);
      if (Array.isArray(range.chapters)) fail("invalid_request", 422);
      const refused: { work_id: string; code: string }[] = [];
      for (const id of new Set(ids)) {
        let work: FlowWork;
        try { work = deps.get(id); } catch { refused.push({ work_id: id, code: "not_found" }); continue; }
        if (active(work)) { refused.push({ work_id: id, code: "busy" }); continue; }
        enqueue(work, { ...range });
      }
      return { line: await this.line(), refused };
    },
    async first(id) {
      const at = line.indexOf(id);
      if (at < 0) fail("not_in_line", 404);
      line.splice(at, 1);
      line.unshift(id);
      return { line: await this.line() };
    },
  };
}
