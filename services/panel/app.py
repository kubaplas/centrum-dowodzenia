"""Command panel: read-only view of the bot, watcher, FLOP and server services, plus Web Push alerts.

Reads (read-only mount): /data/logs/bot.jsonl, /data/logs/watch.jsonl, /data/state.json, /data/flop_state.json,
/data/host.json (written by hoststat.py on the host). Writes only /state (VAPID key, push subscriptions, offsets).
Has no key, no Docker or pm2 socket, and sends no transactions. Listens on 127.0.0.1 via compose;
reachable from devices through `tailscale serve`.

Commands: a closed list (COMMANDS). A request must be confirmed by a second POST within CONFIRM_S, then it is dropped
into /state/cmd/ and executed by hoststat.py on the host, which also writes /data/logs/commands.jsonl.
The panel itself still runs nothing and sends no transactions.
"""
import calendar, hashlib, json, os, re, threading, time, traceback
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

DATA = os.environ.get('PANEL_DATA', '/data')
STATE = os.environ.get('PANEL_STATE', '/state')
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
PUBLIC_URL = os.environ.get('PANEL_PUBLIC_URL', 'https://localhost')
PORT = int(os.environ.get('PANEL_PORT', '8080'))
BOT_LOG = f'{DATA}/logs/bot.jsonl'
WATCH_LOG = f'{DATA}/logs/watch.jsonl'
SCSPR_LOG = f'{DATA}/logs/scspr.jsonl'
FLOP_LOG = f'{DATA}/logs/flop.jsonl'
XARB_LOG = f'{DATA}/logs/xarb.jsonl'
HOST = f'{DATA}/host.json'
TRAFFIC = f'{DATA}/traffic.json'   # nginx traffic aggregates, written by hoststat.py (traffic.py)
CMD_LOG = f'{DATA}/logs/commands.jsonl'
DEPLOY_LOG = f'{DATA}/logs/deploy.jsonl'
DEPLOY_PANEL_LOG = f'{DATA}/logs/deploy-panel.jsonl'   # panel-deployer (this repo) writes it there
CONTROL = f'{DATA}/control.json'
CMD_DIR = f'{STATE}/cmd'

# The closed list of panel commands: names, titles and warnings. hoststat.py reads the same file and runs only these
# names (each needs a function there). Only these names are ever queued.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'commands.json'), encoding='utf-8') as _f:
    COMMANDS = json.load(_f)
CONFIRM_S = 60
_pending = {}   # id -> {'cmd', 't', 'device'}; in memory, so a panel restart cancels unconfirmed requests

# Bot events that deserve a push. *-failed and *-done are matched by suffix.
BOT_PUSH = {'error', 'stuck', 'entry-blocked', 'exit-blocked', 'refuel-blocked', 'approve-blocked', 'approve-done', 'decision-skipped', 'start'}
COOLDOWN_S = 3600          # same alert key at most once an hour
BOT_STALE_S = 45 * 60      # no tick for this long -> bot looks dead
HOST_STALE_S = 5 * 60
SCSPR_STALE_S = 25 * 60    # the sCSPR bot logs a tick every 10 min

os.makedirs(STATE, exist_ok=True)
os.makedirs(CMD_DIR, exist_ok=True)

# ---------- helpers ----------
def read_json(path, default=None):
    try:
        with open(path) as f: return json.load(f)
    except (OSError, ValueError):
        return default

def write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f: json.dump(obj, f)
    os.replace(tmp, path)

def tail_jsonl(path, n=400):
    """Last n parsed lines of a JSONL file (reads only the end of the file)."""
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 400_000))
            lines = f.read().decode('utf-8', 'replace').splitlines()[-n:]
    except OSError:
        return []
    out = []
    for l in lines:
        try: out.append(json.loads(l))
        except ValueError: pass
    return out

def ts(s):
    """ISO time from the logs -> unix seconds."""
    try: return calendar.timegm(time.strptime(s[:19], '%Y-%m-%dT%H:%M:%S'))
    except Exception: return 0

# ---------- push ----------
_lock = threading.Lock()

def vapid():
    from py_vapid import Vapid01
    from cryptography.hazmat.primitives import serialization
    import base64
    path = f'{STATE}/vapid.pem'
    if not os.path.exists(path):
        v = Vapid01(); v.generate_keys(); v.save_key(path)
    v = Vapid01.from_file(path)
    pub = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return path, base64.urlsafe_b64encode(pub).decode().rstrip('=')

def subs():
    return read_json(f'{STATE}/subs.json', [])

def sub_id(endpoint):
    """Short public id of a subscription; the endpoint itself (a push capability URL) never leaves the server."""
    return hashlib.sha256(endpoint.encode()).hexdigest()[:12]

def push(title, body, key=None, url='/'):
    """Send a Web Push to every subscribed device. Dead subscriptions are dropped."""
    from pywebpush import webpush, WebPushException
    with _lock:
        sent = read_json(f'{STATE}/sent.json', {})
        if key and time.time() - sent.get(key, 0) < COOLDOWN_S: return 0
        path, _ = vapid(); keep = []; n = 0
        for s in subs():
            try:
                webpush(s, json.dumps({'title': title, 'body': body[:300], 'url': url}), vapid_private_key=path,
                        vapid_claims={'sub': PUBLIC_URL}, ttl=6 * 3600)
                keep.append(s); n += 1
            except WebPushException as e:
                code = getattr(e.response, 'status_code', None)
                if code not in (404, 410): keep.append(s)
                print('push error', code, str(e)[:200], flush=True)
            except Exception as e:
                keep.append(s); print('push error', e, flush=True)
        write_json(f'{STATE}/subs.json', keep)
        if key: sent[key] = time.time(); write_json(f'{STATE}/sent.json', sent)
        hist = read_json(f'{STATE}/pushes.json', [])
        hist = (hist + [{'t': int(time.time()), 'title': title, 'body': body[:300], 'devices': n}])[-50:]
        write_json(f'{STATE}/pushes.json', hist)
        return n

def short(d, skip=('t', 'event', 'what', 'hash', 'account')):
    return ', '.join(f'{k}={round(v, 2) if isinstance(v, float) else v}' for k, v in d.items() if k not in skip)[:280]

# ---------- notification texts ----------
# Titles say what happened and the result; bodies give the few numbers that matter, in Polish formatting.
def pl(v, d=2):
    """1234.5 -> '1 234,50'."""
    try: return f'{float(v):,.{d}f}'.replace(',', '\u00a0').replace('.', ',')
    except (TypeError, ValueError): return '?'
