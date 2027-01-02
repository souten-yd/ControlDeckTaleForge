/** 範囲を選ぶシート。どこから・どこまで・どの章・続きかやり直しかを選び、押す前に
 *  「すること・見込み・残る物・変わる物」を見せる。普段はよく使う選び方を 1 回押すだけ、細かく選ぶ人は下を開く。 */
import { useMemo, useState } from "react";
import { Button, Checkbox, Chips, ErrorNotice, ExpertHint, ExpertOnly, Field, hasMessage, Notice, Progress, Row, Sheet, Stack, Switch, TextInput, t, useLocale } from "@forge/kit";
import type { WorkDetail, WorkSummary } from "../api";
import { cast } from "../cast/state";
import { cv } from "../cv/state";
import { count } from "../format";
import { app, llmName, navigate } from "../state";
import { fullRange, PARTS, runActive, sameRange, stepIndex, STEPS, type Flow, type FlowChapter, type FlowOptions, type FlowRange, type Plan, type StepId } from "./api";
import { closeSheet, flow, setRange, setSheet, submitSheet, type SheetState } from "./state";
import { briefLine, planStepText, planTime, planTimeShort, spans, stepLabel, unitText } from "./words";

/* ── よく使う選び方 ─────────────────────────────────────────────────────── */
interface Preset { id: string; label: string; hint: string; range: FlowRange }
function presets(sheet: SheetState, work: WorkDetail | null, now: Flow | null): Preset[] {
  const full = fullRange();
  const out: Preset[] = [];
  if (sheet.chapter !== null && sheet.target.kind === "work") {
    const c = sheet.chapter;
    const state = now?.chapters.find((chapter) => chapter.index === c)?.narration;
    const made = state === "done" || state === "changed";
    out.push({ id: "chapter", label: t("flow.preset.chapter"), hint: t("flow.preset.chapterHint"), range: { ...full, to: "narration", chapters: [c] } });
    out.push({ id: "reread", label: t("flow.preset.reread"), hint: t("flow.preset.rereadHint"), range: { ...full, from: "narration", to: "narration", mode: "redo", chapters: [c] } });
    out.push({ id: "respeak", label: t("flow.preset.respeak"), hint: t(made ? "flow.preset.respeakHintMade" : "flow.preset.respeakHint"), range: { ...full, to: made ? "narration" : "speakers", mode: "redo", chapters: [c] } });
    return out;
  }
  if (sheet.target.kind === "work" && now?.next.reason === "changed" && now.next.range) {
    out.push({ id: "changed", label: t("flow.go.changed"), hint: t("flow.preset.changedHint"), range: now.next.range });
  }
  out.push({ id: "all", label: t("flow.preset.all"), hint: t("flow.preset.allHint"), range: full });
  if (sheet.target.kind === "many" || (work && (work.preview_chapters ?? 1) < work.chapters_total)) {
    out.push({ id: "preview", label: t("flow.preset.preview"), hint: t("flow.preset.previewHint"), range: { ...full, to: "narration", chapters: "preview" } });
  }
  out.push({ id: "speakers", label: t("flow.preset.speakers"), hint: t("flow.preset.speakersHint"), range: { ...full, to: "speakers" } });
  return out;
}

/* ── 工程を 4 つの並びから選ぶ ──────────────────────────────────────────── */
function StepSeg({ label, value, onChange, min = 0, name }: { label: string; value: string; onChange: (id: StepId) => void; min?: number; name: string }) {
  return (
    <div className="tf-seg" role="group" aria-label={label} data-tf-seg={name}>
      {STEPS.map((id, index) => (
        <button key={id} type="button" aria-pressed={value === id} aria-label={stepLabel(id)} title={stepLabel(id)} disabled={index < min} data-step={id} onClick={() => onChange(id)}>
          <i aria-hidden="true">{index + 1}</i><span>{t(`flow.short.${id}`)}</span>
        </button>
      ))}
    </div>
  );
}

