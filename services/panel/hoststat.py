"""Host-side collector for the panel. Runs under pm2 on the server (not in Docker), because only the
host can see pm2, Docker and the system. Every minute it writes ~/Projekty/farma-botow/data/host.json (BOTS_DIR),
which the panel container reads read-only. The panel never gets the pm2 or Docker socket.

  pm2 start services/panel/hoststat.py --name panel-hoststat --interpreter python3 && pm2 save

Environment variables (pm2 environment, the server's own copy): none required. Optional: PANEL_SITES (comma-separated URLs);
without it the sites are the vhosts in ~/www/nginx-config named <name>.kubaplas.pl (backups like *.bak-* are skipped).
Writes no secrets: pm2 environments are dropped, and only name/status/numbers are kept.
nginx traffic (traffic.py): every round also reads the access logs and writes data/traffic.json (NGINX_ACCESS_LOGS optional).

It is also the only place where panel commands run. The panel (no sockets, read-only data) drops confirmed requests
into state/panel/cmd/<id>.json; this loop picks them up every few seconds, runs only the names in COMMANDS, writes
data/logs/commands.jsonl and deletes the request. Nothing in a request is passed to a shell; only `cmd` is looked up.
"""
import json, os, re, shutil, subprocess, time, traceback, urllib.request, urllib.error
import traffic

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(HERE))   # this repo's root (services/panel -> ../..): state/panel/cmd
# The bots' checkout (kubaplas/farma-botow): its data/ is what the panel reads (mounted read-only), so host.json,
# commands.jsonl and the bot's pause file go there, and `bot status` runs there.
CENTRUM = os.path.expanduser(os.environ.get('BOTS_DIR', '~/Projekty/farma-botow'))
OUT = os.path.join(CENTRUM, 'data', 'host.json')
NGINX_DIR = os.path.expanduser('~/www/nginx-config')

def sites():
    """URLs to check: PANEL_SITES if set, else one per nginx vhost file (read every round, so new sites appear by themselves)."""
    env = os.environ.get('PANEL_SITES')
    if env: return [s for s in env.split(',') if s]
    try: names = sorted(n for n in os.listdir(NGINX_DIR) if n.endswith('.kubaplas.pl'))
    except OSError: names = []
    return [f'https://{n}/{health_path(n)}' for n in names]

def health_path(name):
    """'health' when the vhost routes /health (an API-only site such as titler answers 404 on /), else ''."""
    try:
        with open(os.path.join(NGINX_DIR, name)) as f: return 'health' if re.search(r'location[^{]*\bhealth\b', f.read()) else ''
    except OSError: return ''
PM2 = os.environ.get('PM2_BIN') or shutil.which('pm2') or os.path.expanduser('~/.nvm/versions/node/v25.2.1/bin/pm2')
CLAUDE = os.path.expanduser('~/.local/bin/claude')
BOT_STATUS_EVERY = 300
CLAUDE_EVERY = 600
COLLECT_EVERY = 60
CMD_DIR = os.path.join(PROJECT, 'state', 'panel', 'cmd')
TRAFFIC_OUT = os.path.join(CENTRUM, 'data', 'traffic.json')                    # nginx traffic aggregates (traffic.py)
TRAFFIC_STATE = os.path.join(PROJECT, 'state', 'panel', 'traffic-state.json')  # offsets, salt, open buckets
CMD_LOG = os.path.join(CENTRUM, 'data', 'logs', 'commands.jsonl')
CONTROL = os.path.join(CENTRUM, 'data', 'control.json')   # read by the bot (CONTROL_FILE) before every entry
CMD_MAX_AGE_S = 300      # a confirmed request older than this is dropped, not run
CMD_MAX_PER_HOUR = 20

def run(cmd, timeout=60, cwd=CENTRUM):
    try:
        env = {**os.environ, 'PATH': os.path.dirname(PM2) + os.pathsep + os.environ.get('PATH', '/usr/bin:/bin')}
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)
        return r.returncode, r.stdout, r.stderr
    except Exception as e:
        return -1, '', f'{type(e).__name__}: {e}'

