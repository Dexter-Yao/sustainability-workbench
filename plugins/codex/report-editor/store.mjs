// ABOUTME(en): A single-process file-backed test double for chapter reads, guarded writes and export review.
// ABOUTME(en): Its request shapes and decisions belong to the prototype.
import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";

export function openStore(fixturePath, statePath) {
  const fixture = JSON.parse(readFileSync(fixturePath, "utf8"));
  const snapshot = () => existsSync(statePath)
    ? JSON.parse(readFileSync(statePath, "utf8"))
    : { revision: 1, lastChapter: fixture.initialChapter, changes: {}, confirmations: {} };
  const commit = (state) => {
    const scratch = statePath + ".writing";
    writeFileSync(scratch, JSON.stringify(state), { mode: 0o600 });
    renameSync(scratch, statePath);
  };
  const projection = (state) => {
    const chapters = structuredClone(fixture.chapters);
    for (const chapter of chapters) {
      for (const block of chapter.groups.flatMap((group) => group.blocks)) {
        if (Object.hasOwn(state.changes, block.id)) {
          block.text = state.changes[block.id];
          block.edited = true;
        }
      }
    }
    return { ...fixture, chapters, revision: state.revision, lastChapter: state.lastChapter,
      review: fixture.review.map((item) => ({ ...item, confirmed: Boolean(state.confirmations[item.id]) })) };
  };

  return function runTool(name, args = {}) {
    const state = snapshot();
    if (name === "read_report") return projection(state);
    if (!Number.isSafeInteger(args.revision)) return { code: "INVALID_REQUEST" };
    if (args.revision !== state.revision) {
      return { code: "STALE_REVISION", current: projection(state) };
    }

    if (name === "save_chapter") {
      const chapter = fixture.chapters.find((item) => item.id === args.chapterId);
      if (!chapter || !Array.isArray(args.edits) || !args.edits.length) return { code: "INVALID_REQUEST" };
      const editable = new Set(chapter.groups.flatMap((group) => group.blocks)
        .filter((block) => block.editable).map((block) => block.id));
      for (const edit of args.edits) {
        if (!editable.has(edit?.blockId)) return { code: "BLOCK_NOT_EDITABLE" };
        if (typeof edit.text !== "string" || edit.text.length > 12000 || !edit.text.trim()) {
          return { code: "INVALID_TEXT" };
        }
      }
      for (const edit of args.edits) {
        if (state.changes[edit.blockId] !== edit.text) {
          state.changes[edit.blockId] = edit.text;
          for (const item of fixture.review.filter((entry) => entry.blockId === edit.blockId)) {
            delete state.confirmations[item.id];
          }
        }
      }
      state.lastChapter = chapter.id;
    } else if (name === "confirm_evidence") {
      for (const item of fixture.review.filter((entry) => entry.status === "confirmable")) {
        state.confirmations[item.id] = true;
      }
    } else {
      return { code: "UNKNOWN_TOOL" };
    }
    state.revision += 1;
    commit(state);
    return projection(state);
  };
}