/* ── 章を選ぶ（連続した範囲を 2 回押すだけで選べる。100 章を超える本でも使える） ── */
const FILTER_FROM = 30;
function ChapterPicker({ chapters, value, onChange }: { chapters: FlowChapter[]; value: number[]; onChange: (next: number[]) => void }) {
  const real = useMemo(() => chapters.filter((chapter) => chapter.narration !== "empty"), [chapters]);
  const [span, setSpan] = useState(real.length > 8);
  const [anchor, setAnchor] = useState<{ index: number; add: boolean } | null>(null);
  const [filter, setFilter] = useState("");
  const picked = new Set(value);
  const commit = (next: Set<number>) => onChange([...next].sort((a, b) => a - b));
  const press = (index: number, shift: boolean) => {
    const next = new Set(picked);
    if (anchor && (span || shift)) {
      if (anchor.index !== index) {
        const [a, b] = anchor.index < index ? [anchor.index, index] : [index, anchor.index];
        for (const chapter of real) if (chapter.index >= a && chapter.index <= b) { if (anchor.add) next.add(chapter.index); else next.delete(chapter.index); }
        commit(next);
      }
      setAnchor(null);
      return;
    }
    const add = !next.has(index);
    if (add) next.add(index); else next.delete(index);
    commit(next);
    setAnchor({ index, add });
  };
  const groups: [string, number[]][] = [
    ["none", real.filter((chapter) => chapter.narration === "none").map((chapter) => chapter.index)],
    ["changed", real.filter((chapter) => chapter.narration === "changed").map((chapter) => chapter.index)],
    ["failed", real.filter((chapter) => chapter.narration === "failed").map((chapter) => chapter.index)],
  ];
  const quick = (indexes: number[]) => { setAnchor(null); commit(new Set(indexes)); };
  const shown = filter.trim() ? real.filter((chapter) => chapter.title.includes(filter.trim()) || String(chapter.index + 1) === filter.trim()) : real;
  const anchorTitle = anchor && span ? real.find((chapter) => chapter.index === anchor.index)?.title : undefined;
  let part: string | null = null;
  return (
    <div className="tf-chpick" data-tf-chpick>
      <div className="tf-chpick-tools">
        {groups.filter(([, indexes]) => indexes.length > 0 && indexes.length < real.length).map(([kind, indexes]) => (
          <Button key={kind} size="sm" data-tf-chpick-quick={kind} onClick={() => quick(indexes)}>{t(`flow.pick.${kind}`, { n: indexes.length })}</Button>
        ))}
        <Button size="sm" variant="ghost" data-tf-chpick-all onClick={() => quick(real.map((chapter) => chapter.index))}>{t("flow.pick.all")}</Button>
        <Button size="sm" variant="ghost" disabled={value.length === 0} data-tf-chpick-clear onClick={() => quick([])}>{t("flow.pick.clear")}</Button>
      </div>
      <Switch checked={span} onChange={(on) => { setSpan(on); setAnchor(null); }} label={t("flow.pick.span")} />
      <p className="fk-hint" role="status" data-tf-chpick-hint>
        {anchorTitle ? t(anchor!.add ? "flow.pick.spanFrom" : "flow.pick.spanFromOff", { title: anchorTitle }) : t(span ? "flow.pick.spanHint" : "flow.pick.singleHint")}
      </p>
      {real.length >= FILTER_FROM && <TextInput value={filter} aria-label={t("flow.pick.search")} placeholder={t("flow.pick.search")} data-tf-chpick-search onChange={(event) => setFilter(event.target.value)} />}
      <ul className="tf-chpick-list" aria-label={t("flow.pick.list")}>
        {shown.map((chapter) => {
          const head = chapter.part && chapter.part !== part ? chapter.part : null;
          part = chapter.part;
          const on = picked.has(chapter.index);
          return (
            <li key={chapter.index}>
              {head && <span className="tf-chpick-part">{head}</span>}
              <button type="button" aria-pressed={on} data-tf-chpick-item={chapter.index} data-anchor={anchor && span && anchor.index === chapter.index ? "true" : undefined}
                onClick={(event) => press(chapter.index, event.shiftKey)}>
                <span className="tf-check" data-on={on ? "true" : undefined} aria-hidden="true" />
                <span className="tf-chap-no" aria-hidden="true">{String(chapter.index + 1).padStart(2, "0")}</span>
                <span className="tf-chpick-title">{chapter.title}</span>
                {hasMessage(`flow.chapter.${chapter.narration}`) && chapter.narration !== "none" && <small data-state={chapter.narration}>{t(`flow.chapter.${chapter.narration}`)}</small>}
              </button>
            </li>
          );
        })}
        {shown.length === 0 && <li><span className="fk-hint">{t("flow.pick.noMatch")}</span></li>}
      </ul>
      <p className="tf-chpick-sum" data-tf-chpick-sum>{value.length ? t("flow.pick.sum", { n: value.length, list: spans(value, 6) }) : t("flow.pick.sumNone")}</p>
    </div>
  );
}

