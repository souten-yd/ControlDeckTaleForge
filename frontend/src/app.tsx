import { createRoot } from "react-dom/client";
import { expertStore, MiniProgress, setExpert, setLocale, t, useLocale, type NavItem } from "@forge/kit";
import { backend } from "./api";
import "./cast/messages";
import { FixSheet } from "./cast/lines";
import { SeriesSheet } from "./cast/page";
import { cast, closeCast } from "./cast/state";
import { CreateView } from "./create";
import "./cv/messages";
import { CvPicker, CvSheet } from "./cv/shelf";
import { closeStudio, cv } from "./cv/state";
import { CvStudio } from "./cv/studio";
import { ActivityView, LibraryView, PageError, SettingsView } from "./library";
import "./messages";
import { runActive } from "./flow/api";
import "./flow/messages";
import { RangeSheet } from "./flow/sheet";
import { flow, stopFlow } from "./flow/state";
import { runPosition, stepLabel } from "./flow/words";
import { AttentionSheet, RenameSheet } from "./sheets";
import { app, inFlight, isRunning, listeningChapter, navigate, reloadAll, stop, type View } from "./state";
import { connectHostShell } from "./hostshell";
import { ScriptPlayer } from "./script";
import "./tale/messages";
import { TaleShell } from "./tale/shell";

function App() {
  useLocale();
  const view = app.use((state) => state.view);
  const work = app.use((state) => state.work);
  const works = app.use((state) => state.works);
  const castOpen = cast.use((state) => state.open);
  // CV スタジオは、どこから開いても同じ 1 枚（戻るで元の画面へ）。
  const studioOpen = cv.use((state) => state.studio.open);
  const activity = app.use((state) => state.activity);
  const run = flow.use((state) => (state.workId === work?.id ? state.flow?.run : null));
  // ナビの数は、サーバーで動いている作業と、利用者を待っている作業（どの画面にいても分かる）。
  const active = activity ? activity.running + activity.attention : works.filter(inFlight).length || (runActive(run) ? 1 : 0);
  const nav: NavItem<Exclude<View, "settings">>[] = [
    { id: "create", label: t("fk.create"), icon: "create" },
    { id: "library", label: t("fk.library"), icon: "library" },
    { id: "activity", label: t("fk.activity"), icon: "activity", count: active || undefined },
  ];
  // 本の画面には進みが出ている。ほかの画面にいる間だけ、下の帯で見せる（押すと本へ戻る）。
  const away = view !== "create" || castOpen || studioOpen;
  const mini = work && run && (run.state === "running" || run.state === "stopping") && away ? (
    <MiniProgress count={1} onOpen={() => { closeCast(); closeStudio(); navigate("create"); }} onCancel={() => void stopFlow()}
      job={{ id: `flow-${work.id}`, title: `${work.title}${t("list.dot")}${t("flow.run.title", { ...runPosition(run), step: stepLabel(run.step) })}`,
        state: "running", cancelRequested: run.state === "stopping", progress: run.wait ? null : run.progress }} />
  ) : work && isRunning(work) && !run && view !== "create" ? (
    // 行ごとの取り直し（短い作業）。
    <MiniProgress count={1} onOpen={() => navigate("create")} onCancel={() => void stop()}
      job={{ id: work.id, title: work.title, state: "running", cancelRequested: work.progress.state === "stopping",
        progress: work.progress.utterances_target ? work.progress.utterances_done / work.progress.utterances_target : null }} />
  ) : undefined;
  // 聴いている章は、ほかの画面へ移っても鳴り続ける（同じ部品を、舞台か下の小さな帯として出す）。
  const playing = app.use((state) => state.playing);
  const playerOpen = app.use((state) => state.playerOpen);
  const listening = listeningChapter(work, playing);
  const stage = listening !== null && playerOpen && view === "create" && !studioOpen && !castOpen;
  return (
    <TaleShell nav={nav} current={view === "settings" ? null : view} onNavigate={navigate} stage={stage}
      settingsActive={view === "settings"} onSettings={() => navigate(view === "settings" ? "create" : "settings")}
      docked={stage ? 0 : (listening !== null ? 1 : 0) + (mini ? 1 : 0)}
      dock={<>
        {work && listening !== null && <ScriptPlayer key={work.id + listening} work={work} index={listening} mini={!stage} />}
        {!stage && mini}
      </>}>
      {!stage && !studioOpen && view !== "create" && <PageError />}
      {studioOpen && <CvStudio />}
      {!stage && !studioOpen && view === "create" && <CreateView />}
      {!studioOpen && view === "library" && <LibraryView />}
      {!studioOpen && view === "activity" && <ActivityView />}
      {!studioOpen && view === "settings" && <SettingsView />}
      <AttentionSheet />
      <RenameSheet />
      <RangeSheet />
      {!studioOpen && <FixSheet work={work} />}
      <SeriesSheet />
      <CvSheet />
      <CvPicker />
    </TaleShell>
  );
}

export function boot(): void {
  if (typeof document === "undefined") return;
  const container = document.getElementById("app");
  if (!container) return;
  const { host, prefs } = backend();
  connectHostShell(host);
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
    // 本があれば、開いた最初の画面は本棚（聴く・続きを作るの入口）。作っている最中の本があるときは「作る」のまま。
    void reloadAll().then(() => {
      const state = app.get();
      if (state.view === "create" && state.works.length > 0 && !isRunning(state.work) && !runActive(flow.get().flow?.run) && !state.importing) navigate("library");
    });
  });
}
