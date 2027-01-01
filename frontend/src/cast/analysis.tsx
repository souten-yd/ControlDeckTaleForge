import { backend } from "../api";
import { useState } from "react";
import {
  Badge, Button, Card, Checkbox, ErrorNotice, ExpertHint, ExpertOnly, Field, Icon, MenuButton, Notice, Progress, Row, Stack, TextInput,
  confirmDialog, t, useLocale, type MenuItem,
} from "@forge/kit";
import type { AnalysisStatus, Estimate, Stage } from "./api";
import { analysisProgress, cast, castDone, castRunning, openCast, openEnsembles, openQueue, setTracking, startAnalysis, stopAnalysis } from "./state";
import { count, formatRest } from "../format";
import { app, llmName, navigate } from "../state";

/** 時間の見込み。測っていない段があるときは、分かっている分だけを「少なくとも」で出す（数字を作らない）。 */
function timeText(estimate: Estimate): string {
  if (estimate.seconds !== null) return t("cast.estimate.time", { eta: formatRest(estimate.seconds) });
  const known = estimate.stages.reduce((sum, stage) => sum + (stage.seconds ?? 0), 0);
  return known > 0 ? t("cast.estimate.timeAtLeast", { eta: formatRest(known) }) : t("cast.estimate.timeUnknown");
}

function Stages({ status }: { status: AnalysisStatus }) {
  const stages = ((status.stages ?? []) as Stage[]).filter((stage) => stage !== "tracking" || status.config?.tracking !== false);
  const now = stages.indexOf((status.stage ?? "") as Stage);
  return (
    <ol className="tf-stages" aria-label={t("cast.run.stages")}>
      {stages.map((stage, index) => (
        <li key={stage} data-state={index < now ? "done" : index === now ? "now" : "next"}>
          {index < now && <Icon name="check" />}{t(`cast.stage.${stage}`)}
        </li>
      ))}
    </ol>
  );
}

/** 解析の失敗は Job の `code: message` で届く。1 文にして出す。 */
function errorOf(status: AnalysisStatus): { code: string } {
  const code = /^([a-z][a-z0-9_]{2,63})/.exec(status.error ?? "")?.[1] ?? "analysis_failed";
  // 同じコードでも、ここでの相手は SonicForge ではなく手元の LLM。
  return { code: code === "not_configured" ? "ai_not_configured" : code };
}

function StartForm({ estimate, again }: { estimate: Estimate | null; again?: boolean }) {
  const tracking = cast.use((state) => state.tracking);
  const series = cast.use((state) => state.series);
  const [threshold, setThreshold] = useState("0.9");
  const [parallel, setParallel] = useState("1");
  const trackingCost = estimate?.stages.find((stage) => stage.stage === "tracking")?.seconds;
  const start = () => {
    const limit = Number(threshold), slots = Number(parallel);
    void startAnalysis({
      fresh: again,
      ...(limit > 0 && limit <= 1 && limit !== 0.9 ? { threshold: limit } : {}),
      ...(Number.isInteger(slots) && slots >= 1 && slots <= 8 && slots !== 1 ? { parallel: slots } : {}),
    });
  };
  return (
    <>
      {estimate && (
        <p className="fk-hint" data-tf-cast-estimate>
          {t("cast.estimate.size", { quotes: count(estimate.quotes), calls: count(estimate.calls) })}{t("list.dot")}{timeText(estimate)}
        </p>
      )}
      <Checkbox checked={tracking} onChange={setTracking}>
        {t("cast.tracking")}
        <small className="tf-sub">{tracking && trackingCost ? t("cast.trackingCost", { eta: formatRest(trackingCost) }) : t("cast.trackingHint")}</small>
      </Checkbox>
      {series.currentId && <p className="fk-hint">{t("cast.series.used")}</p>}
      <LlmLine />
      {!again && <p className="fk-hint">{t("cast.guide")}</p>}
      <Button variant="primary" block icon="search" data-tf-cast-start onClick={start}>{t(again ? "cast.start.again" : "cast.start")}</Button>
      <p className="fk-hint">{t("cast.start.hint")}</p>
      <ExpertHint items={[t("cast.expert.threshold"), t("cast.expert.parallel")]} />
      <ExpertOnly>
        <div className="fk-cols">
          <Field label={t("cast.expert.threshold")} hint={t("cast.expert.thresholdHint")}><TextInput inputMode="decimal" value={threshold} onChange={(event) => setThreshold(event.target.value)} /></Field>
          <Field label={t("cast.expert.parallel")} hint={t("cast.expert.parallelHint")}><TextInput inputMode="numeric" value={parallel} onChange={(event) => setParallel(event.target.value)} /></Field>
        </div>
      </ExpertOnly>
    </>
  );
}

