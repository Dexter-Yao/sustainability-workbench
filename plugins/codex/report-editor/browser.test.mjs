// ABOUTME(en): Exercises chapter reading, editing, stale writes and review through localhost Chromium.
import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdtemp, mkdir, readFile, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { after, before, test } from "node:test";
import { startServer } from "./serve.mjs";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.REPORT_EDITOR_PLAYWRIGHT ?? "playwright");
const artifacts = resolve(process.env.REPORT_EDITOR_ARTIFACTS ?? "tmp/codex-report-editor");
const fixture = join(artifacts, "jinli-editor.json");
const governance = '[id="supply_chain.gov_policy"]';
const risk = '[id="supply_chain.iro_engagement_and_risk"]';
let browser;

before(async () => {
  await mkdir(artifacts, { recursive: true });
  browser = await chromium.launch(process.env.REPORT_EDITOR_CHROME
    ? { executablePath: process.env.REPORT_EDITOR_CHROME } : { channel: "chrome" });
});
after(async () => browser?.close());

async function scenario(t) {
  const dir = await mkdtemp(join(artifacts, "browser-"));
  const file = join(dir, "state.json");
  const server = startServer(fixture, file);
  await once(server, "listening");
  const url = `http://localhost:${server.address().port}`;
  t.after(async () => {
    await new Promise((resolveClose) => server.close(resolveClose));
    await rm(dir, { recursive: true, force: true });
  });
  const errors = [];
  return {
    url, file, errors,
    async page(path = "/", viewport = { width: 1360, height: 900 }, locale = "zh-TW", configure) {
      const page = await browser.newPage({ viewport, locale });
      page.on("pageerror", (error) => errors.push(error.message));
      await configure?.(page);
      await page.goto(url + path);
      t.after(async () => page.close());
      return page;
    },
  };
}

const heading = (page) => page.getByRole("heading", { level: 1 });
async function edit(page, selector, text) {
  const paragraph = page.locator(selector);
  await paragraph.click();
  await paragraph.fill(text);
  await heading(page).click();
}
async function screenshot(page, name) {
  await page.screenshot({ path: join(artifacts, name + ".png") });
}

test("chapters show stable headings, facility source locations and the report table", async (t) => {
  const run = await scenario(t);
  const page = await run.page();
  await heading(page).waitFor();
  assert.equal(await heading(page).innerText(), "供應鏈管理");
  await page.getByRole("button", { name: "風險管理", exact: true }).click();
  await page.locator(risk).click();
  assert.match(await page.locator("#inspector-body").innerText(), /第 12 段.*現場審核發現/s);
  await screenshot(page, "01-chapter-source");
  await page.getByRole("button", { name: "持份者參與", exact: true }).click();
  assert.equal(await heading(page).innerText(), "持份者參與");
  const reportTable = page.getByRole("table");
  assert.match(await reportTable.innerText(), /持份者參與情況/);
  assert.ok(await reportTable.getByRole("row").count() > 4);
  const locked = page.locator(".block[data-locked=true] .prose").first();
  await locked.press("Enter");
  assert.equal(await locked.getAttribute("contenteditable"), null);
  const forbidden = await page.evaluate(async (blockId) => (await fetch("/prototype", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: "save_chapter", arguments: { revision: 1, chapterId: "sm.stakeholder", edits: [{ blockId, text: "改動" }] } }),
  })).json(), await locked.getAttribute("id"));
  assert.deepEqual(forbidden, { code: "BLOCK_NOT_EDITABLE" });
  await screenshot(page, "02-report-table");
  assert.deepEqual(run.errors, []);
});

