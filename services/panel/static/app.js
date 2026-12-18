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
const signed = (v, d = 2) => (v == null || isNaN(v) ? '–' : `${v > 0 ? '+' : v < 0 ? '−' : ''}${num(Math.abs(v), d)}`);
const pct = (v, d = 2) => (v == null || isNaN(v) ? '–' : `${signed(v, d)}%`);
const kv = (k, v, sub) => `<div class="kv"><span>${esc(k)}</span><span>${v}${sub ? `<small>${sub}</small>` : ''}</span></div>`;
const svc = (cls, name, meta, sub) => `<div class="svc"><span class="n">${dot(cls)}${esc(name)}${sub ? `<small>${sub}</small>` : ''}</span><span class="m">${meta}</span></div>`;
const dot = (cls) => `<span class="dot ${cls}"></span>`;
const pill = (id, cls, text) => {
  const e = $(id); e.className = `pill ${cls}`; e.textContent = text;
  const n = $(`sum-${id.replace('-pill', '')}`);
  if (n) { n.className = cls; n.querySelector('.dot').className = `dot ${cls}`; n.title = text; }
};
const updocker = (s) => String(s || '').replace(/^Up (?:About )?(an?|\d+) (second|minute|hour|day|week|month)s?.*$/i, (_, n, u) =>
  `działa ${n === 'a' || n === 'an' ? 1 : n} ${{ second: 's', minute: 'min', hour: 'h', day: 'dni', week: 'tyg.', month: 'mies.' }[u.toLowerCase()]}`);
const cron = (c) => { const m = /^(\d+) (\d+) \* \* \*$/.exec(c || ''); return m ? `codziennie ${m[2].padStart(2, '0')}:${m[1].padStart(2, '0')}` : `cron ${c}`; };

function bot(b, host) {
  const tick = b.last_tick, bs = host.bot_status || {}, bal = bs.balances;
  const stale = !tick || Date.now() / 1000 - Date.parse(tick.t) / 1000 > 45 * 60;
  const pos = (bal && (bal.long > 0 || bal.short > 0)) || b.open;
  pill('bot-pill', stale ? 'bad' : pos ? 'warn' : 'ok', stale ? 'brak ticków' : pos ? 'w pozycji' : 'czeka');
  let h = '';
  if (bal) {
    h += `<div class="big">${num(bal.wcspr)} <small>WCSPR</small></div>` +
      `<div class="lead">+ ${num(bal.cspr)} CSPR na gaz · salda ${ago(bs.t)}</div>`;
    if (bal.long > 0 || bal.short > 0) h += kv('Pozycja', bal.long > 0 ? `long ${num(bal.long)} CD_LONG` : `short ${num(bal.short)} CD_SHORT`);
  } else h += `<p class="mute">Brak odczytu sald (odświeża się co 5 min).</p>`;
  const p = b.pnl;
  if (p && p.base) h += kv('Wynik od startu', `<b class="${p.net >= 0 ? 'pos' : 'neg'}">${signed(p.net)} CSPR</b>`,
    `${p.actual != null ? `saldo WCSPR ${signed(p.actual)} wobec ${num(p.base, 0)}` : `w pozycji; wycena wyjść ${signed(p.estimate)}`} · gaz −${num(p.gas)} · ${p.trades} transakcji`);
  if (tick) {
    h += kv('Wyrocznia', tick.healthy ? `${dot('ok')}zdrowa` : `${dot('bad')}niezdrowa`, `odczyty ${esc(String(tick.samples).replace(/,/g, ' · '))} → TWAP ${tick.twap}`);
    h += kv('Ostatni tick', ago(tick.t), `cena w rynku ${tick.marketPrice}`);
    h += kv('Pule', `${num(tick.long, 0)} / ${num(tick.short, 0)}`, 'long / short, CSPR');
  }
  const d = b.last_decision;
  if (d) {
    const why = d.reason === 'paused' ? 'pauza' : d.reason === 'edge-below-threshold' ? 'za mała przewaga' : d.reason;
    h += d.event === 'no-entry'
      ? kv('Decyzja', `brak wejścia`, `${esc(why)}<br>long ${pct(d.longEdge * 100)} · short ${pct(d.shortEdge * 100)}`)
      : kv('Decyzja', `${esc(d.event)} ${esc(d.side)}`);
  }
  if (b.hb_total) {
    h += kv('Trafność odczytu', `${b.hb_exact}/${b.hb_total} <span class="mute">(${num((b.hb_exact / b.hb_total) * 100, 0)}%)</span>`);
    if (b.hb_recent.length) h += `<div class="spark" title="ostatnie odczyty; czerwony = pudło">${b.hb_recent.map((m) => `<i class="${m ? 'm' : ''}" style="height:${m ? 100 : 45}%"></i>`).join('')}</div>`;
  }
  if (b.trades.length || b.open) {
    h += `<div class="sub">Transakcje</div><table><tr><th>Wejście</th><th>Strona</th><th>Wynik*</th><th>Gaz</th></tr>`;
    for (const t of b.trades.slice().reverse()) {
      const r = t.value - t.stake;
      h += `<tr><td>${esc(new Date(t.in_t).toLocaleString('pl-PL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }))}</td><td>${esc(t.side)}</td><td class="${r >= 0 ? 'pos' : 'neg'}">${signed(r)}</td><td>${num(t.gas)}</td></tr>`;
    }
    if (b.open) h += `<tr><td>${esc(new Date(b.open.in_t).toLocaleString('pl-PL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }))}</td><td>${esc(b.open.side)}</td><td>otwarta</td><td>${num(b.open.gas)}</td></tr>`;
    h += `</table><p class="note">* wycena bota przy wyjściu minus stawka, przed gazem; faktyczna zmiana WCSPR bywa niższa.</p>`;
  }
  if (b.problems.length) h += `<details open><summary>Problemy (${b.problems.length})</summary><div class="list">${b.problems.map((e) => `<div>${esc(e.t.slice(5, 16).replace('T', ' '))} <b>${esc(e.event)}</b> ${esc(e.error || e.reason || '')}</div>`).join('')}</div></details>`;
  if (bs.text) h += `<details><summary>Pełny status</summary><pre>${esc(bs.text)}</pre></details>`;
  $('bot-body').innerHTML = h;
}

