"use strict";
// Shared by every page. Each feature checks for its own elements, so pages include only what they use.
(() => {
  document.documentElement.classList.remove("no-js");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const body = document.body;
  const motionButton = document.getElementById("motion-toggle");
  const motionLabel = document.getElementById("motion-label");
  const art = document.getElementById("art-parallax");
  const stage = document.getElementById("hero-stage");
  // The motion choice follows the visitor between pages for this browser session.
  const storedMotion = (() => { try { return window.sessionStorage.getItem("agentrocko-motion"); } catch { return null; } })();
  let motionRequested = storedMotion !== "off";
  const motionEnabled = () => body.classList.contains("motion-enabled");
  function applyMotionPreference() {
    const enabled = motionRequested && !reducedMotion.matches;
    body.classList.toggle("motion-enabled", enabled);
    body.classList.toggle("motion-off", !enabled);
    motionButton.setAttribute("aria-pressed", String(!enabled));
    motionButton.setAttribute("aria-label", enabled ? "Pause decorative motion" : "Enable decorative motion");
    motionButton.disabled = reducedMotion.matches;
    motionLabel.textContent = reducedMotion.matches ? "Motion reduced" : enabled ? "Motion on" : "Motion off";
    if (!enabled && art) { art.style.removeProperty("--parallax-x"); art.style.removeProperty("--parallax-y"); }
  }
  motionButton.addEventListener("click", () => {
    motionRequested = !motionRequested;
    try { window.sessionStorage.setItem("agentrocko-motion", motionRequested ? "on" : "off"); } catch { /* storage unavailable: choice lasts for this page */ }
    applyMotionPreference();
  });
  reducedMotion.addEventListener("change", applyMotionPreference);
  applyMotionPreference();
  if (motionEnabled()) {
    document.documentElement.classList.add("intro");
    window.setTimeout(() => document.documentElement.classList.remove("intro"), 2800);
  }
  if (art && stage && window.matchMedia("(pointer: fine)").matches) {
    stage.addEventListener("pointermove", (event) => {
      if (!motionEnabled()) return;
      const bounds = stage.getBoundingClientRect();
      art.style.setProperty("--parallax-x", `${((event.clientX - bounds.left) / bounds.width - 0.5) * 14}px`);
      art.style.setProperty("--parallax-y", `${((event.clientY - bounds.top) / bounds.height - 0.5) * 10}px`);
    }, { passive: true });
    stage.addEventListener("pointerleave", () => { art.style.setProperty("--parallax-x", "0px"); art.style.setProperty("--parallax-y", "0px"); });
  }
  // Numbers count up once when they first come into view; the HTML always holds the final value.
  function countUp(element) {
    const target = Number(element.dataset.count);
    if (!motionEnabled() || !Number.isFinite(target) || target < 2) return;
    const start = performance.now();
    const step = (now) => {
      const progress = Math.min(1, (now - start) / 900);
      element.textContent = String(Math.round(target * (1 - Math.pow(1 - progress, 3))));
      if (progress < 1) window.requestAnimationFrame(step);
    };
    window.requestAnimationFrame(step);
  }
  if ("IntersectionObserver" in window && !reducedMotion.matches) {
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => { if (entry.isIntersecting) { entry.target.classList.add("is-visible"); observer.unobserve(entry.target); } });
    }, { threshold: 0.06 });
    document.querySelectorAll(".reveal").forEach((element) => { element.classList.add("will-reveal"); observer.observe(element); });
    const countObserver = new IntersectionObserver((entries) => {
      entries.forEach((entry) => { if (entry.isIntersecting) { countUp(entry.target); countObserver.unobserve(entry.target); } });
    }, { threshold: 0.5 });
    document.querySelectorAll("[data-count]").forEach((element) => countObserver.observe(element));
  }
  // The last panel plus the footer fill the final screen together, so no seam shows above it.
  const footer = document.querySelector(".site-footer");
  function measureFooter() { document.documentElement.style.setProperty("--footer-h", `${footer.offsetHeight}px`); }
  if ("ResizeObserver" in window) new ResizeObserver(measureFooter).observe(footer);
  measureFooter();
  const progress = document.getElementById("scroll-progress");
  const header = document.querySelector(".site-header");
  const depthSections = Array.from(document.querySelectorAll("main > section")).slice(0, -1);
  const wideLayout = window.matchMedia("(min-width: 801px)");
  let scrollScheduled = false;
  // --exit runs 0 -> 1 while a section's bottom edge rises from the screen bottom to the header.
  function updateDepth() {
    const active = motionEnabled() && wideLayout.matches;
    const travel = window.innerHeight - header.offsetHeight;
    depthSections.forEach((section) => {
      if (!active) { section.style.removeProperty("--exit"); return; }
      const exit = Math.min(1, Math.max(0, (window.innerHeight - section.getBoundingClientRect().bottom) / travel));
      section.style.setProperty("--exit", exit.toFixed(3));
    });
  }
  function updateProgress() {
    const distance = document.documentElement.scrollHeight - window.innerHeight;
    progress.style.transform = `scaleX(${distance > 0 ? Math.min(1, window.scrollY / distance) : 0})`;
    updateDepth();
    scrollScheduled = false;
  }
  function requestProgress() { if (!scrollScheduled) { scrollScheduled = true; window.requestAnimationFrame(updateProgress); } }
  window.addEventListener("scroll", requestProgress, { passive: true });
  window.addEventListener("resize", requestProgress, { passive: true });
  motionButton.addEventListener("click", requestProgress);
  reducedMotion.addEventListener("change", requestProgress);
  updateProgress();
  const menuButton = document.getElementById("menu-toggle");
  const mobileNavigation = document.getElementById("mobile-nav");
  function closeMenu() { mobileNavigation.hidden = true; menuButton.setAttribute("aria-expanded", "false"); menuButton.setAttribute("aria-label", "Open navigation"); }
  menuButton.addEventListener("click", () => {
    const open = menuButton.getAttribute("aria-expanded") !== "true";
    mobileNavigation.hidden = !open;
    menuButton.setAttribute("aria-expanded", String(open));
    menuButton.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
  });
  mobileNavigation.querySelectorAll("a").forEach((link) => link.addEventListener("click", closeMenu));
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !mobileNavigation.hidden) { closeMenu(); menuButton.focus(); } });
  const navLinks = Array.from(document.querySelectorAll('.desktop-nav a[href^="#"]'));
  if ("IntersectionObserver" in window) {
    const sectionObserver = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        navLinks.forEach((link) => {
          if (link.hash === `#${entry.target.id}`) link.setAttribute("aria-current", "true");
          else link.removeAttribute("aria-current");
        });
      });
    }, { rootMargin: "-45% 0px -50% 0px" });
    document.querySelectorAll("main > section").forEach((section) => sectionObserver.observe(section));
  }
  const tabList = document.querySelector('[role="tablist"]');
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  function selectTab(tab, focus = false) {
    tabs.forEach((candidate) => {
      const selected = candidate === tab;
      candidate.setAttribute("aria-selected", String(selected));
      candidate.tabIndex = selected ? 0 : -1;
      document.getElementById(candidate.getAttribute("aria-controls")).hidden = !selected;
    });
    if (focus) tab.focus();
  }
  if (tabList) {
    const verticalTabs = window.matchMedia("(min-width: 801px)");
    const applyTabOrientation = () => tabList.setAttribute("aria-orientation", verticalTabs.matches ? "vertical" : "horizontal");
    verticalTabs.addEventListener("change", applyTabOrientation);
    applyTabOrientation();
    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => selectTab(tab));
      tab.addEventListener("keydown", (event) => {
        let next;
        if (event.key === "ArrowRight" || event.key === "ArrowDown") next = (index + 1) % tabs.length;
        else if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = (index + tabs.length - 1) % tabs.length;
        else if (event.key === "Home") next = 0;
        else if (event.key === "End") next = tabs.length - 1;
        else return;
        event.preventDefault(); selectTab(tabs[next], true);
      });
    });
    document.querySelectorAll("[data-open-mode]").forEach((link) => {
      link.addEventListener("click", () => selectTab(document.getElementById(`tab-${link.dataset.openMode}`)));
    });
  }
  const copyStatus = document.getElementById("copy-status");
  document.querySelectorAll("[data-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      let copied = false;
      try { await navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent); copied = true; } catch { copied = false; }
      button.textContent = copied ? "Copied" : "Select it";
      if (copyStatus) copyStatus.textContent = copied ? "Command copied to clipboard" : "Copy failed; select the command to copy it";
      window.setTimeout(() => { button.textContent = "Copy"; if (copyStatus) copyStatus.textContent = ""; }, 1800);
    });
  });
  // Projects catalog: filter by category and sort; numbering follows the visible order via CSS counters.
  const catalog = document.getElementById("catalog");
  if (catalog) {
    const entries = Array.from(catalog.children);
    const filterButtons = Array.from(document.querySelectorAll("[data-filter]"));
    const sortButtons = Array.from(document.querySelectorAll("[data-sort]"));
    const catalogStatus = document.getElementById("catalog-status");
    const sortWords = { stars: "most starred first", updated: "most recently updated first", name: "A to Z" };
    const comparators = {
      stars: (a, b) => b.dataset.stars - a.dataset.stars || a.dataset.name.localeCompare(b.dataset.name),
      updated: (a, b) => b.dataset.updated.localeCompare(a.dataset.updated) || a.dataset.name.localeCompare(b.dataset.name),
      name: (a, b) => a.dataset.name.localeCompare(b.dataset.name),
    };
    let activeFilter = "all";
    let activeSort = "stars";
    function renderCatalog() {
      entries.sort(comparators[activeSort]).forEach((entry) => {
        entry.hidden = activeFilter !== "all" && entry.dataset.category !== activeFilter;
        catalog.append(entry);
      });
      const shown = entries.filter((entry) => !entry.hidden).length;
      const filterName = activeFilter === "all" ? "" : ` in ${filterButtons.find((button) => button.dataset.filter === activeFilter).firstChild.textContent.trim()}`;
      catalogStatus.textContent = `Showing ${shown} ${shown === 1 ? "project" : "projects"}${filterName}, ${sortWords[activeSort]}.`;
      filterButtons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.filter === activeFilter)));
      sortButtons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.sort === activeSort)));
      catalog.classList.remove("is-dealt");
      void catalog.offsetWidth;
      catalog.classList.add("is-dealt");
    }
    filterButtons.forEach((button) => button.addEventListener("click", () => { activeFilter = button.dataset.filter; renderCatalog(); }));
    sortButtons.forEach((button) => button.addEventListener("click", () => { activeSort = button.dataset.sort; renderCatalog(); }));
  }
})();
