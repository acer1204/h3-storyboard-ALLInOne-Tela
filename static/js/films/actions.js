// Handler for the preflight action "segment" (architecture 8.2). Imported by every md part.
import { t } from "../core/i18n.js";
import { toast } from "../core/ui.js";
import { registerAction } from "../gen/submit.js";
import { setSegment } from "./plan.js";
import { errText } from "./util.js";

registerAction("segment", async (ws, issue, action) => {
  if (ws !== "md") return false;
  const d = { ...(issue && issue.details), ...(action && action.details) };
  const blocks = (d.blocks || (issue.block ? [issue.block] : [])).map((b) => Number(b && b.n ? b.n : b)).filter(Boolean);
  if (!blocks.length) return false;
  try {
    await setSegment(blocks, { kind: "context", window: 141, overlap: 39 });
    toast(t("films.segment_done", { list: blocks.join("、") }), { kind: "ok" });
    return true;
  } catch (e) {
    toast(errText(e), { kind: "error" });
    return false;
  }
});
