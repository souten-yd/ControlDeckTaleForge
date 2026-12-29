import { useEffect, useRef, useState } from "react";
import {
  Badge, Button, Card, Checkbox, Chips, ErrorNotice, ExpertHint, ExpertOnly, Field, LazyAudio, Notice, Progress, Row, Section, Select, Stack,
  TextArea, TextInput, t, useLocale,
} from "@forge/kit";
import { backend } from "../api";
import type { CvMethod, Draft, Reference, RightsBasis, Shelf } from "./api";
import { canRecord, micErrorText, startRecording, type Recording } from "./record";
import { count as countText } from "../format";
import { cancelDraft, closeStudio, cv, discardDraft, loadSonicVoices, saveDraft, startDraft } from "./state";

const METHODS: CvMethod[] = ["description", "reference", "existing"];
const BASES: RightsBasis[] = ["own_voice", "licensed", "synthetic"];
type Gender = "female" | "male";
const GENDER_WORD: Record<Gender, string> = { female: "女性", male: "男性" };
/** 説明文の最初の一文は「30歳の女性。」の形（SonicForge が性別の食い違いをここで確かめる）。 */
const HEAD = /^(\d{1,3})歳の(女性|男性)。\s*/;

function splitCaption(text: string): { age: string; gender: Gender | ""; rest: string } {
  const hit = HEAD.exec(text);
  if (!hit) return { age: "", gender: "", rest: text };
  return { age: hit[1], gender: hit[2] === "男性" ? "male" : "female", rest: text.slice(hit[0].length) };
}

/** 参照音声: 権利の確認 → 選ぶ／録る → 預ける。確認が済むまで、選ぶ・録るは押せない。 */
function ReferenceInput({ value, onChange }: { value: Reference | null; onChange: (value: Reference | null) => void }) {
  const [basis, setBasis] = useState<RightsBasis | "">("");
  const [agreed, setAgreed] = useState(false);
  const [wanted, setWanted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [recording, setRecording] = useState<Recording | null>(null);
  const [seconds, setSeconds] = useState(0);
  const [localUrl, setLocalUrl] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const limits = cv.use((state) => state.caps?.limits.reference_seconds) ?? [2, 60];
  const allowed = Boolean(basis) && agreed;
  const host = backend().host;

  useEffect(() => () => { if (localUrl) URL.revokeObjectURL(localUrl); }, [localUrl]);
  useEffect(() => {
    if (!recording) return undefined;
    const started = Date.now();
    const tick = setInterval(() => {
      const now = Math.floor((Date.now() - started) / 1000);
      setSeconds(now);
      if (now >= limits[1]) void stop();   // 上限で止める（長すぎる音声は受け取れない）
    }, 250);
    return () => clearInterval(tick);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recording]);

  const guard = (run: () => void) => { if (allowed) run(); else setWanted(true); };
  const send = async (blob: Blob) => {
    if (!basis) return;
    setBusy(true); setError(null);
    try {
      const saved = await backend().cv.putReference(blob, basis);
      setLocalUrl(URL.createObjectURL(blob));
      onChange(saved);
    } catch (failure) { setError(failure); onChange(null); }
    setBusy(false);
  };
  const record = async () => {
    setError(null); setSeconds(0);
    try { setRecording(await startRecording(host)); }
    catch (failure) { setError(micErrorText(failure)); }
  };
  async function stop() {
    const current = recording;
    setRecording(null);
    const blob = await current?.stop();
    if (blob) await send(blob); else if (current) setError(t("cv.ref.empty"));
  }
  const reset = () => { onChange(null); setLocalUrl(""); setError(null); };

  return (
    <Stack data-tf-cv-reference>
      <Field label={t("cv.rights.title")} hint={t("cv.rights.hint")}>
        <Stack gap={2}>
          <Chips label={t("cv.rights.title")} value={basis} disabled={Boolean(value) || busy || Boolean(recording)}
            choices={BASES.map((item) => ({ value: item, label: t(`cv.rights.${item}`) }))} onChange={(next) => { setBasis(next as RightsBasis); setWanted(false); }} />
          <div className="tf-rights" data-wanted={wanted && !allowed ? "true" : undefined} data-tf-cv-rights>
            <Checkbox checked={agreed} disabled={Boolean(value) || busy || Boolean(recording)} onChange={(checked) => { setAgreed(checked); setWanted(false); }}>{t("cv.rights.confirm")}</Checkbox>
          </div>
          {wanted && !allowed && <p className="fk-hint" role="alert">{t("cv.rights.needed")}</p>}
        </Stack>
      </Field>
      {value ? (
        <div className="tf-entry" data-tf-cv-reference-ready>
          <span><b>{t("cv.ref.ready", { sec: value.seconds.toFixed(1) })}</b><small>{t(`cv.rights.${value.rights_basis}`)}</small>
            {localUrl && <audio className="tf-audio" controls preload="none" src={localUrl} />}</span>
          <Button size="sm" onClick={reset}>{t("cv.ref.again")}</Button>
        </div>
      ) : (
        <Field label={t("cv.ref.title")} hint={t("cv.ref.hint", { min: limits[0], max: limits[1] })}>
          <Stack gap={2}>
            <input ref={input} type="file" hidden accept="audio/*,.wav,.mp3,.m4a,.flac,.ogg,.webm" data-tf-cv-file
              onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ""; if (file) void send(file); }} />
            <Row wrap>
              {canRecord(host) && (recording
                ? <Button variant="danger" icon="stop" data-tf-cv-record-stop onClick={() => void stop()}>{t("cv.ref.recordStop", { sec: seconds })}</Button>
                : <Button icon="mic" disabled={busy} aria-disabled={!allowed} data-tf-cv-record onClick={() => guard(() => void record())}>{t("cv.ref.record")}</Button>)}
              <Button icon="folder" disabled={busy || Boolean(recording)} aria-disabled={!allowed} data-tf-cv-pick onClick={() => guard(() => input.current?.click())}>{t("cv.ref.pick")}</Button>
            </Row>
            {recording && <p className="fk-hint" aria-live="polite">{t("cv.ref.recording")}</p>}
            {busy && <Progress value={null} />}
            {!canRecord(host) && <p className="fk-hint">{t("cv.ref.recordUnsupported")}</p>}
          </Stack>
        </Field>
      )}
      {typeof error === "string" ? <Notice tone="danger">{error}</Notice> : <ErrorNotice error={error} />}
    </Stack>
  );
}

