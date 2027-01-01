import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type CSSProperties, type RefObject } from "react";
import { describeError, t, toast } from "@forge/kit";
import { backend, type ChapterScript, type Listening, type ListeningPoint, type WorkDetail } from "./api";
import { app, play } from "./state";

export function clock(value: number) {
  const s = Math.max(0, Math.floor(value || 0));
  return (s >= 3600 ? Math.floor(s / 3600) + ":" : "") +
    String(Math.floor(s / 60) % 60).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
}

// Write partial updates in play order, even on a quick chapter change.
let writes = Promise.resolve();
function persist(id: string, patch: Listening) {
  const work = app.get().work;
  if (work?.id === id) app.set({ work: { ...work, listening: { ...work.listening, ...patch } } });
  writes = writes.then(async () => { await backend().listen!(id, patch); })
    .catch(error => { toast(describeError(error), "danger"); });
}

const PlayGlyph = () => <svg viewBox="0 0 32 32" width="18" height="18" fill="currentColor" aria-hidden="true"><path d="M9 5l18 11-18 11Z" /></svg>;

/** 本の主の操作「聴く」。聴きかけなら続きから、まだなら最初のできた章から。 */
export function Resume({ work }: { work: WorkDetail }) {
  if (!backend().script) return null;
  const p = work.listening?.position;
  if (p && work.chapters[p.chapter]?.state === "done") {
    return <button type="button" className="tf-gold tf-resume" data-tf-resume onClick={() => play(p.chapter, p)}>
      <PlayGlyph /><b>{t(p.book_end ? "read.again" : "read.resume")}</b><span>{work.chapters[p.chapter].title} · {clock(p.seconds)}</span>
    </button>;
  }
  const first = work.chapters.find(c => c.state !== "empty");
  if (p || first?.state !== "done") return null;
  return <button type="button" className="tf-gold tf-resume" data-tf-listen onClick={() => play(first.index)}>
    <PlayGlyph /><b>{t("read.listen")}</b><span>{first.title}</span>
  </button>;
}

export function Immersive() {
  const full = app.use(s => s.immersive);
  function exit() {
    app.set({ immersive: false });
    if (document.fullscreenElement === document.documentElement) void document.exitFullscreen().catch(() => {});
  }
  function enter() {
    app.set({ immersive: true });
    if (document.fullscreenEnabled && !document.fullscreenElement) void document.documentElement.requestFullscreen().catch(() => {});
  }
  useEffect(() => {
    function escape(e: KeyboardEvent) { if (e.key === "Escape" && app.get().immersive) exit(); }
    function change() { if (!document.fullscreenElement) app.set({ immersive: false }); }
    document.addEventListener("fullscreenchange", change);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("fullscreenchange", change);
      document.removeEventListener("keydown", escape);
    };
  }, []);
  return <button type="button" className="tf-expand" data-tf-full aria-pressed={!!full} onClick={full ? exit : enter}>
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d={full ? "M2 8h6V2M16 2v6h6M2 16h6v6M16 22v-6h6" : "M2 9V2h7M15 2h7v7M2 15v7h7M15 22h7v-7"}/>
    </svg><span>{t(full ? "read.exit" : "read.full")}</span>
  </button>;
}

function TransportIcon({ kind }: { kind: "prev" | "next" | "play" | "pause" | "back" | "forward" }) {
  const reverse = kind === "prev" || kind === "back";
  return <svg viewBox="0 0 32 32" width="26" height="26" aria-hidden="true" fill="currentColor">
    <g transform={reverse ? "translate(32 0) scale(-1 1)" : undefined}>
      {kind === "pause" ? <path d="M9 6h5v20H9zm9 0h5v20h-5z"/> :
        kind === "play" ? <path d="M9 5l18 11-18 11Z"/> :
        kind === "next" || kind === "prev" ? <path d="M6 7l14 9-14 9zm16 0h3v18h-3z"/> :
          <path d="M24 7A12 12 0 1 0 28 16M24 1v7h-7" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />}
    </g>
    {(kind === "back" || kind === "forward") && <text x="16" y="21" fontSize="12" fontWeight="600" textAnchor="middle">15</text>}
  </svg>;
}

