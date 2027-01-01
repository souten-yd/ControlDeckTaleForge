import { useEffect, useRef, useState } from "react";
import { cv, loadCastVoices, loadShelves, openPicker, openStudio } from "../cv/state";
import { backend } from "../api";
import { Checkbox, LazyAudio, Badge, Button, Chips, EmptyState, ErrorNotice, ExpertOnly, Field, Progress, Row, Select, Sheet, Stack, TextInput, t, useLocale } from "@forge/kit";
import { app, generate, isRunning } from "../state";
import type { WorkDetail } from "../api";
import type { Character, ContextPiece, Ref } from "./api";
import {
  addPerson, cast, closeFix, fixLine, isSpecial, loadLines, moveFix, nameOf, openFix, openQueue, revertLine, setFilter,
  type Line, type LineFilter,
} from "./state";
import { count, formatRest } from "../format";

const percent = (value: number): string => `${Math.round(value * 100)}%`;
/** 話者の見せ方。変装の台詞は「見かけ（正体: 本人）」。 */
export function speakerLabel(line: Pick<Line, "speaker" | "persona">): string {
  if (line.persona && line.speaker && !isSpecial(line.speaker.id)) return t("cast.line.disguised", { persona: line.persona.name, who: line.speaker.name });
  return nameOf(line.speaker);
}

function LineBadges({ line }: { line: Line }) {
  return (
    <>
      {line.human && <Badge tone="ok">{t("cast.badge.human")}</Badge>}
      {line.attention && <Badge tone="warn">{t(`cast.kind.${line.attention}`)}</Badge>}
    </>
  );
}

/** 台詞は「」で包む。心の声は丸括弧ごと本文なので、そのまま。 */
const spoken = (text: string): string => /^[（(].*[）)]$/s.test(text) ? text : `「${text}」`;

/* ── 台詞の一覧（要対応・すべて・直した） ───────────────────────────────── */
export function LinesTab({ work }: { work: WorkDetail }) {
  const lines = cast.use((state) => state.lines);
  const total = cast.use((state) => state.linesTotal);
  const loaded = cast.use((state) => state.linesLoaded);
  const busy = cast.use((state) => state.linesBusy);
  const filter = cast.use((state) => state.filter);
  const speaker = cast.use((state) => state.filterSpeaker);
  const chapter = cast.use((state) => state.filterChapter);
  const people = cast.use((state) => state.characters);
  const attention = cast.use((state) => state.attention);
  const chapters = work.chapters.filter((item) => item.utterances > 0);
  const title = (index: number) => work.chapters[index]?.title ?? "";
  return (
    <Stack data-tf-lines>
      <Chips<LineFilter> label={t("cast.lines.filter")} value={filter} onChange={(value) => setFilter({ filter: value })}
        choices={[{ value: "attention", label: t("cast.lines.attention", { n: count(attention) }) }, { value: "all", label: t("cast.lines.all") }, { value: "human", label: t("cast.lines.human") }]} />
      <div className="fk-cols">
        <Select aria-label={t("cast.lines.person")} data-tf-lines-person value={speaker} onChange={(value) => setFilter({ filterSpeaker: value })}
          options={[{ value: "", label: t("cast.lines.anyPerson") }, ...people.filter((person) => person.lines > 0).map((person) => ({ value: person.id, label: person.name })),
            ...(["_unknown", "_multi", "_none"] as const).map((id) => ({ value: id, label: t(`cast.who.${id}`) }))]} />
        <Select aria-label={t("cast.lines.chapter")} value={String(chapter)} onChange={(value) => setFilter({ filterChapter: Number(value) })}
          options={[{ value: "-1", label: t("cast.lines.anyChapter") }, ...chapters.map((item) => ({ value: String(item.index), label: item.title }))]} />
      </div>
      {filter === "attention" && !speaker && chapter < 0 && lines.length > 0 && (
        <Button variant="primary" block icon="edit" data-tf-cast-fix onClick={openQueue}>{t("cast.attention.open")}</Button>
      )}
      {lines.length === 0 && !busy && <EmptyState>{t(filter === "attention" ? "cast.lines.emptyAttention" : filter === "human" ? "cast.lines.emptyHuman" : "cast.lines.empty")}</EmptyState>}
      {lines.length === 0 && busy && <Progress value={null} />}
      <div className="tf-rows" role="list">
        {lines.map((line, index) => (
          <button key={line.qid} type="button" className="tf-rowbtn tf-linebtn" data-tf-line={line.qid} onClick={() => openFix(lines, index, false)}>
            <span className="tf-rowbtn-main">
              <small>{speakerLabel(line)}{t("list.dot")}{title(line.chapter)}</small>
              <span className="tf-clamp">{spoken(line.text)}</span>
            </span>
            <span className="tf-rowbtn-side"><LineBadges line={line} /></span>
          </button>
        ))}
      </div>
      {loaded < total && <Button variant="ghost" size="sm" disabled={busy} onClick={() => void loadLines(false)}>{t("fk.loadMore")}</Button>}
    </Stack>
  );
}

