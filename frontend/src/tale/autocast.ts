/** おまかせ配役の状態。作るのも割り当てるのもサーバーの仕事で、ここは「始める・止める・状態を読む」だけ
 *  （画面を移っても・閉じても続く。開き直すと、サーバーの状態から続きを出す）。 */
import { createStore } from "@forge/kit";
import { backend, type Autocast } from "../api";
import { loadCastVoices, loadShelves } from "../cv/state";
import { app, castChanged, reloadActivity } from "../state";

interface AutocastState { workId: string; status: Autocast | null; error: unknown; busy: boolean }
export const autocast = createStore<AutocastState>({ workId: "", status: null, error: null, busy: false });

export const autocastRunning = (status: Autocast | null | undefined): boolean => status?.state === "running" || status?.state === "stopping";

let timer = 0;
function take(workId: string, status: Autocast): void {
  if (autocast.get().workId !== workId) return;
  const before = autocast.get().status;
  autocast.set({ status, error: null });
  // 声が 1 つ増えるたび・終わったときに、配役と棚を読み直す（読むだけ）。
  if (before && (before.made.length !== status.made.length || (autocastRunning(before) && !autocastRunning(status)))) {
    void loadCastVoices(workId);
    void loadShelves();
    if (!autocastRunning(status) && app.get().workId === workId) castChanged();
  }
  clearTimeout(timer);
  if (autocastRunning(status)) timer = setTimeout(() => { void loadAutocast(workId); }, 1500) as unknown as number;
}

export async function loadAutocast(workId: string): Promise<void> {
  const api = backend().autocast;
  if (!api || !workId) { clearTimeout(timer); autocast.set({ workId, status: null, error: null }); return; }
  if (autocast.get().workId !== workId) { clearTimeout(timer); autocast.set({ workId, status: null, error: null }); }
  try { take(workId, await api.get(workId)); }
  catch {
    // 次の回でもう一度読む（切れている間も画面は残す）。
    clearTimeout(timer);
    if (autocast.get().workId === workId && autocastRunning(autocast.get().status)) timer = setTimeout(() => { void loadAutocast(workId); }, 4000) as unknown as number;
  }
}

async function ask(run: (api: NonNullable<ReturnType<typeof backend>["autocast"]>, workId: string) => Promise<Autocast>): Promise<void> {
  const api = backend().autocast;
  const { workId, busy } = autocast.get();
  if (!api || !workId || busy) return;
  autocast.set({ busy: true, error: null });
  try { take(workId, await run(api, workId)); }
  catch (error) { if (autocast.get().workId === workId) autocast.set({ error }); }
  finally { autocast.set({ busy: false }); void reloadActivity(); }
}
export const startAutocast = (): Promise<void> => ask((api, id) => api.start(id));
export const stopAutocast = (): Promise<void> => ask((api, id) => api.stop(id));
