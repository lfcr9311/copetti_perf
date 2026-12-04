#!/usr/bin/env bash
# Define (ou troca) o usuario e a senha da pagina inicial. Rode no servidor:
#     bash ~/fortran/deploy/senha_inicio.sh
# Grava no .env so o hash da senha (bcrypt, em base64) e reinicia o Caddy.
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
[ -f .env ] || { echo "Falta o $DIR/.env" >&2; exit 1; }

read -rp "Usuário [operacoes]: " usuario
usuario="${usuario:-operacoes}"
[[ "$usuario" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "Use só letras, números, ponto, hífen ou sublinhado." >&2; exit 1; }
read -rsp "Senha: " senha; echo
read -rsp "Repita a senha: " senha2; echo
[ -n "$senha" ] || { echo "Senha vazia." >&2; exit 1; }
[ "$senha" = "$senha2" ] || { echo "As senhas não conferem." >&2; exit 1; }

hash=$(printf '%s\n' "$senha" | docker run --rm -i caddy:2 caddy hash-password | tr -d '\r\n' | base64 -w0)

grep -v -e '^INICIO_USUARIO=' -e '^INICIO_SENHA_HASH=' .env > .env.novo || true
printf 'INICIO_USUARIO=%s\nINICIO_SENHA_HASH=%s\n' "$usuario" "$hash" >> .env.novo
chmod --reference=.env .env.novo
mv .env.novo .env

docker compose up -d caddy
echo "Pronto: a página inicial pede o usuário \"$usuario\" e a senha nova."
