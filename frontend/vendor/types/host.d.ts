/** ControlDeck のブラウザ橋（backend/app/addons/bridge.py の METHOD_CAPABILITY と同じ名前）。
 *  ここに無い名前はホストが 422 で断る。複数形の `host.files.export` は存在しない。 */
export declare const HOST_METHODS: readonly ["host.context.get", "host.theme.get", "host.route.open", "host.route.sync", "host.title.set", "host.file.pick", "host.file.export", "host.project.pick", "host.job.open", "host.job.subscribe", "host.notification.show", "host.permission.has", "host.busy.set", "host.audio.record.start", "host.audio.record.stop"];
export type HostMethod = (typeof HOST_METHODS)[number];
export interface HostError {
    code: string;
    message?: string;
}
type Listener = (data: any) => void;
export interface HostBridge {
    /** 親の枠の中で開かれている（ホストの橋を待つ）か。単体表示なら false。 */
    readonly embedded: boolean;
    /** 橋が繋がっているか。 */
    isConnected(): boolean;
    /** 後続の通信に付ける session nonce（繋がるまでは空）。 */
    nonce(): string;
    /** 橋が繋がる（または単体表示と分かる）まで待つ。 */
    ready: Promise<boolean>;
    call<T = unknown>(method: HostMethod, params?: Record<string, unknown>): Promise<T>;
    /** ホストの知らせ（locale.changed / theme.changed / visibility.changed / session.updated / audio.frame …）と、
     *  キットが足す `connected`。 */
    on(event: string, listener: Listener): () => void;
    setBusy(busy: boolean): void;
    setTitle(title: string): void;
    syncRoute(path: string): void;
    /** 終端の知らせだけに使う（成功・失敗）。進捗には使わない。 */
    notify(message: string, level: "success" | "error" | "info", dedupeKey?: string): void;
    /** ControlDeck 側の書き出し先を選んでもらう。選ぶのをやめたら null。 */
    pickExportTarget(suggestedName: string, mimeType?: string): Promise<string | null>;
}
/** ピッカーを閉じただけの合図。失敗として見せない。 */
export declare function isPickerDismissal(error: unknown): boolean;
/** 書き出し先に渡す名前。ホストは空・`/`・`\` を断る。 */
export declare function safeExportName(name: string, fallback: string): string;
export declare function connectHost(options: {
    title: string;
    standaloneGraceMs?: number;
}): HostBridge;
export {};
