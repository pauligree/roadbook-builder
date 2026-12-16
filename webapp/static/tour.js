// Guided tour: a spotlight on one part of the app at a time, with a short
// popover explaining it. Starts by itself on the first visit, can be left at
// any moment (Skip, ✕, Esc) and restarted from the "Tour" button in the top bar.
// No dependencies; the steps only point at elements that already exist.
(() => {
  const SEEN_KEY = "roadbook.tour";
  const $ = (id) => document.getElementById(id);
  const phone = () => window.matchMedia("(max-width: 900px)").matches;
  const block = (name) => [...document.querySelectorAll("details.block")]
    .find((d) => d.querySelector("summary")?.firstChild?.textContent.trim() === name) || null;

  // el: what to highlight (null / hidden = centred popover); open: sidebar block
  // to unfold first; side: preferred popover side. Phones show the sidebar as
  // bottom sheets, so there the sidebar steps are plain centred popovers.
  const STEPS = [
    { title: "Welcome to Roadbook Builder",
      text: "A GPX track in, a print-ready A4 roadbook PDF out: map pages with the track coloured by steepness, an elevation profile and waypoint tables. This quick tour shows the main controls. Leave it any time, and restart it from the Tour button in the top bar." },
    { el: () => block("GPX tracks"), open: "GPX tracks", side: "right", title: "1 · Pick a track",
      text: "Your GPX files live here, grouped by folder. Click one to load it. New files: drop them on the area above the preview, or use browse." },
    { el: () => $("drop"), side: "bottom", title: "Drop GPX files",
      text: "Drag one or more .gpx files here (or click to browse). They are copied into the input folder and show up in the list." },
    { el: () => document.querySelector(".tabs"), side: "bottom", title: "2 · Three views",
      text: "Overview: the whole track by grade, with each page's map area and the profile. Page layout: an exact wireframe of every printed page, where you can drag waypoint labels. Final PDF: the rendered result. The arrows step through the pages." },
    { el: () => block("Race preset"), open: "Race preset", side: "right", title: "Race presets",
      text: "Save all the options under a name (e.g. TORX 2026) and load them again for the next track of the same race. API keys are never stored in a preset." },
    { el: () => block("Basics"), open: "Basics", side: "right", title: "3 · Basics",
      text: "How many pages, equal split or custom (end pages at waypoints you tick), the race title, and the event logo. Drop a logo on the dashed area: it goes top left in the header and stays in the logo library for the other tracks of the event." },
    { el: () => block("Map"), open: "Map", side: "right", title: "Map",
      text: "Basemap provider and zoom (a higher zoom adds terrain detail, it doesn't enlarge labels), plus a fixed print scale such as 1:25,000. The map fills the whole sheet and the text sits in boxes on top of it." },
    { el: () => block("Waypoints"), open: "Waypoints", side: "right", title: "Waypoints and tables",
      text: "Choose which GPX waypoints appear (their numbers match on the map and the profile), set the matching radius, and switch the part tables and the final table on or off." },
    { el: () => $("timesTab") || $("timesBtn"), side: "bottom", title: "Times",
      text: "Faster / Slower / Cut-off times for every waypoint, by day and hour. Fill estimate computes them from a start time and a pace; every value stays editable and goes into the tables." },
    { el: () => block("Colours"), open: "Colours", side: "right", title: "Look of the track",
      text: "Grade colours (blue descending, red climbing), colour steps, profile smoothing, line widths and label font. Small arrows along the route, one per centimetre of paper, show the direction of travel." },
    { el: () => $("renderBtn"), side: "top", title: "4 · Render",
      text: "Builds the real PDF: downloads the map tiles (cached for next time), draws the pages and merges them into two layers, basemap and vector, that open separately in Illustrator. Progress shows here and the red ✕ aborts." },
    { el: () => $("batch"), open: "Batch render", side: "right", title: "Batch render",
      text: "Tick several tracks and render them one after another with the current options, optionally merged into one PDF." },
    { title: "That's it",
      text: "Print at 100% (actual size), never fit-to-page. Press Tour in the top bar whenever you want to see this again." },
  ];

  let i = 0, active = false, veil, spot, card, lastFocus = null, timer = 0;

  function make(tag, cls, parent) {
    const n = document.createElement(tag);
    n.className = cls;
    parent.appendChild(n);
    return n;
  }

  function build() {
    veil = make("div", "tour-veil", document.body);
    spot = make("div", "tour-spot", document.body);
    card = make("div", "tour-card", document.body);
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-labelledby", "tourTitle");
    card.innerHTML =
      '<button type="button" class="icon-btn tour-x" aria-label="Close tour">&#x2715;</button>' +
      '<h3 id="tourTitle"></h3><p class="tour-text"></p>' +
      '<div class="tour-foot"><span class="tour-count"></span><span class="tour-dots"></span>' +
      '<span class="spacer"></span>' +
      '<button type="button" class="ghost tour-skip">Skip</button>' +
      '<button type="button" class="ghost tour-back">Back</button>' +
      '<button type="button" class="primary tour-next">Next</button></div>';
    card.querySelector(".tour-x").onclick = stop;
    card.querySelector(".tour-skip").onclick = stop;
    card.querySelector(".tour-back").onclick = () => go(i - 1);
    card.querySelector(".tour-next").onclick = () => (i === STEPS.length - 1 ? stop() : go(i + 1));
    veil.onclick = () => {};  // the page behind is inert while the tour runs
  }

  function targetOf(step) {
    if (!step.el || phone()) return null;
    const el = step.el();
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 ? el : null;
  }

  function prepare(step) {
    if (phone() || !step.open) return;
    if (document.body.classList.contains("sidebar-collapsed")) $("sidebarToggle")?.click();
    const d = block(step.open);
    if (d && !d.open) d.open = true;
  }

  function place(el, side) {
    const pad = 6, m = 12;
    const vw = window.innerWidth, vh = window.innerHeight;
    if (!el) {
      spot.style.cssText = "left:50%;top:50%;width:0;height:0";
      card.style.left = Math.max(m, (vw - card.offsetWidth) / 2) + "px";
      card.style.top = Math.max(m, (vh - card.offsetHeight) / 2) + "px";
      return;
    }
    el.scrollIntoView({ block: "nearest", inline: "nearest" });
    const r = el.getBoundingClientRect();
    // a tall block (open sidebar section) is spotlit only as far as the viewport shows
    const top = Math.max(r.top, 4), bottom = Math.min(r.bottom, vh - 4);
    Object.assign(spot.style, {
      left: r.left - pad + "px", top: top - pad + "px",
      width: r.width + 2 * pad + "px", height: Math.max(bottom - top, 24) + 2 * pad + "px",
    });
    const cw = card.offsetWidth, ch = card.offsetHeight;
    const room = {
      right: vw - r.right - m >= cw, left: r.left - m >= cw,
      bottom: vh - bottom - m >= ch, top: top - m >= ch,
    };
    const order = [side, "right", "bottom", "top", "left"].filter(Boolean);
    const pick = order.find((s) => room[s]);
    let x, y;
    if (pick === "right") { x = r.right + pad + m; y = top; }
    else if (pick === "left") { x = r.left - pad - m - cw; y = top; }
    else if (pick === "bottom") { x = r.left; y = bottom + pad + m; }
    else if (pick === "top") { x = r.left; y = top - pad - m - ch; }
    else { x = (vw - cw) / 2; y = vh - ch - m; }  // no room anywhere: dock at the bottom
    card.style.left = Math.min(Math.max(m, x), vw - cw - m) + "px";
    card.style.top = Math.min(Math.max(m, y), vh - ch - m) + "px";
  }

  function go(n) {
    i = Math.min(Math.max(n, 0), STEPS.length - 1);
    const step = STEPS[i];
    prepare(step);
    card.querySelector("h3").textContent = step.title;
    card.querySelector(".tour-text").textContent = step.text;
    card.querySelector(".tour-count").textContent = `${i + 1} / ${STEPS.length}`;
    card.querySelector(".tour-dots").innerHTML = STEPS.map((_, k) => `<i${k === i ? ' class="on"' : ""}></i>`).join("");
    card.querySelector(".tour-back").hidden = i === 0;
    card.querySelector(".tour-skip").hidden = i === STEPS.length - 1;
    card.querySelector(".tour-next").textContent = i === STEPS.length - 1 ? "Done" : "Next";
    // an unfolding sidebar block changes height for ~250 ms: place now, then again
    place(targetOf(step), step.side);
    clearTimeout(timer);
    timer = setTimeout(() => active && place(targetOf(STEPS[i]), STEPS[i].side), 280);
    card.querySelector(".tour-next").focus({ preventScroll: true });
  }

  function onKey(e) {
    if (!active) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); stop(); }
    else if (e.key === "ArrowRight") { e.preventDefault(); i < STEPS.length - 1 ? go(i + 1) : stop(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); go(i - 1); }
    else if (e.key === "Tab") {  // keep focus inside the popover
      const f = [...card.querySelectorAll("button:not([hidden])")];
      const at = f.indexOf(document.activeElement);
      e.preventDefault();
      f[(at + (e.shiftKey ? f.length - 1 : 1)) % f.length].focus();
    }
  }
  const onResize = () => active && place(targetOf(STEPS[i]), STEPS[i].side);

  function start() {
    if (active) return;
    if (!veil) build();
    active = true;
    lastFocus = document.activeElement;
    document.body.classList.add("touring");
    for (const n of [veil, spot, card]) n.hidden = false;
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("resize", onResize);
    go(0);
  }

  function stop() {
    if (!active) return;
    active = false;
    clearTimeout(timer);
    for (const n of [veil, spot, card]) n.hidden = true;
    document.body.classList.remove("touring");
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", onResize);
    try { localStorage.setItem(SEEN_KEY, "1"); } catch (_) {}
    if (lastFocus && lastFocus.focus) lastFocus.focus({ preventScroll: true });
  }

  window.RoadbookTour = { start, stop };
  $("tourBtn")?.addEventListener("click", start);
  let seen = false;
  try { seen = localStorage.getItem(SEEN_KEY) === "1"; } catch (_) {}
  if (!seen) setTimeout(start, 700);  // first visit only; closing it in any way marks it seen
})();
