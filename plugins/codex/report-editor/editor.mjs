// ABOUTME(en): Chapter navigation and block editing. Drafts live in the editor until a guarded chapter save.
// ABOUTME(en): Only an explicitly reviewed text selection passes through the model context bridge.
import { interfaceMessages } from "./messages.mjs";
import { connect } from "./transport.mjs";

const reportLang = { lang: "zh-Hant" };
const byId = (id) => document.getElementById(id);
const page = byId("page");
const inspector = byId("inspector-body");
const dialog = byId("review-dialog");
const collection = byId("collection-dialog");
const files = byId("files");
const save = byId("save");
const refresh = byId("refresh");
const generate = byId("generate");
const review = byId("review");
let transport;
let copy;
let report;
let chapterId;
let selectedId;
let selection;
let preview;
let latest;
let busy = false;
let sourcesChanged = false;
let draftRequestPending = false;
let edits = new Map();
let exported;
const activeChapter = () => report.chapters.find((chapter) => chapter.id === chapterId);
const blocks = (chapter) => chapter.groups.flatMap((group) => group.blocks);
const findBlock = (id, projection = report) => projection.chapters.flatMap(blocks).find((block) => block.id === id);
const locate = (id) => document.getElementById(id);
const setStatus = (message) => { byId("status").textContent = message; };

function reportArguments(args = {}) {
  return report?.reportId ? { reportId: report.reportId, ...args } : args;
}

function loadProjection(projection) {
  if (!projection?.chapters?.length || !Array.isArray(projection.review)) {
    throw new Error("INVALID_REPORT_PROJECTION");
  }
  if (report?.reportId && projection.reportId !== report.reportId) throw new Error("WRONG_REPORT");
  report = projection;
  sourcesChanged = report.review.some((item) => item.diagnosticCode === "selected_source_changed");
  reportLang.lang = report.language ?? "zh-Hant";
  if (!activeChapter()) chapterId = report.lastChapter ?? report.initialChapter;
  if (!activeChapter()) chapterId = report.chapters[0].id;
}

function node(tag, text, attributes = {}) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  return element;
}
function button(text, action, attributes = {}) {
  const el = node("button", text, { type: "button", ...attributes });
  el.addEventListener("click", action);
  return el;
}

function showEvidence(container, evidence, className) {
  const sources = new Map();
  for (const source of evidence.sources ?? [evidence]) {
    let detail = sources.get(source.name);
    if (!detail) {
      detail = node("section", "", { class: className, ...reportLang });
      if (source.name) detail.append(node("strong", source.name));
      sources.set(source.name, detail);
      container.append(detail);
    }
    const location = copy.sourceLocation[source.kind]?.(source.ordinal) ?? source.location;
    if (location) detail.append(node("p", location, { class: "support" }));
    for (const excerpt of source.excerpts ?? []) detail.append(node("blockquote", excerpt));
  }
}

function updateStatus() {
  const savedStatus = edits.size ? copy.dirty : copy.saved;
  const currentStatus = latest ? copy.conflictStatus : sourcesChanged ? copy.sourcesChanged : savedStatus;
  setStatus(busy ? copy.saving : currentStatus);
  refresh.textContent = sourcesChanged ? copy.refreshSources : copy.refresh;
  refresh.disabled = busy || Boolean(latest) || (edits.size > 0 && !sourcesChanged);
  files.disabled = busy || Boolean(latest) || edits.size > 0;
  generate.hidden = !transport.send || !activeChapter().generationAvailable;
  generate.disabled = draftRequestPending || busy || Boolean(latest) || sourcesChanged || edits.size > 0;
  save.disabled = busy || Boolean(latest) || sourcesChanged || !edits.size;
}

function chooseBlock(id) {
  if (selectedId !== id) preview = null;
  selectedId = id;
  for (const block of page.querySelectorAll(".block")) {
    block.dataset.selected = String(block.dataset.blockId === id);
  }
  drawInspector();
}

