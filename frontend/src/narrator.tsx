import { useEffect, useState } from "react";
import { Button, Field, LazyAudio, Row, Select, Stack, t } from "@forge/kit";
import { backend } from "./api";
import { cv, loadShelves, openStudio } from "./cv/state";
import { app } from "./state";

export function Narrator({ value, onChange, disabled, settings = false }: {
  value: string; onChange: (id: string) => void; disabled?: boolean; settings?: boolean;
}) {
  const api = backend();
  const [compare, setCompare] = useState(false);
  const workId = app.use(s => s.workId);
  const narrator = settings ? "default" : workId;
  const voices = app.use(s => s.voices);
  const shelf = cv.use(s => s.list);
  useEffect(() => { if (!api.demo) void loadShelves(); }, [api]);
  const selected = shelf?.voices.find(v => v.voice_id === value);
  const options = (voices?.voices ?? []).map(v => ({ value: v.id, label: v.name || t("voice.default") }));
  if (!options.some(o => o.value === value)) options.unshift({ value, label: t(value ? "voice.default" : "voice.choose") });
  const label = t(settings ? "settings.voice" : "voice.pick");
  return (
    <Field label={label} hint={settings ? t("settings.voiceHint") : api.demo ? t("voice.trialHint") : undefined}>
      <Stack gap={2}>
        <Select aria-label={label} data-tf-voice options={options} value={value} disabled={disabled || options.length < 2}
          onChange={id => { if (id) onChange(id); }} />
        {!api.demo && !!shelf?.voices.length && <>
          <Button data-tf-compare aria-expanded={compare} disabled={disabled} onClick={() => setCompare(!compare)}>
            {t("voice.compare")}
          </Button>
          {compare && <div className="tf-rows">
            {shelf.voices.map(v => <div key={v.id} className="tf-cvrow" data-tf-narrator={v.name}>
              <button type="button" className="tf-rowbtn" aria-pressed={v.voice_id === value} disabled={disabled}
                onClick={() => { setCompare(false); if (v.voice_id !== value) onChange(v.voice_id); }}>
                <span className="tf-rowbtn-main"><b>{v.name}</b>
                  <small className="tf-clamp">{v.description || v.note || t(`cv.method.${v.method}.short`)}</small>
                </span>
              </button>
              {v.has_sample && <div className="tf-cvrow-audio">
                <LazyAudio key={v.rev} src={api.cv.sampleUrl(v)} label={t("voice.preview")} />
              </div>}
            </div>)}
          </div>}
        </>}
        {!compare && selected?.has_sample && <LazyAudio key={selected.id + selected.rev} src={api.cv.sampleUrl(selected)} label={t("voice.preview")} />}
        <Row wrap>
          {api.speaker?.supported() && <Button icon="play" onClick={() => api.speaker?.preview(value)}>{t("voice.preview")}</Button>}
          {!api.demo && <>
            <Button size="sm" icon="plus" data-tf-design disabled={disabled} onClick={() => void openStudio({ narrator })}>{t("voice.design")}</Button>
            <Button size="sm" disabled={disabled} onClick={() => void openStudio({ narrator, method: "existing" })}>{t("cv.method.existing")}</Button>
          </>}
        </Row>
      </Stack>
    </Field>
  );
}
