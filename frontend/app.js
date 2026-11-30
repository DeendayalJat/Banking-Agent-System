'use strict';
const $ = (s, r = document) => r.querySelector(s);
// el() builds DOM with textContent only (never innerHTML) so server data can't inject markup.
const el = (t, a = {}, ...k) => {
  const e = document.createElement(t);
  for (const [n, v] of Object.entries(a)) n.startsWith('on') ? e.addEventListener(n.slice(2), v) : e.setAttribute(n, v);
  e.append(...k.flat().filter(x => x != null && x !== false));
  return e;
};
const fmt = s => '₹' + Number(s).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const when = d => d ? new Date(d).toLocaleString() : '';
const S = { token: sessionStorage.getItem('token'), role: sessionStorage.getItem('role'), name: sessionStorage.getItem('name'), accounts: [], acc: null };
const app = $('#app');

function toast(m, bad) {
  const t = $('#toast'); t.textContent = m; t.className = bad ? 'bad show' : 'show';
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.className = ''), 4500);
}
async function api(path, method = 'GET', body) {
  const r = await fetch(path, { method, headers: { 'Content-Type': 'application/json', ...(S.token && { Authorization: 'Bearer ' + S.token }) }, body: body ? JSON.stringify(body) : undefined });
  let j = {}; try { j = await r.json(); } catch { /* non-JSON */ }
  if (r.status === 401 && S.token && path !== '/auth/login') { logout(); throw new Error('Session expired, please log in again'); }
  if (!j.success) throw new Error(j.error?.details?.map(d => d.field + ': ' + d.issue).join('; ') || j.message || 'Request failed');
  return j;
}
const act = fn => async e => { e?.preventDefault?.(); try { await fn(e); } catch (x) { toast(x.message, true); } };
function logout() { sessionStorage.clear(); S.token = S.role = null; voiceStop?.(); window.speechSynthesis?.cancel(); render(); }
$('#logout').onclick = logout;

function render() {
  app.replaceChildren(); $('#logout').hidden = !S.token; $('#who').textContent = S.token ? `${S.name} · ${S.role}` : '';
  if (!S.token) return authView();
  if (S.role === 'CUSTOMER') return customerView().catch(e => toast(e.message, true));
  if (S.role === 'MANAGER') return managerView().catch(e => toast(e.message, true));
  app.append(el('section', { class: 'card auth' }, el('p', {}, 'Admin users: use the API docs at /docs for logs and user management.')));
}

// ---------------------------------------------------------------- auth
function authView() {
  let mode = 'login';
  const title = el('h2'), btn = el('button', { type: 'submit' }), sw = el('button', { type: 'button', class: 'ghost' });
  const set = m => { mode = m; title.textContent = m === 'login' ? 'Log in' : 'Create your login'; btn.textContent = m === 'login' ? 'Log in' : 'Register'; sw.textContent = m === 'login' ? 'New here? Register' : 'Have an account? Log in'; };
  const f = el('form', { class: 'card auth', onsubmit: act(async () => {
    const u = f.u.value.trim(), p = f.p.value;
    if (mode === 'register') await api('/auth/register', 'POST', { username: u, password: p });
    const j = await api('/auth/login', 'POST', { username: u, password: p });
    S.token = j.data.access_token; S.role = j.data.role; S.name = u;
    sessionStorage.setItem('token', S.token); sessionStorage.setItem('role', S.role); sessionStorage.setItem('name', u);
    render();
  }) }, title,
    el('label', {}, 'Username'), el('input', { name: 'u', required: '', minlength: 3, autocomplete: 'username' }),
    el('label', {}, 'Password (8+ chars, letters and digits)'), el('input', { name: 'p', type: 'password', required: '', minlength: 8, autocomplete: 'current-password' }),
    el('div', { class: 'row' }, btn, sw));
  sw.onclick = () => set(mode === 'login' ? 'register' : 'login'); set('login'); app.append(f);
}

