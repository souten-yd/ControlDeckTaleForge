import { type Store } from "./store";
/** 画面の好み（エキスパート・最後の画面など）の保存。
 *
 *  埋め込みの枠は不透明 origin で動くので localStorage は例外になり、何も覚えない。
 *  保存先は Add-on のサーバー（SonicForge は REST、MediaForge は preferences.get/set）で、
 *  ここは「読む・書く」の 2 つの関数だけを受け取る。読めない・書けないときも画面は既定値で動く。 */
export interface Prefs<T extends object> extends Store<T> {
    /** 最初の読み込みが済むまで待つ（失敗しても解決する）。 */
    ready: Promise<void>;
    /** サーバーに保存できているか。false なら「この画面を開いている間だけ」。 */
    persistent(): boolean;
    /** サーバーから読み直す（橋が後から繋がったときなど）。 */
    reload(): Promise<void>;
}
export declare function createPrefs<T extends object>(options: {
    defaults: T;
    load: () => Promise<Partial<T> | null | undefined>;
    save: (value: T) => Promise<unknown>;
    debounceMs?: number;
}): Prefs<T>;