/* ── 台詞を 1 件ずつ直す（M0 の「要対応を 1 件ずつ直す」と同じ形） ───────── */
interface Candidate { speaker: Ref; persona?: Ref; why: "guess" | "near" | "many" }

/** 先に出す候補: AI の案 → 前後で話している人 → 台詞の多い人。6 人まで。 */
function candidates(line: Line, people: Character[], context: ContextPiece[]): Candidate[] {
  const out: Candidate[] = [];
  const add = (person: Character | undefined, why: Candidate["why"], persona?: Ref) => {
    if (!person || out.length >= 6 || out.some((item) => item.speaker.id === person.id && item.persona?.id === persona?.id)) return;
    out.push({ speaker: { id: person.id, name: person.name }, persona, why });
  };
  const byId = (id: string | undefined) => people.find((person) => person.id === id);
  const ownerOf = (id: string) => people.find((person) => person.id !== id && person.personas.some((ref) => ref?.id === id));
  if (line.speaker && !isSpecial(line.speaker.id)) add(byId(line.speaker.id), line.human ? "near" : "guess", line.persona ?? undefined);
  const at = context.findIndex((piece) => piece.target);
  const near = context.map((piece, index) => ({ piece, far: Math.abs(index - at) })).filter(({ piece }) => piece.kind === "line" && !piece.target && piece.speaker).sort((a, b) => a.far - b.far);
  for (const { piece } of near) {
    const person = people.find((candidate) => candidate.name === piece.speaker);
    const owner = person ? ownerOf(person.id) : undefined;
    // 見かけの名前（変装）で話している人は、正体の人物として出す。
    if (person && owner) add(owner, "near", { id: person.id, name: person.name }); else add(person, "near");
  }
  for (const person of people) if (person.lines > 0) add(person, "many");
  return out;
}

function Context({ pieces }: { pieces: ContextPiece[] | undefined }) {
  const box = useRef<HTMLDivElement>(null);
  // 前後が長くても、直す台詞が最初から見えるようにする（候補のボタンを画面の外へ押し出さない）。
  useEffect(() => {
    const target = box.current?.querySelector<HTMLElement>('[data-target="true"]');
    if (box.current && target) box.current.scrollTop = target.offsetTop + target.offsetHeight - box.current.clientHeight + 40;
  }, [pieces]);
  if (!pieces) return <div className="tf-quote"><Progress value={null} /></div>;
  if (!pieces.length) return null;
  return (
    <div className="tf-quote tf-context" data-tf-context ref={box}>
      {pieces.map((piece, index) => piece.kind === "narration"
        ? <p key={index}>{piece.text}</p>
        : <p key={index} data-target={piece.target ? "true" : undefined}>{!piece.target && piece.speaker && <small>{piece.speaker}</small>}{piece.target ? <mark>{spoken(piece.text)}</mark> : <>{spoken(piece.text)}</>}</p>)}
    </div>
  );
}

