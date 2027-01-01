import { useEffect, useState } from "react";
import { Badge, Button, Card, ExpertHint, ExpertOnly, Facts, Field, Notice, Row, Select, Sheet, Stack, TextInput, t } from "@forge/kit";
import type { Character, Ref, VoicePolicy } from "./api";
import {
  addPerson, applyPending, cancelPending, cast, editPerson, nameOf, openSeries, previewMerge, previewPolicy, previewSplit, showLinesOf, undoLast,
  type Pending,
} from "./state";
import { count, formatRest } from "../format";
import { VoiceField, VoiceTag } from "../cv/shelf";
import { cv, loadCastVoices } from "../cv/state";

const POLICIES: VoicePolicy[] = ["identity", "appearance_then_identity", "per_persona"];
const refOf = (person: Character): Ref => ({ id: person.id, name: person.name });

/** PC は一覧の右に人物を出し、狭い画面では下からのシートにする。 */
export function useWide(): boolean {
  const query = "(min-width: 960px)";
  const [wide, setWide] = useState(() => typeof matchMedia === "function" && matchMedia(query).matches);
  useEffect(() => {
    const media = matchMedia(query);
    const update = () => setWide(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return wide;
}

/** 変える前に、別の声で読み直しになる量を見せる（統合・分離・声の方針で同じ形）。 */
export function ImpactBar({ pending }: { pending: Pending }) {
  const [busy, setBusy] = useState(false);
  const { impact } = pending;
  const what = pending.kind === "merge" ? t("cast.pending.merge", { from: pending.from.name, into: pending.into.name })
    : pending.kind === "split" ? t("cast.pending.split", { who: pending.who.name, parent: pending.parent.name })
    : t("cast.pending.policy", { who: pending.who.name, policy: t(`cast.policy.${pending.policy}`) });
  const cost = impact.lines === 0 ? t("cast.impact.none")
    : t("cast.impact.lines", { lines: count(impact.lines), chars: count(impact.chars) }) + (impact.seconds !== null ? t("cast.impact.time", { eta: formatRest(impact.seconds) }) : t("cast.impact.timeUnknown"));
  return (
    <div className="tf-pending" role="group" aria-label={t("cast.pending.label")} data-tf-pending={pending.kind}>
      <p className="tf-text"><b>{what}</b></p>
      <p className="tf-text" data-tf-impact>{cost}</p>
      <p className="fk-hint">{t("cast.pending.reversible")}</p>
      <Row justify="end">
        <Button disabled={busy} onClick={cancelPending}>{t("rename.cancel")}</Button>
        <Button variant="primary" disabled={busy} data-tf-apply onClick={() => { setBusy(true); void applyPending().finally(() => setBusy(false)); }}>{t(`cast.pending.do.${pending.kind}`)}</Button>
      </Row>
    </div>
  );
}

function EditForm({ person, onClose }: { person: Character; onClose: () => void }) {
  const [name, setName] = useState(person.name);
  const [aliases, setAliases] = useState(person.aliases.join("、"));
  const save = async () => {
    const list = aliases.split(/[、,，\n]/).map((value) => value.trim()).filter(Boolean);
    if (name.trim() && await editPerson(person.id, { name: name.trim(), aliases: list })) onClose();
  };
  return (
    <Stack>
      <Field label={t("cast.person.name")}><TextInput value={name} maxLength={100} data-tf-person-name onChange={(event) => setName(event.target.value)} /></Field>
      <Field label={t("cast.person.aliases")} hint={t("cast.person.aliasesHint")}><TextInput value={aliases} onChange={(event) => setAliases(event.target.value)} /></Field>
      <Row justify="end"><Button onClick={onClose}>{t("rename.cancel")}</Button><Button variant="primary" disabled={!name.trim()} onClick={() => void save()}>{t("fk.save")}</Button></Row>
    </Stack>
  );
}

export function PersonDetail({ person }: { person: Character }) {
  const people = cast.use((state) => state.characters);
  const pending = cast.use((state) => state.pending);
  const workId = cast.use((state) => state.workId);
  const [editing, setEditing] = useState(false);
  const [mergeWith, setMergeWith] = useState("");
  useEffect(() => { setEditing(false); setMergeWith(""); }, [person.id]);
  const me = refOf(person);
  const personas = person.personas.filter((ref): ref is Ref => Boolean(ref));
  const owners = people.filter((other) => other.id !== person.id && other.personas.some((ref) => ref?.id === person.id));
  const others = people.filter((other) => other.id !== person.id);
  const merge = (otherId: string) => {
    setMergeWith(otherId);
    const other = people.find((candidate) => candidate.id === otherId);
    if (!other) return void cancelPending();
    // 台詞の多い方の名前を残す（同じならいま開いている人物）。
    const keepOther = other.lines > person.lines;
    void previewMerge(keepOther ? me : refOf(other), keepOther ? refOf(other) : me);
  };
  const example = personas[0]?.name ?? "";
  return (
    <Stack data-tf-person={person.id}>
      {editing ? <EditForm person={person} onClose={() => setEditing(false)} /> : (
        <div>
          <Row justify="between">
            <h3 className="fk-h2 tf-title">{person.name}</h3>
            <Button size="sm" variant="ghost" icon="edit" data-tf-person-edit onClick={() => setEditing(true)}>{t("cast.person.edit")}</Button>
          </Row>
          <p className="fk-hint">
            {t("cast.person.lines", { n: count(person.lines) })}
            {person.human_lines > 0 && t("list.dot") + t("cast.person.human", { n: person.human_lines })}
            {person.attention_quotes > 0 && t("list.dot") + t("cast.person.attention", { n: person.attention_quotes })}
          </p>
          {person.aliases.length > 0 && <p className="fk-hint">{t("cast.person.aliasList", { names: person.aliases.join(t("list.sep")) })}</p>}
          {person.note && <p className="fk-hint">{person.note}</p>}
        </div>
      )}
      {pending && <ImpactBar pending={pending} />}
      <VoiceField workId={workId} personId={person.id} />

      {owners.map((owner) => <Notice key={owner.id} tone="info">{t("cast.person.isPersona", { who: owner.name })}</Notice>)}
      {personas.length > 0 && (
        <Field label={t("cast.policy.title")} hint={t("cast.policy.hint", { names: personas.map((ref) => ref.name).join(t("list.sep")) })}>
          <div className="tf-modes" role="radiogroup" aria-label={t("cast.policy.title")}>
            {POLICIES.map((policy) => {
              const on = person.voice_policy === policy;
              const choose = () => { if (!on) void previewPolicy(me, policy, person.voice_policy); };
              return (
                <div key={policy} className="tf-mode tf-pick" role="radio" aria-checked={on} tabIndex={0} data-tf-policy={policy}
                  onClick={choose} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(); } }}>
                  <span className="tf-radio" data-on={on ? "true" : undefined} />
                  <span>{t(`cast.policy.${policy}`)}{policy === "identity" && ` ${t("cast.policy.default")}`}
                    <small>{t(`cast.policy.${policy}.hint`, { who: person.name, persona: example })}</small></span>
                </div>
              );
            })}
          </div>
        </Field>
      )}

      {person.merged.length > 0 && (
        <Field label={t("cast.merged.title")} hint={t("cast.merged.hint")}>
          <div className="tf-merged">
            {person.merged.map((member) => (
              <Row key={member.id} justify="between">
                <span className="tf-text">{member.name}</span>
                <Button size="sm" data-tf-split={member.name} onClick={() => void previewSplit(member, me)}>{t("cast.split")}</Button>
              </Row>
            ))}
          </div>
        </Field>
      )}
      {others.length > 0 && (
        <Field label={t("cast.merge.title")} hint={t("cast.merge.hint")}>
          <Select aria-label={t("cast.merge.title")} data-tf-merge value={pending?.kind === "merge" ? mergeWith : ""} onChange={merge}
            options={[{ value: "", label: t("cast.merge.pick") }, ...others.map((other) => ({ value: other.id, label: t("cast.merge.option", { name: other.name, n: other.lines }) }))]} />
        </Field>
      )}
      <Row wrap>
        {person.lines > 0 && <Button size="sm" data-tf-person-lines onClick={() => showLinesOf(person.id)}>{t("cast.person.showLines", { n: count(person.lines) })}</Button>}
      </Row>
      <ExpertHint items={[t("cast.expert.fingerprint")]} />
      <ExpertOnly>
        <Facts items={[
          [t("cast.expert.fingerprint"), person.fingerprint
            ? t("cast.expert.fingerprintValue", { first: person.fingerprint.first_person.join("/") || "-", endings: person.fingerprint.endings.join("/") || "-", calls: (person.fingerprint.calls ?? []).map(([form, who]) => `${form}=${who}`).join("/") || "-", example: person.fingerprint.example })
            : t("cast.expert.fingerprintNone")],
          [t("cast.expert.origin"), t(`cast.origin.${person.origin}`)],
        ]} />
      </ExpertOnly>
    </Stack>
  );
}

