import { useEffect, useState } from "react";
import { Badge, Button, Checkbox, ErrorNotice, Field, Notice, Row, Sheet, Stack, TextInput, t, toast, useLocale } from "@forge/kit";
import type { AttentionItem, WorkDetail, WorkSummary } from "./api";
import { app, lineUp, llmName, navigate, resolveAttention, submitRename } from "./state";
import { count } from "./format";

/* 要対応を 1 件ずつ直す（画面 C の土台）。止める関門ではないので、いつ閉じてもよい。
   M1 では同じ形で「話者は？」の行がここに並ぶ。操作は指の届く下に置く。 */
function Context({ item }: { item: AttentionItem }) {
  if (!item.context) return null;
  return (
    <p className="tf-quote" data-tf-context>
      {item.context.before}<mark>{item.context.mark}</mark>{item.context.after}
    </p>
  );
}

function ItemBody({ item, work, busy, onResolve }: { item: AttentionItem; work: WorkDetail; busy: boolean; onResolve: (options?: { reading?: string; sameKind?: boolean }) => void }) {
  const chapter = item.chapter === null ? null : work.chapters[item.chapter];
  const same = work.attention_items.filter((other) => other.kind === item.kind && !other.resolved).length;
  return (
    <Stack>
      <Row wrap>
        <Badge tone={item.resolved ? "ok" : "warn"}>{item.resolved ? t("attention.done") : t(`attention.short.${item.kind}`)}</Badge>
        {chapter && <span className="fk-hint">{chapter.title}</span>}
      </Row>
      <Context item={item} />
      {item.kind === "reading_conflict" ? (
        <>
          <p className="tf-ask">{t("attention.readingAsk", { surface: item.surface ?? "" })}</p>
          <div className="tf-choices">
            {(item.readings ?? []).map((reading) => (
              <button key={reading.reading} type="button" className="tf-choice" aria-pressed={item.chosen === reading.reading} disabled={busy}
                data-tf-reading={reading.reading} onClick={() => onResolve({ reading: reading.reading })}>
                <b>{reading.reading}</b><small>{t("attention.readingCount", { n: reading.count })}</small>
              </button>
            ))}
          </div>
          <p className="fk-hint">{t("attention.readingHint")}</p>
        </>
      ) : item.kind === "chapters_guessed" ? (
        <>
          <p className="tf-ask">{t("attention.chaptersAsk", { n: count(item.count ?? work.chapters.length) })}</p>
          <p className="fk-hint">{t("attention.chaptersHint")}</p>
          {!item.resolved && <Button variant="primary" block disabled={busy} data-tf-ack onClick={() => onResolve()}>{t("attention.keep")}</Button>}
        </>
      ) : (
        <>
          <p className="tf-ask">{t(`attention.ask.${item.kind}`)}</p>
          <p className="fk-hint">{t("attention.warnHint")}</p>
          {!item.resolved && <Button variant="primary" block disabled={busy} data-tf-ack onClick={() => onResolve()}>{t("attention.ack")}</Button>}
          {!item.resolved && same >= 3 && <Button variant="ghost" size="sm" disabled={busy} onClick={() => onResolve({ sameKind: true })}>{t("attention.ackSame", { n: same })}</Button>}
        </>
      )}
    </Stack>
  );
}

