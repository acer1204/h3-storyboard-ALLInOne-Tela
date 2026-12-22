// Cuts of a clip and what is made from them.
import { t } from "../core/i18n.js";
import { post } from "../core/api.js";
import { ask, toast } from "../core/ui.js";
import * as draft from "../core/draft.js";
import { go } from "../core/router.js";
import { clone, errText, refKey, waitTask } from "./util.js";

const found = new Map(); // file -> {cuts, duration}; kept while the page is open

export const knownCuts = (file) => found.get(refKey(file)) || null;

/** Cuts of a file; the first time the server decodes all of it. */
export async function findCuts(file, opt = {}) {
  const key = refKey(file);
  if (!found.has(key)) {
    const a = await post("/api/video/cuts", { file });
    found.set(key, a.task ? await waitTask(typeof a.task === "string" ? { id: a.task } : a.task, opt) : a);
  }
  return found.get(key);
}

/** Shots between the cuts, pieces under 0.3 s dropped. */
export function shotsOf(r, duration) {
  const at = [0, ...r.cuts.map((c) => c.t).filter((x) => x > 0 && x < duration).sort((a, b) => a - b), duration];
  const out = [];
  for (let i = 0; i + 1 < at.length; i++) if (at[i + 1] - at[i] >= 0.3) out.push([at[i], at[i + 1]]);
  return out;
}

/** Takes video 1, the pictures and the wish of 人物替換 along to 長片換人. */
export function toFilm(ws) {
  const from = draft.get(ws);
  const before = draft.get("rfilm");
  const cards = Object.fromEntries(Object.entries(from.cards).filter(([k]) => k === "video:1" || k.startsWith("image:")));
  draft.edit("rfilm", (set) => {
    for (const k of Object.keys(before.cards)) if (!cards[k]) set(`cards.${k}`, undefined);
    for (const [k, c] of Object.entries(cards)) set(`cards.${k}`, clone(c));
    if (from.ai.wish.trim()) set("ai.wish", from.ai.wish);
  }, "gen");
  go("rfilm");
  toast(t("gen.film.done"), { kind: "ok", ms: 9000, action: { label: t("gen.undo"), run: () => draft.replace("rfilm", before, "undo") } });
}

/** 按鏡頭分段: one block per shot, as a storyboard in the workspace md. Resolves to true when it is open. */
export async function byCuts(ws, source = null) {
  const d = source || draft.get(ws);
  const card = d.cards["video:1"];
  if (!card) return false;
  const note = toast(t("gen.tl.finding"), { ms: 0 });
  try {
    const r = await findCuts(card.file);
    const cuts = r.cuts.filter((c) => c.kind !== "suspect").map((c) => c.t);
    const [a, b] = [card.trim?.[0] || 0, card.trim?.[1] || r.duration || card.info?.duration || 0];
    if (!cuts.some((x) => x > a && x < b)) { toast(t("gen.cuts.none"), { kind: "warn" }); return false; }
    const answer = await post("/api/md/from_cuts", { draft: d, cuts });
    if (draft.get("md")?.form.md.text.trim()) {
      const q = await ask({
        title: t("gen.cuts.title"), body: t("gen.cuts.replace"),
        buttons: [{ id: "cancel", label: t("gen.cancel"), kind: "ghost" }, { id: "ok", label: t("gen.cuts.ok"), kind: "primary" }],
      });
      if (!q) return false;
    }
    draft.replace("md", answer.draft, "by_cuts");
    await Promise.resolve(draft.flush("md")).catch(() => {});
    go("md");
    toast(t("gen.cuts.done"), { kind: "ok" });
    return true;
  } catch (e) {
    toast(t("gen.tl.cutsFailed", { text: errText(e) }), { kind: "error" });
    return false;
  } finally { note?.close?.(); }
}
