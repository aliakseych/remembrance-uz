// Motion and small conveniences. Every page works without this file.
const calm = matchMedia("(prefers-reduced-motion: reduce)");

// Parts below the screen appear when they are reached; what is already visible is never hidden.
function countUp(element) {
  const total = Number(element.textContent), start = performance.now(), length = 1600;
  if (total < 2) return;
  requestAnimationFrame(function step(now) {
    const part = Math.min(1, Math.max(0, (now - start) / length));
    element.textContent = Math.round(total * (1 - (1 - part) ** 3));
    if (part < 1) requestAnimationFrame(step);
  });
}
if (!calm.matches) {
  const seen = new IntersectionObserver((entries) => {
    for (const { isIntersecting, target } of entries) {
      if (!isIntersecting) continue;
      seen.unobserve(target);
      target.classList.remove("is-waiting");
      target.querySelectorAll("[data-count]").forEach(countUp);
    }
  }, { rootMargin: "0px 0px -8% 0px" });
  const below = [...document.querySelectorAll("[data-reveal]")].filter((e) => e.getBoundingClientRect().top > innerHeight);
  for (const element of below) {
    element.classList.add("is-waiting");
    seen.observe(element);
  }
  // Keyboard focus and printing must never meet a hidden part.
  document.addEventListener("focusin", (event) => event.target.closest(".is-waiting")?.classList.remove("is-waiting"));
  addEventListener("beforeprint", () => below.forEach((e) => e.classList.remove("is-waiting")));
}

// Quotes change every few seconds until the visitor pauses, hovers or chooses one.
for (const box of document.querySelectorAll("[data-quotes]")) {
  const quotes = [...box.querySelectorAll(".quote")], dots = [...box.querySelectorAll(".quotes__dot")];
  if (!dots.length) continue;
  const toggle = box.querySelector(".quotes__toggle"), bar = box.querySelector(".quotes__bar");
  const STEP = 12000;
  let now = 0, paused = calm.matches, held = false, timer;
  function draw() {
    quotes.forEach((q, i) => { q.classList.toggle("is-on", i === now); q.inert = i !== now; });
    dots.forEach((d, i) => {
      d.classList.toggle("is-seen", i < now || (i === now && (paused || held)));
      d.classList.toggle("is-now", i === now);
      i === now ? d.setAttribute("aria-current", "true") : d.removeAttribute("aria-current");
    });
    box.classList.toggle("is-paused", paused);
    toggle.setAttribute("aria-label", paused ? toggle.dataset.play : toggle.dataset.pause);
    clearTimeout(timer);
    if (!paused && !held) timer = setTimeout(() => { now = (now + 1) % quotes.length; draw(); }, STEP);
  }
  const hold = (on) => () => { if (held !== on) { held = on; draw(); } };
  toggle.addEventListener("click", () => { paused = !paused; held = false; draw(); });
  dots.forEach((d, i) => d.addEventListener("click", () => { now = i; paused = true; draw(); }));
  const list = box.querySelector(".quotes__list");
  list.addEventListener("pointerenter", hold(true));
  list.addEventListener("pointerleave", hold(false));
  list.addEventListener("focusin", hold(true));
  list.addEventListener("focusout", hold(false));
  document.addEventListener("visibilitychange", () => hold(document.hidden)());
  box.style.setProperty("--step", STEP + "ms");
  box.classList.add("is-live");
  bar.hidden = false;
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
    for (const part of [".lay", ".ledge"]) place.querySelector(part).replaceWith(document.adoptNode(fresh.querySelector(part)));
    place.querySelector(".lay__done")?.focus({ preventScroll: true });
  } catch {
    form.submit(); // the usual way, with a page load
  }
});

// Menus close on Escape and on a click elsewhere.
const menus = document.querySelectorAll("details.drop");
document.addEventListener("click", (event) => menus.forEach((m) => m.contains(event.target) || (m.open = false)));
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  menus.forEach((m) => { if (m.open) { m.open = false; m.querySelector("summary").focus(); } });
});
