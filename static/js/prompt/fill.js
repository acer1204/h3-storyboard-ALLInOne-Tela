// 預覽補齊: what the plugin will make of the prompt. For reading only.
import { h, clear } from "../core/dom.js";
import { t } from "../core/i18n.js";
import { s2t } from "../core/s2t.js";
import { post } from "../core/api.js";
import * as draftOf from "../core/draft.js";
import { sheet } from "../core/ui.js";
import { btn, note, seg, errText } from "./bits.js";
import { copyText } from "./job.js";

export function openFill(ws) {
  const out = h("div", { "aria-live": "polite" });
  let data = null, view = "sent", dead = false;
  const swap = seg([["sent", t("prompt.fill.sent")], ["zh", t("prompt.zh.title")]], view, (v) => { view = v; draw(); }, t("prompt.fill.view"));
  const copyB = btn(t("prompt.copy"), () => copyText(data.prompt), { ic: "copy" });
  const body = h("div", { class: "pr-fill" }, h("p", { class: "ph" }, t("prompt.fill.hint")), h("div", { class: "row" }, swap.el, h("span", { class: "pr-grow" }), copyB), out);
  sheet({ title: t("prompt.fill.title"), body, wide: true, onClose: () => { dead = true; } });

  function draw() {
    clear(out);
    copyB.disabled = !data;
    if (!data) { out.append(note("info", h("span", { class: "pr-spin" }), h("span", null, t("prompt.loading")))); return; }
    if (data.note) out.append(note("info", s2t(data.note)));
    const parts = data.parts?.length ? data.parts : [{ prompt: data.prompt, filled: data.filled }];
    parts.forEach((p, i) => {
      out.append(h("div", { class: "pr-fill-h" }, parts.length > 1 ? h("b", null, t("prompt.unit.part", { n: i + 1 })) : null,
        h("span", { class: `badge ${p.filled ? "b-ok" : "b-mut"}` }, t(p.filled ? "prompt.fill.yes" : "prompt.fill.no"))),
      h("pre", { class: "pr-pre" }, view === "zh" ? s2t(p.prompt) : p.prompt));
    });
  }
  async function load() {
    data = null;
    draw();
    try {
      data = await post("/api/comfy/fill_preview", { draft: draftOf.get(ws) });
      if (!dead) draw();
    } catch (e) {
      if (dead) return;
      clear(out);
      out.append(note("err", h("span", null, errText(e)), btn(t("prompt.retry"), load, { ic: "refresh" })));
    }
  }
  load();
}