def spl(v, d=2):
    v = float(v or 0); return ('+' if v > 0 else '−' if v < 0 else '') + pl(abs(v), d)
def local_time(iso):
    """UTC ISO -> 'dd.mm hh:mm' in Polish time (CET/CEST by the EU rule, no tzdata in the image)."""
    try: t = datetime.fromisoformat(iso.replace('Z', '+00:00'))
    except (AttributeError, ValueError): return iso
    y = t.year
    last_sun = lambda m: max(datetime(y, m, d, 1, tzinfo=timezone.utc) for d in range(25, 32) if datetime(y, m, d).weekday() == 6)
    off = 2 if last_sun(3) <= t < last_sun(10) else 1
    return (t + timedelta(hours=off)).strftime('%d.%m %H:%M')

SIDE = {'long': 'long', 'short': 'short', 'buy': 'kupno', 'sell': 'sprzedaż'}
EXIT_WHY = {'nothing-left': 'przewaga wykorzystana', 'next-step-adverse': 'następny odczyt wyroczni byłby niekorzystny',
            'feed-unhealthy': 'wyrocznia niezdrowa', 'feed-invalid-cannot-withdraw': 'wyrocznia bez ceny'}
BOT_PROBLEM = {
    'approve-done': lambda e: ('Bot CD: odnowione pozwolenie na WCSPR',
                               (f"Pozwolenie rynku Delty spadło do {pl(e.get('allowance'))} WCSPR (saldo {pl(e.get('wcspr'))}); bot ustawił je na maksimum. "
                                if e.get('reason') else 'Ustawione ręcznie na maksimum. ') + f"Gaz {pl(e.get('gas'))} CSPR."),
    'approve-blocked': lambda e: ('Bot CD: nie może odnowić pozwolenia', f"Za mało CSPR na gaz ({pl(e.get('native'))})."),
    'error': lambda e: ('Bot CD: błąd', f"{e.get('where', '')}: {e.get('message', '')}"),
    'stuck': lambda e: ('Bot CD: nie może wyjść z pozycji', 'Wyrocznia Styks nie podaje ceny, Delta blokuje wypłaty. Pozycja czeka na powrót wyroczni.'),
    'entry-blocked': lambda e: ('Bot CD: wejście zablokowane', f"Chciał wejść {e.get('side')}, ale: {e.get('reason')}."),
    'exit-blocked': lambda e: ('Bot CD: brak gazu na wyjście', f"Na koncie {pl(e.get('native'))} CSPR. Dolej CSPR, inaczej pozycja nie wyjdzie."),
    'refuel-blocked': lambda e: ('Bot CD: nie może dolać gazu', f"Na koncie {pl(e.get('native'))} CSPR."),
    'decision-skipped': lambda e: ('Bot CD: pominięta decyzja', f"Pętla obudziła się {pl(e.get('lateS'), 0)} s za późno; to okno odpuszczone."),
    'start': lambda e: ('Bot CD uruchomiony', 'Kontener bot wystartował (restart albo wdrożenie).'),
}
LIMITS = {'max-tx-per-day': 'osiągnięty dzienny limit transakcji', 'max-failed-per-day': 'za dużo nieudanych transakcji dziś',
          'max-gas-per-day': 'osiągnięty dzienny limit gazu',
          'max-loss-per-day': 'dzienna strata (gaz nieudanych + transakcje na minusie) przekroczyła limit'}

def bot_text(e, mem):
    ev = e.get('event', '')
    if ev == 'enter-done':
        mem['bot_enter'] = e
        tw, est = e.get('twap'), e.get('est')
        move = f"Wyrocznia {pl(tw / 1e5, 5)} $ → prognoza {pl(est / 1e5, 5)} $ ({spl((est / tw - 1) * 100, 1)}%). " if tw and est else ''
        return (f"Bot CD: wejście {SIDE.get(e.get('side'), e.get('side'))}",
                f"Stawka {pl(e.get('stake'))} WCSPR, przewaga ~{pl((e.get('edge') or 0) * 100, 1)}%. {move}Gaz {pl(e.get('gas'))} CSPR.")
    if ev == 'exit-done':
        # Only an entry that no earlier exit closed: a position opened outside the bot has no stake of its own.
        ent = mem.pop('bot_enter', None)
        if ent is None:
            last = next((x for x in reversed(read_jsonl_events(BOT_LOG, BOT_TX))
                         if x.get('t', '') < e.get('t', '') and x.get('event') in ('enter-done', 'exit-done') and not x.get('error')), None)
            ent = last if last and last.get('event') == 'enter-done' else None
        stake = (ent or {}).get('stake')
        res = (e.get('value') or 0) - stake if stake else None
        title = f"Bot CD: wyjście z {e.get('side')}" + (f", {spl(res)} WCSPR" if res is not None else '')
        return (title, f"Wartość {pl(e.get('value'))} WCSPR" + (f" przy stawce {pl(stake)}" if stake else '') +
                f". Powód: {EXIT_WHY.get(e.get('reason'), e.get('reason'))}. Gaz {pl(e.get('gas'))} CSPR (wynik to wycena bota, przed gazem).")
    if ev.endswith('-failed'):
        return (f"Bot CD: NIEUDANE {ev[:-7]}", f"{e.get('error') or e.get('reason') or ''} Gaz {pl(e.get('gas'))} CSPR.")
    if ev in BOT_PROBLEM: return BOT_PROBLEM[ev](e)
    return None

