import { connectHost, createPrefs, createRestTransport, type HostBridge, type Prefs, type WaitInfo } from "@forge/kit";
import { createRestCast, type CastApi, type SpeakersOverview } from "./cast/api";
import type { AttentionItem } from "./core/book";
import { createRestCv, type CvApi } from "./cv/api";
import { createRestFlow, type FlowApi, type FlowBrief } from "./flow/api";

export type { AttentionItem };

export type ChapterState = "none" | "running" | "done" | "failed" | "empty";
/** `playable`: 聞ける音声がある。`outdated`: それは話し手や声を変える前の読み上げ（新しい読み上げが出来るまで残る）。 */
export interface ChapterInfo { anchor?: number | null; index: number; title: string; part: string | null; chars: number; utterances: number; state: ChapterState; playable?: boolean; outdated?: boolean }
/** 聞ける章（いまの読み上げか、その前の読み上げがある）。 */
export const canPlay = (chapter: Pick<ChapterInfo, "state" | "playable"> | null | undefined): boolean => Boolean(chapter && (chapter.state === "done" || chapter.playable));
export type RunState = "idle" | "running" | "stopping" | "paused" | "failed" | "done";
/** 前に頼んだ範囲（進み具合に付く。頼むのは制作の流れ: flow/api.ts）。 */
export type Scope = "first" | "all" | "chapter";
export interface ListeningPoint { book_end?: boolean; chapter: number; anchor: number; seconds: number; offset: number }
export interface Listening { volume?: number; position?: ListeningPoint; marks?: ListeningPoint[]; size?: number; speed?: number; continuous?: boolean }
export interface ScriptLine { ensemble?: boolean; anchor: number; can_correct: boolean; id: string; start: number; kind: string; speaker: string | null; text: string; voice: string; edited: boolean }
export interface ChapterScript { revision: string; lines: ScriptLine[]; /** 話し手や声を変える前の読み上げ（聞けるが、行ごとの録り直しはできない）。 */ outdated?: boolean }
export interface Narration { voice_id?: string; use_cast?: boolean }
export interface Progress {
  state: RunState;
  scope: Scope;
  chapter_now: number | null;
  chapters_done: number;
  chapters_target: number;
  utterances_done: number;
  utterances_target: number;
  /** いまの範囲の残りの見込み（秒）。実測が無い間は null。 */
  eta_sec: number | null;
  /** 残り全部の見込み（秒）。実測が無い間は null。 */
  rest_sec: number | null;
  wait: WaitInfo | null;
  error: { code: string; message?: string } | null;
}
export type WorkState = "imported" | "generating" | "paused" | "partial" | "done" | "failed";
export interface WorkSummary {
  has_position?: boolean;
  playable?: boolean;
  finished?: boolean;
  id: string; title: string; created: number; state: WorkState; chars: number;
  chapters_total: number; chapters_done: number; attention: number; fake_audio: boolean; progress: Progress;
  /** 話者の解析の状態と要対応の数（本の一覧・詳細だけに付く）。 */
  speakers?: SpeakersOverview;
  /** 制作の流れの要約（本棚で、本ごとの進みを工程で見せる）。 */
  flow?: FlowBrief;
}
export interface WorkDetail extends WorkSummary {
  listening?: Listening;
  format: string;
  ruby_count: number;
  utterances_total: number;
  attention_items: AttentionItem[];
  chapters: ChapterInfo[];
  voice_id: string;
  use_cast?: boolean | null;
  preview_chapters?: number;
  voice_pinned?: boolean;
  cast_lines?: number;
  settings: { batch_size: number; pause_ms: number };
  m4b_ready: boolean;
  /** M4B はサーバーのジョブが作る。ready になったら受け取れる。 */
  m4b?: { state: "none" | "building" | "ready" | "failed" | "interrupted"; error: { code: string } | null };
}
/** 取り込みもサーバーのジョブ。長い本は running で返り、状態を読んで待つ。 */
export interface ImportStatus { id: string; name: string; state: "running" | "done" | "failed"; work_id: string | null; error: { code: string } | null }
/** いま動いている・利用者を待っている作業（どの画面からでも見える）。 */
export interface ActivityItem {
  /** `flow` は制作の流れ（本 1 冊の実行）。知らない種類が来ても、1 行として出す。 */
  kind: "import" | "flow" | "narration" | "analysis" | "m4b" | "voice" | "autocast" | string; id: string; title: string;
  state: "running" | "queued" | "paused" | "failed" | "waiting_choice" | string; progress: number | null;
  /** `flow` のとき: いまの工程と、頼んだ範囲。 */
  step?: string; from?: string; to?: string;
  work_id?: string; draft_id?: string; phase?: string; stopping?: boolean; /** 順番待ち（queued）のとき、前にいる本の数。 */ ahead?: number | null; error?: { code: string; message?: string } | null;
}
export interface Activity { items: ActivityItem[]; running: number; attention: number }
/** おまかせ配役（主な人物の声をサーバーがまとめて作って割り当てる。既に声のある人物には触らない）。 */
export interface Autocast {
  state: "none" | "running" | "stopping" | "done" | "failed" | "interrupted";
  phase: "" | "narrator" | "profiling" | "voicing";
  done: number; total: number;
  /** いま作っている人物の名前（無ければ空）。 */
  now: string;
  made: { character_id: string; name: string; cv_id: string; cv_name: string }[];
  skipped: { character_id: string; name: string; reason: "shared_name" | "voice_failed" | "stopped" | string }[];
  /** まだ声が無く、対象になる主な人物の数。 */
  targets: number;
  /** 次の 1 回で声を作る人数（台詞の 9 割に声が付くまで）。 */
  next: number;
  error: { code: string } | null;
}
export interface VoiceList { source: "fake" | "default" | "browser"; voices: { id: string; name: string; cv_id?: string }[]; default: string }
export interface GenerateBody { scope: "chapter"; rebuild_line?: string; edit?: { chapter: number; revision: string; line: string; voice_id?: string; reset?: boolean }; voice_id?: string }
export interface UiPrefs { expert: boolean; locale: string; narrator_voice_id: string; /** 話者の判定に使う LLM の alias。空なら ControlDeck の既定。 */ llm_model: string }
/** ControlDeck に登録された手元の LLM。 */
export interface LlmModel { alias: string; display_name: string; runtime: string; loaded: boolean; thinking: boolean; vision: boolean; context_tokens: number | null; /** 話者の判定を測った正解率（0〜1）。測っていなければ null。 */ accuracy?: number | null }
/** 選べる LLM と、いま使う物。`removed` は、選んでいたのに ControlDeck から無くなっていたモデル（既定に戻した）。 */
export interface LlmChoice { source: "host" | "unavailable" | "demo"; models: LlmModel[]; selected: string; /** 測った中で一番正確なモデル。選んでいないときはこれを使う。無ければ空。 */ recommended?: string; removed: string | null; reason: string | null }