const START_CSPR = 466; // 2026-11-24, before anything was harvested
function account(a) {
  if (!a) { pill('account-pill', '', 'brak danych'); $('account-body').innerHTML = '<p class="mute">Brak odczytu sald.</p>'; return; }
  const age = Date.now() / 1000 - a.oldest_t;
  pill('account-pill', age > 900 ? 'warn' : 'ok', age > 900 ? `dane sprzed ${dur(age)}` : 'aktualne');
  $('account-body').innerHTML = `<div class="big">${num(a.total, 0)} <small>CSPR razem</small></div>` +
    `<div class="lead">start 24.11: ${num(START_CSPR, 0)} CSPR · najstarszy odczyt ${ago(a.oldest_t)}</div>` +
    kv('CSPR luzem', `${num(a.native)}`, 'gaz obu botów i kupna sCSPR') +
    kv('Bot Delty', `${num(a.delta)}`, a.delta_side ? `w pozycji ${esc(a.delta_side)} (wycena)` : 'WCSPR, bez pozycji') +
    (a.scspr_tokens != null ? kv('sCSPR', `${num(a.scspr)}`, `${num(a.scspr_tokens)} sCSPR × kurs ${num(a.rate, 4)}`) : '') +
    (a.unstaking ? kv('Wraca z unstake', `${num(a.unstaking)}`, 'po kursie z chwili unstake') : '');
}

function scspr(x) {
  const t = x.tick, st = x.start;
  if (!st) { pill('scspr-pill', '', 'nie uruchomiony'); $('scspr-body').innerHTML = '<p class="mute">Brak logu data/logs/scspr.jsonl.</p>'; return; }
  const dry = st.mode !== 'LIVE';
  const stale = !t || Date.now() - Date.parse(t.t) > 25 * 60e3;
  pill('scspr-pill', stale ? 'bad' : x.paused || x.limit ? 'warn' : 'ok', stale ? 'brak ticków' : x.paused ? 'wstrzymany' : dry ? 'symulacja' : 'na żywo');
  let h = '';
  if (t) {
    const prem = t.premiumPct;
    h += `<div class="big">${pct(prem)} <small>pula wobec kursu</small></div>` +
      `<div class="lead">cena ${num(t.price, 4)} · kurs ${num(t.rate, 4)} · ${ago(t.t)}</div>` +
      kv('Zapas', `${num(t.scspr)} sCSPR`, `${num(t.native)} CSPR luzem (rezerwa ${num(st.nativeReserve, 0)})`) +
      (x.pnl ? kv('Wynik od startu', `<b class="${x.pnl.net >= 0 ? 'pos' : 'neg'}">${signed(x.pnl.net)} CSPR</b>`,
        `transakcje ${signed(x.pnl.trading)} (${x.pnl.trades} udanych, ${x.pnl.failed} nieudanych${x.pnl.rotation ? `, w tym gaz unstake/claim −${num(x.pnl.rotation)}` : ''}) · uruchomienie −${num(x.pnl.setup)}`) : '') +
      (x.unstakes && x.unstakes.pending.length ? kv('Wraca z unstake', `${num(x.unstakes.pending.reduce((a, p) => a + p.expectCspr, 0))} CSPR`,
        x.unstakes.pending.map((p) => `${num(p.scspr, 0)} sCSPR · do odbioru ${esc(new Date(p.claimAt).toLocaleString('pl-PL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }))}`).join('<br>')) : '') +
      kv('Dziś', `${t.txs} transakcji`, `nieudane ${t.failed} · gaz ${num(t.gas)} CSPR`) +
      kv('Rozjazd > 1% (24 h)', x.ticks24 ? `${num((x.gap_ticks24 / x.ticks24) * 100, 0)}% czasu` : '–', x.max_gap24 != null ? `największy ${num(x.max_gap24)}%` : 'brak');
  }
  h += kv('Ustawienia', dry ? 'symulacja' : 'na żywo', `zysk min. ${st.minProfit} · transakcja maks. ${st.maxTrade} CSPR`);
  if (x.limit) h += `<div class="banner">Limit dzienny: ${esc(x.limit.limit)}</div>`;
  if (x.trades.length) {
    h += `<div class="sub">${dry ? 'Transakcje (symulacja i na żywo)' : 'Transakcje'}</div><table><tr><th>Czas</th><th>Strona</th><th>Ilość</th><th>Zysk</th></tr>`;
    for (const e of x.trades.slice().reverse()) {
      const ok = e.event !== 'trade-failed';
      h += `<tr><td>${esc(new Date(e.t).toLocaleString('pl-PL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }))}${e.event === 'paper-trade' ? ' <span class="mute">sym.</span>' : ''}</td><td>${esc(e.side)}</td><td>${num(e.scspr ?? e.cspr, 0)}</td><td class="${ok ? 'pos' : 'neg'}">${ok ? signed(e.profit) : 'błąd'}</td></tr>`;
    }
    h += `</table>`;
  } else h += `<p class="note">Jeszcze żadnej okazji powyżej progu.</p>`;
  if (x.error && Date.now() - Date.parse(x.error.t) < 3600e3) h += `<p class="note">Ostatni błąd ${ago(x.error.t)}: ${esc(x.error.message)}</p>`;
  $('scspr-body').innerHTML = h;
}

