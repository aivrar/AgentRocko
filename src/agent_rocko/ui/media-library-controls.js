"use strict";

export function installImageNavigation(viewport, image, imageState, applyTransform) {
        viewport.tabIndex = 0; viewport.setAttribute("aria-label", "Image viewer. Drag to pan, scroll to zoom; arrow keys pan, Home resets.");
        image.draggable = false;
        let drag = null;
        const reset = () => { imageState.fit = true; imageState.scale = 1; imageState.x = 0; imageState.y = 0; imageState.rotation = 0; applyTransform(); };
        const move = (x, y) => { imageState.x = Math.max(-100000, Math.min(100000, x)); imageState.y = Math.max(-100000, Math.min(100000, y)); applyTransform(); };
        viewport.addEventListener("pointerdown", event => {
          if (event.button !== 0 || drag) return; event.preventDefault(); viewport.focus();
          drag = {id: event.pointerId, x: event.clientX, y: event.clientY, startX: imageState.x, startY: imageState.y};
          viewport.setPointerCapture(event.pointerId); viewport.classList.add("is-panning");
        });
        viewport.addEventListener("pointermove", event => { if (drag?.id === event.pointerId) move(drag.startX + event.clientX - drag.x, drag.startY + event.clientY - drag.y); });
        const release = event => { if (drag?.id !== event.pointerId) return; drag = null; viewport.classList.remove("is-panning"); if (viewport.hasPointerCapture(event.pointerId)) viewport.releasePointerCapture(event.pointerId); };
        for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) viewport.addEventListener(type, release);
        viewport.addEventListener("wheel", event => { event.preventDefault(); imageState.fit = false; imageState.scale = Math.max(0.1, Math.min(10, imageState.scale * (event.deltaY < 0 ? 1.15 : 1 / 1.15))); applyTransform(); }, {passive:false});
        viewport.addEventListener("dblclick", reset);
        viewport.addEventListener("keydown", event => {
          const delta = {ArrowLeft:[-30,0],ArrowRight:[30,0],ArrowUp:[0,-30],ArrowDown:[0,30]}[event.key];
          if (!delta && event.key !== "Home") return; event.preventDefault(); event.stopPropagation();
          if (delta) move(imageState.x + delta[0], imageState.y + delta[1]); else reset();
        });
}

export function createMediaSourceFields(element, draft, onInput) {
    const extraControls = [];
    const extraFields = [["source", "Source", "text", "e.g. comfyui"], ["subdir", "Source folder", "text", "Exact folder or its descendants"],
      ["prefix", "Filename starts with", "text", "Case-sensitive prefix"], ["promptId", "Comfy prompt ID", "text", "Exact prompt ID"], ["since", "Created since", "datetime-local", ""]].map(([key, label, type, placeholder]) => {
      const field = element("label", "media-filter-field"); field.append(element("span", "", label));
      const input = element("input", "media-filter-control"); input.type = type; input.value = draft[key]; input.maxLength = 512;
      if (type === "datetime-local") { input.min = "1970-01-01T00:00"; input.max = "2255-01-01T00:00"; }
      input.placeholder = placeholder; input.dataset.focusKey = `media.filter.${key}`;
      input.addEventListener("input", () => { draft[key] = input.value; onInput(); }); field.append(input); extraControls.push(input); return field;
    });
  return {fields: extraFields, inputs: extraControls};
}
