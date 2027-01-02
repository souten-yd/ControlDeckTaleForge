import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Badge, Button, describeError, Notice, toast, ErrorNotice, Field, LazyAudio, Row, Select, Stack, t } from "@forge/kit";
import { backend, canPlay, type ChapterScript, type WorkDetail } from "./api";
import { cast, castRunning, groupLines, openFix, refreshResults } from "./cast/state";
import { cv, loadShelves } from "./cv/state";
import { Controls, Immersive, resumeTime } from "./listening";
import { app, expandPlayer, generate, isRunning, minimizePlayer, play } from "./state";
import { Cover, titleHash } from "./tale/cover";
import { HostMenuButton } from "./tale/shell";

/** 話者ごとの色相（夜の地の上で読める淡い色にして使う）。名前で決まる。 */
const HUES = [40, 200, 335, 150, 265, 18, 178, 300, 95, 225];
const hue = (l: { speaker: string | null }) => (l.speaker ? { "--tf-who": String(HUES[titleHash(l.speaker) % HUES.length]) } as CSSProperties : undefined);
const stamp = (s: number) => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");

export function ScriptPlayer({ work, index, mini = false }: { work: WorkDetail; index: number; mini?: boolean }) {
  const audio = useRef<HTMLAudioElement>(null);
  const earlySeek = useRef<number | null>(null);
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
  const [tools, setTools] = useState(false);
  const [follow, setFollow] = useState(true);
  const full = app.use(s => s.immersive);
  const resume = app.use(s => s.seekPoint);
  const size = work.listening?.size ?? 20;
  const ahead = work.chapters.find(c => c.index > index && c.state !== "empty");
  const next = canPlay(ahead) ? ahead : undefined;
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
    if (!box || !row || !follow) return;
    const align = () => { box.scrollTop = row.offsetTop - Math.max(0, (box.clientHeight - row.offsetHeight) / 2); };
    align();
    const resize = new ResizeObserver(align);
    resize.observe(box);
    return () => resize.disconnect();
  }, [active, script, editing, size, full, follow]);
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
    if (ok && app.get().workId === work.id) app.set({ playing: index, playerOpen: true, seekLine: line.id });
  }
  // 小さな帯（ほかの画面にいる間）に出す、再生中かどうかと進み。
  const root = useRef<HTMLDivElement>(null);
  const [sounding, setSounding] = useState(false);
  useEffect(() => {
    const el = audio.current;
    if (!el || !script) return;
    const state = () => setSounding(!el.paused);
    const time = () => root.current?.style.setProperty("--tf-progress", String(el.duration ? el.currentTime / el.duration : 0));
    for (const name of ["play", "pause", "ended"]) el.addEventListener(name, state);
    el.addEventListener("timeupdate", time);
    state();
    return () => { for (const name of ["play", "pause", "ended"]) el.removeEventListener(name, state); el.removeEventListener("timeupdate", time); };
  }, [script]);
  const toggle = () => { const el = audio.current; if (el?.paused) void el.play().catch(e => toast(describeError(e), "danger")); else el?.pause(); };
  const chapter = work.chapters[index];
  const who = (l: ChapterScript["lines"][number]) => l.speaker || t(l.kind === "dialogue" || l.kind === "thought" ? "script.unknown" : "script.narrator");
  return (
    <div className="tf-reading" ref={root} data-editing={editing} data-full={!!full} data-mini={mini} data-tf-script
      role="region" aria-label={t("read.player")}>
      {mini && <div className="tf-minibar" data-tf-mini>
        <button type="button" className="tf-minibar-body" data-tf-mini-open aria-label={t("read.open", { title: chapter.title })} onClick={expandPlayer}>
          <Cover title={work.title} size="s" />
          <span className="tf-minibar-text"><b>{chapter.title}</b><small>{line ? `${who(line)}　${line.text}` : work.title}</small></span>
        </button>
        <button type="button" className="tf-minibar-btn" data-tf-mini-toggle aria-label={t(sounding ? "read.pause" : "read.play")} onClick={toggle}>
          <svg viewBox="0 0 32 32" width="22" height="22" fill="currentColor" aria-hidden="true"><path d={sounding ? "M9 6h5v20H9zm9 0h5v20h-5z" : "M9 5l18 11-18 11Z"} /></svg>
        </button>
        <button type="button" className="tf-minibar-btn" data-tf-mini-close aria-label={t("read.stop")} onClick={() => play(null)}>
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
        </button>
      </div>}
      <div className="tf-stage" hidden={mini || undefined}>
        <div className="tf-player-top">
          {full && <HostMenuButton night />}
          <button type="button" className="tf-expand tf-back" onClick={minimizePlayer}>
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m15 6-6 6 6 6" /></svg><span>{t("script.close")}</span>
          </button>
          <header className="tf-nowtitle"><small>{work.title}</small><h2>{chapter.title}</h2></header>
          <div className="tf-toptools">
            {work.fake_audio && <Badge tone="warn">{t("voice.fake")}</Badge>}
            {full && <button type="button" className="tf-expand" aria-pressed={tools} data-tf-edit-tools aria-label={t("read.lineTools")} onClick={() => setTools(!tools)}>CV</button>}
            <Immersive />
          </div>
        </div>
        {error ? <ErrorNotice error={error} /> : !script ? <p className="tf-stage-wait">{t("fk.loading")}</p> : <>
          <aside className="tf-side" aria-hidden="true">
            <Cover title={work.title} size="l" />
            {line && <div className="tf-side-now" data-kind={line.kind} style={hue(line)}>
              <small>{t("player.line", { i: active + 1, n: script.lines.length })}</small>
              <b>{who(line)}</b>
              <span>CV　{line.voice || t("voice.default")}</span>
            </div>}
          </aside>
          <article className="tf-folio">
            <div className="tf-script" onWheel={() => setFollow(false)} onTouchMove={() => setFollow(false)} ref={page} style={{ fontSize: size }}>
              {script.lines.map((l, i) => (
                <button key={l.id} type="button" aria-current={i === active} data-tf-line={i} data-kind={l.kind}
                  style={hue(l)} onClick={() => {
                  setFollow(true);
                  setEditing(false);
                  setActive(i);
                  const el = audio.current;
                  if (el) {
                    if (el.readyState === 0) earlySeek.current = l.start;
                    else el.currentTime = l.start;
                    void el.play().catch(() => {});
                  }
                }}>
                  <span className="tf-credit"><b>{who(l)}</b>
                    <span>CV　{l.voice || t("voice.default")}</span><time>{stamp(l.start)}</time></span>
                  <span className="tf-dialog-text">{l.kind === "dialogue" ? "「" + l.text + "」" : l.text}</span>
                  {l.edited && <small>{t("script.edited")}</small>}
                </button>
              ))}
            </div>
            {!follow && <button type="button" className="tf-follow" onClick={() => setFollow(true)}>{t("read.follow")}</button>}
          </article>
          <div className="tf-linetools">
            {audioError && <Notice tone="warn">{t("script.audioError")}</Notice>}
            {script.outdated && (!full || tools) && <p className="fk-hint" data-tf-outdated>{t("script.outdated")}</p>}
            {line && (!full || tools) && !editing && <Row justify="between" wrap>
              <span className="fk-hint">{t("player.line", { i: active + 1, n: script.lines.length })}</span>
              {line.can_correct && <Button size="sm" data-tf-correct disabled={busy || analyzing}
                onClick={() => void correct()}>{t("script.correct")}</Button>}
              <Button size="sm" icon="edit" data-tf-retake disabled={busy || script.outdated}
                onClick={() => { audio.current?.pause(); setVoice(""); setEditing(true); }}>{t("script.edit")}</Button>
            </Row>}
            {line && editing && <Stack gap={2}>
              {line.ensemble ? <p className="fk-hint">{line.voice}</p> : <Field label={t("script.only")} hint={t("script.hint")}>
                <Select aria-label={t("script.only")} data-tf-line-voice value={voice} onChange={setVoice}
                  options={[{ value: "", label: t("script.same", { name: line.voice || t("voice.default") }) },
                    ...voices.map(v => ({ value: v.id, label: v.name || t("voice.default") }))]} />
              </Field>}
              {sample?.has_sample && <LazyAudio key={sample.id} src={backend().cv.sampleUrl(sample)} label={t("voice.preview")} />}
              <Row wrap justify="end">
                <Button size="sm" onClick={() => setEditing(false)}>{t("rename.cancel")}</Button>
                {line.edited && <Button size="sm" disabled={pending} onClick={() => void record(true)}>{t("script.reset")}</Button>}
                <Button variant="primary" data-tf-record disabled={pending} onClick={() => void record()}>{t("script.record")}</Button>
              </Row>
            </Stack>}
          </div>
          <audio className="fk-audio" ref={audio} autoPlay data-tf-audio
            onLoadedMetadata={e => {
              const el = e.currentTarget;
              el.playbackRate = work.listening?.speed ?? 1;
              if (earlySeek.current !== null) {
                el.currentTime = earlySeek.current;
                earlySeek.current = null;
              } else if (seek) el.currentTime = script.lines.find(l => l.id === seek)?.start ?? 0;
              else if (resume?.chapter === index) el.currentTime = resumeTime(script, resume, el.duration);
            }}
            onError={() => setAudioError(true)}
            onPlay={() => setEditing(false)} src={backend().audioUrl!(work.id, index) + "?rev=" + encodeURIComponent(script.revision)} />
          <Controls work={work} index={index} audio={audio} script={script} next={next?.index} autoStart={!editing && !pending} />
        </>}
      </div>
    </div>
  );
}