/** 計画から「残る物・変わる物」を言葉にする（下の帯と内訳で同じ物を使う）。 */
function planFacts(plan: Plan, range: FlowRange): { keeps: string[]; changes: string[] } {
  const keeps = [
    plan.keeps?.human_lines ? t("flow.keeps.lines", { n: count(plan.keeps.human_lines) }) : "",
    plan.keeps?.chosen_voices ? t("flow.keeps.voices", { n: count(plan.keeps.chosen_voices) }) : "",
    plan.keeps?.audio ? t("flow.keeps.audio", { n: count(plan.keeps.audio) }) : "",
  ].filter(Boolean);
  const changes = [
    plan.changes?.lines ? t("flow.changes.lines", { n: count(plan.changes.lines) }) : "",
    plan.changes?.voices ? t("flow.changes.voices", { n: count(plan.changes.voices) }) : "",
    plan.changes?.audio === null ? (stepIndex(range.to) >= stepIndex("narration") ? t("flow.changes.audioLater") : "") : plan.changes?.audio ? t("flow.changes.audio", { n: count(plan.changes.audio) }) : "",
  ].filter(Boolean);
  return { keeps, changes };
}

/** ボタンのすぐ上にいつも出す 1〜2 行: すること・見込み／変わる物。計算中・頼めない理由も同じ場所。押すと内訳へ。 */
function PlanSummary({ sheet, pickChapters }: { sheet: SheetState; pickChapters: boolean }) {
  const { plan, planBusy, planError, planned, range } = sheet;
  const many = sheet.target.kind === "many";
  let tone = "", lines: string[];
  if (many && sheet.picked.length === 0) { tone = "warn"; lines = [t("flow.many.pickFirst")]; }
  else if (pickChapters) { tone = "warn"; lines = [t("flow.pick.sumNone")]; }
  else if (!plan) {
    if (planBusy) lines = [t("flow.sum.loading")];
    else if (planError) { tone = "warn"; lines = [t("flow.sum.failed")]; }
    else if (many && planned && planned.blocked > 0) { tone = "warn"; lines = [t("flow.many.noneCan")]; }
    else lines = [t(many ? "flow.many.noPlan" : "flow.sum.none")];
  } else if (plan.blocked) {
    tone = "warn"; lines = [hasMessage(`flow.blocked.${plan.blocked}`) ? t(`flow.blocked.${plan.blocked}`) : t("flow.blocked.other")];
  } else {
    const running = plan.steps.filter((step) => step.action !== "skip");
    const short = (id: string) => (hasMessage(`flow.short.${id}`) ? t(`flow.short.${id}`) : stepLabel(id));
    const what = running.length === 1
      ? [short(running[0].id), running[0].count > 0 ? unitText(running[0].unit, running[0].count) : ""].filter(Boolean).join(" ")
      : running.length ? t("flow.range.span", { from: short(running[0].id), to: short(running[running.length - 1].id) }) : "";
    const time = planTimeShort(plan);
    const { changes } = planFacts(plan, range);
    lines = [[what, time].filter(Boolean).join(t("list.dot")),
      changes.length ? t("flow.sum.changes", { list: changes.join(t("list.sep")) }) : t(range.mode === "redo" ? "flow.sum.redoNone" : "flow.sum.keepsAll")];
  }
  const toDetail = () => document.querySelector("[data-tf-plan], [data-tf-flow-sheet]")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  return (
    <button type="button" className="tf-plansum" data-tf-plansum={tone || (plan ? "ready" : planBusy ? "loading" : "none")} data-busy={plan && planBusy ? "true" : undefined}
      aria-live="polite" aria-label={`${lines.join(" ")} ${t("flow.sum.more")}`} onClick={toDetail}>
      <span>{lines.map((line, index) => (index ? <small key={index}>{line}</small> : <b key={index}>{line}</b>))}</span>
      <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
    </button>
  );
}

