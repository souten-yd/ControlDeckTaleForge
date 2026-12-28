/** CV スタジオの状態と操作。サーバーが正で、ここは写しを持つだけ（操作のたびに読み直す）。 */
import { confirmDialog, createStore, describeError, t, toast } from "@forge/kit";
import { backend } from "../api";
import type { Impact } from "../cast/api";
import type { Capabilities, CastRow, CastVoices, Cv, CvList, CvMethod, Draft, DraftBody, SaveBody, SonicVoice } from "./api";

/** 声を作った後に割り当てる人物（「人物と声」から来たとき）。 */
export interface ForPerson { workId: string; id: string; name: string; seriesId: string | null }
export interface StudioState {
  narrator?: string;
  open: boolean;
  forPerson: ForPerson | null;
  /** この CV の声を作り直す（名前と配役はそのまま）。 */
  replace: Cv | null;
  /** 最初に出す作り方と説明文（作り直し・SonicForge の声を元に調整するとき・作りかけを開き直すとき）。 */
  method: CvMethod;
  seedDescription: string;
  seedName: string;
  seedSample: string;
  draft: Draft | null;
  starting: boolean;
  saving: boolean;
  error: unknown;
  sonic: SonicVoice[] | null;
  sonicError: unknown;
}
/** 人物の声を選ぶシート。impact が入っていれば「変える前の確認」を出している。 */
export interface PickerState { person: CastRow; pending: { cv: Cv | null; impact: Impact } | null; busy: boolean }

interface CvState {
  caps: Capabilities | null;
  list: CvList | null;
  loadError: unknown;
  studio: StudioState;
  /** 棚で開いている声。 */
  detailId: string;
  castWorkId: string;
  castVoices: CastVoices | null;
  picker: PickerState | null;
  /** シートを開いた人物（そこから「新しく作る」へ進むときに渡す）。 */
  pickerFor: ForPerson | null;
  /** ライブラリで開いている棚（本／声）。 */
  libraryTab: "books" | "voices";
}

const blankStudio = (): StudioState => ({
  open: false, forPerson: null, replace: null, method: "description", seedDescription: "", seedName: "", seedSample: "", draft: null, starting: false, saving: false,
  error: null, sonic: null, sonicError: null,
});
export const cv = createStore<CvState>({ caps: null, list: null, loadError: null, studio: blankStudio(), detailId: "", castWorkId: "", castVoices: null, picker: null, pickerFor: null, libraryTab: "books" });
const api = () => backend().cv;
const patchStudio = (change: Partial<StudioState>): void => cv.set((state) => ({ studio: { ...state.studio, ...change } }));

export async function loadShelves(): Promise<void> {
  try {
    const [caps, list] = await Promise.all([cv.get().caps ?? api().capabilities(), api().list()]);
    cv.set({ caps, list, loadError: null });
  } catch (error) { cv.set({ loadError: error }); }
}

/* ── スタジオ（作る・試聴・保存） ─────────────────────────────────────────
   作るのも、登録して配役するのも、サーバーのジョブ。画面は「始める・選ぶ・状態を読む」だけで、
   閉じても・移っても・読み直しても、作りかけはサーバーに残り、開き直すと続きが出る。 */
const sameContext = (draft: Draft, options: { narrator?: string; forPerson?: ForPerson; replace?: Cv }): boolean =>
  draft.context.narrator === options.narrator && (draft.context.for_person?.id ?? "") === (options.forPerson?.id ?? "") && (draft.context.for_person?.work_id ?? "") === (options.forPerson?.workId ?? "")
  && (draft.context.replace ?? "") === (options.replace?.id ?? "");

export async function openStudio(options: { narrator?: string; forPerson?: ForPerson; replace?: Cv; method?: CvMethod; description?: string; resume?: string } = {}): Promise<void> {
  cv.set({ detailId: "", picker: null });
  await loadShelves();
  // 作りかけ（作っている・選択待ち・登録中・失敗）があれば、その続きを出す。
  let draft: Draft | undefined;
  try {
    const drafts = await api().drafts();
    draft = options.resume ? drafts.find((item) => item.id === options.resume) : drafts.find((item) => sameContext(item, options));
  } catch { /* 読めなければ、新しく始める */ }
  if (draft) {
    const person = draft.context.for_person;
    const replace = draft.context.replace ? cv.get().list?.voices.find((item) => item.id === draft!.context.replace) ?? null : null;
    cv.set({ studio: { ...blankStudio(), open: true, narrator: draft.context.narrator, draft, method: draft.method, seedDescription: draft.input.description ?? "",
      seedName: draft.input.name ?? "", seedSample: draft.input.sample_text ?? "", saving: draft.state === "saving", replace,
      forPerson: person ? { workId: person.work_id, id: person.id, name: person.name, seriesId: person.series_id } : null } });
    watch();
    return;
  }
  cv.set({ studio: { ...blankStudio(), open: true, narrator: options.narrator, forPerson: options.forPerson ?? null, replace: options.replace ?? null,
    method: options.method ?? "description", seedDescription: options.description ?? options.replace?.description ?? "" } });
}

