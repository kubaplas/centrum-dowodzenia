# centrum-dowodzenia — Centrum Dowodzenia: panel www, powiadomienia, monitoring serwera

Właściciel (Kuba) pisze po polsku i oczekuje odpowiedzi po polsku. **Uwaga na nazwy:** „centrum” bez dopisku to
dawna nazwa repo z botami, dziś `kubaplas/farma-botow` (`~/Projekty/farma-botow`, projekt Dockera `farma-botow`). Wydzielone 2026-12-07 z repo botów (`kubaplas/farma-botow`, wtedy `centrum`)
(historia `services/panel` i `services/caddy` przeniesiona). Boty handlujące na Casprze są w repo botów; ich
`CLAUDE.md` opisuje boty, klucz konta i zasady transakcji (każda transakcja = osobna zgoda właściciela).

## Rozwój i wdrożenie

Kod piszą sesje Claude Code w chmurze na gałęziach `claude/*`, z PR. **Każdy commit na `main` wdraża się sam**
(decyzja właściciela): na serwerze pm2 `centrum-dowodzenia-deployer` — ten sam `deployer.py` co w centrum
(`~/Projekty/farma-botow/services/deployer/`, opis w jego README), uruchomiony z `DEPLOY_REPO=~/Projekty/centrum-dowodzenia`.
Co minutę: `git fetch` (deploy key tylko do odczytu w `~/.config/centrum-dowodzenia-deploy/`), sprawdzenie składni z `deploy.json`,
`git pull --ff-only`, przebudowa zmienionych usług; panel ma health check i wraca do ostatniego dobrego obrazu.
Zmiana `hoststat.py`/`commands.json` restartuje pm2 `panel-hoststat`. Log: `~/Projekty/farma-botow/data/logs/deploy-panel.jsonl`
(panel wysyła pushe „Panel: …”), stan i pauza: `data/deploy-state.json`, `data/control-deploy.json` w tym repo.

`hoststat.py` działa na hoście obok klucza Caspra, więc `main` tego repo to też kod z dostępem do konta: nie pushuj
na `main` niczego, czego nie chcesz od razu na żywo. Sesja w chmurze nie widzi serwera; logi czyta się przez
Remote Control na `vps.kubaplas.pl` (tylko odczyt).

## Co działa i gdzie

Serwer `ssh ovh` (Debian 13, `kuba`, bez sudo), katalog `~/Projekty/centrum-dowodzenia`, projekt Dockera `centrum-dowodzenia`:

| Kontener/proces | Co robi |
|---|---|
| `panel` | aplikacja (`services/panel/app.py`, `static/`), `127.0.0.1:8090`, tylko odczyt + Web Push |
| `caddy` | HTTPS `panel.kubaplas.pl`, tylko na adresie Tailscale `100.88.160.107:443`, cert przez DNS-01 Cloudflare |
| pm2 `panel-hoststat` | kolektor hosta i wykonawca komend (`services/panel/hoststat.py`) |
| pm2 `centrum-dowodzenia-deployer` | wdrożenia tego repo |

Panel montuje tylko do odczytu `~/Projekty/farma-botow/data` (`BOTS_DATA`): logi botów (`bot`, `scspr`, `xarb`, `watch`,
`flop`, `deploy`, `deploy-panel`, `commands`), `state.json`, `scspr-unstakes.json`, `flop*.json`, `host.json`.
**Format tych logów to umowa z repo farma-botow**: zmiana nazwy zdarzenia w bocie wymaga zmiany tutaj.

- `hoststat.py` (`BOTS_DIR`, domyślnie `~/Projekty/farma-botow`): co minutę pisze `farma-botow/data/host.json` — pm2 (bez
  zmiennych środowiskowych), `docker compose ps` obu projektów, strony (każdy vhost z `~/www/nginx-config/*.kubaplas.pl`;
  `/health`, gdy vhost ma taką `location`), dysk/RAM, co 5 min `bot status` (w katalogu botów), co 10 min `claude auth status`.
- **Ruch nginxa** (`services/panel/traffic.py`, importuje go `hoststat.py`): co minutę przyrostowo czyta access logi
  (`access_log` z vhostów w `~/www/nginx-config/*`, `/etc/nginx/sites-enabled/*`, `/etc/nginx/conf.d/*.conf` — każda domena, nie tylko kubaplas.pl — + `/var/log/nginx/access.log`; albo `NGINX_ACCESS_LOGS="ścieżka[=vhost],…"`),
  obsługuje rotację (`.1`), przy pierwszym odczycie dociąga historię. Pisze `farma-botow/data/traffic.json` (kubełki 5 min / 48 h
  i 1 h / 90 dni: żądania, 2xx–5xx, bajty, unikalne adresy, boty, skanery; top ścieżek 24 h) — bez IP i surowych linii.
  Offsety i hasze adresów: `state/panel/traffic-state.json`. Panel: `GET /api/traffic?range=day|week|month`, karta „Ruch”.
  `/var/log/nginx` to `www-data:adm 640`: `kuba` musi być w grupie `adm` (inaczej karta pokazuje „brak uprawnień”).
  Za proxy Cloudflare `$remote_addr` to adres CF, więc „adresy” liczą krawędzie CF, dopóki nginx nie ma `real_ip_header CF-Connecting-IP`.
  Podział na strony: osobny `access_log` w vhoście albo `log_format` z `$host` na początku (traffic.py rozpozna oba formaty).
  Grafana/Loki odrzucone 2026-12-17 (0,5–1 GB RAM i osobny UI dla kilku małych vhostów).
- Stan (klucz VAPID, subskrypcje, offsety alarmów, kolejka komend `cmd/`) w `state/panel/`. Subskrypcje push są per
  domena: przeniesienie stanu zachowuje telefon. Panel nie ma klucza ani gniazd Dockera/pm2.
- Powiadomienia: alarmy obserwatora, `enter-done`/`exit-done`, błędy botów, padnięte usługi (po 2 sprawdzeniach),
  brak ticków bota > 45 min, dysk > 90%, wygasające logowanie Claude, wdrożenia obu repo. POST wymaga nagłówka `X-Panel: 1`.
- **Komendy:** `status`, `pause`, `resume`. Przycisk → `POST /api/command` → potwierdzenie → `POST /api/command/confirm`
  w 60 s → plik `state/panel/cmd/<id>.json` → `hoststat.py` (co 3 s) wykonuje tylko nazwy ze swojej listy, pisze
  `farma-botow/data/logs/commands.jsonl`. Limity: jedna w kolejce, ważna 5 min, 20/h. `pause` = `farma-botow/data/control.json`
  (bot czyta przed każdym wejściem; wstrzymuje tylko NOWE wejścia; zepsuty plik = pauza). Nowa komenda = wpis
  w `services/panel/commands.json` + funkcja w `RUNNERS` w `hoststat.py`. Transakcji (`exit`, `unwrap`) celowo nie ma.
- `findol-backup` to cron pm2 (03:15), `stopped` jest normalne. `titler` to samo API (404 na `/`).
- Caddy: token `secrets/caddy.env` (tylko DNS `kubaplas.pl`, filtr IP: działa z IPv4 serwera, z IPv6 Cloudflare
  zwraca 429/971 — dlatego Caddy jest w sieci bridge). Rekord A `panel` → `100.88.160.107` bez proxy. Po restarcie
  serwera Docker może wstać przed `tailscale0`; polityka restartu ponawia. Nie wypisuj tokenu.
- Telefon: aplikacja Tailscale, wejść na adres, iOS „Do ekranu początkowego”, otworzyć z ikony, „Włącz na tym urządzeniu”,
  „Wyślij test”.