/* ── 押す前に分かること ─────────────────────────────────────────────────── */
function PlanBox({ sheet }: { sheet: SheetState }) {
  const { plan, planBusy, planError, planned, range } = sheet;
  const many = sheet.target.kind === "many";
  if (many && sheet.picked.length === 0) return <p className="fk-hint">{t("flow.many.pickFirst")}</p>;
  if (!plan) {
    if (planBusy) return <div className="tf-plan" data-tf-plan="loading"><Progress value={null} /></div>;
    if (planError) return <ErrorNotice error={planError} />;
    if (many && planned && planned.blocked > 0) return <Notice tone="warn">{t("flow.many.noneCan")}</Notice>;
    return many ? <p className="fk-hint">{t("flow.many.noPlan")}</p> : null;
  }
  const { keeps, changes } = planFacts(plan, range);
  const notes = (plan.notes ?? []).filter((code) => hasMessage(`flow.note.${code}`));
  const time = planTime(plan);
  return (
    <div className="tf-plan" data-tf-plan={plan.blocked ? "blocked" : "ready"} data-busy={planBusy ? "true" : undefined} aria-live="polite">
      {plan.blocked && <Notice tone="warn"><span data-tf-plan-blocked={plan.blocked}>{hasMessage(`flow.blocked.${plan.blocked}`) ? t(`flow.blocked.${plan.blocked}`) : t("flow.blocked.other")}</span></Notice>}
      <dl>
        <dt>{t("flow.plan.does")}</dt>
        <dd>
          <ul className="tf-plan-steps">
            {plan.steps.map((step) => (
              <li key={step.id} data-action={step.action}><b>{stepLabel(step.id)}</b><span>{planStepText(step)}</span></li>
            ))}
          </ul>
        </dd>
        {time && <><dt>{t("flow.plan.timeLabel")}</dt><dd data-tf-plan-time>{time}</dd></>}
        <dt>{t("flow.plan.keeps")}</dt>
        <dd data-tf-plan-keeps>{keeps.length ? t("flow.keeps.list", { list: keeps.join(t("list.sep")) }) : t("flow.keeps.none")}</dd>
        <dt>{t("flow.plan.changes")}</dt>
        <dd data-tf-plan-changes>{changes.length ? changes.join(t("list.sep")) : t(range.mode === "redo" ? "flow.changes.redoNone" : "flow.changes.none")}</dd>
      </dl>
      {notes.map((code) => <p key={code} className="fk-hint">{t(`flow.note.${code}`)}</p>)}
      {many && planned && planned.blocked > 0 && <p className="fk-hint">{t("flow.many.someCannot", { n: planned.blocked })}</p>}
      <p className="fk-hint">{t("flow.plan.safe")}</p>
    </div>
  );
}