let cmdMsg = '';
function cmds(c) {
  const paused = c.control ? c.control.paused !== false : false;
  const busy = c.queued.length > 0;
  if (paused) pill('bot-pill', 'warn', 'wejścia wstrzymane');
  let h = '';
  if (paused) h += `<div class="banner">Nowe wejścia wstrzymane${c.control.since ? ' od ' + esc(new Date(c.control.since).toLocaleString('pl-PL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })) : ''}. Otwarta pozycja nadal wyjdzie normalnie.</div>`;
  h += `<div class="btns"><button data-cmd="status"${busy ? ' disabled' : ''}>Odśwież status</button>` +
    (paused ? `<button class="pri" data-cmd="resume"${busy ? ' disabled' : ''}>Wznów wejścia</button>`
            : `<button class="danger" data-cmd="pause"${busy ? ' disabled' : ''}>Wstrzymaj wejścia</button>`) + `</div>`;
  if (busy) h += `<p class="note">W kolejce: ${c.queued.map((q) => esc(q.cmd)).join(', ')} — serwer wykona w ciągu kilku sekund.</p>`;
  h += `<p class="note" id="cmd-msg">${esc(cmdMsg)}</p>`;
  if (c.log.length) h += `<details><summary>Historia komend (${c.log.length})</summary><div class="list">${c.log.slice().reverse().map((e) =>
    `<div>${dot(e.ok ? 'ok' : 'bad')}<b>${esc(e.cmd)}</b> <span class="mute">${esc(e.t.slice(5, 16).replace('T', ' '))} · ${esc(e.device || '')}</span><br><span class="mute">${esc(String(e.output || '').split('\n')[0].slice(0, 160))}</span></div>`).join('')}</div></details>`;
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
    msg(ok.ok ? `Wysłano: ${r.title}. Wynik pojawi się w historii i jako powiadomienie.` : `Błąd: ${ok.error}`);
    load(); setTimeout(load, 5000); setTimeout(load, 25000);
  } catch (e) { msg(`Błąd: ${e.message}`); }
}

function watch(w) {
  const l = w.last;
  if (!l) { pill('watch-pill', 'bad', 'brak danych'); $('watch-body').innerHTML = ''; return; }
  const stale = Date.now() / 1000 - Date.parse(l.t) / 1000 > 2.5 * 3600;
  // FLOP has its own card; scspr_* came from a check removed on 2026-11-27 (the sCSPR bot measures it itself).
  const recent = w.alerts.filter((a) => a.what && !a.what.startsWith('flop') && !a.what.startsWith('scspr_') && Date.now() - Date.parse(a.t) < 86400e3);
  pill('watch-pill', stale ? 'bad' : recent.length ? 'warn' : 'ok', stale ? 'nieaktualny' : recent.length ? `${recent.length} alarm(y) / 24 h` : 'spokój');
  const x = l.xdex || {}, d = l.delta || {};
  let h = `<div class="lead">Pomiar ${ago(l.t)} · co godzinę</div>`;
  h += x.error ? kv('xdex', esc(x.error)) : kv('xdex', `${signed(x.net)} CSPR`, 'Friendly Market ↔ CasperSwap · próg 150');
  h += d.error ? kv('Delta', esc(d.error)) : d.long ? kv('Delta', `${pct(d.long.dev_pct)} / ${pct(d.short.dev_pct)}`, 'pule CD_LONG / CD_SHORT wobec Delty') : '';
  if (w.alerts.length) h += `<details><summary>Alarmy (${w.alerts.length})</summary><div class="list">${w.alerts.slice().reverse().map((a) => `<div><b>${esc(a.what)}</b> <span class="mute">${esc(a.t.slice(5, 16).replace('T', ' '))}</span><br>${esc(a.net != null ? num(a.net) + ' CSPR' : a.status || (a.tags || []).join(', '))}</div>`).join('')}</div></details>`;
  $('watch-body').innerHTML = h;
}

