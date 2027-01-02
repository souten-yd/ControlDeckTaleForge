import { backend } from "../api";
import {
  Badge, Button, Card, ErrorNotice, ExpertOnly, MenuButton, Notice, Progress, Row, Stack,
  t, useLocale, type MenuItem,
} from "@forge/kit";
import type { AnalysisStatus } from "./api";
import { cast, castDone, openEnsembles, openQueue } from "./state";
import { count } from "../format";
import { app } from "../state";
import { fullRange, redoRange, runActive, runHalted } from "../flow/api";
import { FlowBanner } from "../flow/card";
import { flow, openSheet } from "../flow/state";

function Degraded({ status }: { status: AnalysisStatus }) {
  const d = status.degraded ?? status.summary?.degraded;
  if (!d || !(d.split || d.no_think_resends || d.unjudged || d.too_long)) return null;
  return <Notice tone={d.unjudged ? "warn" : "info"}><span data-tf-cast-degraded>{t("cast.degraded", { split: count(d.split), nothink: count(d.no_think_resends), unjudged: count(d.unjudged) })}</span></Notice>;
}

function Summary({ status }: { status: AnalysisStatus }) {
  const people = cast.use((state) => state.characters);
  const queue = cast.use((state) => state.queue);
  const attention = cast.use((state) => state.attention);
  const kinds = (["unknown", "ensemble", "low_confidence", "neighbor_of_correction"] as const)
    .map((kind) => [kind, queue.filter((line) => line.attention === kind).length] as const).filter(([, n]) => n > 0)
    .map(([kind, n]) => t(`cast.kind.count.${kind}`, { n }));
  const work = app.use((state) => state.work);
  const now = flow.use((state) => state.flow);
  const moving = runActive(now?.run);
  // 調べ直しは、範囲を選ぶシートで（どの段から・どの章を、を選べて、押す前に残る物が分かる）。
  const again = () => { if (work && now) openSheet({ kind: "work", workId: work.id, title: work.title }, redoRange(now, "speakers"), { detail: true }); };
  const items: MenuItem[] = [{ id: "again", label: t("cast.start.again"), icon: "refresh", disabled: moving, onSelect: again }];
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
      {status.stale && <Notice tone="warn" actions={<Button size="sm" disabled={moving} onClick={again}>{t("cast.start.again")}</Button>}>{t("cast.stale")}</Notice>}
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

/** 「人物と声」の上の 1 枚。動いている・止まっている間は道と同じ進みを出し、調べ終わっていれば結果の要約を出す。
 *  調べるのを始める・やり直すのは、制作の流れ（範囲を選ぶシート）。 */
export function AnalysisCard() {
  useLocale();
  const status = cast.use((state) => state.status);
  const error = cast.use((state) => state.error);
  const loaded = cast.use((state) => state.loaded);
  const work = app.use((state) => state.work);
  const now = flow.use((state) => state.flow);
  if (!loaded || !status || !work) return <Card><Progress value={null} /></Card>;
  const held = runActive(now?.run) || runHalted(now?.run);
  return (
    <Card data-tf-cast-analysis={status.state}>
      <Stack>
        <FlowBanner work={work} />
        {castDone(status) ? <Summary status={status} /> : !held && (
          <>
            <div>
              <h2 className="fk-h2">{t("cast.start.title")}</h2>
              <p className="fk-hint">{t("cast.start.body")}</p>
            </div>
            <Button variant="primary" block icon="search" data-tf-cast-start
              onClick={() => openSheet({ kind: "work", workId: work.id, title: work.title }, { ...fullRange(), to: "speakers" })}>{t("cast.start")}</Button>
          </>
        )}
        {error ? <ErrorNotice error={error} /> : null}
      </Stack>
    </Card>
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

/** 工程「だれが話すか」の中の、要対応の直しへの入口。 */
export function CastAttentionActions() {
  const status = cast.use((state) => state.status);
  const attention = cast.use((state) => state.attention);
  if (!castDone(status)) return null;
  if (attention <= 0) return <Row wrap><Badge tone="ok">{t("cast.attention.none")}</Badge></Row>;
  return <Row wrap><Button size="sm" icon="edit" data-tf-cast-fix onClick={openQueue}>{t("cast.attention.open")}</Button><GroupReview /></Row>;
}