def scspr_text(e, mem):
    ev = e.get('event', '')
    if ev in ('trade-done', 'paper-trade'):
        sim = ' (symulacja)' if ev == 'paper-trade' else ''
        gain = e.get('realized', e.get('profit'))
        price, rate = e.get('price') or 0, e.get('rate') or 0
        gap = (price / rate - 1) * 100 if rate else 0
        if e.get('side') == 'buy':
            what = f"Kupił {pl(e.get('expectOut'))} sCSPR za {pl(e.get('cspr'))} CSPR"
        else:
            what = f"Sprzedał {pl(e.get('scspr'))} sCSPR za {pl(e.get('expectOut'))} CSPR"
        return (f"sCSPR: {SIDE.get(e.get('side'))}{sim}, zysk ~{pl(gain, 0)} CSPR",
                f"{what}. Cena w puli {pl(price, 4)}, kurs stakingu {pl(rate, 4)} ({spl(gap)}%)." + (f" Gaz {pl(e.get('gas'))} CSPR." if e.get('gas') else ''))
    if ev == 'trade-failed':
        return ('sCSPR: ' + ('nieudane kupno' if e.get('side') == 'buy' else 'nieudana sprzedaż'),
                f"Pula zmieniła się przed wykonaniem (zwykle ktoś był szybszy). Strata tylko gaz {pl(e.get('gas'))} CSPR. {e.get('error') or ''}".strip())
    if ev in ('stake-done', 'paper-stake') and e.get('purpose') == 'sell':
        sim = ' (symulacja)' if ev == 'paper-stake' else ''
        return (f"sCSPR: stake pod sprzedaż{sim}, zysk ~{pl(e.get('profit'), 0)} CSPR",
                f"Stake {pl(e.get('cspr'), 0)} CSPR → ~{pl(e.get('expectSCSPR', e.get('expectScspr')))} sCSPR, zaraz sprzedaż do puli za ~{pl(e.get('saleOut'))} CSPR "
                f"(cena {pl(e.get('price'), 4)}, kurs {pl(e.get('rate'), 4)})." + (f" Gaz {pl(e.get('gas'))} CSPR." if e.get('gas') else ''))
    if ev == 'stake-failed':
        return ('sCSPR: NIEUDANY stake', f"{e.get('error') or ''} Gaz {pl(e.get('gas'))} CSPR.")
    if ev == 'unstake-done':
        return (f"sCSPR: unstake {pl(e.get('scspr'), 0)} sCSPR",
                f"~{pl(e.get('expectCspr'))} CSPR wróci ok. {local_time((datetime.now(timezone.utc) + timedelta(hours=(e.get('claimH') or 16) + 0.1)).isoformat())} "
                f"na kolejne kupna. Gaz {pl(e.get('gas'))} CSPR.")
    if ev == 'claim-done':
        return (f"sCSPR: odebrano {pl(e.get('received'))} CSPR", f"Wypłata z unstake (oczekiwano ~{pl(e.get('expectCspr'))}). Gaz {pl(e.get('gas'))} CSPR. Bot może znowu kupować.")
    if ev in ('unstake-failed', 'claim-failed'):
        return (f"sCSPR: {ev[:-7]} NIEUDANY", f"{e.get('error') or ''} Gaz {pl(e.get('gas'))} CSPR. Bot spróbuje ponownie za 30 min.")
    if ev == 'limit-reached':
        return ('sCSPR: bot wstrzymany do północy UTC', f"{LIMITS.get(e.get('limit'), e.get('limit'))}: {e.get('txs')} transakcji, {e.get('failed')} nieudanych, gaz {pl(e.get('gas'))} CSPR.")
    if ev == 'error':
        # Single RPC timeouts are normal; tell only when they repeat (3 within 15 min).
        errs = [t for t in mem.get('scspr_errs', []) if time.time() - t < 900] + [time.time()]
        mem['scspr_errs'] = errs
        if len(errs) == 3: return ('sCSPR: powtarzające się błędy', f"3 błędy w 15 min, ostatni: {e.get('message', '')}")
    return None

def xarb_text(e):
    """Cross-venue arbitrage bot (services/delta-bot/xarb)."""
    ev = e.get('event', '')
    if ev == 'opportunity':
        how = f"ręcznie ({e['manual']})" if e.get('manual') else 'bot wykona sam (jeśli tryb LIVE)'
        return (f"Arbitraż: ~{pl(e.get('net'), 0)} CSPR netto", f"{e.get('path')}. Wejście {pl(e.get('size'), 0)} CSPR, gaz {pl(e.get('gas'), 0)}. {how}.")
    if ev == 'paper-cycle':
        return (f"Arbitraż (symulacja): ~{pl(e.get('expect_net'), 0)} CSPR", f"{e.get('path')}, wejście {pl(e.get('size'), 0)} CSPR. Tryb dry-run, nic nie wysłano.")
    if ev == 'cycle-done':
        return (f"Arbitraż: {spl(e.get('realized'))} CSPR", f"{e.get('path')}, wejście {pl(e.get('size'), 0)} CSPR, oczekiwano {spl(e.get('expect_net'))}, gaz {pl(e.get('gas_paid'))}.")
    if ev == 'cycle-failed':
        return ('Arbitraż: nieudany', f"{e.get('path')}: pierwsza transakcja odrzucona (ktoś był szybszy). Strata tylko gaz {pl(e.get('gas_paid'))} CSPR.")
    if ev == 'halted':
        return ('Arbitraż: ZATRZYMANY', f"{e.get('reason')}. Bot trzyma token i nic nie robi do `xarb resume` — trzeba zdecydować ręcznie.")
    if ev == 'limit-reached':
        return ('Arbitraż: limit dzienny', f"{LIMITS.get(e.get('limit'), e.get('limit'))}: {e.get('txs')} transakcji, {e.get('failed')} nieudanych, gaz {pl(e.get('gas'))} CSPR.")
    if ev == 'error':
        return ('Arbitraż: powtarzające się błędy', f"{e.get('streak')} przebiegów z rzędu: {str(e.get('message'))[:200]}")
    return None

def watch_text(e):
    w = e.get('what', '')
    if w == 'xdex':
        return ('Okazja: Friendly Market ↔ CasperSwap', f"Pętla między giełdami daje ~{pl(e.get('net'), 0)} CSPR netto. Ręcznie: tools/casper-dex (transakcje za zgodą).")
    if w.startswith('delta_'):
        side = w.split('_')[1].upper()
        return (f'Okazja: pula CD_{side} na cspr.trade', f"Odbiega od wyceny Delty o {pl(e.get('dev_pct'))}%: ~{pl(e.get('net'), 0)} CSPR netto przy {pl(e.get('size'), 0)}.")
    if w == 'flop_status':
        return ('FLOP: zmiana statusu testnetu', f"Było: {e.get('was') or '?'}. Jest: {e.get('status')}.")
    if w == 'flop_release':
        return ('FLOP: wydania z ostatniej doby' if e.get('digest') else 'FLOP: nowe wydanie', 'Tagi: ' + ', '.join(e.get('tags') or []))
    return (f'Obserwator: {w}', short(e))

