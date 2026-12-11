#!/usr/bin/env bash
set -euo pipefail
cd "$HOME/infra-notices"
umask 077
if [[ ! -e .env.notices ]]; then
    notice_password=$(openssl rand -hex 32)
    [[ -n "$notice_password" ]]
    set -o noclobber
    printf 'NOTICES_DB_PASSWORD=%s\n' "$notice_password" > .env.notices
    set +o noclobber
    unset notice_password
fi
chmod 600 .env.notices
sudo -n docker compose --env-file .env.notices config --quiet
sudo -n docker compose --env-file .env.notices up --build -d --wait
date -u +'%Y-%m-%dT%H:%M:%SZ'