/* ── まとめて頼む本 ─────────────────────────────────────────────────────── */
const inLine = (work: WorkSummary): boolean => runActive(work.flow?.run);
function Books({ sheet, works }: { sheet: SheetState; works: WorkSummary[] }) {
  const free = works.filter((work) => !inLine(work));
  const picked = new Set(sheet.picked);
  const all = free.length > 0 && free.every((work) => picked.has(work.id));
  const toggle = (id: string) => { const next = new Set(picked); if (!next.delete(id)) next.add(id); setSheet({ picked: works.filter((work) => next.has(work.id)).map((work) => work.id) }); };
  return (
    <Field label={t("flow.many.books", { n: sheet.picked.length })}
      action={<Button size="sm" variant="ghost" disabled={free.length === 0} data-tf-many-all onClick={() => setSheet({ picked: all ? [] : free.map((work) => work.id) })}>{t(all ? "flow.many.none" : "flow.many.all")}</Button>}>
      <div className="tf-linebooks" data-tf-many-books>
        {works.map((work) => (
          <Checkbox key={work.id} checked={inLine(work) || picked.has(work.id)} disabled={sheet.busy || inLine(work)} onChange={() => toggle(work.id)}>
            {work.title}<small className="tf-sub">{work.flow ? briefLine(work.flow) : t(`library.state.${work.state}`)}</small>
          </Checkbox>
        ))}
      </div>
    </Field>
  );
}

/** 束の大きさの、サーバーの既定（generate.BATCH_DEFAULT）。本に保存した値があれば、そちらを見せる。 */
const BATCH_DEFAULT = 12;
/* ── 細かい設定（エキスパート） ─────────────────────────────────────────── */
function Options({ range, work }: { range: FlowRange; work: WorkDetail | null }) {
  const options = range.options ?? {};
  const set = (change: FlowOptions) => {
    const next = { ...options, ...change };
    for (const key of Object.keys(next) as (keyof FlowOptions)[]) if (next[key] === undefined) delete next[key];
    setRange({ options: Object.keys(next).length ? next : undefined });
  };
  const number = (text: string, ok: (n: number) => boolean): number | undefined => { const n = Number(text); return text.trim() !== "" && ok(n) ? n : undefined; };
  const speakers = range.from === "speakers";
  const narration = stepIndex(range.from) <= stepIndex("narration") && stepIndex(range.to) >= stepIndex("narration");
  if (!speakers && !narration) return null;
  return (
    <>
      {speakers && (
        <Checkbox checked={Boolean(options.tracking)} onChange={(on) => set({ tracking: on || undefined })}>
          {t("cast.tracking")}<small className="tf-sub">{t("cast.trackingHint")}</small>
        </Checkbox>
      )}
      <ExpertHint items={[...(speakers ? [t("cast.expert.threshold"), t("cast.expert.parallel")] : []), ...(narration ? [t("expert.batch"), t("expert.pause")] : [])]} />
      <ExpertOnly>
        <div className="fk-cols">
          {speakers && <Field label={t("cast.expert.threshold")} hint={t("cast.expert.thresholdHint")}>
            <TextInput inputMode="decimal" placeholder="0.9" defaultValue={options.attention_threshold ?? ""} onChange={(event) => set({ attention_threshold: number(event.target.value, (n) => n > 0 && n <= 1) })} /></Field>}
          {speakers && <Field label={t("cast.expert.parallel")} hint={t("cast.expert.parallelHint")}>
            <TextInput inputMode="numeric" placeholder="1" defaultValue={options.parallel ?? ""} onChange={(event) => set({ parallel: number(event.target.value, (n) => Number.isInteger(n) && n >= 1 && n <= 8) })} /></Field>}
          {narration && <Field label={t("expert.batch")} hint={t("expert.batchHint")}>
            <TextInput inputMode="numeric" placeholder={String(work?.settings.batch_size ?? BATCH_DEFAULT)} defaultValue={options.batch_size ?? ""} onChange={(event) => set({ batch_size: number(event.target.value, (n) => Number.isInteger(n) && n >= 1 && n <= 50) })} /></Field>}
          {narration && <Field label={t("expert.pause")} hint={t("expert.pauseHint")}>
            <TextInput inputMode="numeric" placeholder={String(work?.settings.pause_ms ?? 350)} defaultValue={options.pause_ms ?? ""} onChange={(event) => set({ pause_ms: number(event.target.value, (n) => Number.isInteger(n) && n >= 0 && n <= 3000) })} /></Field>}
        </div>
      </ExpertOnly>
    </>
  );
}