def flop_text(e):
    ev = e.get('event')
    if ev == 'faucet-granted': return ('FLOP: faucet wypłacił', 'Agent dostał testowe FLOP (prośba ' + str(e.get('nonce')) + ').')
    if ev == 'faucet-refused':
        why = ': '.join(str(x) for x in (e.get('code'), e.get('message')) if x) or 'bez treści; agent sprawdzi saldo przy następnej próbie'
        return ('FLOP: faucet odmówił', why[:200])
    if ev == 'balance' and (e.get('free') or 0) > (e.get('was') or 0):
        return ('FLOP: wpłynęło na portfel agenta', f"Saldo {pl(e.get('free'), 4)} FLOP (było {pl(e.get('was'), 4)}).")
    if ev == 'path-open':
        what = {'gateway_enrollment': 'brama wydaje klucze dla portfeli', 'offer_index': 'jest publiczna lista ofert minerów'}.get(e.get('path'), e.get('path'))
        return ('FLOP: można płacić za inferencję', f'Na testnecie {what}. Pora dopisać wydawanie (za zgodą).')
    if ev == 'error': return ('FLOP agent: błąd', f"Od {e.get('ticks', '?')} prób z rzędu ({e.get('where')}): " + str(e.get('detail'))[-160:])
    return None

# ---------- alert loop ----------
def new_lines(path, name, offsets):
    """Lines appended since the last call. The first call starts at the end (no backlog spam)."""
    try: size = os.path.getsize(path)
    except OSError: return []
    pos = offsets.get(name)
    if pos is None or pos > size: offsets[name] = size; return []
    with open(path, 'rb') as f:
        f.seek(pos); chunk = f.read()
    end = chunk.rfind(b'\n') + 1
    offsets[name] = pos + end
    out = []
    for l in chunk[:end].decode('utf-8', 'replace').splitlines():
        try: out.append(json.loads(l))
        except ValueError: pass
    return out

def deploy_text(e):
    """services/deployer: one push per finished, failed or long-waiting deploy."""
    ev, to = e.get('event'), (e.get('to') or '')[:8]
    if ev == 'deploy-done':
        what = ', '.join(e.get('recreated') or []) or 'bez zmian w kontenerach'
        wait = f"; czeka: {', '.join(e['pending'])}" if e.get('pending') else ''
        return f'Wdrożono {to}', f"{e.get('subject', '')} — {what}{wait}"
    if ev == 'deploy-failed':
        return f'Wdrożenie {to} NIEUDANE', f"{e.get('reason', '')}: {str(e.get('detail', ''))[-220:]}"
    if ev == 'service-deployed':
        return f"Wdrożono {e.get('service')} ({to})", f"po {e.get('waited_min', 0)} min czekania"
    if ev == 'deploy-waiting':
        return f"{e.get('service')} czeka na wdrożenie", f"{e.get('reason', '')} od {e.get('waited_min', 0)} min"
    return None

def check_alerts(mem):
    off = read_json(f'{STATE}/offsets.json', {})
    for e in new_lines(WATCH_LOG, 'watch', off):
        if e.get('event') == 'alert':
            m = watch_text(e)
            if m: push(*m, url='/#watch')
        elif e.get('event') == 'error':
            push('Obserwator: błąd', (e.get('trace', '').strip().splitlines() or [''])[-1][-200:], key='watch-error', url='/#watch')
    for e in new_lines(BOT_LOG, 'bot', off):
        ev = e.get('event', '')
        if ev in ('enter-done', 'exit-done') or ev.endswith('-failed') or ev in BOT_PUSH:
            m = bot_text(e, mem)
            if m: push(*m, key='bot-start' if ev == 'start' else None, url='/#bot')
    for e in new_lines(SCSPR_LOG, 'scspr', off):
        ev = e.get('event', '')
        m = scspr_text(e, mem)
        if m: push(*m, key={'paper-trade': 'scspr-paper', 'limit-reached': 'scspr-limit', 'error': 'scspr-error'}.get(ev), url='/#scspr')
    for e in new_lines(XARB_LOG, 'xarb', off):
        m = xarb_text(e)
        if m: push(*m, key={'paper-cycle': 'xarb-paper', 'error': 'xarb-error'}.get(e.get('event')), url='/#watch')
    for e in new_lines(FLOP_LOG, 'flop', off):
        m = flop_text(e)
        if m: push(*m, key='flop-error' if e.get('event') == 'error' else None, url='/#flop')
    for path, name, who in ((DEPLOY_LOG, 'deploy', ''), (DEPLOY_PANEL_LOG, 'deploy-panel', 'Panel: ')):
        for e in new_lines(path, name, off):
            m = deploy_text(e)
            if m: push(who + m[0], m[1], key=f'{name}-waiting' if e.get('event') == 'deploy-waiting' else None, url='/')
    for e in new_lines(CMD_LOG, 'commands', off):
        if e.get('event') == 'command':
            title = COMMANDS.get(e.get('cmd'), {}).get('title', e.get('cmd'))
            push(f"Komenda: {title}", ('wykonana. ' if e.get('ok') else 'NIEUDANA. ') + str(e.get('output', ''))[-200:], url='/#bot')
    write_json(f'{STATE}/offsets.json', off)

    now = time.time()
    host = read_json(HOST)
    problems = {}
    # host.json changes once a minute and this loop runs every 30 s: a key from it counts once per new sample, or one
    # bad reading (a pm2 process caught mid-restart) would pass the two-check rule by itself.
    host_t = (host or {}).get('t')
    fresh = host_t != mem.get('host_t')
    mem['host_t'] = host_t
    host_keys = set()
    if not host or now - host.get('t', 0) > HOST_STALE_S:
        problems['host-stale'] = 'Kolektor hoststat nie pisze danych (pm2: panel-hoststat).'
    else:
        problems.update(pm2_problems(host.get('pm2'), mem, now if fresh else None))
        for c in host.get('docker') or []:
            if isinstance(c, dict) and c.get('state') != 'running':
                problems[f"docker-{c['service']}"] = f"kontener {c['service']}: {c.get('status')}"
        for s in host.get('sites') or []:
            if s.get('code') is None or s['code'] >= 500:
                problems[f"site-{s['url']}"] = f"{s['url']}: {s.get('code') or s.get('error')}"
        sy = host.get('system', {})
        if sy.get('disk_used_pct', 0) > 90: problems['disk'] = f"dysk zajęty w {sy['disk_used_pct']}%"
        cl = host.get('claude') or {}
        m = re.search(r'Sign-in ends[^\n]*?(\d{4}-\d{2}-\d{2})', cl.get('auth') or '')
        if m and ts(m.group(1) + 'T00:00:00') - now < 3 * 86400:
            problems['claude-login'] = f'Logowanie Claude na serwerze wygasa {m.group(1)}.'
        host_keys = set(problems)
    ticks = [e for e in tail_jsonl(BOT_LOG, 200) if e.get('event') == 'tick']
    if ticks and now - ts(ticks[-1]['t']) > BOT_STALE_S:
        problems['bot-stale'] = f"Bot nie zapisał ticku od {ticks[-1]['t'][:16]}."
    xt = [e for e in tail_jsonl(XARB_LOG, 200) if e.get('event') == 'tick']
    if xt and now - ts(xt[-1]['t']) > 25 * 60:
        problems['xarb-stale'] = 'Bot arbitrażu (xarb) nie zapisał ticku od ' + xt[-1]['t'][:16] + '.'
    if last_of(SCSPR_LOG, SCSPR_RARE).get('start'):
        sticks = [e for e in tail_jsonl(SCSPR_LOG, 300) if e.get('event') == 'tick']
        if not sticks or now - ts(sticks[-1]['t']) > SCSPR_STALE_S:
            problems['scspr-stale'] = 'Bot sCSPR nie zapisał ticku od ' + (sticks[-1]['t'][:16] if sticks else 'dawna') + '.'
    # Two consecutive checks before alerting, and a recovery notice when it clears. The recovery goes out only if the
    # problem push did, and under its own hourly key, so a service that flaps cannot send a pair every few minutes.
    seen = mem.setdefault('seen', {})
    told = mem.setdefault('told', set())
    for k, msg in problems.items():
        if k in host_keys and not fresh and k in seen: continue
        seen[k] = seen.get(k, 0) + 1
        mem.setdefault('msgs', {})[k] = msg
        if seen[k] == 2 and push('Problem na serwerze', msg, key='p-' + k, url='/#host'): told.add(k)
    for k in list(seen):
        if k not in problems:
            if k in told: push('Naprawione', f"{mem.get('msgs', {}).get(k, k)} — już działa.", key='ok-' + k, url='/#host')
            told.discard(k)
            del seen[k]

