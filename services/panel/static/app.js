const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const num = (v, d = 2) => (v == null || isNaN(v) ? '–' : Number(v).toLocaleString('pl-PL', { minimumFractionDigits: d, maximumFractionDigits: d }));
const ago = (t) => {
  if (!t) return '–';
  const s = Math.round(Date.now() / 1000 - (typeof t === 'number' ? t : Date.parse(t) / 1000));
  if (s < 90) return `${s} s temu`; if (s < 5400) return `${Math.round(s / 60)} min temu`;
  if (s < 172800) return `${Math.round(s / 3600)} h temu`; return `${Math.round(s / 86400)} dni temu`;
};
const dur = (s) => (s < 3600 ? `${Math.round(s / 60)} min` : s < 172800 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} dni`);
const row = (k, v) => `<div class="row"><span>${esc(k)}</span><span>${v}</span></div>`;
const pill = (id, cls, text) => { const e = $(id); e.className = `pill ${cls}`; e.textContent = text; };
const dot = (cls) => `<span class="dot ${cls}"></span>`;

function bot(b, host) {
  const tick = b.last_tick, bs = host.bot_status || {}, bal = bs.balances;
  const stale = !tick || Date.now() / 1000 - Date.parse(tick.t) / 1000 > 45 * 60;
  const pos = (bal && (bal.long > 0 || bal.short > 0)) || b.open;
  pill('bot-pill', stale ? 'bad' : pos ? 'warn' : 'ok', stale ? 'brak ticków' : pos ? 'w pozycji' : 'czeka');
  let h = '';
  if (bal) h += `<div class="big">${num(bal.wcspr)} <span class="mute">WCSPR</span></div>` + row('CSPR luzem', num(bal.cspr)) +
    row('CD_LONG / CD_SHORT', `${num(bal.long)} / ${num(bal.short)}`) + row('Salda z', ago(bs.t));
  else h += `<p class="mute">Brak odczytu sald (hoststat co 5 min).</p>`;
  if (tick) h += row('Ostatni tick', `${ago(tick.t)} · TWAP ${tick.twap} · rynek ${tick.marketPrice}`) +
    row('Wyrocznia', tick.healthy ? `${dot('ok')}zdrowa · ${esc(tick.samples)}` : `${dot('bad')}niezdrowa`) +
    row('Pule long / short', `${num(tick.long, 0)} / ${num(tick.short, 0)}`);
  const d = b.last_decision;
  if (d) h += row('Decyzja', d.event === 'no-entry' ? `brak wejścia · long ${num(d.longEdge * 100)}% · short ${num(d.shortEdge * 100)}%` : `${esc(d.event)} ${esc(d.side)}`);
  h += row('Trafność odczytu', b.hb_total ? `${b.hb_exact}/${b.hb_total} dokładnie (${num((b.hb_exact / b.hb_total) * 100, 0)}%)` : '–');
  if (b.hb_recent.length) h += `<div class="spark" title="ostatnie odczyty: zielony = trafiony">${b.hb_recent.map((m) => `<i class="${m ? 'm' : ''}" style="height:${m ? 100 : 40}%"></i>`).join('')}</div>`;
  if (b.trades.length || b.open) {
    h += `<table style="margin-top:10px"><tr><th>Wejście</th><th>Strona</th><th>Stawka</th><th>Wartość</th><th>Gaz</th></tr>`;
    for (const t of b.trades.slice().reverse()) h += `<tr><td>${esc(t.in_t.slice(5, 16).replace('T', ' '))}</td><td>${esc(t.side)}</td><td>${num(t.stake)}</td><td>${num(t.value)}</td><td>${num(t.gas)}</td></tr>`;
    if (b.open) h += `<tr><td>${esc(b.open.in_t.slice(5, 16).replace('T', ' '))}</td><td>${esc(b.open.side)}</td><td>${num(b.open.stake)}</td><td>otwarta</td><td>${num(b.open.gas)}</td></tr>`;
    h += `</table><p class="mute">„Wartość” to wycena bota przy wyjściu; faktyczna zmiana WCSPR bywa niższa.</p>`;
  }
  if (b.problems.length) h += `<details open><summary>Problemy (${b.problems.length})</summary><div class="list">${b.problems.map((e) => `<div>${esc(e.t.slice(5, 16))} <b>${esc(e.event)}</b> ${esc(e.error || e.reason || '')}</div>`).join('')}</div></details>`;
  if (bs.text) h += `<details><summary>Pełny status</summary><pre>${esc(bs.text)}</pre></details>`;
  $('bot-body').innerHTML = h;
}

let cmdMsg = '';
function cmds(c) {
  const paused = c.control ? c.control.paused !== false : false;
  const busy = c.queued.length > 0;
  if (paused) pill('bot-pill', 'warn', 'wejścia wstrzymane');
  let h = `<div class="cmds">` +
    `<button data-cmd="status"${busy ? ' disabled' : ''}>Odśwież status</button>` +
    (paused ? `<button class="pri" data-cmd="resume"${busy ? ' disabled' : ''}>Wznów wejścia</button>`
            : `<button class="danger" data-cmd="pause"${busy ? ' disabled' : ''}>Wstrzymaj wejścia</button>`) + `</div>`;
  if (paused) h += `<p class="mute">${dot('warn')}Nowe wejścia wstrzymane${c.control.since ? ' od ' + esc(new Date(c.control.since).toLocaleString('pl-PL')) : ''}. Otwarta pozycja nadal wyjdzie normalnie.</p>`;
  if (busy) h += `<p class="mute">W kolejce: ${c.queued.map((q) => esc(q.cmd)).join(', ')} — serwer wykona w ciągu kilku sekund.</p>`;
  h += `<p class="mute" id="cmd-msg">${esc(cmdMsg)}</p>`;
  if (c.log.length) h += `<details><summary>Komendy (${c.log.length})</summary><div class="list">${c.log.slice().reverse().map((e) =>
    `<div>${esc(e.t.slice(5, 16).replace('T', ' '))} ${dot(e.ok ? 'ok' : 'bad')}<b>${esc(e.cmd)}</b> ${esc(e.device || '')} · ${esc(e.took_s)} s<br><span class="mute">${esc(String(e.output || '').split('\n')[0].slice(0, 160))}</span></div>`).join('')}</div></details>`;
  $('bot-cmd').innerHTML = h;
  for (const b of $('bot-cmd').querySelectorAll('button[data-cmd]')) b.onclick = () => runCmd(b.dataset.cmd);
}

async function runCmd(cmd) {
  const msg = (t) => { cmdMsg = t; const e = $('cmd-msg'); if (e) e.textContent = t; };
  try {
    const r = await post('/api/command', { cmd, device: deviceLabel() });
    if (!r.id) return msg(`Błąd: ${r.error}`);
    if (!confirm(`${r.title}\n\n${r.warn}\n\nPotwierdzić? (ważne ${r.expires_s} s)`)) return msg('Anulowano.');
    const ok = await post('/api/command/confirm', { id: r.id });
    msg(ok.ok ? `Wysłano: ${r.title}. Wynik pojawi się poniżej i jako powiadomienie.` : `Błąd: ${ok.error}`);
    load(); setTimeout(load, 5000); setTimeout(load, 25000);
  } catch (e) { msg(`Błąd: ${e.message}`); }
}

function watch(w) {
  const l = w.last;
  if (!l) { pill('watch-pill', 'bad', 'brak danych'); $('watch-body').innerHTML = ''; return; }
  const stale = Date.now() / 1000 - Date.parse(l.t) / 1000 > 2.5 * 3600;
  const recent = w.alerts.filter((a) => a.what && !a.what.startsWith('flop') && Date.now() - Date.parse(a.t) < 86400e3);
  pill('watch-pill', stale ? 'bad' : recent.length ? 'warn' : 'ok', stale ? 'nieaktualny' : recent.length ? `${recent.length} alarm(y) / 24 h` : 'spokój');
  const x = l.xdex || {}, s = l.scspr || {}, d = l.delta || {};
  let h = row('Pomiar', ago(l.t)) +
    row('xdex (FM ↔ CasperSwap)', x.error ? esc(x.error) : `${num(x.net)} CSPR netto <span class="mute">(próg 150)</span>`) +
    row('sCSPR wobec kursu', s.error ? esc(s.error) : `${num(-s.discount_pct)}% · stake→sprzedaż ${num(s.stake_sell_net)} · kupno→unstake ${num(s.buy_unstake_net)}`) +
    row('Delta long / short', d.error ? esc(d.error) : d.long ? `${num(d.long.dev_pct)}% / ${num(d.short.dev_pct)}%` : '–');
  if (w.alerts.length) h += `<details><summary>Alarmy (${w.alerts.length})</summary><div class="list">${w.alerts.slice().reverse().map((a) => `<div>${esc(a.t.slice(5, 16))} <b>${esc(a.what)}</b> ${esc(a.net != null ? num(a.net) + ' CSPR' : a.status || (a.tags || []).join(', '))}</div>`).join('')}</div></details>`;
  $('watch-body').innerHTML = h;
}

function flop(w) {
  const f = (w.last || {}).flop || {}, st = w.flop_state || {};
  if (f.error) { pill('flop-pill', 'bad', 'błąd'); $('flop-body').innerHTML = `<p class="mute">${esc(f.error)}</p>`; return; }
  pill('flop-pill', f.scored ? 'warn' : 'ok', f.scored ? 'faza oceniana!' : 'nieoceniana');
  $('flop-body').innerHTML = row('Status', esc(f.status || st.status || '–')) + row('Najnowsze wydania', esc((f.latest || []).join(', ') || '–')) +
    `<p class="mute">${f.scored ? 'Pora zbudować agenta (osobny portfel, do zatwierdzenia).' : 'Aktywność jeszcze się nie liczy do airdropu.'}</p>`;
}

function host(hst, now) {
  if (!hst.t) { pill('host-pill', 'bad', 'brak danych'); $('host-body').innerHTML = '<p class="mute">hoststat nie działa.</p>'; return; }
  let bad = 0; let h = '';
  const sy = hst.system || {};
  h += row('Uptime / obciążenie', `${dur(sy.uptime_s)} · ${(sy.load || []).map((v) => v.toFixed(2)).join(' ')}`) +
    row('RAM wolne', `${num(sy.mem_avail_gb, 1)} / ${num(sy.mem_total_gb, 1)} GB`) +
    row('Dysk', `${sy.disk_used_pct > 90 ? dot('bad') : sy.disk_used_pct > 80 ? dot('warn') : dot('ok')}${num(sy.disk_used_pct, 0)}% · wolne ${num(sy.disk_free_gb, 0)} GB`);
  h += `<table style="margin-top:8px"><tr><th>pm2</th><th>status</th><th>od</th><th>↺</th><th>RAM</th></tr>`;
  for (const p of Array.isArray(hst.pm2) ? hst.pm2 : []) {
    const ok = p.status === 'online' || (p.cron && p.status === 'stopped' && !p.exit_code);
    if (!ok) bad++;
    h += `<tr><td>${dot(ok ? 'ok' : 'bad')}${esc(p.name)}</td><td>${esc(p.cron ? `${p.status} · cron ${p.cron}` : p.status)}</td><td>${p.status === 'online' ? dur(now - p.uptime_since) : '–'}</td><td>${p.restarts}</td><td>${num(p.mem_mb, 0)} MB</td></tr>`;
  }
  h += `</table><table style="margin-top:8px"><tr><th>Docker</th><th>status</th></tr>`;
  for (const c of Array.isArray(hst.docker) ? hst.docker : []) {
    const ok = c.state === 'running'; if (!ok) bad++;
    h += `<tr><td>${dot(ok ? 'ok' : 'bad')}${esc(c.service)}</td><td>${esc(c.status)}</td></tr>`;
  }
  h += `</table><table style="margin-top:8px"><tr><th>Strona</th><th>kod</th><th>czas</th></tr>`;
  for (const s of hst.sites || []) {
    const ok = s.code && s.code < 500; if (!ok) bad++;
    h += `<tr><td>${dot(ok ? (s.code < 400 ? 'ok' : 'warn') : 'bad')}${esc(s.url.replace(/^https?:\/\//, '').replace(/\/$/, ''))}</td><td>${esc(s.code ?? s.error)}</td><td>${s.ms} ms</td></tr>`;
  }
  h += `</table><p class="mute">Dane z ${ago(hst.t)}.</p>`;
  const stale = now - hst.t > 300;
  pill('host-pill', stale || bad ? 'bad' : 'ok', stale ? 'nieaktualne' : bad ? `${bad} problem(y)` : 'wszystko działa');
  $('host-body').innerHTML = h;
}

function claude(c) {
  if (!c || !c.installed) { pill('claude-pill', '', 'nie zainstalowana'); $('claude-body').innerHTML = '<p class="mute">Etap 3: sesja <code>claude remote-control</code> pod pm2.</p>'; return; }
  pill('claude-pill', c.remote_control_running ? 'ok' : 'bad', c.remote_control_running ? 'działa' : 'nie działa');
  $('claude-body').innerHTML = row('Sprawdzono', ago(c.t)) + `<pre>${esc(c.auth)}</pre>`;
}

const standalone = () => window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
function deviceLabel() {
  const ua = navigator.userAgent;
  const dev = /iPhone/.test(ua) ? 'iPhone' : /iPad/.test(ua) ? 'iPad' : /Android/.test(ua) ? 'Android' : /Mac/.test(ua) ? 'Mac' : /Windows/.test(ua) ? 'Windows' : /Linux/.test(ua) ? 'Linux' : 'urządzenie';
  const br = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) && !/Edg\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : 'przeglądarka';
  return `${dev} · ${br} · ${standalone() ? 'aplikacja' : 'karta'}`;
}
let myId = null;
async function currentId() {
  try {
    const reg = await navigator.serviceWorker.getRegistration('/');
    const sub = reg && (await reg.pushManager.getSubscription());
    if (!sub) return null;
    const h = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(sub.endpoint));
    return [...new Uint8Array(h)].map((b) => b.toString(16).padStart(2, '0')).join('').slice(0, 12);
  } catch { return null; }
}

