#!/bin/sh
# Inicialização do container da API: chave de criptografia local + migrações do banco.
set -e
KEY_FILE=/data/chave-criptografia.key
if [ -z "$CI_ENCRYPTION_KEY" ]; then
  if [ ! -s "$KEY_FILE" ]; then
    echo "Gerando a chave de criptografia local em $KEY_FILE (faça backup dela junto com o banco)."
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" > "$KEY_FILE"
    chmod 600 "$KEY_FILE"
  fi
  CI_ENCRYPTION_KEY=$(cat "$KEY_FILE")
  export CI_ENCRYPTION_KEY
fi
alembic upgrade head
exec "$@"
