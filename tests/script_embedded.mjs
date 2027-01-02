// Isolated fixture only. Mirror the iframe sandbox and the subset of the Host bridge used for listening.
// No ControlDeck process, installed add-on, session credentials or real book is involved.
import assert from "node:assert/strict";

export async function embedded(browser, port) {
  const covers = new Set();
  const base = "http://127.0.0.1:" + Number(port);
  const framePath = "/addon-frame/tale-forge";
  const html = `<!doctype html><meta charset=utf-8>
    <style>body{margin:0}iframe{display:block;border:0;width:100vw;height:100vh}</style>
    <script>
      window.shellSignals = [];
      window.addEventListener("message", e => {
        if (e.source !== document.querySelector("iframe")?.contentWindow || e.origin !== "null" ||
          e.data?.type !== "control-deck-addon.connect") return;
        const channel = new MessageChannel();
        channel.port1.onmessage = ({data}) => {
          // Full screen contract (AONEXIS, 2026-12-23): a signal without a response. An old Host ignores it.
          if (data.type === "shell") {
            window.shellSignals.push(data.action + ":" + data.session_nonce);
            if (document.body.dataset.shell === "new" && data.session_nonce === "fixture" && data.action !== "menu") {
              const own = data.action === "own_top_bar";
              channel.port1.postMessage({type:"event",event:"shell.changed",data:{top_bar: own ? "addon" : "host"}});
              channel.port1.postMessage({type:"event",event:"safe_area.changed",data:{top: own ? 11 : 0, right:0, bottom:0, left:0}});
            }
            return;
          }
          if (data.id) channel.port1.postMessage({type:"response",id:data.id,ok:true,result:{}});
        };
        e.source.postMessage({type:"control-deck-host.connected",bridge_version:"1.0",
          session_nonce:"fixture",theme:JSON.parse(document.body.dataset.theme)}, "*", [channel.port2]);
      });
    </script><body data-theme='THEME' data-shell='SHELL'><iframe sandbox="allow-scripts allow-forms allow-popups allow-downloads"
      src="${framePath}/"></iframe>`;
  for (const [width, locale, scheme, expert, shell] of [[320,"ja","light",false,"new"],[320,"en","dark",true,"old"],[393,"ja","dark",false,"new"],
    [1280,"ja","dark",true,"new"],[1280,"en","light",false,"old"]]) {
    const page = await browser.newPage({ viewport: { width, height: 844 }, locale, colorScheme: scheme });
    page.setDefaultTimeout(6000);
    try {
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      await page.request.put(base + "/api/ui/preferences", { data: { locale, expert } });
      const theme = { locale, color_scheme: scheme };
      await page.route(base + "/test-shell", route => route.fulfill({
        contentType:"text/html", body:html.replace("THEME",JSON.stringify(theme)).replace("SHELL",shell),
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
        if (path === "/api/works" && req.method() === "GET") {
          const works = await response.json();
          Object.assign(works[0], { title: "A_very_long_book_title_1234567890_海辺の四季と遠い島の物語",
            attention: 107, speakers: { state: "succeeded", attention: 930 }, chars: 1456867, chapters_total: 261 });
          return route.fulfill({ response, json: works, headers: { ...response.headers(), ...headers } });
        }
        await route.fulfill({ response, headers: { ...response.headers(), ...headers } });
      });
      await page.goto(base + "/test-shell");
      const f = page.frameLocator("iframe");
      await f.locator('html[data-bridge="ready"][data-fk-scheme="' + scheme + '"]').waitFor({state:"attached"});
      // The add-on asks for the top bar once connected. Only a Host that grants it gets the way back to its menu.
      await page.waitForFunction(() => window.shellSignals.includes("own_top_bar:fixture"));
      const hostMenu = f.locator(".tf-header [data-tf-host-menu]");
      if (shell === "new") {
        await hostMenu.waitFor();
        assert.equal(await f.locator("html").evaluate(el => getComputedStyle(el).getPropertyValue("--fk-safe-top").trim()), "11px");
        await hostMenu.click();
        await page.waitForFunction(() => window.shellSignals.includes("menu:fixture"));
        const box = await hostMenu.boundingBox();
        assert.ok(box.width >= 44 && box.height >= 44 && box.y >= 11, JSON.stringify(box));
      } else {
        await f.locator(".tf-header").waitFor();
        assert.equal(await f.locator("[data-tf-host-menu]").count(), 0);
        assert.deepEqual(await page.evaluate(() => window.shellSignals), ["own_top_bar:fixture"]);
      }
      await f.getByText(locale === "ja" ? "ライブラリ" : "Library", {exact:true}).first().click();
      const book = f.locator("[data-tf-work]").first();
      await book.waitFor();
      assert.match(await book.innerText(), /A_very_long/);
      const layout = await book.evaluate(el => {
        const row = el.closest("[data-tf-book]");
        const sub = row.querySelector("[data-tf-book-facts]");
        // With the production flow on the shelf the state badge gives way to the step strip: two counts remain.
        const badges = [...row.querySelectorAll(".fk-badge")];
        return { width: el.getBoundingClientRect().width, count: badges.length,
          below: badges.every(b => b.getBoundingClientRect().top >= sub.getBoundingClientRect().bottom - 1),
          fits: row.scrollWidth <= row.clientWidth && document.documentElement.scrollWidth <= innerWidth };
      });
      assert.ok(layout.width >= Math.min(width * 0.5, 220) && layout.count >= 2 && layout.below && layout.fits, JSON.stringify(layout));
      const cover = await book.evaluate(el => {
        const box = el.closest("[data-tf-book]").querySelector(".tf-cover");
        const rect = box.getBoundingClientRect();
        return { w: rect.width, h: rect.height, style: box.getAttribute("style"), mark: box.querySelector(".tf-cover-mark").textContent };
      });
      assert.ok(cover.w >= 48 && Math.abs(cover.h / cover.w - 1.5) < 0.05 && cover.mark === "A", JSON.stringify(cover));
      covers.add(cover.style);
      if (process.env.TF_LIBRARY_SHOTS)
        await page.screenshot({ path: process.env.TF_LIBRARY_SHOTS + "/library-" + width + "-" + locale + ".png" });
      await book.click();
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
      // Immersed in the player, the way back to the Host menu stays (and only when the Host gave up its top bar).
      assert.equal(await reader.locator("[data-tf-host-menu]").count(), shell === "new" ? 1 : 0);
      if (shell === "new") {
        const before = await page.evaluate(() => window.shellSignals.filter(x => x === "menu:fixture").length);
        await reader.locator("[data-tf-host-menu]").click();
        await page.waitForFunction(n => window.shellSignals.filter(x => x === "menu:fixture").length === n + 1, before);
      }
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
      if (shell === "new") {
        // Reloading the frame makes a new connection: the Host takes its bar back, so the add-on asks again.
        const asked = await page.evaluate(() => window.shellSignals.filter(x => x === "own_top_bar:fixture").length);
        await page.locator("iframe").evaluate(el => { el.src = el.src; });
        await page.waitForFunction(n => window.shellSignals.filter(x => x === "own_top_bar:fixture").length === n + 1, asked);
        await f.locator(".tf-header [data-tf-host-menu]").waitFor();
        await f.locator("[data-tf-book]").first().waitFor();
        await page.waitForLoadState("networkidle");
      }
      assert.deepEqual(errors, []);
      console.log("PASS iframe", { width, locale, scheme, expert });
    } finally { await page.unrouteAll({ behavior: "wait" }); await page.close(); }
  }
  assert.equal(covers.size, 1, "The same title always gets the same cover");
}
