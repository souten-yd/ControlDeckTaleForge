/** 作品の画面の「道」。4 つの工程を順に見せ、主のボタン 1 つで最後まで進む。
 *  進み・待ちの理由・止めるは、いつも同じ場所（この 1 枚の上）に出す。工程を押すと、中身と「ここからやり直す」が開く。 */
import { type ReactNode } from "react";
import { Badge, Button, ErrorNotice, hasMessage, Icon, MenuButton, Notice, Progress, t, useLocale, WaitNotice, type MenuItem } from "@forge/kit";
import { backend, type WorkDetail } from "../api";
import { CastAttentionActions } from "../cast/analysis";
import { analysisProgress, cast, castDone, castRunning, openCast } from "../cast/state";
import { count, formatRest } from "../format";
import { app, llmName, navigate, isRunning, stop } from "../state";
import { useCastCount, VoicePanel } from "../voicepanel";
import { errorOf, fullRange, redoRange, runActive, runHalted, waitOf, type Flow, type FlowRange, type FlowRun, type FlowStep, type StepId } from "./api";
import { flow, forgetRun, openSheet, runNext, startRange, stopFlow, toggleStep } from "./state";
import { glyphOf, orderedSteps, partLabel, planTime, rangeText, runPosition, stepLabel, stepLine } from "./words";

const titleOfChapter = (work: WorkDetail) => (index: number): string | undefined => work.chapters[index]?.title;