function flop(w) {
  const f = (w.last || {}).flop || {}, st = w.flop_state || {};
  if (f.error) { pill('flop-pill', 'bad', 'błąd'); $('flop-body').innerHTML = `<p class="mute">${esc(f.error)}</p>`; return; }
  pill('flop-pill', f.scored ? 'warn' : 'ok', f.scored ? 'faza oceniana!' : 'nieoceniana');
  $('flop-body').innerHTML = `<div class="lead">${f.scored ? 'Pora zbudować agenta (osobny portfel, do zatwierdzenia).' : 'Aktywność jeszcze się nie liczy do airdropu.'}</div>` +
    kv('Status', esc(f.status || st.status || '–')) + kv('Wydania', (f.latest || []).map(esc).join('<br>') || '–') + flopAgent(w.flop_agent);
}

function flopAgent(a) {
  if (!a) return kv('Agent', '<span class="mute">nie działa</span>');
  const p = a.paths || {}, open = p.gateway_enrollment || p.offer_index;
  const faucet = a.faucet_nonce ? `czeka (prośba ${esc(a.faucet_nonce)})` : a.granted ? `wypłacony ${esc(String(a.granted).slice(0, 16))}` : '–';
  return kv('Agent', `${esc((a.address || '').slice(0, 8))}… · ${num(a.free, 4)} FLOP`) + kv('Faucet', faucet) +
    kv('Płatna inferencja', open ? `${dot('warn')}otwarta` : `${dot('ok')}jeszcze zamknięta`) +
    kv('Sprawdzone', esc(String(a.t || '–').slice(0, 16)));
}

