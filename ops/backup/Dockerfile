# syntax=docker/dockerfile:1
#
# Servicio programado de copias de seguridad de la base del piloto (plan M-4).
#
# Imagen oficial de PostgreSQL: aporta pg_dump, pg_restore y psql de la misma
# familia que el servidor, sin instalar clientes de terceros. age cifra el
# volcado y awscli lo sube a R2 (S3 compatible). El contenedor arranca, hace una
# copia y termina; la periodicidad la pone Railway (railway.json).
FROM postgres:18-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends age awscli ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY backup.sh restore.sh entrypoint.sh /usr/local/bin/
RUN chmod 0755 /usr/local/bin/backup.sh /usr/local/bin/restore.sh /usr/local/bin/entrypoint.sh \
    && mkdir -p /var/lib/c2pro-backup \
    && chown postgres:postgres /var/lib/c2pro-backup \
    && chmod 700 /var/lib/c2pro-backup

USER postgres
WORKDIR /var/lib/c2pro-backup
ENV BACKUP_WORKDIR=/var/lib/c2pro-backup \
    TZ=UTC

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
