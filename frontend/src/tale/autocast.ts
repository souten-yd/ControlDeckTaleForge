/** おまかせ配役の結果（作った声・見送った人物）。作るのも割り当てるのもサーバーの仕事で、始める・止めるは
 *  制作の流れ（「声を決める」の工程）。ここは結果を読むだけ。 */
import { createStore } from "@forge/kit";
import { backend, type Autocast } from "../api";
import { loadCastVoices, loadShelves } from "../cv/state";
import { app, castChanged } from "../state";

interface AutocastState { workId: string; status: Autocast | null }
export const autocast = createStore<AutocastState>({ workId: "", status: null });

export const autocastRunning = (status: Autocast | null | undefined): boolean => status?.state === "running" || status?.state === "stopping";

let timer = 0;
function take(workId: string, status: Autocast): void {
  if (autocast.get().workId !== workId) return;
  const before = autocast.get().status;
  autocast.set({ status });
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
  if (!api || !workId) { clearTimeout(timer); autocast.set({ workId, status: null }); return; }
  if (autocast.get().workId !== workId) { clearTimeout(timer); autocast.set({ workId, status: null }); }
  try { take(workId, await api.get(workId)); }
  catch {
    // 次の回でもう一度読む（切れている間も画面は残す）。
    clearTimeout(timer);
    if (autocast.get().workId === workId && autocastRunning(autocast.get().status)) timer = setTimeout(() => { void loadAutocast(workId); }, 4000) as unknown as number;
  }
}
