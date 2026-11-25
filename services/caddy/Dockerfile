# Caddy with the Cloudflare DNS plugin (certificates via DNS-01, so the panel never has to be reachable from the internet).
FROM caddy:2-builder AS build
RUN xcaddy build --with github.com/caddy-dns/cloudflare

FROM caddy:2
COPY --from=build /usr/bin/caddy /usr/bin/caddy
COPY Caddyfile /etc/caddy/Caddyfile
