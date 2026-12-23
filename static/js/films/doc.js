// Pure operations on an MdDoc (architecture 4.11). They return the new block list; the server writes the text.
export const FPS = 24;
export const MIN_SECONDS = 0.2;
export const PASS_MAX = 20;
export const RATIOS = ["9:16", "3:4", "1:1", "4:3", "16:9", "21:9"];
export const CONTEXT_WINDOWS = Array.from({ length: 15 }, (_, i) => 124 + 17 * i);
export const CHAIN_WINDOWS = Array.from({ length: 27 }, (_, i) => 39 + 17 * i).filter((n) => n <= 497);
export const CONTEXT_OVERLAPS = [22, 39, 56, 73, 90, 107];
export const CHAIN_OVERLAPS = [22, 39, 5];
export const MARK = /^\s*=+\s*FEIHOU_SHOT\s+\d+\s*=+\s*$/im;

const ms = (x) => Math.round(x * 1000) / 1000;
export const length = (b) => ms(b.end - b.start);

export function newBlock(start, seconds = 5, from = {}) {
  return { n: 0, start: ms(start), end: ms(start + seconds), pictures: null, continue: false, relay: false, passthrough: false, sound: "",
    video: true, first: 0, transition: 0, aspect: "", mode: "", segment: null, face: null, depth: null, mask: null, split: [], other: [], prompt: "", line: 0, ...from };
}

export function newDoc(aspect = "16:9") {
  return { title: "", job_line: "", header: { fps: FPS, aspect, mode: "", segment: null, face: null, depth: null, mask: null, hold: 0, audio_block: false, other: [] },
    blocks: [newBlock(0, 5, { n: 1 })], errors: [], warnings: [] };
}

const shift = (list, from, delta) => list.map((b, i) => (i < from || !delta ? b : { ...b, start: ms(b.start + delta), end: ms(b.end + delta), split: (b.split || []).map((x) => ms(x + delta)) }));

/** New range of block i. push = move the later blocks along, else the neighbours give way. Returns {blocks} or {error}. */
export function setRange(blocks, i, start, end, push) {
  const b = blocks[i], before = blocks[i - 1], after = blocks[i + 1];
  if (start === null || end === null || !(start >= 0)) return { error: "time" };
  if (end - start < MIN_SECONDS - 1e-9) return { error: "short" };
  let list = blocks.map((x) => x);
  if (before && start < before.end - 1e-9 || before && Math.abs(before.end - b.start) < 1e-6 && Math.abs(start - b.start) > 1e-9) {
    if (start - before.start < MIN_SECONDS - 1e-9) return { error: "before" };
    list[i - 1] = trimSplit({ ...before, end: ms(start) });
  }
  list[i] = trimSplit({ ...b, start: ms(start), end: ms(end) });
  if (after) {
    if (push) list = shift(list, i + 1, ms(end - b.end));
    else if (after.start < end - 1e-9 || Math.abs(after.start - b.end) < 1e-6) {
      if (after.end - end < MIN_SECONDS - 1e-9) return { error: "after" };
      list[i + 1] = trimSplit({ ...after, start: ms(end) });
    }
  }
  return { blocks: list };
}
/** Is this error only "no prompt yet"? Such a block waits for its text; nothing is wrong with it. */
export function isUnwritten(doc, block, line) {
  const b = doc.blocks.find((x) => x.n === block);
  return !!b && !b.passthrough && !b.prompt.trim() && b.end > b.start && line === b.line;
}

const trimSplit = (b) => ({ ...b, split: (b.split || []).filter((x) => x > b.start + 0.01 && x < b.end - 0.01) });

export function insertAfter(blocks, i, seconds = 5) {
  const at = i >= 0 && blocks[i] ? blocks[i].end : 0;
  const list = shift(blocks, i + 1, seconds);
  list.splice(i + 1, 0, newBlock(at, seconds));
  return list;
}

export function duplicate(blocks, i) {
  const b = blocks[i], len = length(b);
  const list = shift(blocks, i + 1, len);
  list.splice(i + 1, 0, { ...b, n: 0, copy: b.n, start: b.end, end: ms(b.end + len), split: (b.split || []).map((x) => ms(x + len)) });
  return list;
}

/** close = later blocks move up over the gap. */
export function remove(blocks, i, close) {
  const len = length(blocks[i]);
  const list = blocks.filter((_, k) => k !== i);
  if (i === 0 && list[0]) list[0] = { ...list[0], continue: false, relay: false, transition: 0 };
  return close ? shift(list, i, -len) : list;
}

