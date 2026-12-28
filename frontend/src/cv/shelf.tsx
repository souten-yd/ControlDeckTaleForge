import { useEffect, useState } from "react";
import {
  Badge, Button, Chips, EmptyState, ErrorNotice, ExpertHint, ExpertOnly, Facts, Field, Icon, LazyAudio, Notice, Progress, Row, Section, Select, Sheet,
  Stack, TextInput, describeError, t, useLocale,
} from "@forge/kit";
import { backend } from "../api";
import { count, formatRest } from "../format";
import type { CastRow, Cv, Shelf } from "./api";
import {
  applyAssign, cancelAssign, closeDetail, closePicker, cv, deleteCv, loadCastVoices, loadShelves, openDetail, openPicker, openStudio, previewAssign,
  updateCv, type ForPerson,
} from "./state";

const sub = (item: Cv): string =>
  [t(`cv.method.${item.method}.short`), item.used_by > 0 ? t("cv.row.used", { n: item.used_by }) : ""].filter(Boolean).join(t("list.dot"));

function CvRow({ item, selected, onSelect }: { item: Cv; selected?: boolean; onSelect: () => void }) {
  return (
    <div className="tf-cvrow" data-tf-cv-row={item.name}>
      <button type="button" className="tf-rowbtn" aria-pressed={selected} onClick={onSelect}>
        <span className="tf-rowbtn-main"><b>{item.name}</b><small>{sub(item)}</small></span>
        {item.fake && <span className="tf-rowbtn-side"><Badge tone="warn">{t("cv.badge.fake")}</Badge></span>}
      </button>
      {item.has_sample && <div className="tf-cvrow-audio"><LazyAudio src={backend().cv.sampleUrl(item)} label={t("cv.listen")} /></div>}
    </div>
  );
}

/** 棚: ライブラリ（どのシリーズでも使う声）と、シリーズごとの声。 */
export function ShelfView() {
  useLocale();
  const list = cv.use((state) => state.list);
  const error = cv.use((state) => state.loadError);
  useEffect(() => { void loadShelves(); }, []);
  if (error && !list) return <ErrorNotice error={error} actions={<Button size="sm" onClick={() => void loadShelves()}>{t("fk.retry")}</Button>} />;
  if (!list) return <p className="fk-hint">{t("fk.loading")}</p>;
  const make = <Button variant="primary" icon="plus" data-tf-cv-new onClick={() => void openStudio()}>{t("cv.new")}</Button>;
  if (list.voices.length === 0) return <EmptyState action={make}>{t("cv.empty")}</EmptyState>;
  const library = list.voices.filter((item) => item.shelf === "library");
  const groups = list.series.map((series) => ({ series, voices: list.voices.filter((item) => item.shelf === "series" && item.series_id === series.id) })).filter((group) => group.voices.length > 0);
  const rows = (voices: Cv[]) => <div className="tf-rows">{voices.map((item) => <CvRow key={item.id} item={item} onSelect={() => openDetail(item.id)} />)}</div>;
  return (
    <Stack data-tf-cv-shelf>
      <Row justify="between" wrap><p className="fk-hint tf-grow">{t("cv.shelf.about")}</p>{make}</Row>
      {groups.map((group) => (
        <Section key={group.series.id} title={t("cv.shelf.seriesTitle", { title: group.series.title })} hint={t("cv.count", { n: group.voices.length })}>{rows(group.voices)}</Section>
      ))}
      <Section title={t("cv.shelf.libraryTitle")} hint={library.length ? t("cv.count", { n: library.length }) : undefined}>
        {library.length ? rows(library) : <p className="fk-hint">{t("cv.shelf.libraryEmpty")}</p>}
      </Section>
    </Stack>
  );
}

