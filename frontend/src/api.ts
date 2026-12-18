import { connectHost, createPrefs, createRestTransport, type HostBridge, type Prefs, type WaitInfo } from "@forge/kit";
import { createRestCast, type CastApi, type SpeakersOverview } from "./cast/api";
import type { AttentionItem } from "./core/book";
import { createRestCv, type CvApi } from "./cv/api";

export type { AttentionItem };

export type ChapterState = "none" | "running" | "done" | "failed" | "empty";
export interface ChapterInfo { index: number; title: string; part: string | null; chars: number; utterances: number; state: ChapterState }
export type RunState = "idle" | "running" | "stopping" | "paused" | "failed" | "done";
export type Scope = "first" | "all";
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
  id: string; title: string; created: number; state: WorkState; chars: number;
  chapters_total: number; chapters_done: number; attention: number; fake_audio: boolean; progress: Progress;
  /** 話者の解析の状態と要対応の数（本の一覧・詳細だけに付く）。 */
  speakers?: SpeakersOverview;
}
export interface WorkDetail extends WorkSummary {
  format: string;
  ruby_count: number;
  utterances_total: number;
  attention_items: AttentionItem[];
  chapters: ChapterInfo[];
  voice_id: string;
  settings: { batch_size: number; pause_ms: number };
  m4b_ready: boolean;
}
export interface VoiceList { source: "fake" | "default" | "browser"; voices: { id: string; name: string; cv_id?: string }[]; default: string }
export interface GenerateBody { scope: Scope; voice_id?: string; batch_size?: number; pause_ms?: number }
export interface UiPrefs { expert: boolean; locale: string; narrator_voice_id: string; /** 話者の判定に使う LLM の alias。空なら ControlDeck の既定。 */ llm_model: string }
/** ControlDeck に登録された手元の LLM。 */
export interface LlmModel { alias: string; display_name: string; runtime: string; loaded: boolean; thinking: boolean; vision: boolean; context_tokens: number | null }
/** 選べる LLM と、いま使う物。`removed` は、選んでいたのに ControlDeck から無くなっていたモデル（既定に戻した）。 */
export interface LlmChoice { source: "host" | "unavailable" | "demo"; models: LlmModel[]; selected: string; removed: string | null; reason: string | null }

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
  importFile(file: File): Promise<WorkDetail>;
  importSample?(): Promise<WorkDetail>;
  detail(id: string): Promise<WorkDetail>;
  renameWork(id: string, title: string): Promise<WorkDetail>;
  deleteWork(id: string): Promise<void>;
  resolve(id: string, itemId: string, options?: { reading?: string; sameKind?: boolean }): Promise<WorkDetail>;
  renameChapter(id: string, index: number, title: string): Promise<WorkDetail>;
  mergeChapter(id: string, index: number): Promise<WorkDetail>;
  generate(id: string, body: GenerateBody): Promise<WorkDetail>;
  stop(id: string): Promise<WorkDetail>;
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
    detail: (id) => api.get(work(id)),
    renameWork: (id, title) => api.put(`${work(id)}/title`, { title }),
    deleteWork: async (id) => { await api.del(work(id)); },
    resolve: (id, itemId, options = {}) => api.post(`${work(id)}/attention`, { id: itemId, reading: options.reading ?? null, same_kind: Boolean(options.sameKind) }),
    renameChapter: (id, index, title) => api.put(`${work(id)}/chapters/${index}`, { title }),
    mergeChapter: (id, index) => api.post(`${work(id)}/chapters/${index}/merge`),
    generate: (id, body) => api.post(`${work(id)}/generate`, body),
    stop: (id) => api.post(`${work(id)}/stop`),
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
