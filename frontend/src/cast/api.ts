/** 「人物と声」（M1）が使うサーバーの口。backend/speakers/routes.py の形をそのまま写す
 *  （`/api/works/{id}/speakers/…`）。試し版は demo/cast.ts が同じ形の答えをブラウザの中で作る。 */
import type { Transport } from "@forge/kit";

export type AnalysisState = "none" | "queued" | "running" | "interrupted" | "failed" | "succeeded";
export type Stage = "cast" | "attribution" | "style" | "disguise" | "tracking" | "finish";
export interface StageStats { calls: number; sec: number }
/** 動いている間だけ付く。本番はサーバーが数え、残りは測ってある段だけの合計（無ければ null）。 */
export interface AnalysisProgress { value: number | null; rest_sec: number | null; step: number; steps: number }
export interface AnalysisConfig { tracking?: boolean; attention_threshold?: number; parallel?: number }
export interface AnalysisStatus {
  work_id: string;
  state: AnalysisState;
  run_id?: string;
  stage?: string;
  stage_index?: number;
  stages?: string[];
  calls?: number;
  /** モデルの呼び出しにかかった秒の合計（壁時計ではない）。 */
  seconds?: number;
  per_stage?: Record<string, StageStats>;
  error?: string | null;
  can_resume?: boolean;
  /** 順番待ち（queued）のとき、前にいる本の数。 */
  ahead?: number;
  /** 止める依頼を受けた（いまの呼び出しが終わると止まる）。 */
  stop_requested?: boolean;
  progress?: AnalysisProgress;
  /** 解析の後で本文の区切りが変わった。 */
  stale?: boolean;
  config?: AnalysisConfig;
  /** この解析が使う LLM。`alias` が空なら ControlDeck の既定。`waking` は、止まっていたモデルを Host が起こしている間。
   *  `removed` は、選んでいたのに ControlDeck から無くなっていて既定に戻したモデル。 */
  /** 別の機械が使えない（ゲーム中・枠が埋まっている）間、解析は自分で待って再試行する。`retry_in_sec` は次の再試行まで。 */
  waiting?: { retry_in_sec: number; reason: string; attempt: number; waited_sec: number; limit_sec: number } | null;
  /** 解析を止めないためにしたこと（件数と段の名前だけ）。空なら出さない。 */
  degraded?: { no_think_resends: number; split: number; too_long: number; unjudged: number; unjudged_items?: { stage: string; label: string; reason: string }[] } | null;
  llm?: { alias: string; display_name: string; removed: string | null; thinking: boolean | null; waking: boolean };
  summary?: { hintbook?: string; degraded?: AnalysisStatus["degraded"]; lines?: number; attention?: number; attention_quotes?: number; calls?: number; sec?: number } | null;
}
export interface StageEstimate { stage: Stage; calls: number; seconds: number | null; basis: string | null }
export interface Estimate {
  quotes: number; chunks: number; tracking: boolean; stages: StageEstimate[]; calls: number;
  /** 測っていない段が 1 つでもあると null。 */
  seconds: number | null;
}

/** 本棚・本の詳細に付く、話者の解析の要約。`attention` は台詞（括弧）の数。 */
export interface SpeakersOverview { state: AnalysisState; stale: boolean; attention: number; lines: number }

export const SPECIAL = ["_unknown", "_multi", "_none"] as const;
export interface Ref { id: string; name: string }
export type AttentionKind = "ensemble" | "unknown" | "low_confidence" | "neighbor_of_correction";
export interface Evidence { quote: string; pos?: number }
/** 発話 1 つぶんの答え。長い台詞（1 つの括弧）は複数の発話に分かれ、同じ qid を持つ。 */
export interface RawLine {
  cv_ids?: string[];
  utt_id: string; qid: string; idx: number; chapter: number; text: string;
  speaker: Ref | null; persona: Ref | null; reveal_utt: string | null;
  confidence: number; source: string; human: boolean | number;
  needs_attention: AttentionKind | null; suspect_from: string | null;
  evidence: Evidence[]; voice_subject: string;
}
/** `total` は発話の数、`quotes` は台詞（括弧 1 つ）の数。 */
export interface LineList { ensembles?: number; total: number; quotes: number; offset?: number; lines: RawLine[] }
export interface LineQuery { quote_utt?: string; chapter?: number; attention?: boolean; speaker?: string; human?: boolean; offset?: number; limit?: number }

export type VoicePolicy = "identity" | "appearance_then_identity" | "per_persona";
export interface Fingerprint { first_person: string[]; endings: string[]; calls?: [string, string][]; example: string; lines: number }
export interface Character {
  id: string; name: string; aliases: string[]; note: string; origin: "auto" | "human" | "ledger";
  merged_into: string | null; voice_policy: VoicePolicy; fingerprint: Fingerprint | null;
  merged: Ref[]; lines: number; human_lines: number; attention_lines: number; /** 要対応の台詞（括弧）の数。 */ attention_quotes: number; personas: (Ref | null)[];
}
/** 別の声で読み直しになる量（統合・分離・声の方針・直しのたびに返る）。 */
export interface Impact { lines: number; chars: number; seconds: number | null; applied?: boolean }
/** `suspects` は周りで候補になった発話、`suspect_quotes` はその台詞の数。話者が変わらない直しでは 0。 */
export interface CorrectResult { line: RawLine; rebuild: Impact; suspects: string[]; suspect_quotes: number }
export interface CorrectBody { cv_ids?: string[]; speaker: string; persona?: string; clear_persona?: boolean }
export interface VoicePlan { subjects: { id: string; name: string; lines: number }[] }
export interface Series { id: string; title: string; author: string }
export interface LedgerEntry { name: string; aliases: string[]; note: string; voice_policy: VoicePolicy; personas: string[]; corrections: number }
/** 台詞の前後（地の文つき）。 */
export interface ContextPiece { nearby?: string[]; nearby_uncast?: string[]; kind: "narration" | "line"; text: string; speaker?: string; target?: boolean }

