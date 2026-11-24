/* Manual pages: reading mode, search, anchors that open collapsed details, rail highlight.
   Every feature checks for its own elements. No network calls: the CSP forbids them, so the
   search index is a script file (search-index.js) that defines window.MANUAL_INDEX. */
(function () {
  "use strict";
  var KEY = "agentrocko-manual-mode";
  var doc = document;
  var root = doc.documentElement;

  function $(selector, scope) { return (scope || doc).querySelector(selector); }
  function $$(selector, scope) { return Array.prototype.slice.call((scope || doc).querySelectorAll(selector)); }

  /* ---------- Reading mode: Quick read / Full detail ---------- */
  var modeButtons = $$(".m-mode");
  var details = $$("details.m-detail");
  var statusEl = $("#m-status");

  function storedMode() {
    try { return localStorage.getItem(KEY) === "full" ? "full" : "quick"; } catch (error) { return "quick"; }
  }
  function applyMode(mode, save, announce) {
    modeButtons.forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-mode") === mode));
    });
    details.forEach(function (item) { item.open = mode === "full"; });
    if (save) { try { localStorage.setItem(KEY, mode); } catch (error) { /* private window: fine */ } }
    if (announce && statusEl) {
      statusEl.textContent = mode === "full" ? "Full detail: every page's details are open." : "Quick read: only the short note on each page is shown.";
    }
  }
  if (modeButtons.length) {
    applyMode(storedMode(), false, false);
    modeButtons.forEach(function (button) {
      button.addEventListener("click", function () { applyMode(button.getAttribute("data-mode"), true, true); });
    });
  }

  /* ---------- Anchors inside collapsed details ---------- */
  function revealHash() {
    var id = "";
    try { id = decodeURIComponent(location.hash.slice(1)); } catch (error) { return; }
    if (!id) return;
    var target = doc.getElementById(id);
    if (!target) return;
    var opened = false;
    var holder = target.parentElement ? target.parentElement.closest("details") : null;
    while (holder) {
      if (!holder.open) { holder.open = true; opened = true; }
      holder = holder.parentElement ? holder.parentElement.closest("details") : null;
    }
    if (opened) target.scrollIntoView();
  }
  window.addEventListener("hashchange", revealHash);
  revealHash();

  /* ---------- Bar height, so sticky columns and anchor jumps clear it ---------- */
  var bar = $(".m-bar:not(.m-bar-land)");
  if (bar) {
    var setBar = function () { root.style.setProperty("--bar-h", bar.offsetHeight + "px"); };
    setBar();
    if (window.ResizeObserver) new ResizeObserver(setBar).observe(bar);
    else window.addEventListener("resize", setBar);
  }

  /* ---------- On this page: highlight the current heading ---------- */
  var railLinks = $$(".m-rail a");
  if (railLinks.length) {
    var heads = railLinks.map(function (link) { return doc.getElementById(link.getAttribute("href").slice(1)); });
    var ticking = false;
    var update = function () {
      ticking = false;
      var line = 150, current = -1;
      heads.forEach(function (head, index) { if (head && head.getBoundingClientRect().top <= line) current = index; });
      railLinks.forEach(function (link, index) {
        if (index === current) link.setAttribute("aria-current", "true"); else link.removeAttribute("aria-current");
      });
    };
    window.addEventListener("scroll", function () { if (!ticking) { ticking = true; requestAnimationFrame(update); } }, { passive: true });
    update();
  }

  /* ---------- Search ---------- */
  var input = $("#m-q");
  var box = $("#m-results");
  var data = window.MANUAL_INDEX || [];
  if (!input || !box) return;
  data.forEach(function (entry) { entry.title = entry.t.toLowerCase(); entry.all = entry.title + " " + entry.x.toLowerCase(); });
  var form = input.form;
  if (form) form.addEventListener("submit", function (event) { event.preventDefault(); var first = $("a", box); if (first) first.click(); });

  function hide() { box.hidden = true; box.textContent = ""; }
  function search(query) {
    var tokens = query.toLowerCase().split(/\s+/).filter(Boolean);
    if (!tokens.length) { hide(); if (statusEl) statusEl.textContent = ""; return; }
    var hits = [];
    data.forEach(function (entry) {
      var score = 0;
      for (var i = 0; i < tokens.length; i += 1) {
        if (entry.all.indexOf(tokens[i]) < 0) return;
        score += entry.title.indexOf(tokens[i]) >= 0 ? 5 : 1;
      }
      if (entry.title.indexOf(tokens[0]) === 0) score += 3;
      hits.push({ entry: entry, score: score });
    });
    hits.sort(function (a, b) { return b.score - a.score; });
    box.textContent = "";
    box.hidden = false;
    if (!hits.length) {
      var none = doc.createElement("p");
      none.className = "r-empty";
      none.textContent = "Nothing found for “" + query + "”. Try a shorter or different word.";
      box.appendChild(none);
      if (statusEl) statusEl.textContent = "No results.";
      return;
    }
    var list = doc.createElement("ul");
    hits.slice(0, 12).forEach(function (hit) {
      var entry = hit.entry;
      var item = doc.createElement("li");
      var link = doc.createElement("a");
      link.href = entry.u;
      var where = doc.createElement("span"); where.className = "r-where"; where.textContent = entry.c;
      var title = doc.createElement("span"); title.className = "r-title"; title.textContent = entry.t;
      var snippet = doc.createElement("span"); snippet.className = "r-snippet"; snippet.textContent = entry.x.length > 150 ? entry.x.slice(0, 147) + "…" : entry.x;
      link.appendChild(where); link.appendChild(title); link.appendChild(snippet);
      item.appendChild(link);
      list.appendChild(item);
    });
    box.appendChild(list);
    if (statusEl) statusEl.textContent = hits.length + (hits.length === 1 ? " result." : " results.") + (hits.length > 12 ? " Showing the best 12." : "");
  }
  input.addEventListener("input", function () { search(input.value); });
  input.addEventListener("keydown", function (event) {
    if (event.key === "Escape") { input.value = ""; hide(); if (statusEl) statusEl.textContent = ""; }
    if (event.key === "ArrowDown") { var first = $("a", box); if (first) { event.preventDefault(); first.focus(); } }
  });
  box.addEventListener("keydown", function (event) {
    var links = $$("a", box);
    var index = links.indexOf(doc.activeElement);
    if (event.key === "ArrowDown" && index < links.length - 1) { event.preventDefault(); links[index + 1].focus(); }
    if (event.key === "ArrowUp") { event.preventDefault(); if (index > 0) links[index - 1].focus(); else input.focus(); }
    if (event.key === "Escape") { input.focus(); hide(); }
  });
  box.addEventListener("click", function (event) {
    var link = event.target.closest ? event.target.closest("a") : null;
    if (link && link.pathname === location.pathname) { hide(); input.value = ""; }
  });
  doc.addEventListener("click", function (event) {
    if (!box.hidden && !box.contains(event.target) && event.target !== input && !$(".m-bar-land")) hide();
  });
})();
