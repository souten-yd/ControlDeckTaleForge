import { Narrator } from "./narrator";
import { Cover } from "./tale/cover";
import { Badge, Button, Card, Chips, EmptyState, ErrorNotice, ExpertHint, ExpertOnly, Facts, Field, hasMessage, List, ListItem, MenuButton, Notice, Progress, Row, Section, Select, Stack, Tabs, describeError, setLocale, t, useExpert, useLocale, type MenuItem } from "@forge/kit";
import { useEffect } from "react";
import { backend, canPlay, type ActivityItem, type WorkState, type WorkSummary } from "./api";
import { openCast } from "./cast/state";
import { openStudio } from "./cv/state";
import { ShelfView } from "./cv/shelf";
import { cv, loadShelves } from "./cv/state";
import { fullRange, runActive, runHalted, type LineItem } from "./flow/api";
import { StepStrip } from "./flow/card";
import { flow, leaveLine, moveFirst, openSheet, resumeWork } from "./flow/state";
import { briefLine, stepLabel, stepsText } from "./flow/words";
import { count, formatRest } from "./format";
import { app, chooseLlm, deleteWork, dismissImport, inFlight, navigate, newBook, openWork, play, reloadLlm } from "./state";

const TONE: Record<WorkState, "ok" | "warn" | "danger" | "accent" | undefined> = {
  imported: undefined, generating: "accent", paused: "warn", partial: "accent", done: "ok", failed: "danger",
};

async function listen(work: WorkSummary): Promise<void> {
  await openWork(work.id);
  const current = app.get().work;
  if (current?.id !== work.id) return;
  const point = current.listening?.position;
  if (point && canPlay(current.chapters[point.chapter])) play(point.chapter, point);
  else if (!point) {
    const first = current.chapters.find(c => c.state !== "empty");
    if (first && canPlay(first)) play(first.index);
  }
}
const listenLabel = (work: WorkSummary): string => t(work.finished ? "read.again" : work.has_position ? "read.resume" : "read.play");
const canListen = (work: WorkSummary): boolean => Boolean(backend().script && work.playable);

/** 要対応・止まっている・失敗の印。どの大きさの棚でも必ず出す。 */
function BookBadges({ work }: { work: WorkSummary }) {
  const run = work.flow?.run;
  return (
    <span className="tf-book-badges">
      {work.attention > 0 && <Badge tone="warn">{t("attention.count", { n: count(work.attention) })}</Badge>}
      {work.speakers?.state === "succeeded" && work.speakers.attention > 0 && <Badge tone="warn">{t("cast.attention.count", { n: count(work.speakers.attention) })}</Badge>}
      {run?.state === "failed" && <Badge tone="danger">{t("flow.badge.failed")}</Badge>}
      {run?.state === "paused" && <Badge tone="warn">{t("flow.badge.paused")}</Badge>}
      {run?.state === "queued" && <Badge>{t("flow.badge.queued")}</Badge>}
      {(run?.state === "running" || run?.state === "stopping") && <Badge tone="accent">{t("flow.badge.running")}</Badge>}
      {!work.flow && <Badge tone={TONE[work.state]}>{t(`library.state.${work.state}`)}</Badge>}
    </span>
  );
}

/** 「続きを聴く」。棚のいちばん上の主役（聴きかけの本があるときだけ）。 */
function ContinueHero({ work }: { work: WorkSummary }) {
  return (
    <section className="tf-hero" data-tf-continue aria-label={t("shelf.continue")}>
      <button type="button" className="tf-hero-cover" tabIndex={-1} aria-hidden="true" onClick={() => void listen(work)}><Cover title={work.title} size="l" /></button>
      <div className="tf-hero-body">
        <small className="tf-eyebrow">{t("shelf.continue")}</small>
        <h2 className="tf-hero-title">{work.title}</h2>
        <p className="tf-hero-facts">{t("library.facts", { done: count(work.chapters_done), n: count(work.chapters_total), chars: count(work.chars) })}</p>
        <button type="button" className="tf-gold" data-tf-continue-play onClick={() => void listen(work)}>
          <svg viewBox="0 0 32 32" width="18" height="18" fill="currentColor" aria-hidden="true"><path d="M9 5l18 11-18 11Z" /></svg>{t("read.resume")}
        </button>
      </div>
    </section>
  );
}

