export type Locale = "ja" | "en";
export type Messages = Record<string, string>;
/** 辞書を足す。Add-on は自分の言葉を、キットは `fk.` で始まる共通の言葉を登録する。 */
export declare function registerMessages(messages: {
    ja: Messages;
    en: Messages;
}): void;
/** 日本語にあって英語に無い（またはその逆の）キー。ビルドの検査と試験で使う。 */
export declare function missingMessages(): {
    ja: string[];
    en: string[];
};
export declare function hasMessage(key: string): boolean;
/** `{name}` を vars で埋める。無いキーはキーそのものを返す（空欄にしない）。 */
export declare function t(key: string, vars?: Record<string, string | number>): string;
export declare function getLocale(): Locale;
export declare function localeFromHost(): boolean;
export declare function setLocale(locale: string, options?: {
    fromHost?: boolean;
}): void;
/** 言語が変わったら描き直すための hook。値そのものも返す。 */
export declare function useLocale(): Locale;
export declare function onLocaleChange(listener: () => void): () => void;