export function splitAt(blocks, i, at) {
  const b = blocks[i];
  if (at === null || at - b.start < MIN_SECONDS - 1e-9 || b.end - at < MIN_SECONDS - 1e-9) return null;
  const list = blocks.slice();
  list.splice(i, 1, trimSplit({ ...b, end: ms(at) }), trimSplit({ ...b, n: 0, copy: b.n, start: ms(at), continue: false, relay: false, transition: 0, first: 0 }));
  return list;
}

export function mergeNext(blocks, i, prompts) {
  const a = blocks[i], b = blocks[i + 1];
  if (!b) return null;
  const list = blocks.slice();
  const pics = a.pictures === null || b.pictures === null ? null : [...new Set([...a.pictures, ...b.pictures])].sort((x, y) => x - y);
  const text = [prompts(a), prompts(b)].filter((s) => s && s.trim());
  list.splice(i, 2, { ...a, end: b.end, pictures: pics, split: [...(a.split || []), ...(b.split || [])], prompt: text.length === 2 && text[0].trim() === text[1].trim() ? text[0] : text.join("\n\n"), merged: true });
  return list;
}

/** Swap block i with its neighbour; both keep their length. */
export function move(blocks, i, dir) {
  const k = i + dir, lo = Math.min(i, k), hi = Math.max(i, k);
  if (lo < 0 || hi >= blocks.length) return null;
  const a = blocks[lo], b = blocks[hi], gap = ms(b.start - a.end);
  const place = (x, start) => { const d = start - x.start; return { ...x, start: ms(start), end: ms(x.end + d), split: (x.split || []).map((s) => ms(s + d)) }; };
  const list = blocks.slice();
  list[lo] = place(b, a.start);
  list[hi] = place(a, list[lo].end + gap);
  if (lo === 0) list[0] = { ...list[0], continue: false, relay: false, transition: 0 };
  return list;
}

/** Give the blocks their new numbers and carry the edits and picks of the draft over. Blocks still hold their old n; n 0 = new. */
export function renumber(blocks, edits, picks) {
  const outEdits = {}, chosen = picks === null || picks === undefined ? null : [];
  const list = blocks.map((b, i) => {
    const n = i + 1, src = b.n || b.copy || 0, text = src && !b.merged ? (edits || {})[String(src)] : undefined;
    if (text !== undefined) outEdits[String(n)] = text;
    if (chosen && (src ? picks.includes(src) : true)) chosen.push(n);
    const { copy, merged, ...rest } = b;
    return { ...rest, n };
  });
  return { blocks: list, edits: outEdits, picks: chosen };
}

/**
 * The md with the changed prompts in it; every other line stays as it is, wrong ones too. A prompt is the last lines of its block.
 * Returns {text, line(n)}; line gives the new number of a line outside the prompts.
 */
export function withPrompts(text, blocks, edits) {
  const lines = text.split(/\r\n|\r|\n/), moved = [];
  for (let i = blocks.length - 1; i >= 0; i--) {
    const b = blocks[i], own = String(edits[String(b.n)] || "").trim();
    if (!own) continue;
    let end = blocks[i + 1] ? blocks[i + 1].line - 1 : lines.length;
    while (end > b.line && !lines[end - 1].trim()) end--;
    const old = b.prompt ? b.prompt.split("\n").length : 0, now = own.split(/\r\n|\r|\n/);
    lines.splice(end - old, old, ...now);
    moved.push([end, now.length - old]);
  }
  return { text: lines.join("\n"), line: (n) => moved.reduce((a, [end, by]) => (n > end ? a + by : a), n) };
}

/** [2,4,5,6] to "2, 4-6". */
export function ranges(list) {
  const out = [];
  for (const n of [...list].sort((a, b) => a - b)) {
    const last = out[out.length - 1];
    if (last && last[1] === n - 1) last[1] = n; else out.push([n, n]);
  }
  return out.map(([a, b]) => (a === b ? `${a}` : `${a}-${b}`)).join(", ");
}

/** "2, 4-6" to [2,4,5,6], limited to 1..total; null when it is not readable. */
export function parseRanges(text, total) {
  const s = String(text).replace(/[，、；;\s]+/g, ",").replace(/[–—~～]/g, "-").replace(/^,|,$/g, "");
  if (!s) return [];
  const out = new Set();
  for (const p of s.split(",")) {
    const m = /^(\d+)(?:-(\d+))?$/.exec(p);
    if (!m) return null;
    const a = Number(m[1]), b = Number(m[2] || m[1]);
    for (let n = Math.max(1, Math.min(a, b)); n <= Math.min(total, Math.max(a, b)); n++) out.add(n);
  }
  return [...out].sort((a, b) => a - b);
}