/** 本を開いてから、範囲を選ぶシートを出す（章の一覧と状態は、開いた本の道から読む）。 */
async function chooseFor(work: WorkSummary): Promise<void> {
  await openWork(work.id);
  if (app.get().work?.id === work.id) openSheet({ kind: "work", workId: work.id, title: work.title }, flow.get().flow?.next.range ?? fullRange());
}

function BookCard({ work }: { work: WorkSummary }) {
  const run = work.flow?.run;
  const running = run?.state === "running" || run?.state === "stopping";
  const items: MenuItem[] = [
    { id: "open", label: t("library.open"), icon: "play", onSelect: () => void openWork(work.id) },
    ...(runHalted(run) ? [{ id: "resume", label: t("flow.go.resume"), icon: "play", onSelect: () => void resumeWork(work.id) }] : []),
    ...(run?.state === "queued" ? [
      { id: "first", label: t("flow.line.first"), icon: "back", disabled: (run.ahead ?? 0) <= 1, onSelect: () => void moveFirst(work.id) },
      { id: "leave", label: t("flow.line.leave"), icon: "close", onSelect: () => void leaveLine(work.id) },
    ] : []),
    ...(running ? [{ id: "stop", label: t("run.stop"), icon: "stop", onSelect: () => void leaveLine(work.id) }] : []),
    ...(!runActive(run) ? [{ id: "range", label: t("flow.choose"), icon: "sliders", onSelect: () => void chooseFor(work) }] : []),
    { id: "delete", label: t("fk.delete"), icon: "trash", tone: "danger", disabled: inFlight(work), onSelect: () => void deleteWork(work) },
  ];
  return (
    <li className="tf-book" data-tf-book data-state={work.state} data-run={run?.state}>
      <button type="button" className="tf-book-cover" tabIndex={-1} aria-hidden="true" onClick={() => void openWork(work.id)}>
        <Cover title={work.title} />
        {running && <span className="tf-book-making" />}
      </button>
      <div className="tf-book-body">
        <div className="tf-book-head">
          <button type="button" className="tf-link tf-book-title" data-tf-work={work.id} onClick={() => void openWork(work.id)}>{work.title}</button>
          <MenuButton label={t("fk.more")} items={items} />
        </div>
        <span className="tf-book-facts" data-tf-book-facts>
          {t("library.facts", { done: count(work.chapters_done), n: count(work.chapters_total), chars: count(work.chars) })}
          {running && run?.eta_sec != null ? `${t("list.dot")}${t("flow.run.eta", { eta: formatRest(run.eta_sec) })}` : ""}
        </span>
        {work.flow && <span className="tf-book-flow" data-tf-book-flow><StepStrip steps={work.flow.steps} /><span>{briefLine(work.flow)}</span></span>}
        <BookBadges work={work} />
        {running && <Progress value={run?.progress ?? null} />}
        {canListen(work) && <button type="button" className="tf-listen" data-tf-library-play onClick={() => void listen(work)}>
          <svg viewBox="0 0 32 32" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M9 5l18 11-18 11Z" /></svg>{listenLabel(work)}
        </button>}
      </div>
    </li>
  );
}

/** 順番待ちの並びを 1 行で。押すと「状況」で並びを直せる。 */
function LineBar() {
  const line = flow.use((state) => state.line) ?? [];
  if (!line.length) return null;
  const head = line.find((item) => item.state !== "queued");
  const waiting = line.filter((item) => item.state === "queued").length;
  return (
    <button type="button" className="tf-linebar" data-tf-linebar onClick={() => navigate("activity")}>
      <i className="tf-glyph-now" aria-hidden="true" />
      <span>{head ? t("flow.linebar.now", { title: head.title }) : t("flow.linebar.idle")}{waiting ? `${t("list.dot")}${t("flow.linebar.waiting", { n: waiting })}` : ""}</span>
      <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
    </button>
  );
}

/** 何冊かを選んで、同じ範囲をまとめて頼む。まだ終わっていない本を選んでおく。 */
function askMany(works: WorkSummary[]): void {
  const picked = works.filter((work) => !runActive(work.flow?.run) && work.flow?.next.reason !== "done" && work.state !== "done").map((work) => work.id);
  openSheet({ kind: "many" }, fullRange(), { picked });
}

