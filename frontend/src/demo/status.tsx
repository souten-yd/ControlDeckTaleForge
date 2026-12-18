import { Badge, Card, Icon, Section, Stack, useLocale } from "@forge/kit";

/** 試し版の「状況」: TaleForge の開発がどこまで来たか（2026-12-18 時点）。
 *  ここは試し版だけの画面。本番の「状況」は、動いている・止まっている本の一覧になる。 */
type State = "done" | "now" | "next";
interface Step { state: State; title: string; tag?: string; body: string }

const JA: { stages: Step[]; prs: Step[]; next: Step[]; labels: Record<string, string> } = {
  labels: { title: "開発の状況", asof: "2026-12-18 時点", stages: "段（M0〜M3）", prs: "M0 の部品（PR）", next: "次にやること", done: "できた", now: "いまここ", next_: "これから", note: "PR はすべて下書き（未マージ）です。「できた」は、偽の SonicForge を相手にした試験が通っている、という意味です。" },
  stages: [
    { state: "now", title: "M0　文字の小説 → ナレーター 1 人 → 章つき M4B", tag: "いまここ", body: "TXT（青空文庫の書式）と EPUB。「ファイルを選ぶ →まず 1 章を作る」の 2 手で音が出るまで。残りは SonicForge の実機との結合です。" },
    { state: "next", title: "M1　人物ごとの声", tag: "画面を試せます", body: "話者の解析・人物の整理・変装の声の方針・要対応を 1 件ずつ直す所までの画面ができました（「作る」→ 声 →「人物と声」。ここでは見本の答え）。声の割り当てと人物ごとの読み上げはこれから。分からない台詞はナレーターが読み、止めません。" },
    { state: "next", title: "M2　文字の入った PDF", body: "縦書き・ルビ・段組みの読み取りを、実物で測ってから入れます。" },
    { state: "next", title: "M3　スキャンした PDF・複数巻", body: "読み取りは ControlDeck 側の口（手元の文書用 VLM）を使います。巻をまたぐ人物の名寄せもここから。" },
  ],
  prs: [
    { state: "done", title: "#1　計画", tag: "下書き", body: "境界（TaleForge＝作品と Job／SonicForge＝声と TTS／ControlDeck＝認可・GPU・LLM）と、M0〜M3 の段。" },
    { state: "done", title: "#12　骨組み", tag: "下書き", body: "addon.json・常駐のサーバー・Job の木（本 → 章 → 束）・SonicForge への委譲の口と、その偽物。" },
    { state: "done", title: "#14　取り込み", tag: "下書き", body: "TXT・EPUB。ルビは本文と読みに分け（二度読みしない）、章を見つける。この試し版は、同じ規則をブラウザの中で動かしています。" },
    { state: "done", title: "#15　発話と Job", tag: "下書き", body: "規則で発話に切る・50 件の束で SonicForge に頼む・止めて続きから・失敗した所だけ作り直す・章つき M4B。" },
    { state: "now", title: "画面（作る・本棚）", tag: "確認中", body: "この試し版と同じ画面。ControlDeck の Add-on の枠（Forge UI Kit）に合わせてあり、iPhone の幅（320px）でも使えます。" },
  ],
  next: [
    { state: "next", title: "SonicForge の実機との結合", body: "作った音声を受け取る道と、ControlDeck の Job の番号を結ぶ。ここが通ると、Irodori の声で本当の 1 章ができます。" },
    { state: "next", title: "50 件の束にかかる時間を測る", body: "ControlDeck の 1 回の上限（600 秒）に収まるかを実測し、収まらなければ束を小さくします。残り時間の見込みも、この実測から出します。" },
    { state: "next", title: "長い本の M4B", body: "いまの書き出しは試作で、短い本まで。章ごとに圧縮してつなぐ形へ作り直します（文庫 1 冊＝5〜6 時間ぶん）。" },
    { state: "next", title: "読みの辞書を SonicForge へ渡す", body: "ルビから作った「この本の読み」を、ルビの無い所にも効かせる。" },
  ],
};