test("one click edits the paragraph and leaving it keeps a chapter draft", async (t) => {
  const run = await scenario(t);
  const page = await run.page();
  const paragraph = page.locator(governance);
  await paragraph.waitFor();
  const original = await paragraph.innerText();
  await paragraph.click();
  assert.equal(await paragraph.evaluate((element) => element === document.activeElement), true);
  assert.equal(await page.getByRole("button", { name: /編輯段落|完成編輯/ }).count(), 0);
  await page.keyboard.insertText("補充");
  const draft = await paragraph.innerText();
  assert.equal(draft.replace("補充", ""), original);
  await screenshot(page, "09-direct-edit");

  await heading(page).click();
  assert.equal(await paragraph.evaluate((element) => element === document.activeElement), false);
  assert.equal(await paragraph.innerText(), draft);
  await page.getByText("有未儲存的修改", { exact: true }).waitFor();
  await assert.rejects(readFile(run.file, "utf8"), { code: "ENOENT" });

  await page.getByRole("button", { name: "儲存本章" }).click();
  await page.getByText("已儲存", { exact: true }).waitFor();
  assert.equal(JSON.parse(await readFile(run.file, "utf8")).changes["supply_chain.gov_policy"], draft);
  assert.equal(await paragraph.evaluate((element) => element === document.activeElement), false);
  assert.deepEqual(run.errors, []);
});

test("iframe fills the desktop on open and attaches only the explicitly selected text", async (t) => {
  const run = await scenario(t);
  const viewport = { width: 1720, height: 960 };
  const page = await run.page("/host-probe", viewport);
  const app = page.frameLocator("iframe");
  await page.locator('iframe[data-mode="fullscreen"]').waitFor();
  await heading(app).waitFor();
  assert.deepEqual(await page.locator("iframe").boundingBox(), { x: 0, y: 0, ...viewport });
  assert.equal(await app.getByRole("button", { name: "全螢幕", exact: true }).count(), 0);
  const outline = await app.locator("#outline").boundingBox();
  const documentArea = await app.locator("#page").boundingBox();
  const inspector = await app.locator("#inspector").boundingBox();
  assert.equal(outline.x, 0);
  assert.equal(inspector.x + inspector.width, viewport.width);
  assert.ok(documentArea.width > 900);
  assert.equal((await page.evaluate(() => probeReceipts))
    .filter((item) => item.method === "ui/request-display-mode").length, 1);
  await screenshot(page, "00-full-width");
  const paragraph = app.locator(governance);
  await paragraph.focus();
  const expected = await paragraph.evaluate((el) => {
    const range = document.createRange();
    const start = el.firstChild;
    const end = start.textContent.indexOf("。") + 1;
    range.setStart(start, 0);
    range.setEnd(start, end);
    window.getSelection().removeAllRanges();
    window.getSelection().addRange(range);
    return range.toString();
  });
  await app.getByRole("button", { name: "預覽 Agent 選區", exact: true }).click();
  assert.equal(await app.locator(".selection blockquote").innerText(), expected);
  assert.equal((await page.evaluate(() => probeReceipts)).filter((item) => item.method === "ui/update-model-context").length, 0);
  await app.getByRole("button", { name: "附加至 Agent 上下文", exact: true }).click();
  await app.getByText("已附加選區。下一次對話可引用這段內容。").waitFor();
  const receipts = await page.evaluate(() => probeReceipts);
  assert.deepEqual(receipts.filter((item) => item.method === "ui/update-model-context"), [{
    method: "ui/update-model-context",
    params: { content: [{ type: "text", text: "供應鏈管理 › 管治\n\n" + expected }] },
  }]);
  await screenshot(page, "03-agent-selection");
  await edit(app, governance, "本章從嵌入式編輯器儲存。");
  await app.getByRole("button", { name: "儲存本章" }).click();
  await app.getByText("已儲存", { exact: true }).waitFor();
  assert.equal((await page.evaluate(() => probeReceipts)).filter((item) =>
    item.method === "tools/call" && item.params.name === "save_chapter").length, 1);
  assert.deepEqual(run.errors, []);
});