def pm2_list():
    code, out, err = run([PM2, 'jlist'], timeout=30)
    if code != 0: return {'error': (err or out)[-300:]}
    rows = []
    for p in json.loads(out[out.find('['):]):
        e = p.get('pm2_env', {}); m = p.get('monit', {})
        rows.append({'name': p.get('name'), 'status': e.get('status'), 'restarts': e.get('restart_time'),
                     'unstable_restarts': e.get('unstable_restarts'), 'uptime_since': (e.get('pm_uptime') or 0) // 1000,
                     'cron': e.get('cron_restart'), 'exit_code': e.get('exit_code'),
                     'mem_mb': round((m.get('memory') or 0) / 2**20, 1), 'cpu': m.get('cpu')})
    return rows

def docker_list():
    """Containers of both compose projects: the bots (farma-botow) and this one (panel, caddy)."""
    rows = []
    for cwd in dict.fromkeys([CENTRUM, PROJECT]):
        code, out, err = run(['docker', 'compose', 'ps', '-a', '--format', 'json'], timeout=30, cwd=cwd)
        if code != 0: return {'error': (err or out)[-300:]}
        lines = [json.loads(l) for l in out.splitlines() if l.strip().startswith('{')] if not out.strip().startswith('[') else json.loads(out)
        rows += [{'service': c.get('Service'), 'state': c.get('State'), 'status': c.get('Status'), 'health': c.get('Health')} for c in lines]
    return rows

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None

def site(url):
    t = time.time()
    try:
        r = urllib.request.build_opener(NoRedirect).open(urllib.request.Request(url, headers={'User-Agent': 'panel-hoststat/1.0'}), timeout=15)
        code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:
        return {'url': url, 'code': None, 'error': f'{type(e).__name__}: {e}'[:200], 'ms': round((time.time() - t) * 1000)}
    return {'url': url, 'code': code, 'ms': round((time.time() - t) * 1000)}

def system():
    du = shutil.disk_usage('/')
    mem = {}
    with open('/proc/meminfo') as f:
        for l in f:
            k, v = l.split(':'); mem[k] = int(v.split()[0]) * 1024
    with open('/proc/uptime') as f: up = float(f.read().split()[0])
    return {'disk_used_pct': round(du.used / du.total * 100, 1), 'disk_free_gb': round(du.free / 1e9, 1),
            'mem_avail_gb': round(mem['MemAvailable'] / 1e9, 2), 'mem_total_gb': round(mem['MemTotal'] / 1e9, 2),
            'load': os.getloadavg(), 'uptime_s': int(up), 'cpus': os.cpu_count()}

def bot_status():
    code, out, err = run(['docker', 'compose', 'run', '--rm', '-T', 'bot', 'status'], timeout=120)
    return {'t': int(time.time()), 'ok': code == 0, 'text': (out if code == 0 else err or out)[-3000:]}

def claude_status():
    if not os.path.exists(CLAUDE): return {'installed': False}
    code, out, err = run([CLAUDE, 'auth', 'status', '--text'], timeout=60, cwd=os.path.expanduser('~'))
    _, rc_out, _ = run(['pgrep', '-af', 'claude remote-control'], timeout=10)
    return {'installed': True, 't': int(time.time()), 'auth': (out or err)[-800:],
            'remote_control_running': any('remote-control' in l and 'pgrep' not in l for l in rc_out.splitlines())}

# ---------- panel commands (closed list) ----------
def write_atomic(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f: json.dump(obj, f)
    os.replace(tmp, path)

def iso(t=None): return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t))

def set_pause(paused):
    def go(cache):
        write_atomic(CONTROL, {'paused': paused, 'since': iso(), 'by': 'panel'})
        return True, ('Nowe wejścia wstrzymane. Otwarta pozycja nadal wyjdzie według zwykłych reguł.' if paused
                      else 'Nowe wejścia wznowione od najbliższej decyzji bota.')
    return go

