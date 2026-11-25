// ABOUTME(en): Chapter navigation and block editing. Drafts live in the editor until a guarded chapter save.
// ABOUTME(en): Only an explicitly reviewed text selection passes through the model context bridge.
import { interfaceMessages } from "./messages.mjs";
import { connect } from "./transport.mjs";

// The prototype projection currently uses the single Traditional Chinese Jinli fixture.
const reportLang = { lang: "zh-Hant" };
const byId = (id) => document.getElementById(id);
const page = byId("page");
const inspector = byId("inspector-body");
const dialog = byId("review-dialog");
const save = byId("save");
let transport;
let copy;
let report;
let chapterId;
let selectedId;
let selection;
let preview;
let latest;
let busy = false;
let edits = new Map();
const activeChapter = () => report.chapters.find((chapter) => chapter.id === chapterId);
const blocks = (chapter) => chapter.groups.flatMap((group) => group.blocks);
const findBlock = (id, projection = report) => projection.chapters.flatMap(blocks).find((block) => block.id === id);
const locate = (id) => document.getElementById(id);
const setStatus = (message) => { byId("status").textContent = message; };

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

function updateStatus() {
  setStatus(busy ? copy.saving : latest ? copy.conflictStatus : edits.size ? copy.dirty : copy.saved);
  save.disabled = busy || Boolean(latest) || !edits.size;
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
  if (chapter.id !== chapterId) selectChapter(chapter.id);
  const paragraph = locate(id);
  paragraph.scrollIntoView({ block: "center" });
  paragraph.focus({ preventScroll: true });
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
      drawInspector();
      locate(selectedId)?.focus();
    });
    const actions = node("div", "", { class: "selection-actions" });
    actions.append(attach, close);
    panel.append(node("strong", copy.selection), node("p", preview.chapter, { class: "support", ...reportLang }),
      node("blockquote", preview.text, reportLang), actions, outcome);
    inspector.append(panel);
  }
  const evidence = findBlock(selectedId)?.evidence;
  if (!evidence) {
    inspector.append(node("p", selectedId ? copy.noEvidence : copy.inspectHint, { class: "support" }));
    return;
  }
  const source = node("section", "", { class: "evidence", ...reportLang });
  source.append(node("strong", evidence.name), node("p", evidence.location, { class: "support" }));
  for (const excerpt of evidence.excerpts) source.append(node("blockquote", excerpt));
  inspector.append(source);
}

