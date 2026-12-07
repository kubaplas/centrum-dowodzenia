# centrum-dowodzenia — Centrum Dowodzenia: panel www, powiadomienia, monitoring serwera

Właściciel (Kuba) pisze po polsku i oczekuje odpowiedzi po polsku. **Uwaga na nazwy:** „centrum” bez dopisku to
dawna nazwa repo z botami (`kubaplas/farma-botow`, dawniej `centrum`); na serwerze boty mogą jeszcze leżeć w
`~/Projekty/centrum` (projekt Dockera `centrum`), stąd `CENTRUM_DIR`/`CENTRUM_DATA`. Wydzielone 2026-12-07 z `kubaplas/centrum`
(historia `services/panel` i `services/caddy` przeniesiona). Boty handlujące na Casprze zostały w repo botów; ich
`CLAUDE.md` opisuje boty, klucz konta i zasady transakcji (każda transakcja = osobna zgoda właściciela).

## Rozwój i wdrożenie

Kod piszą sesje Claude Code w chmurze na gałęziach `claude/*`, z PR. **Każdy commit na `main` wdraża się sam**
(decyzja właściciela): na serwerze pm2 `centrum-dowodzenia-deployer` — ten sam `deployer.py` co w centrum
(`~/Projekty/centrum/services/deployer/`, opis w jego README), uruchomiony z `DEPLOY_REPO=~/Projekty/centrum-dowodzenia`.
Co minutę: `git fetch` (deploy key tylko do odczytu w `~/.config/centrum-dowodzenia-deploy/`), sprawdzenie składni z `deploy.json`,
`git pull --ff-only`, przebudowa zmienionych usług; panel ma health check i wraca do ostatniego dobrego obrazu.
Zmiana `hoststat.py`/`commands.json` restartuje pm2 `panel-hoststat`. Log: `~/Projekty/centrum/data/logs/deploy-panel.jsonl`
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

Panel montuje tylko do odczytu `~/Projekty/centrum/data` (`CENTRUM_DATA`): logi botów (`bot`, `scspr`, `xarb`, `watch`,
`flop`, `deploy`, `deploy-panel`, `commands`), `state.json`, `scspr-unstakes.json`, `flop*.json`, `host.json`.
**Format tych logów to umowa z repo centrum**: zmiana nazwy zdarzenia w bocie wymaga zmiany tutaj.

- `hoststat.py` (`CENTRUM_DIR`, domyślnie `~/Projekty/centrum`): co minutę pisze `centrum/data/host.json` — pm2 (bez
  zmiennych środowiskowych), `docker compose ps` obu projektów, strony (każdy vhost z `~/www/nginx-config/*.kubaplas.pl`;
  `/health`, gdy vhost ma taką `location`), dysk/RAM, co 5 min `bot status` (w katalogu centrum), co 10 min `claude auth status`.
- Stan (klucz VAPID, subskrypcje, offsety alarmów, kolejka komend `cmd/`) w `state/panel/`. Subskrypcje push są per
  domena: przeniesienie stanu zachowuje telefon. Panel nie ma klucza ani gniazd Dockera/pm2.
- Powiadomienia: alarmy obserwatora, `enter-done`/`exit-done`, błędy botów, padnięte usługi (po 2 sprawdzeniach),
  brak ticków bota > 45 min, dysk > 90%, wygasające logowanie Claude, wdrożenia obu repo. POST wymaga nagłówka `X-Panel: 1`.
- **Komendy:** `status`, `pause`, `resume`. Przycisk → `POST /api/command` → potwierdzenie → `POST /api/command/confirm`
  w 60 s → plik `state/panel/cmd/<id>.json` → `hoststat.py` (co 3 s) wykonuje tylko nazwy ze swojej listy, pisze
  `centrum/data/logs/commands.jsonl`. Limity: jedna w kolejce, ważna 5 min, 20/h. `pause` = `centrum/data/control.json`
  (bot czyta przed każdym wejściem; wstrzymuje tylko NOWE wejścia; zepsuty plik = pauza). Nowa komenda = wpis
  w `services/panel/commands.json` + funkcja w `RUNNERS` w `hoststat.py`. Transakcji (`exit`, `unwrap`) celowo nie ma.
- `findol-backup` to cron pm2 (03:15), `stopped` jest normalne. `titler` to samo API (404 na `/`).
- Caddy: token `secrets/caddy.env` (tylko DNS `kubaplas.pl`, filtr IP: działa z IPv4 serwera, z IPv6 Cloudflare
  zwraca 429/971 — dlatego Caddy jest w sieci bridge). Rekord A `panel` → `100.88.160.107` bez proxy. Po restarcie
  serwera Docker może wstać przed `tailscale0`; polityka restartu ponawia. Nie wypisuj tokenu.
- Telefon: aplikacja Tailscale, wejść na adres, iOS „Do ekranu początkowego”, otworzyć z ikony, „Włącz na tym urządzeniu”,
  „Wyślij test”.
