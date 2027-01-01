/** おまかせ配役の 1 枚。話者の判定が済んでいて、声の無い主な人物がいるときの、配役の主の操作。
 *  進み・止める・できた声の試聴と差し替え（差し替えは、人物の声を選ぶ既存のシート）。 */
import { useEffect } from "react";
import { Badge, Button, ErrorNotice, LazyAudio, Notice, Progress, t, useLocale } from "@forge/kit";
import { backend } from "../api";
import { cast, castDone } from "../cast/state";
import { cv, loadCastVoices, openPicker } from "../cv/state";
import { autocast, autocastRunning, loadAutocast, startAutocast, stopAutocast } from "./autocast";

export function AutoCast({ workId, primary }: { workId: string; primary?: boolean }) {
  useLocale();
  const ready = cast.use((state) => castDone(state.status));
  const status = autocast.use((state) => (state.workId === workId ? state.status : null));
  const error = autocast.use((state) => state.error);
  const busy = autocast.use((state) => state.busy);
  const sheet = cv.use((state) => (state.castWorkId === workId ? state.castVoices : null));
  const shelf = cv.use((state) => state.list);
  useEffect(() => { if (ready) void loadAutocast(workId); }, [workId, ready]);
  useEffect(() => { if (status?.made.length && !sheet) void loadCastVoices(workId); }, [workId, status?.made.length, sheet]);
  const api = backend();
  if (!api.autocast || !ready || !status) return null;
  const running = autocastRunning(status);
  const stopping = status.state === "stopping";
  if (!running && status.targets <= 0 && !status.made.length && !status.skipped.length && status.state !== "failed" && !error) return null;
  const title = status.phase === "voicing" && status.now ? t("autocast.phase.voicingFor", { name: status.now }) : t(`autocast.phase.${status.phase || "profiling"}`);
  return (
    <div className="tf-autocast" data-tf-autocast={status.state}>
      {running ? (
        <div className="fk-job" data-job-state="running">
          <div className="fk-job-head">
            <span className="fk-job-title">{title}</span>
            <Button size="sm" icon="stop" disabled={stopping || busy} data-tf-autocast-stop onClick={() => void stopAutocast()}>{t(stopping ? "run.stopping" : "run.stop")}</Button>
          </div>
          <Progress value={status.total ? status.done / status.total : null} />
          <p className="fk-hint" role="status">{t("autocast.progress", { done: status.done, total: status.total })}{t("list.dot")}{t(stopping ? "autocast.stoppingHint" : "autocast.continues")}</p>
        </div>
      ) : (
        <>
          {status.state === "failed" && <ErrorNotice error={status.error ?? { code: "autocast_failed" }} />}
          {status.state === "interrupted" && <Notice tone="info">{t("autocast.interrupted")}</Notice>}
          {status.targets > 0 && (
            <div className="tf-autocast-ask">
              <Button variant={primary ? "primary" : "default"} block icon="sparkle" disabled={busy} data-tf-autocast-start onClick={() => void startAutocast()}>
                {t(status.made.length || status.state === "interrupted" || status.state === "failed" ? "autocast.more" : "autocast.start", { n: status.next })}
              </Button>
              <p className="fk-hint">{t("autocast.hint")}{status.targets > status.next ? t("autocast.rest", { n: status.targets - status.next }) : ""}</p>
            </div>
          )}
        </>
      )}
      {error ? <ErrorNotice error={error} /> : null}
      {status.made.length > 0 && <small className="tf-eyebrow tf-eyebrow-plain">{t("autocast.made", { n: status.made.length })}</small>}
      {status.made.length > 0 && (
        <div className="tf-rows" aria-label={t("autocast.made", { n: status.made.length })}>
          {status.made.map((item) => {
            const voice = shelf?.voices.find((one) => one.id === item.cv_id);
            const row = sheet?.characters.find((one) => one.id === item.character_id);
            return (
              <div key={item.character_id} className="tf-cvrow" data-tf-autocast-made={item.name}>
                <div className="tf-rowbtn" data-static="true">
                  <span className="tf-rowbtn-main"><b>{item.name}</b><small>CV　{row?.cv?.name ?? item.cv_name}</small></span>
                  {row && <Button size="sm" disabled={running} onClick={() => openPicker(row, { id: row.id, name: row.name, workId, seriesId: sheet?.scope.series_id ?? null })}>{t("cv.person.change")}</Button>}
                </div>
                {voice?.has_sample && <div className="tf-cvrow-audio"><LazyAudio key={voice.rev} src={api.cv.sampleUrl(voice)} label={t("voice.preview")} /></div>}
              </div>
            );
          })}
        </div>
      )}
      {!running && status.skipped.length > 0 && (
        <ul className="tf-skipped" aria-label={t("autocast.skipped")}>
          <li><small className="tf-eyebrow tf-eyebrow-plain">{t("autocast.skipped")}</small></li>
          {status.skipped.map((item) => (
            <li key={item.character_id}><span>{item.name}</span><Badge tone={item.reason === "voice_failed" ? "danger" : undefined}>{t(`autocast.reason.${["shared_name", "voice_failed", "stopped"].includes(item.reason) ? item.reason : "other"}`)}</Badge></li>
          ))}
        </ul>
      )}
    </div>
  );
}
