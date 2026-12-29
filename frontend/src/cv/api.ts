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
/** ready ＝ 候補ができて利用者の選択を待っている。saving ＝ 選んだ後、サーバーが登録（と配役）を進めている。 */
export type DraftState = "running" | "suggested" | "ready" | "saving" | "saved" | "failed" | "canceled";
/** 作り始めたときの画面の文脈（割り当てる人物・作り直す声）。下書きと一緒にサーバーが持ち、開き直した画面が続きを出す。 */
export interface DraftContext { narrator?: string; for_person?: { work_id: string; id: string; name: string; series_id: string | null }; replace?: string }
interface Source { chapter: number; quote: number }
export interface Draft {
  profile?: { casting?: { age?: number; gender?: "male" | "female" }; age?: number; gender?: "male" | "female"; age_source?: Source; gender_source?: Source;
    caption: string; model: string; quotes: number } | null;
  id: string; state: DraftState; method: CvMethod;
  input: { name?: string | null; description?: string | null; sample_text?: string | null; candidates?: number | null; variation?: number | null };
  candidates: Candidate[];
  progress: { phase: string; done: number; total: number } | null;
  error: { code: string } | null;
  context: DraftContext;
  /** saved になると入る。 */
  cv_id?: string | null;
  assign_error?: string | null;
}
export interface DraftBody {
  suggest?: boolean;
  method: CvMethod; name?: string; description?: string; sample_text?: string; candidates?: number; variation?: number;
  upload_id?: string; reference_text?: string; rights_confirmed?: boolean; base_voice_id?: string;
  context?: DraftContext;
  /** 置き換える前の下書き（サーバーが捨てる）。 */
  discard?: string;
}
export interface SaveBody {
  name?: string; shelf?: Shelf; series_id?: string | null; candidate?: number; note?: string; replace?: string;
  /** 保存に続けて、この人物に割り当てる（サーバーが続けて行う）。 */
  narrator?: string;
  assign_to?: { work_id: string; character_id: string };
}
export interface PreviewState { state: "none" | "running" | "ready" | "failed"; error: { code: string } | null }
export interface Reference { upload_id: string; seconds: number; rights_basis: RightsBasis }
/** SonicForge に既にある声。 */
export interface SonicVoice { voice_id: string; name: string; method: string; description: string; available: boolean; on_shelf: boolean }
export interface CastRow {
  book_only?: boolean;
  shared_names?: string[];
  direction?: { caption: string; quotes: number };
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
  /** 打った文をその声で読ませ始める（読むのはサーバー）。 */
  preview(id: string, text: string): Promise<PreviewState>;
  previewState(id: string): Promise<PreviewState>;
  previewUrl(id: string): string;
  /** 作りかけの声（作っている・選択待ち・登録中・失敗）。新しい順。 */
  drafts(): Promise<Draft[]>;
  sonicVoices(): Promise<{ voices: SonicVoice[] }>;
  /** 参照音声を預ける。権利の確認は画面で済ませてから呼ぶ（サーバーも確かめる）。 */
  putReference(file: Blob, basis: RightsBasis): Promise<Reference>;
  startDraft(body: DraftBody): Promise<Draft>;
  draft(id: string): Promise<Draft>;
  cancelDraft(id: string): Promise<Draft>;
  discardDraft(id: string): Promise<unknown>;
  candidateUrl(draftId: string, index: number): string;
  /** 選んだ候補で保存を始める。続き（登録・台帳・配役）はサーバーが進め、下書きの状態が saved になる。 */
  saveDraft(id: string, body: SaveBody): Promise<Draft>;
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
    preview: (id, text) => api.post(`${voice(id)}/preview`, { text }),
    previewState: (id) => api.get(`${voice(id)}/preview/state`),
    previewUrl: (id) => api.url(`${voice(id)}/preview?t=${Date.now()}`),
    drafts: async () => (await api.get<{ drafts: Draft[] }>("/cv/drafts")).drafts,
    sonicVoices: () => api.get("/cv/sonic-voices"),
    putReference: (file, basis) => api.request(`/cv/reference?rights_basis=${basis}&rights_confirmed=true`, { method: "PUT", body: file }),
    startDraft: (body) => api.post("/cv/drafts", body),
    draft: (id) => api.get(draft(id)),
    cancelDraft: (id) => api.post(`${draft(id)}/cancel`),
    discardDraft: (id) => api.del(draft(id)),
    candidateUrl: (id, index) => api.url(`${draft(id)}/candidates/${index}/audio`),
    saveDraft: async (id, body) => (await api.post<{ draft: Draft }>(`${draft(id)}/save`, body)).draft,
    castVoices: (workId) => api.get(`/works/${encodeURIComponent(workId)}/speakers/cast-voices`),
    assign: (workId, cid, cvId, dryRun) => api.put(`/works/${encodeURIComponent(workId)}/speakers/characters/${encodeURIComponent(cid)}/voice`, { cv_id: cvId, dry_run: dryRun }),
  };
}