function Candidates({ draft, pick, onPick }: { draft: Draft; pick: number; onPick: (index: number) => void }) {
  const api = backend().cv;
  return (
    <div className="tf-modes" role="radiogroup" aria-label={t("cv.cand.title")} data-tf-cv-candidates>
      {draft.candidates.map((cand) => {
        const on = cand.index === pick;
        return (
          <div key={cand.index} className="tf-mode tf-pick tf-cand" role="radio" aria-checked={on} tabIndex={0} data-tf-cv-candidate={cand.index}
            onClick={() => onPick(cand.index)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onPick(cand.index); } }}>
            <span className="tf-radio" data-on={on ? "true" : undefined} />
            <span>
              <span className="tf-cand-name">{draft.candidates.length > 1 ? t("cv.cand.n", { n: cand.index }) : t("cv.cand.one")}
                {cand.recommended && draft.candidates.length > 1 && <Badge tone="accent">{t("cv.cand.recommended")}</Badge>}</span>
              <small>{t("cv.cand.seconds", { sec: cand.seconds.toFixed(1) })}{cand.issues.length > 0 ? t("list.dot") + t("cv.cand.issues", { n: cand.issues.length }) : ""}</small>
            </span>
            <div className="tf-cand-audio" onClick={(event) => event.stopPropagation()}>
              <LazyAudio src={api.candidateUrl(draft.id, cand.index)} label={t("cv.listen")} />
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** CV スタジオ: 作り方を選ぶ → 候補を聞く → 名前と棚を決めて保存。主の操作は状態で 1 つ。 */
export function CvStudio() {
  useLocale();
  const studio = cv.use((state) => state.studio);
  const caps = cv.use((state) => state.caps);
  const list = cv.use((state) => state.list);
  const seed = splitCaption(studio.seedDescription);
  const [method, setMethod] = useState<CvMethod>(studio.method);
  const [age, setAge] = useState(seed.age);
  const [gender, setGender] = useState<Gender | "">(seed.gender);
  const [text, setText] = useState(seed.rest);
  const [sample, setSample] = useState(studio.seedSample && studio.seedSample !== caps?.default_sample_text ? studio.seedSample : "");
  const [count, setCount] = useState(3);
  const [variation, setVariation] = useState(studio.draft?.input.variation ?? 0);
  const [reference, setReference] = useState<Reference | null>(null);
  const [base, setBase] = useState("");
  const [pick, setPick] = useState(0);
  const [name, setName] = useState(studio.replace?.name ?? (studio.seedName || studio.forPerson?.name) ?? "");
  const advice = cv.use(s => s.castVoices?.characters.find(row => row.id === studio.forPerson?.id)?.direction);
  const personLines = cv.use((state) => state.castVoices?.characters.find((row) => row.id === state.studio.forPerson?.id)?.lines);
  const series = list?.series ?? [];
  const homeSeries = studio.replace?.series_id ?? studio.forPerson?.seriesId ?? "";
  const [shelf, setShelf] = useState<Shelf>(studio.replace?.shelf ?? (homeSeries ? "series" : "library"));
  const [seriesId, setSeriesId] = useState(homeSeries);
  const [note, setNote] = useState(studio.replace?.note ?? "");
  const draft = studio.draft;
  // ready ＝ 選ぶのを待っている。saving ＝ 選んだ後、サーバーが登録（と配役）を進めている。
  const profile = draft?.profile;
  const suggestedAge = profile?.age ?? profile?.casting?.age;
  const suggestedGender = profile?.gender ?? profile?.casting?.gender;
  const saving = studio.saving || draft?.state === "saving";
  const ready = draft?.state === "ready" || draft?.state === "saving";
  const running = draft?.state === "running" || studio.starting;

  useEffect(() => { if (method === "existing" && studio.sonic === null) void loadSonicVoices(); }, [method, studio.sonic]);
  useEffect(() => {
    if (ready && draft) setPick(draft.candidates.find((cand) => cand.recommended)?.index ?? draft.candidates[0]?.index ?? 0);
  }, [ready, draft?.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (shelf === "series" && !seriesId && series[0]) setSeriesId(series[0].id); }, [shelf, seriesId, series]);

  const way = (id: CvMethod) => caps?.methods[id];
  const ageOk = /^\d{1,3}$/.test(age) && Number(age) >= 3 && Number(age) <= 110;
  const caption = gender && ageOk ? `${age}歳の${GENDER_WORD[gender]}。${text.trim()}` : "";
  const can = method === "description" ? gender !== "" && ageOk && text.trim().length > 0 : method === "reference" ? Boolean(reference) : Boolean(base);
  const make = (nextVariation = variation) => {
    const common = { name: name.trim() || undefined, sample_text: sample.trim() || undefined };
    if (method === "description") void startDraft({ method, description: caption, candidates: count, variation: nextVariation, ...common });
    else if (method === "reference" && reference) void startDraft({ method, upload_id: reference.upload_id, rights_confirmed: true, ...common });
    else if (method === "existing") void startDraft({ method, base_voice_id: base, ...common });
  };
  const again = () => { setVariation(variation + 1); make(variation + 1); };
  const changeMethod = (next: CvMethod) => { if (!running) setMethod(next); };
  const save = () => void saveDraft({ name: name.trim(), shelf, series_id: shelf === "series" ? seriesId : null, candidate: pick, note: note.trim() });
  const canSave = ready && name.trim().length > 0 && (shelf === "library" || Boolean(seriesId)) && !saving;
  const phase = draft?.progress?.phase ?? "starting";
  const value = draft?.progress && draft.progress.total > 0 && phase === "receiving" ? draft.progress.done / draft.progress.total : null;
  const blocked = way(method) && !way(method)!.available;

  return (
    <div className="tf-page tf-narrow" data-tf-view="cv-studio">
      <div className="tf-crumb">
        <Button variant="ghost" size="sm" icon="back" data-tf-cv-back onClick={closeStudio}>{t("fk.back")}</Button>
        <h2 className="fk-h2 tf-title">{t("cv.studio.title")}
          {studio.replace ? <small>{t("cv.studio.replacing", { name: studio.replace.name })}</small>
            : studio.forPerson ? <small>{t("cv.studio.for", { name: studio.forPerson.name })}</small> : null}</h2>
      </div>
      {caps?.fake && <Notice tone="info">{t(backend().demo ? "cv.demo" : "cv.fake")}</Notice>}

      <Section title={t("cv.make.title")}>
        <Card>
          <Stack>
            <Field label={t("cv.method.title")}>
              <Chips label={t("cv.method.title")} value={method} disabled={running}
                choices={METHODS.map((id) => ({ value: id, label: t(`cv.method.${id}`), icon: id === "description" ? "edit" : id === "reference" ? "mic" : "voice" }))} onChange={changeMethod} />
            </Field>
            {blocked && <Notice tone="warn">{t(`cv.blocked.${way(method)!.reason ?? "not_configured"}`)}</Notice>}

            {method === "description" && !blocked && (
              <>
                {studio.forPerson && !backend().demo && !running && !ready && (
                  <div className="tf-cv-profile">
                    {profile ? <>
                      <small>MISTRAL 5 NANO　·　{t("cv.profile.count", { n: profile.quotes })}</small>
                      <p>{profile.caption}</p>
                      <Row wrap>
                        {(["age", "gender"] as const).map(key => {
                          const source = key === "age" ? profile.age_source : profile.gender_source;
                          const label = key === "age" ? (suggestedAge && t("cv.profile.age", { n: suggestedAge }))
                            : (suggestedGender && t(suggestedGender === "female" ? "cv.desc.female" : "cv.desc.male"));
                          return <div key={key}>
                            <b>{label || t("cv.profile.unknown", { field: t(key === "age" ? "cv.desc.age" : "cv.desc.gender") })}</b>
                            <small>{source ? t("cv.profile.source", { chapter: source.chapter, quote: source.quote })
                              : t(label ? "cv.profile.creative" : "cv.profile.manual")}</small>
                          </div>;
                        })}
                      </Row>
                      <p className="fk-hint">{t(profile.casting ? "cv.profile.reviewCast" : "cv.profile.review")}</p>
                      <Row wrap>
                        <Button data-tf-profile-apply onClick={() => {
                          if (suggestedAge) setAge(String(suggestedAge));
                          if (suggestedGender) setGender(suggestedGender);
                          setText(profile.caption);
                        }}>{t("cv.profile.apply")}</Button>
                        <Button variant="ghost" size="sm" onClick={() => void discardDraft()}>{t("cv.profile.discard")}</Button>
                      </Row>
                    </> : <>
                      <Button block data-tf-profile-start onClick={() => void startDraft({ method: "description", suggest: true, name: name.trim() })}>{t("cv.profile.start")}</Button>
                      <p className="fk-hint">{t("cv.profile.hint")}</p>
                    </>}
                  </div>
                )}
                {studio.forPerson && advice && !profile && !ready && <p className="fk-hint">{t("cv.direction", { n: advice.quotes })}</p>}
                <div className="tf-pair">
                  <Field label={t("cv.desc.gender")}>
                    <Chips label={t("cv.desc.gender")} value={gender} disabled={running}
                      choices={[{ value: "female", label: t("cv.desc.female") }, { value: "male", label: t("cv.desc.male") }]} onChange={(next) => setGender(next as Gender)} />
                  </Field>
                  <Field label={t("cv.desc.age")} htmlFor="tf-cv-age">
                    <div className="tf-age">
                      <TextInput id="tf-cv-age" inputMode="numeric" maxLength={3} value={age} disabled={running} data-tf-cv-age
                        placeholder="3–110" aria-invalid={!!age && !ageOk} onChange={(event) => setAge(event.target.value.replace(/[^\d]/g, ""))} />
                    </div>
                  </Field>
                </div>
                <Field label={t("cv.desc.text")} hint={t("cv.desc.hint")} htmlFor="tf-cv-text">
                  <TextArea id="tf-cv-text" rows={3} maxLength={900} value={text} disabled={running} placeholder={t("cv.desc.placeholder")} data-tf-cv-text
                    onChange={(event) => setText(event.target.value)} />
                </Field>
              </>
            )}
            {method === "reference" && !blocked && <ReferenceInput value={reference} onChange={setReference} />}
            {method === "existing" && !blocked && (
              <Field label={t("cv.existing.title")} hint={t("cv.existing.hint")}>
                {studio.sonic === null ? <Progress value={null} />
                  : studio.sonicError ? <ErrorNotice error={studio.sonicError} actions={<Button size="sm" onClick={() => void loadSonicVoices()}>{t("fk.retry")}</Button>} />
                  : studio.sonic.length === 0 ? <p className="fk-hint">{t("cv.existing.none")}</p>
                  : (
                    <div className="tf-rows tf-scroll" role="listbox" aria-label={t("cv.existing.title")}>
                      {studio.sonic.map((item) => (
                        <button key={item.voice_id} type="button" role="option" aria-selected={base === item.voice_id} aria-pressed={base === item.voice_id} className="tf-rowbtn"
                          disabled={!item.available || running} data-tf-cv-sonic={item.name} onClick={() => { setBase(item.voice_id); if (!studio.forPerson && !studio.replace) setName(item.name); }}>
                          <span className="tf-rowbtn-main"><b>{item.name || t("cv.existing.unnamed")}</b>{item.description && <small className="tf-clamp">{item.description}</small>}</span>
                          <span className="tf-rowbtn-side">
                            {item.on_shelf && <Badge>{t("cv.existing.onShelf")}</Badge>}
                            {!item.available && <Badge tone="warn">{t("cv.existing.unavailable")}</Badge>}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
              </Field>
            )}

            {!blocked && <ExpertHint items={[t("cv.expert.sample"), ...(method === "description" ? [t("cv.expert.count")] : [])]} />}
            {!blocked && (
              <ExpertOnly>
                <Field label={t("cv.expert.sample")} hint={t("cv.expert.sampleHint")}>
                  <TextArea rows={2} maxLength={400} value={sample} disabled={running} placeholder={caps?.default_sample_text ?? ""} onChange={(event) => setSample(event.target.value)} />
                </Field>
                {method === "description" && (
                  <Field label={t("cv.expert.count")}>
                    <Chips label={t("cv.expert.count")} value={count} disabled={running} choices={[1, 2, 3, 4, 6].map((n) => ({ value: n, label: String(n) }))} onChange={setCount} />
                  </Field>
                )}
              </ExpertOnly>
            )}

            <ErrorNotice error={studio.error} />
            {draft?.state === "failed" && <ErrorNotice error={{ code: draft.error?.code ?? "voice_failed" }} />}
            {draft?.state === "canceled" && <Notice tone="info">{t("cv.run.canceled")}</Notice>}
            {running ? (
              <div className="tf-pending" data-tf-cv-running>
                <p className="tf-text"><b>{t(`cv.phase.${["profiling", "designing", "receiving", "cloning", "previewing"].includes(phase) ? phase : "starting"}`)}</b></p>
                <Progress value={value} />
                <p className="fk-hint">{t("cv.run.hint")} {t("cv.run.leave")}</p>
                <Row justify="end"><Button data-tf-cv-cancel disabled={studio.starting} onClick={() => void cancelDraft()}>{t("cv.run.cancel")}</Button></Row>
              </div>
            ) : !blocked && !ready && (
              <>{method === "description" && (!gender || !ageOk) && <p className="fk-hint">{t("cv.profile.required")}</p>}
              <Button variant="primary" block disabled={!can} data-tf-cv-make onClick={() => make()}>{t(`cv.make.${method}`)}</Button></>
            )}
          </Stack>
        </Card>
      </Section>

      {ready && draft && (
        <Section title={t("cv.cand.title")} hint={t(draft.candidates.length > 1 ? "cv.cand.hint" : "cv.cand.hintOne")}>
          <Card>
            <Stack>
              <Candidates draft={draft} pick={pick} onPick={setPick} />
              <Row wrap>
                {method === "description" && <Button size="sm" icon="refresh" disabled={saving} data-tf-cv-again onClick={again}>{t("cv.cand.again")}</Button>}
                <Button size="sm" variant="ghost" icon="trash" disabled={saving} data-tf-cv-discard onClick={() => void discardDraft()}>{t("cv.cand.discard")}</Button>
              </Row>
              <p className="fk-hint">{t(method === "description" ? "cv.cand.againHint" : "cv.cand.editHint")} {t("cv.cand.kept")}</p>
            </Stack>
          </Card>
        </Section>
      )}

      {ready && (
        <Section title={t(studio.replace ? "cv.save.titleReplace" : "cv.save.title")}>
          <Card>
            <Stack data-tf-cv-save-form>
              {studio.replace ? <p className="tf-text">{t("cv.save.replaceBody", { name: studio.replace.name, n: studio.replace.used_by })}</p> : (
                <>
                  <Field label={t("cv.save.name")} htmlFor="tf-cv-name">
                    <TextInput id="tf-cv-name" value={name} maxLength={120} placeholder={t("cv.save.namePlaceholder")} data-tf-cv-name onChange={(event) => setName(event.target.value)} />
                  </Field>
                  <Field label={t("cv.save.shelf")} hint={t(shelf === "library" ? "cv.shelf.libraryHint" : "cv.shelf.seriesHint")}>
                    <Stack gap={2}>
                      <Chips label={t("cv.save.shelf")} value={shelf}
                        choices={[{ value: "series", label: t("cv.shelf.series"), disabled: series.length === 0 }, { value: "library", label: t("cv.shelf.library") }]} onChange={(next) => setShelf(next as Shelf)} />
                      {shelf === "series" && series.length > 0 && (
                        <Select aria-label={t("cv.shelf.pickSeries")} data-tf-cv-series value={seriesId} onChange={setSeriesId} options={series.map((item) => ({ value: item.id, label: item.title }))} />
                      )}
                      {series.length === 0 && <p className="fk-hint">{t("cv.shelf.noSeries")}</p>}
                    </Stack>
                  </Field>
                  <ExpertHint items={[t("cv.save.note")]} />
                  <ExpertOnly>
                    <Field label={t("cv.save.note")}><TextInput value={note} maxLength={400} onChange={(event) => setNote(event.target.value)} /></Field>
                  </ExpertOnly>
                </>
              )}
              {studio.forPerson && !studio.replace && personLines !== undefined && personLines > 0 && (
                <p className="fk-hint" data-tf-cv-assign-hint>{t("cv.save.assignHint", { name: studio.forPerson.name, n: countText(personLines) })}</p>
              )}
              {draft?.state === "ready" && draft.error && <ErrorNotice error={{ code: draft.error.code === "interrupted" ? "save_interrupted" : draft.error.code }} />}
              {saving && <div className="tf-pending" data-tf-cv-saving><p className="tf-text"><b>{t("cv.save.saving")}</b></p><Progress value={null} /><p className="fk-hint">{t("cv.run.leave")}</p></div>}
              <Button variant="primary" block disabled={!canSave} data-tf-cv-save onClick={save}>
                {t(studio.narrator ? (studio.narrator === "default" ? "cv.save.default" : "cv.save.narrator") : studio.replace ? "cv.save.replace" : studio.forPerson ? "cv.save.andAssign" : "cv.save.do", { name: studio.forPerson?.name ?? "" })}
              </Button>
            </Stack>
          </Card>
        </Section>
      )}
    </div>
  );
}
