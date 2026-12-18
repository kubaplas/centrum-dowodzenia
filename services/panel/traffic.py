"""nginx traffic for the panel: reads the access logs incrementally and keeps small aggregates (no raw lines, no IPs).

Imported by hoststat.py (pm2 panel-hoststat, on the host). collect() runs once a minute and writes
<farma-botow>/data/traffic.json, which the panel reads read-only (GET /api/traffic):
  fine    5-minute buckets for 48 h      {t, req, s2, s3, s4, s5, bytes, uniq, bots, scan}
  hourly  1-hour buckets for 90 days     the same plus {sites: {vhost: requests}}
  top     last 24 h: paths (query cut), scanner paths, vhosts
  sources each log file: path, vhost, readable or the error (a log the user cannot read shows up here, nothing crashes)

Logs: NGINX_ACCESS_LOGS="path[=vhost],..." if set; else every `access_log` in ~/www/nginx-config/*, /etc/nginx/sites-enabled/* and
/etc/nginx/conf.d/*.conf (vhost = the file name for *.kubaplas.pl, else the first server_name; backups skipped) plus /var/log/nginx/access.log (vhost "nginx", i.e. all sites without their own log). /var/log/nginx is
www-data:adm 640 on Debian: the user running hoststat needs the adm group (`sudo usermod -aG adm kuba`, then `pm2 save && pm2 update` so the daemon gets the group).
Format: nginx "combined" or a shorter variant (no ident/user field, no referer; anything after the user agent is ignored). If the format starts with $host (e.g.
`log_format vhosts '$host $remote_addr - $remote_user [$time_local] "$request" $status $body_bytes_sent "$http_referer"
"$http_user_agent"'`), the first field is taken as the vhost; a log can switch formats mid-file.

Rotation: the offset is kept with the file's inode. When the inode changes, the rest of the old file is read from
<path>.1 (logrotate's delaycompress leaves it plain), then the new file from 0. A file smaller than the offset is read
from 0. The first sight of a log backfills up to BACKFILL_BYTES of <path>.1 and of the file itself, so the chart has
history at once. Unique visitors: salted, truncated hashes of the client address, kept only for open buckets in the
private state file (state/panel/traffic-state.json), never in traffic.json. Behind Cloudflare's proxy the client address
is Cloudflare's unless nginx sets real_ip_header CF-Connecting-IP, so `uniq` then counts Cloudflare edges.
"""
import glob, hashlib, json, os, re, time
from datetime import datetime

FINE_S, FINE_KEEP = 300, 48 * 3600
HOUR_S, HOUR_KEEP = 3600, 90 * 86400
TOP_N = 15
BACKFILL_BYTES = 30 * 2**20     # per file on first sight
MAX_READ_BYTES = 40 * 2**20     # per file per round; the rest waits for the next round
DEFAULT_LOG = '/var/log/nginx/access.log'
SITES_ENABLED, CONF_D = '/etc/nginx/sites-enabled', '/etc/nginx/conf.d'   # read too (any domain), when readable
SKIP_CONF = re.compile(r'\.bak|~$|\.(?:orig|old|disabled|dpkg-\w+|swp)$|^\.')
OWN_UA = 'panel-hoststat/'       # User-Agent of hoststat.site(): not counted as traffic, only as `own_checks`

# Optional $host first (log_format vhosts '$host $remote_addr - ...'): taken only when an address and `- user [` follow.
# combined, and its shorter cousins (e.g. `$remote_addr - [$time_local] "$request" $status $bytes "$http_user_agent"`):
# 0-2 fields between the address and [time], then one or two quoted strings (referer + UA, or UA alone).
LINE = re.compile(r'^(?:(?P<host>\S+) (?=[0-9a-fA-F.:]+ (?:[^\s\[]+ ){0,2}\[))?(?P<ip>[0-9a-fA-F.:]+) (?:[^\s\[]+ ){0,2}'
                  r'\[(?P<time>[^\]]+)\] "(?P<req>[^"]*)" (?P<status>\d{3}) (?P<bytes>\d+|-)(?: "(?P<q1>[^"]*)")?(?: "(?P<q2>[^"]*)")?')