// ---------------------------------------------------------------- customer
async function customerView() {
  S.accounts = (await api('/accounts/mine')).data.accounts;
  if (!S.accounts.length) return openAccountView();
  if (!S.accounts.some(a => a.account_number === S.acc)) S.acc = S.accounts[0].account_number;
  dashboard();
}
function openAccountView() {
  const f = el('form', { class: 'card auth', onsubmit: act(async () => {
    await api('/accounts/create', 'POST', { full_name: f.n.value, email: f.e.value, phone: f.p.value, account_type: f.t.value });
    toast('Account created'); render();
  }) }, el('h2', {}, 'Open your account'),
    el('label', {}, 'Full name'), el('input', { name: 'n', required: '' }),
    el('label', {}, 'Email'), el('input', { name: 'e', type: 'email', required: '' }),
    el('label', {}, 'Phone'), el('input', { name: 'p', required: '', placeholder: '+919812345678' }),
    el('label', {}, 'Account type'), el('select', { name: 't' }, el('option', {}, 'SAVINGS'), el('option', {}, 'CURRENT')),
    el('button', {}, 'Create account'));
  app.append(f);
}
function dashboard() {
  const bal = el('div', { class: 'balance' }, '…'), hist = el('tbody'), pend = el('div');
  const sel = el('select', { onchange: () => { S.acc = sel.value; refresh(); } }, S.accounts.map(a => el('option', { value: a.account_number }, `${a.account_type} ····${a.account_number.slice(-4)} (${a.account_status})`)));
  sel.value = S.acc;
  const kind = el('select', {}, el('option', { value: 'credit' }, 'Deposit (credit)'), el('option', { value: 'debit' }, 'Withdraw (debit)'));
  const amt = el('input', { type: 'number', min: '0.01', step: '0.01', placeholder: 'Amount', required: '' });
  const money = el('form', { onsubmit: act(async () => {
    await api('/transactions/' + kind.value, 'POST', { account_number: S.acc, amount: amt.value });
    amt.value = ''; toast('Request created. Confirm it below, then the bank manager must approve.'); refresh();
  }) }, el('div', { class: 'row' }, kind, amt, el('button', {}, 'Request')));

  async function refresh() {
    vcache.clear();
    const [b, h, p] = await Promise.all([api(`/accounts/${S.acc}/balance`), api(`/accounts/${S.acc}/transactions?limit=10`), api('/approvals/pending')]);
    bal.textContent = fmt(b.data.balance);
    hist.replaceChildren(...h.data.transactions.map(t => el('tr', {}, el('td', {}, when(t.created_at)), el('td', {}, t.transaction_type), el('td', {}, fmt(t.amount)), el('td', {}, el('span', { class: 'tag ' + t.transaction_status }, t.transaction_status)))));
    pend.replaceChildren(...(p.data.transactions.length ? p.data.transactions.map(t => el('div', { class: 'item' },
      el('b', {}, `${t.transaction_type} ${fmt(t.amount)}`), el('div', { class: 'mute' }, `Account ····${t.account_number.slice(-4)} · ${t.transaction_id}`),
      el('div', { class: 'row' }, ['Confirm', 'Reject'].map(l => el('button', { class: l === 'Reject' ? 'bad' : '', onclick: act(async () => {
        const j = await api('/approvals/customer/' + t.transaction_id, 'POST', { approve: l === 'Confirm', details_hash: t.details_hash });
        toast(j.message); refresh();
      }) }, l))))) : [el('p', { class: 'mute' }, 'Nothing waiting for your confirmation.')]));
  }
  app.append(
    el('section', { class: 'card' }, el('h2', {}, 'Account'), sel, bal, el('div', { class: 'mute' }, 'Available balance'), el('h2', { style: 'margin-top:16px' }, 'Deposit / withdraw'), money,
      el('p', { class: 'mute' }, 'Every money movement needs your confirmation and then bank manager approval.')),
    voicePanel(),
    el('section', { class: 'card' }, el('h2', {}, 'Awaiting your confirmation'), pend),
    el('section', { class: 'card wide' }, el('h2', {}, 'Recent transactions'), el('table', {}, el('thead', {}, el('tr', {}, ['Date', 'Type', 'Amount', 'Status'].map(h => el('th', {}, h)))), hist)));
  refresh().catch(e => toast(e.message, true));
}

// ---------------------------------------------------------------- manager
async function managerView() {
  const box = el('div'); app.append(el('section', { class: 'card wide' }, el('h2', {}, 'Pending manager approvals'), box, el('button', { class: 'ghost', onclick: () => load().catch(e => toast(e.message, true)) }, 'Refresh')));
  async function load() {
    const d = (await api('/approvals/pending')).data;
    const dec = (url, body) => act(async () => { toast((await api(url, 'POST', body)).message); load(); });
    const items = [
      ...d.transactions.map(t => el('div', { class: 'item' }, el('b', {}, `${t.transaction_type} ${fmt(t.amount)}`),
        el('div', { class: 'mute' }, `Account ${t.account_number} · ${t.transaction_id} · customer confirmed`),
        el('div', { class: 'row' }, el('button', { onclick: dec('/approvals/manager/' + t.transaction_id, { approve: true, details_hash: t.details_hash }) }, 'Approve & execute'),
          el('button', { class: 'bad', onclick: dec('/approvals/manager/' + t.transaction_id, { approve: false, details_hash: t.details_hash }) }, 'Reject')))),
      ...d.closures.map(c => el('div', { class: 'item' }, el('b', {}, 'Close account ' + c.account_number), el('div', { class: 'mute' }, c.reason || 'No reason given'),
        el('div', { class: 'row' }, el('button', { onclick: dec('/approvals/closure/' + c.closure_id, { approve: true }) }, 'Approve closure'),
          el('button', { class: 'bad', onclick: dec('/approvals/closure/' + c.closure_id, { approve: false }) }, 'Reject'))))];
    box.replaceChildren(...(items.length ? items : [el('p', { class: 'mute' }, 'Nothing pending.')]));
  }
  await load();
}