/** 章をその場で読み上げる口（試しの声）。本番は章ごとの音声ファイルを <audio> で鳴らす。 */
export interface Speaker {
  supported(): boolean;
  /** 読み上げを始める。1 行読むたびに onLine(いまの行, 番号, 全体)。終わると解決する。 */
  play(workId: string, chapter: number, voiceId: string, onLine: (text: string, index: number, total: number) => void): Promise<void>;
  preview(voiceId: string): void;
  /** 音が出せず、文字だけ進めているか。 */
  silent(): boolean;
  stop(): void;
}

/** 画面が使うサーバーの口。本番は REST（backend/app.py）、試し版はブラウザの中だけで同じ答えを返す。 */
export interface Backend {
  demo: boolean;
  host: HostBridge;
  prefs: Prefs<UiPrefs>;
  voices(): Promise<VoiceList>;
  llmModels(): Promise<LlmChoice>;
  list(): Promise<WorkSummary[]>;
  /** 読み取りが短ければ本が、長ければ取り込みの状態（`import`）が返る。どちらでも、サーバーは最後まで読む。 */
  importFile(file: File): Promise<WorkDetail | { import: ImportStatus }>;
  imports(): Promise<ImportStatus[]>;
  importStatus(id: string): Promise<ImportStatus>;
  dismissImport(id: string): Promise<unknown>;
  activity(): Promise<Activity>;
  /** 試し版だけ: いろいろな進み具合の本を並べる（画面の確認用）。 */
  seedShelf?(): Promise<void>;
  importSample?(): Promise<WorkDetail>;
  detail(id: string): Promise<WorkDetail>;
  renameWork(id: string, title: string): Promise<WorkDetail>;
  deleteWork(id: string): Promise<void>;
  resolve(id: string, itemId: string, options?: { reading?: string; sameKind?: boolean }): Promise<WorkDetail>;
  renameChapter(id: string, index: number, title: string): Promise<WorkDetail>;
  mergeChapter(id: string, index: number): Promise<WorkDetail>;
  listen?(id: string, patch: Listening): Promise<Listening>;
  script?(id: string, index: number): Promise<ChapterScript>;
  narration?(id: string, body: Narration): Promise<WorkDetail>;
  /** 行ごとの取り直し（台本の 1 行）。本を通して作るのは `flow`。 */
  generate(id: string, body: GenerateBody): Promise<WorkDetail>;
  stop(id: string): Promise<WorkDetail>;
  /** おまかせ配役の結果（作った声・見送った人物）。始めるのは `flow`。 */
  autocast?: { get(id: string): Promise<Autocast> };
  /** 制作の流れ: 範囲を選んで頼む・止める・続きから・順番待ち。 */
  flow: FlowApi;
  audioUrl?(id: string, index: number): string;
  m4bUrl?(id: string): string;
  speaker?: Speaker;
  /** 人物と声（M1）: 話者の解析・台詞の直し・人物の整理・声の方針・シリーズの台帳。 */
  cast: CastApi;
  /** CV スタジオ: 声を作る・試聴・棚・人物への割り当て。 */
  cv: CvApi;
}

