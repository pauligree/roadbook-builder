// Sidebar toggle and animated sidebar sections. Kept out of index.html so the page can
// run under a Content-Security-Policy without 'unsafe-inline' scripts.
    // sidebar toggle (animated); the canvas only redraws on window resize, so
    // fire resizes while the column moves and once more at the end
    (function () {
      var btn = document.getElementById("sidebarToggle");
      var layout = document.querySelector(".layout");
      var KEY = "roadbook.sidebar";
      var tick = null;
      function set(collapsed) {
        document.body.classList.toggle("sidebar-collapsed", collapsed);
        btn.setAttribute("aria-expanded", String(!collapsed));
        btn.title = collapsed ? "Open sidebar" : "Close sidebar";
        btn.setAttribute("aria-label", btn.title);
        try { localStorage.setItem(KEY, collapsed ? "1" : "0"); } catch (_) {}
        window.dispatchEvent(new Event("resize"));
      }
      function follow() {  // redraw the preview ~every 60 ms during the transition
        clearInterval(tick);
        tick = setInterval(function () { window.dispatchEvent(new Event("resize")); }, 60);
        setTimeout(done, 400);  // safety: no transitionend when the layout doesn't animate (stacked)
      }
      function done() {
        clearInterval(tick);
        document.body.classList.remove("sidebar-anim");
        window.dispatchEvent(new Event("resize"));
      }
      layout.addEventListener("transitionend", function (e) {
        if (e.target === layout) done();
      });
      btn.onclick = function () {
        var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (!reduce) { document.body.classList.add("sidebar-anim"); follow(); }
        set(!document.body.classList.contains("sidebar-collapsed"));
      };
      try { if (localStorage.getItem(KEY) === "1") set(true); } catch (_) {}
    })();

    // sidebar sections: <details> that open and close with an ease-in-out
    // animation. Desktop: the body grows/shrinks (height, padding, fade);
    // below 900 px an open one is a bottom sheet above the dock (slides + fades),
    // with a header (title + close), one at a time, Escape closes, --dock-h
    // follows the dock's height.
    (function () {
      var mq = window.matchMedia("(max-width: 900px)");
      var reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
      var blocks = Array.prototype.slice.call(document.querySelectorAll(".sidebar-scroll details.block"));
      var EASE = "cubic-bezier(.45,0,.2,1)", MS = 220;

      function setOpen(d, want) {
        var body = d.querySelector(".block-body");
        d._want = want;  // target state, also while an animation is running
        if (d._anim) { d._anim.cancel(); d._anim = null; body.style.overflow = ""; }
        if (d.open === want) return;
        if (reduce.matches || !body.animate) { d.open = want; return; }
        var sheet = mq.matches, kf;
        if (want) {
          d.open = true;
          if (sheet) kf = [{ transform: "translateY(24px)", opacity: 0 }, { transform: "none", opacity: 1 }];
          else {
            var cs = getComputedStyle(body);
            kf = [{ height: "0px", paddingTop: "0px", paddingBottom: "0px", opacity: 0 },
                  { height: cs.height, paddingTop: cs.paddingTop, paddingBottom: cs.paddingBottom, opacity: 1 }];
          }
        } else if (sheet) kf = [{ transform: "none", opacity: 1 }, { transform: "translateY(24px)", opacity: 0 }];
        else {
          var c = getComputedStyle(body);
          kf = [{ height: c.height, paddingTop: c.paddingTop, paddingBottom: c.paddingBottom, opacity: 1 },
                { height: "0px", paddingTop: "0px", paddingBottom: "0px", opacity: 0 }];
        }
        body.style.overflow = "hidden";
        var a = body.animate(kf, { duration: MS, easing: EASE, fill: "forwards" });
        d._anim = a;
        a.onfinish = a.oncancel = function () {
          if (d._anim !== a) return;
          d._anim = null; body.style.overflow = "";
          if (!want) d.open = false;
          a.cancel();  // fill: forwards held the end state until `open` was updated: no flash
        };
      }
      window.setSectionOpen = setOpen;

      blocks.forEach(function (d) {
        var body = d.querySelector(".block-body");
        var sum = d.querySelector("summary");
        var title = sum.firstChild.textContent.trim();
        var head = document.createElement("div");
        head.className = "sheet-head";
        head.innerHTML = "<span></span><button type=\"button\" class=\"icon-btn sheet-close\" aria-label=\"Close\" data-i18n-attr=\"aria-label:common.close\">&#x2715;</button>";
        head.firstChild.textContent = title;
        var tk = sum.hasAttribute("data-i18n") ? sum : sum.querySelector("[data-i18n]");
        if (tk) head.firstChild.setAttribute("data-i18n", tk.getAttribute("data-i18n"));
        head.lastChild.onclick = function () { setOpen(d, false); };
        body.insertBefore(head, body.firstChild);
        // our own toggle, so closing can be animated before `open` is removed
        sum.addEventListener("click", function (e) {
          e.preventDefault();
          setOpen(d, !(d._anim ? d._want : d.open));
        });
        d.addEventListener("toggle", function () {
          if (!mq.matches || !d.open) return;
          blocks.forEach(function (o) { if (o !== d) setOpen(o, false); });
          sum.scrollIntoView({ inline: "center", block: "nearest" });
        });
      });
      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && mq.matches) blocks.forEach(function (o) { setOpen(o, false); });
      });
      var dock = document.getElementById("sidebar");
      function dockH() { document.documentElement.style.setProperty("--dock-h", dock.offsetHeight + "px"); }
      if (window.ResizeObserver) new ResizeObserver(dockH).observe(dock);
      dockH();
    })();