function notify(s) {
  pill('notify-pill', s.devices ? 'ok' : '', `${s.devices} urządz.`);
  const mine = s.device_list.some((d) => d.id === myId);
  $('here').innerHTML = mine ? `${dot('ok')}To urządzenie (${esc(deviceLabel())}) dostaje powiadomienia.`
    : `${dot('warn')}To urządzenie (${esc(deviceLabel())}) nie ma włączonych powiadomień.`;
  $('sub').style.display = mine ? 'none' : '';
  $('devices').innerHTML = s.device_list.map((d) => `<div class="dev"><span>${d.id === myId ? '<b>to urządzenie</b> · ' : ''}${esc(d.label)}<br><span class="mute">od ${d.added ? new Date(d.added * 1000).toLocaleDateString('pl-PL') : '?'}</span></span><button data-rm="${esc(d.id)}">usuń</button></div>`).join('');
  for (const b of $('devices').querySelectorAll('button[data-rm]')) b.onclick = async () => {
    if (!confirm('Usunąć to urządzenie z powiadomień?')) return;
    if (b.dataset.rm === myId) { const reg = await navigator.serviceWorker.getRegistration('/'); const sub = reg && (await reg.pushManager.getSubscription()); if (sub) await sub.unsubscribe(); myId = null; }
    await post('/api/unsubscribe', { id: b.dataset.rm }); load();
  };
  $('notify-body').innerHTML = s.pushes.length ? `<div class="list">${s.pushes.slice().reverse().map((p) => `<div>${esc(new Date(p.t * 1000).toLocaleString('pl-PL'))} <b>${esc(p.title)}</b> ${esc(p.body)}</div>`).join('')}</div>` : '<p class="mute">Jeszcze nic nie wysłano.</p>';
}