function Ensemble({ line, work, busy, target, save }: {
  line: Line; work: WorkDetail; busy: boolean; target?: ContextPiece; save: (ids: string[]) => void;
}) {
  const draft = cast.use(s => s.fix?.ensemble);
  const open = draft?.open ?? (line.speaker?.id === "_multi");
  const ids = draft?.ids ?? line.cvIds ?? [];
  const update = (open: boolean, ids: string[]) => {
    const fix = cast.get().fix;
    if (fix?.items[fix.at]?.qid === line.qid) cast.set({ fix: { ...fix, ensemble: { open, ids } } });
  };
  const shelf = cv.use(s => s.list);
  const error = cv.use(s => s.loadError);
  const sheet = cv.use(s => s.castWorkId === work.id ? s.castVoices : null);
  const roles = sheet?.characters;
  const near = target?.nearby ?? [];
  const uncast = (target?.nearby_uncast ?? []).flatMap(id => {
    const role = roles?.find(r => r.id === id);
    return role && !role.cv ? [role] : [];
  });
  useEffect(() => { if (open) { void loadShelves(); void loadCastVoices(work.id); } }, [open, work.id]);
  const rank = (id: string) => near.includes(id) ? near.indexOf(id) : near.length;
  const voices = [...(shelf?.voices ?? [])].sort((a, b) => rank(a.id) - rank(b.id));
  const selected = voices.filter(v => ids.includes(v.id));
  const needsVoices = new Set(voices.map(v => v.voice_id)).size < 2;
  const voiceRow = (v: typeof voices[number]) => {
    const checked = ids.includes(v.id);
    const names = roles?.filter(r => r.cv?.id === v.id).map(r => r.name).join("・");
    return <Stack key={v.id} gap={1}>
      <Checkbox checked={checked} disabled={busy || (!checked && (ids.length >= 8 || selected.some(x => x.voice_id === v.voice_id)))}
        onChange={yes => update(open, yes ? [...ids, v.id] : ids.filter(id => id !== v.id))}>
        {v.name}{names && " (" + names + ")"} {near.includes(v.id) && <Badge>{t("cast.groupNear")}</Badge>}
      </Checkbox>
      {v.has_sample && <LazyAudio src={backend().cv.sampleUrl(v)} label={t("voice.preview")} />}
    </Stack>;
  };
  return <Stack gap={2}>
    <Button data-tf-ensemble aria-expanded={open} disabled={busy} onClick={() => update(!open, ids)}>{t("cast.group")}</Button>
    {open && <>
      <p className="fk-hint">{t("cast.groupHint")}</p>
      {work.use_cast === false && <p className="fk-hint">{t("cast.groupSolo")}</p>}
      {error ? <ErrorNotice error={error} /> : !shelf ? <Progress value={null} /> : !needsVoices &&
        <Button variant="primary" data-tf-ensemble-save disabled={busy || selected.length < 2 || ids.length !== selected.length}
          onClick={() => save(ids)}>{ids.length < 2 ? t("cast.groupChoose") : t("cast.groupSave", { n: ids.length })}</Button>}
      {voices.filter(v => near.includes(v.id)).map(voiceRow)}
      {shelf && uncast.length > 0 && <Stack gap={1}>
        <p className="fk-hint">{t("cast.groupUncast")}</p>
        <Row wrap>{uncast.map(role => {
          const forPerson = { workId: work.id, id: role.id, name: role.name, seriesId: sheet?.scope.series_id ?? null };
          return <Button key={role.id} size="sm" disabled={busy} data-tf-nearby-person={role.name}
            onClick={() => voices.length ? openPicker(role, forPerson) : void openStudio({ forPerson, description: role.direction?.caption })}>
            {t("cast.groupAssign", { name: role.name })}
          </Button>;
        })}</Row>
      </Stack>}
      {shelf && needsVoices && <>
        <p>{t("cast.groupEmpty")}</p>
        <Button icon="plus" disabled={busy} data-tf-group-create onClick={() => void openStudio()}>{t("voice.design")}</Button>
      </>}
      {voices.filter(v => !near.includes(v.id)).map(voiceRow)}
    </>}
  </Stack>;
}