/** 画面を閉じるだけ。作りかけはサーバーに残り、作っている途中ならそのまま進む（「状況」から戻れる）。 */
export function closeStudio(): void {
  clearTimeout(timer);
  cv.set({ studio: blankStudio() });
  onActivityChanged?.();
}

/** 作りかけを捨てる（利用者が選んだときだけ）。 */
export async function discardDraft(): Promise<void> {
  const draft = cv.get().studio.draft;
  if (!draft) return;
  clearTimeout(timer);
  try { await api().discardDraft(draft.id); } catch { /* もう無い */ }
  patchStudio({ draft: null, saving: false, error: null });
  onActivityChanged?.();
}

let timer = 0;
function watch(): void {
  clearTimeout(timer);
  const draft = cv.get().studio.draft;
  if (!draft || (draft.state !== "running" && draft.state !== "saving")) return;
  timer = setTimeout(async () => {
    try {
      const next = await api().draft(draft.id);
      if (cv.get().studio.draft?.id === draft.id) {
        if (next.state === "saved") { await finishSaved(next); return; }
        patchStudio({ draft: next, saving: next.state === "saving" });
      }
    } catch { /* 次の回でもう一度読む（切れている間も画面は残す） */ }
    watch();
  }, 900) as unknown as number;
}

export async function startDraft(body: DraftBody): Promise<void> {
  const { draft: old, forPerson, replace } = cv.get().studio;
  patchStudio({ starting: true, error: null });
  const context = {
    narrator: cv.get().studio.narrator,
    ...(forPerson ? { for_person: { work_id: forPerson.workId, id: forPerson.id, name: forPerson.name, series_id: forPerson.seriesId } } : {}),
    ...(replace ? { replace: replace.id } : {}),
  };
  try {
    // 前の作りかけはサーバーが捨てる（画面が 2 つの口を順に呼ばない）。
    patchStudio({ draft: await api().startDraft({ ...body, context, ...(old ? { discard: old.id } : {}) }), starting: false });
    watch();
  } catch (error) { patchStudio({ starting: false, error }); }
  onActivityChanged?.();
}

export async function cancelDraft(): Promise<void> {
  const draft = cv.get().studio.draft;
  if (!draft) return;
  try { patchStudio({ draft: await api().cancelDraft(draft.id) }); } catch (error) { patchStudio({ error }); }
}

export async function loadSonicVoices(): Promise<void> {
  patchStudio({ sonicError: null });
  try { patchStudio({ sonic: (await api().sonicVoices()).voices }); }
  catch (error) { patchStudio({ sonic: [], sonicError: error }); }
}

/** 選んだ候補で保存を始める。登録・台帳・（人物から来たときは）配役まで、続きはサーバーが進める。 */
export async function saveDraft(body: SaveBody): Promise<void> {
  const { draft, forPerson, replace } = cv.get().studio;
  if (!draft) return;
  patchStudio({ saving: true, error: null });
  try {
    const next = await api().saveDraft(draft.id, {
      ...body, narrator: cv.get().studio.narrator, ...(replace ? { replace: replace.id } : {}),
      ...(forPerson ? { assign_to: { work_id: forPerson.workId, character_id: forPerson.id } } : {}),
    });
    if (next.state === "saved") { await finishSaved(next); return; }
    patchStudio({ draft: next, saving: next.state === "saving" });
    watch();
  } catch (error) { patchStudio({ saving: false, error }); }
}