function showBlock(id) {
  const chapter = report.chapters.find((chapter) => blocks(chapter).some((block) => block.id === id));
  if (!chapter) return;
  if (chapter.id !== chapterId) selectChapter(chapter.id);
  const paragraph = locate(id);
  paragraph?.scrollIntoView({ block: "center" });
  focusBlock(id);
}

function focusBlock(id) {
  locate(id)?.closest(".block")?.focus({ preventScroll: true });
}

function selectChapter(id) {
  if (id === chapterId || busy) return;
  if (edits.size) {
    setStatus(copy.switchHint);
    return;
  }
  chapterId = id;
  selectedId = undefined;
  preview = null;
  draw();
  locate("chapter-title").focus();
}

function drawNavigation() {
  const list = byId("chapter-list");
  list.replaceChildren();
  for (const chapter of report.chapters) {
    const control = button(chapter.title, () => selectChapter(chapter.id), reportLang);
    if (chapter.id === chapterId) control.setAttribute("aria-current", "page");
    list.append(control);
    if (chapter.id !== chapterId) continue;
    for (const group of chapter.groups.filter((group) => group.title)) {
      list.append(button(group.title, () => locate(group.id).scrollIntoView({ block: "start" }),
        { class: "subchapter", ...reportLang }));
    }
  }
}

function drawInspector() {
  inspector.replaceChildren();
  if (preview) {
    const panel = node("section", "", { class: "selection" });
    const outcome = node("p", "", { role: "status", class: "support" });
    const attach = button(copy.attach, async () => {
      attach.disabled = true;
      try {
        if (transport.attach) {
          await transport.attach(preview.chapter + "\n\n" + preview.text);
          outcome.textContent = copy.attached;
        } else {
          outcome.textContent = copy.localOnly;
        }
      } catch {
        outcome.textContent = copy.selectionFailed;
        attach.disabled = false;
      }
    });
    const close = button(copy.selectionDismiss, () => {
      preview = null;
      focusBlock(selectedId);
    });
    const actions = node("div", "", { class: "selection-actions" });
    actions.append(attach, close);
    panel.append(node("strong", copy.selection), node("p", preview.chapter, { class: "support", ...reportLang }),
      node("blockquote", preview.text, reportLang), actions, outcome);
    inspector.append(panel);
  }
  const block = findBlock(selectedId);
  if (block?.kind === "paragraph") {
    const status = !block.editable ? copy.locked : block.edited ? copy.edited : null;
    if (status) inspector.append(node("p", status, { class: "support" }));
  }
  const evidence = block?.evidence;
  if (!evidence) {
    inspector.append(node("p", selectedId ? copy.noEvidence : copy.inspectHint, { class: "support" }));
    return;
  }
  showEvidence(inspector, evidence, "evidence");
}

function paragraph(block) {
  const wrapper = node("div", "", { class: "block", "data-block-id": block.id, tabindex: "-1" });
  const prose = node("p", edits.get(block.id) ?? block.text,
    { class: "prose", id: block.id, tabindex: "0", ...reportLang });
  wrapper.addEventListener("focus", () => chooseBlock(block.id));
  prose.addEventListener("focus", () => chooseBlock(block.id));
  prose.addEventListener("pointerup", () => {
    if (selectedId !== block.id) chooseBlock(block.id);
  });
  wrapper.append(prose);
  if (block.editable) {
    prose.contentEditable = "plaintext-only";
    prose.setAttribute("role", "textbox");
    prose.setAttribute("aria-label", copy.editField);
    prose.setAttribute("aria-multiline", "true");
    prose.addEventListener("keydown", (event) => {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape") {
        event.preventDefault();
        focusBlock(block.id);
      }
    });
    prose.addEventListener("input", () => {
      const text = prose.innerText;
      if (text === block.text) edits.delete(block.id);
      else edits.set(block.id, text);
      wrapper.dataset.dirty = String(edits.has(block.id));
      if (preview) {
        preview = null;
        drawInspector();
      }
      updateStatus();
    });
    const selectedControl = button(copy.select, () => {
      if (selection?.id !== block.id) return;
      const group = activeChapter().groups.find((entry) => entry.blocks.some((item) => item.id === block.id));
      preview = { text: selection.text, chapter: [activeChapter().title, group.title].filter(Boolean).join(" › ") };
      drawInspector();
      inspector.querySelector(".selection button").focus({ preventScroll: true });
      if (innerWidth <= 610) inspector.scrollIntoView({ block: "nearest" });
    }, { class: "selection-trigger", "data-selection-control": "" });
    // Preserve the DOM selection until the preview can capture it.
    selectedControl.addEventListener("pointerdown", (event) => event.preventDefault());
    selectedControl.hidden = true;
    wrapper.append(selectedControl);
  } else {
    wrapper.dataset.locked = "true";
  }
  wrapper.dataset.dirty = String(edits.has(block.id));
  wrapper.dataset.selected = String(selectedId === block.id);
  return wrapper;
}

