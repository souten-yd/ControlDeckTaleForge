import { Resume } from "./listening";
import { Cover } from "./tale/cover";
import { useRef, useState, useEffect, type DragEvent } from "react";
import {
  Badge, Button, Card, Checkbox, ErrorNotice, Icon, MenuButton, Notice,
  Progress, Row, Section, Stack, t, useLocale, type MenuItem,
} from "@forge/kit";
import { backend, canPlay, type ChapterInfo, type WorkDetail } from "./api";
import { CastAttention } from "./cast/analysis";
import { CastPage } from "./cast/page";
import { cast } from "./cast/state";
import { fullRange, type FlowChapter, type FlowRange } from "./flow/api";
import { FlowCard } from "./flow/card";
import { flow, flowBusy, openSheet } from "./flow/state";
import { count } from "./format";
import { app, deleteWork, importFile, importSample, isRunning, expandPlayer, mergeChapter, navigate, newBook, play, seedShelf } from "./state";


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
        {backend().seedShelf && (
          <Row wrap>
            <Button icon="library" disabled={Boolean(importing)} data-tf-seed onClick={() => void seedShelf()}>{t("demo.seed")}</Button>
            <span className="fk-hint">{t("demo.seedHint")}</span>
          </Row>
        )}
      </Stack>
    </Card>
  );
}

/* ── ② 本の見出し（装丁・題名・聴く）と、要対応の印 ───────────────────── */
function WorkHero({ work }: { work: WorkDetail }) {
  const running = flow.use((state) => flowBusy(state)) || isRunning(work);
  const items: MenuItem[] = [
    { id: "rename", label: t("work.rename"), icon: "edit", onSelect: () => app.set({ rename: { kind: "work", index: 0, value: work.title } }) },
    { id: "new", label: t("work.another"), icon: "plus", onSelect: newBook },
    { id: "delete", label: t("fk.delete"), icon: "trash", tone: "danger", disabled: running, onSelect: () => void deleteWork(work) },
  ];
  return (
    <header className="tf-workhero">
      <Cover title={work.title} />
      <div className="tf-workhero-body">
        <div className="tf-book-head">
          <h2 className="tf-worktitle" data-tf-title>{work.title}</h2>
          <MenuButton label={t("fk.more")} items={items} />
        </div>
        <p className="tf-book-facts" data-tf-facts>
          {t("work.facts", { chapters: count(work.chapters_total), chars: count(work.chars), ruby: count(work.ruby_count) })}
        </p>
        <span className="tf-book-badges">
          {work.fake_audio && <Badge tone="warn">{t("voice.fake")}</Badge>}
        </span>
      </div>
      <Resume work={work} />
    </header>
  );
}