test("competing writers preserve the current report and retain the stale editor draft", async (t) => {
  const run = await scenario(t);
  const left = await run.page();
  const right = await run.page();
  await heading(left).waitFor();
  await heading(right).waitFor();
  await edit(left, governance, "第一個視窗已儲存的修訂。");
  await edit(right, governance, "第二個視窗尚未儲存的修訂。");
  await left.getByRole("button", { name: "儲存本章" }).click();
  await left.getByText("已儲存", { exact: true }).waitFor();
  await right.getByRole("button", { name: "儲存本章" }).click();
  await right.getByText("版本已更新", { exact: true }).waitFor();
  const written = await readFile(run.file, "utf8");
  assert.equal(JSON.parse(written).changes["supply_chain.gov_policy"], "第一個視窗已儲存的修訂。");
  assert.equal(await right.locator(governance).innerText(), "第二個視窗尚未儲存的修訂。");
  await right.getByText("核對版本", { exact: true }).click();
  await right.getByText("第一個視窗已儲存的修訂。", { exact: true }).waitFor();
  await screenshot(right, "04-stale-save");
  await right.getByRole("button", { name: "保留此頁修改並更新版本" }).click();
  assert.equal(await readFile(run.file, "utf8"), written);
  await right.getByRole("button", { name: "儲存本章" }).click();
  await right.getByText("已儲存", { exact: true }).waitFor();
  await right.getByRole("button", { name: "持份者參與", exact: true }).click();
  await right.reload();
  assert.equal(await heading(right).innerText(), "供應鏈管理");
  assert.equal(await right.locator(governance).innerText(), "第二個視窗尚未儲存的修訂。");
  assert.deepEqual(run.errors, []);
});

test("export review confirms a batch and still shows a blocked item with a chapter link", async (t) => {
  const run = await scenario(t);
  const page = await run.page();
  await heading(page).waitFor();
  const review = page.getByRole("button", { name: "匯出前檢查" });
  await review.click();
  const panel = page.getByRole("dialog");
  assert.equal(await panel.getByText(/待確認 ·/).count(), 2);
  assert.match(await panel.innerText(), /正式 Word 匯出暫不可用/);
  await screenshot(page, "05-export-review");
  await panel.getByRole("button", { name: "確認這 2 項" }).click();
  await panel.getByText("版本 2", { exact: false }).waitFor();
  assert.equal(await panel.getByText(/已確認 ·/).count(), 2);
  assert.match(await panel.innerText(), /正式 Word 匯出暫不可用/);
  await panel.getByRole("button", { name: "定位正文" }).last().click();
  assert.equal(await page.evaluate(() => document.activeElement.dataset.blockId), "supply_chain.strategy_green_procurement");
  await edit(page, governance, "已修訂供應商準則一段。");
  await page.getByRole("button", { name: "儲存本章" }).click();
  await page.getByText("已儲存", { exact: true }).waitFor();
  await review.click();
  assert.equal(await panel.getByText(/待確認 ·/).count(), 1);
  assert.equal(await panel.getByText(/已確認 ·/).count(), 1);
  assert.deepEqual(run.errors, []);
});

test("narrow view keeps chapter navigation and actions within the viewport", async (t) => {
  const run = await scenario(t);
  const viewport = { width: 390, height: 850 };
  const page = await run.page("/host-probe", viewport, "en-GB");
  const app = page.frameLocator("iframe");
  await heading(app).waitFor();
  assert.deepEqual(await page.locator("iframe").boundingBox(), { x: 0, y: 0, ...viewport });
  assert.equal(await app.locator("html").evaluate((root) => root.scrollWidth), viewport.width);
  const review = app.getByRole("button", { name: "Review before export" });
  assert.ok(await review.isVisible());
  await screenshot(page, "06-narrow");
  await review.click();
  const dialog = app.getByRole("dialog");
  assert.ok(await dialog.getByRole("button", { name: "Confirm 2 items" }).isVisible());
  assert.equal(await dialog.evaluate((element) => element.scrollWidth), await dialog.evaluate((element) => element.clientWidth));
  assert.deepEqual(run.errors, []);
});

test("browser language localizes controls and review while the report stays in Traditional Chinese", async (t) => {
  const run = await scenario(t);
  const cases = [
    ["en-GB", "en", "Report editor", "Review before export", "Ready to confirm", "Go to paragraph"],
    ["zh-SG", "zh-Hans", "报告正文", "导出前检查", "可确认事项", "定位正文"],
    ["zh-HK", "zh-Hant", "報告正文", "匯出前檢查", "可確認事項", "定位正文"],
    ["fr-CA", "en", "Report editor", "Review before export", "Ready to confirm", "Go to paragraph"],
  ];
  for (const [locale, lang, title, review, candidates, jump] of cases) {
    const page = await run.page("/", undefined, locale);
    await heading(page).waitFor();
    assert.equal(await page.locator("html").getAttribute("lang"), lang);
    assert.equal(await page.title(), title);
    assert.equal(await heading(page).innerText(), "供應鏈管理");
    assert.equal(await heading(page).getAttribute("lang"), "zh-Hant");
    assert.match(await page.locator(governance).innerText(), /《供應商行為準則》/);
    await page.getByRole("button", { name: review }).click();
    const dialog = page.getByRole("dialog");
    assert.ok(await dialog.getByRole("heading", { name: candidates }).isVisible());
    assert.equal(await dialog.getByRole("button", { name: jump }).count(), 3);
    assert.match(await dialog.locator("bdi").first().innerText(), /供應商名錄及評核記錄/);
    if (locale === "en-GB") await screenshot(page, "07-interface-english");
    if (locale === "zh-SG") await screenshot(page, "08-interface-simplified");
  }
  assert.deepEqual(run.errors, []);
});

