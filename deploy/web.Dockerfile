# The Caddyfile is part of the image, so a new deployment always uses the new one.
FROM caddy:2.11-alpine
COPY deploy/Caddyfile /etc/caddy/Caddyfile
