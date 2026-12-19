/** 試し版の CV スタジオのサーバー役。backend/cv/service.py と同じ形の答えを、ブラウザの中だけで作る。
 *  声は作らない。候補の音は高さの違う試験用の音（偽物と画面に明記）。決まりは本番と同じ:
 *  参照音声は権利の確認が無いと受け取らない・保存するまで棚に入らない・配役の鍵は シリーズ（無ければ本）／人物の名前・
 *  変える前に「別の声で読み直しになる量」を返す。 */
import { ForgeError } from "@forge/kit";
import type { CastApi, Impact } from "../cast/api";
import type { Candidate, Capabilities, CastRow, CastVoices, Cv, CvApi, CvMethod, Draft, DraftBody, RightsBasis, SonicVoice } from "../cv/api";

const SAMPLE = "こんにちは。今日はいい天気ですね。少し歩いて、それからお茶にしましょうか。";
const SEEDS = [1101, 2202, 3303, 4404, 5505, 6606];
const fail = (code: string, status = 422): never => { throw new ForgeError(code, "", status); };
let serial = 0;
const id = (prefix: string): string => `${prefix}${(serial += 1).toString(16).padStart(6, "0")}`;

/** 高さの違う短い音（WAV の data URL）。声の代わりであることが聞いて分かる。 */
function tone(seed: number, seconds = 1.2): string {
  const rate = 8000, n = Math.floor(rate * seconds), hz = 180 + (seed % 9) * 35;
  const view = new DataView(new ArrayBuffer(44 + n * 2));
  const ascii = (offset: number, text: string) => { for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i)); };
  ascii(0, "RIFF"); view.setUint32(4, 36 + n * 2, true); ascii(8, "WAVEfmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
  view.setUint16(22, 1, true); view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  ascii(36, "data"); view.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i += 1) {
    const fade = Math.min(1, i / 400, (n - i) / 400);
    view.setInt16(44 + i * 2, Math.round(6000 * fade * Math.sin((2 * Math.PI * hz * i) / rate) * (0.6 + 0.4 * Math.sin((2 * Math.PI * 3 * i) / rate))), true);
  }
  let binary = "";
  for (const byte of new Uint8Array(view.buffer)) binary += String.fromCharCode(byte);
  return `data:audio/wav;base64,${btoa(binary)}`;
}

interface DemoDraft { draft: Draft; body: DraftBody; seeds: number[]; basis: string; voiceId: string | null; timer: number }