/** 声 1 つ: 聞く・名前と棚を変える・作り直す・消す。 */
export function CvSheet() {
  useLocale();
  const id = cv.use((state) => state.detailId);
  const list = cv.use((state) => state.list);
  const item = list?.voices.find((voice) => voice.id === id);
  const [name, setName] = useState("");
  const [line, setLine] = useState("");
  const [heard, setHeard] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { setName(item?.name ?? ""); setLine(""); setHeard(""); setError(""); }, [item?.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!item || !list) return null;
  const move = (shelf: Shelf, seriesId?: string) => void updateCv(item.id, { shelf, series_id: shelf === "series" ? seriesId ?? item.series_id ?? list.series[0]?.id ?? null : null });
  const speak = async () => {
    setBusy(true); setError("");
    try {
      // 読むのはサーバー。ここは状態を読んで待つだけ（シートを閉じても、音はできあがる）。
      let state = await backend().cv.preview(item.id, line.trim());
      while (state.state === "running") {
        await new Promise((resolve) => setTimeout(resolve, 800));
        state = await backend().cv.previewState(item.id);
      }
      if (state.state === "ready") setHeard(backend().cv.previewUrl(item.id));
      else setError(describeError(state.error ?? { code: "preview_failed" }));
    } catch (failure) { setError(describeError(failure)); }
    setBusy(false);
  };
  return (
    <Sheet open onClose={closeDetail} title={t("cv.detail.title")} footer={<Row justify="end"><Button onClick={closeDetail}>{t("fk.close")}</Button></Row>}>
      <Stack data-tf-cv-detail={item.name}>
        {item.fake && <Notice tone="info">{t("cv.fake")}</Notice>}
        <Field label={t("cv.save.name")}>
          <Row>
            <TextInput value={name} maxLength={120} data-tf-cv-rename onChange={(event) => setName(event.target.value)} />
            <Button disabled={!name.trim() || name.trim() === item.name} onClick={() => void updateCv(item.id, { name: name.trim() })}>{t("fk.save")}</Button>
          </Row>
        </Field>
        {item.has_sample && <Field label={t("cv.detail.sample")} hint={item.sample_text}><LazyAudio src={backend().cv.sampleUrl(item)} label={t("cv.listen")} /></Field>}
        <Field label={t("cv.detail.try")} hint={t("cv.detail.tryHint")}>
          <Stack gap={2}>
            <Row>
              <TextInput value={line} maxLength={200} placeholder={t("cv.detail.tryPlaceholder")} data-tf-cv-line onChange={(event) => setLine(event.target.value)} />
              <Button icon="play" disabled={!line.trim() || busy} data-tf-cv-speak onClick={() => void speak()}>{t("cv.detail.tryDo")}</Button>
            </Row>
            {busy && <Progress value={null} />}
            {heard && !busy && <audio className="tf-audio" controls autoPlay src={heard} />}
            {error && <Notice tone="danger">{error}</Notice>}
          </Stack>
        </Field>
        <Field label={t("cv.save.shelf")} hint={t(item.shelf === "library" ? "cv.shelf.libraryHint" : "cv.shelf.seriesHint")}>
          <Stack gap={2}>
            <Chips label={t("cv.save.shelf")} value={item.shelf}
              choices={[{ value: "series", label: t("cv.shelf.series"), disabled: list.series.length === 0 }, { value: "library", label: t("cv.shelf.library") }]} onChange={(next) => move(next as Shelf)} />
            {item.shelf === "series" && <Select aria-label={t("cv.shelf.pickSeries")} value={item.series_id ?? ""} onChange={(seriesId) => move("series", seriesId)} options={list.series.map((series) => ({ value: series.id, label: series.title }))} />}
          </Stack>
        </Field>
        <p className="fk-hint">{item.used_by > 0 ? t("cv.detail.used", { n: item.used_by }) : t("cv.detail.unused")}</p>
        <Row wrap>
          <Button icon="refresh" data-tf-cv-remake onClick={() => void openStudio({ replace: item, method: item.method === "description" ? "description" : item.method })}>{t("cv.detail.remake")}</Button>
          <Button variant="danger" icon="trash" data-tf-cv-delete onClick={() => void deleteCv(item)}>{t("fk.delete")}</Button>
        </Row>
        <ExpertHint items={[t("cv.detail.facts")]} />
        <ExpertOnly>
          <Facts items={[
            [t("cv.fact.method"), t(`cv.method.${item.method}`)],
            ...(item.description ? [[t("cv.fact.description"), item.description] as [string, string]] : []),
            [t("cv.fact.rights"), t(`cv.basis.${item.rights_basis}`)],
            [t("cv.fact.voice"), `${item.voice_id} (rev ${item.rev})`],
            ...(item.note ? [[t("cv.save.note"), item.note] as [string, string]] : []),
          ]} />
        </ExpertOnly>
      </Stack>
    </Sheet>
  );
}

/* ── 人物の声（「人物と声」の人物の行から） ─────────────────────────────── */

/** 人物の行に出す、声の名前（決まっていれば）。 */
export function VoiceTag({ personId }: { personId: string }) {
  const row = cv.use((state) => state.castVoices?.characters.find((item) => item.id === personId));
  if (!row?.cv) return null;
  return <span className="tf-voice" data-tf-cv-tag={row.cv.name}><Icon name="voice" />{row.cv.name}</span>;
}

