// Motion and small conveniences. Every page works without this file.
const calm = matchMedia("(prefers-reduced-motion: reduce)");

// The wall of names drifts upwards when there are more names than fit; a copy closes the loop.
const wall = document.querySelector("[data-wall]");
if (wall && !calm.matches) {
  const list = wall.querySelector(".wall"), toggle = document.querySelector("[data-wall-toggle]");
  wall.classList.add("is-moving");
  if (list.offsetHeight > wall.offsetHeight) {
    const copy = list.cloneNode(true);
    copy.setAttribute("aria-hidden", "true");
    copy.querySelectorAll("a").forEach((a) => (a.tabIndex = -1));
    wall.append(copy);
    wall.style.setProperty("--time", list.offsetHeight / 16 + "s"); // 16 pixels a second
    toggle.hidden = false;
    toggle.addEventListener("click", () => {
      const paused = wall.classList.toggle("is-paused");
      toggle.textContent = paused ? toggle.dataset.play : toggle.dataset.pause;
    });
  } else wall.classList.remove("is-moving");
}

// Quotes lie on top of each other and change on request.
for (const box of document.querySelectorAll("[data-quotes]")) {
  const quotes = [...box.querySelectorAll(".quote")], next = box.querySelector(".words__next");
  if (!next) continue;
  let now = 0;
  const draw = () => quotes.forEach((q, i) => { q.classList.toggle("is-on", i === now); q.inert = i !== now; });
  next.addEventListener("click", () => { now = (now + 1) % quotes.length; draw(); });
  box.classList.add("is-live");
  next.hidden = false;
  draw();
  requestAnimationFrame(() => requestAnimationFrame(() => box.classList.add("is-ready"))); // no fade on load
}

// Flowers are laid without leaving the page: the answer is the same page, only its section is taken.
document.addEventListener("submit", async (event) => {
  const form = event.target;
  if (!form.matches("[data-flower]")) return;
  event.preventDefault();
  const button = form.querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  try {
    const response = await fetch(form.action, { method: "POST" });
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const place = document.getElementById("flowers"), fresh = page.getElementById("flowers");
    if (!response.ok || !fresh) throw new Error(response.status);
    for (const part of [".lay", ".pile"]) place.querySelector(part).replaceWith(document.adoptNode(fresh.querySelector(part)));
    place.querySelector(".lay__done")?.focus({ preventScroll: true });
  } catch {
    form.submit(); // the usual way, with a page load
  }
});

// Addresses of searches are shared, so empty fields stay out of them.
document.querySelector("[data-short]")?.addEventListener("formdata", ({ formData }) => {
  for (const [name, value] of [...formData]) if (!value.trim()) formData.delete(name);
});

// Menus close on Escape and on a click elsewhere.
const menus = document.querySelectorAll("details.drop");
document.addEventListener("click", (event) => menus.forEach((m) => m.contains(event.target) || (m.open = false)));
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  menus.forEach((m) => { if (m.open) { m.open = false; m.querySelector("summary").focus(); } });
});
