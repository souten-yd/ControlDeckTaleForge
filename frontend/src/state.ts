import { confirmDialog, createStore, describeError, t, toast } from "@forge/kit";
import { castRunning, loadCast } from "./cast/state";
import { setCastChanged } from "./cv/state";
import { backend, type GenerateBody, type LlmChoice, type Scope, type VoiceList, type WorkDetail, type WorkSummary } from "./api";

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
  /** 読み取り中のファイル名。 */
  importing: string;
  importError: unknown;
  actionError: unknown;
  attentionOpen: boolean;
  rename: RenameTarget | null;
  /** いま聞いている章。 */
  playing: number | null;
  /** この画面で選び直した声（空なら本に保存されている声）。 */
  voiceChoice: string;
}

export const app = createStore<AppState>({
  view: "create", workId: "", work: null, works: [], loaded: false, voices: null, llm: null,
  importing: "", importError: null, actionError: null, attentionOpen: false, rename: null, playing: null, voiceChoice: "",
});

// 配役が変わると、できた章が作り直しになる。開いている本の状態を読み直す。
setCastChanged(() => { const id = app.get().workId; if (id) void backend().detail(id).then((work) => app.set({ work })).catch(() => {}); void reloadWorks(); });

export const isRunning = (work: Pick<WorkSummary, "progress"> | null): boolean =>
  work?.progress.state === "running" || work?.progress.state === "stopping";

export function navigate(view: View): void {
  app.set({ view });
  if (view === "settings") void reloadLlm();
  backend().host.syncRoute(view === "create" ? "/" : `/${view}`);
  if (view === "library" || view === "activity") void reloadWorks();
}

function setWork(work: WorkDetail): void {
  const before = app.get().work;
  app.set({ work, workId: work.id, ...(before && before.id !== work.id ? { voiceChoice: "", playing: null } : {}) });
  // 終わりの知らせは 1 回だけ（進み具合には使わない）。
  if (before && before.id === work.id && isRunning(before) && !isRunning(work)) {
    const state = work.progress.state;
    if (state === "done") announce(t("done.all", { title: work.title }), "success");
    else if (state === "idle") announce(t("done.chapters", { n: work.chapters_done }), "success");
    else if (state === "failed") announce(t("done.failed"), "error");
    void reloadWorks();
  }
  backend().host.setBusy(isRunning(work) || castRunning());
  if (!before || before.id !== work.id) void loadCast(work.id);
  schedule();
}

function announce(message: string, level: "success" | "error"): void {
  toast(message, level === "error" ? "danger" : undefined);
  backend().host.notify(message, level, `taleforge-${app.get().workId}-${level}`);
}

let timer = 0;
function schedule(): void {
  clearTimeout(timer);
  const state = app.get();
  const active = isRunning(state.work) || ((state.view === "library" || state.view === "activity") && state.works.some(isRunning));
  if (!active) return;
  timer = setTimeout(() => { void poll(); }, 1200) as unknown as number;
}

async function poll(): Promise<void> {
  const state = app.get();
  try {
    if (state.workId && isRunning(state.work)) setWork(await backend().detail(state.workId));
    if ((state.view === "library" || state.view === "activity") && state.works.some(isRunning)) app.set({ works: await backend().list() });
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
  void backend().voices().then((voices) => app.set({ voices })).catch(() => app.set({ voices: { source: "default", voices: [], default: "" } }));
  void reloadLlm();
  await reloadWorks();
  const state = app.get();
  const id = state.workId || state.works.find((work) => work.state !== "done")?.id || "";
  if (id) await openWork(id, false);
  // 話者の解析は長い。つながり直したら、サーバーの状態から戻す。
  if (app.get().workId) void loadCast(app.get().workId);
}

export async function openWork(id: string, show = true): Promise<void> {
  try {
    setWork(await backend().detail(id));
    app.set({ actionError: null, importError: null, playing: null });
    if (show) navigate("create");
  } catch (error) {
    app.set({ workId: "", work: null, actionError: show ? error : null });
  }
}

export function newBook(): void {
  backend().speaker?.stop();
  app.set({ workId: "", work: null, importError: null, actionError: null, playing: null, voiceChoice: "" });
  void loadCast("");
}

export async function importFile(file: File): Promise<void> {
  app.set({ importing: file.name, importError: null });
  try { setWork(await backend().importFile(file)); void reloadWorks(); }
  catch (error) { app.set({ importError: error }); }
  app.set({ importing: "" });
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
  try { setWork(await run()); app.set({ actionError: null }); return true; }
  catch (error) { app.set({ actionError: error }); return false; }
}

export function generate(scope: Scope, extra: Omit<GenerateBody, "scope"> = {}): Promise<boolean> {
  const { workId, voiceChoice } = app.get();
  backend().speaker?.stop();
  app.set({ playing: null });
  return act(() => backend().generate(workId, { scope, ...(voiceChoice ? { voice_id: voiceChoice } : {}), ...extra }))
    .then((ok) => { if (ok && !backend().demo) app.set({ voiceChoice: "" }); return ok; });
}
export const stop = (): Promise<boolean> => act(() => backend().stop(app.get().workId));

/** 選んだ声は、次に「作る」を押したときに一緒に送る（選んだだけでは何も作り直さない）。 */
export async function chooseVoice(voiceId: string): Promise<void> {
  const work = app.get().work;
  if (!work || voiceId === (app.get().voiceChoice || work.voice_id)) return;
  // 本番では、声を変えるとできた章も作り直しになる。取り消せないので確かめる。
  if (!backend().demo && work.chapters_done > 0 && voiceId !== work.voice_id
    && !(await confirmDialog({ title: t("voice.changeTitle"), body: t("voice.changeBody", { n: work.chapters_done }), confirmLabel: t("voice.changeConfirm") }))) return;
  backend().speaker?.stop();
  app.set({ voiceChoice: voiceId, playing: null });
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

export function play(index: number | null): void {
  backend().speaker?.stop();
  app.set({ playing: index });
}
