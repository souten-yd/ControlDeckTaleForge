import { embedded } from "./script_embedded.mjs";
// Companion to script_player.py. A fresh browser context never opens the installed application.
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { existsSync } from "node:fs";

async function emptyShelf(page) {
  const click = s => page.locator(s).click();
  await click("[data-tf-groups]");
  await click("button[data-tf-line]");
  for (const [i, name] of ["澪", "遥人"].entries()) {
    await click('[data-tf-nearby-person="'+name+'"]');
    if (i) await click('[data-tf-cv-make-for]');
    await page.locator('[data-tf-cv-age]').fill("27");
    await page.getByText(i ? "男性" : "女性", { exact: true }).first().click();
    await page.locator('[data-tf-cv-text]').fill("明るく、柔らかく優しい声。");
    await click('[data-tf-cv-make]');
    await page.locator('[data-tf-cv-candidate]').first().click();
    assert.match(await page.locator('[data-tf-cv-assign-hint]').innerText(), new RegExp(name));
    await page.locator('[data-tf-cv-name]').fill("新しい声" + i);
    await click('[data-tf-cv-save]');
    const check = page.locator("[data-tf-fix] label").filter({hasText:"前後の声"}).filter({hasText:name});
    await check.waitFor();
    assert.equal(await page.locator('[data-tf-nearby-person]').count(), 1 - i);
    if (i) assert.ok(await page.locator("[data-tf-ensemble-save]").isDisabled());
    else assert.equal(await page.locator("[data-tf-ensemble-save]").count(), 0);
    await check.click();
  }
  await click('[data-tf-ensemble-save]');
  await page.locator("[data-tf-fix-note]").waitFor();
  await page.getByRole("button", { name: "閉じる", exact: true }).last().click();
  await click("[data-tf-cast-back]");
  assert.equal(await page.locator("[data-tf-groups]").count(), 0);
  await click("[data-tf-flow-go]");
  await click('[data-tf-play="1"]');
  await page.locator('[data-tf-line="4"]').waitFor();
  assert.match(await page.locator('[data-tf-line="4"]').innerText(), /新しい声0.*新しい声1|新しい声1.*新しい声0/);
  console.log("PASS empty shelf to two assigned CVs and full book");
}

const browser = await chromium.launch({
  executablePath: process.env.TF_CHROME || (existsSync("/usr/bin/google-chrome") ? "/usr/bin/google-chrome" : undefined),
  args: ["--disable-gpu"],
});
try {
  const page = await browser.newPage({ locale: "ja-JP", viewport: { width: 320, height: 844 } });
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto("http://127.0.0.1:" + Number(process.argv[2]) + "/");
  await page.getByText("ライブラリ", { exact: true }).first().click();
  await page.getByText("月白の航路", { exact: true }).first().click();
  if (process.argv[3] === "empty") {
    await emptyShelf(page);
    assert.deepEqual(errors, []);
  } else if (process.argv[3] === "outdated") {
    await outdatedChapter(page);
    assert.deepEqual(errors, []);
  } else await assignedShelf(page, errors);
} finally {
  await browser.close();
}

async function outdatedChapter(page) {
  // The chapter's voice changed after it was read: it is marked, and its last reading still plays.
  const row = page.locator('[data-tf-play="1"]');
  await row.locator("[data-tf-outdated]").waitFor();
  assert.equal(await page.locator('[data-tf-play="0"] [data-tf-outdated]').count(), 0);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  await row.click();
  await page.locator('[data-tf-line="4"]').waitFor();
  const audio = page.locator("audio[data-tf-audio]");
  await audio.evaluate(async a => {
    if (!a.readyState) await new Promise(resolve => a.addEventListener("loadedmetadata", resolve, { once: true }));
  });
  assert.ok(await audio.evaluate(a => Number.isFinite(a.duration) && a.duration > 0));
  await page.locator(".tf-linetools [data-tf-outdated]").waitFor();
  assert.ok(await page.locator("[data-tf-retake]").isDisabled(), "a take belongs to the reading the chapter has now");
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  console.log("PASS earlier reading: marked in the chapter list, plays, no retake");
}

