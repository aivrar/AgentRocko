"use strict";

/** A saved profile copies form values, never grants permissions or starts work. */
export function createAgentProfilePanel({ client, readForm, applyForm, makeIdentity }) {
  const el = (tag, cls = '', text = '') => { const n = document.createElement(tag); n.className = cls; n.textContent = text; return n; };
  const panel = el('details', 'work-stack'); panel.append(el('summary', '', 'Agent profiles'));
  const body = el('div', 'work-stack'); panel.append(body);
  body.append(el('p', 'governance-scope-note', 'Save reusable agent instructions, role, model and delegation settings. Applying a profile fills this form; review the request before creating an agent. Parent permissions still apply.'));
  const select = el('select', 'creator-input'); select.setAttribute('aria-label', 'Saved agent profile');
  const id = el('input', 'creator-input'); id.placeholder = 'research-lead'; id.setAttribute('aria-label', 'Profile ID');
  const description = el('textarea', 'creator-input'); description.rows = 2; description.maxLength = 1024; description.setAttribute('aria-label', 'Profile description');
  const preferred = el('input', 'creator-checkbox'); preferred.type = 'checkbox';
  const label = el('label', 'creator-check'); label.append(preferred, el('span', '', 'Default profile'));
  const feedback = el('p', 'governance-scope-note'); feedback.setAttribute('role', 'status');
  const actions = el('div', 'creator-actions');
  const buttons = [];
  const button = (title, action) => { const n = el('button', 'button secondary', title); n.type = 'button'; n.addEventListener('click', action); actions.append(n); buttons.push(n); return n; };
  let data = null, busy = false;
  function choose() {
    const profile = data?.profiles.find(p => p.profile_id === select.value);
    id.value = profile?.profile_id || ''; description.value = profile?.description || '';
    preferred.checked = !!profile && data.default_profile_id === profile.profile_id;
  }
  function render(value, selected = null) {
    if (value?.schema_version !== 1 || !Number.isSafeInteger(value.revision) || !Array.isArray(value.profiles) || value.profiles.length > 32) throw new Error('Invalid saved profile response.');
    data = value; select.replaceChildren();
    const blank = el('option', '', 'New profile'); blank.value = ''; select.append(blank);
    for (const profile of data.profiles) {
      const option = el('option', '', `${profile.template.name} (${profile.profile_id})${profile.profile_id === data.default_profile_id ? ' · Default' : ''}`);
      option.value = profile.profile_id; select.append(option);
    }
    select.value = selected ?? data.default_profile_id ?? ''; choose();
  }
  async function request(task) {
    if (busy) return;
    busy = true; for (const b of buttons) b.disabled = true;
    select.disabled = id.disabled = description.disabled = preferred.disabled = true;
    try { await task(); } catch (error) { feedback.textContent = error.message || 'Profile request failed; refresh before retrying.'; }
    finally { busy = false; for (const b of buttons) b.disabled = false; select.disabled = id.disabled = description.disabled = preferred.disabled = false; }
  }
  button('Refresh profiles', () => request(async () => { render(await client.agentProfiles()); feedback.textContent = `${data.profiles.length} profiles · revision ${data.revision}.`; }));
  button('Apply profile', () => {
    try {
      const profile = data?.profiles.find(p => p.profile_id === select.value);
      if (!profile) throw new Error('Choose a saved profile first.');
      applyForm(structuredClone(profile.template)); feedback.textContent = 'Profile applied to the form. Review it before creating the agent.';
    } catch (error) { feedback.textContent = error.message; }
  });
  async function save(remove) {
    if (!data) throw new Error('Refresh profiles first.');
    const ident = remove ? select.value : id.value.trim();
    if (!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/.test(ident)) throw new Error('Enter a valid profile ID.');
    if (remove && !data.profiles.some(p => p.profile_id === ident)) throw new Error('Choose a saved profile to delete.');
    if (remove && !globalThis.confirm?.(`Delete profile ${ident}? Existing agents are unchanged.`)) return;
    const profiles = data.profiles.filter(p => p.profile_id !== ident);
    if (!remove) profiles.push({ profile_id: ident, description: description.value, template: readForm() });
    const defaultId = remove ? (data.default_profile_id === ident ? null : data.default_profile_id) :
      preferred.checked ? ident : data.default_profile_id === ident ? null : data.default_profile_id;
    const value = await client.manageOrchestrator({ action: 'profiles_save', profiles, default_profile_id: defaultId,
      expected_revision: data.revision, command_id: makeIdentity('profile-save') });
    render(value, remove ? '' : ident); feedback.textContent = remove ? 'Profile deleted. Existing agents are unchanged.' : `Profile saved · revision ${value.revision}.`;
  }
  button('Save form as profile', () => request(() => save(false)));
  button('Delete profile', () => request(() => save(true)));
  select.addEventListener('change', choose);
  const field = (title, control) => { const n = el('label', 'creator-field'); n.append(el('span', '', title), control); return n; };
  body.append(field('Saved profile', select), field('Profile ID', id), field('Description', description), label, actions, feedback);
  if (typeof client?.agentProfiles !== 'function') { for (const b of buttons) b.disabled = true; feedback.textContent = 'Profiles require the updated application client.'; }
  return panel;
}