/** 声を作る相手（「声を決める」から始めるときだけ）。選ばなければおまかせ。 */
function People({ range, workId }: { range: FlowRange; workId: string }) {
  const rows = cv.use((state) => (state.castWorkId === workId ? state.castVoices : null))?.characters.filter((row) => row.lines > 0) ?? [];
  const [filter, setFilter] = useState("");
  if (!rows.length) return null;
  const picked = new Set(range.people ?? []);
  const shown = rows.filter((row) => row.name.includes(filter.trim()));
  const toggle = (id: string) => { const next = new Set(picked); if (!next.delete(id)) next.add(id); setRange({ people: rows.filter((row) => next.has(row.id)).map((row) => row.id) }); };
  return (
    <Field label={t("flow.people.label")} hint={t(picked.size ? "flow.people.hintPicked" : "flow.people.hintAuto")}>
      <Stack gap={2}>
        {rows.length > 8 && <TextInput value={filter} aria-label={t("voice.search")} placeholder={t("voice.search")} onChange={(event) => setFilter(event.target.value)} />}
        <div className="tf-linebooks tf-people-pick" data-tf-flow-people>
          {shown.map((row) => (
            <Checkbox key={row.id} checked={picked.has(row.id)} onChange={() => toggle(row.id)}>
              {row.name}<small className="tf-sub">{t("cast.person.lines", { n: count(row.lines) })}{t("list.dot")}{row.cv?.name ?? t("flow.people.noVoice")}</small>
            </Checkbox>
          ))}
        </div>
      </Stack>
    </Field>
  );
}