/** いま使う LLM を 1 行で。変える所（設定）へ行ける。 */
function LlmLine() {
  const llm = app.use((state) => state.llm);
  const name = llmName(llm);
  const picked = llm?.models.find((model) => model.alias === llm.selected);
  return (
    <p className="fk-hint tf-llm" data-tf-cast-llm={llm?.selected ?? ""}>
      <span>{name ? t("cast.llm.using", { name }) : t("cast.llm.usingDefault")}{picked && !picked.loaded ? t("cast.llm.willWake") : ""}</span>
      <button type="button" className="tf-link" onClick={() => navigate("settings")}>{t("cast.llm.change")}</button>
    </p>
  );
}

function Degraded({ status }: { status: AnalysisStatus }) {
  const d = status.degraded ?? status.summary?.degraded;
  if (!d || !(d.split || d.no_think_resends || d.unjudged || d.too_long)) return null;
  return <Notice tone={d.unjudged ? "warn" : "info"}><span data-tf-cast-degraded>{t("cast.degraded", { split: count(d.split), nothink: count(d.no_think_resends), unjudged: count(d.unjudged) })}</span></Notice>;
}

function Running({ status }: { status: AnalysisStatus }) {
  const asked = cast.use((state) => state.stopAsked);
  const stopping = asked || Boolean(status.stop_requested);
  const progress = analysisProgress(status);
  return (
    <div className="fk-job" data-tf-cast-run data-job-state="running">
      <div className="fk-job-head">
        <span className="fk-job-title">{t("cast.run.title", { i: progress.step, n: progress.steps, stage: t(`cast.stage.${status.stage || "cast"}`) })}</span>
        <Button size="sm" icon="stop" disabled={stopping} data-tf-cast-stop onClick={() => void stopAnalysis()}>{stopping ? t("run.stopping") : t("run.stop")}</Button>
      </div>
      <Progress value={status.llm?.waking || status.waiting ? null : progress.value} />
      {/* 止まっていた LLM は Host が起こす。待ちの理由を言う（失敗ではない）。 */}
      {status.llm?.waking && <Notice tone="info"><span data-tf-cast-waking>{t("cast.llm.waking", { name: status.llm.display_name || t("cast.llm.default") })}</span></Notice>}
      {status.waiting && <Notice tone="info"><span data-tf-cast-node-wait>{t("cast.node.waiting", { n: status.waiting.retry_in_sec })}</span></Notice>}
      {status.llm?.removed && <Notice tone="warn">{t("cast.llm.removed", { name: status.llm.removed })}</Notice>}
      <Degraded status={status} />
      <Stages status={status} />
      <p className="fk-hint" role="status" data-tf-cast-progress>
        {t("cast.run.calls", { n: count(status.calls ?? 0) })}{t("list.dot")}
        {progress.rest_sec !== null ? t("cast.run.eta", { eta: formatRest(progress.rest_sec) }) : t("cast.run.etaUnknown")}
      </p>
      <p className="fk-hint">{stopping ? t("cast.run.stoppingHint") : t("cast.run.stopHint")}</p>
    </div>
  );
}