export function Controls({ work, index, audio, script, next, autoStart }: {
  work: WorkDetail; index: number; audio: RefObject<HTMLAudioElement | null>;
  script: ChapterScript; next?: number; autoStart: boolean;
}) {
  const [panel, show] = useState<"chapters" | "marks" | "settings" | null>(null);
  const [playing, setPlaying] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(work.listening?.volume ?? 1);
  const prefs = work.listening ?? {};
  const { size = 20, speed = 1, continuous = true, marks = [] } = prefs;
  const save = (patch: Listening) => persist(work.id, patch);
  const until = app.use(s => s.sleepUntil) || 0;
  const [now, setNow] = useState(Date.now);
  const latest = useRef({ continuous, next, autoStart, until });
  latest.current = { continuous, next, autoStart, until };
  const previous = work.chapters.slice(0, index).reverse().find(c => c.state === "done");
  const first = work.chapters.find(c => c.state !== "empty");
  function point(el: HTMLAudioElement): ListeningPoint {
    const seconds = el.currentTime;
    let i = script.lines.length - 1;
    while (i > 0 && script.lines[i].start > seconds) i--;
    const row = script.lines[i];
    return { chapter: index, anchor: row.anchor, seconds, offset: Math.max(0, seconds - row.start) };
  }
  function jump(s: number) {
    const el = audio.current;
    if (el && Number.isFinite(el.duration)) el.currentTime = Math.min(Math.max(0, s), el.duration);
  }
  function toggle() {
    const el = audio.current;
    if (el?.paused) void el.play().catch(e => toast(describeError(e), "danger"));
    else el?.pause();
  }
  function go(i: number, p?: ListeningPoint) {
    show(null);
    if (i !== index) return play(i, p);
    const el = audio.current;
    if (!el) return;
    jump(p ? resumeTime(script, p, el.duration) : 0);
    void el.play().catch(() => {});
  }
  useEffect(() => {
    const el = audio.current!;
    let last = -1;
    function remember() {
      if (!el.readyState || !script.lines.length || el.currentTime === last) return;
      last = el.currentTime;
      save({ position: point(el) });
    }
    function update() {
      setElapsed(el.currentTime);
      setPlaying(!el.paused);
      if (Number.isFinite(el.duration)) setDuration(el.duration);
    }
    function pause() { update(); remember(); }
    function end() {
      // Even when the sleep timer stops playback, resume at the next text, never the final syllable.
      const following = work.chapters.find(c => c.index > index && c.state !== "empty");
      const target = following ?? first;
      if (target?.anchor != null) {
        last = el.currentTime;
        save({ position: { chapter: target.index, anchor: target.anchor, seconds: 0, offset: 0, book_end: !following } });
      }
      const opts = latest.current;
      if (opts.until === -1) { app.set({ sleepUntil: 0 }); return; }
      if (opts.until > 0 && Date.now() >= opts.until) { app.set({ sleepUntil: 0 }); return; }
      if (opts.autoStart && opts.continuous && opts.next !== undefined) play(opts.next);
    }
    function keys(e: KeyboardEvent) {
      if (document.querySelector('[role="dialog"]')) return;
      if (e.altKey || e.ctrlKey || e.metaKey || e.target instanceof Element &&
          e.target.closest("button, input, select, textarea, [role=dialog], [contenteditable]")) return;
      if (e.code === "Space") toggle();
      else if (e.key === "ArrowLeft" || e.key === "ArrowRight") jump(el.currentTime + (e.key === "ArrowLeft" ? -15 : 15));
      else return;
      e.preventDefault();
    }
    const events = { timeupdate: update, play: update, loadedmetadata: update, pause, seeked: pause, ended: end };
    for (const [name, fn] of Object.entries(events)) el.addEventListener(name, fn);
    update();
    const interval = window.setInterval(() => { if (!el.paused) remember(); }, 5000);
    window.addEventListener("pagehide", remember);
    document.addEventListener("visibilitychange", remember);
    document.addEventListener("keydown", keys);
    const media = navigator.mediaSession;
    if (media && typeof MediaMetadata !== "undefined") {
      media.metadata = new MediaMetadata({ title: work.chapters[index].title, album: work.title });
      for (const action of ["seekbackward", "seekforward"] as const) {
        try { media.setActionHandler(action, () => jump(el.currentTime + (action === "seekforward" ? 15 : -15))); } catch { /* unsupported */ }
      }
    }
    return () => {
      remember();
      clearInterval(interval);
      window.removeEventListener("pagehide", remember);
      document.removeEventListener("visibilitychange", remember);
      document.removeEventListener("keydown", keys);
      for (const [name, fn] of Object.entries(events)) el.removeEventListener(name, fn);
      el.pause();
      if (media) {
        media.metadata = null;
        for (const action of ["seekbackward", "seekforward"] as const) {
          try { media.setActionHandler(action, null); } catch { /* unsupported */ }
        }
      }
    };
  }, [script]);
  useEffect(() => {
    if (audio.current) audio.current.playbackRate = speed;
  }, [speed]);
  useEffect(() => {
    if (audio.current) audio.current.volume = volume;
  }, [volume]);
  useEffect(() => {
    if (until <= 0) return;
    function tick() {
      setNow(Date.now());
      if (Date.now() >= until) { audio.current?.pause(); app.set({ sleepUntil: 0 }); }
    }
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => clearInterval(timer);
  }, [until]);
  // 下からの板は、見出しをつまんで下へ引くと閉じる（指に付いて動く。離した位置が浅ければ戻る）。
  const drawer = useRef<HTMLDivElement>(null);
  const pull = useRef<{ y: number; id: number } | null>(null);
  const drag = {
    onPointerDown: (e: ReactPointerEvent<HTMLDivElement>) => {
      if (e.target instanceof Element && e.target.closest("button")) return;
      pull.current = { y: e.clientY, id: e.pointerId };
      e.currentTarget.setPointerCapture(e.pointerId);
      if (drawer.current) drawer.current.style.transition = "none";
    },
    onPointerMove: (e: ReactPointerEvent<HTMLDivElement>) => {
      if (pull.current?.id !== e.pointerId || !drawer.current) return;
      drawer.current.style.setProperty("--tf-pull", Math.max(0, e.clientY - pull.current.y) + "px");
    },
    onPointerUp: (e: ReactPointerEvent<HTMLDivElement>) => {
      if (pull.current?.id !== e.pointerId) return;
      const moved = e.clientY - pull.current.y;
      pull.current = null;
      if (drawer.current) { drawer.current.style.transition = ""; drawer.current.style.removeProperty("--tf-pull"); }
      if (moved > 70) show(null);
    },
    onPointerCancel: () => { pull.current = null; if (drawer.current) { drawer.current.style.transition = ""; drawer.current.style.removeProperty("--tf-pull"); } },
  };
  useEffect(() => {
    // 目次は、いまの章が見える位置から始める（長い本でも探さなくてよい）。
    const box = drawer.current;
    const now = panel === "chapters" ? box?.querySelector<HTMLElement>('[aria-current="true"]') : null;
    if (box && now) box.scrollTop = now.offsetTop - box.clientHeight / 2;
  }, [panel]);
  const timer = until > 0 ? clock(Math.ceil((until - now) / 1000)) : until === -1 ? t("read.end") : "";
  return <div className="tf-console">
    {panel && <div className="tf-scrim" onClick={() => show(null)} />}
    {panel && <div className="tf-drawer" data-tf-panel={panel} role="group" aria-label={t(`read.${panel}`)} ref={drawer}>
      <div className="tf-drawer-head" {...drag}><i aria-hidden="true" /><b>{t(`read.${panel}`)}</b><button type="button" onClick={() => show(null)}>{t("fk.close")}</button></div>
      {panel === "chapters" ? <>
        <button data-tf-start disabled={first?.state !== "done"} onClick={() => first && go(first.index)}>↤　{t("read.start")}</button>
        {work.chapters.map(c => <button key={c.index} disabled={c.state !== "done"} aria-current={index === c.index}
          onClick={() => go(c.index)}><i aria-hidden="true">{String(c.index + 1).padStart(2, "0")}</i><span>{c.title}</span></button>)}
      </> : panel === "marks" ? <>
        <button data-tf-add-mark disabled={marks.length >= 200} onClick={() => {
          const mark = point(audio.current!);
          if (!marks.some(m => m.chapter === index && Math.abs(m.seconds - mark.seconds) < .5))
            save({ marks: [...marks, mark].sort((a, b) => a.anchor - b.anchor || a.offset - b.offset) });
        }}>＋　{t("read.add")}</button>
        {marks.map((m, i) => <div className="tf-mark" key={i}>
          <button disabled={work.chapters[m.chapter]?.state !== "done"} onClick={() => go(m.chapter, m)}>
            {work.chapters[m.chapter]?.title} · {clock(m.seconds)}</button>
          <button aria-label={t("read.remove")} onClick={() => save({ marks: marks.filter((_, j) => j !== i) })}>×</button>
        </div>)}
      </> : <>
        <label>{t("read.speed")}<select data-tf-speed value={speed} onChange={e => save({ speed: +e.target.value })}>
          {[.5,.75,.9,1,1.1,1.25,1.5,1.75,2,2.5,3].map(n => <option key={n} value={n}>{n}×</option>)}</select></label>
        <label>{t("read.size")}<input data-tf-size type="range" min={14} max={36} step={2} value={size} onChange={e => save({ size: +e.target.value })}/>{size}</label>
        <label>{t("read.volume")}<input type="range" min={0} max={1} step={.05} value={volume} onChange={e => {
          audio.current!.volume = +e.target.value; setVolume(+e.target.value); save({ volume: +e.target.value });
        }}/></label>
        <label>{t("read.timer")}<select data-tf-sleep value={until > 0 ? "active" : String(until)} onChange={e => {
          const value = +e.target.value;
          app.set({ sleepUntil: value > 0 ? Date.now() + value * 60000 : value });
        }}>
          <option value="0">{t("read.off")}</option><option value="-1">{t("read.end")}</option>
          {until > 0 && <option disabled value="active">{timer}</option>}
          {[5,10,15,30,45,60].map(n => <option key={n} value={n}>{t("read.minutes", { n })}</option>)}
        </select></label>
        <label>{t("read.continuous")}<input type="checkbox" checked={continuous} onChange={e => save({ continuous: e.target.checked })}/></label>
      </>}
    </div>}
    <div className="tf-seek" style={{ "--tf-played": duration ? Math.min(1, elapsed / duration) : 0 } as CSSProperties}><time>{clock(elapsed)}</time><input type="range" min={0} max={duration} step={.1}
      aria-label={t("read.seek")} value={Math.min(duration, elapsed)} onChange={e => jump(+e.target.value)}/>
      <time>−{clock((duration - elapsed) / speed)}</time></div>
    <div className="tf-transport">
      <button disabled={!previous} aria-label={t("read.prev")} onClick={() => previous && go(previous.index)}><TransportIcon kind="prev"/></button>
      <button aria-label={t("read.rewind")} onClick={() => jump(elapsed - 15)}><TransportIcon kind="back"/></button>
      <button className="tf-play" data-tf-toggle aria-label={t(playing ? "read.pause" : "read.play")} onClick={toggle}><TransportIcon kind={playing ? "pause" : "play"}/></button>
      <button aria-label={t("read.forward")} onClick={() => jump(elapsed + 15)}><TransportIcon kind="forward"/></button>
      <button disabled={next === undefined} aria-label={t("script.next")} onClick={() => next !== undefined && go(next)}><TransportIcon kind="next"/></button>
    </div>
    <div className="tf-tools">{(["chapters","marks","settings"] as const).map(key =>
      <button key={key} type="button" data-tf-tool={key} aria-expanded={panel === key} onClick={() => show(panel === key ? null : key)}>
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d={key === "chapters" ? "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01" : key === "marks" ? "M7 4h10v16l-5-4-5 4Z" : "M4 8h9M17 8h3M4 16h3M11 16h9M15 5.5v5M9 13.5v5"} /></svg>
        {t(`read.${key}`)}{key === "settings" ? " · " + (timer || speed + "×") : key === "marks" && marks.length > 0 ? " · " + marks.length : ""}
      </button>)}</div>
  </div>;
}

export function resumeTime(script: ChapterScript, point: ListeningPoint, duration: number) {
  const idx = script.lines.findIndex(l => l.anchor === point.anchor);
  if (idx === -1) return 0;
  const start = script.lines[idx].start;
  return Math.max(start, Math.min(start + point.offset, (script.lines[idx + 1]?.start ?? duration) - .03));
}