document.addEventListener("selectionchange", () => {
  const browserSelection = window.getSelection();
  const element = browserSelection.anchorNode?.parentElement?.closest(".prose");
  const focus = browserSelection.focusNode?.parentElement?.closest(".prose");
  const text = browserSelection.toString().trim();
  const controlFocused = document.activeElement?.hasAttribute("data-selection-control");
  if (!controlFocused) {
    selection = element && element === focus && text && findBlock(element.id)?.editable
      ? { id: element.id, text } : null;
  }
  for (const control of page.querySelectorAll("[data-selection-control]")) {
    control.hidden = control.closest(".block").dataset.blockId !== selection?.id;
  }
});

function table(block) {
  const result = node("table", "", reportLang);
  if (block.caption) result.createCaption().textContent = block.caption;
  const header = result.createTHead().insertRow();
  for (const label of block.rows[0] ?? []) header.append(node("th", label, { scope: "col" }));
  const body = result.createTBody();
  for (const row of block.rows.slice(1)) {
    const tr = body.insertRow();
    for (const value of row) tr.insertCell().textContent = value;
  }
  const scroll = node("div", "", { class: "overflow" });
  scroll.append(result);
  return scroll;
}

function showConflict() {
  const box = node("section", "", { class: "conflict", role: "region", "aria-label": copy.compare });
  const details = node("details");
  details.append(node("summary", copy.compare));
  for (const [id, text] of edits) {
    details.append(node("strong", copy.latest), node("p", findBlock(id, latest)?.text, reportLang),
      node("strong", copy.mine), node("p", text, reportLang));
  }
  details.append(button(edits.size ? copy.useMine : copy.useLatest, () => {
    loadProjection(latest);
    latest = null;
    draw();
    if (edits.size) save.focus();
    else locate("chapter-title").focus();
  }));
  box.append(node("p", copy.stale), details);
  return box;
}

function draw() {
  drawNavigation();
  const chapter = activeChapter();
  const column = node("div", "", { class: "document-column" });
  column.append(node("p", report.title, { class: "support", ...reportLang }),
    node("h1", chapter.title, { id: "chapter-title", tabindex: "-1", ...reportLang }));
  if (latest) column.append(showConflict());
  for (const group of chapter.groups) {
    if (group.title) column.append(node("h2", group.title, { id: group.id, ...reportLang }));
    for (const block of group.blocks) column.append(block.kind === "table" ? table(block) : paragraph(block));
  }
  page.replaceChildren(column);
  const metadata = byId("report-meta");
  metadata.replaceChildren(node("span", report.company, reportLang), ` · ${report.year}`);
  if (!report.reportId) metadata.append(` · ${copy.sample}`);
  drawInspector();
  updateStatus();
}

