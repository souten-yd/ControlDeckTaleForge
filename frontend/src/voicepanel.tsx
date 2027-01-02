/** 「声を決める」の中身: ナレーターの声・声の付け方・人物ごとの声・おまかせで作った声。
 *  選ぶのは 1 つずつその場で保存する（声を作り直すのは制作の流れ）。 */
import { useEffect, useState } from "react";
import { Badge, Button, Notice, Row, Stack, TextInput, t } from "@forge/kit";
import { backend, type WorkDetail } from "./api";
import { cv, loadCastVoices, openPicker } from "./cv/state";
import { flow, flowBusy } from "./flow/state";
import { count } from "./format";
import { Narrator } from "./narrator";
import { app, changeNarration, chooseVoice, isRunning } from "./state";
import { AutoCast } from "./tale/autocastcard";

export function useCastCount(work: WorkDetail): { roles: number; cast: number; multi: boolean } {
  const sheet = cv.use((state) => (state.castWorkId === work.id ? state.castVoices : null));
  const roles = sheet?.characters.filter((row) => row.lines > 0) ?? [];
  const castCount = roles.filter((row) => row.cv).length;
  return { roles: roles.length, cast: castCount, multi: work.use_cast ?? (castCount > 0 || !!work.cast_lines) };
}

export function narratorValue(work: WorkDetail, choice: string, preferred: string, fallback: string): string {
  return choice || (!work.voice_pinned && preferred) || work.voice_id || fallback;
}

export function VoicePanel({ work }: { work: WorkDetail }) {
  const voices = app.use((state) => state.voices);
  const choice = app.use((state) => state.voiceChoice);
  const saving = app.use((state) => state.savingVoice);
  const moving = flow.use((state) => flowBusy(state));
  const busy = Boolean(saving) || moving || isRunning(work);
  const preferred = backend().prefs.use((state) => state.narrator_voice_id);
  const value = narratorValue(work, choice, preferred, voices?.default || "");
  const sheet = cv.use((state) => (state.castWorkId === work.id ? state.castVoices : null));
  const roles = sheet?.characters.filter((row) => row.lines > 0) ?? [];
  const { cast: castCount, multi } = useCastCount(work);
  const [filter, setFilter] = useState("");
  const matches = roles.filter((row) => [row.name, ...(row.shared_names ?? [])].some((name) => name.includes(filter.trim())));
  useEffect(() => { void loadCastVoices(work.id); }, [work.id]);
  return (
    <Stack data-tf-voicepanel>
      <Narrator value={value} onChange={(id) => void chooseVoice(id)} disabled={busy} />
      {!value && <Notice tone="info">{t(backend().demo ? "voice.noneDemo" : "voice.noneAuto")}</Notice>}
      {!backend().demo && <div className="tf-modes" role="group" aria-label={t("voice.mode")}>
        {[false, true].map((mode) => (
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
      {multi && !backend().demo && value && !!work.cast_lines && <p className="fk-hint">{t("voice.coverage", { n: work.cast_lines ?? 0, total: work.utterances_total })}</p>}
      {multi && roles.length > 0 && <Stack gap={2}>
        {roles.length > 5 && <TextInput value={filter} aria-label={t("voice.search")} placeholder={t("voice.search")} onChange={(event) => setFilter(event.target.value)} />}
        {matches.slice(0, 5).map((row) => <div key={row.id} className="tf-entry" data-tf-role={row.name}>
          <span><b>{row.name}</b><small>{t("cast.person.lines", { n: count(row.lines) })}　CV　{row.cv?.name || t("script.narrator")}</small>
            {row.shared_names?.length ? <small>{t("voice.shared", { names: row.shared_names.join(t("list.sep")) })}</small> : null}</span>
          <Button size="sm" disabled={busy} onClick={() => openPicker(row, { id: row.id, name: row.name, workId: work.id, seriesId: sheet?.scope.series_id ?? null })}>
            {t(row.cv ? "cv.person.change" : "cv.person.choose")}
          </Button>
        </div>)}
        {matches.length > 5 && <span className="fk-hint">{t("voice.more", { n: matches.length - 5 })}</span>}
      </Stack>}
      <AutoCast workId={work.id} />
      {work.fake_audio && <Row wrap><Badge tone="warn">{t("voice.fake")}</Badge><span className="fk-hint">{t("voice.fakeHint")}</span></Row>}
    </Stack>
  );
}
