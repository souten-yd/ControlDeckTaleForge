import { useState } from "react";
import { Badge, Button, Field, Notice, Progress, Row, Sheet, Stack, Tabs, TextInput, t, useLocale } from "@forge/kit";
import { backend, type WorkDetail } from "../api";
import { AnalysisCard } from "./analysis";
import { AutoCast } from "../tale/autocastcard";
import { LinesTab } from "./lines";
import { PeopleTab } from "./people";
import { cast, castDone, castRunning, chooseSeries, closeCast, closeSeries, createSeries, setTab, syncLedger } from "./state";
import { count } from "../format";

/** 「作る」の中の「人物と声」。解析 → 結果（人物・台詞）。別の入口へは飛ばさず、戻るで本へ帰る。 */
export function CastPage({ work }: { work: WorkDetail }) {
  useLocale();
  const status = cast.use((state) => state.status);
  const tab = cast.use((state) => state.tab);
  const people = cast.use((state) => state.characters);
  const lines = status?.summary?.lines ?? 0;
  const ready = castDone(status);
  return (
    <div className="tf-page" data-tf-view="cast">
      <div className="tf-crumb">
        <Button variant="ghost" size="sm" icon="back" data-tf-cast-back onClick={closeCast}>{t("cast.back")}</Button>
        <h2 className="fk-h2 tf-title">{t("cast.title")}<small>{work.title}</small></h2>
      </div>
      {backend().demo && <Notice tone="info">{t("cast.demo")}</Notice>}
      <div className={ready ? undefined : "tf-narrow"}><AnalysisCard /></div>
      {ready && <AutoCast workId={work.id} primary />}
      {ready && (
        <>
          <Tabs label={t("cast.tabs")} value={tab} onChange={setTab}
            tabs={[{ value: "people", label: t("cast.tab.people", { n: count(people.length) }) }, { value: "lines", label: t("cast.tab.lines", { n: count(lines) }) }]} />
          {tab === "people" ? <PeopleTab /> : <LinesTab work={work} />}
        </>
      )}
      {!ready && status && !castRunning(status) && status.state === "none" && <p className="fk-hint tf-narrow">{t("cast.next")}</p>}
    </div>
  );
}

/** シリーズ（複数巻）の台帳。人物・別名・変装・声の方針・直しを次の巻へ持ち越す。 */
export function SeriesSheet() {
  useLocale();
  const series = cast.use((state) => state.series);
  const done = cast.use((state) => castDone(state.status));
  const [title, setTitle] = useState("");
  const [author, setAuthor] = useState("");
  if (!series.open) return null;
  const current = series.list.find((item) => item.id === series.currentId);
  return (
    <Sheet open onClose={closeSeries} title={t("cast.series.title")} footer={<Row justify="end"><Button onClick={closeSeries}>{t("fk.close")}</Button></Row>}>
      <Stack data-tf-series-sheet>
        <p className="fk-hint">{t("cast.series.about")}</p>
        {series.busy && <Progress value={null} />}
        {current ? (
          <>
            <Notice tone="ok" actions={<Button size="sm" disabled={series.busy} onClick={() => void chooseSeries(null)}>{t("cast.series.leave")}</Button>}>{t("cast.series.in", { title: current.title })}</Notice>
            <Field label={t("cast.series.ledger", { n: series.ledger?.length ?? 0 })} hint={t("cast.series.ledgerHint")}>
              <div className="tf-rows">
                {(series.ledger ?? []).map((entry) => (
                  <div key={entry.name} className="tf-rowbtn" data-static="true">
                    <span className="tf-rowbtn-main"><b>{entry.name}</b>
                      <small>{[...entry.aliases, ...entry.personas.map((name) => t("cast.series.persona", { name }))].join(t("list.sep"))}</small></span>
                    <span className="tf-rowbtn-side">
                      {entry.voice_policy !== "identity" && <Badge>{t(`cast.policy.${entry.voice_policy}`)}</Badge>}
                      {entry.corrections > 0 && <span className="fk-hint">{t("cast.series.fixes", { n: entry.corrections })}</span>}
                    </span>
                  </div>
                ))}
                {series.ledger?.length === 0 && <p className="fk-hint">{t("cast.series.ledgerEmpty")}</p>}
              </div>
            </Field>
            <Button disabled={series.busy || !done} data-tf-series-sync onClick={() => void syncLedger()}>{t("cast.series.sync")}</Button>
            <p className="fk-hint">{t(done ? "cast.series.syncHint" : "cast.series.syncLater")}</p>
          </>
        ) : (
          <>
            {series.list.length > 0 && (
              <Field label={t("cast.series.pick")}>
                <div className="tf-rows">
                  {series.list.map((item) => (
                    <button key={item.id} type="button" className="tf-rowbtn" disabled={series.busy} data-tf-series-pick={item.title} onClick={() => void chooseSeries(item.id)}>
                      <span className="tf-rowbtn-main"><b>{item.title}</b>{item.author && <small>{item.author}</small>}</span>
                    </button>
                  ))}
                </div>
              </Field>
            )}
            <Field label={t("cast.series.new")}>
              <Stack gap={2}>
                <TextInput value={title} maxLength={200} placeholder={t("cast.series.newTitle")} aria-label={t("cast.series.newTitle")} data-tf-series-title onChange={(event) => setTitle(event.target.value)} />
                <TextInput value={author} maxLength={200} placeholder={t("cast.series.newAuthor")} aria-label={t("cast.series.newAuthor")} onChange={(event) => setAuthor(event.target.value)} />
                <Button disabled={series.busy || !title.trim()} data-tf-series-create onClick={() => { void createSeries(title, author); setTitle(""); setAuthor(""); }}>{t("cast.series.create")}</Button>
              </Stack>
            </Field>
          </>
        )}
      </Stack>
    </Sheet>
  );
}