def cmd_status(cache):
    cache['bot_status'] = bot_status()
    return cache['bot_status']['ok'], cache['bot_status']['text']

# name -> function(cache) -> (ok, output). The list of names, titles and warnings is commands.json (shared with the panel);
# a new command = an entry there AND a function here. Only names in both are ever run.
RUNNERS = {'status': cmd_status, 'pause': set_pause(True), 'resume': set_pause(False)}
with open(os.path.join(HERE, 'commands.json'), encoding='utf-8') as _f:
    _listed = set(json.load(_f))
COMMANDS = {k: v for k, v in RUNNERS.items() if k in _listed}
if set(RUNNERS) != _listed:
    print(f'commands.json and RUNNERS differ: listed only {sorted(_listed - set(RUNNERS))}, '
          f'runner only {sorted(set(RUNNERS) - _listed)}', flush=True)

def recent_runs(seconds):
    n = 0; cut = time.time() - seconds
    try:
        with open(CMD_LOG) as f:
            for l in f.readlines()[-200:]:
                try: n += json.loads(l).get('ts', 0) >= cut
                except ValueError: pass
    except OSError: pass
    return n

def process_commands(cache):
    """Runs queued, confirmed requests from the panel. Returns True if anything ran (host.json gets rewritten)."""
    try: names = sorted(f for f in os.listdir(CMD_DIR) if f.endswith('.json'))
    except OSError: return False
    ran = False
    for name in names:
        path = os.path.join(CMD_DIR, name)
        try:
            with open(path) as f: req = json.load(f)
        except (OSError, ValueError):
            req = {}
        cmd = str(req.get('cmd', ''))[:20]; rid = str(req.get('id', name[:-5]))[:32]
        now = time.time()
        if req.get('status') != 'queued': ok, out = False, 'odrzucona: zły format prośby'
        elif cmd not in COMMANDS: ok, out = False, f'odrzucona: nieznana komenda {cmd!r}'
        elif now - float(req.get('confirmed', 0)) > CMD_MAX_AGE_S: ok, out = False, 'odrzucona: prośba przeterminowana'
        elif recent_runs(3600) >= CMD_MAX_PER_HOUR: ok, out = False, f'odrzucona: limit {CMD_MAX_PER_HOUR} komend na godzinę'
        else:
            try: ok, out = COMMANDS[cmd](cache)
            except Exception as e: ok, out = False, f'{type(e).__name__}: {e}'
        line = {'t': iso(now), 'ts': int(now), 'event': 'command', 'id': rid, 'cmd': cmd, 'ok': bool(ok),
                'device': str(req.get('device', ''))[:60], 'took_s': round(time.time() - now, 1), 'output': str(out)[-3000:]}
        os.makedirs(os.path.dirname(CMD_LOG), exist_ok=True)
        with open(CMD_LOG, 'a') as f: f.write(json.dumps(line) + '\n')
        try: os.remove(path)
        except OSError: pass
        ran = True
    return ran

def main():
    last_bot = last_claude = last_collect = 0; cache = {}
    tr = traffic.Traffic(TRAFFIC_OUT, TRAFFIC_STATE, NGINX_DIR)
    while True:
        now = time.time()
        ran = process_commands(cache)
        if ran or now - last_collect >= COLLECT_EVERY or '--once' in os.sys.argv:
            if now - last_bot >= BOT_STATUS_EVERY:
                cache['bot_status'] = bot_status(); last_bot = now
            if now - last_claude >= CLAUDE_EVERY: cache['claude'] = claude_status(); last_claude = now
            rec = {'t': int(now), 'pm2': pm2_list(), 'docker': docker_list(), 'sites': [site(u) for u in sites()], 'system': system(), **cache}
            write_atomic(OUT, rec)
            if not ran or now - last_collect >= COLLECT_EVERY:
                try: tr.collect()
                except Exception: print('traffic:', traceback.format_exc()[-800:], flush=True)
            last_collect = now
            if '--once' in os.sys.argv: return print(json.dumps(rec, indent=1)[:4000])
        time.sleep(3)

if __name__ == '__main__':
    main()