async function saveChapter() {
  if (save.disabled) return;
  const payload = Array.from(edits, ([blockId, text]) => ({ blockId, text }));
  // Drafts submitted as a single chapter snapshot stay fixed until the save returns.
  page.inert = true;
  busy = true;
  updateStatus();
  let error;
  try {
    const result = await transport.tool("save_chapter", reportArguments({
      revision: report.revision, chapterId, edits: payload,
    }));
    if (result.code === "STALE_REVISION" && result.current) latest = result.current;
    else if (result.code === "SOURCE_CHANGED") sourcesChanged = true;
    else if (result.code) error = result.code === "INVALID_TEXT" ? copy.invalidText : copy.saveFailed;
    else {
      loadProjection(result);
      edits.clear();
      preview = null;
    }
  } catch {
    error = copy.saveFailed;
  } finally {
    busy = false;
    page.inert = false;
    draw();
    if (error) setStatus(error);
    if (latest) page.querySelector("summary")?.focus();
    else if (selectedId) focusBlock(selectedId);
  }
}

async function refreshReport() {
  if (refresh.disabled) return;
  busy = true;
  page.inert = true;
  updateStatus();
  let error;
  try {
    const result = sourcesChanged
      ? await transport.tool("refresh_sources", reportArguments({ revision: report.revision }))
      : await transport.tool("read_report", reportArguments());
    const projection = result.code === "STALE_REVISION" ? result.current : result;
    if (!projection?.chapters) throw new Error("REFRESH_UNAVAILABLE");
    if (edits.size) latest = projection;
    else loadProjection(projection);
    exported = null;
  } catch {
    error = copy.refreshFailed;
  } finally {
    busy = false;
    page.inert = false;
  }
  draw();
  if (error) setStatus(error);
}

async function requestDraft() {
  if (generate.disabled || !transport.send) return;
  draftRequestPending = true;
  generate.disabled = true;
  let message;
  try {
    await transport.send(copy.generatePrompt(activeChapter().ref, activeChapter().title));
    message = copy.generateRequested;
  } catch {
    message = copy.generateFailed;
  } finally {
    draftRequestPending = false;
  }
  updateStatus();
  setStatus(message);
}

async function reviewAction(name, { extra = {}, failed, receive }) {
  if (busy) return;
  busy = true;
  for (const control of dialog.querySelectorAll("button")) control.disabled = true;
  let note = "";
  try {
    const result = await transport.tool(name, reportArguments({ revision: report.revision, ...extra }));
    if (result.code === "STALE_REVISION" && result.current) {
      loadProjection(result.current);
      exported = null;
      note = copy.reviewStale;
    } else if (result.code) {
      if (result.report) loadProjection(result.report);
      if (result.code === "SOURCE_CHANGED") sourcesChanged = true;
      note = failed;
    } else {
      receive(result);
    }
  } catch {
    note = failed;
  } finally {
    busy = false;
    draw();
    drawReview(note);
    dialog.querySelector("[autofocus]")?.focus();
  }
}

function reviewItem(item) {
  const row = node("div", "", { class: "review-item" });
  const body = node("div");
  const fallback = copy.reviewItems[item.id];
  const title = item.title ?? fallback?.title;
  const reason = item.reason ?? fallback?.reason ?? copy.diagnostic[item.diagnosticCode];
  const block = findBlock(item.blockId);
  const source = item.evidence ?? block?.evidence;
  if (title) body.append(node("strong", title));
  const state = item.status === "blocked" ? copy.blockers : item.confirmed ? copy.confirmed : copy.pending;
  const description = node("span", reason ?? state, { class: "support" });
  if (source?.name && !report.reportId) description.append(" · ", node("bdi", source.name, reportLang));
  body.append(description);
  if (source && report.reportId) showEvidence(body, source, "review-source");
  if (item.canResolveConflict && !sourcesChanged) {
    body.append(button(copy.resolveConflict, () => reviewAction("resolve_evidence_conflict", {
      extra: { blockId: item.blockId }, failed: copy.collectionFailed, receive: loadProjection,
    })));
  }
  row.append(body);
  if (block) {
    row.append(button(copy.located, () => {
      dialog.close();
      showBlock(block.id);
    }));
  }
  return row;
}

