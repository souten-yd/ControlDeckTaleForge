import { confirmDialog, createStore, describeError, t, toast } from "@forge/kit";
import { cast, closeCast, loadCast, refreshFixContext } from "./cast/state";
import { closeStudio, cv, loadCastVoices, setActivityChanged, setCastChanged } from "./cv/state";
import { backend, canPlay, type Activity, type GenerateBody, type ImportStatus, type LlmChoice, type VoiceList, type WorkDetail, type WorkSummary } from "./api";
import { runActive } from "./flow/api";
import { loadFlow, reloadLine, setFlowMoved, setLineMoved, setTitleOf } from "./flow/state";
import { loadAutocast } from "./tale/autocast";

export type View = "create" | "library" | "activity" | "settings";
export interface RenameTarget { kind: "work" | "chapter"; index: number; value: string }

interface AppState {
  view: View;
  /** 「作る」で開いている本。空なら取り込みの入口を出す。 */
  workId: string;
  work: WorkDetail | null;
  works: WorkSummary[];
  loaded: boolean;
  voices: VoiceList | null;
  /** 話者の判定に使える LLM（ControlDeck の手元の LLM）と、いま選んでいる物。 */
  llm: LlmChoice | null;
  /** サーバーで動いている・利用者を待っている作業（「状況」と、ナビの数）。 */
  activity: Activity | null;
  /** 読み取り中の取り込み（サーバーのジョブ）。 */
  importId: string;
  /** 読み取り中のファイル名。 */
  importing: string;
  importError: unknown;
  actionError: unknown;
  attentionOpen: boolean;
  rename: RenameTarget | null;
  /** いま聞いている章。 */
  playing: number | null;
  /** 再生画面（舞台）を開いているか。閉じていても、聞いている章は下の小さな帯で鳴り続ける。 */
  playerOpen: boolean;
  /** この画面で選び直した声（空なら本に保存されている声）。 */
  voiceChoice: string;
  seekLine?: string;
  seekPoint?: import("./api").ListeningPoint;
  immersive?: boolean;
  sleepUntil?: number;
  savingVoice?: boolean;
}

export const app = createStore<AppState>({
  view: "create", workId: "", work: null, works: [], loaded: false, voices: null, llm: null, activity: null, importId: "",
  importing: "", importError: null, actionError: null, attentionOpen: false, rename: null, playing: null, playerOpen: false, voiceChoice: "",
});

// 配役が変わると、できた章が作り直しになる。開いている本の状態を読み直す。
export async function reloadVoices(): Promise<void> {
  try { app.set({ voices: await backend().voices() }); }
  catch (error) { app.set({ actionError: error }); }
}
/** 配役が変わった（声の登録・割り当て・おまかせ配役）。開いている本・道・棚を読み直す。 */
export function castChanged(): void {
  refreshFixContext();
  void reloadVoices();
  const id = app.get().workId;
  if (id) void backend().detail(id).then(work => {
    if (id === app.get().workId) setWork(work);
  }).catch(error => app.set({ actionError: error }));
  if (id) void loadFlow(id);
  void reloadWorks();
}
setCastChanged(castChanged);

export const isRunning = (work: Pick<WorkSummary, "progress"> | null): boolean =>
  work?.progress.state === "running" || work?.progress.state === "stopping";
/** 本棚の本が、いま動いている・順番を待っている。 */
export const inFlight = (work: WorkSummary): boolean => runActive(work.flow?.run) || isRunning(work);

export function navigate(view: View): void {
  app.set({ view });
  if (view === "settings") void reloadLlm();
  backend().host.syncRoute(view === "create" ? "/" : `/${view}`);
  if (view === "library" || view === "activity") { void reloadWorks(); void reloadLine(); }
  if (view === "activity") void reloadActivity();
}

function setWork(work: WorkDetail): void {
  const before = app.get().work;
  app.set({ work, workId: work.id, ...(before && before.id !== work.id ? { voiceChoice: "", playing: null, sleepUntil: 0, immersive: false, seekPoint: undefined, seekLine: undefined } : {}) });
  // 章が出来た・止まった: 道と棚を読み直す（終わりの知らせは、道が 1 回だけ出す）。
  if (before && before.id === work.id && isRunning(before) && !isRunning(work)) { void loadFlow(work.id); void reloadWorks(); }
  if (!before || before.id !== work.id) { void loadCast(work.id); void loadFlow(work.id); }
  schedule();
}