function FixBody({ line, work, busy, choose }: { line: Line; work: WorkDetail; busy: boolean; choose: (speaker: string, persona?: string, ids?: string[]) => void }) {
  const people = cast.use((state) => state.characters);
  const pieces = cast.use((state) => state.context[line.qid]);
  const [more, setMore] = useState(false);
  const [fresh, setFresh] = useState("");
  const [persona, setPersona] = useState("");
  useEffect(() => { setMore(false); setFresh(""); setPersona(""); }, [line.qid]);
  const list = candidates(line, people, pieces ?? []);
  const known = line.speaker && !isSpecial(line.speaker.id);
  const create = async () => { const id = await addPerson(fresh); if (id) choose(id, persona || undefined); };
  return (
    <Stack data-tf-fix={line.qid}>
      <Row wrap>
        {line.human ? <Badge tone="ok">{t("cast.badge.human")}</Badge> : line.attention ? <Badge tone="warn">{t(`cast.kind.${line.attention}`)}</Badge> : <Badge>{t("cast.kind.sure")}</Badge>}
        <span className="fk-hint">{work.chapters[line.chapter]?.title}</span>
      </Row>
      <Context pieces={pieces} />
      <p className="tf-ask">{t("cast.fix.ask")}</p>
      <p className="fk-hint" data-tf-fix-now>
        {line.human ? t("cast.fix.nowHuman", { who: speakerLabel(line) })
          : known ? t("cast.fix.guess", { who: speakerLabel(line), conf: percent(line.confidence) })
          : t("cast.fix.noGuess", { who: nameOf(line.speaker) })}
        {line.suspect && ` ${t("cast.fix.suspect")}`}
      </p>
      {!backend().demo && <Ensemble key={line.qid + ":" + line.cvIds?.join()} line={line} work={work} busy={busy}
        target={pieces?.find(p => p.target)} save={ids => choose("_multi", undefined, ids)} />}
      <div className="tf-choices" data-tf-choices>
        {list.map((item, index) => {
          const current = line.human && line.speaker?.id === item.speaker.id && line.persona?.id === item.persona?.id;
          return (
            <button key={`${item.speaker.id}-${item.persona?.id ?? ""}`} type="button" className="tf-choice" disabled={busy} aria-pressed={current}
              data-guess={item.why === "guess" ? "true" : undefined} data-tf-pick={item.speaker.name} onClick={() => choose(item.speaker.id, item.persona?.id)}>
              <b>{item.persona ? item.persona.name : item.speaker.name}</b>
              <small>{item.persona ? t("cast.fix.really", { who: item.speaker.name }) : t(`cast.fix.why.${item.why}`)}</small>
              <kbd aria-hidden="true">{index + 1}</kbd>
            </button>
          );
        })}
      </div>
      <Row wrap>
        <Button size="sm" aria-expanded={more} data-tf-fix-more onClick={() => setMore(!more)}>{t("cast.fix.others")}</Button>
        <Button size="sm" variant="ghost" disabled={busy} data-tf-pick="_multi" onClick={() => choose("_multi")}>{t("cast.groupPlain")}</Button>
        <Button size="sm" variant="ghost" disabled={busy} data-tf-pick="_none" onClick={() => choose("_none")}>{t("cast.who._none")}</Button>
      </Row>
      {more && (
        <div className="tf-more">
          <div className="fk-chips">
            {people.filter((person) => !list.some((item) => item.speaker.id === person.id && !item.persona)).map((person) => (
              <button key={person.id} type="button" className="fk-chip" disabled={busy} data-tf-pick={person.name} onClick={() => choose(person.id, persona || undefined)}>{person.name}</button>
            ))}
          </div>
          <Field label={t("cast.fix.new")}>
            <Row>
              <TextInput value={fresh} maxLength={100} placeholder={t("cast.person.name")} data-tf-fix-new onChange={(event) => setFresh(event.target.value)}
                onKeyDown={(event) => { if (event.key === "Enter" && !event.nativeEvent.isComposing && fresh.trim()) void create(); }} />
              <Button disabled={busy || !fresh.trim()} onClick={() => void create()}>{t("cast.fix.newDo")}</Button>
            </Row>
          </Field>
          <Field label={t("cast.fix.persona")} hint={t("cast.fix.personaHint")}>
            <Select aria-label={t("cast.fix.persona")} value={persona} onChange={setPersona}
              options={[{ value: "", label: t("cast.fix.personaNone") }, ...people.map((person) => ({ value: person.id, label: person.name }))]} />
          </Field>
        </div>
      )}
      {line.human && <Button variant="ghost" size="sm" disabled={busy} data-tf-revert onClick={() => void revertLine(line)}>{t("cast.fix.revert")}</Button>}
      <ExpertOnly>
        {line.evidence.length > 0
          ? <p className="fk-hint">{t("cast.fix.evidence", { quote: line.evidence.map((item) => item.quote).join(" / ") })}</p>
          : <p className="fk-hint">{t("cast.fix.evidenceNone")}</p>}
      </ExpertOnly>
    </Stack>
  );
}