async function load() {
  try {
    const s = await (await fetch('/api/state', { cache: 'no-store' })).json();
    bot(s.bot, s.host); cmds(s.commands); watch(s.watch); flop(s.watch); host(s.host, s.now); claude(s.host.claude); notify(s);
    $('upd').textContent = `odświeżono ${new Date().toLocaleTimeString('pl-PL')}`;
  } catch (e) { $('upd').textContent = `błąd: ${e.message}`; }
}

const post = (p, body) => fetch(p, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Panel': '1' }, body: JSON.stringify(body || {}) }).then((r) => r.json());
const b64 = (s) => { const p = '='.repeat((4 - (s.length % 4)) % 4); const r = atob((s + p).replace(/-/g, '+').replace(/_/g, '/')); return Uint8Array.from(r, (c) => c.charCodeAt(0)); };

async function subscribe() {
  const hint = $('notify-hint');
  try {
    if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
      hint.textContent = 'Ta przeglądarka nie obsługuje powiadomień. Na iPhonie: Udostępnij → Do ekranu początkowego, potem otwórz panel z ikony.'; return;
    }
    const reg = await navigator.serviceWorker.register('/sw.js');
    if ((await Notification.requestPermission()) !== 'granted') { hint.textContent = 'Brak zgody na powiadomienia.'; return; }
    const { key } = await (await fetch('/api/vapid')).json();
    const sub = (await reg.pushManager.getSubscription()) || (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64(key) }));
    const r = await post('/api/subscribe', { subscription: sub.toJSON(), label: deviceLabel() });
    if (r.ok) myId = r.id;
    hint.textContent = r.ok ? `Zapisano. Urządzeń: ${r.devices}.` : `Błąd: ${r.error}`;
    load();
  } catch (e) { hint.textContent = `Błąd: ${e.message}`; }
}

$('sub').onclick = subscribe;
$('test').onclick = async () => { const r = await post('/api/test-push'); $('notify-hint').textContent = `Wysłano do ${r.sent} urządz.`; load(); };
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
currentId().then((id) => { myId = id; load(); });
setInterval(load, 30000);
if (/iPhone|iPad/.test(navigator.userAgent) && !standalone())
  $('notify-hint').textContent = 'Na iPhonie powiadomienia działają tylko w aplikacji: Udostępnij → Do ekranu początkowego, potem otwórz z ikony.';
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