const addBook = () => { newBook(); navigate("create"); };

/** ライブラリ。本棚（作品ごとの状態だけの軽い一覧）と、声の棚（CV スタジオで作った声）。 */
export function LibraryView() {
  useLocale();
  const works = app.use((state) => state.works);
  const loaded = app.use((state) => state.loaded);
  const tab = cv.use((state) => state.libraryTab);
  const voices = cv.use((state) => state.list?.voices.length);
  useEffect(() => { void loadShelves(); }, []);
  // 聴きかけの本（まだ聴き終えていない）が主役。
  const current = works.find((work) => canListen(work) && work.has_position && !work.finished);
  return (
    <div className="tf-page tf-shelfpage" data-tf-view="library">
      <Tabs label={t("library.tabs")} value={tab} onChange={(next) => cv.set({ libraryTab: next })}
        tabs={[{ value: "books", label: t("library.tab.books", { n: works.length }), icon: "library" },
          { value: "voices", label: voices === undefined ? t("library.tab.voicesPlain") : t("library.tab.voices", { n: voices }), icon: "voice" }]} />
      {tab === "voices" ? <div className="tf-narrow"><ShelfView /></div> : (
        <>
          {current && <ContinueHero work={current} />}
          <LineBar />
          <Section title={t("shelf.title")} hint={works.length ? t("library.count", { n: works.length }) : undefined}
            action={<Row>
              {works.length > 1 && <Button size="sm" icon="batch" data-tf-many-open onClick={() => askMany(works)}>{t("flow.many.open")}</Button>}
              <Button size="sm" icon="plus" onClick={addBook}>{t("library.add")}</Button>
            </Row>}>
            {!loaded ? <p className="fk-hint">{t("fk.loading")}</p>
              : works.length === 0 ? <EmptyState action={<Button variant="primary" onClick={addBook}>{t("library.add")}</Button>}>{t("library.empty")}</EmptyState>
              : <ul className="tf-shelf">{works.map((work) => <BookCard key={work.id} work={work} />)}</ul>}
          </Section>
        </>
      )}
    </div>
  );
}

const ACTIVITY_TONE: Record<string, "ok" | "warn" | "danger" | "accent"> = { running: "accent", queued: "accent", paused: "warn", failed: "danger", waiting_choice: "warn" };
const PHASES = new Set(["narrator", "voicing", "waking", "waiting_node", "saving", "profiling", "designing", "receiving", "cloning", "previewing"]);
const word = (key: string, fallback: string): string => (hasMessage(key) ? t(key) : t(fallback));

function ActivityRow({ item }: { item: ActivityItem }) {
  const open = () => {
    if (item.kind === "voice") void openStudio({ resume: item.draft_id });
    else if (item.work_id) void openWork(item.work_id).then(() => { if (item.kind === "analysis" || item.kind === "autocast") openCast(); });
    else navigate("create");
  };
  const title = item.title || (item.kind === "voice" ? t("activity.untitledVoice") : "");
  const flowItem = item.kind === "flow";
  const halted = flowItem && (item.state === "paused" || item.state === "failed") && item.work_id;
  const sub = flowItem
    ? [item.step ? stepLabel(item.step) : "", item.from && item.to ? t("flow.run.asked", { range: stepsText(item.from, item.to) }) : "", item.state === "failed" && item.error ? describeError(item.error) : ""].filter(Boolean).join(t("list.dot"))
    : item.state === "queued" ? t("flow.run.queued", { n: count(item.ahead ?? 0) }) : item.state === "failed" && item.error ? describeError(item.error) : item.phase && PHASES.has(item.phase) ? t(`activity.phase.${item.phase}`) : undefined;
  return (
    <ListItem
      title={<button type="button" className="tf-link" data-tf-activity={item.kind} data-state={item.state} onClick={open}>{flowItem ? title : `${word(`activity.kind.${item.kind}`, "activity.kind.other")}${title ? `: ${title}` : ""}`}</button>}
      sub={sub || undefined}
      side={<Row>
        <Badge tone={ACTIVITY_TONE[item.state]}>{word(`activity.state.${item.state}`, "activity.state.other")}</Badge>
        {item.kind === "import" && item.state === "failed"
          ? <Button size="sm" onClick={() => void dismissImport(item.id)}>{t("activity.dismiss")}</Button>
          : halted
            ? <Button size="sm" variant="primary" icon="play" data-tf-activity-resume onClick={() => void resumeWork(item.work_id!)}>{t("flow.go.resume")}</Button>
            : <Button size="sm" onClick={open}>{t("activity.open")}</Button>}
      </Row>}>
      {item.state === "running" && <Progress value={item.progress} />}
    </ListItem>
  );
}