export function FixSheet({ work }: { work: WorkDetail | null }) {
  useLocale();
  const fix = cast.use((state) => state.fix);
  const error = cast.use((state) => state.error);
  const people = cast.use((state) => state.characters);
  const context = cast.use((state) => state.context);
  const [busy, setBusy] = useState(false);
  const line = fix ? fix.items[fix.at] : null;
  const choose = (speaker: string, persona?: string, ids?: string[]) => {
    if (!line || busy) return;
    setBusy(true);
    // 見かけを指定しないときは「変装ではない」と明示する（前の見かけを残さない）。
    void fixLine(line, persona && persona !== speaker ? { speaker, persona } : { speaker, clear_persona: true, cv_ids: ids }).finally(() => setBusy(false));
  };
  // PC では数字キーで候補を選び、← → で前後へ。
  useEffect(() => {
    if (!fix || !line) return;
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (event.metaKey || event.ctrlKey || event.altKey || (target && /^(INPUT|SELECT|TEXTAREA)$/.test(target.tagName))) return;
      if (event.key === "ArrowRight") moveFix(fix.at + 1);
      else if (event.key === "ArrowLeft") moveFix(fix.at - 1);
      else if (/^[1-6]$/.test(event.key)) {
        const item = candidates(line, people, context[line.qid] ?? [])[Number(event.key) - 1];
        if (item) choose(item.speaker.id, item.persona?.id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  if (!fix || !line || !work) return null;
  const left = fix.items.filter((item) => item.attention && !item.human).length;
  const note = fix.note;
  const origin = fix.fromScript;
  const ready = work.chapters[line.chapter]?.state === "done";
  const listen = async () => {
    if (!origin || busy) return;
    closeFix();
    const ok = ready || await generate("chapter", { rebuild_line: origin.id });
    if (ok && app.get().workId === work.id) app.set({ playing: line.chapter, playerOpen: true, seekLine: origin.id });
  };
  return (
    <Sheet open onClose={closeFix} title={t(fix.fromQueue ? "cast.fix.titleQueue" : "cast.fix.title", { i: fix.at + 1, n: fix.items.length })}
      footer={
        origin ? <Row justify="end" wrap>
          <Button disabled={busy} onClick={closeFix}>{t("fk.close")}</Button>
          {note && <Button variant="primary" data-tf-correct-listen disabled={busy || !!error || isRunning(work) || work.m4b?.state === "building"}
            onClick={() => void listen()}>{t(ready ? "cast.fix.listen" : "cast.fix.rebuild")}</Button>}
        </Row> : <Row justify="between">
          <Button icon="back" disabled={fix.at === 0} data-tf-fix-prev onClick={() => moveFix(fix.at - 1)}>{t("attention.prev")}</Button>
          <span className="fk-hint" data-tf-fix-left>{t("attention.left", { n: left })}</span>
          {fix.at < fix.items.length - 1
            ? <Button data-tf-fix-next onClick={() => moveFix(fix.at + 1)}>{t(line.attention && !line.human ? "attention.skip" : "attention.next")}</Button>
            : <Button onClick={closeFix}>{t("fk.close")}</Button>}
        </Row>
      }>
      {note && (
        <p className="tf-fixnote" role="status" data-tf-fix-note>
          {t(note.reverted ? "cast.fix.noteReverted" : "cast.fix.note", { who: note.name })}
          {note.rebuild.lines > 0 && ` ${t("cast.fix.noteRebuild", { lines: note.rebuild.lines })}${note.rebuild.seconds !== null ? t("cast.impact.time", { eta: formatRest(note.rebuild.seconds) }) : ""}${t("cast.sentenceEnd")}`}
          {note.suspects > 0 && ` ${t("cast.fix.noteSuspects", { n: note.suspects })}`}
        </p>
      )}
      {origin?.edited && <p className="fk-hint">{t("cast.fix.keepTake")}</p>}
      <FixBody line={line} work={work} busy={busy} choose={choose} />
      {error ? <ErrorNotice error={error} /> : null}
      <p className="fk-hint tf-keys">{t("cast.fix.keys")}</p>
      <p className="fk-hint">{t("cast.fix.onlyThis")}</p>
    </Sheet>
  );
}
