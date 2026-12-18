/** CV スタジオが使うサーバーの口。backend/cv/routes.py の形をそのまま写す。
 *  試し版は demo/cv.ts が同じ形の答えをブラウザの中で作る。 */
import type { Transport } from "@forge/kit";
import type { Impact, Series } from "../cast/api";

export type CvMethod = "description" | "reference" | "existing";
/** 参照音声について利用者が申告する権利。 */
export type RightsBasis = "own_voice" | "licensed" | "synthetic";
export type Shelf = "library" | "series";
export interface Way { available: boolean; reason: string | null }
export interface Capabilities {
  fake: boolean;
  methods: Record<CvMethod, Way>;
  rights: RightsBasis[];
  default_sample_text: string;
  limits: { candidates: number; reference_seconds: [number, number]; reference_bytes: number };
}
/** 保存した声（CV）。声そのものは SonicForge にあり、ここは名前・棚・作り方・試聴の音を持つ。 */
export interface Cv {
  id: string; name: string; shelf: Shelf; series_id: string | null; method: CvMethod;
  description: string; sample_text: string; base_voice_id: string | null; voice_id: string;
  /** 声を差し替えるたびに 1 つ上がる。 */
  rev: number;
  rights_basis: string; rights_confirmed: boolean; note: string; fake: boolean; has_sample: boolean;
  /** この声を使っている人物（配役）の数。 */
  used_by: number; created: number; updated: number;
}
export interface CvList { voices: Cv[]; series: Series[]; fake: boolean }
export interface Candidate {
  index: number; seconds: number;
  /** SonicForge が採点して選んだ 1 本。 */
  recommended: boolean; checked: boolean; issues: string[];
}
export type DraftState = "running" | "ready" | "failed" | "canceled";
export interface Draft {
  id: string; state: DraftState; method: CvMethod;
  input: { name?: string | null; description?: string | null; sample_text?: string | null; candidates?: number | null; variation?: number | null };
  candidates: Candidate[];
  progress: { phase: string; done: number; total: number } | null;
  error: { code: string } | null;
}
export interface DraftBody {
  method: CvMethod; name?: string; description?: string; sample_text?: string; candidates?: number; variation?: number;
  upload_id?: string; reference_text?: string; rights_confirmed?: boolean; base_voice_id?: string;
}
export interface SaveBody { name?: string; shelf?: Shelf; series_id?: string | null; candidate?: number; note?: string; replace?: string }
export interface Reference { upload_id: string; seconds: number; rights_basis: RightsBasis }
/** SonicForge に既にある声。 */
export interface SonicVoice { voice_id: string; name: string; method: string; description: string; available: boolean; on_shelf: boolean }
export interface CastRow {
  id: string; name: string; lines: number;
  cv: { id: string; name: string; rev: number; shelf: Shelf; series_id: string | null } | null;
  /** どこの配役が効いているか（シリーズ／この本だけ）。 */
  via: "series" | "work" | null;
  matched_by: "name" | "alias" | "ledger" | null;
}
export interface CastVoices {
  work_id: string;
  scope: { kind: "series" | "work"; series_id: string | null; title: string | null };
  characters: CastRow[];
  /** 台詞があって、声がまだ決まっていない人物の数。 */
  unassigned: number;
}

export interface CvApi {
  capabilities(): Promise<Capabilities>;
  list(): Promise<CvList>;
  update(id: string, body: { name?: string; note?: string; shelf?: Shelf; series_id?: string | null }): Promise<Cv>;
  remove(id: string, dryRun: boolean): Promise<{ characters: number; applied: boolean }>;
  /** 保存した声の見本。押されるまで取りに行かない。 */
  sampleUrl(cv: Cv): string;
  /** 打った文をその声で読む。 */
  preview(id: string, text: string): Promise<string>;
  sonicVoices(): Promise<{ voices: SonicVoice[] }>;
  /** 参照音声を預ける。権利の確認は画面で済ませてから呼ぶ（サーバーも確かめる）。 */
  putReference(file: Blob, basis: RightsBasis): Promise<Reference>;
  startDraft(body: DraftBody): Promise<Draft>;
  draft(id: string): Promise<Draft>;
  cancelDraft(id: string): Promise<Draft>;
  discardDraft(id: string): Promise<unknown>;
  candidateUrl(draftId: string, index: number): string;
  saveDraft(id: string, body: SaveBody): Promise<Cv>;
  castVoices(workId: string): Promise<CastVoices>;
  assign(workId: string, characterId: string, cvId: string | null, dryRun: boolean): Promise<Impact>;
}

export function createRestCv(api: Transport): CvApi {
  const voice = (id: string) => `/cv/voices/${encodeURIComponent(id)}`;
  const draft = (id: string) => `/cv/drafts/${encodeURIComponent(id)}`;
  return {
    capabilities: () => api.get("/cv/capabilities"),
    list: () => api.get("/cv/voices"),
    update: (id, body) => api.put(voice(id), body),
    remove: (id, dryRun) => api.del(`${voice(id)}?dry_run=${dryRun}`),
    sampleUrl: (cv) => api.url(`${voice(cv.id)}/sample?rev=${cv.rev}`),
    preview: async (id, text) => { await api.post(`${voice(id)}/preview`, { text }); return api.url(`${voice(id)}/preview?t=${Date.now()}`); },
    sonicVoices: () => api.get("/cv/sonic-voices"),
    putReference: (file, basis) => api.request(`/cv/reference?rights_basis=${basis}&rights_confirmed=true`, { method: "PUT", body: file }),
    startDraft: (body) => api.post("/cv/drafts", body),
    draft: (id) => api.get(draft(id)),
    cancelDraft: (id) => api.post(`${draft(id)}/cancel`),
    discardDraft: (id) => api.del(draft(id)),
    candidateUrl: (id, index) => api.url(`${draft(id)}/candidates/${index}/audio`),
    saveDraft: (id, body) => api.post(`${draft(id)}/save`, body),
    castVoices: (workId) => api.get(`/works/${encodeURIComponent(workId)}/speakers/cast-voices`),
    assign: (workId, cid, cvId, dryRun) => api.put(`/works/${encodeURIComponent(workId)}/speakers/characters/${encodeURIComponent(cid)}/voice`, { cv_id: cvId, dry_run: dryRun }),
  };
}