test("embedded locale prefers the host and skips an unsupported browser preference", async (t) => {
  const run = await scenario(t);
  const page = await run.page("/host-probe?locale=zh-HK", undefined, "en-US");
  const app = page.frameLocator("iframe");
  await app.getByRole("button", { name: "匯出前檢查" }).waitFor();
  assert.equal(await app.locator("html").getAttribute("lang"), "zh-Hant");
  assert.equal(await page.locator("iframe").getAttribute("title"), "報告正文");
  const preferenceList = await browser.newPage();
  t.after(async () => preferenceList.close());
  await preferenceList.addInitScript(() => {
    Object.defineProperty(navigator, "languages", { value: ["ja-JP", "zh-Hant-CN"] });
  });
  await preferenceList.goto(run.url);
  await preferenceList.getByRole("button", { name: "匯出前檢查" }).waitFor();
  assert.equal(await preferenceList.locator("html").getAttribute("lang"), "zh-Hant");
  assert.deepEqual(run.errors, []);
});

test("private MCP results bind the editor, evidence batch and Word action to the saved version", async (t) => {
  const run = await scenario(t);
  const projection = JSON.parse(await readFile(fixture, "utf8"));
  const reportId = "f1de32e8-168c-4dca-a1d3-e147d1ee7cc0";
  const revision = (number) => `1dfdbf73-35a3-4e21-85b6-00000000000${number}`;
  const panelToken = "synthetic-panel-token";
  let current = revision(1);
  const fingerprint = "c".repeat(64);
  let hasConflict = true;
  let confirmed = false;
  let exportCalls = 0;
  let refreshCalls = 0;
  let originalsChanged = false;
  const word = {
    type: "resource",
    resource: {
      uri: "file:///report.docx",
      mimeType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      blob: "c3ludGhldGljLWJ5dGVz",
    },
  };
  projection.chapters.find((chapter) => chapter.id === projection.initialChapter).generationAvailable = true;
  projection.chapters.find((chapter) => chapter.id === projection.initialChapter).ref = "chapter-demo";
  const page = await run.page("/host-probe", undefined, "en-US", (page) => page.route("**/prototype", async (route) => {
    const { name, arguments: params } = route.request().postDataJSON();
    const open = name === "read_report" && !params.panelToken;
    if (!open) assert.equal(params.panelToken, panelToken);
    if (!open) assert.equal(params.reportId, reportId);
    if (name === "read_report" && !open) refreshCalls += 1;
    if (name === "save_chapter") {
      assert.equal(params.revision, current);
      assert.equal(params.chapterId, projection.initialChapter);
      if (originalsChanged) {
        await route.fulfill({ json: { structuredContent: { code: "SOURCE_CHANGED" }, isError: true } });
        return;
      }
      assert.deepEqual(params.edits, [{ blockId: "supply_chain.gov_policy", text: "新版已儲存。" }]);
      projection.chapters.flatMap((chapter) => chapter.groups).flatMap((group) => group.blocks)
        .find((block) => block.id === params.edits[0].blockId).text = params.edits[0].text;
      current = revision(2);
    }
    if (name === "refresh_sources") {
      assert.equal(params.revision, revision(3));
      originalsChanged = false;
      confirmed = false;
      current = revision(4);
    }
    if (name === "confirm_evidence") {
      assert.equal(params.revision, current);
      assert.deepEqual(params.fingerprints, [fingerprint]);
      confirmed = true;
      current = revision(3);
    }
    if (name === "resolve_evidence_conflict") {
      assert.equal(params.revision, current);
      assert.equal(params.blockId, "supply_chain.gov_policy");
      assert.equal(hasConflict, true);
      hasConflict = false;
    }
    if (name === "export_word") {
      exportCalls += 1;
      assert.equal(params.revision, revision(3));
      assert.equal(confirmed, true);
      await route.fulfill({ json: {
        structuredContent: { path: "exports/report.docx", fileName: "report.docx" },
        _meta: { download: word },
      } });
      return;
    }
    const report = {
      ...projection,
      reportId,
      language: "zh-Hant",
      revision: current,
      lastChapter: projection.initialChapter,
      review: [{
        id: "evidence-projection", title: "Disclosure from the report",
        status: hasConflict ? "blocked" : "confirmable", canResolveConflict: hasConflict,
        diagnosticCode: hasConflict ? "conflict" : "pending_confirmation",
        blockId: "supply_chain.gov_policy",
        evidence: { sources: [
          { name: "第一份資料", location: "表三 · 供應商管理慣例", excerpts: ["供應商需簽署準則。"] },
          { name: "第二份資料", kind: "paragraph", ordinal: 12, excerpts: ["已於年度內完成評核。"] },
        ] },
        fingerprint, confirmed,
      }],
      exportReady: confirmed,
    };
    await route.fulfill({ json: {
      structuredContent: { status: "available" },
      _meta: { panelToken: open ? panelToken : undefined, report },
    } });
  }));
  const app = page.frameLocator("iframe");
  await app.getByRole("heading", { name: "供應鏈管理" }).waitFor();
  assert.ok(!(await app.locator("#report-meta").innerText()).includes("Synthetic"));
  await app.getByRole("button", { name: "Ask Agent to draft" }).click();
  await app.getByText("Draft requested.", { exact: false }).waitFor();
  const draftCall = (await page.evaluate(() => probeReceipts)).find((entry) => entry.method === "ui/message");
  assert.equal(draftCall.params.role, "user");
  assert.match(draftCall.params.content[0].text, /draft “供應鏈管理” \(chapter-demo\)/);
  assert.doesNotMatch(draftCall.params.content[0].text, new RegExp(reportId));

  await edit(app, governance, "新版已儲存。");
  const refresh = app.getByRole("button", { name: "Load saved version" });
  assert.equal(await refresh.isDisabled(), true);
  assert.equal(refreshCalls, 0);
  assert.equal(await app.locator(governance).innerText(), "新版已儲存。");
  await app.getByRole("button", { name: "Save chapter" }).click();
  await app.getByText("Saved", { exact: true }).waitFor();
  await refresh.click();
  await page.waitForFunction(() => probeReceipts.some((entry) =>
    entry.method === "tools/call" && entry.params?.name === "read_report"));
  await app.getByText("Saved", { exact: true }).waitFor();
  assert.equal(refreshCalls, 1);
  assert.equal(await app.locator(governance).innerText(), "新版已儲存。");

  await app.getByRole("button", { name: "Review before export" }).click();
  const dialog = app.getByRole("dialog");
  await dialog.getByText("Disclosure from the report").waitFor();
  assert.deepEqual(await dialog.locator(".review-source blockquote").allTextContents(), [
    "供應商需簽署準則。", "已於年度內完成評核。",
  ]);
  await dialog.getByText("Paragraph 12", { exact: true }).waitFor();
  const resolveConflict = dialog.getByRole("button", { name: "Use the current evidence" });
  await resolveConflict.waitFor();
  await screenshot(page, "14-source-conflict");
  assert.equal(await dialog.getByRole("button", { name: "Confirm 1 item" }).count(), 0);
  await resolveConflict.click();
  await resolveConflict.waitFor({ state: "hidden" });
  await screenshot(page, "10-private-evidence-review");
  assert.equal(await dialog.getByRole("button", { name: "Export final Word" }).count(), 0);
  assert.equal(exportCalls, 0);
  await dialog.getByRole("button", { name: "Confirm 1 item" }).click();
  await dialog.getByRole("button", { name: "Export final Word" }).click();
  await dialog.getByText("exports/report.docx").waitFor();
  assert.equal(exportCalls, 1);
  await dialog.getByRole("button", { name: "Save a copy" }).click();
  await page.waitForFunction(() => probeReceipts.some((entry) => entry.method === "ui/download-file"));
  const receipts = await page.evaluate(() => probeReceipts);
  assert.deepEqual(receipts.filter((entry) => entry.method === "ui/download-file"), [{
    method: "ui/download-file", params: { contents: [word] },
  }]);
  assert.deepEqual(run.errors, []);
  await screenshot(page, "11-private-export-receipt");

  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  originalsChanged = true;
  await edit(app, governance, "資料變更前的人工修訂。");
  await app.getByRole("button", { name: "Save chapter" }).click();
  await app.getByText("Selected sources changed", { exact: true }).waitFor();
  await app.getByRole("button", { name: "Recheck selected sources" }).click();
  await app.getByText("New version available", { exact: true }).waitFor();
  assert.equal(current, revision(4));
  assert.equal(await app.locator(governance).innerText(), "資料變更前的人工修訂。");
  await app.getByText("Compare versions", { exact: true }).click();
  await app.getByText("新版已儲存。", { exact: true }).waitFor();
  await app.getByRole("button", { name: "Keep my edits and use the latest version" }).click();
  await app.getByText("Unsaved changes", { exact: true }).waitFor();
  assert.equal(await app.locator(governance).innerText(), "資料變更前的人工修訂。");
});

