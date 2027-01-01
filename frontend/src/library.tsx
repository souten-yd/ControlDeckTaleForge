import { Narrator } from "./narrator";
import { Cover } from "./tale/cover";
import { Badge, Button, Card, Chips, EmptyState, ErrorNotice, ExpertHint, ExpertOnly, Facts, Field, List, ListItem, MenuButton, Notice, Progress, Row, Section, Select, Stack, Tabs, describeError, setLocale, t, useExpert, useLocale } from "@forge/kit";
import { useEffect } from "react";
import { backend, type ActivityItem, type WorkState, type WorkSummary } from "./api";
import { openCast } from "./cast/state";
import { openStudio } from "./cv/state";
import { ShelfView } from "./cv/shelf";
import { cv, loadShelves } from "./cv/state";
import { count, formatRest } from "./format";
import { app, chooseLlm, deleteWork, dismissImport, leaveLine, isRunning, navigate, newBook, openWork, play, reloadLlm } from "./state";

const TONE: Record<WorkState, "ok" | "warn" | "danger" | "accent" | undefined> = {
  imported: undefined, generating: "accent", paused: "warn", partial: "accent", done: "ok", failed: "danger",
};

async function listen(work: WorkSummary): Promise<void> {
  await openWork(work.id);
  const current = app.get().work;
  if (current?.id !== work.id) return;
  const point = current.listening?.position;
  if (point && current.chapters[point.chapter]?.state === "done") play(point.chapter, point);
  else if (!point) {
    const first = current.chapters.find(c => c.state !== "empty");
    if (first?.state === "done") play(first.index);
  }
}
const listenLabel = (work: WorkSummary): string => t(work.finished ? "read.again" : work.has_position ? "read.resume" : "read.play");
const canListen = (work: WorkSummary): boolean => Boolean(backend().script && work.playable);

/** 要対応・話者・状態の印。どの大きさの棚でも必ず出す。 */
function BookBadges({ work }: { work: WorkSummary }) {
  return (
    <span className="tf-book-badges">
      {work.attention > 0 && <Badge tone="warn">{t("attention.count", { n: count(work.attention) })}</Badge>}
      {work.speakers?.state === "succeeded" && work.speakers.attention > 0 && <Badge tone="warn">{t("cast.attention.count", { n: count(work.speakers.attention) })}</Badge>}
      {work.speakers?.state === "running" && <Badge tone="accent">{t("line.badge.running")}</Badge>}
      {work.speakers?.state === "queued" && <Badge>{t("line.badge.queued")}</Badge>}
      <Badge tone={TONE[work.state]}>{t(`library.state.${work.state}`)}</Badge>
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

function BookCard({ work }: { work: WorkSummary }) {
  const p = work.progress;
  const running = isRunning(work);
  return (
    <li className="tf-book" data-tf-book data-state={work.state}>
      <button type="button" className="tf-book-cover" tabIndex={-1} aria-hidden="true" onClick={() => void openWork(work.id)}>
        <Cover title={work.title} />
        {running && <span className="tf-book-making" />}
      </button>
      <div className="tf-book-body">
        <div className="tf-book-head">
          <button type="button" className="tf-link tf-book-title" data-tf-work={work.id} onClick={() => void openWork(work.id)}>{work.title}</button>
          <MenuButton label={t("fk.more")} items={[
            { id: "open", label: t("library.open"), icon: "play", onSelect: () => void openWork(work.id) },
            { id: "delete", label: t("fk.delete"), icon: "trash", tone: "danger", disabled: running, onSelect: () => void deleteWork(work) },
          ]} />
        </div>
        <span className="tf-book-facts" data-tf-book-facts>
          {t("library.facts", { done: count(work.chapters_done), n: count(work.chapters_total), chars: count(work.chars) })}
          {running && p.eta_sec !== null ? `${t("list.dot")}${t("run.eta", { eta: formatRest(p.eta_sec) })}` : ""}
        </span>
        <BookBadges work={work} />
        {running && <Progress value={p.utterances_target ? p.utterances_done / p.utterances_target : null} />}
        {canListen(work) && <button type="button" className="tf-listen" data-tf-library-play onClick={() => void listen(work)}>
          <svg viewBox="0 0 32 32" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M9 5l18 11-18 11Z" /></svg>{listenLabel(work)}
        </button>}
      </div>
    </li>
  );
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
          <Section title={t("shelf.title")} hint={works.length ? t("library.count", { n: works.length }) : undefined}
            action={<Row>
              {works.length > 1 && <Button size="sm" icon="search" data-tf-line-open onClick={() => app.set({ lineOpen: true })}>{t("line.open")}</Button>}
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

const ACTIVITY_TONE: Record<ActivityItem["state"], "ok" | "warn" | "danger" | "accent"> = { running: "accent", queued: "accent", paused: "warn", failed: "danger", waiting_choice: "warn" };
const PHASES = new Set(["narrator", "voicing", "waking", "waiting_node", "saving", "profiling", "designing", "receiving", "cloning", "previewing"]);

function ActivityRow({ item }: { item: ActivityItem }) {
  const open = () => {
    if (item.kind === "voice") void openStudio({ resume: item.draft_id });
    else if (item.work_id) void openWork(item.work_id).then(() => { if (item.kind === "analysis" || item.kind === "autocast") openCast(); });
    else navigate("create");
  };
  const title = item.title || (item.kind === "voice" ? t("activity.untitledVoice") : "");
  return (
    <ListItem
      title={<button type="button" className="tf-link" data-tf-activity={item.kind} data-state={item.state} onClick={open}>{t(`activity.kind.${item.kind}`)}{title ? `: ${title}` : ""}</button>}
      sub={item.state === "queued" ? t("cast.line.waiting", { n: count(item.ahead ?? 0) }) : item.state === "failed" && item.error ? describeError(item.error) : item.phase && PHASES.has(item.phase) ? t(`activity.phase.${item.phase}`) : undefined}
      side={<Row>
        <Badge tone={ACTIVITY_TONE[item.state]}>{t(`activity.state.${item.state}`)}</Badge>
        {item.kind === "import" && item.state === "failed"
          ? <Button size="sm" onClick={() => void dismissImport(item.id)}>{t("activity.dismiss")}</Button>
          : item.state === "queued" && item.work_id
            ? <Button size="sm" data-tf-line-leave onClick={() => void leaveLine(item.work_id!)}>{t("line.leave")}</Button>
            : <Button size="sm" onClick={open}>{t("activity.open")}</Button>}
      </Row>}>
      {item.state === "running" && <Progress value={item.progress} />}
    </ListItem>
  );
}

/** 状況。サーバーで動いている・止まっている・利用者を待っている作業を、種類を問わず全部出す。 */
export function ActivityView() {
  useLocale();
  const activity = app.use((state) => state.activity);
  const items = activity?.items ?? [];
  return (
    <div className="tf-page tf-narrow" data-tf-view="activity">
      <Section title={t("fk.activity")} hint={t("activity.about")}>
        {!activity ? <p className="fk-hint">{t("fk.loading")}</p>
          : items.length === 0 ? <EmptyState>{t("activity.empty")}</EmptyState>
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