function drawReview(note = "") {
  const entries = report.review;
  const header = node("header");
  header.append(node("h2", copy.review, { id: "dialog-title" }),
    button(copy.close, () => dialog.close(), { autofocus: "" }));
  const description = typeof report.revision === "number"
    ? `${copy.reportRevision(report.revision)} · ${copy.reviewHelp}` : copy.reviewHelp;
  dialog.replaceChildren(header, node("p", description, { class: "support" }));
  if (note) dialog.append(node("p", note, { role: "status" }));
  for (const [status, title] of [["confirmable", copy.candidates], ["blocked", copy.blockers]]) {
    const matches = entries.filter((entry) => entry.status === status);
    if (!matches.length) continue;
    const heading = status === "confirmable" && matches.every((entry) => entry.confirmed) ? copy.confirmed : title;
    dialog.append(node("h3", heading));
    for (const item of matches) dialog.append(reviewItem(item));
  }
  const pending = entries.filter((item) => item.status === "confirmable" && !item.confirmed);
  const fingerprints = pending.map((item) => item.fingerprint);
  const footer = node("footer");
  if (exported?.revision === report.revision) {
    const outcome = node("p", copy.exported, { role: "status", class: "support" });
    outcome.append(" · ", node("bdi", exported.path));
    footer.append(outcome);
    if (exported.download && transport.download) {
      const download = button(copy.download, async () => {
        download.disabled = true;
        try {
          await transport.download(exported.download);
        } catch {
          outcome.append(" ", copy.downloadFailed);
        } finally {
          download.disabled = false;
        }
      });
      footer.append(download);
    }
  } else if (report.exportReady && !sourcesChanged) {
    footer.append(button(copy.exportWord, () => reviewAction("export_word", {
      failed: copy.exportFailed,
      receive(result) {
        if (typeof result.path !== "string" || !result.path) throw new Error("INVALID_EXPORT_RECEIPT");
        exported = { ...result, revision: report.revision };
      },
    }), { class: "primary" }));
  } else {
    footer.append(node("span", copy.blocked, { class: "support" }));
  }
  const batchPresent = !report.reportId || fingerprints.every((fingerprint) => typeof fingerprint === "string" && fingerprint);
  if (!sourcesChanged && pending.length && batchPresent) {
    footer.append(button(copy.confirm(pending.length), () => reviewAction("confirm_evidence", {
      extra: report.reportId ? { fingerprints } : {},
      failed: copy.saveFailed,
      receive: loadProjection,
    }), { class: "primary" }));
  }
  dialog.append(footer);
}

function setInterfaceLanguage(locale) {
  const messages = interfaceMessages(locale, document.documentElement.lang, ...navigator.languages, navigator.language);
  copy = messages.copy;
  document.documentElement.lang = messages.language;
  document.title = copy.app;
  byId("app-name").textContent = copy.app;
  byId("outline-title").textContent = copy.outline;
  byId("inspector-title").textContent = copy.inspector;
}

function collectionForm(title, action, submitLabel, receive) {
  const status = node("p", "", { role: "status" });
  const form = node("form");
  const footer = node("footer");
  const submit = node("button", submitLabel, { type: "submit", class: "primary" });
  if (action !== "start_report") footer.append(button(copy.close, () => collection.close()));
  footer.append(submit);
  form.append(node("h2", title, { id: "collection-title" }), status);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const args = receive.args();
    const controls = [...form.querySelectorAll("button, textarea")];
    for (const control of controls) control.disabled = true;
    try {
      const result = await transport.tool(action, reportArguments(args));
      if (result.code === "STALE_REVISION" && result.current) {
        loadProjection(result.current);
        draw();
        status.textContent = copy.reviewStale;
        submit.remove();
        return;
      }
      if (result.code) throw new Error(result.code);
      receive.success(result);
    } catch {
      status.textContent = copy.collectionFailed;
    } finally {
      for (const control of controls) control.disabled = false;
    }
  });
  return { form, footer };
}