PM2_PASSING = {'launching', 'stopping', 'waiting restart'}   # a restart in progress, not a fault by itself
FLAP_WINDOW_S = 15 * 60
FLAP_RESTARTS = 3

def pm2_problems(rows, mem, now):
    """Problems from pm2 rows: a process that is down (errored, stopped; a cron job only when it failed), and one
    that keeps restarting (FLAP_RESTARTS restarts within FLAP_WINDOW_S), which pm2 shows as 'online' most of the time.
    `now` is None when the sample is one already seen: restart history is then left as it is."""
    out = {}
    hist = mem.setdefault('pm2_restarts', {})
    for p in rows if isinstance(rows, list) else []:
        if not isinstance(p, dict) or not p.get('name'): continue
        name, st = p['name'], p.get('status')
        if st == 'errored' or (p.get('cron') and st == 'stopped' and p.get('exit_code') not in (0, None)) or \
           (not p.get('cron') and st not in ('online', *PM2_PASSING)):
            out[f'pm2-{name}'] = f"{name}: {st} (exit {p.get('exit_code')})"
        h = hist.setdefault(name, [])
        if now is not None and isinstance(p.get('restarts'), int):
            h.append((now, p['restarts']))
            while len(h) > 1 and now - h[1][0] >= FLAP_WINDOW_S: h.pop(0)
        if len(h) > 1 and h[-1][1] - h[0][1] >= FLAP_RESTARTS:
            out[f'pm2-{name}-flap'] = (f"{name} restartuje się w kółko: {h[-1][1] - h[0][1]} restartów "
                                      f"w {round((h[-1][0] - h[0][0]) / 60)} min (exit {p.get('exit_code')}).")
    return out

def alert_loop():
    mem = {}
    while True:
        try: check_alerts(mem)
        except Exception: print(traceback.format_exc(), flush=True)
        time.sleep(30)

# ---------- state for the page ----------
_full = {}
_full_lock = threading.Lock()
def read_jsonl_events(path, events):
    """Every line of a JSONL file whose event is in `events`, over the whole history (totals and rare events like `start`
    must not fall out of a tail window). Cached per (path, events); only bytes appended since the last call are parsed,
    and a file that shrank (rotated or replaced) is read again from the start."""
    try: size = os.path.getsize(path)
    except OSError: return []
    key = (path, tuple(sorted(events)))
    with _full_lock:
        pos, out = _full.get(key, (0, []))
        if size < pos: pos, out = 0, []
        if size > pos:
            with open(path, 'rb') as f:
                f.seek(pos); chunk = f.read(size - pos)
            end = chunk.rfind(b'\n') + 1          # a half-written last line waits for the next call
            out = list(out)
            for line in chunk[:end].decode('utf-8', 'replace').splitlines():
                if '"event"' not in line: continue
                try: e = json.loads(line)
                except ValueError: continue
                if e.get('event') in events: out.append(e)
            pos += end
        _full[key] = (pos, out)
        return out

def last_of(path, events):
    """Last line of each listed event over the whole file: {event: line}."""
    last = {}
    for e in read_jsonl_events(path, events): last[e['event']] = e
    return last

SCSPR_RARE = {'start', 'paused', 'resumed', 'limit-reached'}

BOT_TX = {'enter-done', 'exit-done', 'wrap-done', 'approve-done', 'refuel-done', 'unwrap-done',
          'enter-failed', 'exit-failed', 'wrap-failed', 'approve-failed', 'refuel-failed', 'unwrap-failed'}
SCSPR_TX = {'trade-done', 'trade-failed', 'approve-done', 'approve-failed', 'stake-done', 'stake-failed',
            'test-sell-done', 'test-sell-failed', 'test-buy-done', 'test-buy-failed',
            'unstake-done', 'unstake-failed', 'claim-done', 'claim-failed', 'paper-trade'}

def bot_pnl(balances):
    """Delta bot since the start: WCSPR now minus the first stake, minus all gas paid. In a position the WCSPR sits in
    CD tokens, so only the estimate (sum of bot valuations at exit) is available."""
    ev = read_jsonl_events(BOT_LOG, BOT_TX)
    gas = sum(e.get('gas') or 0 for e in ev)
    enters = [e for e in ev if e['event'] == 'enter-done' and not e.get('error')]
    est, open_t, n = 0.0, None, 0
    for e in ev:
        if e['event'] == 'enter-done' and not e.get('error'): open_t = e
        elif e['event'] == 'exit-done' and open_t and not e.get('error'):
            est += (e.get('value') or 0) - open_t['stake']; open_t = None; n += 1
    base = enters[0]['stake'] if enters else None
    flat = balances and not balances.get('long') and not balances.get('short')
    actual = balances['wcspr'] - base if flat and base else None
    return {'trades': n, 'gas': gas, 'estimate': est, 'actual': actual, 'base': base,
            'net': (actual if actual is not None else est) - gas}