export function download(url: string): void {
  const link = document.createElement("a");
  link.href = url;
  link.download = "";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

/** 工程の印（済み・いま・要確認・失敗・止めてある・まだ）。色だけに頼らず、形でも分かるようにする。 */
export function StepMark({ state, n }: { state: string; n?: number }) {
  const glyph = glyphOf(state);
  return (
    <span className="tf-glyph" data-glyph={glyph} aria-hidden="true">
      {glyph === "done" ? <Icon name="check" />
        : glyph === "fail" || glyph === "warn" ? <b>!</b>
        : glyph === "hold" ? <i className="tf-glyph-hold" />
        : glyph === "now" ? <i className="tf-glyph-now" />
        : n !== undefined ? <b>{n}</b> : null}
    </span>
  );
}

/** 工程を 4 つの短い線で（本棚・畳んだとき）。 */
export function StepStrip({ steps }: { steps: FlowStep[] }) {
  return (
    <span className="tf-strip" role="img" aria-label={orderedSteps(steps).map((step) => `${stepLabel(step.id)}: ${stepLine(step)}`).join(" / ")}>
      {orderedSteps(steps).map((step) => <i key={step.id} data-glyph={glyphOf(step.state)} />)}
    </span>
  );
}

/* ── 実行中・順番待ち ───────────────────────────────────────────────────── */
function waitText(run: FlowRun): ReactNode {
  const wait = waitOf(run);
  if (!wait) return null;
  const key = `flow.wait.${wait.reason ?? ""}`;
  if (hasMessage(key)) return <Notice tone="info"><span data-tf-flow-wait={wait.reason ?? ""}>{t(key, { name: wait.name || t("cast.llm.default"), n: wait.retry_in_sec ?? 0 })}</span></Notice>;
  return <WaitNotice wait={wait} />;
}

/** いまの工程の細かい進み（サーバーが既に返している物を読むだけ）。 */
function RunDetail({ work, run }: { work: WorkDetail; run: FlowRun }) {
  const analysis = cast.use((state) => state.status);
  if (run.step === "speakers" && analysis && castRunning(analysis) && analysis.state === "running") {
    const p = analysisProgress(analysis);
    return <span>{t("cast.run.title", { i: p.step, n: p.steps, stage: t(`cast.stage.${analysis.stage || "cast"}`) })}</span>;
  }
  if (run.step === "narration" && isRunning(work) && work.progress.utterances_target > 0) {
    const chapter = work.progress.chapter_now === null ? null : work.chapters[work.progress.chapter_now];
    return <span>{chapter ? `${chapter.title}${t("list.dot")}` : ""}{t("run.utterances", { done: count(work.progress.utterances_done), total: count(work.progress.utterances_target) })}</span>;
  }
  const part = partLabel(run.part);
  return part ? <span>{part}</span> : null;
}

export function RunPanel({ work, run }: { work: WorkDetail; run: FlowRun }) {
  const busy = flow.use((state) => state.busy);
  const queued = run.state === "queued";
  const stopping = run.state === "stopping";
  const at = runPosition(run);
  const waiting = Boolean(run.wait);
  return (
    <div className="fk-job tf-run" data-tf-flow-run={run.state} data-job-state={queued ? "queued" : waiting ? "waiting" : "running"}>
      <div className="fk-job-head">
        <span className="fk-job-title">
          {queued ? t("flow.run.queued", { n: count(run.ahead ?? 0) }) : t("flow.run.title", { i: at.i, n: at.n, step: stepLabel(run.step) })}
        </span>
        <Button size="sm" icon="stop" disabled={stopping || busy} data-tf-flow-stop onClick={() => void stopFlow()}>
          {queued ? t("flow.line.leave") : stopping ? t("run.stopping") : t("run.stop")}
        </Button>
      </div>
      {!queued && <Progress value={waiting ? null : run.progress} tone={waiting ? "wait" : undefined} />}
      {!queued && waitText(run)}
      {!queued && (
        <p className="fk-hint" role="status" data-tf-flow-progress>
          <RunDetail work={work} run={run} />
          <span className="tf-run-eta">{run.eta_sec !== null && run.eta_sec !== undefined ? t("flow.run.eta", { eta: formatRest(run.eta_sec) }) : t("flow.run.etaLater")}</span>
        </p>
      )}
      <p className="fk-hint">{t("flow.run.asked", { range: rangeText(run.range, titleOfChapter(work)) })}</p>
      <p className="fk-hint">{queued ? t("flow.run.queuedHint") : stopping ? t("flow.run.stoppingHint") : t("flow.run.stopHint")}</p>
    </div>
  );
}

/* ── 主の操作（状態で 1 つ） ────────────────────────────────────────────── */
const GO_LABEL: Record<string, string> = { start: "flow.go.start", continue: "flow.go.continue", changed: "flow.go.changed", resume: "flow.go.resume" };

function Primary({ work, now }: { work: WorkDetail; now: Flow }) {
  const busy = flow.use((state) => state.busy);
  const plan = flow.use((state) => state.nextPlan);
  const error = flow.use((state) => state.error);
  const run = now.run;
  const target = { kind: "work" as const, workId: work.id, title: work.title };
  const titles = titleOfChapter(work);
  const choose = (range: FlowRange = now.next.range ?? fullRange(), detail = false) => openSheet(target, range, { detail });
  const preview = work.preview_chapters ?? 1;

  if (run && runActive(run)) return <RunPanel work={work} run={run} />;

  // 行ごとの取り直し（台本から頼んだ 1 行）。流れの外の短い作業も、同じ場所に出す。
  if (isRunning(work)) {
    const p = work.progress;
    return (
      <div className="fk-job tf-run" data-tf-run data-job-state="running">
        <div className="fk-job-head">
          <span className="fk-job-title">{t("flow.retake.title")}</span>
          <Button size="sm" icon="stop" disabled={p.state === "stopping"} data-tf-stop onClick={() => void stop()}>{p.state === "stopping" ? t("run.stopping") : t("run.stop")}</Button>
        </div>
        <Progress value={p.utterances_target ? p.utterances_done / p.utterances_target : null} />
      </div>
    );
  }

  if (run && runHalted(run)) {
    const items: MenuItem[] = [
      { id: "range", label: t("flow.halted.rechoose"), icon: "edit", onSelect: () => choose(run.range, true) },
      { id: "forget", label: t("flow.halted.forget"), icon: "close", onSelect: () => void forgetRun() },
    ];
    return (
      <>
        {run.state === "failed"
          ? <ErrorNotice error={errorOf(run)} actions={errorOf(run).code === "voice_required" ? <Button size="sm" onClick={() => navigate("settings")}>{t("fk.openSettings")}</Button> : undefined} />
          : <Notice tone="info"><span data-tf-flow-paused>{t("flow.halted.paused", { step: stepLabel(run.step) })}</span></Notice>}
        <div className="tf-go">
          <Button variant="primary" block icon="play" disabled={busy} data-tf-flow-go="resume" onClick={() => void runNext()}>{t("flow.go.resume")}</Button>
          <MenuButton label={t("fk.more")} items={items} />
        </div>
        <p className="fk-hint">{t("flow.halted.hint", { range: rangeText(run.range, titles) })}</p>
        {error ? <ErrorNotice error={error} /> : null}
      </>
    );
  }

  const reason = now.next.reason;
  const range = now.next.range;
  if (reason === "done" || !range) {
    const url = backend().m4bUrl;
    const ready = reason === "done";
    return (
      <>
        {ready && (url
          ? <Button variant="primary" block icon="download" data-tf-m4b="ready" onClick={() => download(url(work.id))}>{t("flow.go.done")}</Button>
          : <Button variant="primary" block icon="download" disabled data-tf-m4b>{t("flow.go.done")}</Button>)}
        <p className="fk-hint">{ready ? t(url ? "flow.done.hint" : "m4b.demo") : t("flow.idle.nothing")}</p>
        <Button block={!ready} variant={ready ? "ghost" : "default"} size={ready ? "sm" : undefined} icon="edit" data-tf-flow-choose onClick={() => choose(fullRange(), true)}>{t("flow.choose")}</Button>
        {error ? <ErrorNotice error={error} /> : null}
      </>
    );
  }
  const time = plan && !plan.blocked ? planTime(plan) : "";
  return (
    <>
      <Button variant="primary" block icon={reason === "changed" ? "refresh" : "speak"} disabled={busy} data-tf-flow-go={reason} onClick={() => void runNext()}>
        {t(GO_LABEL[reason] ?? "flow.go.continue")}
      </Button>
      <p className="fk-hint" data-tf-flow-next>{rangeText(range, titles)}{time ? `${t("list.dot")}${time}` : ""}</p>
      <div className="tf-go-more">
        {reason === "start" && preview < work.chapters_total && (
          <Button size="sm" disabled={busy} data-tf-flow-preview onClick={() => void startRange({ ...fullRange(), to: "narration", chapters: "preview" })}>{t("flow.preset.preview")}</Button>
        )}
        <Button size="sm" variant="ghost" icon="edit" data-tf-flow-choose onClick={() => choose()}>{t("flow.choose")}</Button>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </>
  );
}

/** ほかの画面（人物と声）に出す、同じ進み。動いていれば進みと止める、止まっていれば「続きから」。 */
export function FlowBanner({ work }: { work: WorkDetail }) {
  const run = flow.use((state) => (state.workId === work.id ? state.flow?.run : null));
  const busy = flow.use((state) => state.busy);
  if (!run) return null;
  if (runActive(run)) return <RunPanel work={work} run={run} />;
  if (!runHalted(run)) return null;
  const again = <Button variant="primary" size="sm" icon="play" disabled={busy} data-tf-flow-go="resume" onClick={() => void runNext()}>{t("flow.go.resume")}</Button>;
  return run.state === "failed" ? <ErrorNotice error={errorOf(run)} actions={again} />
    : <Notice tone="info" actions={again}>{t("flow.halted.paused", { step: stepLabel(run.step) })}</Notice>;
}

/* ── 工程の中身 ─────────────────────────────────────────────────────────── */
function StepBody({ work, now, step }: { work: WorkDetail; now: Flow; step: FlowStep }) {
  const llm = app.use((state) => state.llm);
  const status = cast.use((state) => state.status);
  const people = cast.use((state) => state.characters);
  const id = step.id as StepId;
  const target = { kind: "work" as const, workId: work.id, title: work.title };
  const moving = runActive(now.run);
  const untouched = step.state === "todo";
  const redo = (
    <Button size="sm" icon={untouched ? "play" : "refresh"} disabled={moving || step.can_redo === false} data-tf-flow-redo={id}
      onClick={() => openSheet(target, untouched ? { ...fullRange(), from: id, to: id } : redoRange(now, id), { detail: true })}>
      {t(untouched ? "flow.step.fromHere" : "flow.step.redo")}
    </Button>
  );
  const changed = now.chapters.filter((chapter) => chapter.narration === "changed").length;
  const failed = now.chapters.filter((chapter) => chapter.narration === "failed").length;
  const url = backend().m4bUrl;
  return (
    <div className="tf-stepbody" data-tf-flow-body={id}>
      <p className="fk-hint">{t(`flow.about.${id}`)}</p>
      {id === "speakers" && (
        <>
          {castDone(status) && <p className="tf-text" data-tf-cast-summary>{t("cast.summary", { lines: count(status?.summary?.lines ?? 0), people: count(people.length) })}</p>}
          {status?.stale && <Notice tone="warn">{t("cast.stale")}</Notice>}
          <CastAttentionActions />
          <p className="fk-hint tf-llm" data-tf-cast-llm={llm?.selected ?? ""}>
            <span>{llmName(llm) ? t("cast.llm.using", { name: llmName(llm)! }) : t("cast.llm.usingDefault")}</span>
            <button type="button" className="tf-link" onClick={() => navigate("settings")}>{t("cast.llm.change")}</button>
          </p>
        </>
      )}
      {id === "voices" && <VoicePanel work={work} />}
      {id === "narration" && (changed > 0 || failed > 0) && (
        <p className="tf-text">{[changed ? t("flow.narration.changed", { n: changed }) : "", failed ? t("flow.narration.failed", { n: failed }) : ""].filter(Boolean).join(t("list.dot"))}</p>
      )}
      {id === "export" && step.state === "done" && url && <Button size="sm" icon="download" data-tf-m4b="ready" onClick={() => download(url(work.id))}>{t("flow.go.done")}</Button>}
      {id === "export" && step.state === "stale" && <Notice tone="info">{t("flow.export.stale")}</Notice>}
      <div className="tf-stepbody-actions">
        {id === "speakers" && step.state !== "todo" && <Button size="sm" icon="voice" data-tf-cast-open onClick={() => openCast()}>{t("flow.speakers.open")}</Button>}
        {id === "narration" && <Button size="sm" icon="sliders" data-tf-flow-pick disabled={moving}
          onClick={() => openSheet(target, { ...fullRange(), from: "narration", to: "narration", chapters: [] }, { detail: true })}>{t("flow.narration.pick")}</Button>}
        {redo}
      </div>
      {moving && <p className="fk-hint">{t("flow.step.movingHint")}</p>}
    </div>
  );
}

function StepRow({ work, now, step, n, open }: { work: WorkDetail; now: Flow; step: FlowStep; n: number; open: boolean }) {
  const voices = useCastCount(work);
  const here = now.run && now.run.step === step.id && now.run.state !== "queued";
  const state = here && runHalted(now.run) ? now.run!.state : step.state;
  // 声は、数より「どう読むか」を言う方が分かる。
  const line = step.id === "voices" && !here && step.total === 0
    ? t(voices.multi ? (voices.cast ? "voice.castSome" : "voice.castNone") : "voice.narrator", { n: voices.cast })
    : stepLine({ ...step, state });
  return (
    <li className="tf-step" data-state={glyphOf(state)} data-open={open ? "true" : undefined} data-tf-flow-step={step.id} data-step-state={state}>
      <button type="button" className="tf-step-head" aria-expanded={open} aria-controls={`tf-step-${step.id}`}
        {...(step.id === "voices" ? { "data-tf-voice-open": true } : {})} onClick={() => toggleStep(step.id)}>
        <StepMark state={state} n={n} />
        <span className="tf-step-text"><b>{stepLabel(step.id)}</b><small>{line}</small></span>
        {step.attention > 0 && <Badge tone="warn">{t("flow.step.attention", { n: count(step.attention) })}</Badge>}
        <svg className="tf-chevron" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
      </button>
      {open && <div id={`tf-step-${step.id}`}><StepBody work={work} now={now} step={step} /></div>}
    </li>
  );
}

export function FlowCard({ work }: { work: WorkDetail }) {
  useLocale();
  const now = flow.use((state) => (state.workId === work.id ? state.flow : null));
  const loaded = flow.use((state) => state.loaded);
  const loadError = flow.use((state) => state.error);
  const open = flow.use((state) => state.openStep);
  if (!now) {
    return (
      <section className="tf-flow" data-tf-flow="loading">
        {loaded && loadError ? <ErrorNotice error={loadError} /> : <Progress value={null} />}
      </section>
    );
  }
  const steps = orderedSteps(now.steps);
  // 全部できた本は、聴くのが主役。工程は 1 行に畳む（押すと開く）。
  const folded = now.next.reason === "done" && !now.run && open === "";
  return (
    <section className="tf-flow" data-tf-flow={now.run?.state ?? now.next.reason} aria-label={t("flow.title")}>
      <div className="tf-flow-main" data-tf-action><Primary work={work} now={now} /></div>
      {folded ? (
        <button type="button" className="tf-flow-fold" aria-expanded="false" data-tf-flow-unfold onClick={() => toggleStep("export")}>
          <StepStrip steps={steps} /><span>{t("flow.folded")}</span>
          <svg className="tf-chevron" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
        </button>
      ) : (
        <ol className="tf-steps" aria-label={t("flow.steps")}>
          {steps.map((step, index) => <StepRow key={step.id} work={work} now={now} step={step} n={index + 1} open={open === step.id} />)}
        </ol>
      )}
    </section>
  );
}