BOT_UA = re.compile(r'bot|crawl|spider|slurp|curl|wget|python|go-http|java/|okhttp|libwww|httpclient|axios|node-fetch|'
                    r'scan|zgrab|masscan|nmap|nuclei|headless|monitor|uptime|feed|preview|facebookexternalhit|^-?$', re.I)
SCAN_PATH = re.compile(r'/\.(?:env|git|svn|aws|ssh|htaccess|DS_Store)|wp-(?:login|admin|content|includes)|xmlrpc|phpmyadmin|'
                       r'\.php\b|\.asp|cgi-bin|/vendor/|/boaform|/HNAP1|/actuator|/solr|/owa/|/autodiscover|/config\.|'
                       r'\.(?:sql|bak|zip|tar|gz|old)\b|/shell|/setup\.cgi|/console', re.I)

def _now(): return time.time()

def log_sources(nginx_dir):
    """[(path, vhost)]: NGINX_ACCESS_LOGS, else access_log directives in the vhost files plus the default log."""
    env = os.environ.get('NGINX_ACCESS_LOGS')
    if env:
        out = []
        for item in env.split(','):
            path, _, site = item.strip().partition('=')
            if path: out.append((os.path.expanduser(path), site or os.path.basename(path)))
        return out
    out = {}
    files = [f for d, pat in ((nginx_dir, '*'), (SITES_ENABLED, '*'), (CONF_D, '*.conf'))
             for f in sorted(glob.glob(os.path.join(d, pat))) if os.path.isfile(f) and not SKIP_CONF.search(os.path.basename(f))]
    for f in files:
        try:
            with open(f) as fh: conf = re.sub(r'#[^\n]*', '', fh.read())
        except OSError: continue
        name = os.path.basename(f)
        if not name.endswith('.kubaplas.pl'):     # other domains (e.g. cspr.exchange): label by the first server_name
            m = re.search(r'\bserver_name\s+([^;]+);', conf)
            names = [n for n in (m.group(1).split() if m else []) if n != '_' and '*' not in n and not n.startswith('~')]
            name = names[0] if names else name
        for m in re.finditer(r'\baccess_log\s+([^\s;]+)', conf):
            p = m.group(1)
            if p != 'off' and not p.startswith('syslog:'): out.setdefault(os.path.expanduser(p), name)
    out.setdefault(DEFAULT_LOG, 'nginx')
    return list(out.items())

def parse_time(s):
    try: return int(datetime.strptime(s, '%d/%b/%Y:%H:%M:%S %z').timestamp())
    except ValueError: return None

def parse(line):
    """One access-log line -> dict or None."""
    m = LINE.match(line)
    if not m: return None
    t = parse_time(m['time'])
    if t is None: return None
    parts = m['req'].split(' ')
    path = parts[1] if len(parts) >= 2 else ''
    path = path.split('?', 1)[0].split('#', 1)[0][:120] or '/'
    if not path.startswith('/'): path = '(inne)'      # CONNECT, absolute URLs, garbage
    host = (m['host'] or '').lower()
    host = host.rsplit(':', 1)[0] if host.count(':') == 1 else host
    if host and (re.fullmatch(r'[\d.]+|[0-9a-f:]+|\[[0-9a-f:]+\]', host) or host in ('_', '-', 'localhost')):
        host = '(adres IP / bez nazwy)'          # direct hits on the server's address, mostly scanners
    return {'t': t, 'ip': m['ip'], 'host': host[:60] or None, 'path': path,
            'status': int(m['status']), 'bytes': 0 if m['bytes'] == '-' else int(m['bytes']),
            'ua': (m['q2'] if m['q2'] is not None else m['q1']) or ''}

def _blank(t, hourly=False):
    r = {'t': t, 'req': 0, 's2': 0, 's3': 0, 's4': 0, 's5': 0, 'bytes': 0, 'uniq': 0, 'bots': 0, 'scan': 0}
    if hourly: r['sites'] = {}
    return r