export interface LineUp { line: { work_id: string; position: number }[]; /** 列に入れられなかった本。 */ refused: { work_id: string; code: string }[] }

export interface CastApi {
  status(workId: string): Promise<AnalysisStatus>;
  estimate(workId: string, tracking: boolean): Promise<Estimate>;
  start(workId: string, body: AnalysisConfig & { fresh?: boolean }): Promise<AnalysisStatus>;
  /** 何冊かをまとめて列に入れる。サーバーが 1 冊ずつ続けて調べる（調べ終えた本は調べ直し、止まった本は続きから）。 */
  startMany(workIds: string[]): Promise<LineUp>;
  /** 止める。順番待ちの本は列から外れる。 */
  stop(workId: string): Promise<AnalysisStatus>;
  lines(workId: string, query?: LineQuery): Promise<LineList>;
  attention(workId: string, limit?: number): Promise<LineList>;
  correct(workId: string, uttId: string, body: CorrectBody): Promise<CorrectResult>;
  revert(workId: string, uttId: string): Promise<{ rebuild: Impact }>;
  characters(workId: string): Promise<{ characters: Character[] }>;
  createCharacter(workId: string, name: string): Promise<{ id: string; name: string }>;
  updateCharacter(workId: string, id: string, body: { name?: string; aliases?: string[]; note?: string }): Promise<unknown>;
  merge(workId: string, into: string, from: string, dryRun: boolean): Promise<Impact>;
  split(workId: string, id: string, dryRun: boolean): Promise<Impact>;
  setPolicy(workId: string, id: string, policy: VoicePolicy, dryRun: boolean): Promise<Impact>;
  voicePlan(workId: string): Promise<VoicePlan>;
  listSeries(): Promise<Series[]>;
  /** 作って、その本を入れる（1 回の要求。サーバーが続けて行う）。 */
  createSeries(title: string, author: string, workId?: string): Promise<Series>;
  setSeries(workId: string, seriesId: string | null): Promise<unknown>;
  ledger(seriesId: string): Promise<{ series: Series; characters: LedgerEntry[] }>;
  syncLedger(workId: string): Promise<{ characters: number }>;
  /** この本が入っているシリーズ（無ければ null）。 */
  seriesOf(workId: string): Promise<string | null>;
  /** 台詞の前後を地の文つきで返す（前 4・後 2 の発話）。 */
  context(workId: string, uttId: string): Promise<ContextPiece[]>;
}

export function createRestCast(api: Transport): CastApi {
  const base = (id: string) => `/works/${encodeURIComponent(id)}/speakers`;
  const query = (values: Record<string, string | number | boolean | undefined>) => {
    const parts = Object.entries(values).filter(([, value]) => value !== undefined).map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`);
    return parts.length ? `?${parts.join("&")}` : "";
  };
  const person = (id: string, cid: string) => `${base(id)}/characters/${encodeURIComponent(cid)}`;
  return {
    status: (id) => api.get(`${base(id)}/analysis`),
    estimate: (id, tracking) => api.get(`${base(id)}/analysis/estimate${query({ tracking })}`),
    start: (id, body) => api.post(`${base(id)}/analysis`, body),
    startMany: (ids) => api.post("/speakers/line", { work_ids: ids }),
    stop: (id) => api.post(`${base(id)}/analysis/stop`),
    lines: (id, q = {}) => api.get(`${base(id)}/lines${query({ ...q })}`),
    attention: (id, limit = 200) => api.get(`${base(id)}/attention${query({ limit })}`),
    correct: (id, utt, body) => api.put(`${base(id)}/lines/${encodeURIComponent(utt)}`, body),
    revert: (id, utt) => api.del(`${base(id)}/lines/${encodeURIComponent(utt)}`),
    characters: (id) => api.get(`${base(id)}/characters`),
    createCharacter: (id, name) => api.post(`${base(id)}/characters`, { name }),
    updateCharacter: (id, cid, body) => api.put(person(id, cid), body),
    merge: (id, into, from, dryRun) => api.post(`${base(id)}/characters/merge`, { into, from, dry_run: dryRun }),
    split: (id, cid, dryRun) => api.post(`${person(id, cid)}/split${query({ dry_run: dryRun })}`),
    setPolicy: (id, cid, policy, dryRun) => api.put(`${person(id, cid)}/voice-policy`, { policy, dry_run: dryRun }),
    voicePlan: (id) => api.get(`${base(id)}/voice-plan`),
    listSeries: () => api.get("/series"),
    createSeries: (title, author, workId) => api.post("/series", { title, author, ...(workId ? { work_id: workId } : {}) }),
    setSeries: (id, seriesId) => api.put(`/works/${encodeURIComponent(id)}/series`, { series_id: seriesId }),
    ledger: (seriesId) => api.get(`/series/${encodeURIComponent(seriesId)}/ledger`),
    syncLedger: (id) => api.post(`${base(id)}/ledger/sync`),
    seriesOf: async (id) => (await api.get<{ series_id: string | null }>(`/works/${encodeURIComponent(id)}/series`)).series_id,
    context: async (id, utt) => (await api.get<{ pieces: ContextPiece[] }>(`${base(id)}/lines/${encodeURIComponent(utt)}/context`)).pieces,
  };
}
