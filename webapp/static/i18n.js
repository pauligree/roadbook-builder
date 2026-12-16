// Internationalisation: one JSON file per language in locales/, a registry in
// locales/index.json. Standards used: BCP 47 language tags (en, it, pt-BR),
// <html lang>, CLDR plural categories via Intl.PluralRules (keys "name_one" /
// "name_other"), Intl.NumberFormat for numbers, {placeholder} interpolation.
//
// HTML:  data-i18n="key"            element text (textContent)
//        data-i18n-html             ... the message may contain <b>/<i>/<u>
//        data-i18n-attr="title:key;aria-label:key2;placeholder:key3"
// JS:    i18n.t("key", { name })    i18n.t("key", { count: 3 })  -> key_one / key_other
// The English text also stays in the HTML as the default, so nothing flashes
// while a file loads. A missing key falls back to English, then to the key.
//
// Add a language: put <code>.json next to en.json and one line in index.json.
(() => {
  const BASE = "locales/";
  const FALLBACK = "en";
  const STORE = "roadbook.lang";
  let langs = [], lang = FALLBACK, msgs = {}, fallback = {}, plural, number;
  const listeners = [];

  const load = async (code) => {
    const r = await fetch(`${BASE}${code}.json`, { cache: "no-cache" });
    if (!r.ok) throw new Error(`locale ${code}: ${r.status}`);
    return r.json();
  };

  // exact match, then the base language (pt-BR -> pt), else the fallback
  const pick = (wanted) => {
    const codes = langs.map((l) => l.code);
    for (const w of wanted) {
      if (codes.includes(w)) return w;
      const base = w.split("-")[0];
      const hit = codes.find((c) => c === base || c.split("-")[0] === base);
      if (hit) return hit;
    }
    return FALLBACK;
  };

  const interp = (s, vars) =>
    vars ? s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m)) : s;

  function t(key, vars) {
    let k = key;
    if (vars && typeof vars.count === "number") {
      const cat = plural.select(vars.count);
      for (const c of [`${key}_${cat}`, `${key}_other`]) if (c in msgs || c in fallback) { k = c; break; }
    }
    const s = msgs[k] ?? fallback[k] ?? key;
    return interp(s, vars && "count" in vars ? { ...vars, count: number.format(vars.count) } : vars);
  }

  function apply(root = document) {
    for (const el of root.querySelectorAll("[data-i18n]")) {
      const s = t(el.dataset.i18n);
      if (el.hasAttribute("data-i18n-html")) el.innerHTML = s; else el.textContent = s;
    }
    for (const el of root.querySelectorAll("[data-i18n-attr]")) {
      for (const pair of el.dataset.i18nAttr.split(";")) {
        const i = pair.indexOf(":");
        if (i > 0) el.setAttribute(pair.slice(0, i), t(pair.slice(i + 1)));
      }
    }
    if (root === document) document.title = t("app.title");
  }

  async function setLang(code, remember = true) {
    const next = langs.some((l) => l.code === code) ? code : FALLBACK;
    msgs = next === FALLBACK ? fallback : await load(next);
    lang = next;
    plural = new Intl.PluralRules(lang);
    number = new Intl.NumberFormat(lang);
    document.documentElement.lang = lang;
    if (remember) { try { localStorage.setItem(STORE, lang); } catch (_) {} }
    const sel = document.getElementById("langSel");
    if (sel) sel.value = lang;
    apply();
    listeners.forEach((f) => f(lang));
  }

  function buildSwitch() {
    const sel = document.getElementById("langSel");
    if (!sel) return;
    sel.innerHTML = langs.map((l) => `<option value="${l.code}" lang="${l.code}">${l.name}</option>`).join("");
    sel.value = lang;
    sel.addEventListener("change", () => setLang(sel.value));
  }

  const ready = (async () => {
    langs = await (await fetch(`${BASE}index.json`, { cache: "no-cache" })).json();
    fallback = await load(FALLBACK);
    let saved = null;
    try { saved = localStorage.getItem(STORE); } catch (_) {}
    const code = saved && langs.some((l) => l.code === saved) ? saved : pick(navigator.languages || [navigator.language]);
    buildSwitch();
    await setLang(code, false);
  })().catch((e) => console.warn("i18n:", e));

  window.i18n = {
    t, apply, setLang, ready,
    get lang() { return lang; },
    get languages() { return langs; },
    onChange: (f) => listeners.push(f),
    n: (v, opts) => new Intl.NumberFormat(lang, opts).format(v),
  };
})();
