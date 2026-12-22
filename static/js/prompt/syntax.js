// Pure text helpers of the prompt editor: tokens for the highlighter, window parts,
// tag spelling, where a look sentence belongs. No DOM, no network.

export const SEP = "\n\n||\n\n";
export const KINDS = ["image", "video", "audio"];
const NAME = { image: "Picture", video: "Video", audio: "Audio" };
const KIND_OF = {
  picture: "image", image: "image", pic: "image", "图片": "image", "圖片": "image", "图": "image", "圖": "image",
  video: "video", "视频": "video", "視頻": "video", "影片": "video", "视": "video", "視": "video", "影": "video",
  audio: "audio", "音频": "audio", "音頻": "audio", "音訊": "audio", "音": "audio",
};
export const SIX = ["subject_definitions", "summary", "retention_analysis", "detailed_description",
  "overall_soundscape", "non_diegetic_music"];
export const SECTIONS = ["integrated_multimodal_description", ...SIX];

/** "image:2" -> "<Picture 2>" */
export function tagOf(key) {
  const [kind, n] = key.split(":");
  return `<${NAME[kind]} ${n}>`;
}

const WORDS = "图片|圖片|视频|視頻|影片|音频|音頻|音訊";
const TOKEN = new RegExp([
  "(?<say><d>[\\s\\S]*?</d>)",
  "(?<halfsay></?d>)",
  "<(?<kind>Picture|Video|Audio) (?<n>\\d+)>",
  "(?<subject><Subject \\d+>)",
  `(?<alias>[@＠](?:${WORDS})\\s*\\d+|<\\s*(?:${WORDS}|image|picture|video|audio)\\s*\\d+\\s*>)`,
  "(?<shot>\\[Shot \\d+\\])",
  `(?<sect>^[ \\t]*(?:${SECTIONS.join("|")})(?=\\s*[:：]))`,
  "(?<bar>\\|\\|)",
  "(?<weight>\\([^()\\n:]{1,60}:\\d+(?:\\.\\d+)?\\))",
].join("|"), "gim");

/** Marked stretches of a prompt, in order: {s, e, type, key?}.
 *  Types: say halfsay tag subject alias shot sect sep badsep weight. */
export function tokens(text) {
  const out = [];
  for (const m of text.matchAll(TOKEN)) {
    const g = m.groups, s = m.index, e = s + m[0].length;
    if (g.kind) {
      // The regular expression ignores case; only the exact spelling is a tag.
      const exact = m[0] === `<${g.kind[0].toUpperCase()}${g.kind.slice(1).toLowerCase()} ${g.n}>`;
      const key = `${KIND_OF[g.kind.toLowerCase()]}:${Number(g.n)}`;
      out.push({ s, e, type: exact ? "tag" : "alias", key });
    } else if (g.bar) {
      out.push({ s, e, type: isSep(text, s) ? "sep" : "badsep" });
    } else {
      out.push({ s, e, type: Object.keys(g).find((k) => g[k] !== undefined) });
    }
  }
  return out;
}

/** The plugin separates parts only at "||" with white space on both sides. */
function isSep(text, i) {
  return i > 0 && /\s/.test(text[i - 1]) && i + 2 < text.length && /\s/.test(text[i + 2]);
}

function rawParts(text) {
  const out = [];
  let from = 0;
  for (let i = text.indexOf("||"); i >= 0; i = text.indexOf("||", i + 2)) {
    // The plugin's pattern consumes the white space, so two separators cannot share one blank.
    if (isSep(text, i) && i - 1 >= (from ? from + 1 : 0)) { out.push(text.slice(from, i)); from = i + 2; }
  }
  out.push(text.slice(from));
  return out;
}

export const splitParts = (text) => rawParts(text).map((p) => p.trim());
export const joinParts = (parts) => parts.map((p) => p.trim()).join(SEP);