def scspr_pnl():
    ev = [e for e in read_jsonl_events(SCSPR_LOG, SCSPR_TX) if e['event'] != 'paper-trade']
    tr = [e for e in ev if e['event'] in ('trade-done', 'trade-failed')]
    def realized(e):
        if 'realized' in e: return e['realized']
        # Older lines: profit was planned with the default gas limit (sell 15, buy 20); swap in the gas actually paid.
        if e['event'] != 'trade-done': return -(e.get('gas') or 0)
        return (e.get('profit') or 0) + (15 if e.get('side') == 'sell' else 20) - (e.get('gas') or 0)
    trading = sum(realized(e) for e in tr)
    rot = {'unstake-done', 'unstake-failed', 'claim-done', 'claim-failed'}
    rotation = sum(e.get('gas') or 0 for e in ev if e['event'] in rot)
    setup = sum(e.get('gas') or 0 for e in ev if e not in tr and e['event'] not in rot)
    trading -= rotation
    return {'rotation': rotation,'trades': sum(1 for e in tr if e['event'] == 'trade-done'), 'failed': sum(1 for e in tr if e['event'] == 'trade-failed'),
            'trading': trading, 'setup': setup, 'net': trading - setup}

def bot_view():
    ev = tail_jsonl(BOT_LOG, 3000)
    last = {}
    for e in ev: last[e.get('event')] = e
    hbs = [e for e in ev if e.get('event') == 'heartbeat' and 'miss' in e]
    trades, open_t = [], None
    for e in read_jsonl_events(BOT_LOG, BOT_TX):
        if e.get('event') == 'enter-done' and not e.get('error'): open_t = {'side': e['side'], 'in_t': e['t'], 'stake': e['stake'], 'gas': e.get('gas', 0)}
        elif e.get('event') == 'exit-done' and open_t and not e.get('error'):
            open_t.update(out_t=e['t'], value=e.get('value'), gas=open_t['gas'] + e.get('gas', 0), reason=e.get('reason'))
            trades.append(open_t); open_t = None
    problems = [e for e in ev if e.get('event', '').endswith('-failed') or e.get('event') in BOT_PUSH - {'start'}][-10:]
    return {'last_tick': last.get('tick'), 'last_decision': last.get('no-entry') or last.get('enter-done'),
            'last_heartbeat': last.get('heartbeat'), 'start': last_of(BOT_LOG, {'start'}).get('start'),
            'hb_exact': sum(1 for e in hbs if e['miss'] == 0), 'hb_total': len(hbs),
            'hb_recent': [e['miss'] for e in hbs[-48:]],
            'trades': trades[-20:], 'open': open_t, 'problems': problems, 'state': read_json(f'{DATA}/state.json')}

def watch_view():
    ev = tail_jsonl(WATCH_LOG, 500)
    recs = [e for e in ev if e.get('event') == 'watch']
    last = recs[-1] if recs else None
    series = [{'t': e['t'], 'xdex': (e.get('xdex') or {}).get('net'),
               'delta_long': ((e.get('delta') or {}).get('long') or {}).get('dev_pct'),
               'delta_short': ((e.get('delta') or {}).get('short') or {}).get('dev_pct')} for e in recs[-72:]]
    return {'last': last, 'alerts': [e for e in ev if e.get('event') == 'alert'][-20:], 'series': series,
            'flop_state': read_json(f'{DATA}/flop_state.json'), 'flop_agent': read_json(f'{DATA}/flop-agent.json')}

def scspr_view():
    ev = tail_jsonl(SCSPR_LOG, 2000)
    last = {}
    for e in ev: last[e.get('event')] = e
    rare = last_of(SCSPR_LOG, SCSPR_RARE)
    day = time.time() - 86400
    trades = [e for e in read_jsonl_events(SCSPR_LOG, SCSPR_TX) if e['event'] in ('trade-done', 'trade-failed', 'paper-trade')][-15:]
    # Gaps over 24 h from the 10-minute ticks: share of ticks beyond 1% and the largest |premium| seen between ticks.
    ticks = [e for e in ev if e.get('event') == 'tick' and ts(e['t']) > day and e.get('premiumPct') is not None]
    wide = [abs(x) for e in ticks for x in (e.get('premMinPct'), e.get('premMaxPct'), e.get('premiumPct')) if x is not None]
    limit = rare.get('limit-reached')
    if limit and limit['t'][:10] != time.strftime('%Y-%m-%d', time.gmtime()): limit = None   # counters reset at 00:00 UTC
    paused, resumed = rare.get('paused'), rare.get('resumed')
    return {'start': rare.get('start'), 'tick': last.get('tick'), 'error': last.get('error'), 'trades': trades,
            'gap_ticks24': sum(1 for e in ticks if abs(e['premiumPct']) > 1), 'ticks24': len(ticks),
            'max_gap24': max(wide, default=None),
            'limit': limit, 'pnl': scspr_pnl(), 'unstakes': read_json(f'{DATA}/scspr-unstakes.json'),
            'paused': paused if paused and paused['t'] > (resumed or {}).get('t', '') else None}

def commands_view():
    queued = []
    for f in sorted(os.listdir(CMD_DIR)):
        r = read_json(os.path.join(CMD_DIR, f)) if f.endswith('.json') else None
        if r: queued.append({'id': r.get('id'), 'cmd': r.get('cmd'), 'confirmed': r.get('confirmed')})
    log = [{k: e.get(k) for k in ('t', 'cmd', 'ok', 'device', 'took_s', 'output')} for e in tail_jsonl(CMD_LOG, 30) if e.get('event') == 'command']
    return {'list': {k: v for k, v in COMMANDS.items()}, 'queued': queued, 'log': log[-15:], 'control': read_json(CONTROL)}