function WorkAttention({ work }: { work: WorkDetail }) {
  const kinds = [...new Set(work.attention_items.filter((item) => !item.resolved).map((item) => t(`attention.short.${item.kind}`)))];
  return (
    <>
      {work.attention > 0 ? (
        <Notice tone="warn" actions={<Button size="sm" data-tf-attention onClick={() => app.set({ attentionOpen: true })}>{t("attention.open")}</Button>}>
          <b>{t("attention.count", { n: count(work.attention) })}</b>{t("attention.kinds", { kinds: kinds.join(t("list.sep")) })} {t("attention.notGate")}
        </Notice>
      ) : work.attention_items.length > 0 ? (
        <Row wrap>
          <Badge tone="ok">{t("attention.allDone")}</Badge>
          <Button variant="ghost" size="sm" onClick={() => app.set({ attentionOpen: true })}>{t("attention.review")}</Button>
        </Row>
      ) : null}
      <CastAttention />
    </>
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

function ChapterRow({ work, chapter, made, playing }: { work: WorkDetail; chapter: ChapterInfo; made?: FlowChapter; playing: boolean }) {
  const running = flow.use((state) => flowBusy(state)) || isRunning(work);
  const waiting = flow.use((state) => state.flow?.run?.state === "queued");
  const api = backend();
  const canSpeak = Boolean(api.speaker?.supported());
  const changed = made?.narration === "changed";
  const has = chapter.state === "done" || changed;
  // 章から入る: その章だけを範囲にして、押す前の見込みを見せる（頼むのは 1 回）。
  const ask = (range: Partial<FlowRange>) => openSheet({ kind: "work", workId: work.id, title: work.title }, { ...fullRange(), ...range, chapters: [chapter.index] }, { chapter: chapter.index });
  const busy = running || waiting;
  const items: MenuItem[] = chapter.state === "empty" ? [] : [
    ...(has ? [{ id: "reread", label: t("flow.preset.reread"), icon: "refresh", disabled: busy, onSelect: () => ask({ from: "narration", to: "narration", mode: "redo" }) }]
      : [{ id: "make", label: t("flow.preset.chapter"), icon: "speak", disabled: busy, onSelect: () => ask({ to: "narration" }) }]),
    { id: "respeak", label: t("flow.preset.respeak"), icon: "search", disabled: busy, onSelect: () => ask({ to: has ? "narration" : "speakers", mode: "redo" }) },
  ];
  items.push(
    { id: "rename", label: t("chapter.rename"), icon: "edit", disabled: running, onSelect: () => app.set({ rename: { kind: "chapter", index: chapter.index, value: chapter.title } }) },
    { id: "merge", label: t("chapter.merge"), icon: "back", disabled: running || chapter.index === 0, onSelect: () => void mergeChapter(chapter.index) },
  );
  const badge = chapter.state === "running" ? <Badge tone="accent">{t("chapter.running")}</Badge>
    : chapter.state === "failed" ? <Badge tone="danger">{t("chapter.failed")}</Badge>
    : chapter.outdated ? <Badge tone="warn"><span data-tf-outdated>{t("flow.chapter.outdated")}</span></Badge>
    : changed ? <Badge tone="warn">{t("flow.chapter.changed")}</Badge>
    : chapter.state === "empty" ? <Badge>{t("chapter.empty")}</Badge> : null;
  const listenable = canPlay(chapter) && Boolean(api.audioUrl || canSpeak);
  const marked = work.listening?.position?.chapter === chapter.index && !work.listening.position.book_end;
  const inner = (
    <>
      <span className="tf-chap-no" aria-hidden="true">{String(chapter.index + 1).padStart(2, "0")}</span>
      <span className="tf-chap-text">
        <b data-tf-chapter={chapter.index}>{chapter.title}</b>
        <small>{chapter.part ? `${chapter.part}${t("list.dot")}` : ""}{t("chapter.size", { n: count(chapter.utterances), chars: count(chapter.chars) })}{marked ? `${t("list.dot")}${t("chapter.marked")}` : ""}</small>
      </span>
      {badge}
      {listenable && <span className="tf-chap-play" data-on={playing ? "true" : undefined}>
        <svg viewBox="0 0 32 32" width="14" height="14" fill="currentColor" aria-hidden="true"><path d={playing ? "M9 6h5v20H9zm9 0h5v20h-5z" : "M10 6l16 10-16 10Z"} /></svg>
        <span className="tf-sr">{t("chapter.listen")}</span>
      </span>}
    </>
  );
  return (
    <li className="tf-chap" data-state={chapter.state} data-changed={changed ? "true" : undefined} data-marked={marked ? "true" : undefined}>
      <div className="tf-chap-row">
        {listenable && !playing
          ? <button type="button" className="tf-chap-main" data-tf-play={chapter.index} onClick={() => play(chapter.index)}>{inner}</button>
          : listenable && api.audioUrl
            ? <button type="button" className="tf-chap-main" aria-current="true" onClick={expandPlayer}>{inner}</button>
            : <div className="tf-chap-main">{inner}</div>}
        <MenuButton label={t("chapter.menu", { title: chapter.title })} items={items} />
      </div>
      {playing && !api.audioUrl && <SpeechPlayer work={work} index={chapter.index} />}
    </li>
  );
}

const PAGE = 12;
function ChapterList({ work }: { work: WorkDetail }) {
  const playing = app.use((state) => state.playing);
  const made = flow.use((state) => (state.workId === work.id ? state.flow?.chapters : undefined));
  const [all, setAll] = useState(false);
  const now = work.progress.chapter_now ?? 0;
  // 長い本は、いま作っている章の前後だけを先に見せる。
  const from = all ? 0 : Math.max(0, Math.min(now - 2, work.chapters.length - PAGE));
  const shown = all ? work.chapters : work.chapters.slice(from, from + PAGE);
  return (
    <Section title={t("chapter.title")} hint={t("chapter.summary", { done: work.chapters_done, n: work.chapters_total })}>
      <ul className="tf-chaps">
        {shown.map((chapter) => <ChapterRow key={`${chapter.index}-${chapter.title}`} work={work} chapter={chapter} made={made?.find((one) => one.index === chapter.index)} playing={playing === chapter.index} />)}
      </ul>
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
  if (work && castOpen) return <CastPage work={work} />;
  return (
    <div className="tf-page" data-tf-view="create">
      {demo && <Notice tone="info">{t("demo.banner")}</Notice>}
      {!work ? <div className="tf-narrow"><ImportCard /></div> : (
        <>
          <button type="button" className="tf-backlink" data-tf-to-shelf onClick={() => navigate("library")}>
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m15 6-6 6 6 6" /></svg>{t("shelf.title")}
          </button>
          <div className="tf-split">
            <div className="tf-workcol">
              <WorkHero work={work} />
              <WorkAttention work={work} />
              {/* 道は本のすぐ下（320px でも、主のボタンが最初の画面に入る）。 */}
              <FlowCard work={work} />
            </div>
            <ChapterList work={work} />
          </div>
        </>
      )}
    </div>
  );
}
