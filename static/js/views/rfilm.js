// #/rfilm: 影片換人. Video to blocks and roles to a storyboard md.
import { t } from "../core/i18n.js";
import { mountWizard } from "../films/wizard.js";
import { replaceSetup, askBlocks } from "../films/rfilm.js";

export function mount(el) {
  return mountWizard(el, { kind: "replace_film", ws: "rfilm", title: t("films.rfilm.title"), sub: t("films.rfilm.sub"), steps: ["blocks"], setup: replaceSetup, asks: { blocks: askBlocks } });
}