test("new report and reviewed answers use the interaction language and private panel actions", async (t) => {
  const run = await scenario(t);
  const projection = JSON.parse(await readFile(fixture, "utf8"));
  projection.reportId = "f1de32e8-168c-4dca-a1d3-e147d1ee7cc0";
  projection.language = "zh-Hant";
  projection.revision = "1dfdbf73-35a3-4e21-85b6-000000000099";
  projection.selectedFiles = ["來源.docx"];
  const panelToken = "collection-panel-token";
  let showProposal = false;
  let collected = false;
  const page = await run.page("/host-probe?locale=en-US", undefined, "en-US", (page) =>
    page.route("**/prototype", async (route) => {
      const { name, arguments: params } = route.request().postDataJSON();
      if (name === "read_report") {
        const setup = { setup: true, interactionLocale: "zh-Hans", panelToken };
        const inputProposal = {
          id: "proposal-demo",
          rows: [{ label: "能源耗用", answer: "10.5", unit: "兆瓦時", note: "年度合計" }],
        };
        const proposal = { report: projection, inputProposal, interactionLocale: "zh-Hans", panelToken };
        await route.fulfill({ json: { structuredContent: { opened: true }, _meta: showProposal ? proposal : setup } });
      } else if (name === "start_report") {
        assert.deepEqual(params, { panelToken, selectedFiles: ["來源.docx"] });
        await route.fulfill({ json: { _meta: { report: projection } } });
      } else {
        assert.equal(name, "save_report_inputs");
        assert.deepEqual(params, { panelToken, reportId: projection.reportId,
          revision: projection.revision, proposalId: "proposal-demo" });
        collected = true;
        await route.fulfill({ json: { _meta: { report: projection } } });
      }
    }));
  const app = page.frameLocator("iframe");
  await app.getByRole("heading", { name: "开始编制港交所繁体中文报告" }).waitFor();
  assert.equal(await app.locator("html").getAttribute("lang"), "zh-Hans");
  await app.getByRole("textbox", { name: "资料原件" }).fill("來源.docx");
  await screenshot(page, "12-blank-project-setup");
  await app.getByRole("button", { name: "创建报告" }).click();
  await app.getByRole("heading", { name: "供應鏈管理", level: 1 }).waitFor();
  assert.equal(await heading(app).getAttribute("lang"), "zh-Hant");
  showProposal = true;
  await page.reload();
  const inputReview = app.getByRole("dialog", { name: "核对补充资料" });
  await inputReview.getByText("10.5 兆瓦時 · 年度合計").waitFor();
  await screenshot(page, "13-reviewed-inputs");
  await inputReview.getByRole("button", { name: "确认并保存" }).click();
  await inputReview.waitFor({ state: "hidden" });
  assert.ok(collected);
  assert.deepEqual(run.errors, []);
});