const EN: typeof JA = {
  labels: { title: "Development status", asof: "as of 2026-12-18", stages: "Stages (M0–M3)", prs: "M0 pieces (PRs)", next: "What comes next", done: "Done", now: "Now", next_: "Later", note: "All PRs are drafts (not merged). “Done” means the tests pass against a fake SonicForge." },
  stages: [
    { state: "now", title: "M0  Text novel → one narrator → M4B with chapters", tag: "Now", body: "TXT (Aozora notation) and EPUB. Two steps to sound: choose a file, then create the first chapter. What remains is the live connection to SonicForge." },
    { state: "next", title: "M1  A voice per character", tag: "Screens to try", body: "The screens for speaker analysis, organising characters, voice policy for disguises and fixing unclear lines one by one are ready (Create → Voice → “Characters & voices”; mock answers here). Assigning voices and per-character reading come next. Unknown lines are read by the narrator; nothing blocks." },
    { state: "next", title: "M2  PDF with embedded text", body: "Vertical text, ruby and columns are measured on real files first." },
    { state: "next", title: "M3  Scanned PDF, multiple volumes", body: "Reading uses ControlDeck's document VLM route. Cross-volume character matching starts here." },
  ],
  prs: [
    { state: "done", title: "#1  Plan", tag: "Draft", body: "Boundaries (TaleForge = works and jobs / SonicForge = voices and TTS / ControlDeck = permissions, GPU, LLM) and stages M0–M3." },
    { state: "done", title: "#12  Skeleton", tag: "Draft", body: "addon.json, resident server, job tree (book → chapter → batch), the delegation route to SonicForge and its fake." },
    { state: "done", title: "#14  Import", tag: "Draft", body: "TXT and EPUB. Ruby is split into text and reading (never read twice); chapters are detected. This trial runs the same rules in the browser." },
    { state: "done", title: "#15  Utterances and jobs", tag: "Draft", body: "Rule-based splitting, batches of 50 to SonicForge, pause and continue, redo only what failed, M4B with chapters." },
    { state: "now", title: "Screens (Create, Library)", tag: "In review", body: "The same screen as this trial, built on ControlDeck's add-on frame (Forge UI Kit) and usable at iPhone width (320px)." },
  ],
  next: [
    { state: "next", title: "Live connection to SonicForge", body: "Connect the path that receives audio and the ControlDeck job id. Then a real chapter is made with the Irodori voice." },
    { state: "next", title: "Measure a batch of 50", body: "Check it fits ControlDeck's 600 s limit per call; shrink the batch if not. Time estimates come from this measurement." },
    { state: "next", title: "M4B for long books", body: "Today's export is a prototype for short books. It will be rebuilt as per-chapter compression joined together (a paperback is 5–6 hours)." },
    { state: "next", title: "Hand the reading dictionary to SonicForge", body: "Apply the book's ruby readings to places without ruby." },
  ],
};

function Steps({ steps }: { steps: Step[] }) {
  return (
    <ol className="tf-steps">
      {steps.map((step) => (
        <li key={step.title} className="tf-step" data-state={step.state}>
          <span className="tf-dot">{step.state === "done" && <Icon name="check" />}</span>
          <div>
            <h3>{step.title}{step.tag && <Badge tone={step.state === "now" ? "accent" : undefined}>{step.tag}</Badge>}</h3>
            <p>{step.body}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}

export function StatusView() {
  const data = useLocale() === "en" ? EN : JA;
  return (
    <div className="tf-page tf-narrow" data-tf-view="status">
      <Section title={data.labels.title} hint={data.labels.asof}>
        <Stack>
          <Card><Stack><h3 className="fk-h2">{data.labels.stages}</h3><Steps steps={data.stages} /></Stack></Card>
          <Card><Stack><h3 className="fk-h2">{data.labels.prs}</h3><Steps steps={data.prs} /><p className="fk-hint">{data.labels.note}</p></Stack></Card>
          <Card><Stack><h3 className="fk-h2">{data.labels.next}</h3><Steps steps={data.next} /></Stack></Card>
        </Stack>
      </Section>
    </div>
  );
}