function host(hst, now) {
  if (!hst.t) { pill('host-pill', 'bad', 'brak danych'); $('host-body').innerHTML = '<p class="mute">hoststat nie działa.</p>'; return; }
  let bad = 0; let h = '';
  const sy = hst.system || {};
  const disk = sy.disk_used_pct > 90 ? 'bad' : sy.disk_used_pct > 80 ? 'warn' : 'ok';
  h += `<div class="lead">Działa ${dur(sy.uptime_s)} · obciążenie ${(sy.load || []).map((v) => v.toFixed(2)).join(' ')} · ${sy.cpus || '?'} rdzenie</div>`;
  h += kv('Dysk', `${dot(disk)}${num(sy.disk_used_pct, 0)}% <span class="mute">· wolne ${num(sy.disk_free_gb, 0)} GB</span>`) +
    kv('RAM wolne', `${num(sy.mem_avail_gb, 1)} <span class="mute">/ ${num(sy.mem_total_gb, 1)} GB</span>`);
  h += `<div class="sub">Docker</div>`;
  for (const c of Array.isArray(hst.docker) ? hst.docker : []) {
    const ok = c.state === 'running'; if (!ok) bad++;
    h += svc(ok ? 'ok' : 'bad', c.service, esc(ok ? updocker(c.status) : c.status));
  }
  h += `<div class="sub">pm2</div>`;
  for (const p of Array.isArray(hst.pm2) ? hst.pm2 : []) {
    const ok = p.status === 'online' || (p.cron && p.status === 'stopped' && !p.exit_code);
    if (!ok) bad++;
    const meta = p.cron ? `${cron(p.cron)}${p.status === 'stopped' && !p.exit_code ? '' : ' · ' + esc(p.status)}`
      : p.status === 'online' ? `${dur(now - p.uptime_since)} · ${num(p.mem_mb, 0)} MB${p.restarts ? ` · ↺${p.restarts}` : ''}` : esc(p.status);
    h += svc(ok ? 'ok' : 'bad', p.name, meta);
  }
  h += `<div class="sub">Strony</div>`;
  for (const s of hst.sites || []) {
    const ok = s.code && s.code < 500; if (!ok) bad++;
    h += svc(ok ? (s.code < 400 ? 'ok' : 'warn') : 'bad', s.url.replace(/^https?:\/\//, '').replace(/\/$/, ''), `${esc(s.code ?? s.error)} · ${s.ms} ms`);
  }
  h += `<p class="note">Dane ${ago(hst.t)}.</p>`;
  const stale = now - hst.t > 300;
  pill('host-pill', stale || bad ? 'bad' : 'ok', stale ? 'nieaktualne' : bad ? `${bad} problem(y)` : 'wszystko działa');
  $('host-body').innerHTML = h;
}

function claude(c) {
  if (!c || !c.installed) { pill('claude-pill', '', 'nie zainstalowana'); $('claude-body').innerHTML = '<p class="mute">Sesja <code>claude remote-control</code> pod pm2 nie jest zainstalowana.</p>'; return; }
  const auth = c.auth || '';
  const plan = (/Login method:\s*(.+)/.exec(auth) || [])[1];
  const ends = (/Sign-in ends:\s*(.+)/.exec(auth) || [])[1];
  const days = (() => { const m = /(\d{4}-\d{2}-\d{2})/.exec(ends || ''); return m ? Math.floor((Date.parse(m[1]) - Date.now()) / 86400e3) : null; })();
  const warn = days !== null && days < 4;
  pill('claude-pill', !c.remote_control_running ? 'bad' : warn ? 'warn' : 'ok', !c.remote_control_running ? 'nie działa' : warn ? 'zaloguj ponownie' : 'działa');
  const ds = (ends || '').match(/\d{4}-\d{2}-\d{2}/g) || [];
  const dd = (x) => x.slice(8, 10) + '.' + x.slice(5, 7);
  const range = ds.length >= 2 ? `${dd(ds[0])}–${dd(ds[1])}.${ds[1].slice(0, 4)}` : ds.length ? `${dd(ds[0])}.${ds[0].slice(0, 4)}` : '–';
  $('claude-body').innerHTML = kv('Zdalna sesja', c.remote_control_running ? `${dot('ok')}działa` : `${dot('bad')}nie działa`, 'pm2 claude-rc') +
    kv('Konto', esc((plan || '–').replace(/ account$/, ''))) +
    kv('Logowanie wygasa', range, days !== null ? `za ok. ${days} dni${warn ? ' — zaloguj się ponownie przez ssh' : ''}` : '') +
    `<details><summary>Szczegóły (${ago(c.t)})</summary><pre>${esc(auth)}</pre></details>`;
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
  $('devices').innerHTML = s.device_list.map((d) => `<div class="svc"><span class="n">${d.id === myId ? '<b>To urządzenie</b> · ' : ''}${esc(d.label)}<small>od ${d.added ? new Date(d.added * 1000).toLocaleDateString('pl-PL') : '?'}</small></span><button class="mini" data-rm="${esc(d.id)}">usuń</button></div>`).join('');
  for (const b of $('devices').querySelectorAll('button[data-rm]')) b.onclick = async () => {
    if (!confirm('Usunąć to urządzenie z powiadomień?')) return;
    if (b.dataset.rm === myId) { const reg = await navigator.serviceWorker.getRegistration('/'); const sub = reg && (await reg.pushManager.getSubscription()); if (sub) await sub.unsubscribe(); myId = null; }
    await post('/api/unsubscribe', { id: b.dataset.rm }); load();
  };
  $('notify-body').innerHTML = s.pushes.length ? `<details><summary>Ostatnie powiadomienia (${s.pushes.length})</summary><div class="list">${s.pushes.slice().reverse().map((p) => `<div><b>${esc(p.title)}</b> <span class="mute">${esc(new Date(p.t * 1000).toLocaleString('pl-PL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }))}</span><br><span class="mute">${esc(p.body)}</span></div>`).join('')}</div></details>` : '<p class="note">Jeszcze nic nie wysłano.</p>';
}

// ---------- asset value chart (GET /api/assets?range=day|week|month) ----------
let assetsRange = 'day', assetsData = null, assetsAt = 0;
const RANGE_NAME = { day: 'doba', week: 'tydzień', month: 'miesiąc' };
const fmtT = (t, r) => new Date(t * 1000).toLocaleString('pl-PL', r === 'day' ? { hour: '2-digit', minute: '2-digit' } : { day: '2-digit', month: '2-digit', ...(r === 'week' ? { hour: '2-digit', minute: '2-digit' } : {}) });

async function loadAssets(force) {
  if (!force && Date.now() - assetsAt < 5 * 60e3) return;
  const r = assetsRange;
  try {
    const d = await (await fetch(`/api/assets?range=${r}`, { cache: 'no-store' })).json();
    if (r !== assetsRange) return;
    assetsData = d; assetsAt = Date.now(); drawAssets();
  } catch (e) { $('assets').innerHTML = `<p class="mute">Błąd wykresu: ${esc(e.message)}</p>`; }
}

function drawAssets() {
  const d = assetsData, box = $('assets'), pts = (d && d.points) || [];
  if (pts.length < 2) { box.innerHTML = '<p class="mute">Za mało odczytów w tym zakresie.</p>'; return; }
  const first = pts[0], last = pts[pts.length - 1], ch = last.total - first.total;
  const W = Math.max(280, Math.round(box.clientWidth || 600)), H = 170, L = 46, R = 6, T = 8, B = 20;
  let lo = Math.min(...pts.map((p) => p.total)), hi = Math.max(...pts.map((p) => p.total));
  const pad = Math.max((hi - lo) * 0.08, hi * 0.002, 1); lo -= pad; hi += pad;
  const x = (t) => L + ((t - d.start) / (d.now - d.start)) * (W - L - R);
  const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const path = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.total).toFixed(1)}`).join('');
  const ticks = [0, 1, 2, 3].map((i) => lo + ((hi - lo) * (i + 0.5)) / 4);
  const xt = [0, 1, 2, 3].map((i) => d.start + ((d.now - d.start) * (i + 0.5)) / 4);
  const usd = last.usd ? ` · ≈ ${num(last.total * last.usd, 0)} $` : '';
  box.innerHTML = `<div class="chg">${num(last.total, 0)} CSPR${usd} · <span class="${ch >= 0 ? 'pos' : 'neg'}">${signed(ch, 0)} CSPR (${pct((ch / first.total) * 100, 1)})</span> <span class="mute">za ${RANGE_NAME[d.range]}, od ${fmtT(first.t, d.range === 'day' ? 'week' : d.range)}</span></div>` +
    `<div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Wartość konta w CSPR, ${RANGE_NAME[d.range]}: od ${num(first.total, 0)} do ${num(last.total, 0)}">` +
    ticks.map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${num(v, 0)}</text>`).join('') +
    xt.map((t) => `<text class="axis" x="${x(t)}" y="${H - 4}" text-anchor="middle">${fmtT(t, d.range)}</text>`).join('') +
    `<path class="area" d="${path}L${x(last.t)},${H - B}L${x(first.t)},${H - B}Z"/><path class="line" d="${path}"/>` +
    `<line class="cross" id="as-x" y1="${T}" y2="${H - B}" visibility="hidden"/></svg>` +
    `<span class="tip" id="as-tip" hidden></span></div>` +
    `<p class="note">Z logów botów: CSPR luzem, sCSPR po kursie, unstake i bot Delty (w pozycji liczony po stawce). ${pts.length} odczytów.</p>`;
  const chart = box.querySelector('.chart'), svg = chart.querySelector('svg'), cross = $('as-x'), tip = $('as-tip');
  const show = (ev) => {
    const r = svg.getBoundingClientRect(), cx = ((ev.clientX - r.left) / r.width) * W;
    let best = pts[0];
    for (const p of pts) if (Math.abs(x(p.t) - cx) < Math.abs(x(best.t) - cx)) best = p;
    const px = x(best.t);
    cross.setAttribute('x1', px); cross.setAttribute('x2', px); cross.setAttribute('visibility', 'visible');
    tip.innerHTML = `<span>${new Date(best.t * 1000).toLocaleString('pl-PL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })}${best.live ? ' · teraz' : ''}</span><br>` +
      `<b>${num(best.total, 0)} CSPR</b>${best.usd ? ` <span>≈ ${num(best.total * best.usd, 0)} $</span>` : ''}<br>` +
      `<span>luzem ${num(best.native, 0)} · Delta ${num(best.delta, 0)} · sCSPR ${num(best.scspr, 0)}${best.unstaking ? ` · unstake ${num(best.unstaking, 0)}` : ''}</span>`;
    tip.hidden = false;
    const left = (px / W) * r.width, tw = tip.offsetWidth;
    tip.style.left = `${Math.max(0, Math.min(r.width - tw, left - tw / 2))}px`;
    tip.style.top = `${Math.max(0, (y(best.total) / H) * r.height - tip.offsetHeight - 10)}px`;
  };
  const hide = () => { cross.setAttribute('visibility', 'hidden'); tip.hidden = true; };
  chart.addEventListener('pointermove', show); chart.addEventListener('pointerdown', show); chart.addEventListener('pointerleave', hide);
}

let assetsW = 0;
window.addEventListener('resize', () => { const w = $('assets').clientWidth; if (assetsData && Math.abs(w - assetsW) > 20) { assetsW = w; drawAssets(); } });
for (const b of document.querySelectorAll('#assets-range button')) b.onclick = () => {
  assetsRange = b.dataset.r;
  for (const o of document.querySelectorAll('#assets-range button')) o.setAttribute('aria-pressed', String(o === b));
  loadAssets(true);
};

// ---------- nginx traffic (GET /api/traffic?range=day|week|month) ----------
let trafficRange = 'day', trafficData = null, trafficAt = 0, trafficW = 0;
const bytes = (b) => (b >= 1e9 ? `${num(b / 1e9, 1)} GB` : b >= 1e6 ? `${num(b / 1e6, 1)} MB` : `${num(b / 1e3, 0)} kB`);
const BUCKET_NAME = { 300: '5 min', 3600: 'godz.', 14400: '4 h' };

async function loadTraffic(force) {
  if (!force && Date.now() - trafficAt < 60e3) return;
  const r = trafficRange;
  try {
    const d = await (await fetch(`/api/traffic?range=${r}`, { cache: 'no-store' })).json();
    if (r !== trafficRange) return;
    trafficData = d; trafficAt = Date.now(); drawTraffic();
  } catch (e) { $('traffic-chart').innerHTML = `<p class="mute">Błąd wykresu: ${esc(e.message)}</p>`; }
}

function drawTraffic() {
  // The bucket still being filled is left off the chart (it would read as a sudden drop); the totals include it.
  const d = trafficData, pts = (d.points || []).filter((p) => p.t + d.bucket <= d.now), tot = d.totals || {}, src = d.sources || [];
  const broken = src.filter((s) => !s.ok), stale = !d.t || Date.now() / 1000 - d.t > 600;
  const all = d.points || [], hours = (d.now - Math.max(d.start, all.length ? all[0].t : d.now)) / 3600;
  pill('traffic-pill', !d.t || stale ? 'bad' : broken.length ? 'warn' : 'ok',
    !d.t ? 'brak danych' : stale ? 'nieaktualne' : broken.length ? `${broken.length} log(i) bez dostępu` : `${num(tot.req / Math.max(hours, 1), 0)} żądań/h`);
  const auto = tot.bots + tot.scan;
  let h = !d.t ? '<p class="mute">Kolektor jeszcze nic nie zapisał (pm2 panel-hoststat, plik data/traffic.json).</p>'
    : `<div class="big">${num(tot.req, 0)} <small>żądań · ${RANGE_NAME[d.range]}</small></div>` +
      `<div class="lead">${tot.req ? num((auto / tot.req) * 100, 0) : 0}% boty i skanery · transfer ${bytes(tot.bytes)} · dane ${ago(d.t)}</div>` +
      kv('Odpowiedzi', `${num(tot.s2, 0)} / ${num(tot.s3, 0)} / ${num(tot.s4, 0)} / <b class="${tot.s5 ? 'neg' : ''}">${num(tot.s5, 0)}</b>`, '2xx / 3xx / 4xx / 5xx') +
      kv('Skanery', num(tot.scan, 0), 'błąd 4xx na ścieżkach typu /.env, wp-login, .php');
  for (const b of broken) h += `<div class="banner">${esc(b.path)}: ${esc(b.error)}${/uprawnie/.test(b.error) && !/grupy:[^;]*\badm\b/.test(b.error) ? '. Raz na serwerze: <code>sudo usermod -aG adm kuba</code>, potem <code>pm2 save && pm2 update</code> (demon pm2 musi wstać na nowo, żeby dostał grupę).' : ''}</div>`;
  $('traffic-body').innerHTML = h;

  const box = $('traffic-chart');
  if (pts.length < 2) { box.innerHTML = '<p class="mute">Za mało danych w tym zakresie.</p>'; $('traffic-more').innerHTML = ''; return; }
  const W = Math.max(280, Math.round(box.clientWidth || 600)), H = 170, L = 40, R = 6, T = 8, B = 20;
  trafficW = W;
  const hi = Math.max(...pts.map((p) => p.req)) * 1.08 || 1;
  const x = (t) => L + ((t + d.bucket / 2 - d.start) / (d.now - d.start)) * (W - L - R);
  const y = (v) => T + (1 - v / hi) * (H - T - B);
  const line = (f) => pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(f(p)).toFixed(1)}`).join('');
  const area = (f) => `${line(f)}L${x(pts[pts.length - 1].t).toFixed(1)},${H - B}L${x(pts[0].t).toFixed(1)},${H - B}Z`;
  const yt = [0.25, 0.5, 0.75, 1].map((f) => (hi / 1.08) * f);
  const xt = [0, 1, 2, 3].map((i) => d.start + ((d.now - d.start) * (i + 0.5)) / 4);
  box.innerHTML = `<div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Żądania na ${BUCKET_NAME[d.bucket] || 'przedział'}, ${RANGE_NAME[d.range]}">` +
    yt.map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${num(v, 0)}</text>`).join('') +
    xt.map((t) => `<text class="axis" x="${x(t)}" y="${H - 4}" text-anchor="middle">${fmtT(t, d.range)}</text>`).join('') +
    `<path class="area" d="${area((p) => p.req)}"/><path class="area auto" d="${area((p) => p.bots + p.scan)}"/>` +
    `<path class="line" d="${line((p) => p.req)}"/><path class="line err" d="${line((p) => p.s5)}"/>` +
    `<line class="cross" id="tr-x" y1="${T}" y2="${H - B}" visibility="hidden"/></svg><span class="tip" id="tr-tip" hidden></span></div>` +
    `<div class="legend"><span><i style="background:var(--acc)"></i>wszystkie</span><span><i style="background:var(--mute)"></i>boty i skanery</span>` +
    `<span><i style="background:var(--bad)"></i>błędy 5xx</span><span>na ${BUCKET_NAME[d.bucket] || 'przedział'}</span></div>`;
  const chart = box.querySelector('.chart'), svg = chart.querySelector('svg'), cross = $('tr-x'), tip = $('tr-tip');
  const show = (ev) => {
    const r = svg.getBoundingClientRect(), cx = ((ev.clientX - r.left) / r.width) * W;
    let best = pts[0];
    for (const p of pts) if (Math.abs(x(p.t) - cx) < Math.abs(x(best.t) - cx)) best = p;
    const px = x(best.t);
    cross.setAttribute('x1', px); cross.setAttribute('x2', px); cross.setAttribute('visibility', 'visible');
    tip.innerHTML = `<span>${new Date(best.t * 1000).toLocaleString('pl-PL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })} · ${BUCKET_NAME[d.bucket] || ''}</span><br>` +
      `<b>${num(best.req, 0)} żądań</b> <span>· ${num(best.uniq, 0)} adresów</span><br>` +
      `<span>boty ${num(best.bots, 0)} · skanery ${num(best.scan, 0)} · 4xx ${num(best.s4, 0)} · 5xx ${num(best.s5, 0)} · ${bytes(best.bytes)}</span>`;
    tip.hidden = false;
    const left = (px / W) * r.width, tw = tip.offsetWidth;
    tip.style.left = `${Math.max(0, Math.min(r.width - tw, left - tw / 2))}px`;
    tip.style.top = `${Math.max(0, (y(best.req) / H) * r.height - tip.offsetHeight - 10)}px`;
  };
  const hide = () => { cross.setAttribute('visibility', 'hidden'); tip.hidden = true; };
  chart.addEventListener('pointermove', show); chart.addEventListener('pointerdown', show); chart.addEventListener('pointerleave', hide);

  const top = d.top || {};
  const site = (k) => (k === 'nginx' ? 'wspólny log nginxa (bez nazwy strony)' : k);
  const rows = (list, f = (k) => k) => `<table>${list.map(([k, n]) => `<tr><td style="max-width:240px;overflow:hidden;text-overflow:ellipsis">${esc(f(k))}</td><td>${num(n, 0)}</td></tr>`).join('')}</table>`;
  let m = '';
  if (d.sites.length) m += `<div class="sub">Strony · ${RANGE_NAME[d.range]}</div>${rows(d.sites.slice(0, 8), site)}`;
  if ((top.paths || []).length) m += `<details><summary>Najczęstsze ścieżki · 24 h</summary>${rows(top.paths)}</details>`;
  if ((top.scan_paths || []).length) m += `<details><summary>Czego szukają skanery · 24 h</summary>${rows(top.scan_paths)}</details>`;
  m += `<details><summary>Źródła (${src.length})</summary><div class="list">${src.map((s) => `<div>${dot(s.ok ? 'ok' : 'bad')}${esc(s.path)} <span class="mute">→ ${esc(site(s.site))}${s.ok ? '' : ' · ' + esc(s.error)}</span></div>`).join('')}` +
    `${d.bad_lines ? `<div class="mute">Linie w nieznanym formacie: ${num(d.bad_lines, 0)}</div>` : ''}` +
    `${d.own_checks ? `<div class="mute">Pominięte własne sprawdzenia stron (hoststat, co minutę): ${num(d.own_checks, 0)}</div>` : ''}</div></details>`;
  $('traffic-more').innerHTML = m;
}

window.addEventListener('resize', () => { const w = $('traffic-chart').clientWidth; if (trafficData && Math.abs(w - trafficW) > 20) drawTraffic(); });
for (const b of document.querySelectorAll('#traffic-range button')) b.onclick = () => {
  trafficRange = b.dataset.r;
  for (const o of document.querySelectorAll('#traffic-range button')) o.setAttribute('aria-pressed', String(o === b));
  loadTraffic(true);
};

async function load() {
  try {
    const s = await (await fetch('/api/state', { cache: 'no-store' })).json();
    account(s.account); bot(s.bot, s.host); cmds(s.commands); scspr(s.scspr); watch(s.watch); flop(s.watch); host(s.host, s.now); claude(s.host.claude); notify(s);
    loadAssets(); loadTraffic();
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
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => {});
  // A notification was clicked: reload with fresh data, scrolled to its card.
  navigator.serviceWorker.addEventListener('message', (m) => {
    if (m.data && m.data.type === 'open') { history.replaceState(null, '', m.data.url); location.reload(); }
  });
}
currentId().then((id) => { myId = id; load(); });
setInterval(load, 30000);
if (/iPhone|iPad/.test(navigator.userAgent) && !standalone())
  $('notify-hint').textContent = 'Na iPhonie powiadomienia działają tylko w aplikacji: Udostępnij → Do ekranu początkowego, potem otwórz z ikony.';
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