/** Replace one part and leave the others as they are. Missing parts are added empty. */
export function setPart(text, index, value) {
  const raw = rawParts(text);
  if (index >= raw.length) {
    const parts = raw.map((p) => p.trim());
    while (parts.length <= index) parts.push("");
    parts[index] = value;
    return parts.join(SEP);
  }
  // The white space next to a separator belongs to the separator, any other to the value: a blank typed
  // at the end of a part must not come back a second time with the next key.
  const old = raw[index], inline = old.trim() && !old.includes("\n") ? " " : "\n\n";
  raw[index] = (index ? inline : "") + value + (index < raw.length - 1 ? inline : "");
  return raw.join("||");
}

export function removePart(text, index) {
  return joinParts(splitParts(text).filter((_, i) => i !== index));
}

/** Other spellings of a tag -> the real tag. Returns {text, count}. */
export function fixAliases(text) {
  let count = 0, out = "", at = 0;
  for (const k of tokens(text)) {
    if (k.type !== "alias") continue;
    const m = /^[<@＠]?\s*(.+?)\s*(\d+)\s*>?$/.exec(text.slice(k.s, k.e));
    const kind = m && KIND_OF[m[1].trim().toLowerCase()];
    if (!kind) continue;
    out += text.slice(at, k.s) + tagOf(`${kind}:${Number(m[2])}`);
    at = k.e;
    count += 1;
  }
  return { text: out + text.slice(at), count };
}

/** What follows "@" while typing: {kind|null, n:""} or null when it is no card search. */
export function parseQuery(q) {
  const m = /^([a-z]+|[^\d\s]*)\s*(\d*)$/i.exec(q);
  if (!m) return null;
  const word = m[1].toLowerCase();
  if (!word) return { kind: null, n: m[2] };
  const hit = Object.keys(KIND_OF).filter((k) => k.startsWith(word));
  if (word === "i" || word === "p") return { kind: "image", n: m[2] };
  return hit.length ? { kind: KIND_OF[hit[0]], n: m[2] } : null;
}

/** True when the text already has the six (or three) sections. */
export const hasSections = (text) => /subject_definitions|detailed_description|retention_analysis|integrated_multimodal_description/i.test(text);

/** Put look sentences where they work: into the definitions of a six-section text, else at the end of each part. */
export function addSentences(text, sentences) {
  const add = sentences.join("\n");
  if (!add) return text;
  if (!text.trim()) return add;
  return splitParts(text).map((part) => {
    if (part.includes(add)) return part;
    if (/^[ \t]*subject_definitions\s*[:：]/im.test(part)) {
      const next = /^[ \t]*summary\s*[:：]/im.exec(part);
      if (next) return `${part.slice(0, next.index).trimEnd()}\n${add}\n\n${part.slice(next.index)}`;
    }
    const first = /^[ \t]*integrated_multimodal_description\s*[:：]/im.exec(part);
    if (first) {
      const next = /^[ \t]*overall_soundscape\s*[:：]/im.exec(part);
      if (next) return `${part.slice(0, next.index).trimEnd()}\n${add}\n\n${part.slice(next.index)}`;
    }
    return part ? `${part}\n${add}` : add;
  }).join(SEP);
}

// Frequent characters that exist only in Traditional text. Enough to notice it; the server converts.
const TRAD = new Set("這個們說時會來國過還對為與沒嗎讓長見車門開關頭體點後從樣動麼現發經問間應實驗聽覺話語請謝讀寫學習書畫圖視頻無論樓場裡裏邊麗燈鏡鐘錢飛馬鳥魚黃綠藍紅紗絲線條滿漢髮臉頸顏膚褲襪帶轉換將舊聲響樂歡慶愛戀戰鬥擊殺風雲電腦機廠廣東輛輪邁進遠遲連運選遊戲劇導師傳統傷優");

/** Rough count of Traditional characters, used only to offer the conversion. */
export function tradCount(text) {
  let n = 0;
  for (const c of text) if (TRAD.has(c)) n += 1;
  return n;
}

export const hanCount = (text) => (text.match(/[\u3400-\u9fff]/g) || []).length;
export const isEnglish = (text) => text.trim().length > 40 && hanCount(text) < text.length * 0.05;

/** Position of each trimmed part in the text, for line numbers of findings. */
export function partOffsets(text) {
  let at = 0;
  return rawParts(text).map((raw) => {
    const start = at + (raw.length - raw.trimStart().length);
    at += raw.length + 2;
    return start;
  });
}
