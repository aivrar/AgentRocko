// Keep selection visible when a shared status chip or viewport resizes the rail.
export function revealSelectedTab(rail) {
  if (!rail?.isConnected) return;
  const active = rail.querySelector('[role="tab"][aria-selected="true"]');
  if (!active?.isConnected) return;
  const railBounds = rail.getBoundingClientRect();
  const tabBounds = active.getBoundingClientRect();
  if (railBounds.width <= 0) return;
  if (tabBounds.left < railBounds.left) {
    rail.scrollLeft -= railBounds.left - tabBounds.left;
  } else if (tabBounds.right > railBounds.right) {
    rail.scrollLeft += tabBounds.right - railBounds.right;
  }
}

export function observeSelectedTabVisibility(rail, Observer = globalThis.ResizeObserver) {
  if (!rail || typeof Observer !== "function") return null;
  const observer = new Observer(() => revealSelectedTab(rail));
  observer.observe(rail);
  return observer;
}