/** 制作の列の 1 冊。動いている本は止める、待っている本は先頭へ・列から抜く。 */
function LineRow({ item, firstWaiting, progress }: { item: LineItem; firstWaiting: boolean; progress: number | null }) {
  const queued = item.state === "queued";
  return (
    <li className="tf-lineup-row" data-tf-line-item={item.work_id} data-state={item.state}>
      <span className="tf-lineup-no" aria-hidden="true">{queued ? item.position : <i className="tf-glyph-now" />}</span>
      <span className="tf-lineup-text">
        <button type="button" className="tf-link" onClick={() => void openWork(item.work_id)}>{item.title}</button>
        <small>{queued ? t("flow.line.position", { n: item.position }) : t(item.state === "stopping" ? "run.stopping" : "flow.line.now")}{t("list.dot")}{stepsText(item.from, item.to)}</small>
        {!queued && <Progress value={progress} />}
      </span>
      <span className="tf-lineup-side">
        {queued && !firstWaiting && <Button size="sm" data-tf-line-first onClick={() => void moveFirst(item.work_id)}>{t("flow.line.first")}</Button>}
        <Button size="sm" icon={queued ? undefined : "stop"} disabled={item.state === "stopping"} data-tf-line-leave onClick={() => void leaveLine(item.work_id)}>{t(queued ? "flow.line.leave" : "run.stop")}</Button>
      </span>
    </li>
  );
}

/** 状況。上に制作の列（動いている本と順番待ち）、下にそのほかの作業（読み取り・声づくり・止まっている本）。 */
export function ActivityView() {
  useLocale();
  const activity = app.use((state) => state.activity);
  const line = flow.use((state) => state.line) ?? [];
  const works = app.use((state) => state.works);
  const lined = new Set(line.map((item) => item.work_id));
  // 列に出ている本の作業は、列の 1 行にまとめる（同じ本を 2 回出さない）。
  const items = (activity?.items ?? []).filter((item) => !(item.work_id && lined.has(item.work_id) && item.kind !== "import" && item.kind !== "voice"));
  const firstWaiting = line.find((item) => item.state === "queued")?.work_id;
  const progressOf = (id: string) => works.find((work) => work.id === id)?.flow?.run?.progress ?? (activity?.items ?? []).find((item) => item.work_id === id && item.state === "running")?.progress ?? null;
  return (
    <div className="tf-page tf-narrow" data-tf-view="activity">
      {line.length > 0 && (
        <Section title={t("flow.line.title")} hint={t("flow.line.about")}>
          <ol className="tf-lineup" data-tf-lineup>
            {line.map((item) => <LineRow key={item.work_id} item={item} firstWaiting={item.work_id === firstWaiting} progress={progressOf(item.work_id)} />)}
          </ol>
        </Section>
      )}
      <Section title={line.length ? t("activity.others") : t("fk.activity")} hint={t("activity.about")}>
        {!activity ? <p className="fk-hint">{t("fk.loading")}</p>
          : items.length === 0 ? <EmptyState>{t(line.length ? "activity.emptyOthers" : "activity.empty")}</EmptyState>
          : <List>{items.map((item) => <ActivityRow key={`${item.kind}-${item.id}`} item={item} />)}</List>}
      </Section>
    </div>
  );
}

const contextText = (tokens: number | null): string => (tokens ? t("llm.context", { k: Math.round(tokens / 1000) }) : "");