function sourcesForm(initial) {
  const shownRevision = report?.revision;
  const input = node("textarea", "", { id: "selected-files", rows: "5", "aria-describedby": "files-help" });
  input.value = (report?.selectedFiles ?? []).join("\n");
  const { form, footer } = collectionForm(initial ? copy.startTitle : copy.files,
    initial ? "start_report" : "select_report_sources", initial ? copy.startReport : copy.saveFiles, {
      args: () => ({
        ...(initial ? {} : { revision: shownRevision }),
        selectedFiles: input.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean),
      }),
      success(result) {
        loadProjection(result);
        exported = null;
        if (initial) mountReport();
        else {
          collection.close();
          draw();
        }
      },
    });
  form.append(node("label", copy.files, { for: "selected-files" }),
    node("p", copy.filesHelp, { id: "files-help", class: "support" }), input, footer);
  return form;
}

function showInputProposal(proposal) {
  const { form, footer } = collectionForm(copy.inputReview, "save_report_inputs", copy.saveInputs, {
    args: () => ({ revision: shownRevision, proposalId: proposal.id }),
    success(result) {
      loadProjection(result);
      collection.close();
      draw();
    },
  });
  const shownRevision = report.revision;
  const rows = node("dl");
  for (const row of proposal.rows) {
    const value = row.scores ? copy.inputScores(...row.scores)
      : Array.isArray(row.answer) ? row.answer.join(" / ") : row.answer ?? row.accountingStandard ?? row.reason;
    const display = row.unit && row.answer != null ? `${value} ${row.unit}` : value;
    const department = row.department ? copy.inputDepartment(row.department) : undefined;
    rows.append(node("dt", row.label ?? copy.accountingStandard, reportLang),
      node("dd", [display, row.note, department].filter((item) => item != null && item !== "").join(" · "), reportLang));
  }
  form.append(node("p", copy.inputReviewHelp, { class: "support" }), rows, footer);
  collection.replaceChildren(form);
  collection.showModal();
}

function mountReport() {
  byId("setup").hidden = true;
  refresh.hidden = !report.reportId;
  files.hidden = !report.reportId;
  files.textContent = copy.files;
  files.addEventListener("click", () => {
    collection.replaceChildren(sourcesForm(false));
    collection.showModal();
  });
  refresh.addEventListener("click", refreshReport);
  generate.textContent = copy.generate;
  generate.addEventListener("click", requestDraft);
  save.textContent = copy.save;
  save.hidden = false;
  save.addEventListener("click", saveChapter);
  window.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s" && !dialog.open && !collection.open) {
      event.preventDefault();
      void saveChapter();
    }
  });
  review.hidden = false;
  review.textContent = copy.review;
  review.addEventListener("click", () => {
    if (edits.size || busy) {
      setStatus(copy.switchHint);
      return;
    }
    drawReview();
    dialog.showModal();
  });
  dialog.addEventListener("cancel", (event) => {
    if (busy) event.preventDefault();
  });
  byId("workspace").hidden = false;
  draw();
}

async function start() {
  try {
    transport = await connect();
    const projection = await transport.open();
    setInterfaceLanguage(projection.interactionLocale ?? transport.locale);
    if (projection.setup) {
      const setup = byId("setup");
      setup.replaceChildren(sourcesForm(true));
      setup.hidden = false;
      return;
    }
    loadProjection(projection);
    mountReport();
    if (projection.inputProposal) showInputProposal(projection.inputProposal);
  } catch {
    if (!copy) setInterfaceLanguage(transport?.locale);
    setStatus(copy.loadFailed);
  }
}

void start();
