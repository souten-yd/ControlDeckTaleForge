import type { ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { expertStore, MiniProgress, setExpert, setLocale, Shell, t, useLocale, type NavItem } from "@forge/kit";
import { backend } from "./api";
import "./cast/messages";
import { FixSheet } from "./cast/lines";
import { SeriesSheet } from "./cast/page";
import { analysisProgress, cast, castRunning, openCast, stopAnalysis } from "./cast/state";
import { CreateView } from "./create";
import "./cv/messages";
import { CvPicker, CvSheet } from "./cv/shelf";
import { cv } from "./cv/state";
import { CvStudio } from "./cv/studio";
import { ActivityView, LibraryView, PageError, SettingsView } from "./library";
import "./messages";
import { AttentionSheet, RenameSheet } from "./sheets";
import { app, isRunning, navigate, reloadAll, stop, type View } from "./state";

/** 試し版では「状況」に開発の状況を出す。 */
let statusView: (() => ReactNode) | null = null;

function App() {
  useLocale();
  const view = app.use((state) => state.view);
  const work = app.use((state) => state.work);
  const works = app.use((state) => state.works);
  const analysis = cast.use((state) => state.status);
  const castOpen = cast.use((state) => state.open);
  const stopAsked = cast.use((state) => state.stopAsked);
  // CV スタジオは、どこから開いても同じ 1 枚（戻るで元の画面へ）。
  const studioOpen = cv.use((state) => state.studio.open);
  const activity = app.use((state) => state.activity);
  // ナビの数は、サーバーで動いている作業と、利用者を待っている作業（どの画面にいても分かる）。
  const active = activity ? activity.running + activity.attention : works.filter(isRunning).length || (isRunning(work) ? 1 : 0);
  const nav: NavItem<Exclude<View, "settings">>[] = [
    { id: "create", label: t("fk.create"), icon: "create" },
    { id: "library", label: t("fk.library"), icon: "library" },
    { id: "activity", label: t("fk.activity"), icon: "activity", count: statusView ? undefined : active || undefined },
  ];
  // 「作る」には進み具合が出ている。ほかの画面にいる間だけ、下の帯で見せる。
  const mini = work && isRunning(work) && view !== "create" ? (
    <MiniProgress count={1} onOpen={() => navigate("create")} onCancel={() => void stop()}
      job={{ id: work.id, title: work.title, state: "running", cancelRequested: work.progress.state === "stopping",
        progress: work.progress.utterances_target ? work.progress.utterances_done / work.progress.utterances_target : null }} />
  ) : work && analysis && castRunning(analysis) && !(view === "create" && castOpen) ? (
    // 話者の解析は長い。ほかの画面にいる間も、下の帯で見せる（押すと「人物と声」へ）。
    <MiniProgress count={1} onOpen={() => { navigate("create"); openCast(); }} onCancel={() => void stopAnalysis()}
      job={{ id: `cast-${work.id}`, title: t("cast.run.title", { i: analysisProgress(analysis).step, n: analysisProgress(analysis).steps, stage: t(`cast.stage.${analysis.stage || "cast"}`) }),
        state: "running", cancelRequested: stopAsked || Boolean(analysis.stop_requested), progress: analysisProgress(analysis).value }} />
  ) : undefined;
  return (
    <Shell title="TaleForge" nav={nav} current={view === "settings" ? null : view} onNavigate={navigate}
      settingsActive={view === "settings"} onSettings={() => navigate(view === "settings" ? "create" : "settings")} mini={mini}>
      {!studioOpen && view !== "create" && <PageError />}
      {studioOpen && <CvStudio />}
      {!studioOpen && view === "create" && <CreateView />}
      {!studioOpen && view === "library" && <LibraryView />}
      {!studioOpen && view === "activity" && (statusView ? statusView() : <ActivityView />)}
      {!studioOpen && view === "settings" && <SettingsView />}
      <AttentionSheet />
      <RenameSheet />
      {!studioOpen && <FixSheet work={work} />}
      <SeriesSheet />
      <CvSheet />
      <CvPicker />
    </Shell>
  );
}

export function boot(options: { status?: () => ReactNode } = {}): void {
  if (typeof document === "undefined") return;
  const container = document.getElementById("app");
  if (!container) return;
  statusView = options.status ?? null;
  const { host, prefs } = backend();
  if (container.dataset.startView === "settings") app.set({ view: "settings" });

  // エキスパートと言語はサーバー側の好みに覚える（不透明 origin の枠ではブラウザに何も残せない）。
  const applyPrefs = () => {
    const saved = prefs.get();
    setExpert(saved.expert);
    if (saved.locale === "ja" || saved.locale === "en") setLocale(saved.locale);
  };
  void prefs.ready.then(() => {
    applyPrefs();
    expertStore.subscribe(() => { if (prefs.get().expert !== expertStore.get().on) prefs.set({ expert: expertStore.get().on }); });
  });
  // ControlDeck が言語を変えても、自分で選んだ言語は保つ。
  host.on("locale.changed", applyPrefs);
  host.on("connected", () => { void prefs.reload().then(applyPrefs); void reloadAll(); });
  host.on("visibility.changed", (data: { visible?: boolean }) => { if (data?.visible !== false) void reloadAll(); });

  createRoot(document.getElementById("root") ?? container).render(<App />);
  void host.ready.then(() => {
    container.setAttribute("aria-busy", "false");
    document.getElementById("skeleton")?.remove();
    void reloadAll();
  });
}