class Traffic:
    """Aggregates in traffic.json (out) plus private state (offsets, salt, visitor hashes of open buckets, path counts)."""
    def __init__(self, out_path, state_path, nginx_dir):
        self.out_path, self.state_path, self.nginx_dir = out_path, state_path, nginx_dir
        st = _read(state_path) or {}
        agg = _read(out_path) or {}
        self.files = st.get('files', {})                    # path -> {inode, offset}
        self.salt = st.get('salt') or os.urandom(8).hex()
        self.seen = {k: set(v) for k, v in st.get('seen', {}).items()}   # "f:<t>" / "h:<t>" -> visitor hashes
        self.paths = st.get('paths', {})                    # "<hour t>" -> {path: n}
        self.scans = st.get('scans', {})                    # "<hour t>" -> {path: n}
        self.fine = {r['t']: r for r in agg.get('fine', {}).get('rows', [])}
        self.hourly = {r['t']: r for r in agg.get('hourly', {}).get('rows', [])}
        self.bad_lines = agg.get('bad_lines', 0)
        self.own = agg.get('own_checks', 0)
        # Backfill of a log seen for the first time skips what the aggregates already hold (state file lost, not the data).
        self.loaded_until = max(self.fine, default=-FINE_S) + FINE_S

    # ---------- reading ----------
    def _read_from(self, path, offset, limit):
        """Complete lines from offset (at most `limit` bytes) -> (lines, new offset)."""
        with open(path, 'rb') as f:
            f.seek(offset); chunk = f.read(limit)
        end = chunk.rfind(b'\n') + 1
        return chunk[:end].decode('utf-8', 'replace').splitlines(), offset + end

    def _tail_start(self, path, limit):
        """Offset of the first full line within the last `limit` bytes."""
        size = os.path.getsize(path)
        if size <= limit: return 0
        with open(path, 'rb') as f:
            f.seek(size - limit); head = f.read(65536)
        nl = head.find(b'\n')
        return size - limit + (nl + 1 if nl >= 0 else 0)

    def read_source(self, path, site):
        """New lines of one log since the last round (with rotation and first-sight backfill) -> (lines, backfill)."""
        st = os.stat(path)          # raises (missing, permission) -> reported by collect()
        rec = self.files.get(path)
        lines, backfill = [], rec is None
        rotated = path + '.1'
        if rec is None:
            if os.path.exists(rotated):
                try:
                    o = self._tail_start(rotated, BACKFILL_BYTES)
                    lines += self._read_from(rotated, o, BACKFILL_BYTES)[0]
                except OSError: pass
            rec = {'inode': st.st_ino, 'offset': self._tail_start(path, BACKFILL_BYTES)}
        elif rec['inode'] != st.st_ino:
            try:
                rs = os.stat(rotated)
                if rs.st_ino == rec['inode'] and rs.st_size > rec['offset']:
                    lines += self._read_from(rotated, rec['offset'], MAX_READ_BYTES)[0]
            except OSError: pass
            rec = {'inode': st.st_ino, 'offset': 0}
        elif st.st_size < rec['offset']:
            rec = {'inode': st.st_ino, 'offset': 0}
        if st.st_size > rec['offset']:
            new, rec['offset'] = self._read_from(path, rec['offset'], MAX_READ_BYTES)
            lines += new
        self.files[path] = rec
        return lines, backfill

    # ---------- aggregation ----------
    def add(self, e, site):
        if e['ua'].startswith(OWN_UA): self.own += 1; return     # hoststat's own once-a-minute site checks
        site = e['host'] or site
        visitor = hashlib.sha256((self.salt + e['ip']).encode()).hexdigest()[:10]
        bot = bool(BOT_UA.search(e['ua']))
        scan = e['status'] >= 400 and bool(SCAN_PATH.search(e['path']))
        hk = e['t'] // HOUR_S * HOUR_S
        for rows, step, pre, hourly in ((self.fine, FINE_S, 'f', False), (self.hourly, HOUR_S, 'h', True)):
            k = e['t'] // step * step
            r = rows.get(k) or rows.setdefault(k, _blank(k, hourly))
            r['req'] += 1; r['bytes'] += e['bytes']
            cls = f"s{e['status'] // 100}"
            if cls in r: r[cls] += 1
            if scan: r['scan'] += 1
            elif bot: r['bots'] += 1
            s = self.seen.setdefault(f'{pre}:{k}', set())
            if visitor not in s: s.add(visitor); r['uniq'] = len(s)
            if hourly: r['sites'][site] = r['sites'].get(site, 0) + 1
        bag = self.scans if scan else self.paths
        d = bag.setdefault(str(hk), {})
        d[e['path']] = d.get(e['path'], 0) + 1

    def prune(self, now):
        for rows, keep in ((self.fine, FINE_KEEP), (self.hourly, HOUR_KEEP)):
            for k in [k for k in rows if k < now - keep]: del rows[k]
        # Visitor sets only for buckets that can still get lines (late lines from a rotated file: 2 h grace).
        self.seen = {k: v for k, v in self.seen.items() if int(k[2:]) >= now - 2 * HOUR_S - HOUR_S}
        for bag in (self.paths, self.scans):
            for k in [k for k in bag if int(k) < now - 25 * HOUR_S]: del bag[k]
            for k, d in bag.items():       # keep each hour small
                if len(d) > 300: bag[k] = dict(sorted(d.items(), key=lambda kv: -kv[1])[:300])

    def top(self, now):
        def merged(bag):
            out = {}
            for k, d in bag.items():
                if int(k) >= now - 24 * HOUR_S:
                    for p, n in d.items(): out[p] = out.get(p, 0) + n
            return sorted(out.items(), key=lambda kv: -kv[1])[:TOP_N]
        sites = {}
        for r in self.hourly.values():
            if r['t'] >= now - 24 * HOUR_S:
                for s, n in r['sites'].items(): sites[s] = sites.get(s, 0) + n
        return {'paths': merged(self.paths), 'scan_paths': merged(self.scans),
                'sites': sorted(sites.items(), key=lambda kv: -kv[1])}

    # ---------- one round ----------
    def collect(self):
        now = int(_now()); sources = []
        for path, site in log_sources(self.nginx_dir):
            src = {'path': path, 'site': site}
            try:
                lines, backfill = self.read_source(path, site); n = bad = 0
                for l in lines:
                    e = parse(l)
                    if e is None: bad += 1; continue
                    if backfill and e['t'] < self.loaded_until: continue
                    self.add(e, site); n += 1
                self.bad_lines += bad
                src.update(ok=True, lines=n, bad=bad)
            except PermissionError:
                src.update(ok=False, error=f'brak uprawnień do odczytu (grupa adm?); {_whoami(path)}')
            except FileNotFoundError:
                src.update(ok=False, error='brak pliku')
            except OSError as e:
                src.update(ok=False, error=f'{type(e).__name__}: {e}'[:200])
            sources.append(src)
        self.prune(now)
        _write(self.out_path, {'t': now, 'sources': sources, 'bad_lines': self.bad_lines, 'own_checks': self.own,
                               'fine': {'bucket': FINE_S, 'rows': [self.fine[k] for k in sorted(self.fine)]},
                               'hourly': {'bucket': HOUR_S, 'rows': [self.hourly[k] for k in sorted(self.hourly)]},
                               'top': self.top(now)})
        os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        _write(self.state_path, {'files': self.files, 'salt': self.salt, 'seen': {k: sorted(v) for k, v in self.seen.items()},
                                 'paths': self.paths, 'scans': self.scans})
        return sources

def _whoami(path):
    """What the panel needs to tell a missing group from wrong file modes: this process's groups and the file's owner/mode."""
    import grp, pwd, stat
    def g(i):
        try: return grp.getgrgid(i).gr_name
        except KeyError: return str(i)
    out = 'proces ma grupy: ' + ', '.join(sorted({g(i) for i in os.getgroups()} | {g(os.getgid())}))
    try:
        st = os.stat(path)
        try: owner = pwd.getpwuid(st.st_uid).pw_name
        except KeyError: owner = str(st.st_uid)
        out += f'; plik {owner}:{g(st.st_gid)} {stat.filemode(st.st_mode)}'
    except OSError as e:
        out += f'; katalog niedostępny ({e.strerror})'
    return out

def _read(path):
    try:
        with open(path) as f: return json.load(f)
    except (OSError, ValueError): return None

def _write(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f: json.dump(obj, f, separators=(',', ':'))
    os.replace(tmp, path)