/* 道が動いた（工程が移った・章が出来た・終わった）: 本・人物・声の写しを読み直す（読むだけ）。 */
setFlowMoved((workId, ended) => {
  if (workId !== app.get().workId) return;
  void backend().detail(workId).then((work) => { if (workId === app.get().workId) setWork(work); }).catch(() => {});
  void loadCast(workId);
  void loadAutocast(workId);
  void loadCastVoices(workId);
  void reloadActivity();
  if (ended) { void reloadWorks(); void reloadVoices(); }
});
setLineMoved(() => { if (app.get().view === "library" || app.get().view === "activity") void reloadWorks(); });
setTitleOf((workId) => (app.get().work?.id === workId ? app.get().work!.title : app.get().works.find((work) => work.id === workId)?.title ?? ""));

let timer = 0;
function schedule(): void {
  clearTimeout(timer);
  const state = app.get();
  const active = isRunning(state.work) || ((state.view === "library" || state.view === "activity") && state.works.some(inFlight));
  if (!active) return;
  timer = setTimeout(() => { void poll(); }, 1200) as unknown as number;
}

async function poll(): Promise<void> {
  const state = app.get();
  try {
    if (state.workId && isRunning(state.work)) {
      const work = await backend().detail(state.workId);
      if (app.get().work === state.work) setWork(work);
    }
    if ((state.view === "library" || state.view === "activity") && state.works.some(inFlight)) app.set({ works: await backend().list() });
  } catch { /* 次の回でもう一度読む（切れている間も画面は残す） */ }
  schedule();
}

/** 選べる LLM を読み直す。選んでいたモデルが無くなっていたら、サーバーが既定に戻して `removed` で知らせる。 */
export async function reloadLlm(): Promise<void> {
  try {
    const next = await backend().llmModels();
    const before = app.get().llm;
    // 「無くなっていた」の知らせは 1 回しか届かない。設定を開いている間は残す。
    app.set({ llm: { ...next, removed: next.removed ?? (before && before.selected === next.selected ? before.removed : null) } });
  } catch { app.set({ llm: { source: "unavailable", models: [], selected: backend().prefs.get().llm_model, removed: null, reason: "network" } }); }
}

export async function chooseLlm(alias: string): Promise<void> {
  backend().prefs.set({ llm_model: alias });
  app.set((state) => ({ llm: state.llm && { ...state.llm, selected: alias, removed: null } }));
}

/** いま使う LLM の名前（表示用）。選んでいなければ null（＝ ControlDeck の既定）。 */
export function llmName(choice: LlmChoice | null): string | null {
  if (!choice?.selected) return null;
  return choice.models.find((model) => model.alias === choice.selected)?.display_name ?? choice.selected;
}

export async function reloadWorks(): Promise<void> {
  try { app.set({ works: await backend().list(), loaded: true }); }
  catch (error) { app.set({ loaded: true, actionError: error }); }
  schedule();
}

/** 最初の読み込み・橋がつながり直したとき。開いていた本はサーバーの状態から戻す。 */
export async function reloadAll(): Promise<void> {
  void reloadVoices();
  void reloadLlm();
  void reloadActivity();
  await reloadWorks();
  const state = app.get();
  const id = state.workId || state.works.find((work) => work.state !== "done")?.id || "";
  if (id) await openWork(id, false);
  // 作業は長い。つながり直したら、サーバーの状態から戻す。
  if (app.get().workId) { void loadCast(app.get().workId); void loadFlow(app.get().workId); }
  void reloadLine();
}

export async function refreshAfterCorrection(id: string): Promise<void> {
  const work = await backend().detail(id);
  if (app.get().workId !== id) return;
  if (app.get().playing !== null) play(null);
  setWork(work);
  void reloadWorks();
}

let opening = 0;
export async function openWork(id: string, show = true): Promise<void> {
  const request = ++opening;
  try {
    const work = await backend().detail(id);
    if (request !== opening) return;
    // 聞いている本を開き直しただけなら、音は止めない（舞台を畳んで、本の画面を見せる）。
    const same = app.get().workId === id && app.get().playing !== null;
    setWork(work);
    app.set({ actionError: null, importError: null, playerOpen: false, immersive: false,
      ...(same ? {} : { playing: null, sleepUntil: 0, seekPoint: undefined, seekLine: undefined }) });
    if (show) navigate("create");
  } catch (error) {
    if (request !== opening) return;
    app.set({ workId: "", work: null, actionError: show ? error : null });
  }
}

