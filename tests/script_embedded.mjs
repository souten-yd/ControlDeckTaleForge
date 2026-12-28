// Isolated fixture only. Mirror the iframe sandbox and the subset of the Host bridge used for listening.
// No ControlDeck process, installed add-on, session credentials or real book is involved.
import assert from "node:assert/strict";

export async function embedded(browser, port) {
  const base = "http://127.0.0.1:" + Number(port);
  const framePath = "/addon-frame/tale-forge";
  const html = `<!doctype html><meta charset=utf-8>
    <style>body{margin:0}iframe{display:block;border:0;width:100vw;height:100vh}</style>
    <script>
      window.addEventListener("message", e => {
        if (e.source !== document.querySelector("iframe")?.contentWindow || e.origin !== "null" ||
          e.data?.type !== "control-deck-addon.connect") return;
        const channel = new MessageChannel();
        channel.port1.onmessage = ({data}) => {
          if (data.id) channel.port1.postMessage({type:"response",id:data.id,ok:true,result:{}});
        };
        e.source.postMessage({type:"control-deck-host.connected",bridge_version:"1.0",
          session_nonce:"fixture",theme:JSON.parse(document.body.dataset.theme)}, "*", [channel.port2]);
      });
    </script><body data-theme='THEME'><iframe sandbox="allow-scripts allow-forms allow-popups allow-downloads"
      src="${framePath}/"></iframe>`;
  for (const [width, locale, scheme, expert] of [[320,"ja","light",false],[320,"en","dark",true],
    [1280,"ja","dark",true],[1280,"en","light",false]]) {
    const page = await browser.newPage({ viewport: { width, height: 844 }, locale, colorScheme: scheme });
    page.setDefaultTimeout(6000);
    try {
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      await page.request.put(base + "/api/ui/preferences", { data: { locale, expert } });
      const theme = { locale, color_scheme: scheme };
      await page.route(base + "/test-shell", route => route.fulfill({
        contentType:"text/html", body:html.replace("THEME",JSON.stringify(theme)),
      }));
      let writes = 0;
      await page.route(base + framePath + "/**", async route => {
        const req = route.request();
        const url = new URL(req.url());
        const path = url.pathname.slice(framePath.length);
        const headers = { "access-control-allow-origin":"null", "access-control-allow-credentials":"true",
          "access-control-allow-methods":"GET, PUT, OPTIONS, POST", "access-control-allow-headers":"content-type, x-control-deck-bridge-session" };
        if (req.method() === "OPTIONS") return route.fulfill({ status:204, headers });
        if (path.endsWith("/listening")) {
          if (req.headers()["x-control-deck-bridge-session"] !== "fixture") return route.fulfill({ status:403, headers });
          writes++;
        }
        const response = await route.fetch({ url:base + path + url.search });
        await route.fulfill({ response, headers: { ...response.headers(), ...headers } });
      });
      await page.goto(base + "/test-shell");
      const f = page.frameLocator("iframe");
      await f.locator('html[data-bridge="ready"][data-fk-scheme="' + scheme + '"]').waitFor({state:"attached"});
      await f.getByText(locale === "ja" ? "ライブラリ" : "Library", {exact:true}).first().click();
      await f.locator("[data-tf-work]").first().click();
      await f.locator('[data-tf-play="1"]').click();
      const audio = f.locator("[data-tf-audio]");
      await f.locator('[data-tf-line="4"]').click();
      await audio.evaluate(async a => {
        a.pause();
        if (!a.readyState) await new Promise(resolve => a.addEventListener("loadedmetadata", resolve, {once:true}));
        if (a.seeking) await new Promise(resolve => a.addEventListener("seeked", resolve, {once:true}));
      });
      assert.ok(await audio.evaluate(a => a.currentTime > 0 && Number.isFinite(a.duration)));
      await f.locator("[data-tf-full]").click();
      const reader = f.locator('[data-tf-script][data-full=true]');
      await reader.waitFor();
      const geometry = await reader.evaluate(el => ({
        full: !!document.fullscreenElement, origin: self.origin, w: el.clientWidth, scroll: el.scrollWidth,
        h: el.clientHeight, viewport: innerHeight,
      }));
      assert.equal(geometry.origin, "null");
      assert.equal(geometry.full, false);
      assert.equal(geometry.w, width);
      assert.equal(geometry.scroll, width);
      assert.equal(geometry.h, geometry.viewport);
      await f.locator("[data-tf-tool=settings]").click();
      await f.locator("[data-tf-speed]").selectOption("1.25");
      await f.locator(".tf-drawer-head button").click();
      await f.locator("[data-tf-edit-tools]").click();
      await f.locator("[data-tf-correct]").click();
      await f.locator("[data-tf-fix]").waitFor();
      await f.locator("[data-tf-context] mark").waitFor();
      assert.ok(await f.locator("[data-tf-pick=澪]").evaluate(el => {
        const rect = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(rect.x + 5, rect.y + 5));
      }), "Correction must appear above the full-screen view");
      assert.ok(writes > 0);
      assert.deepEqual(errors, []);
      console.log("PASS iframe", { width, locale, scheme, expert });
    } finally { await page.unrouteAll({ behavior: "wait" }); await page.close(); }
  }
}