export function createDemoCv(cast: CastApi): CvApi {
  const voices = new Map<string, Cv & { seedTone: number }>();
  const drafts = new Map<string, DemoDraft>();
  const uploads = new Map<string, { seconds: number; basis: RightsBasis }>();
  const bindings = new Map<string, string>();   // "series:<id>|名前" or "work:<id>|名前" -> cv id
  const sonic: SonicVoice[] = [
    { voice_id: "voice:demo-0001", name: "見本の声 A（試験用）", method: "design", description: "28歳の女性。明るく、はきはき話す。", available: true, on_shelf: false },
    { voice_id: "voice:demo-0002", name: "見本の声 B（試験用）", method: "design", description: "52歳の男性。低く、ゆっくり話す。", available: true, on_shelf: false },
  ];
  const used = (cvId: string): number => [...bindings.values()].filter((value) => value === cvId).length;
  const pub = (item: Cv): Cv => ({ ...item, used_by: used(item.id) });
  const get = (cvId: string) => voices.get(cvId) ?? fail("unknown_cv", 404);
  const caps: Capabilities = {
    fake: true, rights: ["own_voice", "licensed", "synthetic"], default_sample_text: SAMPLE,
    methods: { description: { available: true, reason: null }, reference: { available: true, reason: null }, existing: { available: true, reason: null } },
    limits: { candidates: 6, reference_seconds: [2, 60], reference_bytes: 20 * 1024 * 1024 },
  };
  const scopes = async (workId: string): Promise<string[]> => {
    const sid = await cast.seriesOf(workId);
    return [...(sid ? [`series:${sid}`] : []), `work:${workId}`];
  };
  /** 人物 → 効いている配役（シリーズが先、次にこの本）。名前・別名・まとめた名前・台帳の別名で引く。 */
  const resolve = async (workId: string): Promise<Map<string, { cvId: string; key: string; by: CastRow["matched_by"]; scope: string }>> => {
    const out = new Map<string, { cvId: string; key: string; by: CastRow["matched_by"]; scope: string }>();
    const list = await scopes(workId);
    const ledger = new Map<string, string>();
    if (list[0].startsWith("series:")) {
      for (const entry of (await cast.ledger(list[0].slice(7))).characters) for (const name of [entry.name, ...entry.aliases]) if (!ledger.has(name)) ledger.set(name, entry.name);
    }
    for (const person of (await cast.characters(workId)).characters) {
      const names = [person.name, ...person.aliases, ...person.merged.map((member) => member.name)];
      for (const scope of list) {
        let hit = names.find((name) => bindings.has(`${scope}|${name}`));
        let by: CastRow["matched_by"] = hit === person.name ? "name" : "alias";
        if (!hit && scope.startsWith("series:")) { hit = names.map((name) => ledger.get(name)).find((name) => name && bindings.has(`${scope}|${name}`)); by = "ledger"; }
        if (hit) { out.set(person.id, { cvId: bindings.get(`${scope}|${hit}`)!, key: `${scope}|${hit}`, by, scope }); break; }
      }
    }
    return out;
  };

  const finish = (entry: DemoDraft): void => {
    const many = entry.body.method === "description";
    const candidates: Candidate[] = entry.seeds.map((_seed, index) => ({ index: index + 1, seconds: 1.2, recommended: index === 0, checked: many, issues: [] }));
    entry.draft = { ...entry.draft, state: "ready", candidates, progress: null };
  };

  const self: CvApi = {
    capabilities: async () => caps,
    list: async () => ({ voices: [...voices.values()].map(pub).reverse(), series: await cast.listSeries(), fake: true }),
    async update(cvId, body) {
      const item = get(cvId);
      if (body.name !== undefined) item.name = body.name.trim() || fail("name_required");
      if (body.note !== undefined) item.note = body.note;
      if (body.shelf) { item.shelf = body.shelf; item.series_id = body.shelf === "series" ? body.series_id ?? item.series_id : null; }
      return pub(item);
    },
    async remove(cvId, dryRun) {
      get(cvId);
      const keys = [...bindings].filter(([, value]) => value === cvId).map(([key]) => key);
      if (!dryRun) { for (const key of keys) bindings.delete(key); voices.delete(cvId); }
      return { characters: keys.length, applied: !dryRun };
    },
    sampleUrl: (item) => tone(voices.get(item.id)?.seedTone ?? 0),
    preview: async (cvId) => { get(cvId); return { state: "ready", error: null }; },
    previewState: async (cvId) => { get(cvId); return { state: "ready", error: null }; },
    previewUrl: (cvId) => tone(voices.get(cvId)?.seedTone ?? 0, 2),
    drafts: async () => [...drafts.values()].map((entry) => entry.draft).filter((draft) => draft.state !== "saved" && draft.state !== "canceled").reverse(),
    sonicVoices: async () => ({ voices: sonic.map((item) => ({ ...item, on_shelf: [...voices.values()].some((saved) => saved.voice_id === item.voice_id) })) }),
    async putReference(file, basis) {
      if (!caps.rights.includes(basis)) fail("voice_rights_required");
      if (file.size > caps.limits.reference_bytes) fail("reference_too_large", 413);
      if (file.size < 2000) fail("reference_too_short");
      const upload = id("up");
      const seconds = Math.min(60, Math.max(2, Math.round(file.size / 32000 * 10) / 10));   // 試し版は長さを測らない（大きさからの目安）
      uploads.set(upload, { seconds, basis });
      return { upload_id: upload, seconds, rights_basis: basis };
    },
    async startDraft(body) {
      const method: CvMethod = body.method;
      let seeds = [7], basis = "sonicforge_voice", voiceId: string | null = null;
      if (method === "description") {
        if (!body.description?.trim()) fail("description_required");
        if (!/[぀-ヿ㐀-鿿]/.test(body.description ?? "")) fail("japanese_required");
        seeds = SEEDS.slice(0, body.candidates ?? 3).map((seed) => seed + 97 * (body.variation ?? 0));
        basis = "designed";
      } else if (method === "reference") {
        const upload = uploads.get(body.upload_id ?? "") ?? fail("unknown_reference", 404);
        if (body.rights_confirmed !== true) fail("voice_rights_required");
        basis = upload.basis; voiceId = `voice:demo-${id("r")}`; seeds = [body.upload_id!.length + upload.seconds];
      } else {
        const base = sonic.find((item) => item.voice_id === body.base_voice_id) ?? fail("invalid_request");
        voiceId = base.voice_id; seeds = [Number(base.voice_id.slice(-1)) * 3];
      }
      const draft: Draft = {
        id: id("d"), state: "running", method, candidates: [], error: null, context: body.context ?? {},
        input: { name: body.name ?? null, description: body.description ?? null, sample_text: body.sample_text ?? SAMPLE, candidates: body.candidates ?? null, variation: body.variation ?? 0 },
        progress: { phase: method === "description" ? "designing" : method === "reference" ? "cloning" : "previewing", done: 0, total: seeds.length },
      };
      if (body.discard) { clearTimeout(drafts.get(body.discard)?.timer); drafts.delete(body.discard); }
      const entry: DemoDraft = { draft, body, seeds, basis, voiceId, timer: 0 };
      entry.timer = setTimeout(() => { if (entry.draft.state === "running") finish(entry); }, 1400) as unknown as number;
      drafts.set(draft.id, entry);
      return draft;
    },
    draft: async (draftId) => (drafts.get(draftId) ?? fail("unknown_draft", 404)).draft,
    async cancelDraft(draftId) {
      const entry = drafts.get(draftId) ?? fail("unknown_draft", 404);
      if (entry.draft.state === "running") entry.draft = { ...entry.draft, state: "canceled", progress: null };
      return entry.draft;
    },
    async discardDraft(draftId) { clearTimeout(drafts.get(draftId)?.timer); drafts.delete(draftId); return {}; },
    candidateUrl: (draftId, index) => tone(drafts.get(draftId)?.seeds[index - 1] ?? 0),
    async saveDraft(draftId, body) {
      const entry = drafts.get(draftId) ?? fail("unknown_draft", 404);
      if (entry.draft.state !== "ready") fail("draft_not_ready", 409);
      const old = body.replace ? get(body.replace) : null;
      const name = body.name?.trim() || old?.name || fail("name_required");
      const shelf = body.shelf ?? old?.shelf ?? "library";
      const seriesId = shelf === "series" ? body.series_id ?? old?.series_id ?? null : null;
      if (shelf === "series" && !(await cast.listSeries()).some((item) => item.id === seriesId)) fail("unknown_series", 404);
      const index = body.candidate ?? entry.draft.candidates.find((cand) => cand.recommended)?.index ?? 1;
      if (!entry.draft.candidates.some((cand) => cand.index === index)) fail("unknown_candidate", 404);
      const now = Date.now() / 1000;
      const saved: Cv & { seedTone: number } = {
        id: old?.id ?? id("cv"), name, shelf, series_id: seriesId, method: entry.draft.method, description: entry.body.description ?? "",
        sample_text: entry.draft.input.sample_text ?? SAMPLE, base_voice_id: entry.body.base_voice_id ?? null,
        voice_id: entry.voiceId ?? `voice:demo-${id("v")}`, rev: (old?.rev ?? 0) + 1, rights_basis: entry.basis, rights_confirmed: true,
        note: body.note ?? old?.note ?? "", fake: true, has_sample: true, used_by: 0, created: old?.created ?? now, updated: now,
        seedTone: entry.seeds[index - 1] ?? 0,
      };
      voices.set(saved.id, saved);
      if (entry.body.upload_id) uploads.delete(entry.body.upload_id);
      // 本番と同じく、保存に続く配役はサーバー役が行う（画面は 2 つの口を順に呼ばない）。
      let assignError: string | null = null;
      if (body.assign_to) {
        try { await self.assign(body.assign_to.work_id, body.assign_to.character_id, saved.id, false); }
        catch (error) { assignError = error instanceof ForgeError ? error.code : "unknown_character"; }
      }
      entry.draft = { ...entry.draft, state: "saved", cv_id: saved.id, assign_error: assignError, progress: null };
      return entry.draft;
    },
    async castVoices(workId): Promise<CastVoices> {
      const sid = await cast.seriesOf(workId);
      const title = sid ? (await cast.listSeries()).find((item) => item.id === sid)?.title ?? null : null;
      const resolved = await resolve(workId);
      const characters = (await cast.characters(workId)).characters.map((person): CastRow => {
        const hit = resolved.get(person.id);
        const saved = hit ? voices.get(hit.cvId) : undefined;
        return {
          id: person.id, name: person.name, lines: person.lines,
          cv: saved ? { id: saved.id, name: saved.name, rev: saved.rev, shelf: saved.shelf, series_id: saved.series_id } : null,
          via: saved && hit ? (hit.scope.startsWith("series:") ? "series" : "work") : null, matched_by: saved && hit ? hit.by : null,
        };
      }).sort((a, b) => b.lines - a.lines);
      return { work_id: workId, scope: { kind: sid ? "series" : "work", series_id: sid, title }, characters, unassigned: characters.filter((row) => row.lines > 0 && !row.cv).length };
    },
    async assign(workId, characterId, cvId, dryRun): Promise<Impact> {
      const person = (await cast.characters(workId)).characters.find((item) => item.id === characterId) ?? fail("unknown_character", 404);
      if (cvId !== null) get(cvId);
      const current = (await resolve(workId)).get(characterId);
      // 読み直しになるのは、その人物が声の主の発話（試し版は人物の台詞の発話数と字数で数える）。
      const mine = (await cast.lines(workId, { speaker: characterId, limit: 5000 })).lines;
      const same = (current?.cvId ?? null) === cvId;
      const impact: Impact = { lines: same ? 0 : mine.length, chars: same ? 0 : mine.reduce((sum, line) => sum + line.text.length, 0), seconds: null, applied: !dryRun };
      if (dryRun) return impact;
      const key = current?.key ?? `${(await scopes(workId))[0]}|${person.name}`;
      if (cvId === null) bindings.delete(key); else bindings.set(key, cvId);
      return impact;
    },
  };
  return self;
}
