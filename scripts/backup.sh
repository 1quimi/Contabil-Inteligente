#!/usr/bin/env bash
# Gera backup do banco e da chave de criptografia na pasta backups/.
# Guarde os dois arquivos juntos e em local seguro: sem a chave, CPFs e certificados criptografados ficam ilegíveis.
set -e
cd "$(dirname "$0")/.."
mkdir -p backups
STAMP=$(date +%Y%m%d-%H%M%S)
docker compose exec -T db pg_dump -U contabil -Fc contabil > "backups/contabil-$STAMP.dump"
docker compose exec -T api cat /data/chave-criptografia.key > "backups/chave-criptografia-$STAMP.key"
chmod 600 "backups/chave-criptografia-$STAMP.key"
echo "Backup salvo em backups/contabil-$STAMP.dump e backups/chave-criptografia-$STAMP.key"
