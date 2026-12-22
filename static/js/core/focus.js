// Opens the view of a workspace and brings one field into sight.
import { current, go, GEN } from "./router.js";
import * as store from "./store.js";
import * as draft from "./draft.js";

function routeOf(ws) {
  if (GEN.includes(ws)) return `gen/${ws}`;
  if (ws === "pack") {
    const id = draft.get("pack")?.pack?.id;
    return id ? `packs/${id}` : "packs";
  }
  return ws;                                                // md, story, rfilm
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Waits until main.js has mounted the view of the present route (store key `mounted`). */
async function mounted() {
  for (let i = 0; i < 100; i++) {
    if (store.get("mounted") === current().path) return true;
    await sleep(50);
  }
  return false;
}

const seen = (el) => el.getClientRects().length > 0;

/**
 * focusField("replace", "form.seconds"), focusField("md", "form.md.text", 3).
 * The view gets the window event h3:focus {ws, field, block} and opens the right tab. If it did not
 * focus the control itself, the element with data-field="<field>" is focused here.
 */
export async function focusField(ws, field, block = null) {
  const path = routeOf(ws);
  if (current().path.split("/").slice(0, path.split("/").length).join("/") !== path) go(path);
  if (!(await mounted())) return false;
  await sleep(0);
  window.dispatchEvent(new CustomEvent("h3:focus", { detail: { ws, field, block } }));
  await sleep(120);
  let name = String(field || "");
  while (name) {
    const box = [...document.querySelectorAll(`#view [data-field="${CSS.escape(name)}"]`)].find(seen);
    if (box) {
      if (!box.contains(document.activeElement)) {
        const target = box.matches("input,select,textarea,button,[tabindex]") ? box
          : box.querySelector("input:not([type=hidden]),select,textarea,button,[contenteditable],[tabindex]");
        (target || box).focus({ preventScroll: true });
        box.scrollIntoView({ block: "center", behavior: "auto" });
      }
      box.classList.add("flash");
      setTimeout(() => box.classList.remove("flash"), 1600);
      return true;
    }
    if (!name.includes(".")) break;
    name = name.slice(0, name.lastIndexOf("."));            // form.window.frames -> form.window
  }
  return false;
}