/** 保存が済んだ（サーバーが知らせた）。画面を閉じて、棚と配役を読み直す。 */
async function finishSaved(draft: Draft): Promise<void> {
  const { forPerson, replace } = cv.get().studio;
  clearTimeout(timer);
  cv.set({ studio: blankStudio() });
  await loadShelves();
  const saved = cv.get().list?.voices.find((item) => item.id === draft.cv_id);
  const name = saved?.name ?? "";
  if (forPerson && !draft.assign_error) toast(t("cv.assign.done", { who: forPerson.name, name }));
  else toast(t(replace ? "cv.saved.replaced" : "cv.saved", { name }));
  if (draft.context.narrator === "default" && !draft.assign_error) await backend().prefs.reload();
  if (draft.assign_error) toast(describeError({ code: draft.assign_error }), "danger");
  if (forPerson) await loadCastVoices(forPerson.workId);
  else if (replace && saved) cv.set({ detailId: saved.id });
  onCastChanged?.();
  onActivityChanged?.();
}

/* ── 棚 ─────────────────────────────────────────────────────────────────── */
export const openDetail = (id: string): void => cv.set({ detailId: id });
export const closeDetail = (): void => cv.set({ detailId: "" });

export async function updateCv(id: string, body: Parameters<ReturnType<typeof api>["update"]>[1]): Promise<boolean> {
  try { await api().update(id, body); await loadShelves(); onCastChanged?.(); return true; }
  catch (error) { toast(describeError(error), "danger"); return false; }
}

export async function deleteCv(target: Cv): Promise<void> {
  try {
    const { characters } = await api().remove(target.id, true);
    const body = characters > 0 ? t("cv.delete.bodyUsed", { n: characters }) : t("cv.delete.body");
    if (!(await confirmDialog({ title: t("cv.delete.title", { name: target.name }), body, confirmLabel: t("fk.deleteConfirm"), tone: "danger" }))) return;
    await api().remove(target.id, false);
    cv.set({ detailId: "" });
    toast(t("cv.deleted"));
    onCastChanged?.();
    await loadShelves();
    if (cv.get().castWorkId) void loadCastVoices(cv.get().castWorkId);
  } catch (error) { toast(describeError(error), "danger"); }
}

/* ── 配役（人物 → 声） ─────────────────────────────────────────────────── */
export async function loadCastVoices(workId: string): Promise<void> {
  if (!workId) { cv.set({ castWorkId: "", castVoices: null }); return; }
  if (cv.get().castWorkId !== workId) cv.set({ castWorkId: workId, castVoices: null });
  try {
    const castVoices = await api().castVoices(workId);
    if (cv.get().castWorkId === workId) cv.set({ castVoices });
  } catch { /* 解析の前は人物がいない。画面は「まだ」のままにする */ }
}

export function openPicker(person: CastRow, forPerson: ForPerson): void {
  cv.set({ picker: { person, pending: null, busy: false }, pickerFor: forPerson });
  void loadShelves();
}
export const closePicker = (): void => cv.set({ picker: null });
export const cancelAssign = (): void => cv.set((state) => ({ picker: state.picker && { ...state.picker, pending: null } }));

/** 選んだ声にすると、別の声で読み直しになる量を先に見る。 */
export async function previewAssign(target: Cv | null): Promise<void> {
  const { picker, castWorkId } = cv.get();
  if (!picker) return;
  cv.set({ picker: { ...picker, busy: true } });
  try {
    const impact = await api().assign(castWorkId, picker.person.id, target?.id ?? null, true);
    cv.set({ picker: { ...picker, busy: false, pending: { cv: target, impact } } });
  } catch (error) { cv.set({ picker: { ...picker, busy: false } }); toast(describeError(error), "danger"); }
}

export async function applyAssign(): Promise<void> {
  const { picker, castWorkId } = cv.get();
  if (!picker?.pending) return;
  cv.set({ picker: { ...picker, busy: true } });
  try {
    await api().assign(castWorkId, picker.person.id, picker.pending.cv?.id ?? null, false);
    toast(picker.pending.cv ? t("cv.assign.done", { who: picker.person.name, name: picker.pending.cv.name }) : t("cv.assign.cleared", { who: picker.person.name }));
    cv.set({ picker: null });
    await Promise.all([loadCastVoices(castWorkId), loadShelves()]);
    onCastChanged?.();
  } catch (error) { cv.set({ picker: { ...picker, busy: false } }); toast(describeError(error), "danger"); }
}

/** 配役が変わると、できた章が作り直しになる。本の状態を読み直す側（state.ts）がここへ入れる。 */
let onCastChanged: (() => void) | null = null;
export function setCastChanged(listener: () => void): void { onCastChanged = listener; }
/** 作業が始まった・終わった。「状況」を読み直す側（state.ts）がここへ入れる。 */
let onActivityChanged: (() => void) | null = null;
export function setActivityChanged(listener: () => void): void { onActivityChanged = listener; }
