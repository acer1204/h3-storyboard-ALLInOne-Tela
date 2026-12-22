// Line icons of the long film views (24 x 24, stroke = text colour).
const NS = "http://www.w3.org/2000/svg";
const PATHS = {
  plus: ["M12 5v14M5 12h14"],
  close: ["M6 6l12 12M18 6L6 18"],
  back: ["M15 5l-7 7 7 7"],
  up: ["M5 15l7-7 7 7"],
  down: ["M5 9l7 7 7-7"],
  trash: ["M4 7h16M9 7V4h6v3M6.5 7l1 13h9l1-13M10 11v5M14 11v5"],
  copy: ["M9 9h11v11H9z", "M5 15H4V4h11v1"],
  split: ["M12 3v18", "M8 8l-4 4 4 4M16 8l4 4-4 4"],
  merge: ["M4 8l4 4-4 4M20 8l-4 4 4 4", "M12 5v14"],
  play: ["M7 5l12 7-12 7z"],
  pause: ["M8 5v14M16 5v14"],
  stop: ["M7 7h10v10H7z"],
  check: ["M5 12.5l4.5 4.5L19 7.5"],
  warn: ["M12 3.5L2.5 20h19z", "M12 10v4M12 17h.01"],
  image: ["M3 5h18v14H3z", "M8.5 11a1.6 1.6 0 1 0 0-3.2 1.6 1.6 0 0 0 0 3.2z", "M21 16l-5-5-8 8"],
  film: ["M3 5h18v14H3z", "M7 5v14M17 5v14M3 9.5h4M3 14.5h4M17 9.5h4M17 14.5h4"],
  doc: ["M6 3h8l4 4v14H6z", "M14 3v4h4M9 12h6M9 16h6"],
  book: ["M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z", "M4 19a2 2 0 0 0 2 2h13v-2", "M8 7h7M8 11h5"],
  swap: ["M7 4L3 8l4 4M3 8h14M17 12l4 4-4 4M21 16H7"],
  box: ["M12 3l8 4.5v9L12 21l-8-4.5v-9z", "M4 7.5l8 4.5 8-4.5M12 12v9"],
  folder: ["M3 6h6l2 2h10v11H3z"],
  download: ["M12 4v11M7 11l5 5 5-5M5 20h14"],
  upload: ["M12 16V5M7 9l5-5 5 5M5 20h14"],
  paste: ["M8 5H5v16h14V5h-3", "M8 3h8v4H8z", "M9 12h6M9 16h4"],
  pen: ["M4 20l1-4L16 5l3 3L8 19z"],
  reset: ["M3 4v6h6", "M3.5 14a9 9 0 1 0 2-8L3 10"],
  dots: ["M5 12h.01M12 12h.01M19 12h.01"],
  exit: ["M10 4H5v16h5M15 8l4 4-4 4M19 12H9"],
  eye: ["M2 12s3.5-6.5 10-6.5S22 12 22 12s-3.5 6.5-10 6.5S2 12 2 12z", "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z"],
  spark: ["M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z", "M19 16v4M17 18h4"],
  people: ["M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z", "M2.5 20c.5-4 3-6 6.5-6s6 2 6.5 6", "M16 4.5a3.3 3.3 0 0 1 0 6.4M18 14.5c2 .8 3.2 2.6 3.5 5.5"],
  gear: ["M4 7h10M18 7h2M4 17h2M10 17h10", "M16 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM8 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4z"],
};

export function icon(name, size = 17) {
  const svg = document.createElementNS(NS, "svg");
  for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", width: size, height: size, "aria-hidden": "true", class: "fm-ico" })) svg.setAttribute(k, v);
  for (const d of PATHS[name] || PATHS.dots) {
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", d);
    svg.append(p);
  }
  return svg;
}
