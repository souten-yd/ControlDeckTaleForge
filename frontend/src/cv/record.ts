/** 参照音声をその場で録る。ControlDeck の枠の中（不透明 origin）ではブラウザがマイクを開かせないので、
 *  ホストにマイクを開いてもらい PCM を橋の知らせ（audio.frame）で受け取る。単体表示ではブラウザの録音を使う。
 *  SonicForge の frontend/src/audio.ts と同じ手順（キットへ移す候補）。 */
import { t, type HostBridge } from "@forge/kit";

const HOST_RATE = 16000;

function pcmToWav(chunks: Int16Array[], rate: number): Blob {
  let total = 0;
  for (const chunk of chunks) total += chunk.length;
  const view = new DataView(new ArrayBuffer(44 + total * 2));
  const ascii = (offset: number, text: string) => { for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i)); };
  ascii(0, "RIFF"); view.setUint32(4, 36 + total * 2, true); ascii(8, "WAVE");
  ascii(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  ascii(36, "data"); view.setUint32(40, total * 2, true);
  let offset = 44;
  for (const chunk of chunks) for (let i = 0; i < chunk.length; i += 1) { view.setInt16(offset, chunk[i], true); offset += 2; }
  return new Blob([view.buffer], { type: "audio/wav" });
}

function decodePcm(encoded: unknown): Int16Array {
  const binary = atob(String(encoded || ""));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return new Int16Array(bytes.buffer, 0, bytes.byteLength >> 1);
}

const browserCanRecord = (): boolean =>
  typeof navigator !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia) && typeof MediaRecorder !== "undefined";
export const canRecord = (host: HostBridge): boolean => host.isConnected() || browserCanRecord();

/** 録音の失敗を利用者の言葉 1 文にする。 */
export function micErrorText(error: unknown): string {
  const value = error as { name?: string; code?: string };
  if (value?.name === "SecurityError") return t("cv.ref.micBlocked");
  if (value?.code === "capability_not_granted") return t("cv.ref.micNotGranted");
  return t("cv.ref.micDenied");
}

export interface Recording { stop(): Promise<Blob | null> }

export async function startRecording(host: HostBridge): Promise<Recording> {
  if (host.isConnected()) {
    const chunks: Int16Array[] = [];
    const started = await host.call<{ recording_id?: string }>("host.audio.record.start", {});
    const id = String(started?.recording_id || "");
    const off = host.on("audio.frame", (data: { recording_id?: string; pcm?: string }) => { if (data?.recording_id === id) chunks.push(decodePcm(data.pcm)); });
    return {
      async stop() {
        off();
        await host.call("host.audio.record.stop", { recording_id: id }).catch(() => null);
        const blob = pcmToWav(chunks, HOST_RATE);
        return blob.size > 44 ? blob : null;
      },
    };
  }
  if (!browserCanRecord()) throw new Error("unsupported");
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const mimeType = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"].find((type) => MediaRecorder.isTypeSupported?.(type)) ?? "";
  const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
  const chunks: Blob[] = [];
  recorder.ondataavailable = (event) => { if (event.data?.size) chunks.push(event.data); };
  recorder.start();
  return {
    stop: () => new Promise<Blob | null>((resolve) => {
      recorder.onstop = () => {
        for (const track of stream.getTracks()) track.stop();
        // 端末ごとの形式の違い（iOS は mp4）は、サーバーが WAV に直して吸収する。
        const blob = new Blob(chunks, { type: recorder.mimeType || mimeType || "audio/webm" });
        resolve(blob.size ? blob : null);
      };
      try { recorder.stop(); } catch { resolve(null); }
    }),
  };
}
