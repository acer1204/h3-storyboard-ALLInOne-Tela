// #/story: 故事影片. Text to script to shots to a storyboard md.
import { t } from "../core/i18n.js";
import { mountWizard } from "../films/wizard.js";
import { storySetup, askScript, askShots } from "../films/story.js";

export function mount(el) {
  return mountWizard(el, { kind: "story_film", ws: "story", title: t("films.story.title"), sub: t("films.story.sub"), steps: ["script", "shots"], setup: storySetup, asks: { script: askScript, shots: askShots } });
}
