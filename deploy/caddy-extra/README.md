# Sites extras no Caddy

Cada arquivo `*.caddy` desta pasta entra no Caddyfile (`import /etc/caddy/extra/*.caddy`)
e ganha HTTPS automático como o painel. Os `*.caddy` ficam fora do git: são da máquina.
Sem nenhum arquivo aqui, nada muda.

Exemplo (Grafana do monitoramento, em outro projeto do Docker ligado à rede lumio_default):

    grafana.{$LUMIO_DOMAIN} {
        encode zstd gzip
        reverse_proxy monitoring-grafana-1:3000
    }

Depois de criar ou mudar um arquivo: `docker compose -f docker-compose.yml -f docker-compose.prod.yml restart caddy`.