export function RangeSheet() {
  useLocale();
  const sheet = flow.use((state) => state.sheet);
  const now = flow.use((state) => state.flow);
  const work = app.use((state) => state.work);
  const works = app.use((state) => state.works);
  const llm = app.use((state) => state.llm);
  const humanLines = cast.use((state) => state.characters.reduce((sum, person) => sum + person.human_lines, 0));
  if (!sheet) return null;
  const many = sheet.target.kind === "many";
  const mine = sheet.target.kind === "work" && work?.id === sheet.target.workId ? work : null;
  const flowNow = mine && now?.work_id === mine.id ? now : null;
  const range = sheet.range;
  const list = presets(sheet, mine, flowNow);
  const active = !many && runActive(flowNow?.run);
  const picking = Array.isArray(range.chapters);
  const preview = mine?.preview_chapters ?? 1;
  const chapterChoices = [
    { value: "all", label: t("flow.chapters.all") },
    ...(many || (mine && preview < mine.chapters_total) ? [{ value: "preview", label: many ? t("flow.chapters.preview") : t("flow.chapters.previewN", { n: preview }) }] : []),
    ...(many ? [] : [{ value: "pick", label: t("flow.chapters.pick") }]),
  ];
  const blocked = Boolean(sheet.plan?.blocked) || (picking && (range.chapters as number[]).length === 0) || (many && sheet.picked.length === 0) || active;
  const llmText = llmName(llm) ?? llm?.models.find((model) => model.alias === llm.recommended)?.display_name;
  const title = many ? t("flow.many.title") : sheet.chapter !== null && mine ? t("flow.sheet.titleChapter", { title: mine.chapters[sheet.chapter]?.title ?? "" }) : t("flow.sheet.title");
  return (
    <Sheet open onClose={closeSheet} title={title} size="lg"
      footer={<div className="tf-sheetfoot">
        <PlanSummary sheet={sheet} pickChapters={picking && (range.chapters as number[]).length === 0} />
        <Row justify="between">
          <Button onClick={closeSheet}>{t("fk.close")}</Button>
          <Button variant="primary" icon={range.mode === "redo" ? "refresh" : "speak"} disabled={sheet.busy || blocked} data-tf-flow-start onClick={() => void submitSheet()}>
            {many ? t("flow.many.start", { n: count(sheet.picked.length) }) : t(range.mode === "redo" ? "flow.sheet.redo" : "flow.sheet.start")}
          </Button>
        </Row>
      </div>}>
      <Stack data-tf-flow-sheet>
        {active && <Notice tone="info">{t("flow.sheet.active")}</Notice>}
        {sheet.error ? <ErrorNotice error={sheet.error} /> : null}
        {many && <p className="fk-hint">{t("flow.many.about")}</p>}
        {many && <Books sheet={sheet} works={works} />}
        <div className="tf-presets" role="group" aria-label={t("flow.sheet.presets")}>
          {list.map((preset) => (
            <button key={preset.id} type="button" className="tf-preset" aria-pressed={sameRange(range, preset.range)} data-tf-preset={preset.id}
              onClick={() => setRange({ ...preset.range, options: range.options })}>
              <b>{preset.label}</b><small>{preset.hint}</small>
            </button>
          ))}
        </div>
        <div className="tf-fold tf-finer" data-open={sheet.detail}>
          <button type="button" className="tf-fold-head" aria-expanded={sheet.detail} aria-controls="tf-finer-body" data-tf-flow-finer onClick={() => setSheet({ detail: !sheet.detail })}>
            <span className="tf-fold-text"><b>{t("flow.sheet.finer")}</b><small>{t("flow.sheet.finerHint")}</small></span>
            <svg className="tf-chevron" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
          </button>
          {sheet.detail && (
            <div className="tf-fold-body" id="tf-finer-body">
              <Stack>
                <Field label={t("flow.sheet.from")}><StepSeg name="from" label={t("flow.sheet.from")} value={range.from} onChange={(from) => setRange({ from })} /></Field>
                <Field label={t("flow.sheet.to")}><StepSeg name="to" label={t("flow.sheet.to")} value={range.to} min={stepIndex(range.from)} onChange={(to) => setRange({ to })} /></Field>
                <Field label={t("flow.sheet.mode")} hint={t(range.mode === "redo" ? (humanLines && range.from === "speakers" ? "flow.mode.redoHintHuman" : "flow.mode.redoHint") : "flow.mode.continueHint", { step: stepLabel(range.from), n: count(humanLines) })}>
                  <Chips label={t("flow.sheet.mode")} value={range.mode} onChange={(mode) => setRange({ mode })}
                    choices={[{ value: "continue", label: t("flow.mode.continue") }, { value: "redo", label: t("flow.mode.redo") }]} />
                </Field>
                {range.from === "speakers" && range.mode === "redo" && (
                  <Field label={t("flow.sheet.part")} hint={t("flow.sheet.partHint")}>
                    <Chips label={t("flow.sheet.part")} value={range.part ?? "cast"} onChange={(part) => setRange({ part: part === "cast" ? null : part })}
                      choices={PARTS.map((id) => ({ value: id, label: t(`flow.part.${id}`) }))} />
                  </Field>
                )}
                <Field label={t("flow.sheet.chapters")}>
                  <Stack gap={2}>
                    <Chips label={t("flow.sheet.chapters")} value={picking ? "pick" : (range.chapters as string)} choices={chapterChoices}
                      onChange={(value) => setRange({ chapters: value === "pick" ? [] : (value as "all" | "preview") })} />
                    {picking && flowNow && <ChapterPicker chapters={flowNow.chapters} value={range.chapters as number[]} onChange={(chapters) => setRange({ chapters })} />}
                  </Stack>
                </Field>
                {!many && mine && range.from === "voices" && <People range={range} workId={mine.id} />}
                {range.from === "speakers" && (
                  <p className="fk-hint tf-llm">
                    <span>{llmText ? t("cast.llm.using", { name: llmText }) : t("cast.llm.usingDefault")}</span>
                    <button type="button" className="tf-link" onClick={() => { closeSheet(); navigate("settings"); }}>{t("cast.llm.change")}</button>
                  </p>
                )}
                <Options range={range} work={mine} />
              </Stack>
            </div>
          )}
        </div>
        <PlanBox sheet={sheet} />
      </Stack>
    </Sheet>
  );
}

