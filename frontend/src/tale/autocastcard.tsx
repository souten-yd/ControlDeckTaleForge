/** おまかせ配役の結果の 1 枚。声の無い人物がいれば「おまかせで作る」への入口（頼むのは制作の流れ）、
 *  できた声の試聴と差し替え（差し替えは、人物の声を選ぶ既存のシート）、見送った人物。 */
import { useEffect } from "react";
import { Badge, Button, LazyAudio, t, useLocale } from "@forge/kit";
import { backend } from "../api";
import { cast, castDone } from "../cast/state";
import { cv, loadCastVoices, openPicker } from "../cv/state";
import { fullRange, runActive } from "../flow/api";
import { flow, openSheet } from "../flow/state";
import { app } from "../state";
import { autocast, autocastRunning, loadAutocast } from "./autocast";

export function AutoCast({ workId, primary }: { workId: string; primary?: boolean }) {
  useLocale();
  const ready = cast.use((state) => castDone(state.status));
  const status = autocast.use((state) => (state.workId === workId ? state.status : null));
  const sheet = cv.use((state) => (state.castWorkId === workId ? state.castVoices : null));
  const shelf = cv.use((state) => state.list);
  const moving = flow.use((state) => state.workId === workId && runActive(state.flow?.run));
  const title = app.use((state) => (state.work?.id === workId ? state.work.title : ""));
  useEffect(() => { if (ready) void loadAutocast(workId); }, [workId, ready]);
  useEffect(() => { if (status?.made.length && !sheet) void loadCastVoices(workId); }, [workId, status?.made.length, sheet]);
  const api = backend();
  if (!api.autocast || !ready || !status) return null;
  const running = autocastRunning(status);
  if (!running && status.targets <= 0 && !status.made.length && !status.skipped.length) return null;
  return (
    <div className="tf-autocast" data-tf-autocast={status.state}>
      {!running && status.targets > 0 && (
        <div className="tf-autocast-ask">
          <Button variant={primary ? "primary" : "default"} block icon="sparkle" disabled={moving} data-tf-autocast-start
            onClick={() => openSheet({ kind: "work", workId, title }, { ...fullRange(), from: "voices", to: "voices" })}>
            {t("autocast.start", { n: status.targets })}
          </Button>
          <p className="fk-hint">{t("autocast.hint")}</p>
        </div>
      )}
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
                  {row && <Button size="sm" disabled={running || moving} onClick={() => openPicker(row, { id: row.id, name: row.name, workId, seriesId: sheet?.scope.series_id ?? null })}>{t("cv.person.change")}</Button>}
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
