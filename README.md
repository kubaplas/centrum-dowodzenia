# centrum-dowodzenia

Centrum Dowodzenia na `https://panel.kubaplas.pl` (tylko w tailnecie): status botów z `kubaplas/centrum`, usług pm2
i Dockera, stron i serwera, powiadomienia Web Push i kilka komend (pauza bota). Szczegóły i zasady w `CLAUDE.md`.

```
compose.yaml            panel + caddy (projekt Dockera `centrum-dowodzenia`)
deploy.json             co sprawdza i restartuje centrum-dowodzenia-deployer
services/panel/         app.py (serwer www + alarmy), static/, commands.json, hoststat.py (pm2 na hoście), traffic.py (ruch z logów nginxa)
services/caddy/         HTTPS z certyfikatem przez Cloudflare DNS-01
```

Ręcznie na serwerze: `cd ~/Projekty/centrum-dowodzenia && docker compose ps`, `docker compose logs -f panel`, `pm2 logs panel-hoststat`.
Wdrożenie: commit na `main` (zrobi je `centrum-dowodzenia-deployer`). Wstrzymanie wdrożeń: `data/control-deploy.json` `{"paused": true}`.