// ---------------------------------------------------------------- voice bot (voice-to-voice)
// Rule based on purpose: ZERO LLM calls => zero token cost. Read-only data, hard refusal for money movement.
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const MONEY = /\b(credit|debit|deposit|withdraw\w*|add money|send money|transfer|cash|pay|payment|loan|borrow)\b/i;
const REFUSAL = 'Sorry, credit and debit requests are not in my service area. Please contact the bank manager.';
const spoken = n => n.slice(-4).split('').join(' ');
const GAP = { think: 600, resume: 1200, silence: 8000, endOfSpeech: 1800 };   // ms: pause before answering / before re-listening / max wait for first words / quiet time that means "finished talking"
let voiceStop = null;

// Cost control: short-lived cache so repeated questions don't hit the API (cleared whenever the dashboard refreshes).
const vcache = new Map();
const vget = async (p, ttl = 20000) => { const c = vcache.get(p); if (c && Date.now() - c.t < ttl) return c.v; const v = await api(p); vcache.set(p, { v, t: Date.now() }); return v; };

let voices = [];
if ('speechSynthesis' in window) { const lv = () => (voices = speechSynthesis.getVoices()); lv(); speechSynthesis.addEventListener('voiceschanged', lv); }
const pickVoice = () => voices.find(v => v.lang === 'en-IN') || voices.find(v => v.lang.startsWith('en')) || null;

