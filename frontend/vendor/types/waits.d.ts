/** GPU などの順番待ち。ホストの Resource Broker が返す形（RequestStatus）と、
 *  Add-on の中の待ち（`local_queue`）を同じ形で受ける。生の英語や enum は画面に出さない。 */
export interface WaitInfo {
    reason?: string | null;
    queue_position?: number | null;
    eta_sec?: number | null;
    eta_confidence?: "measured" | "estimated" | "low" | null;
    /** 場所をふさいでいる相手（owner の文字列）。 */
    blocking?: string[] | null;
}
export declare function describeWait(wait: WaitInfo): {
    reason: string;
    lines: string[];
};