export function newBook(): void {
  opening++;
  backend().speaker?.stop();
  app.set({ workId: "", work: null, importError: null, actionError: null, playing: null, voiceChoice: "" });
  void loadCast("");
  void loadFlow("");
}

export async function importFile(file: File): Promise<void> {
  app.set({ importing: file.name, importError: null });
  try {
    // 送るまでが画面の仕事。読み取り（文字コード・ルビ・章）はサーバーのジョブで、ページを離れても終わる。
    const got = await backend().importFile(file);
    if ("import" in got) { followImport(got.import); return; }
    setWork(got); void reloadWorks();
  } catch (error) { app.set({ importError: error }); }
  app.set({ importing: "" });
}

let importTimer = 0;
/** 読み取り中の取り込みを、サーバーの状態で追う（開き直した画面もここから続きを出す）。 */
function followImport(status: ImportStatus): void {
  clearTimeout(importTimer);
  if (status.state === "running") {
    app.set({ importing: status.name, importId: status.id });
    importTimer = setTimeout(async () => {
      try { followImport(await backend().importStatus(status.id)); }
      catch { followImport(status); }
    }, 1000) as unknown as number;
    return;
  }
  app.set({ importing: "", importId: "" });
  if (status.state === "done" && status.work_id) {
    void reloadWorks();
    if (!app.get().workId) void openWork(status.work_id, false);
    else toast(t("import.done", { name: status.name }));
  } else if (status.state === "failed") {
    app.set({ importError: status.error ?? { code: "import_failed" } });
    void backend().dismissImport(status.id).catch(() => {});
  }
  void reloadActivity();
}

/* ── 状況: サーバーで動いている作業 ─────────────────────────────────────── */
let activityTimer = 0;
export async function reloadActivity(): Promise<void> {
  clearTimeout(activityTimer);
  try {
    const activity = await backend().activity();
    app.set({ activity });
    if (app.get().view === "library" || app.get().view === "activity") void reloadLine();   // 順番待ちの並び（変わっていたら、本棚も読み直す）
    // 開き直した画面: 読み取り中の取り込みがあれば、続きを出す。
    const running = activity.items.find((item) => item.kind === "import" && item.state === "running");
    if (running && !app.get().importId) followImport({ id: running.id, name: running.title, state: "running", work_id: null, error: null });
    // 動いている間と「状況」を開いている間は、読み続ける（読むだけ。作業はサーバーが進める）。
    if (activity.running > 0 || app.get().view === "activity") activityTimer = setTimeout(() => { void reloadActivity(); }, activity.running > 0 ? 2500 : 6000) as unknown as number;
  } catch { activityTimer = setTimeout(() => { void reloadActivity(); }, 6000) as unknown as number; }
}
setActivityChanged(() => { void reloadActivity(); });

export async function dismissImport(id: string): Promise<void> {
  try { await backend().dismissImport(id); } catch { /* もう無い */ }
  void reloadActivity();
}

/** 試し版だけ: いろいろな進み具合の本を並べて、本棚を開く。 */
export async function seedShelf(): Promise<void> {
  const seed = backend().seedShelf;
  if (!seed) return;
  await seed();
  await reloadWorks();
  navigate("library");
}

export async function importSample(): Promise<void> {
  const load = backend().importSample;
  if (!load) return;
  app.set({ importing: t("import.sampleName"), importError: null });
  try { setWork(await load()); void reloadWorks(); }
  catch (error) { app.set({ importError: error }); }
  app.set({ importing: "" });
}

/** 画面の操作 1 つ。失敗はその場に 1 文で出す。 */
async function act(run: () => Promise<WorkDetail>): Promise<boolean> {
  const id = app.get().workId;
  try {
    const work = await run();
    if (work.id !== app.get().workId) return false;
    setWork(work);
    app.set({ actionError: null });
    void loadFlow(work.id);   // 名前・区切り・読みが変わると、道（章の状態）も変わる
    return true;
  } catch (error) {
    if (id === app.get().workId) app.set({ actionError: error });
    return false;
  }
}

