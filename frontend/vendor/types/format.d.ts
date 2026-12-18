export declare function formatBytes(value: unknown): string;
/** 長さ。1 分未満は「3.5秒」、それ以上は「1:05」。 */
export declare function formatDuration(ms: unknown): string;
export declare function formatClock(ms: unknown): string;
export declare function formatDateTime(value: string | null | undefined): string;
/** 待ち時間の見込み。秒は丸めて「約 40 秒」「約 3 分」。 */
export declare function formatEta(seconds: unknown): string;