async function assignedShelf(page, errors) {
  // The primary actions and the chapters come first; voices and casting are one step in.
  assert.ok(await page.locator('[data-tf-play="0"]').evaluate(el => el.getBoundingClientRect().top < innerHeight), "chapters are on the first screen");
  assert.equal(await page.locator("[data-tf-compare]").count(), 0);
  await page.locator("[data-tf-voice-open]").click();
  await page.locator("[data-tf-compare]").click();
  await page.locator('[data-tf-narrator="月乃"]').waitFor();
  assert.equal(await page.locator("[data-tf-narrator]").count(), 3);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  await page.locator('[data-tf-narrator="月乃"] button.tf-rowbtn').click();
  await page.locator('[data-tf-play="1"]').click();
  const line = page.locator('[data-tf-line="4"]');
  const audio = page.locator("audio[data-tf-audio]");
  await line.click();
  await audio.evaluate(a => a.pause());
  assert.match(await line.innerText(), /遥人[\s\S]*千景/);
  const full = page.locator("[data-tf-full]");
  const settings = page.locator("[data-tf-tool=settings]");
  const closePanel = () => page.locator(".tf-drawer-head button").click();
  await full.click();
  await page.locator('[data-tf-script][data-full=true]').waitFor();
  await settings.click();
  await page.locator("[data-tf-speed]").selectOption("1.5");
  await page.locator("[data-tf-size]").press("ArrowRight");
  await page.locator("[data-tf-sleep]").selectOption("-1");
  await closePanel();
  assert.equal(await audio.evaluate(a => a.playbackRate), 1.5);
  assert.equal(await page.locator(".tf-script").evaluate(el => getComputedStyle(el).fontSize), "22px");
  await page.locator("[data-tf-tool=marks]").click();
  const saved = page.waitForResponse(r => r.url().endsWith("/listening") && r.request().postDataJSON()?.marks?.length === 1);
  await page.locator("[data-tf-add-mark]").click();
  assert.equal((await saved).status(), 200);
  await closePanel();
  const atChapterEnd = page.waitForResponse(r => r.url().endsWith("/listening") &&
    r.request().postDataJSON()?.position?.chapter === 2 && r.request().postDataJSON()?.position?.seconds === 0);
  await page.waitForFunction(() => Number.isFinite(document.querySelector("[data-tf-audio]")?.duration));
  await audio.evaluate(a => { a.currentTime = a.duration - .15; return a.play(); });
  await page.waitForFunction(() => document.querySelector("[data-tf-audio]")?.ended);
  assert.equal((await atChapterEnd).status(), 200);
  assert.match(await page.locator("h2").innerText(), /星を渡る夜/);
  await page.locator("[data-tf-tool=marks]").click();
  await page.locator(".tf-mark button").first().click();
  await audio.evaluate(a => a.pause());
  await page.locator('[data-tf-line="4"][aria-current=true]').waitFor();
  await full.click();
  await page.getByRole("button", { name: /章一覧/ }).click();
  await page.locator("[data-tf-resume]").waitFor();
  // Leaving the player keeps the chapter in a mini player, on other views too; it opens the same place again.
  await page.locator("[data-tf-mini-toggle]").click();
  assert.equal(await audio.evaluate(a => a.paused), false);
  await page.getByText("ライブラリ", { exact: true }).first().click();
  await page.locator('[data-tf-view="library"]').waitFor();
  assert.equal(await audio.evaluate(a => a.paused), false);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  await page.locator("[data-tf-mini-toggle]").click();
  assert.equal(await audio.evaluate(a => a.paused), true);
  await page.locator("[data-tf-mini-open]").click();
  await page.locator('[data-tf-script][data-mini=false] [data-tf-line="4"][aria-current=true]').waitFor();
  await page.getByRole("button", { name: /章一覧/ }).click();
  await page.locator("[data-tf-resume]").waitFor();
  await page.reload();
  await page.getByText("ライブラリ", { exact: true }).first().click();
  await page.locator("[data-tf-library-play]").click();
  await page.locator('[data-tf-line="4"][aria-current=true]').waitFor();
  await audio.evaluate(a => a.pause());
  assert.equal(await audio.evaluate(a => a.playbackRate), 1.5);
  await page.locator("[data-tf-tool=chapters]").click();
  await page.locator("[data-tf-start]").click();
  await page.locator('[data-tf-line="0"][aria-current=true]').waitFor();
  await page.locator("[data-tf-tool=chapters]").click();
  await page.locator("[data-tf-panel=chapters]").getByText(/星を渡る夜/).click();
  await line.click();
  await audio.evaluate(a => a.pause());
  await page.locator("[data-tf-correct]").click();
  assert.equal(await page.locator("mark").innerText(), "「あの星が消える前に、港へ帰ろう」");
  await page.locator("[data-tf-ensemble]").click();
  const checks = page.locator("[data-tf-fix] label").filter({hasText: "前後の声"});
  await checks.first().waitFor();
  assert.match(await checks.first().innerText(), /花音/);
  await checks.first().click();
  assert.ok(await page.locator("[data-tf-ensemble-save]").isDisabled());
  await page.locator('[data-tf-nearby-person="船長"]').click();
  await page.locator("[data-tf-cv-make-for]").click();
  await page.locator("[data-tf-cv-back]").click();
  await checks.first().waitFor();
  assert.ok(await checks.first().locator("input").isChecked());
  await page.locator('[data-tf-nearby-person="船長"]').click();
  await page.locator('[data-tf-cv-row="月乃"] button.tf-rowbtn').click();
  await page.locator('[data-tf-apply]').click();
  await checks.filter({hasText: /月乃.*船長/}).waitFor();
  assert.equal(await page.locator('[data-tf-nearby-person="船長"]').count(), 0);
  assert.ok(await page.locator("[data-tf-ensemble-save]").isDisabled());
  await checks.filter({hasText: "千景"}).click();
  assert.ok(await page.locator("[data-tf-ensemble-save]").isEnabled());
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  await page.locator("[data-tf-ensemble-save]").click();
  await page.locator("[data-tf-correct-listen]").click();
  await page.locator('[data-tf-line="4"][aria-current=true]').waitFor();
  await audio.evaluate(a => a.pause());
  assert.match(await line.innerText(), /花音.*千景|千景.*花音/);
  await page.locator("[data-tf-correct]").click();
  await page.locator('[data-tf-pick="澪"]').click();
  await page.locator("[data-tf-correct-listen]").click();
  await page.locator('[data-tf-line="4"][aria-current=true]').waitFor();
  await audio.evaluate(a => a.pause());
  assert.match(await line.innerText(), /澪[\s\S]*花音/);
  await page.locator("[data-tf-retake]").click();
  await page.locator("[data-tf-line-voice]").selectOption({ label: "千景" });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  await page.locator("[data-tf-record]").click();
  await line.filter({ hasText: "個別収録" }).waitFor();
  assert.match(await line.innerText(), /澪[\s\S]*千景/);
  await page.waitForFunction(() => Number.isFinite(document.querySelector("[data-tf-audio]")?.duration));
  await audio.evaluate(a => { a.currentTime = a.duration - 0.18; return a.play(); });
  const finished = page.waitForResponse(r => r.url().endsWith("/listening") &&
    r.request().postDataJSON()?.position?.book_end === true);
  await page.locator("h2").filter({ hasText: "夜明け" }).waitFor();
  const point = (await (await finished).json()).position;
  assert.equal(point.seconds, 0);
  assert.equal(point.chapter, 0);
  await page.getByRole("button", { name: /章一覧/ }).click();
  await page.locator("[data-tf-resume]").filter({hasText:"もう一度聴く"}).click();
  await page.locator("h2").filter({hasText:"冒頭"}).waitFor();
  assert.deepEqual(errors, []);
  console.log("PASS script player: correction, chapter rebuild, custom CV, 320px, next chapter");

  await page.goto("http://127.0.0.1:" + Number(process.argv[2]) + "/");
  await page.getByText("ライブラリ", { exact: true }).first().click();
  await page.getByText("月白の航路", { exact: true }).first().click();
  await page.locator("[data-tf-voice-open]").click();
  await page.locator('[data-tf-role="澪"] button').click();
  await page.locator('[data-tf-cv-make-for]').click();
  assert.equal(await page.locator('[data-tf-cv-age]').inputValue(), "");
  assert.ok(await page.locator('[data-tf-cv-make]').isDisabled());
  await page.locator('[data-tf-profile-start]').click();
  await page.locator("[data-tf-profile-apply]").waitFor();
  await page.reload();
  await page.getByText("ライブラリ", { exact: true }).first().click();
  await page.getByText("月白の航路", { exact: true }).first().click();
  await page.locator("[data-tf-voice-open]").click();
  await page.locator('[data-tf-role="澪"] button').click();
  await page.locator("[data-tf-cv-make-for]").click();
  assert.equal(await page.locator("[data-tf-cv-age]").inputValue(), "");
  await page.locator('[data-tf-profile-apply]').click();
  assert.equal(await page.locator('[data-tf-cv-age]').inputValue(), "27");
  assert.match(await page.locator('#tf-cv-text').inputValue(), /透明感/);
  assert.ok(await page.locator('[data-tf-cv-make]').isEnabled());
  for (const width of [320, 1280]) {
    await page.setViewportSize({ width, height: width === 320 ? 1230 : 1000 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    if (process.env.TF_PROFILE_SHOTS)
      await page.screenshot({ path: process.env.TF_PROFILE_SHOTS + "/profile-" + width + ".png", fullPage: true });
  }
  const request = page.waitForRequest(r => r.method() === "POST" && r.url().endsWith("/cv/drafts"));
  await page.locator('[data-tf-cv-make]').click();
  assert.match((await request).postDataJSON().description, /^27歳の女性。澄んだ/);
  assert.deepEqual(errors, []);
  console.log("PASS CV profile: unknown defaults, read, apply, candidate request, 320px and 1280px");
  await embedded(browser, process.argv[2]);
}
