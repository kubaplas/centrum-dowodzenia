"""Host-side collector for the panel. Runs under pm2 on the server (not in Docker), because only the
host can see pm2, Docker and the system. Every minute it writes <repo>/data/host.json, which the panel
container reads read-only. The panel never gets the pm2 or Docker socket.

  pm2 start services/panel/hoststat.py --name panel-hoststat --interpreter python3 && pm2 save

Environment variables (pm2 environment, the server's own copy): none required. Optional: PANEL_SITES (comma-separated URLs).
Writes no secrets: pm2 environments are dropped, and only name/status/numbers are kept.
"""
import json, os, shutil, subprocess, time, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(HERE))   # repo root (services/panel -> ../..)
OUT = os.path.join(PROJECT, 'data', 'host.json')
SITES = [s for s in os.environ.get('PANEL_SITES', 'https://findol.kubaplas.pl/,https://swiper.kubaplas.pl/,https://titler.kubaplas.pl/').split(',') if s]
PM2 = os.environ.get('PM2_BIN') or shutil.which('pm2') or os.path.expanduser('~/.nvm/versions/node/v25.2.1/bin/pm2')
CLAUDE = os.path.expanduser('~/.local/bin/claude')
BOT_STATUS_EVERY = 300
CLAUDE_EVERY = 600

def run(cmd, timeout=60, cwd=PROJECT):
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
    code, out, err = run(['docker', 'compose', 'ps', '-a', '--format', 'json'], timeout=30)
    if code != 0: return {'error': (err or out)[-300:]}
    lines = [json.loads(l) for l in out.splitlines() if l.strip().startswith('{')] if not out.strip().startswith('[') else json.loads(out)
    return [{'service': c.get('Service'), 'state': c.get('State'), 'status': c.get('Status'), 'health': c.get('Health')} for c in lines]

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

def main():
    last_bot = last_claude = 0; cache = {}
    while True:
        now = time.time()
        if now - last_bot >= BOT_STATUS_EVERY: cache['bot_status'] = bot_status(); last_bot = now
        if now - last_claude >= CLAUDE_EVERY: cache['claude'] = claude_status(); last_claude = now
        rec = {'t': int(now), 'pm2': pm2_list(), 'docker': docker_list(), 'sites': [site(u) for u in SITES], 'system': system(), **cache}
        tmp = OUT + '.tmp'
        with open(tmp, 'w') as f: json.dump(rec, f)
        os.replace(tmp, OUT)
        if '--once' in os.sys.argv: return print(json.dumps(rec, indent=1)[:4000])
        time.sleep(max(5, 60 - (time.time() - now)))

if __name__ == '__main__':
    main()
