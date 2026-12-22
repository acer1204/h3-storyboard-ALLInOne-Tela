// Inline SVG icons, 24 x 24, stroke = text colour.
const P = {
  text: "M4 6h16M4 6v2m16-2v2M12 6v14m-3 0h6",
  image: "M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM11 10a2 2 0 1 1-4 0 2 2 0 0 1 4 0zM21 16l-5-5-8 8",
  video: "M4 5h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM10 9.2v5.6l5-2.8z",
  audio: "M9 18V5l12-2v13M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM21 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
  frames: "M3 6h6a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1zM15 6h6a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-6a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1zM10 12h4m-1.5-2 2 2-2 2",
  grid: "M4 3h6a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM14 3h6a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1h-6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM4 13h6a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1zM14 13h6a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1h-6a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1z",
  person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0",
  swap: "M16 3l4 4-4 4M20 7H7M8 13l-4 4 4 4M4 17h13",
  story: "M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2zM4 21a2 2 0 0 0 2 2h13v-4M8 7h7M8 11h5",
  md: "M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h5",
  pack: "M3 7.5 12 3l9 4.5v9L12 21l-9-4.5zM3 7.5l9 4.5 9-4.5M12 12v9",
  history: "M3 3v6h6M3.5 13a9 9 0 1 0 2-5.5L3 9M12 8v5l3 2",
  queue: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  media: "M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM2 8h20M6 4v4M10 4v4M14 4v4M18 4v4M10 12l5 3-5 3z",
  model: "M12 2 3 7l9 5 9-5zM3 12l9 5 9-5M3 17l9 5 9-5",
  engine: "M4 4h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM8 21h8M12 17v4M7 12l3-3 2.5 2.5L17 8",
  settings: "M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.9 2.9l-.1-.1a1.7 1.7 0 0 0-2.8 1.2V21a2 2 0 0 1-4 0v-.1a1.7 1.7 0 0 0-2.9-1.2l-.1.1a2 2 0 1 1-2.8-2.9l.1-.1A1.7 1.7 0 0 0 3.1 14H3a2 2 0 0 1 0-4h.1a1.7 1.7 0 0 0 1.2-2.9l-.1-.1A2 2 0 1 1 7 4.200l.1.1A1.7 1.7 0 0 0 10 3.100V3a2 2 0 0 1 4 0v.1a1.7 1.7 0 0 0 2.800 1.200l.1-.1a2 2 0 1 1 2.900 2.800l-.1.1a1.7 1.7 0 0 0 1.200 2.900H21a2 2 0 0 1 0 4h-.1a1.7 1.7 0 0 0-1.500 1z",
  about: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0zM12 16v-4M12 8h.01",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  dots: "M12 5h.01M12 12h.01M12 19h.01",
  menu: "M4 6h16M4 12h16M4 18h16",
  play: "M7 4.500v15l12-7.500z",
  pause: "M8 5v14M16 5v14",
  stop: "M6 6h12v12H6z",
  prev: "M15 18l-6-6 6-6",
  next: "M9 18l6-6-6-6",
  up: "M6 15l6-6 6 6",
  down: "M6 9l6 6 6-6",
  plus: "M12 5v14M5 12h14",
  minus: "M5 12h14",
  close: "M6 6l12 12M18 6 6 18",
  check: "M5 12.500l4.500 4.500L19 7.500",
  edit: "M4 20h4L19 9l-4-4L4 16zM13.500 6.500l4 4",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6",
  restore: "M3 7v5h5M3.500 12a8.500 8.500 0 1 1 2.500 6",
  download: "M12 4v11m-4-4 4 4 4-4M4 20h16",
  upload: "M12 16V5m-4 4 4-4 4 4M4 20h16",
  copy: "M9 9h11v11H9zM5 15H4V4h11v1",
  link: "M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.700-5.700l-1.200 1.200M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.700 5.700l1.200-1.200",
  external: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6",
  refresh: "M20 5v5h-5M4 19v-5h5M19.500 10A8 8 0 0 0 5.500 7.500M4.500 14a8 8 0 0 0 14 2.500",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  filter: "M4 5h16l-6 8v6l-4-2v-4z",
  star: "M12 3.500l2.600 5.400 5.900.8-4.300 4.100 1 5.900L12 16.900l-5.200 2.800 1-5.900L3.500 9.700l5.900-.8z",
  learn: "M9 18h6M10 21h4M12 3a6 6 0 0 0-3.600 10.800c.7.6 1.100 1.300 1.100 2.200h5c0-.9.4-1.600 1.100-2.200A6 6 0 0 0 12 3z",
  thumbup: "M7 11v9H4v-9zM7 11l4-8a2 2 0 0 1 2 2v4h6a2 2 0 0 1 2 2.300l-1.200 7A2 2 0 0 1 17.800 20H7",
  thumbdown: "M7 13V4H4v9zM7 13l4 8a2 2 0 0 0 2-2v-4h6a2 2 0 0 0 2-2.300l-1.200-7A2 2 0 0 0 17.800 4H7",
  tag: "M3 12V4h8l10 10-8 8zM7.500 8.500h.01",
  warn: "M12 4 2.500 20h19zM12 10v4M12 17h.01",
  error: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0zM12 7v6M12 16.500h.01",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0zM12 16v-4M12 8h.01",
  clock: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0zM12 7v5l3.500 2",
  lock: "M6 11h12v10H6zM8 11V8a4 4 0 0 1 8 0v3",
  key: "M10.500 13.500 20 4M16 8l3 3M11 16a4 4 0 1 1-8 0 4 4 0 0 1 8 0z",
  eye: "M2 12s3.500-7 10-7 10 7 10 7-3.500 7-10 7S2 12 2 12zM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
  eyeoff: "M4 4l16 16M9.500 5.300A10 10 0 0 1 12 5c6.500 0 10 7 10 7a17 17 0 0 1-3 3.700M6 7.500A16 16 0 0 0 2 12s3.500 7 10 7a10 10 0 0 0 4-.8",
  volume: "M4 9v6h4l5 4V5L8 9zM16.500 9a4 4 0 0 1 0 6M19 6.500a8 8 0 0 1 0 11",
  mute: "M4 9v6h4l5 4V5L8 9zM17 9.500l5 5M22 9.500l-5 5",
  fullscreen: "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5",
  cut: "M9 6a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM20 4 8.200 15.800M14.500 14.500 20 20M8.200 8.200 12 12",
  crop: "M6 2v14a2 2 0 0 0 2 2h14M18 22V8a2 2 0 0 0-2-2H2",
  join: "M4 7h5l6 10h5M4 17h5l1.500-2.500M13.500 9.500 15 7h5",
  dice: "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM8 8h.01M16 8h.01M12 12h.01M8 16h.01M16 16h.01",
  magic: "M5 19 15 9M13 7l4 4M18 3v4M16 5h4M6 4v3M4.500 5.500h3M19 14v3M17.500 15.500h3",
  send: "M4 12 20 4l-5 16-3.500-6.500zM11.500 13.500 20 4",
  list: "M4 6h16M4 12h16M4 18h10",
  addlist: "M4 6h16M4 12h9M4 18h9M18 13v8M14 17h8",
  folder: "M3 6h6l2 2h10v11H3z",
  file: "M6 3h9l4 4v14H6zM14 3v5h5",
  save: "M5 4h11l4 4v12H5zM8 4v5h7V4M8 20v-6h8v6",
  gpu: "M3 7h16a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H3zM3 4v17M11.500 12a2.500 2.500 0 1 1-5 0 2.500 2.500 0 0 1 5 0zM15 10v4M18 10v4M7 17v3M12 17v3",
  broom: "M14 4 9.500 11M6 10.500l7 4.500M5.500 11C5 15 4 17.500 2.500 19.500L12 21c1.500-2 2-4 1.500-6",
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.400 1.400M17.600 17.600 19 19M5 19l1.400-1.400M17.600 6.400 19 5",
  moon: "M20 14.500A8.500 8.500 0 0 1 9.500 4a8.500 8.500 0 1 0 10.500 10.500z",
  auto: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0zM12 2v20M12 7l8-2.500M12 12h10M12 17l8 2.500",
  grip: "M9 6h.01M15 6h.01M9 12h.01M15 12h.01M9 18h.01M15 18h.01",
  sliders: "M4 7h9M17 7h3M4 17h3M11 17h9M17 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0zM11 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0z",
  columns: "M4 4h16v16H4zM9.500 4v16M14.500 4v16",
  compare: "M4 5h16v14H4zM12 3v18M7 12h2M15 12h2",
  bell: "M6 16V10a6 6 0 0 1 12 0v6l2 2H4zM10 21h4",
  phone: "M8 2h8a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zM11 19h2",
  bolt: "M13 2 5 14h6l-1 8 8-12h-6z",
};
const ALIAS = { delete: "trash", doc: "file", document: "file", remove: "close", x: "close", add: "plus", reload: "refresh", redo: "refresh",
  left: "prev", right: "next", warning: "warn", help: "info", gear: "settings", clip: "cut", scissors: "cut",
  bin: "trash", film: "media", music: "audio", sparkle: "magic", ai: "magic", layers: "model", ok: "check",
  drag: "grip", scene: "image", heart: "star", fav: "star", chevron: "down", jobs: "queue", library: "media" };
const NS = "http://www.w3.org/2000/svg";
const FILLED = new Set(["play", "stop"]);

/** icon("trash") -> SVGElement. An unknown name gives the "info" sign and a console warning. */
export function icon(name, size = 17) {
  const key = P[name] ? name : ALIAS[name];
  if (!key) console.warn(`icon: ${name}`);
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("class", "ico");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", P[key || "info"]);
  if (FILLED.has(key)) path.setAttribute("fill", "currentColor");
  if (["more", "dots", "grip", "dice"].includes(key)) svg.style.strokeWidth = "2.6";
  svg.append(path);
  return svg;
}
