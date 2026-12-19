import { Badge, Button, Card, Chips, EmptyState, ErrorNotice, ExpertHint, ExpertOnly, Facts, Field, List, ListItem, MenuButton, Notice, Progress, Row, Section, Select, Stack, Tabs, TextInput, describeError, setLocale, t, useExpert, useLocale } from "@forge/kit";
import { useEffect, useState } from "react";
import { backend, type ActivityItem, type WorkState, type WorkSummary } from "./api";
import { openCast } from "./cast/state";
import { openStudio } from "./cv/state";
import { ShelfView } from "./cv/shelf";
import { cv, loadShelves } from "./cv/state";
import { count, formatRest } from "./format";
import { app, chooseLlm, deleteWork, dismissImport, isRunning, navigate, newBook, openWork, reloadLlm } from "./state";

const TONE: Record<WorkState, "ok" | "warn" | "danger" | "accent" | undefined> = {
  imported: undefined, generating: "accent", paused: "warn", partial: "accent", done: "ok", failed: "danger",
};

function WorkRow({ work }: { work: WorkSummary }) {
  const p = work.progress;
  return (
    <ListItem stack={false}
      title={<button type="button" className="tf-link" data-tf-work={work.id} onClick={() => void openWork(work.id)}>{work.title}</button>}
      sub={<>
        {t("library.facts", { done: work.chapters_done, n: work.chapters_total, chars: count(work.chars) })}
        {isRunning(work) && p.eta_sec !== null ? `${t("list.dot")}${t("run.eta", { eta: formatRest(p.eta_sec) })}` : ""}
      </>}
      side={<Row>
        {work.attention > 0 && <Badge tone="warn">{t("attention.count", { n: work.attention })}</Badge>}
        {work.speakers?.state === "succeeded" && work.speakers.attention > 0 && <Badge tone="warn">{t("cast.attention.count", { n: work.speakers.attention })}</Badge>}
        <Badge tone={TONE[work.state]}>{t(`library.state.${work.state}`)}</Badge>
        <MenuButton label={t("fk.more")} items={[
          { id: "open", label: t("library.open"), icon: "play", onSelect: () => void openWork(work.id) },
          { id: "delete", label: t("fk.delete"), icon: "trash", tone: "danger", disabled: isRunning(work), onSelect: () => void deleteWork(work) },
        ]} />
      </Row>}>
      {isRunning(work) && <Progress value={p.utterances_target ? p.utterances_done / p.utterances_target : null} />}
    </ListItem>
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
  return (
    <div className="tf-page tf-narrow" data-tf-view="library">
      <Tabs label={t("library.tabs")} value={tab} onChange={(next) => cv.set({ libraryTab: next })}
        tabs={[{ value: "books", label: t("library.tab.books", { n: works.length }), icon: "library" },
          { value: "voices", label: voices === undefined ? t("library.tab.voicesPlain") : t("library.tab.voices", { n: voices }), icon: "voice" }]} />
      {tab === "voices" ? <ShelfView /> : (
        <Section title={t("fk.library")} hint={works.length ? t("library.count", { n: works.length }) : undefined}
          action={<Button size="sm" icon="plus" onClick={addBook}>{t("library.add")}</Button>}>
          {!loaded ? <p className="fk-hint">{t("fk.loading")}</p>
            : works.length === 0 ? <EmptyState action={<Button variant="primary" onClick={addBook}>{t("library.add")}</Button>}>{t("library.empty")}</EmptyState>
            : <List>{works.map((work) => <WorkRow key={work.id} work={work} />)}</List>}
        </Section>
      )}
    </div>
  );
}

const ACTIVITY_TONE: Record<ActivityItem["state"], "ok" | "warn" | "danger" | "accent"> = { running: "accent", paused: "warn", failed: "danger", waiting_choice: "warn" };
const PHASES = new Set(["waking", "waiting_node", "saving", "designing", "receiving", "cloning", "previewing"]);

function ActivityRow({ item }: { item: ActivityItem }) {
  const open = () => {
    if (item.kind === "voice") void openStudio({ resume: item.draft_id });
    else if (item.work_id) void openWork(item.work_id).then(() => { if (item.kind === "analysis") openCast(); });
    else navigate("create");
  };
  const title = item.title || (item.kind === "voice" ? t("activity.untitledVoice") : "");
  return (
    <ListItem
      title={<button type="button" className="tf-link" data-tf-activity={item.kind} data-state={item.state} onClick={open}>{t(`activity.kind.${item.kind}`)}{title ? `: ${title}` : ""}</button>}
      sub={item.state === "failed" && item.error ? describeError(item.error) : item.phase && PHASES.has(item.phase) ? t(`activity.phase.${item.phase}`) : undefined}
      side={<Row>
        <Badge tone={ACTIVITY_TONE[item.state]}>{t(`activity.state.${item.state}`)}</Badge>
        {item.kind === "import" && item.state === "failed"
          ? <Button size="sm" onClick={() => void dismissImport(item.id)}>{t("activity.dismiss")}</Button>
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
  const label = (model: (typeof llm.models)[number]) =>
    [model.display_name, t(model.loaded ? "llm.loaded" : "llm.stopped"), contextText(model.context_tokens)].filter(Boolean).join(t("list.dot"));
  return (
    <Field label={t("llm.title")} hint={t("llm.hint")}>
      <Stack gap={2}>
        {llm.removed && <Notice tone="warn"><span data-tf-llm-removed>{t("llm.removed", { name: llm.removed })}</span></Notice>}
        {llm.models.length > 0 ? (
          <Select aria-label={t("llm.title")} data-tf-llm value={llm.selected} onChange={(alias) => void chooseLlm(alias)}
            options={[{ value: "", label: t("llm.default") }, ...llm.models.map((model) => ({ value: model.alias, label: label(model) }))]} />
        ) : (
          <Notice tone="info" actions={<Button size="sm" onClick={() => void reloadLlm()}>{t("fk.refresh")}</Button>}>
            {t(llm.reason === "not_configured" ? "llm.unavailable.outside" : "llm.unavailable")}{llm.selected ? t("llm.unavailable.kept", { name: llm.selected }) : ""}
          </Notice>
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
  const [voice, setVoice] = useState(prefs.narrator_voice_id);
  useEffect(() => setVoice(prefs.narrator_voice_id), [prefs.narrator_voice_id]);
  const needsVoice = !api.demo && voices !== null && voices.source === "default";
  const saveVoice = () => {
    api.prefs.set({ narrator_voice_id: voice.trim() });
    // 保存が届いてから声の一覧を読み直す。
    setTimeout(() => { void api.voices().then((list) => app.set({ voices: list })).catch(() => {}); }, 900);
  };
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
            {needsVoice && (
              <Field label={t("settings.voice")} hint={t("settings.voiceHint")}>
                <Row>
                  <TextInput value={voice} placeholder="voice id" onChange={(event) => setVoice(event.target.value)} />
                  <Button disabled={voice.trim() === prefs.narrator_voice_id} onClick={saveVoice}>{t("fk.save")}</Button>
                </Row>
              </Field>
            )}
            {needsVoice && voices.voices.length === 0 && <Notice tone="warn">{t("voice.none")}</Notice>}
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
