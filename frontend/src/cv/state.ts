/** CV スタジオの状態と操作。サーバーが正で、ここは写しを持つだけ（操作のたびに読み直す）。 */
import { confirmDialog, createStore, describeError, t, toast } from "@forge/kit";
import { backend } from "../api";
import type { Impact } from "../cast/api";
import type { Capabilities, CastRow, CastVoices, Cv, CvList, CvMethod, Draft, DraftBody, SaveBody, SonicVoice } from "./api";

/** 声を作った後に割り当てる人物（「人物と声」から来たとき）。 */
export interface ForPerson { workId: string; id: string; name: string; seriesId: string | null }
export interface StudioState {
  open: boolean;
  forPerson: ForPerson | null;
  /** この CV の声を作り直す（名前と配役はそのまま）。 */
  replace: Cv | null;
  /** 最初に出す作り方と説明文（作り直し・SonicForge の声を元に調整するとき）。 */
  method: CvMethod;
  seedDescription: string;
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
  open: false, forPerson: null, replace: null, method: "description", seedDescription: "", draft: null, starting: false, saving: false,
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

/* ── スタジオ（作る・試聴・保存） ───────────────────────────────────────── */
export function openStudio(options: { forPerson?: ForPerson; replace?: Cv; method?: CvMethod; description?: string } = {}): void {
  cv.set({
    studio: { ...blankStudio(), open: true, forPerson: options.forPerson ?? null, replace: options.replace ?? null,
      method: options.method ?? "description", seedDescription: options.description ?? options.replace?.description ?? "" },
    detailId: "", picker: null,
  });
  void loadShelves();
}

/** 閉じる。作りかけの候補は捨てる（保存していない声は残さない）。 */
export function closeStudio(): void {
  const { draft } = cv.get().studio;
  clearTimeout(timer);
  if (draft) void api().discardDraft(draft.id).catch(() => {});
  cv.set({ studio: blankStudio() });
}

let timer = 0;
function watch(): void {
  clearTimeout(timer);
  const draft = cv.get().studio.draft;
  if (!draft || draft.state !== "running") return;
  timer = setTimeout(async () => {
    try {
      const next = await api().draft(draft.id);
      if (cv.get().studio.draft?.id === draft.id) patchStudio({ draft: next });
    } catch { /* 次の回でもう一度読む */ }
    watch();
  }, 900) as unknown as number;
}

export async function startDraft(body: DraftBody): Promise<void> {
  const old = cv.get().studio.draft;
  patchStudio({ starting: true, error: null });
  try {
    if (old) await api().discardDraft(old.id).catch(() => {});
    patchStudio({ draft: await api().startDraft(body), starting: false });
    watch();
  } catch (error) { patchStudio({ starting: false, error, draft: null }); }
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

/** 保存する。人物から来たときは、続けてその人物に割り当てるか確かめる。 */
export async function saveDraft(body: SaveBody): Promise<void> {
  const { draft, forPerson, replace } = cv.get().studio;
  if (!draft) return;
  patchStudio({ saving: true, error: null });
  try {
    const saved = await api().saveDraft(draft.id, { ...body, ...(replace ? { replace: replace.id } : {}) });
    cv.set({ studio: blankStudio() });
    if (!forPerson) toast(t(replace ? "cv.saved.replaced" : "cv.saved", { name: saved.name }));   // 人物から来たときは、続く確認が知らせになる
    await loadShelves();
    if (forPerson) {
      await loadCastVoices(forPerson.workId);
      const person = cv.get().castVoices?.characters.find((row) => row.id === forPerson.id);
      if (person) { cv.set({ picker: { person, pending: null, busy: false }, pickerFor: forPerson }); await previewAssign(saved); }
    } else if (replace) cv.set({ detailId: saved.id });
  } catch (error) { patchStudio({ saving: false, error }); }
}

/* ── 棚 ─────────────────────────────────────────────────────────────────── */
export const openDetail = (id: string): void => cv.set({ detailId: id });
export const closeDetail = (): void => cv.set({ detailId: "" });

export async function updateCv(id: string, body: Parameters<ReturnType<typeof api>["update"]>[1]): Promise<boolean> {
  try { await api().update(id, body); await loadShelves(); return true; }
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