/** 人物の詳細に出す「声」の欄。選ぶ・変えるの入口。 */
export function VoiceField({ workId, personId }: { workId: string; personId: string }) {
  const row = cv.use((state) => state.castVoices?.characters.find((item) => item.id === personId));
  const loaded = cv.use((state) => state.castWorkId === workId && state.castVoices !== null);
  const list = cv.use((state) => state.list);
  const seriesId = cv.use((state) => state.castVoices?.scope.series_id ?? null);
  useEffect(() => { if (!loaded) void loadCastVoices(workId); }, [workId, loaded]);
  useEffect(() => { if (!list) void loadShelves(); }, [list]);
  if (!row) return null;
  const saved = row.cv ? list?.voices.find((item) => item.id === row.cv!.id) : undefined;
  const forPerson: ForPerson = { workId, id: row.id, name: row.name, seriesId };
  return (
    <Field label={t("cv.person.title")} hint={row.cv ? t(row.via === "series" ? "cv.person.viaSeries" : "cv.person.viaWork") : t("cv.person.noneHint")}>
      {row.shared_names?.length ? <Notice tone="warn">{t("voice.shared", { names: row.shared_names.join(t("list.sep")) })}</Notice> : null}
      <div className="tf-entry" data-tf-cv-person={row.name}>
        <span><b>{row.cv ? row.cv.name : t("cv.person.none")}</b>
          {saved?.has_sample && <span className="tf-cvrow-audio"><LazyAudio src={backend().cv.sampleUrl(saved)} label={t("cv.listen")} /></span>}</span>
        <Button size="sm" variant={row.cv ? "default" : "primary"} data-tf-cv-choose onClick={() => openPicker(row, forPerson)}>{t(row.cv ? "cv.person.change" : "cv.person.choose")}</Button>
      </div>
    </Field>
  );
}

/** 声を選ぶシート。このシリーズの棚 → ライブラリの順。選ぶ → 読み直しの量を見る → 決める。 */
export function CvPicker() {
  useLocale();
  const picker = cv.use((state) => state.picker);
  const list = cv.use((state) => state.list);
  const scope = cv.use((state) => state.castVoices?.scope);
  const forPerson = cv.use((state) => state.pickerFor);
  const [all, setAll] = useState(false);
  if (!picker) return null;
  const person: CastRow = picker.person;
  const voices = list?.voices ?? [];
  const mine = voices.filter((item) => item.shelf === "series" && item.series_id === scope?.series_id && scope?.series_id);
  const library = voices.filter((item) => item.shelf === "library");
  const others = voices.filter((item) => item.shelf === "series" && item.series_id !== scope?.series_id);
  const pending = picker.pending;
  const group = (title: string, items: Cv[]) => items.length > 0 && (
    <Field label={title}>
      <div className="tf-rows">{items.map((item) => <CvRow key={item.id} item={item} selected={person.cv?.id === item.id} onSelect={() => { if (person.cv?.id !== item.id) void previewAssign(item); }} />)}</div>
    </Field>
  );
  return (
    <Sheet open onClose={closePicker} title={t("cv.pick.title", { who: person.name })} footer={<Row justify="end"><Button onClick={closePicker}>{t("fk.close")}</Button></Row>}>
      <Stack data-tf-cv-picker>
        {pending ? (
          <div className="tf-pending" role="group" aria-label={t("cast.pending.label")} data-tf-pending="voice">
            <p className="tf-text"><b>{pending.cv ? t("cv.assign.what", { who: person.name, name: pending.cv.name }) : t("cv.assign.whatClear", { who: person.name })}</b></p>
            <p className="tf-text" data-tf-impact>
              {pending.impact.lines === 0 ? t("cast.impact.none")
                : t("cast.impact.lines", { lines: count(pending.impact.lines), chars: count(pending.impact.chars) }) + (pending.impact.seconds !== null ? t("cast.impact.time", { eta: formatRest(pending.impact.seconds) }) : t("cast.impact.timeUnknown"))}
            </p>
            <p className="fk-hint">{t(!person.book_only && scope?.kind === "series" ? "cv.assign.scopeSeries" : "cv.assign.scopeWork", { title: scope?.title ?? "" })}</p>
            <Row justify="end">
              <Button disabled={picker.busy} onClick={cancelAssign}>{t("rename.cancel")}</Button>
              <Button variant="primary" disabled={picker.busy} data-tf-apply onClick={() => void applyAssign()}>{t(pending.cv ? "cv.assign.do" : "cv.assign.doClear")}</Button>
            </Row>
          </div>
        ) : (
          <>
            {picker.busy && <Progress value={null} />}
            {!list ? <p className="fk-hint">{t("fk.loading")}</p> : voices.length === 0 ? <p className="tf-text">{t("cv.pick.empty")}</p> : (
              <>
                {group(t("cv.shelf.seriesTitle", { title: scope?.title ?? "" }), mine)}
                {group(t("cv.shelf.libraryTitle"), library)}
                {others.length > 0 && (all ? group(t("cv.pick.others"), others) : <Button size="sm" variant="ghost" onClick={() => setAll(true)}>{t("cv.pick.showOthers", { n: others.length })}</Button>)}
              </>
            )}
            <Row wrap>
              <Button variant={voices.length === 0 ? "primary" : "default"} icon="plus" data-tf-cv-make-for onClick={() => void openStudio({ forPerson: forPerson ?? undefined, description: person.direction?.caption })}>{t("cv.pick.make")}</Button>
              {person.cv && <Button data-tf-cv-clear disabled={picker.busy} onClick={() => void previewAssign(null)}>{t("cv.pick.clear")}</Button>}
            </Row>
          </>
        )}
      </Stack>
    </Sheet>
  );
}
