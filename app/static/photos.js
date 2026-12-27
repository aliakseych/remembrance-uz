// The wall of photographs: a grid that draws only the rows in sight and zooms like a gallery on a phone.
// Without this file the page is an ordinary paginated grid of links.
const root = document.querySelector("[data-faces]");
const GAP = 3, RATIO = 1.25, TIME = 420, EASE = "cubic-bezier(.22, .7, .25, 1)";
const TILE_WIDTHS = [300, 190, 120, 76, 46]; // about how wide a face is at each level, closest first
const still = matchMedia("(prefers-reduced-motion: reduce)");
const clamp = (value, least, most) => Math.min(most, Math.max(least, value));

async function build() {
  const address = root.dataset.faces, category = root.dataset.category;
  const response = await fetch(`${address}.json?category=${encodeURIComponent(category)}`);
  if (!response.ok) return; // the paginated grid stays
  const people = await response.json(), personPage = address.replace(/photos$/, "person/");
  const zoomBar = document.querySelector(".faces__zoom");

  let level = 2;
  try { level = clamp(Number(sessionStorage.getItem("faces") ?? level) || 0, 0, TILE_WIDTHS.length - 1); } catch { /* storage is off */ }
  let grid, layer, tiles, ghost;
  let view = { k: 1, x: 0, y: 0 }; // where the layer is drawn while zooming, relative to its place
  let lead = 0; // empty cells before the first face, so that a zoom can keep a face in its column
  let focused = 0, drawn = "";

  function measure(at) {
    const width = root.clientWidth, columns = Math.max(1, Math.round(width / TILE_WIDTHS[at]));
    const w = (width - GAP * (columns - 1)) / columns;
    return { columns, w, h: w * RATIO, stepX: w + GAP, stepY: w * RATIO + GAP };
  }
  const place = (i, g = grid, shift = lead) => ({ x: ((i + shift) % g.columns) * g.stepX, y: Math.floor((i + shift) / g.columns) * g.stepY });

  function newLayer() {
    layer = document.createElement("div");
    layer.className = "faces__layer";
    tiles = new Map();
    drawn = "";
    root.append(layer);
    root.style.height = Math.ceil((people.length + lead) / grid.columns) * grid.stepY - GAP + "px";
  }

  function tile(i) {
    const [person, photo, name, living] = people[i], { x, y } = place(i), link = document.createElement("a"), image = new Image();
    const pixels = grid.w * devicePixelRatio, size = pixels > 480 ? "large" : pixels > 150 ? "medium" : "small";
    link.className = living ? "face framed" : "face framed mourn";
    link.href = personPage + person;
    link.dataset.id = person;
    link.dataset.index = i;
    link.tabIndex = i === focused ? 0 : -1;
    link.style.cssText = `width:${grid.w}px;height:${grid.h}px;left:${x}px;top:${y}px`;
    image.decoding = "async";
    image.alt = name;
    image.src = `/photo/${size}/${photo}.webp`;
    link.append(image);
    return link;
  }

  function render() {
    const top = -root.getBoundingClientRect().top, tall = innerHeight, spare = tall * 0.6;
    // Both what is seen in the middle of a zoom and what will be seen at its end.
    const from = Math.min(top, (top - view.y) / view.k) - spare, to = Math.max(top + tall, (top + tall - view.y) / view.k) + spare;
    const first = Math.max(0, Math.max(0, Math.floor(from / grid.stepY)) * grid.columns - lead);
    const end = Math.min(people.length, Math.max(0, Math.max(0, Math.ceil(to / grid.stepY)) * grid.columns - lead));
    if (drawn === first + "-" + end) return;
    drawn = first + "-" + end;
    for (const [i, link] of tiles) {
      if ((i < first || i >= end) && link !== document.activeElement) { link.remove(); tiles.delete(i); }
    }
    let next = layer.firstChild; // tiles stay in reading order
    while (next && next.dataset.index < first) next = next.nextSibling;
    for (let i = first; i < end; i++) {
      const present = tiles.get(i);
      if (present) { next = present.nextSibling; continue; }
      const link = tile(i);
      tiles.set(i, link);
      layer.insertBefore(link, next);
    }
  }

  const matrix = ({ k, x, y }) => `translate(${x}px, ${y}px) scale(${k})`;
  const draw = () => { layer.style.transform = view.k === 1 && !view.x && !view.y ? "" : matrix(view); };

  // A new gesture takes over from the point an animation has reached.
  function interrupt() {
    const moving = layer.getAnimations();
    if (!moving.length) return;
    const now = new DOMMatrix(getComputedStyle(layer).transform);
    moving.forEach((animation) => animation.cancel());
    view = { k: now.a, x: now.e, y: now.f };
    draw();
  }

  function settle() {
    const from = matrix(view);
    if (view.k === 1 && !view.x && !view.y) return;
    view = { k: 1, x: 0, y: 0 };
    draw();
    render();
    if (!still.matches) layer.animate({ transform: [from, matrix(view)] }, { duration: TIME, easing: EASE });
  }

  // Change the level so that the face under the point stays under it. The old grid fades into the new one,
  // both scaled so that this face covers itself all the way.
  function zoomTo(next, cx, cy, held = false) {
    interrupt();
    next = clamp(next, 0, TILE_WIDTHS.length - 1);
    if (next === level) return held || settle();
    const before = grid, was = root.getBoundingClientRect(), scrolled = scrollY, old = view;
    const column = clamp(Math.floor((cx - was.left - old.x) / old.k / before.stepX), 0, before.columns - 1);
    const row = Math.max(0, Math.floor((cy - was.top - old.y) / old.k / before.stepY));
    const anchor = clamp(row * before.columns + column - lead, 0, people.length - 1), start = place(anchor, before);
    const seen = { x: was.left + old.x + old.k * start.x, y: was.top + old.y + old.k * start.y, w: old.k * before.w };

    ghost?.remove();
    ghost = layer;
    level = next;
    grid = measure(level);
    // The beginning of the wall is always full; further down the face keeps its column.
    const under = clamp(Math.floor((cx - was.left) / grid.stepX), 0, grid.columns - 1);
    lead = was.top >= 0 ? 0 : (under - anchor % grid.columns + grid.columns) % grid.columns;
    focused = anchor;
    newLayer();
    const goal = place(anchor), within = clamp((cy - seen.y) / (seen.w * RATIO), 0, 1);
    const target = cy - within * grid.h - goal.y;
    scrollTo({ top: scrolled + was.top - target, behavior: "instant" }); // a shorter wall may have moved the page already
    const now = root.getBoundingClientRect();
    const k = seen.w / grid.w;
    view = { k, x: seen.x - now.left - k * goal.x, y: seen.y - now.top - k * goal.y };
    draw();
    render();

    const leaving = ghost, scale = grid.w / before.w;
    const ghostNow = { k: old.k, x: old.x + was.left - now.left, y: old.y + was.top - now.top };
    leaving.style.transform = matrix(ghostNow);
    leaving.inert = true;
    if (still.matches) leaving.remove();
    else {
      const time = held ? 240 : TIME;
      const end = held ? ghostNow : { k: scale, x: goal.x - scale * start.x, y: goal.y - scale * start.y };
      layer.animate({ opacity: [0, 1] }, { duration: time * 0.6, easing: "ease-out" });
      leaving.animate({ transform: [matrix(ghostNow), matrix(end)] }, { duration: time, easing: EASE });
      leaving.animate({ opacity: [1, 1, 0] }, { duration: time, fill: "forwards" }).finished.then(() => leaving.remove(), () => {});
    }
    try { sessionStorage.setItem("faces", level); } catch { /* storage is off */ }
    for (const button of zoomBar.children) button.disabled = !(level + Number(button.dataset.zoom) in TILE_WIDTHS);
    if (!held) settle();
  }

  // Follow the fingers; past the middle between two levels the grid is laid out anew.
  function zoomBy(factor, cx, cy) {
    interrupt();
    const box = root.getBoundingClientRect(), px = cx - box.left, py = cy - box.top;
    const least = level === TILE_WIDTHS.length - 1 ? 0.8 : 0, most = level === 0 ? 1.3 : Infinity;
    const k = clamp(view.k * factor, least, most), by = k / view.k;
    view = { k, x: px - (px - view.x) * by, y: py - (py - view.y) * by };
    draw();
    render();
    const step = k > 1 ? -1 : 1;
    if (!(level + step in TILE_WIDTHS)) return;
    const ratio = measure(level + step).w / grid.w, half = Math.sqrt(ratio) * (step < 0 ? 1.06 : 0.94);
    if (step < 0 ? k > half : k < half) zoomTo(level + step, cx, cy, true);
  }

  // Middle of the visible part of the wall, for buttons and keys.
  function zoomFromMiddle(step) {
    const box = root.getBoundingClientRect();
    zoomTo(level + step, box.left + box.width / 2, (Math.max(0, box.top) + Math.min(innerHeight, box.bottom)) / 2);
  }

  let pinch = null;
  const spread = ([a, b]) => ({ d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY),
    x: (a.clientX + b.clientX) / 2, y: (a.clientY + b.clientY) / 2 });
  // Touches go on being sent to the faces where they began, even after those have left the page,
  // so it is those that are listened to.
  const pinchMove = (event) => {
    if (event.touches.length < 2) return;
    event.preventDefault();
    const now = spread(event.touches);
    interrupt();
    view.x += now.x - pinch.x;
    view.y += now.y - pinch.y;
    zoomBy(now.d / pinch.d, now.x, now.y);
    pinch = now;
  };
  root.addEventListener("touchstart", (event) => {
    if (event.touches.length !== 2) return;
    event.preventDefault();
    pinch = spread(event.touches);
    const held = new AbortController(), release = () => { held.abort(); pinch = null; settle(); };
    for (const target of new Set([...event.touches].map((touch) => touch.target))) {
      target.addEventListener("touchmove", pinchMove, { passive: false, signal: held.signal });
      target.addEventListener("touchend", release, { signal: held.signal });
      target.addEventListener("touchcancel", release, { signal: held.signal });
    }
  }, { passive: false });

  // A pinch on a trackpad arrives as many small wheel events with ctrl, a notch of a mouse wheel as one big one.
  let quiet, lastNotch = 0;
  root.addEventListener("wheel", (event) => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    if (event.deltaMode || Math.abs(event.deltaY) >= 50) {
      if (event.timeStamp - lastNotch < 90) return;
      lastNotch = event.timeStamp;
      return zoomTo(level + Math.sign(event.deltaY), event.clientX, event.clientY);
    }
    zoomBy(Math.exp(-event.deltaY * 0.01), event.clientX, event.clientY);
    clearTimeout(quiet);
    quiet = setTimeout(settle, 140);
  }, { passive: false });
  // Safari on a Mac has events of its own for the trackpad.
  let scaled = 1;
  root.addEventListener("gesturestart", (event) => { event.preventDefault(); scaled = 1; });
  root.addEventListener("gesturechange", (event) => {
    event.preventDefault();
    if (pinch) return;
    zoomBy(event.scale / scaled, event.clientX, event.clientY);
    scaled = event.scale;
  });
  root.addEventListener("gestureend", (event) => { event.preventDefault(); if (!pinch) settle(); });

  zoomBar.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (button) zoomFromMiddle(Number(button.dataset.zoom));
  });

  function focus(i) {
    if (!(i in people)) return;
    tiles.get(focused)?.setAttribute("tabindex", "-1");
    focused = i;
    const top = root.getBoundingClientRect().top + place(i).y, low = top + grid.h - innerHeight;
    scrollBy({ top: top < 0 ? top - GAP : low > 0 ? low + GAP : 0, behavior: "instant" });
    render();
    const link = tiles.get(i);
    link.tabIndex = 0;
    link.focus({ preventScroll: true });
  }

  document.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.target.closest("input, select, textarea, dialog")) return;
    const step = { "+": -1, "=": -1, "-": 1 }[event.key];
    if (step) {
      event.preventDefault();
      const kept = root.contains(document.activeElement);
      zoomFromMiddle(step);
      if (kept) focus(focused);
      return;
    }
    const index = event.target.closest(".face")?.dataset.index;
    const move = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -grid.columns, ArrowDown: grid.columns }[event.key];
    if (index === undefined || !move) return;
    event.preventDefault();
    focus(Number(index) + move);
  });

  // Once the visitor is back at the beginning, the empty cells left there by a zoom are closed up.
  function closeUp() {
    if (!lead || pinch || root.getBoundingClientRect().top < -grid.stepY) return;
    interrupt();
    ghost?.remove();
    ghost = layer;
    ghost.inert = true;
    lead = 0;
    view = { k: 1, x: 0, y: 0 };
    newLayer();
    render();
    const leaving = ghost;
    if (still.matches) return leaving.remove();
    layer.animate({ opacity: [0, 1] }, { duration: TIME });
    leaving.animate({ opacity: [1, 0] }, { duration: TIME, fill: "forwards" }).finished.then(() => leaving.remove(), () => {});
  }

  let asked = 0, resting;
  addEventListener("scroll", () => {
    asked ||= requestAnimationFrame(() => { asked = 0; render(); });
    clearTimeout(resting);
    if (lead) resting = setTimeout(closeUp, 150);
  }, { passive: true });
  let width = root.clientWidth;
  new ResizeObserver(() => {
    if (root.clientWidth === width) return;
    width = root.clientWidth;
    const top = root.getBoundingClientRect().top, first = clamp(Math.floor(-top / grid.stepY) * grid.columns - lead, 0, people.length - 1);
    layer.remove();
    ghost?.remove();
    view = { k: 1, x: 0, y: 0 };
    grid = measure(level);
    lead = 0;
    newLayer();
    if (top < 0) scrollBy({ top: root.getBoundingClientRect().top + place(first).y, behavior: "instant" });
    render();
  }).observe(root);

  root.classList.add("is-live");
  root.replaceChildren();
  grid = measure(level);
  newLayer();
  render();
  document.querySelector(".faces__pager").hidden = true;
  zoomBar.hidden = false;
  for (const button of zoomBar.children) button.disabled = !(level + Number(button.dataset.zoom) in TILE_WIDTHS);
}

// A face opens a card over the wall; with a modifier key or without a network the link leads to the page itself.
function cards() {
  const card = document.querySelector(".card"), body = card.querySelector(".card__body");
  root.addEventListener("click", async (event) => {
    const link = event.target.closest(".face");
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    try {
      const response = await fetch(`${root.dataset.faces}/${link.dataset.id}`);
      if (!response.ok) throw new Error(response.status);
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      if (card.open) return;
      body.replaceChildren(...page.body.childNodes);
      card.setAttribute("aria-labelledby", "card-name");
      card.showModal();
      body.querySelector("h2").focus({ preventScroll: true });
      if (still.matches) return;
      const from = link.getBoundingClientRect(), to = card.getBoundingClientRect(), k = Math.max(0.1, from.width / to.width);
      card.animate({ transform: [`translate(${from.left + from.width / 2 - to.left - to.width / 2}px, ${from.top + from.height / 2 - to.top - to.height / 2}px) scale(${k})`, "none"], opacity: [0, 1] },
        { duration: 340, easing: EASE });
    } catch {
      location.href = link.href;
    }
  });
  card.addEventListener("click", (event) => {
    if (event.target === card || event.target.closest(".card__close")) card.close();
  });
}

if (root) {
  cards();
  build();
}