def account(bs, sv):
    """Everything the account holds, in CSPR: native, the Delta bot's WCSPR or open position, sCSPR at the staking rate,
    CSPR on its way back from unstake. Native comes from whichever reading is newer (bot status or the sCSPR tick)."""
    bal, tick = bs.get('balances'), sv.get('tick') or {}
    if not bal and not tick: return None
    parts, t = {}, []
    if bal:
        t.append(bs.get('t', 0))
        pos = re.search(r'Position\s+(long|short), worth ([\d,.]+) CSPR', bs.get('text', ''))
        parts['delta'] = float(pos.group(2).replace(',', '')) if pos else bal['wcspr']
        parts['delta_side'] = pos.group(1) if pos else None
    native = bal['cspr'] if bal else None
    if tick:
        tt = ts(tick['t']); t.append(tt)
        if native is None or tt > bs.get('t', 0): native = tick.get('native')
        parts['scspr'] = (tick.get('scspr') or 0) * (tick.get('rate') or 0)
        parts['scspr_tokens'], parts['rate'] = tick.get('scspr'), tick.get('rate')
    parts['native'] = native
    parts['unstaking'] = sum(p.get('expectCspr', 0) for p in (sv.get('unstakes') or {}).get('pending', []))
    parts['total'] = sum(parts.get(k) or 0 for k in ('native', 'delta', 'scspr', 'unstaking'))
    parts['oldest_t'] = min(t)
    return parts

# ---------- asset history (chart) ----------
# Range -> (span, bucket). Each bucket keeps its last reading: a day ~144 points, a week 168, a month ~186.
ASSET_RANGES = {'day': (86400, 600), 'week': (7 * 86400, 3600), 'month': (31 * 86400, 4 * 3600)}

def delta_steps():
    """[(t, CSPR)] value held by the Delta bot after each of its transactions: the stake while in a position, the exit
    value after it. An exit with no bot entry before it (a position opened by hand) adds to what was there."""
    steps, val, own = [], None, False
    for e in read_jsonl_events(BOT_LOG, BOT_TX):
        if e.get('error'): continue
        ev = e['event']
        if ev == 'enter-done' and e.get('stake') is not None: val, own = float(e['stake']), True
        elif ev == 'exit-done' and e.get('value') is not None:
            val = float(e['value']) if own or val is None else val + float(e['value']); own = False
        elif ev == 'refuel-done' and val is not None: val -= float(e.get('amount') or 0)
        else: continue
        steps.append((ts(e['t']), val))
    return steps

def step_at(steps, t, i):
    """Walk a time-sorted [(t, v)] forward to t; returns (value at t or None, new index). Call in time order."""
    while i + 1 < len(steps) and steps[i + 1][0] <= t: i += 1
    return (steps[i][1] if steps and steps[i][0] <= t else None), i

def asset_history(rng, now=None, live=None):
    """Total account value in CSPR over a range, rebuilt from the logs: native CSPR, sCSPR at the staking rate and CSPR
    on its way back from unstake from the sCSPR bot's 10-minute ticks; the Delta bot's part from its transactions;
    the USD price from the Delta bot's ticks (spot). `live` (account()) is appended as the newest point when it has
    both the bot's balances and native CSPR (else a missing part would show as a drop)."""
    rng = rng if rng in ASSET_RANGES else 'day'
    span, bucket = ASSET_RANGES[rng]
    now = now or time.time(); start = now - span
    sc = read_jsonl_events(SCSPR_LOG, {'tick', 'unstake-done'})
    first_unstake = min((ts(e['t']) for e in sc if e['event'] == 'unstake-done'), default=None)
    delta = delta_steps()
    usd = [(ts(e['t']), e['spot']) for e in read_jsonl_events(BOT_LOG, {'tick'}) if e.get('spot')]
    pts, di, ui = {}, 0, 0
    for e in sc:
        if e['event'] != 'tick' or e.get('native') is None: continue
        t = ts(e['t'])
        if t < start: continue
        # Ticks from before the field existed cannot see CSPR in unstake; once an unstake was made, skip them.
        if 'unstaking' not in e and first_unstake is not None and t >= first_unstake: continue
        d, di = step_at(delta, t, di)
        price, ui = step_at(usd, t, ui)
        parts = {'native': e['native'], 'delta': d or 0, 'scspr': (e.get('scspr') or 0) * (e.get('rate') or 0),
                 'unstaking': e.get('unstaking') or 0}
        pts[t // bucket] = {'t': t, 'total': round(sum(parts.values()), 2), 'usd': price,
                            **{k: round(v, 2) for k, v in parts.items()}}
    out = [pts[k] for k in sorted(pts)]
    if live and live.get('delta') is not None and live.get('native') is not None and (not out or out[-1]['t'] < now):
        out.append({'t': int(now), 'total': round(live['total'], 2), 'usd': usd[-1][1] if usd else None, 'live': True,
                    **{k: round(live.get(k) or 0, 2) for k in ('native', 'delta', 'scspr', 'unstaking')}})
    return {'range': rng, 'start': int(start), 'now': int(now), 'points': out}

# ---------- nginx traffic (chart) ----------
# Range -> (span, bucket, source rows). The collector keeps 5-min rows for 48 h and hourly rows for 90 days.
TRAFFIC_RANGES = {'day': (86400, 300, 'fine'), 'week': (7 * 86400, 3600, 'hourly'), 'month': (31 * 86400, 4 * 3600, 'hourly')}
TRAFFIC_SUM = ('req', 's2', 's3', 's4', 's5', 'bytes', 'bots', 'scan')

def traffic_view(rng, now=None):
    """Requests over a range from data/traffic.json: points (summed into the range's bucket; `uniq` is the largest bucket
    value inside, since visitors cannot be added up), totals and vhosts over the range, top paths of the last 24 h."""
    rng = rng if rng in TRAFFIC_RANGES else 'day'
    span, bucket, src = TRAFFIC_RANGES[rng]
    now = now or time.time(); start = now - span
    d = read_json(TRAFFIC) or {}
    pts = {}
    for r in (d.get(src) or {}).get('rows', []):
        if r['t'] < start - bucket: continue
        k = r['t'] // bucket * bucket
        p = pts.setdefault(k, {'t': k, 'uniq': 0, **{f: 0 for f in TRAFFIC_SUM}})
        for f in TRAFFIC_SUM: p[f] += r.get(f, 0)
        p['uniq'] = max(p['uniq'], r.get('uniq', 0))
    sites, totals = {}, {f: 0 for f in TRAFFIC_SUM}
    for r in (d.get('hourly') or {}).get('rows', []):
        if r['t'] < start: continue
        for f in TRAFFIC_SUM: totals[f] += r.get(f, 0)
        for s, n in (r.get('sites') or {}).items(): sites[s] = sites.get(s, 0) + n
    return {'range': rng, 'start': int(start), 'now': int(now), 'bucket': bucket, 't': d.get('t'),
            'points': [pts[k] for k in sorted(pts)], 'totals': totals,
            'sites': sorted(sites.items(), key=lambda kv: -kv[1]), 'top': d.get('top') or {},
            'sources': d.get('sources') or [], 'bad_lines': d.get('bad_lines', 0), 'own_checks': d.get('own_checks', 0)}

