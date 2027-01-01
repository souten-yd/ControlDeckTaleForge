/** AONEXIS の全画面（docs/design-addon-platform-v2.md「全画面（2026-12-23）」）。
 *
 *  自分の上の行を持つ Add-on は、つながった後に port へ `{type:"shell", action:"own_top_bar"}` を送ると、
 *  殻の上の行と下端の余白が消える。受け取れたら `shell.changed {top_bar:"addon"}` が届くので、
 *  そのときだけ AONEXIS のメニューへの戻り道（`action:"menu"`）を自分の上の行に置く。
 *  古い AONEXIS は合図を無視する（`shell.changed` が来ない）ので、今までどおり描く。
 *
 *  Forge UI Kit は port を公開していない。ホストの「つながった」の知らせ（window の message）を
 *  自分でも聞いて、同じ port へ送る（port の onmessage はキットの物で、上書きしない）。 */
import { createStore, type HostBridge } from "@forge/kit";

/** `own` は、AONEXIS が上の行を渡してくれた（＝自分で戻り道を出す）とき true。 */
export const hostShell = createStore<{ own: boolean }>({ own: false });

type ShellAction = "own_top_bar" | "host_top_bar" | "menu";
let port: MessagePort | null = null;
let bridge: HostBridge | null = null;

function send(action: ShellAction, nonce = bridge?.nonce() ?? ""): void {
  if (!port || !nonce) return;
  try { port.postMessage({ type: "shell", action, session_nonce: nonce }); } catch { /* 閉じた port。次の接続で送り直す */ }
}

/** AONEXIS のメニューを開く（全画面の間の戻り道）。 */
export const openHostMenu = (): void => send("menu");

/** 起動時に 1 回。つながるたび（読み直し・再接続・枠の作り直し）に、もう一度頼む。 */
export function connectHostShell(host: HostBridge): void {
  if (bridge || typeof window === "undefined" || !host.embedded) return;
  bridge = host;
  window.addEventListener("message", (event) => {
    if (event.source !== window.parent || event.data?.type !== "control-deck-host.connected" || !event.ports[0]) return;
    port = event.ports[0];
    // 新しい接続では、殻は上の行を持ち直している。返事が来るまでは今までどおり描く。
    hostShell.set({ own: false });
    send("own_top_bar", String(event.data.session_nonce || ""));
  });
  host.on("shell.changed", (data: { top_bar?: string }) => { hostShell.set({ own: data?.top_bar === "addon" }); });
}