export function AttentionSheet() {
  useLocale();
  const open = app.use((state) => state.attentionOpen);
  const work = app.use((state) => state.work);
  const [at, setAt] = useState(0);
  const [busy, setBusy] = useState(false);
  const items = work?.attention_items ?? [];
  useEffect(() => {
    if (!open) return;
    const first = items.findIndex((item) => !item.resolved);
    setAt(first >= 0 ? first : 0);
    // 開いたときだけ、最初の未対応へ合わせる。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, work?.id]);
  if (!work || !open || items.length === 0) return null;
  const index = Math.min(at, items.length - 1);
  const item = items[index];
  const close = () => app.set({ attentionOpen: false });
  const resolve = async (options?: { reading?: string; sameKind?: boolean }) => {
    setBusy(true);
    const ok = await resolveAttention(item.id, options);
    setBusy(false);
    if (!ok) return;
    const next = app.get().work?.attention_items ?? [];
    const following = next.findIndex((other, position) => position > index && !other.resolved);
    const any = following >= 0 ? following : next.findIndex((other) => !other.resolved);
    if (any < 0) { close(); toast(t("attention.cleared")); } else setAt(any);
  };
  return (
    <Sheet open onClose={close} title={t("attention.sheetTitle", { i: index + 1, n: items.length })}
      footer={
        <Row justify="between">
          <Button icon="back" disabled={index === 0} onClick={() => setAt(index - 1)}>{t("attention.prev")}</Button>
          <span className="fk-hint">{t("attention.left", { n: work.attention })}</span>
          {index < items.length - 1
            ? <Button data-tf-next onClick={() => setAt(index + 1)}>{t(item.resolved ? "attention.next" : "attention.skip")}</Button>
            : <Button onClick={close}>{t("fk.close")}</Button>}
        </Row>
      }>
      <div data-tf-attention-item={item.kind}>
        <ItemBody item={item} work={work} busy={busy} onResolve={(options) => void resolve(options)} />
        {work.attention > 0 && <div className="tf-gap"><Notice tone="info">{t("attention.notGateLong")}</Notice></div>}
      </div>
    </Sheet>
  );
}

const waiting = (work: WorkSummary): boolean => work.speakers?.state === "running" || work.speakers?.state === "queued";
/** 本ごとの、話者の判定のいまの状態を 1 行で。 */
function judged(work: WorkSummary): string {
  const s = work.speakers;
  if (!s || s.state === "none") return t("line.state.none");
  if (s.state === "succeeded") return s.stale ? t("line.state.stale") : s.attention ? t("line.state.doneAttention", { n: count(s.attention) }) : t("line.state.done");
  return t(`line.state.${s.state}`);
}

/** 何冊かを選んで、話者を調べる列に入れる。1 冊ずつ続けて調べるのはサーバー（閉じても続く）。 */
export function LineSheet() {
  useLocale();
  const open = app.use((state) => state.lineOpen);
  const works = app.use((state) => state.works);
  const llm = app.use((state) => state.llm);
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  // 開いたとき: まだ正しい結果の無い本（未判定・途中・本文が変わった）を選んでおく。
  useEffect(() => {
    if (!open) return;
    setError(null);
    setPicked(new Set(app.get().works.filter((work) => !waiting(work) && (work.speakers?.state !== "succeeded" || work.speakers.stale)).map((work) => work.id)));
  }, [open]);
  if (!open) return null;
  const close = () => app.set({ lineOpen: false });
  const free = works.filter((work) => !waiting(work));
  const chosen = free.filter((work) => picked.has(work.id));
  const all = free.length > 0 && chosen.length === free.length;
  const again = chosen.filter((work) => work.speakers?.state === "succeeded").length;
  const toggle = (id: string) => setPicked((now) => { const next = new Set(now); if (!next.delete(id)) next.add(id); return next; });
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const refused = await lineUp(chosen.map((work) => work.id));
      if (refused.length) { setPicked(new Set(refused)); setError({ code: "line_refused" }); }
      else { close(); toast(t("line.added", { n: count(chosen.length) })); }
    } catch (e) { setError(e); }
    setBusy(false);
  };
  const name = llmName(llm) ?? llm?.models.find((model) => model.alias === llm.recommended)?.display_name;
  return (
    <Sheet open onClose={close} title={t("line.title")}
      footer={<Row justify="between">
        <Button onClick={close}>{t("rename.cancel")}</Button>
        <Button variant="primary" icon="search" disabled={busy || chosen.length === 0} data-tf-line-start onClick={() => void submit()}>{t("line.start", { n: count(chosen.length) })}</Button>
      </Row>}>
      <Stack>
        <p className="fk-hint">{t("line.about")}</p>
        {error ? <ErrorNotice error={error} /> : null}
        <Row justify="between">
          <span className="fk-hint">{name ? t("cast.llm.using", { name }) : t("cast.llm.usingDefault")} <button type="button" className="tf-link" onClick={() => { close(); navigate("settings"); }}>{t("cast.llm.change")}</button></span>
          <Button size="sm" variant="ghost" disabled={free.length === 0} data-tf-line-all onClick={() => setPicked(all ? new Set() : new Set(free.map((work) => work.id)))}>{t(all ? "line.none" : "line.all")}</Button>
        </Row>
        <div className="tf-linebooks" data-tf-line-books>
          {works.map((work) => (
            <Checkbox key={work.id} checked={waiting(work) || picked.has(work.id)} disabled={busy || waiting(work)} onChange={() => toggle(work.id)}>
              {work.title}<small className="tf-sub">{judged(work)}</small>
            </Checkbox>
          ))}
        </div>
        {again > 0 && <Notice tone="info">{t("line.again", { n: count(again) })}</Notice>}
      </Stack>
    </Sheet>
  );
}

export function RenameSheet() {
  useLocale();
  const target = app.use((state) => state.rename);
  const [value, setValue] = useState("");
  useEffect(() => { if (target) setValue(target.value); }, [target]);
  if (!target) return null;
  const close = () => app.set({ rename: null });
  return (
    <Sheet open onClose={close} title={t(target.kind === "work" ? "work.rename" : "chapter.rename")}
      footer={<Row justify="end"><Button onClick={close}>{t("rename.cancel")}</Button><Button variant="primary" disabled={!value.trim()} data-tf-rename-save onClick={() => void submitRename(value)}>{t("fk.save")}</Button></Row>}>
      <Field label={t(target.kind === "work" ? "rename.work" : "rename.chapter")} hint={target.kind === "work" ? t("rename.workHint") : undefined}>
        <TextInput autoFocus value={value} maxLength={160} data-tf-rename onChange={(event) => setValue(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Enter" && !event.nativeEvent.isComposing) void submitRename(value); }} />
      </Field>
    </Sheet>
  );
}