/** 行ごとの取り直し（台本の 1 行）。本を通して作るのは制作の流れ（flow/state.ts）。 */
export function generate(scope: GenerateBody["scope"], extra: Omit<GenerateBody, "scope"> = {}): Promise<boolean> {
  const { workId } = app.get();
  backend().speaker?.stop();
  app.set({ playing: null });
  return act(() => backend().generate(workId, { scope, ...extra })).then((ok) => { void reloadActivity(); return ok; });
}
export const stop = (): Promise<boolean> => act(() => backend().stop(app.get().workId));

export async function changeNarration(body: { voice_id?: string; use_cast?: boolean }): Promise<void> {
  const { workId, savingVoice } = app.get();
  const save = backend().narration;
  if (!save || savingVoice) return;
  app.set({ savingVoice: true, playing: null });
  try {
    const work = await save(workId, body);
    if (workId === app.get().workId) { setWork(work); app.set({ actionError: null }); void loadFlow(workId); }
    void reloadWorks();
  } catch (error) { app.set({ actionError: error }); }
  finally { app.set({ savingVoice: false }); }
}

export async function chooseVoice(voiceId: string): Promise<void> {
  const work = app.get().work;
  if (!work || voiceId === (app.get().voiceChoice || work.voice_id)) return;
  // 声を変えても、できている章の音は残る（作り直しが要る章として道に出る）。確かめずに変える。
  backend().speaker?.stop();
  if (backend().demo) app.set({ voiceChoice: voiceId, playing: null });
  else if (work.id === app.get().workId) await changeNarration({ voice_id: voiceId });
}

export async function resolveAttention(itemId: string, options?: { reading?: string; sameKind?: boolean }): Promise<boolean> {
  const id = app.get().workId;
  return act(() => backend().resolve(id, itemId, options));
}

export async function submitRename(value: string): Promise<void> {
  const state = app.get();
  const target = state.rename;
  if (!target || !value.trim()) return;
  const ok = await act(() => target.kind === "work" ? backend().renameWork(state.workId, value) : backend().renameChapter(state.workId, target.index, value));
  if (ok) { app.set({ rename: null }); void reloadWorks(); }
}

export async function mergeChapter(index: number): Promise<void> {
  const work = app.get().work;
  if (!work) return;
  const made = work.chapters[index]?.state === "done" || work.chapters[index - 1]?.state === "done";
  if (!(await confirmDialog({ title: t("chapter.mergeTitle"), body: made ? t("chapter.mergeBodyMade") : t("chapter.mergeBody"), confirmLabel: t("chapter.merge") }))) return;
  app.set({ playing: null });
  await act(() => backend().mergeChapter(work.id, index));
}

export async function deleteWork(work: Pick<WorkSummary, "id" | "title">): Promise<void> {
  if (!(await confirmDialog({ title: t("library.deleteTitle", { title: work.title }), body: t("library.deleteBody"), confirmLabel: t("fk.deleteConfirm"), tone: "danger" }))) return;
  try {
    await backend().deleteWork(work.id);
    if (app.get().workId === work.id) newBook();
    toast(t("library.deleted"));
  } catch (error) { toast(describeError(error), "danger"); }
  void reloadWorks();
}

export function play(index: number | null, point?: import("./api").ListeningPoint): void {
  backend().speaker?.stop();
  app.set({ playing: index, playerOpen: index !== null, seekLine: undefined, seekPoint: point, ...(index === null ? { immersive: false, sleepUntil: 0 } : {}) });
}

/** 台本つきで聴ける章（本番の音がある章）なら、その番号。 */
export function listeningChapter(work: WorkDetail | null, playing: number | null): number | null {
  return work && playing !== null && backend().script && canPlay(work.chapters[playing]) ? playing : null;
}

/** 再生画面を畳む（音は続く）／開く。 */
export function minimizePlayer(): void {
  app.set({ playerOpen: false, immersive: false });
  if (typeof document !== "undefined" && document.fullscreenElement) void document.exitFullscreen().catch(() => {});
}
export function expandPlayer(): void {
  if (cast.get().open) closeCast();
  if (cv.get().studio.open) closeStudio();
  app.set({ playerOpen: true });
  if (app.get().view !== "create") navigate("create");
}