function paragraph(block) {
  const wrapper = node("div", "", { class: "block", "data-block-id": block.id });
  const prose = node("p", edits.get(block.id) ?? block.text,
    { class: "prose", id: block.id, tabindex: "0", ...reportLang });
  const controls = node("div", "", { class: "block-actions" });
  const selectedControl = button(copy.select, () => {
    if (selection?.id !== block.id) return;
    const group = activeChapter().groups.find((entry) => entry.blocks.some((item) => item.id === block.id));
    preview = { text: selection.text, chapter: [activeChapter().title, group.title].filter(Boolean).join(" › ") };
    drawInspector();
    inspector.querySelector(".selection button").focus({ preventScroll: true });
    if (innerWidth <= 610) inspector.scrollIntoView({ block: "nearest" });
  }, { "data-selection-control": "" });
  // Preserve the DOM selection until the preview can capture it.
  selectedControl.addEventListener("pointerdown", (event) => event.preventDefault());
  selectedControl.hidden = true;

  prose.addEventListener("focus", () => chooseBlock(block.id));
  prose.addEventListener("pointerup", () => {
    if (selectedId !== block.id) chooseBlock(block.id);
  });
  const editButton = block.editable ? button(copy.edit, () => startEdit()) : null;
  const finishEdit = () => {
    prose.removeAttribute("contenteditable");
    prose.removeAttribute("role");
    prose.removeAttribute("aria-label");
    prose.removeAttribute("aria-multiline");
    wrapper.dataset.editing = "false";
    editButton.textContent = copy.edit;
  };
  const startEdit = () => {
    if (wrapper.dataset.editing === "true") {
      finishEdit();
      prose.focus();
      return;
    }
    if (busy) return;
    prose.contentEditable = "plaintext-only";
    prose.setAttribute("role", "textbox");
    prose.setAttribute("aria-label", copy.editField);
    prose.setAttribute("aria-multiline", "true");
    wrapper.dataset.editing = "true";
    editButton.textContent = copy.finish;
    prose.focus();
  };
  if (block.editable) {
    prose.addEventListener("dblclick", startEdit);
    prose.addEventListener("blur", (event) => {
      if (prose.isContentEditable && !controls.contains(event.relatedTarget)) finishEdit();
    });
    prose.addEventListener("keydown", (event) => {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === "Enter" && !prose.isContentEditable) {
        event.preventDefault();
        startEdit();
      } else if (event.key === "Escape" && prose.isContentEditable) {
        event.preventDefault();
        finishEdit();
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
    controls.append(editButton, selectedControl);
  } else {
    wrapper.dataset.locked = "true";
    controls.append(node("span", copy.locked, { class: "support" }));
  }
  if (block.edited) controls.append(node("span", copy.edited, { class: "support" }));
  wrapper.dataset.dirty = String(edits.has(block.id));
  wrapper.dataset.selected = String(selectedId === block.id);
  wrapper.append(prose, controls);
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
  result.createCaption().textContent = block.caption;
  const header = result.createTHead().insertRow();
  for (const label of block.rows[0]) header.append(node("th", label, { scope: "col" }));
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
    report = latest;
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
  drawInspector();
  updateStatus();
}

async function saveChapter() {
  if (save.disabled) return;
  const payload = Array.from(edits, ([blockId, text]) => ({ blockId, text }));
  const editing = page.querySelector("[contenteditable]");
  editing?.blur();
  busy = true;
  updateStatus();
  let error;
  try {
    const result = await transport.tool("save_chapter", { revision: report.revision, chapterId, edits: payload });
    if (result.code === "STALE_REVISION") latest = result.current;
    else if (result.code) error = result.code === "INVALID_TEXT" ? copy.invalidText : copy.saveFailed;
    else {
      report = result;
      edits.clear();
      preview = null;
    }
  } catch {
    error = copy.saveFailed;
  } finally {
    busy = false;
    draw();
    if (error) setStatus(error);
    if (latest) page.querySelector("summary")?.focus();
    else if (selectedId) locate(selectedId)?.focus({ preventScroll: true });
  }
}

function drawReview(note = "") {
  const entries = report.review;
  const header = node("header");
  header.append(node("h2", copy.review, { id: "dialog-title" }),
    button(copy.close, () => dialog.close(), { autofocus: "" }));
  dialog.replaceChildren(header,
    node("p", `${copy.reportRevision(report.revision)} · ${copy.reviewHelp}`, { class: "support" }));
  if (note) dialog.append(node("p", note, { role: "status" }));
  for (const [status, title] of [["confirmable", copy.candidates], ["blocked", copy.blockers]]) {
    dialog.append(node("h3", title));
    for (const item of entries.filter((entry) => entry.status === status)) {
      const row = node("div", "", { class: "review-item" });
      const body = node("div");
      const { title, reason } = copy.reviewItems[item.id];
      body.append(node("strong", title));
      const source = findBlock(item.blockId)?.evidence;
      const description = node("span", reason || (item.confirmed ? copy.confirmed : copy.pending), { class: "support" });
      if (!reason && source) description.append(" · ", node("bdi", source.name, reportLang));
      body.append(description);
      row.append(body, button(copy.located, () => {
        dialog.close();
        showBlock(item.blockId);
      }));
      dialog.append(row);
    }
  }
  const pending = entries.filter((item) => item.status === "confirmable" && !item.confirmed).length;
  const footer = node("footer");
  footer.append(node("span", copy.blocked, { class: "support" }));
  if (pending) {
    const confirm = button(copy.confirm(pending), async () => {
      confirm.disabled = true;
      try {
        const result = await transport.tool("confirm_evidence", { revision: report.revision });
        if (result.code === "STALE_REVISION") {
          report = result.current;
          draw();
          drawReview(copy.reviewStale);
        } else if (result.code) {
          drawReview(copy.saveFailed);
        } else {
          report = result;
          draw();
          drawReview();
        }
      } catch {
        drawReview(copy.saveFailed);
      }
      dialog.querySelector("[autofocus]")?.focus();
    }, { class: "primary" });
    footer.append(confirm);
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

async function start() {
  try {
    transport = await connect();
    setInterfaceLanguage(transport.locale);
    report = await transport.tool("read_report");
  } catch {
    if (!copy) setInterfaceLanguage();
    setStatus(copy.loadFailed);
    return;
  }
  byId("report-meta").append(node("span", report.company, reportLang), ` · ${report.year} · ${copy.sample}`);
  chapterId = report.lastChapter;
  save.textContent = copy.save;
  save.hidden = false;
  save.addEventListener("click", saveChapter);
  window.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s" && !dialog.open) {
      event.preventDefault();
      void saveChapter();
    }
  });
  const review = byId("review");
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
  byId("workspace").hidden = false;
  draw();
}

void start();