function PersonRow({ person, selected, onSelect }: { person: Character; selected: boolean; onSelect: () => void }) {
  const names = [...person.aliases, ...person.merged.map((member) => member.name)].filter((name, index, all) => all.indexOf(name) === index);
  return (
    <button type="button" className="tf-rowbtn" aria-pressed={selected} data-tf-person-row={person.name} onClick={onSelect}>
      <span className="tf-rowbtn-main">
        <b>{person.name}</b>
        {names.length > 0 && <small>{names.join(t("list.sep"))}</small>}
      </span>
      <span className="tf-rowbtn-side">
        <VoiceTag personId={person.id} />
        {person.personas.length > 0 && <Badge tone="accent">{t("cast.badge.disguise")}</Badge>}
        {person.attention_quotes > 0 && <Badge tone="warn">{t("cast.badge.attention", { n: person.attention_quotes })}</Badge>}
        <span className="fk-hint">{t("cast.person.lines", { n: count(person.lines) })}</span>
      </span>
    </button>
  );
}

function AddPerson() {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const add = async () => {
    const id = await addPerson(name);
    if (id) { setName(""); setOpen(false); cast.set({ personId: id }); }
  };
  if (!open) return <Button variant="ghost" size="sm" icon="plus" data-tf-person-add onClick={() => setOpen(true)}>{t("cast.person.add")}</Button>;
  return (
    <Row>
      <TextInput autoFocus value={name} maxLength={100} placeholder={t("cast.person.name")} aria-label={t("cast.person.name")} onChange={(event) => setName(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Enter" && !event.nativeEvent.isComposing) void add(); }} />
      <Button variant="primary" disabled={!name.trim()} onClick={() => void add()}>{t("cast.person.addDo")}</Button>
    </Row>
  );
}

export function PeopleTab() {
  const people = cast.use((state) => state.characters);
  const personId = cast.use((state) => state.personId);
  const plan = cast.use((state) => state.plan);
  const undo = cast.use((state) => state.undo);
  const series = cast.use((state) => state.series);
  const wide = useWide();
  const workId = cast.use((state) => state.workId);
  const unassigned = cv.use((state) => state.castVoices?.unassigned);
  // 人物・シリーズが変わると、効く配役も変わる（シリーズの配役は名前で引くため）。
  useEffect(() => { void loadCastVoices(workId); }, [workId, people, series.currentId]);
  // 台詞の無い人物（見かけだけ・台帳から来た人）は後ろへ。
  const selected = people.find((person) => person.id === personId) ?? (wide ? people[0] : undefined);
  const close = () => cast.set({ personId: "", pending: null });
  const seriesName = series.list.find((item) => item.id === series.currentId)?.title;
  return (
    <div className="tf-people" data-tf-people>
      <Stack>
        {undo && (
          <Notice tone="ok" actions={<Button size="sm" data-tf-undo onClick={() => void undoLast()}>{t("cast.undo")}</Button>}>
            {undo.kind === "merge" ? t("cast.undo.merge", { from: undo.from.name, into: undo.into.name })
              : undo.kind === "split" ? t("cast.undo.split", { who: undo.who.name, parent: undo.parent.name })
              : t("cast.undo.policy", { who: undo.who.name, policy: t(`cast.policy.${undo.policy}`) })}
          </Notice>
        )}
        <div className="tf-rows" role="list">
          {people.map((person) => <PersonRow key={person.id} person={person} selected={selected?.id === person.id} onSelect={() => cast.set({ personId: person.id, pending: null })} />)}
        </div>
        <AddPerson />
        {plan && plan.subjects.length > 0 && (
          <p className="fk-hint" data-tf-plan>
            {t("cast.plan", { n: plan.subjects.length, names: plan.subjects.slice(0, 6).map((subject) => `${nameOf(subject)} ${count(subject.lines)}`).join(t("list.sep")) })}
            {plan.subjects.length > 6 ? t("cast.plan.more") : ""}{t("cast.sentenceEnd")}
            {unassigned !== undefined && ` ${unassigned > 0 ? t("cv.plan.unassigned", { n: unassigned }) : t("cv.plan.allAssigned")}`}
          </p>
        )}
        <div className="tf-entry">
          <span><b>{t("cast.series.title")}</b>
            <small>{series.currentId ? t("cast.series.in", { title: seriesName ?? t("cast.series.unnamed") }) : series.currentId === null ? t("cast.series.none") : t("cast.series.hint")}</small></span>
          <Button size="sm" data-tf-series onClick={() => void openSeries()}>{t(series.currentId ? "cast.series.open" : "cast.series.choose")}</Button>
        </div>
      </Stack>
      {wide && selected && <Card data-tf-person-pane><PersonDetail person={selected} /></Card>}
      {!wide && selected && (
        <Sheet open onClose={close} title={t("cast.person.sheet")} footer={<Row justify="end"><Button onClick={close}>{t("fk.close")}</Button></Row>}>
          <PersonDetail person={selected} />
        </Sheet>
      )}
    </div>
  );
}
