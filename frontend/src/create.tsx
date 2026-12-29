import { Narrator } from "./narrator";
import { Resume } from "./listening";
import { ScriptPlayer } from "./script";
import { useEffect, useRef, useState, type DragEvent } from "react";
import {
  Badge, Button, Card, Checkbox, ErrorNotice, ExpertHint, ExpertOnly, Field, Icon, List, ListItem, MenuButton, Notice,
  Progress, Row, Section, Stack, TextInput, WaitNotice, t, useExpert, useLocale, type MenuItem,
} from "@forge/kit";
import { backend, type ChapterInfo, type WorkDetail } from "./api";
import { CastAttention, CastEntry } from "./cast/analysis";
import { CastPage } from "./cast/page";
import { cast } from "./cast/state";
import { cv, loadCastVoices, openPicker } from "./cv/state";
import { count, formatRest } from "./format";
import { app, changeNarration, chooseVoice, deleteWork, generate, startM4b, importFile, importSample, isRunning, mergeChapter, navigate, newBook, play, stop } from "./state";


/* ── ① 本を入れる ───────────────────────────────────────────────────────── */
function ImportCard() {
  const importing = app.use((state) => state.importing);
  const error = app.use((state) => state.importError);
  const [rights, setRights] = useState(false);
  const [held, setHeld] = useState<File | null>(null);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const demo = backend().demo;

  const take = (file: File | null | undefined) => {
    if (!file) return;
    if (rights) { setHeld(null); void importFile(file); } else setHeld(file);
  };
  const confirm = (value: boolean) => {
    setRights(value);
    if (value && held) { const file = held; setHeld(null); void importFile(file); }
  };
  const drop = (event: DragEvent) => { event.preventDefault(); setOver(false); take(event.dataTransfer.files[0]); };

  return (
    <Card>
      <Stack>
        <div>
          <h2 className="fk-h2">{t("import.title")}</h2>
          <p className="fk-hint">{t(demo ? "import.hintDemo" : "import.hint")}</p>
        </div>
        <div className="tf-drop" data-over={over ? "true" : undefined} data-tf-drop
          onDragOver={(event) => { event.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}>
          <Icon name="file" />
          <p className="tf-drop-text">{importing ? t("import.reading", { name: importing }) : t("import.drop")}</p>
          <input ref={input} type="file" hidden accept=".txt,.epub,text/plain,application/epub+zip" data-tf-file
            onChange={(event) => { take(event.target.files?.[0]); event.target.value = ""; }} />
          <Button variant="primary" icon="folder" disabled={Boolean(importing)} data-tf-pick onClick={() => input.current?.click()}>{t("import.pick")}</Button>
          {importing && <Progress value={null} />}
          {importing && <p className="fk-hint">{t("import.continues")}</p>}
        </div>
        <div className="tf-rights" data-wanted={held ? "true" : undefined}>
          <Checkbox checked={rights} onChange={confirm}>{t("import.rights")}</Checkbox>
        </div>
        {held && <Notice tone="warn">{t("import.rightsNeeded", { name: held.name })}</Notice>}
        {error ? <ErrorNotice error={error} /> : null}
        {backend().importSample && (
          <Row wrap>
            <Button icon="sparkle" disabled={Boolean(importing)} data-tf-sample onClick={() => void importSample()}>{t("import.sample")}</Button>
            <span className="fk-hint">{t("import.sampleHint")}</span>
          </Row>
        )}
      </Stack>
    </Card>
  );
}

/* ── ② 読み取りの結果と、要対応の印 ─────────────────────────────────────── */
function BookHead({ work }: { work: WorkDetail }) {
  const running = isRunning(work);
  const items: MenuItem[] = [
    { id: "rename", label: t("work.rename"), icon: "edit", onSelect: () => app.set({ rename: { kind: "work", index: 0, value: work.title } }) },
    { id: "new", label: t("work.another"), icon: "plus", onSelect: newBook },
    { id: "delete", label: t("fk.delete"), icon: "trash", tone: "danger", disabled: running, onSelect: () => void deleteWork(work) },
  ];
  const kinds = [...new Set(work.attention_items.filter((item) => !item.resolved).map((item) => t(`attention.short.${item.kind}`)))];
  return (
    <Card>
      <Stack>
        <Row justify="between">
          <h2 className="fk-h2 tf-title" data-tf-title>{work.title}</h2>
          <MenuButton label={t("fk.more")} items={items} />
        </Row>
        <p className="fk-hint" data-tf-facts>
          {t("work.facts", { chapters: count(work.chapters_total), chars: count(work.chars), ruby: count(work.ruby_count) })}
        </p>
        {work.attention > 0 ? (
          <Notice tone="warn" actions={<Button size="sm" data-tf-attention onClick={() => app.set({ attentionOpen: true })}>{t("attention.open")}</Button>}>
            <b>{t("attention.count", { n: work.attention })}</b>{t("attention.kinds", { kinds: kinds.join(t("list.sep")) })} {t("attention.notGate")}
          </Notice>
        ) : work.attention_items.length > 0 ? (
          <Row wrap>
            <Badge tone="ok">{t("attention.allDone")}</Badge>
            <Button variant="ghost" size="sm" onClick={() => app.set({ attentionOpen: true })}>{t("attention.review")}</Button>
          </Row>
        ) : null}
        <CastAttention />
      </Stack>
    </Card>
  );
}

/* ── ③ 声 ───────────────────────────────────────────────────────────────── */
function VoiceCard({ work }: { work: WorkDetail }) {
  const voices = app.use((state) => state.voices);
  const choice = app.use((state) => state.voiceChoice);
  const busy = app.use(s => s.savingVoice) || isRunning(work) || work.m4b?.state === "building";
  const preferred = backend().prefs.use(s => s.narrator_voice_id);
  const value = choice || (!work.voice_pinned && preferred) || work.voice_id || voices?.default || "";
  const sheet = cv.use(s => s.castWorkId === work.id ? s.castVoices : null);
  const roles = sheet?.characters.filter(r => r.lines > 0) ?? [];
  const castCount = roles.filter(r => r.cv).length;
  const [filter, setFilter] = useState("");
  const matches = roles.filter(r => [r.name, ...(r.shared_names ?? [])].some(n => n.includes(filter.trim())));
  useEffect(() => { void loadCastVoices(work.id); }, [work.id]);
  const multi = work.use_cast ?? (castCount > 0 || !!work.cast_lines);
  return (
    <Section title={t("voice.title")}>
      <Card>
        <Stack>
          <Narrator value={value} onChange={id => void chooseVoice(id)} disabled={busy} />
          {!value && <Notice tone="info">{t(backend().demo ? "voice.noneDemo" : "voice.none")}</Notice>}
          {!backend().demo && <div className="tf-modes" role="group" aria-label={t("voice.mode")}>
            {[false, true].map(mode => (
              <button type="button" key={String(mode)} className="tf-mode" aria-pressed={multi === mode}
                data-tf-mode={mode ? "cast" : "solo"} disabled={busy}
                onClick={() => void changeNarration({ use_cast: mode })}>
                <span className="tf-radio" data-on={multi === mode ? "true" : undefined} />
                <span>{t(mode ? "voice.cast" : "voice.narrator")}
                  {mode && <small data-tf-cast-voices={castCount}>{castCount ? t("voice.castSome", { n: castCount }) : t("voice.castNone")}</small>}
                </span>
              </button>
            ))}
          </div>}
          {!multi && !!work.cast_lines && <Notice tone="info">{t("voice.exceptions", { n: work.cast_lines })}</Notice>}
          {multi && !backend().demo && value && <Notice tone={work.cast_lines ? "info" : "warn"}>
            {t(work.cast_lines ? "voice.coverage" : "voice.noCast", { n: work.cast_lines ?? 0, total: work.utterances_total })}
          </Notice>}
          {multi && roles.length > 0 && <Stack gap={2}>
            {roles.length > 5 && <TextInput value={filter} aria-label={t("voice.search")} placeholder={t("voice.search")} onChange={e => setFilter(e.target.value)} />}
            {matches.slice(0, 5).map(r => <div key={r.id} className="tf-entry" data-tf-role={r.name}>
              <span><b>{r.name}</b><small>{t("cast.person.lines", { n: count(r.lines) })}　CV　{r.cv?.name || t("script.narrator")}</small>
              {r.shared_names?.length ? <small>{t("voice.shared", { names: r.shared_names.join(t("list.sep")) })}</small> : null}</span>
              <Button size="sm" disabled={busy} onClick={() => openPicker(r, { id: r.id, name: r.name, workId: work.id, seriesId: sheet?.scope.series_id ?? null })}>
                {t(r.cv ? "cv.person.change" : "cv.person.choose")}
              </Button>
            </div>)}
            {matches.length > 5 && <span className="fk-hint">{t("voice.more", { n: matches.length - 5 })}</span>}
          </Stack>}
          <CastEntry />
          {work.fake_audio && <Row wrap><Badge tone="warn">{t("voice.fake")}</Badge><span className="fk-hint">{t("voice.fakeHint")}</span></Row>}
        </Stack>
      </Card>
    </Section>
  );
}

/* ── 作る・進み具合・受け取る ───────────────────────────────────────────── */
function download(url: string): void {
  const link = document.createElement("a");
  link.href = url;
  link.download = "";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

function M4bButton({ work, primary, partial }: { work: WorkDetail; primary?: boolean; partial?: boolean }) {
  const url = backend().m4bUrl;
  if (!url) {
    return (
      <div className="tf-soon">
        <Button variant={primary ? "primary" : "default"} icon="download" block={primary} disabled data-tf-m4b>{t("m4b.get")}</Button>
        <span className="fk-hint">{t("m4b.demo")}</span>
      </div>
    );
  }
  // M4B はサーバーのジョブが作る（長い本は数分かかる）。画面は「作る」を頼み、できたら受け取るだけ。
  const state = work.m4b?.state ?? "none";
  const variant = primary ? "primary" : "default";
  if (state === "ready") {
    return <Button variant={variant} icon="download" block={primary} data-tf-m4b="ready" onClick={() => download(url(work.id))}>{t(partial ? "m4b.getPartial" : "m4b.get")}</Button>;
  }
  if (state === "building") {
    return <div className="tf-soon" data-tf-m4b="building"><Progress value={null} /><span className="fk-hint" role="status">{t("m4b.building")}</span></div>;
  }
  return (
    <div className="tf-soon">
      {state === "failed" && <ErrorNotice error={work.m4b?.error ?? { code: "export_failed" }} />}
      {state === "interrupted" && <Notice tone="info">{t("m4b.interrupted")}</Notice>}
      <Button variant={variant} icon="download" block={primary} data-tf-m4b={state} onClick={() => void startM4b()}>
        {t(state === "none" ? (partial ? "m4b.makePartial" : "m4b.make") : "m4b.again")}
      </Button>
    </div>
  );
}

function RunCard({ work }: { work: WorkDetail }) {
  const p = work.progress;
  const chapter = p.chapter_now === null ? null : work.chapters[p.chapter_now];
  const stopping = p.state === "stopping";
  return (
    <div className="fk-job" data-tf-run data-job-state={p.wait ? "waiting" : "running"}>
      <div className="fk-job-head">
        <span className="fk-job-title">
          {chapter ? t("run.chapter", { i: Math.min(p.chapters_done + 1, p.chapters_target), n: p.chapters_target, title: chapter.title }) : t("run.finishing")}
        </span>
        <Button size="sm" icon="stop" disabled={stopping} data-tf-stop onClick={() => void stop()}>{stopping ? t("run.stopping") : t("run.stop")}</Button>
      </div>
      <Progress value={p.utterances_target ? p.utterances_done / p.utterances_target : null} tone={p.wait ? "wait" : undefined} />
      {p.wait && <WaitNotice wait={p.wait} />}
      <p className="fk-hint" role="status" data-tf-progress>
        {t("run.utterances", { done: count(p.utterances_done), total: count(p.utterances_target) })}
        {t("list.dot")}
        {p.eta_sec !== null ? t("run.eta", { eta: formatRest(p.eta_sec) }) : t("run.etaLater")}
      </p>
      <p className="fk-hint">{stopping ? t("run.stoppingHint") : t("run.stopHint")}</p>
    </div>
  );
}

function ActionCard({ work }: { work: WorkDetail }) {
  useLocale();
  const error = app.use((state) => state.actionError);
  const voices = app.use((state) => state.voices);
  const expert = useExpert();
  const [batch, setBatch] = useState(String(work.settings.batch_size));
  const [pause, setPause] = useState(String(work.settings.pause_ms));
  useEffect(() => { setBatch(String(work.settings.batch_size)); setPause(String(work.settings.pause_ms)); }, [work.id, work.settings.batch_size, work.settings.pause_ms]);

  const p = work.progress;
  const demo = backend().demo;
  const extra = () => {
    if (!expert) return {};
    const size = Number(batch), gap = Number(pause);
    return {
      ...(Number.isInteger(size) && size >= 1 && size <= 50 ? { batch_size: size } : {}),
      ...(Number.isInteger(gap) && gap >= 0 && gap <= 3000 ? { pause_ms: gap } : {}),
    };
  };
  const make = (scope: "first" | "all" | "chapter") => void generate(scope, extra());
  const preferred = backend().prefs.use(s => s.narrator_voice_id);
  const noVoice = app.use(s => s.savingVoice) || (!demo && !(work.voice_id || preferred || voices?.default));
  const left = work.chapters_total - work.chapters_done;
  const fresh = work.chapters_done === 0;

  let body;
  if (isRunning(work)) {
    body = <RunCard work={work} />;
  } else if (p.state === "failed") {
    body = (
      <ErrorNotice error={p.error || { code: "chapter_failed" }}
        actions={<><Button variant="primary" size="sm" icon="refresh" disabled={noVoice} data-tf-retry onClick={() => make(p.scope)}>{t("run.retry")}</Button>
          {p.error?.code === "voice_required" && <Button size="sm" onClick={() => navigate("settings")}>{t("fk.openSettings")}</Button>}</>} />
    );
  } else if (p.state === "paused") {
    body = (
      <>
        <Notice tone="info">{t("run.paused", { done: count(p.utterances_done), total: count(p.utterances_target) })}</Notice>
        <Button variant="primary" block icon="play" disabled={noVoice} data-tf-resume onClick={() => make(p.scope)}>{t("run.resume")}</Button>
      </>
    );
  } else if (p.state === "done") {
    body = (
      <>
        <Notice tone="ok">{t("run.allDone", { n: work.chapters_total })}</Notice>
        <M4bButton work={work} primary />
      </>
    );
  } else if (fresh) {
    body = (
      <>
        <Button variant="primary" block icon="speak" disabled={noVoice} data-tf-all onClick={() => make("all")}>{t("run.all")}</Button>
        {(work.preview_chapters ?? 1) < work.chapters_total && <>
          <Button block disabled={noVoice} data-tf-first onClick={() => make("first")}>{t("run.first", { n: work.preview_chapters ?? 1 })}</Button>
          <span className="fk-hint">{t(demo ? "run.firstHintDemo" : "run.firstHint", { n: work.preview_chapters ?? 1 })}</span>
        </>}
      </>
    );
  } else {
    body = (
      <>
        <Notice tone="ok">{t("run.someDone", { n: work.chapters_done })}</Notice>
        <Button variant="primary" block icon="speak" disabled={noVoice} data-tf-rest onClick={() => make("all")}>
          {p.rest_sec !== null ? t("run.restEta", { n: left, eta: formatRest(p.rest_sec) }) : t("run.rest", { n: left })}
        </Button>
        <M4bButton work={work} partial />
      </>
    );
  }

  return (
    <Card data-tf-action>
      <Stack>
        {body}
        {error && !isRunning(work) ? <ErrorNotice error={error} /> : null}
        {!isRunning(work) && p.state !== "done" && <ExpertHint items={[t("expert.batch"), t("expert.pause")]} />}
        {!isRunning(work) && p.state !== "done" && (
          <ExpertOnly>
            <div className="fk-cols">
              <Field label={t("expert.batch")} hint={t("expert.batchHint")}><TextInput inputMode="numeric" value={batch} onChange={(event) => setBatch(event.target.value)} /></Field>
              <Field label={t("expert.pause")} hint={t("expert.pauseHint")}><TextInput inputMode="numeric" value={pause} onChange={(event) => setPause(event.target.value)} /></Field>
            </div>
          </ExpertOnly>
        )}
      </Stack>
    </Card>
  );
}

/* ── 章の一覧（できた章はその場で聞く・名前とつなぎは 1 行ずつ直す） ───── */
function SpeechPlayer({ work, index }: { work: WorkDetail; index: number }) {
  const voice = app.use((state) => state.voiceChoice) || work.voice_id;
  const [line, setLine] = useState({ text: "", index: 0, total: work.chapters[index]?.utterances ?? 0 });
  useEffect(() => {
    const speaker = backend().speaker;
    if (!speaker) return;
    let alive = true;
    void speaker.play(work.id, index, voice, (text, at, total) => { if (alive) setLine({ text, index: at, total }); })
      .then(() => { if (alive) app.set({ playing: null }); });
    return () => { alive = false; speaker.stop(); };
  }, [work.id, index, voice]);
  return (
    <div className="tf-player" data-tf-speech>
      <Row justify="between">
        <span className="fk-hint">{t("player.line", { i: line.index + 1, n: line.total })}</span>
        <Button size="sm" icon="stop" onClick={() => play(null)}>{t("player.stop")}</Button>
      </Row>
      <p className="tf-line" aria-live="off">{line.text || t("player.starting")}</p>
      <p className="fk-hint">{t(backend().speaker?.silent() ? "player.silent" : "player.trial")}</p>
    </div>
  );
}

function ChapterRow({ work, chapter, playing }: { work: WorkDetail; chapter: ChapterInfo; playing: boolean }) {
  const running = isRunning(work);
  const api = backend();
  const canSpeak = Boolean(api.speaker?.supported());
  const items: MenuItem[] = [
    { id: "rename", label: t("chapter.rename"), icon: "edit", disabled: running, onSelect: () => app.set({ rename: { kind: "chapter", index: chapter.index, value: chapter.title } }) },
    { id: "merge", label: t("chapter.merge"), icon: "back", disabled: running || chapter.index === 0, onSelect: () => void mergeChapter(chapter.index) },
  ];
  const badge = chapter.state === "done" ? <Badge tone="ok">{t("chapter.done")}</Badge>
    : chapter.state === "running" ? <Badge tone="accent">{t("chapter.running")}</Badge>
    : chapter.state === "failed" ? <Badge tone="danger">{t("chapter.failed")}</Badge>
    : chapter.state === "empty" ? <Badge>{t("chapter.empty")}</Badge> : null;
  return (
    <ListItem stack={playing}
      title={<span data-tf-chapter={chapter.index}>{chapter.title}</span>}
      sub={<>{chapter.part ? `${chapter.part}${t("list.dot")}` : ""}{t("chapter.size", { n: count(chapter.utterances), chars: count(chapter.chars) })}</>}
      side={<Row>
        {badge}
        {chapter.state === "done" && !playing && (api.audioUrl || canSpeak) && (
          <Button size="sm" icon="play" data-tf-play={chapter.index} onClick={() => play(chapter.index)}>{t("chapter.listen")}</Button>
        )}
        <MenuButton label={t("fk.more")} items={items} />
      </Row>}>
      {playing && !api.audioUrl && <SpeechPlayer work={work} index={chapter.index} />}
    </ListItem>
  );
}

const PAGE = 12;
function ChapterList({ work }: { work: WorkDetail }) {
  const playing = app.use((state) => state.playing);
  const [all, setAll] = useState(false);
  const now = work.progress.chapter_now ?? 0;
  // 長い本は、いま作っている章の前後だけを先に見せる。
  const from = all ? 0 : Math.max(0, Math.min(now - 2, work.chapters.length - PAGE));
  const shown = all ? work.chapters : work.chapters.slice(from, from + PAGE);
  return (
    <Section title={t("chapter.title")} hint={t("chapter.summary", { done: work.chapters_done, n: work.chapters_total })}>
      <Resume work={work} />
      <List>
        {shown.map((chapter) => <ChapterRow key={`${chapter.index}-${chapter.title}`} work={work} chapter={chapter} playing={playing === chapter.index} />)}
      </List>
      {!all && work.chapters.length > shown.length && (
        <Button variant="ghost" size="sm" onClick={() => setAll(true)}>{t("chapter.showAll", { n: work.chapters.length })}</Button>
      )}
    </Section>
  );
}

export function CreateView() {
  useLocale();
  const work = app.use((state) => state.work);
  const castOpen = cast.use((state) => state.open);
  const demo = backend().demo;
  const playing = app.use(s => s.playing);
  if (work && playing !== null && backend().script && work.chapters[playing]?.state === "done")
    return <ScriptPlayer key={work.id + playing} work={work} index={playing} />;
  if (work && castOpen) return <CastPage work={work} />;
  return (
    <div className="tf-page" data-tf-view="create">
      {demo && <Notice tone="info">{t("demo.banner")}</Notice>}
      {!work ? <div className="tf-narrow"><ImportCard /></div> : (
        <div className="tf-split">
          <Stack>
            <BookHead work={work} />
            {/* 主の操作は本のすぐ下（320px でも最初の画面に入る）。声は既定のままでも作れる。 */}
            <VoiceCard work={work} />
            <ActionCard work={work} />
          </Stack>
          <ChapterList work={work} />
        </div>
      )}
    </div>
  );
}