export function createRestBackend(): Backend {
  const host = connectHost({ title: "TaleForge" });
  const api = createRestTransport({ prefix: "/api", host });
  const work = (id: string) => `/works/${encodeURIComponent(id)}`;
  return {
    demo: false,
    host,
    prefs: createPrefs<UiPrefs>({
      defaults: { expert: false, locale: "", narrator_voice_id: "", llm_model: "" },
      load: async () => { await host.ready; return api.get<UiPrefs>("/ui/preferences"); },
      save: (value) => api.put("/ui/preferences", value),
    }),
    voices: () => api.get("/voices"),
    llmModels: () => api.get("/llm-models"),
    list: () => api.get("/works"),
    // 本体はそのまま送る（multipart にしない）。権利の確認は画面で済ませてから呼ぶ。
    importFile: (file) => api.request(`/works/import?name=${encodeURIComponent(file.name)}&rights_confirmed=true`, { method: "PUT", body: file }),
    imports: async () => (await api.get<{ imports: ImportStatus[] }>("/imports")).imports,
    importStatus: (id) => api.get(`/imports/${encodeURIComponent(id)}`),
    dismissImport: (id) => api.del(`/imports/${encodeURIComponent(id)}`),
    activity: () => api.get("/activity"),
    detail: (id) => api.get(work(id)),
    renameWork: (id, title) => api.put(`${work(id)}/title`, { title }),
    deleteWork: async (id) => { await api.del(work(id)); },
    resolve: (id, itemId, options = {}) => api.post(`${work(id)}/attention`, { id: itemId, reading: options.reading ?? null, same_kind: Boolean(options.sameKind) }),
    renameChapter: (id, index, title) => api.put(`${work(id)}/chapters/${index}`, { title }),
    mergeChapter: (id, index) => api.post(`${work(id)}/chapters/${index}/merge`),
    listen: (id, patch) => api.put(`${work(id)}/listening`, patch),
    script: (id, index) => api.get(`${work(id)}/chapters/${index}/script`),
    narration: (id, body) => api.put(`${work(id)}/narration`, body),
    generate: (id, body) => api.post(`${work(id)}/generate`, body),
    stop: (id) => api.post(`${work(id)}/stop`),
    autocast: { get: (id) => api.get(`${work(id)}/autocast`) },
    flow: createRestFlow(api),
    audioUrl: (id, index) => api.url(`${work(id)}/chapters/${index}/audio`),
    m4bUrl: (id) => api.url(`${work(id)}/m4b`),
    cast: createRestCast(api),
    cv: createRestCv(api),
  };
}

let current: Backend | null = null;
export function setBackend(backend: Backend): void { current = backend; }
export function backend(): Backend {
  if (!current) throw new Error("backend is not set");
  return current;
}
