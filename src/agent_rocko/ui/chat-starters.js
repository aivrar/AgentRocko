export const CHAT_STARTERS_SETTING = "general.first_chat_starters";

export function chatStartersFromSettings(snapshot) {
  const value = snapshot?.items?.find(item => item.definition.key === CHAT_STARTERS_SETTING)?.effective_value;
  return Array.isArray(value) ? value.map(item => typeof item === "string" ? item.trim() : "").filter(Boolean) : [];
}

export function createChatStarterRow(element, send) {
  const slot = element("div", "chat-starter-slot");
  slot.hidden = true;
  const row = element("div", "chat-starters");
  row.setAttribute("role", "group");
  row.setAttribute("aria-label", "Suggested messages");
  slot.append(row);
  let rendered = "";
  return {
    element: slot,
    update(starters, { available, canSend }) {
      const visible = available === true && canSend && starters.length > 0;
      if (visible) slot.hidden = false;
      row.hidden = !visible;
      const signature = visible ? JSON.stringify(starters) : "";
      if (signature === rendered) return;
      rendered = signature;
      row.replaceChildren(...(visible ? starters.map(prompt => {
        const button = element("button", "button secondary", prompt);
        button.type = "button";
        button.addEventListener("click", () => send(prompt));
        return button;
      }) : []));
    }
  };
}

export function renderChatStarterSettings(element, snapshot, disabled, save) {
  const panel = element("article", "settings-panel");
  panel.append(element("h2", "", "First chat starters"),
    element("p", "", "Choose the buttons shown before the first chat message. Each button sends its message immediately."));
  if (disabled) return panel;

  const form = element("form", "chat-starter-settings");
  const rows = element("div", "chat-starter-fields");
  const add = element("button", "button secondary", "Add starter");
  add.type = "button";
  const submit = element("button", "button", "Save starters");
  submit.type = "submit";
  const reset = element("button", "button secondary", "Reset starters");
  reset.type = "button";
  reset.addEventListener("click", () => save({ operation: "delete", key: CHAT_STARTERS_SETTING }));
  const fields = [];
  const addRow = (prompt = "") => {
    const row = element("div", "chat-starter-fields-row");
    const field = element("label", "", "Starter message");
    const input = element("input", "conversation-input");
    input.type = "text";
    input.value = prompt;
    input.maxLength = 32;
    input.required = true;
    field.append(input);
    row.append(field);
    const remove = element("button", "button secondary", "Remove");
    remove.type = "button";
    remove.addEventListener("click", () => {
      const index = fields.indexOf(input);
      fields.splice(index, 1);
      row.remove();
      add.disabled = false;
      (fields[index] ?? add).focus();
    });
    row.append(remove);
    fields.push(input);
    rows.append(row);
    add.disabled = fields.length >= 8;
    return input;
  };
  chatStartersFromSettings(snapshot).forEach(addRow);
  add.addEventListener("click", () => addRow().focus());
  form.addEventListener("submit", event => {
    event.preventDefault();
    const starters = fields.map(input => input.value.trim()).filter(Boolean);
    save({ operation: "set", key: CHAT_STARTERS_SETTING, value: starters });
  });
  const actions = element("div", "settings-control-actions");
  actions.append(add, submit, reset);
  form.append(rows, actions);
  panel.append(form);
  return panel;
}