function voicePanel() {
  const chat = el('div', { class: 'chat', 'aria-live': 'polite' });
  const status = el('div', { class: 'mute' });
  const live = el('div', { class: 'mute', style: 'min-height:22px;font-style:italic' });   // shows what is being heard
  const mic = el('button', { class: 'mic', type: 'button', title: 'Talk to the voice assistant', 'aria-label': 'Voice assistant' }, '🎤');
  const txt = el('input', { placeholder: SR ? 'or type a question…' : 'Voice input not supported here, type instead' });
  const hf = el('input', { type: 'checkbox' });
  // One explicit state machine => never two recognisers, never listening while speaking, never answering twice.
  let state = 'idle', rec = null, silenceT = null, resumeT = null, endT = null, finishNow = null, keep = null, last = { t: '', at: 0 };
  const LABEL = { idle: 'Tap the mic and ask your question', listening: 'Listening…', thinking: 'Thinking…', speaking: 'Speaking…' };
  const setState = s => { state = s; mic.classList.toggle('on', s === 'listening'); status.textContent = LABEL[s]; if (s !== 'listening') live.textContent = ''; };
  const log = (who, t) => { chat.append(el('div', { class: 'msg ' + who }, t)); chat.scrollTop = chat.scrollHeight; };

  function stopListening() {
    clearTimeout(silenceT); clearTimeout(resumeT); clearTimeout(endT); finishNow = null;
    if (rec) { const r = rec; rec = null; r.onresult = r.onend = r.onerror = null; try { r.abort(); } catch { /* already stopped */ } }
  }
  function stopSpeaking() { keep = null; window.speechSynthesis?.cancel(); }
  voiceStop = () => { stopListening(); stopSpeaking(); };

  function say(t) {
    log('bot', t);
    const ss = window.speechSynthesis;
    if (!ss) { toast('Spoken replies are not supported in this browser', true); return setState('idle'); }
    stopListening();                       // the mic must be closed while the bot talks (echo => double answers)
    setState('speaking'); ss.cancel();
    setTimeout(() => {                     // Chrome silently drops speak() issued in the same tick as cancel()
      const u = keep = new SpeechSynthesisUtterance(t);   // keep a reference: Chrome can garbage-collect it mid-speech
      const v = pickVoice(); if (v) u.voice = v; u.lang = v ? v.lang : 'en-IN';
      const done = () => { if (keep !== u) return; keep = null; setState('idle'); if (hf.checked) resumeT = setTimeout(() => hf.checked && listen(), GAP.resume); };
      u.onend = done; u.onerror = done;
      ss.resume(); ss.speak(u);
    }, 150);
  }

  async function answer(q) {
    try {
      if (MONEY.test(q)) return say(REFUSAL);                                    // answered locally: no API call
      if (/\b(balance|how much)\b/i.test(q)) { const b = (await vget(`/accounts/${S.acc}/balance`)).data; return say(`Your balance in the account ending ${spoken(S.acc)} is ${Number(b.balance).toFixed(2)} rupees.`); }
      if (/\b(history|transactions?|statement|recent|last)\b/i.test(q)) {
        const t = (await vget(`/accounts/${S.acc}/transactions?limit=3`)).data.transactions;
        return say(t.length ? 'Your latest transactions: ' + t.map(x => `${x.transaction_type.toLowerCase()} of ${Number(x.amount).toFixed(2)} rupees, ${x.transaction_status.toLowerCase().replace('_', ' ')}`).join('; ') + '.' : 'You have no transactions yet.');
      }
      if (/\b(pending|approval|waiting|confirm)\b/i.test(q)) { const n = (await vget('/approvals/pending')).data.transactions.length; return say(n ? `You have ${n} request${n > 1 ? 's' : ''} waiting for your confirmation. Please confirm on screen.` : 'Nothing is waiting for your confirmation.'); }
      if (/\b(account|details|type|status|number)\b/i.test(q)) { const a = (await vget(`/accounts/${S.acc}`)).data; return say(`Your ${a.account_type.toLowerCase()} account ending ${spoken(S.acc)} is ${a.account_status.toLowerCase()}.`); }
      say('I can tell you your balance, recent transactions, pending confirmations and account details. For deposits or withdrawals, please contact the bank manager.');
    } catch (e) { toast(e.message, true); say('Sorry, I could not fetch that right now.'); }
  }

  function heard(q) {                      // single entry point for spoken AND typed input
    q = q.trim(); if (!q) return setState('idle');
    const key = q.toLowerCase();
    if (key === last.t && Date.now() - last.at < 4000) return setState('idle');   // ignore duplicate recognition results
    last = { t: key, at: Date.now() };
    log('me', q); setState('thinking');
    setTimeout(() => answer(q), GAP.think);                                       // short pause: feels natural, never talks over the user
  }

  function listen() {
    if (!SR || state !== 'idle') return;   // synchronous guard => a second tap/auto-resume can't start a second recogniser
    stopSpeaking(); setState('listening');
    const r = rec = new SR(); let text = '', done = false;
    // continuous + interim results: the browser no longer cuts you off at the first short pause.
    r.lang = 'en-IN'; r.interimResults = true; r.continuous = true; r.maxAlternatives = 1;
    const finish = () => {                 // called when you stay quiet for GAP.endOfSpeech, or tap the mic again
      if (done || rec !== r) return; done = true; const q = text; stopListening();
      q.trim() ? heard(q) : setState('idle');
    };
    finishNow = finish;
    r.onresult = e => {
      if (rec !== r) return;
      text = Array.from(e.results, x => x[0].transcript).join(' ').replace(/\s+/g, ' ').trim();
      live.textContent = '🎤 ' + text;
      clearTimeout(silenceT); clearTimeout(endT); endT = setTimeout(finish, GAP.endOfSpeech);   // restart the quiet-time clock on every word
    };
    r.onerror = e => { if (e.error === 'not-allowed' || e.error === 'service-not-allowed') toast('Microphone permission is blocked for this site', true); };
    r.onend = () => { if (rec === r && !done) { text ? finish() : (stopListening(), setState('idle')); } };
    silenceT = setTimeout(() => { if (rec === r && !done) { stopListening(); setState('idle'); toast("I didn't hear anything. Tap the mic and try again."); } }, GAP.silence);
    try { r.start(); } catch { stopListening(); setState('idle'); }
  }

  mic.onclick = () => {
    if (!SR) return toast('Speech recognition is not supported here. Use Chrome, Edge or Safari, or type your question.', true);
    if (state === 'listening') { finishNow ? finishNow() : (stopListening(), setState('idle')); }   // tap again = "I'm done"
    else if (state === 'speaking') { stopSpeaking(); setState('idle'); }
    else if (state === 'idle') listen();
  };
  const test = el('button', { type: 'button', class: 'ghost', onclick: () => { stopListening(); setState('idle'); say('Voice replies are working.'); } }, '🔊 Test voice');
  const form = el('form', { onsubmit: e => { e.preventDefault(); const q = txt.value; txt.value = ''; stopListening(); stopSpeaking(); setState('idle'); heard(q); } }, el('div', { class: 'row' }, mic, txt));
  log('bot', 'Hi! Tap the microphone and ask about your balance, recent transactions or account details.'); setState('idle');
  return el('section', { class: 'card' }, el('h2', {}, '🎙️ Voice assistant'), chat, status, live, form,
    el('div', { class: 'row' }, el('label', { class: 'row', style: 'flex-direction:row;margin:0' }, hf, el('span', { class: 'mute' }, 'Hands-free')), test),
    el('p', { class: 'mute' }, 'Deposits and withdrawals are not handled by the assistant.'));
}

render();
