'use strict';
const $ = id => document.getElementById(id);
const nonce = document.body.dataset.nonce;
const base = nonce ? `/s/${nonce}` : '';
let pending = false;
function fail(error) { $('error').textContent = error.message; $('error').hidden = false; }
async function api(path, method = 'GET', body) {
  const response = await fetch(path, {method, headers: method === 'GET' ? {} : {'Content-Type':'application/json'}, body: method === 'GET' ? undefined : JSON.stringify(body || {})});
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Please check your input and try again.');
  return data;
}
function action(id, fn) {
  $(id)?.addEventListener('click', async () => {
    if (pending) return;
    pending = true; $(id).disabled = true; $('error').hidden = true;
    try { await fn(); } catch (error) { fail(error); }
    finally { pending = false; $(id).disabled = false; }
  });
}
function copy(id, input) {
  action(id, async () => { await navigator.clipboard.writeText($(input).value); const old = $(id).textContent; $(id).textContent = 'Copied'; setTimeout(() => $(id).textContent = old, 1800); });
}
action('start', async () => { const data = await api('/api/sessions', 'POST'); location.assign(data.owner_path); });
if (document.body.dataset.view === 'owner') {
  let state;
  function editor(options) {
    $('option-editor').replaceChildren();
    options.forEach(value => addOption(value));
  }
  function addOption(value = '') {
    if ($('option-editor').children.length >= 20) return;
    const row = document.createElement('div'); row.className = 'editor-row';
    const input = document.createElement('input'); input.value = value; input.maxLength = 120; input.required = true; input.setAttribute('aria-label', 'Option');
    row.append(input);
    for (const [label, run] of [['Move up', () => { if (row.previousElementSibling) row.before(row.previousElementSibling); }], ['Move down', () => { if (row.nextElementSibling) row.after(row.nextElementSibling); }], ['Remove', () => row.remove()]]) {
      const button = document.createElement('button'); button.type = 'button'; button.textContent = label; button.addEventListener('click', run); row.append(button);
    }
    $('option-editor').append(row);
  }
  function render(data, first = false) {
    state = data;
    $('owner-loading').hidden = true;
    $('draft').hidden = data.status !== 'draft';
    $('dashboard').hidden = data.status === 'draft';
    if (data.status === 'draft') {
      if (first) { $('title').value = data.title; $('selection-count').value = data.selection_count; editor(data.options.length ? data.options : ['', '']); }
      return;
    }
    $('poll-title').textContent = data.title;
    $('poll-status').textContent = data.status === 'closed' ? 'Voting closed' : 'Voting open';
    const multiple = data.selection_count > 1;
    $('winner-label').textContent = (data.status === 'closed' ? 'FINAL ' : 'CURRENT ') + (multiple ? 'CHOICES' : 'CHOICE');
    $('winner').textContent = data.winners.length === 0 ? 'No winner' : (multiple ? 'Your top choices' : data.options[data.winners[0]]);
    $('winners').replaceChildren();
    $('winners').hidden = !multiple || data.winners.length === 0;
    data.winners.forEach(id => { const li = document.createElement('li'); li.textContent = data.options[id]; $('winners').append(li); });
    $('selection-summary').textContent = `${data.winners.length} of up to ${data.selection_count} choices selected.` + (data.ballot_count > 0 && data.winners.length < data.selection_count ? ' No further choices have remaining ranked support.' : '');
    $('winner-note').textContent = data.status === 'closed' ? 'Voting is closed. This result is final.' : (data.ballot_count === 0 ? 'Waiting for the first ballot. Results refresh every two seconds.' : 'Results refresh every two seconds.');
    $('ballot-count').textContent = data.ballot_count;
    $('vote-link').value = location.origin + base + '/vote';
    renderLinkQR('vote-qr', $('vote-link').value, 'QR code for the voting link');
    $('close-panel').hidden = data.status === 'closed';
  }
  async function refresh(first = false) { render(await api(base + '/api/results'), first); }
  async function save() {
    $('selection-count').max = $('option-editor').children.length;
    if (!$('draft-form').reportValidity()) throw new Error('Add a title and complete each option.');
    const options = [...$('option-editor').querySelectorAll('input')].map(input => input.value);
    await api(base + '/api/options', 'PUT', {title:$('title').value, options, selection_count:Number($('selection-count').value)});
    $('draft-status').textContent = 'Draft saved.';
  }
  $('draft-form').addEventListener('submit', async event => { event.preventDefault(); try { await save(); } catch (error) { fail(error); } });
  $('add-option').addEventListener('click', () => addOption());
  action('publish', async () => { await save(); await api(base + '/api/publish', 'POST'); await refresh(); });
  action('close', async () => { $('close-confirmation').hidden = false; $('confirm-close').focus(); });
  action('cancel-close', async () => { $('close-confirmation').hidden = true; $('close').focus(); });
  action('confirm-close', async () => { await api(base + '/api/close', 'POST'); $('close-confirmation').hidden = true; await refresh(); });
  action('clear-session', async () => { $('clear-confirmation').hidden = false; $('confirm-clear').focus(); });
  action('cancel-clear', async () => { $('clear-confirmation').hidden = true; $('clear-session').focus(); });
  action('confirm-clear', async () => {
    await api(base + '/api/session', 'DELETE');
    state = null;
    location.replace('/?cleared=1');
  });
  copy('copy-owner', 'owner-link'); copy('copy-vote', 'vote-link');
  (async () => {
    const secret = location.hash.slice(1);
    if (secret) {
      // Remove credentials before making any request; retain only in this page's memory.
      history.replaceState(null, '', location.pathname);
      $('owner-link').value = location.origin + base + '/owner#' + secret;
      $('save-link').hidden = false;
      renderLinkQR('owner-qr', $('owner-link').value, 'QR code for the private owner link');
      await api(base + '/api/auth', 'POST', {secret});
    }
    await refresh(true);
    const timer = setInterval(async () => {
      if (state?.status === 'closed') { clearInterval(timer); return; }
      if (state?.status !== 'draft' && !document.hidden) {
        try { await refresh(); $('error').hidden = true; } catch (error) { fail(error); }
      }
    }, 2000);
  })().catch(error => { $('owner-loading').hidden = true; fail(error); });
}
if (document.body.dataset.view === 'vote') {
  const choices = [...document.querySelectorAll('.option-choice')];
  const names = choices.map(button => button.firstChild.textContent);
  let ranking = [];
  function draw() {
    $('ranking').replaceChildren();
    $('ranking-empty').hidden = ranking.length > 0 || $('abstain').checked;
    choices.forEach(button => { button.hidden = ranking.includes(Number(button.dataset.id)); button.disabled = $('abstain').checked; });
    ranking.forEach((id, index) => {
      const li = document.createElement('li');
      const label = document.createElement('span'); label.className = 'rank-label'; label.textContent = names[id]; li.append(label);
      const controls = document.createElement('span'); controls.className = 'rank-controls';
      for (const [text, disabled, run] of [
        ['Up', index === 0, () => { [ranking[index-1], ranking[index]] = [ranking[index], ranking[index-1]]; }],
        ['Down', index === ranking.length - 1, () => { [ranking[index+1], ranking[index]] = [ranking[index], ranking[index+1]]; }],
        ['Remove', false, () => { ranking.splice(index, 1); }]]) {
        const button = document.createElement('button'); button.type = 'button'; button.textContent = text; button.disabled = disabled; button.setAttribute('aria-label', text + ' ' + names[id]); button.onclick = () => { run(); draw(); }; controls.append(button);
      }
      li.append(controls); $('ranking').append(li);
    });
  }
  choices.forEach(button => button.addEventListener('click', () => { ranking.push(Number(button.dataset.id)); draw(); }));
  $('abstain').addEventListener('change', () => { if ($('abstain').checked) ranking = []; draw(); });
  $('ballot-form').addEventListener('submit', async event => {
    event.preventDefault(); if (pending) return;
    if (!ranking.length && !$('abstain').checked) { fail(new Error('Choose at least one option, or select abstain.')); return; }
    pending = true; $('submit-vote').disabled = true; $('error').hidden = true;
    try { await api(base + '/api/ballots', 'POST', {ranking}); location.reload(); }
    catch (error) { fail(error); }
    finally { pending = false; $('submit-vote').disabled = false; }
  });
}
