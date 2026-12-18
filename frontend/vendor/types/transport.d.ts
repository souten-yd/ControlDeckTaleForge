import type { HostBridge } from "./host";
/** 通信の失敗。Add-on ごとの方式（REST / WebSocket の RPC）の違いをここで 1 つの形にそろえる。 */
export declare class ForgeError extends Error {
    code: string;
    status: number;
    constructor(code: string, message: string, status?: number);
}
/** 画面が通信に使う口。SonicForge は REST、MediaForge は WebSocket の RPC を同じ形で包む。 */
export interface Transport {
    request<T = any>(path: string, init?: {
        method?: string;
        json?: unknown;
        body?: BodyInit;
        signal?: AbortSignal;
    }): Promise<T>;
    get<T = any>(path: string): Promise<T>;
    post<T = any>(path: string, json?: unknown): Promise<T>;
    put<T = any>(path: string, json?: unknown): Promise<T>;
    del<T = any>(path: string): Promise<T>;
    upload<T = any>(path: string, form: FormData): Promise<T>;
    text(path: string): Promise<string>;
    /** `<audio src>` やダウンロードのリンクに使う URL。 */
    url(path: string): string;
    /** WebSocket の URL と、ホストのプロキシを通るときのサブプロトコル。 */
    socket(path: string): {
        url: string;
        protocols?: string[];
    };
    /** ホストのプロキシの下にいて、まだ nonce が無い（繋げない）か。 */
    blocked(): boolean;
}
/** `/addon-frame/<id>/…` の下で開かれていれば、その 2 段を API の頭に付ける。 */
export declare function proxyRoot(): string;
export declare function createRestTransport(options: {
    prefix: string;
    host: HostBridge;
}): Transport;
export interface EventSocket {
    isOpen(): boolean;
    /** 画面へ戻ったとき・nonce が変わったときに呼ぶ。死んだ接続を捨てて張り直す。 */
    revive(force?: boolean): void;
    close(): void;
}
/** サーバの知らせを受ける WebSocket。切れたら間隔を伸ばしながら張り直す。
 *  判断と間隔は ControlDeck 本体の src/lib/liveConnection.ts に合わせてある。 */
export declare function createEventSocket(options: {
    transport: Transport;
    path: string;
    onMessage: (value: any) => void;
    onOpen?: () => void;
    onState?: (open: boolean) => void;
}): EventSocket;
