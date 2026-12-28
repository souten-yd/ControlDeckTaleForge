import { useEffect, useRef, useState } from "react";
import { Badge, Button, describeError, Notice, toast, ErrorNotice, Field, LazyAudio, Row, Select, Stack, t } from "@forge/kit";
import { backend, type ChapterScript, type WorkDetail } from "./api";
import { cast, castRunning, groupLines, openFix, refreshResults } from "./cast/state";
import { cv, loadShelves } from "./cv/state";
import { app, generate, isRunning, play } from "./state";

const stamp = (s: number) => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");

export function ScriptPlayer({ work, index }: { work: WorkDetail; index: number }) {
  const audio = useRef<HTMLAudioElement>(null);
  const page = useRef<HTMLDivElement>(null);
  const [script, setScript] = useState<ChapterScript>();
  const [error, setError] = useState<unknown>();
  const [active, setActive] = useState(0);
  const [editing, setEditing] = useState(false);
  const [voice, setVoice] = useState("");
  const [pending, setPending] = useState(false);
  const voices = app.use(s => s.voices?.voices) ?? [];
  const shelf = cv.use(s => s.list);
  const sample = shelf?.voices.find(v => v.voice_id === voice);
  const line = script?.lines[active];
  const ahead = work.chapters.find(c => c.index > index && c.state !== "empty");
  const next = ahead?.state === "done" ? ahead : undefined;
  const [audioError, setAudioError] = useState(false);
  const busy = isRunning(work) || work.m4b?.state === "building" || pending;
  const analyzing = cast.use(s => castRunning(s.status));
  const seek = app.use(s => s.seekLine);
  useEffect(() => {
    let alive = true;
    void loadShelves();
    void backend().script!(work.id, index).then(data => {
      if (alive) setScript(data);
    }).catch(e => { if (alive) setError(e); });
    return () => { alive = false; };
  }, [work.id, index]);
  useEffect(() => {
    const box = page.current;
    const row = box?.children[active] as HTMLElement | undefined;
    if (box && row) box.scrollTop = row.offsetTop - (box.clientHeight - row.offsetHeight) / 2;
  }, [active, script, editing]);
  useEffect(() => {
    const el = audio.current;
    if (!el || !script) return;
    let frame = 0;
    function sync() {
      let lo = 0, hi = script!.lines.length;
      while (lo + 1 < hi) {
        const mid = (lo + hi) >> 1;
        if (script!.lines[mid].start <= el!.currentTime) lo = mid;
        else hi = mid;
      }
      setActive(lo);
    }
    function tick() { sync(); if (!el!.paused) frame = requestAnimationFrame(tick); }
    function start() { cancelAnimationFrame(frame); tick(); }
    el.addEventListener("play", start);
    el.addEventListener("seeked", sync);
    start();
    return () => { cancelAnimationFrame(frame); el.removeEventListener("play", start); el.removeEventListener("seeked", sync); };
  }, [script]);
  async function correct() {
    if (!line || busy) return;
    audio.current?.pause();
    setPending(true);
    try {
      const [rows] = await Promise.all([backend().cast.lines(work.id, { quote_utt: line.id, limit: 1000 }), refreshResults()]);
      if (app.get().workId !== work.id || app.get().playing !== index || cast.get().workId !== work.id) return;
      const items = groupLines(rows.lines);
      if (items.length !== 1 || rows.total !== rows.lines.length || !rows.lines.some(r => r.utt_id === line.id)) {
        toast(t("script.audioError"), "danger");
        return;
      }
      openFix(items, 0, false, { id: line.id, edited: line.edited });
    } catch (e) { toast(describeError(e), "danger"); }
    finally { setPending(false); }
  }
  async function record(reset = false) {
    if (!script || !line || pending) return;
    setPending(true);
    const ok = await generate("chapter", { edit: { chapter: index, revision: script.revision, line: line.id, voice_id: voice || undefined, reset } });
    if (ok && app.get().workId === work.id) app.set({ playing: index, seekLine: line.id });
  }
  return (
    <div className="tf-reading" data-editing={editing} data-tf-script>
      <Row justify="between" wrap>
        <Button size="sm" icon="back" onClick={() => play(null)}>{t("script.close")}</Button>
        {work.fake_audio && <Badge tone="warn">{t("voice.fake")}</Badge>}
        {next && <Button size="sm" onClick={() => play(next.index)}>{t("script.next")}</Button>}
      </Row>
      {error ? <ErrorNotice error={error} /> : !script ? <p>{t("fk.loading")}</p> : <>
        <article className="tf-folio">
          <header><small>✦　{work.title}　✦</small><h2>{work.chapters[index].title}</h2></header>
          <div className="tf-script" ref={page}>
            {script.lines.map((l, i) => (
              <button key={l.id} type="button" aria-current={i === active} data-tf-line={i} onClick={() => {
                setEditing(false);
                setActive(i);
                if (audio.current) { audio.current.currentTime = l.start; void audio.current.play().catch(() => {}); }
              }}>
                <span className="tf-credit"><b>{l.speaker || t(l.kind === "dialogue" ? "script.unknown" : "script.narrator")}</b>
                  <span>CV　{l.voice || t("voice.default")}</span><time>{stamp(l.start)}</time></span>
                <span className="tf-dialog-text">{l.kind === "dialogue" ? "「" + l.text + "」" : l.text}</span>
                {l.edited && <small>{t("script.edited")}</small>}
              </button>
            ))}
          </div>
          <audio className="fk-audio" ref={audio} controls autoPlay data-tf-audio
            onLoadedMetadata={e => { if (seek) e.currentTarget.currentTime = script.lines.find(l => l.id === seek)?.start ?? 0; }}
            onEnded={() => { if (next && !cast.get().fix && !editing && !pending) play(next.index); }}
            onError={() => setAudioError(true)}
            onPlay={() => setEditing(false)} src={backend().audioUrl!(work.id, index) + "?rev=" + encodeURIComponent(script.revision)} />
        </article>
        {audioError && <Notice tone="warn">{t("script.audioError")}</Notice>}
        {line && !editing && <Row justify="between" wrap>
          <span className="fk-hint">{t("player.line", { i: active + 1, n: script.lines.length })}</span>
          {line.can_correct && <Button size="sm" data-tf-correct disabled={busy || analyzing}
            onClick={() => void correct()}>{t("script.correct")}</Button>}
          <Button icon="edit" data-tf-retake disabled={busy}
            onClick={() => { audio.current?.pause(); setVoice(""); setEditing(true); }}>{t("script.edit")}</Button>
        </Row>}
        {line && editing && <Stack gap={2}>
          <Field label={t("script.only")} hint={t("script.hint")}>
            <Select aria-label={t("script.only")} data-tf-line-voice value={voice} onChange={setVoice}
              options={[{ value: "", label: t("script.same", { name: line.voice || t("voice.default") }) },
                ...voices.map(v => ({ value: v.id, label: v.name || t("voice.default") }))]} />
          </Field>
          {sample?.has_sample && <LazyAudio key={sample.id} src={backend().cv.sampleUrl(sample)} label={t("voice.preview")} />}
          <Row wrap justify="end">
            <Button size="sm" onClick={() => setEditing(false)}>{t("rename.cancel")}</Button>
            {line.edited && <Button size="sm" disabled={pending} onClick={() => void record(true)}>{t("script.reset")}</Button>}
            <Button variant="primary" data-tf-record disabled={pending} onClick={() => void record()}>{t("script.record")}</Button>
          </Row>
        </Stack>}
      </>}
    </div>
  );
}