/** 話者の判定に使う LLM。ControlDeck に登録された手元の LLM から選ぶ（止まっていれば ControlDeck が起こす）。 */
function LlmField() {
  const llm = app.use((state) => state.llm);
  if (!llm) return null;
  const picked = llm.models.find((model) => model.alias === llm.selected);
  const best = llm.models.find((model) => model.alias === llm.recommended);
  const label = (model: (typeof llm.models)[number]) =>
    [model.display_name, model.accuracy ? t("llm.accuracy", { n: Math.round(model.accuracy * 1000) / 10 }) : "", t(model.loaded ? "llm.loaded" : "llm.stopped"), contextText(model.context_tokens)].filter(Boolean).join(t("list.dot"));
  return (
    <Field label={t("llm.title")} hint={t("llm.hint")}>
      <Stack gap={2}>
        {llm.removed && <Notice tone="warn"><span data-tf-llm-removed>{t("llm.removed", { name: llm.removed })}</span></Notice>}
        {llm.models.length > 0 ? (
          <Select aria-label={t("llm.title")} data-tf-llm value={llm.selected} onChange={(alias) => void chooseLlm(alias)}
            options={[{ value: "", label: best ? t("llm.auto", { name: best.display_name }) : t("llm.default") }, ...llm.models.map((model) => ({ value: model.alias, label: label(model) }))]} />
        ) : (
          <Notice tone="info" actions={<Button size="sm" onClick={() => void reloadLlm()}>{t("fk.refresh")}</Button>}>
            {t(llm.reason === "not_configured" ? "llm.unavailable.outside" : "llm.unavailable")}{llm.selected ? t("llm.unavailable.kept", { name: llm.selected }) : ""}
          </Notice>
        )}
        {picked && best && picked !== best && (best.accuracy ?? 0) > (picked.accuracy ?? 0) && (
          <Notice tone="info" actions={<Button size="sm" data-tf-llm-best onClick={() => void chooseLlm("")}>{t("llm.useBest")}</Button>}>{t("llm.better", { name: best.display_name })}</Notice>
        )}
        {picked && !picked.loaded && <p className="fk-hint">{t("llm.wakeHint")}</p>}
        {picked && !picked.thinking && <p className="fk-hint">{t("llm.noThinking")}</p>}
        {llm.source === "demo" && <p className="fk-hint">{t("llm.demo")}</p>}
        {picked && <ExpertHint items={[t("llm.details")]} />}
        {picked && (
          <ExpertOnly>
            <Facts items={[["alias", picked.alias], [t("llm.runtime"), picked.runtime || "-"], [t("llm.thinking"), t(picked.thinking ? "llm.yes" : "llm.no")],
              [t("llm.contextLabel"), picked.context_tokens ? picked.context_tokens.toLocaleString() : "-"]]} />
          </ExpertOnly>
        )}
      </Stack>
    </Field>
  );
}

export function SettingsView() {
  useLocale();
  const api = backend();
  const prefs = api.prefs.use((state) => state);
  const voices = app.use((state) => state.voices);
  const expert = useExpert();
  return (
    <div className="tf-page tf-narrow" data-tf-view="settings">
      <Section title={t("fk.settings")}>
        <Card>
          <Stack>
            <Field label={t("settings.language")}>
              <Chips label={t("settings.language")} value={prefs.locale || "auto"}
                choices={[{ value: "auto", label: t("fk.auto") }, { value: "ja", label: "日本語" }, { value: "en", label: "English" }]}
                onChange={(value) => { api.prefs.set({ locale: value === "auto" ? "" : value }); if (value !== "auto") setLocale(value); }} />
            </Field>
            {!api.demo && <Narrator settings value={prefs.narrator_voice_id || voices?.default || ""}
              onChange={id => api.prefs.set({ narrator_voice_id: id })} />}
            <LlmField />
            {!api.prefs.persistent() && !api.demo && <Notice tone="info">{t("fk.prefsNotSaved")}</Notice>}
          </Stack>
        </Card>
      </Section>
      <Section title={t("settings.privacy")}>
        <Card><p className="tf-text">{t(api.demo ? "settings.privacyDemo" : "settings.privacyBody")}</p></Card>
      </Section>
      {expert && !api.demo && <Section title={t("settings.connection")}><Card><p className="tf-text">{t("settings.connectionBody")}</p></Card></Section>}
    </div>
  );
}

export function PageError() {
  const error = app.use((state) => state.actionError);
  const work = app.use((state) => state.work);
  // 本を開いているときは、その本の操作の所に出す。
  if (!error || work) return null;
  return <div className="tf-page tf-narrow"><ErrorNotice error={error} actions={<Button size="sm" onClick={() => app.set({ actionError: null })}>{t("fk.close")}</Button>} /></div>;
}
