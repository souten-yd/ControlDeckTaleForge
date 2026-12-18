/** ホストが送るテーマ（EmbeddedAddonView の ThemeTokens）。届いた値は全部使う。 */
export interface HostTheme {
    token_version?: string;
    color_scheme?: "light" | "dark";
    accent?: string;
    bg?: string;
    surface?: string;
    text?: string;
    border?: string;
    muted?: string;
    radius_sm?: number;
    radius_md?: number;
    spacing_unit?: number;
    density?: "comfortable" | "compact";
    locale?: "ja" | "en";
    safe_area?: Partial<Record<"top" | "right" | "bottom" | "left", number>>;
    motion_reduced?: boolean;
}
/** アクセントの上に載せる字の色。明るいアクセント（黄・水色）では黒にする。 */
export declare function inkFor(color: string): string;
export declare function applySafeArea(area?: HostTheme["safe_area"]): void;
export declare function applyTheme(theme?: HostTheme): void;
export declare function prefersReducedMotion(): boolean;