def live_account(host=None):
    """Bot status from host.json, with balances parsed out of its text (added in place: the page reads them there too)."""
    bs = (host if host is not None else read_json(HOST) or {}).get('bot_status') or {}
    m = re.search(r'Balances\s+([\d,.]+) CSPR \| ([\d,.]+) WCSPR \| ([\d,.]+) CD_LONG \| ([\d,.]+) CD_SHORT', bs.get('text', ''))
    if m: bs['balances'] = dict(zip(('cspr', 'wcspr', 'long', 'short'), (float(x.replace(',', '')) for x in m.groups())))
    return bs

def state():
    host = read_json(HOST) or {}
    bs = live_account(host)
    bv = bot_view(); bv['pnl'] = bot_pnl(bs.get('balances'))
    sv = scspr_view()
    return {'now': int(time.time()), 'bot': bv, 'scspr': sv, 'account': account(bs, sv), 'watch': watch_view(), 'host': host, 'commands': commands_view(),
            'pushes': read_json(f'{STATE}/pushes.json', [])[-10:], 'devices': len(subs()),
            'device_list': [{'id': sub_id(s['endpoint']), 'label': s.get('label', 'urządzenie'), 'added': s.get('added')} for s in subs()]}

# ---------- http ----------
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.json': 'application/json',
         '.svg': 'image/svg+xml', '.webmanifest': 'application/manifest+json', '.png': 'image/png'}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, body, ctype='application/json'):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store'); self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        p = self.path.split('?')[0]
        if p == '/api/state': return self.send(200, state())
        if p == '/api/assets':
            q = dict(x.split('=', 1) for x in self.path.partition('?')[2].split('&') if '=' in x)
            return self.send(200, asset_history(q.get('range', 'day'), live=account(live_account(), scspr_view())))
        if p == '/api/traffic':
            q = dict(x.split('=', 1) for x in self.path.partition('?')[2].split('&') if '=' in x)
            return self.send(200, traffic_view(q.get('range', 'day')))
        if p == '/api/vapid': return self.send(200, {'key': vapid()[1]})
        name = 'index.html' if p == '/' else p.lstrip('/')
        f = os.path.realpath(os.path.join(STATIC, name))
        if not f.startswith(STATIC + os.sep) or not os.path.isfile(f): return self.send(404, {'error': 'not found'})
        with open(f, 'rb') as fh: self.send(200, fh.read(), TYPES.get(os.path.splitext(f)[1], 'application/octet-stream'))

    def do_POST(self):
        # Custom header forces a CORS preflight, which we never answer: blocks cross-site POSTs.
        if self.headers.get('X-Panel') != '1': return self.send(403, {'error': 'forbidden'})
        n = int(self.headers.get('Content-Length') or 0)
        if n > 10_000: return self.send(413, {'error': 'too large'})
        try: body = json.loads(self.rfile.read(n) or b'{}')
        except ValueError: return self.send(400, {'error': 'bad json'})
        p = self.path.split('?')[0]
        if p == '/api/subscribe':
            s = body.get('subscription') or {}
            if not str(s.get('endpoint', '')).startswith('https://') or 'keys' not in s: return self.send(400, {'error': 'bad subscription'})
            label = re.sub(r'[^\w ·.()/-]', '', str(body.get('label', '')), flags=re.U)[:60] or 'urządzenie'
            with _lock:
                cur = [x for x in subs() if x.get('endpoint') != s['endpoint']] + \
                      [{'endpoint': s['endpoint'], 'keys': s['keys'], 'label': label, 'added': int(time.time())}]
                write_json(f'{STATE}/subs.json', cur[-10:])
            return self.send(200, {'ok': True, 'devices': len(cur[-10:]), 'id': sub_id(s['endpoint'])})
        if p == '/api/unsubscribe':
            with _lock:
                cur = subs(); keep = [x for x in cur if sub_id(x['endpoint']) != body.get('id')]
                write_json(f'{STATE}/subs.json', keep)
            return self.send(200, {'ok': True, 'removed': len(cur) - len(keep)})
        if p == '/api/command':
            cmd = body.get('cmd')
            if cmd not in COMMANDS: return self.send(400, {'error': 'nieznana komenda'})
            now = time.time()
            with _lock:
                for k in [k for k, v in _pending.items() if now - v['t'] > CONFIRM_S]: del _pending[k]
                if len(_pending) >= 5: return self.send(429, {'error': 'za dużo niepotwierdzonych próśb'})
                rid = time.strftime('%Y%m%dT%H%M%S', time.gmtime(now)) + '-' + os.urandom(4).hex()
                _pending[rid] = {'cmd': cmd, 't': now, 'device': re.sub(r'[^\w ·.()/-]', '', str(body.get('device', '')), flags=re.U)[:60]}
            return self.send(200, {'id': rid, 'cmd': cmd, 'expires_s': CONFIRM_S, **COMMANDS[cmd]})
        if p == '/api/command/confirm':
            now = time.time()
            with _lock:
                req = _pending.pop(str(body.get('id', '')), None)
                if not req or now - req['t'] > CONFIRM_S: return self.send(410, {'error': 'prośba wygasła albo nie istnieje — kliknij jeszcze raz'})
                if any(f.endswith('.json') for f in os.listdir(CMD_DIR)): return self.send(409, {'error': 'inna komenda czeka jeszcze w kolejce'})
                rid = str(body['id'])
                write_json(os.path.join(CMD_DIR, rid + '.json'), {'id': rid, 'cmd': req['cmd'], 'requested': req['t'], 'confirmed': now,
                                                                  'device': req['device'], 'status': 'queued'})
            return self.send(200, {'ok': True, 'id': rid, 'queued': req['cmd']})
        if p == '/api/test-push':
            return self.send(200, {'sent': push('Centrum Dowodzenia: test', 'Powiadomienia działają.', url='/')})
        return self.send(404, {'error': 'not found'})

if __name__ == '__main__':
    vapid()
    threading.Thread(target=alert_loop, daemon=True).start()
    print(f'panel on :{PORT}', flush=True)
    ThreadingHTTPServer(('0.0.0.0', PORT), H).serve_forever()