/** 順番待ち。ほかの本が終わると、サーバーが自分で始める。 */
function Waiting({ status }: { status: AnalysisStatus }) {
  const asked = cast.use((state) => state.stopAsked);
  return (
    <div className="fk-job" data-tf-cast-run data-job-state="queued">
      <div className="fk-job-head">
        <span className="fk-job-title">{t("cast.line.waiting", { n: count(status.ahead ?? 0) })}</span>
        <Button size="sm" icon="stop" disabled={asked} data-tf-cast-stop onClick={() => void stopAnalysis()}>{t("line.leave")}</Button>
      </div>
      <p className="fk-hint">{t("cast.line.hint")}</p>
    </div>
  );
}

function Summary({ status }: { status: AnalysisStatus }) {
  const people = cast.use((state) => state.characters);
  const queue = cast.use((state) => state.queue);
  const attention = cast.use((state) => state.attention);
  const kinds = (["unknown", "ensemble", "low_confidence", "neighbor_of_correction"] as const)
    .map((kind) => [kind, queue.filter((line) => line.attention === kind).length] as const).filter(([, n]) => n > 0)
    .map(([kind, n]) => t(`cast.kind.count.${kind}`, { n }));
  const fresh = async () => {
    const human = people.reduce((sum, person) => sum + person.human_lines, 0);
    if (await confirmDialog({ title: t("cast.again.title"), body: t(human ? "cast.again.bodyHuman" : "cast.again.body", { n: human }), confirmLabel: t("cast.start.again") })) void startAnalysis({ fresh: true });
  };
  const items: MenuItem[] = [{ id: "again", label: t("cast.start.again"), icon: "refresh", onSelect: () => void fresh() }];
  return (
    <>
      <Row justify="between">
        <p className="tf-text" data-tf-cast-summary>
          {t("cast.summary", { lines: count(status.summary?.lines ?? 0), people: count(people.length) })}
        </p>
        <MenuButton label={t("fk.more")} items={items} />
      </Row>
      <Degraded status={status} />
      {!backend().demo && <p className="fk-hint" data-tf-hintbook>{status.summary?.hintbook ? t("cast.guideUsed", { version: status.summary.hintbook }) : t("cast.guideOld")}</p>}
      {status.stale && <Notice tone="warn" actions={<Button size="sm" onClick={() => void startAnalysis({ fresh: true })}>{t("cast.start.again")}</Button>}>{t("cast.stale")}</Notice>}
      {attention > 0 ? (
        <>
          <Notice tone="warn">
            <b>{t("cast.attention.count", { n: count(attention) })}</b>{queue.length === attention && kinds.length ? t("attention.kinds", { kinds: kinds.join(t("list.sep")) }) : t("cast.sentenceEnd")} {t("cast.attention.notGate")}
          </Notice>
          <Button variant="primary" block icon="edit" data-tf-cast-fix onClick={openQueue}>{t("cast.attention.open")}</Button>
          <GroupReview />
          <p className="fk-hint">{t("cast.attention.order")}</p>
        </>
      ) : <Row wrap><Badge tone="ok">{t("cast.attention.none")}</Badge></Row>}
      <ExpertOnly>
        <p className="fk-hint">{t("cast.expert.record", { calls: count(status.calls ?? 0), sec: count(Math.round(status.seconds ?? 0)) })}</p>
        <div className="fk-table-wrap">
          <table className="fk-table">
            <tbody>
              {Object.entries(status.per_stage ?? {}).map(([stage, stats]) => (
                <tr key={stage}><td>{t(`cast.stage.${stage}`)}</td><td>{t("cast.expert.calls", { n: count(stats.calls) })}</td><td>{t("fk.seconds", { n: count(Math.round(stats.sec)) })}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </ExpertOnly>
    </>
  );
}

/** 解析の 1 枚。主の操作は状態で 1 つ: 調べる → 止める → 続きから → 要対応を直す。 */
export function AnalysisCard() {
  useLocale();
  const status = cast.use((state) => state.status);
  const estimate = cast.use((state) => state.estimate);
  const error = cast.use((state) => state.error);
  const loaded = cast.use((state) => state.loaded);
  if (!loaded || !status) return <Card><Progress value={null} /></Card>;
  const progress = analysisProgress(status);
  let body;
  if (status.state === "queued") body = <Waiting status={status} />;
  else if (castRunning(status)) body = <Running status={status} />;
  else if (status.state === "interrupted" && !status.stale) {
    body = (
      <>
        <Notice tone="info">{t("cast.paused", { i: progress.step, n: progress.steps, calls: count(status.calls ?? 0) })}</Notice>
        <Button variant="primary" block icon="play" data-tf-cast-resume onClick={() => void startAnalysis()}>{t("cast.resume")}</Button>
        <p className="fk-hint">{t("cast.resumeHint")}</p>
      </>
    );
  } else if (status.state === "failed" && !status.stale) {
    body = (
      <ErrorNotice error={errorOf(status)}
        actions={<Button variant="primary" size="sm" icon="refresh" data-tf-cast-resume onClick={() => void startAnalysis()}>{t("cast.resume")}</Button>} />
    );
  } else if (castDone(status)) body = <Summary status={status} />;
  else {
    body = (
      <>
        <div>
          <h2 className="fk-h2">{t("cast.start.title")}</h2>
          <p className="fk-hint">{t("cast.start.body")}</p>
        </div>
        {status.stale && <Notice tone="warn">{t("cast.stale")}</Notice>}
        <StartForm estimate={estimate} again={Boolean(status.stale)} />
      </>
    );
  }
  return (
    <Card data-tf-cast-analysis={status.state}>
      <Stack>
        {body}
        {error && !castRunning(status) ? <ErrorNotice error={error} /> : null}
      </Stack>
    </Card>
  );
}

/** 「作る」の声の欄に出す入口。状態を 1 行で見せる。 */
export function CastEntry() {
  const status = cast.use((state) => state.status);
  const people = cast.use((state) => state.characters);
  const attention = cast.use((state) => state.attention);
  let line = t("cast.entry.none");
  if (status?.state === "queued") line = t("cast.line.waiting", { n: count(status.ahead ?? 0) });
  else if (status && castRunning(status)) { const p = analysisProgress(status); line = t("cast.entry.running", { i: p.step, n: p.steps }); }
  else if (status?.state === "interrupted" || status?.state === "failed") line = t("cast.entry.paused");
  else if (status && castDone(status)) line = t(attention ? "cast.entry.doneAttention" : "cast.entry.done", { people: people.length, n: attention });
  return (
    <div className="tf-entry" data-tf-cast-entry>
      <span><b>{t("cast.title")}</b><small>{line}</small></span>
      <Button size="sm" data-tf-cast-open onClick={() => openCast()}>{t("cast.entry.open")}</Button>
    </div>
  );
}

/** 本の見出しの下に常に出す、話者の要対応の印（エキスパートの入／切に関係なく見える）。 */
function GroupReview() {
  const n = cast.use(s => s.ensembles);
  return n ? <Button size="sm" data-tf-groups onClick={openEnsembles}>{t("cast.groups", { n: count(n) })}</Button> : null;
}

export function CastAttention() {
  const status = cast.use((state) => state.status);
  const attention = cast.use((state) => state.attention);
  if (!castDone(status) || attention <= 0) return null;
  return (
    <Notice tone="warn" actions={<Row wrap><Button size="sm" data-tf-cast-attention onClick={openQueue}>{t("attention.open")}</Button><GroupReview /></Row>}>
      <b>{t("cast.attention.count", { n: count(attention) })}</b>{t("cast.sentenceEnd")} {t("cast.attention.notGate")}
    </Notice>
  );
}
