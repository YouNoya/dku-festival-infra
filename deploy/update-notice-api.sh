#!/usr/bin/env bash
set -euo pipefail

staging=$1
pool_size=$2
cd "$HOME/infra-notices"
files=(
    compose.yaml
    notice-api/app.py
    notice-api/requirements.txt
    notice-api/Dockerfile
    notice-api/festival/index.html
    notice-api/festival/assets/campus-stage.webp
    notice-api/festival/assets/festival.css
    notice-api/festival/assets/festival.js
)
previous_files=()
new_files=()
for file in "${files[@]}"; do
    [[ -f "$staging/$file" ]] || { printf 'Missing release file: %s\n' "$file" >&2; exit 1; }
    if [[ -f "$file" ]]; then
        previous_files+=("$file")
    else
        new_files+=("$file")
    fi
done
compose=(sudo -n env "NOTICES_DB_POOL_SIZE=$pool_size" docker compose --env-file .env.notices)
api_id=$("${compose[@]}" ps -q api)
old_image=$(sudo -n docker inspect --format '{{.Image}}' "$api_id")
old_tag=$(sudo -n docker inspect --format '{{.Config.Image}}' "$api_id")
old_pool_size=$(python3 -c 'import json, urllib.request; print(json.load(urllib.request.urlopen("http://127.0.0.1:18080/version", timeout=3)).get("db_pool_size",0))')

tar -cf "$staging/previous.tar" "${previous_files[@]}"
# Keep a reference while Compose replaces the API container and its image tag.
rollback_tag="notice-api-rollback:${staging##*/}"
sudo -n docker tag "$old_image" "$rollback_tag"
completed=false
finish() {
    exit_status=$?
    trap - EXIT
    if [[ "$completed" != true ]]; then
        echo 'API update failed. Restoring the previous API image and source configuration.' >&2
        if ! (
            # In a conditional subshell Bash ignores errexit. Retain the backup on any failure.
            if (( ${#new_files[@]} )); then
                rm -f -- "${new_files[@]}" || exit 1
            fi
            tar -xf "$staging/previous.tar" || exit 1
            sudo -n docker tag "$rollback_tag" "$old_tag" || exit 1
            sudo -n env "NOTICES_DB_POOL_SIZE=$old_pool_size" docker compose --env-file .env.notices \
                up -d --no-deps --no-build --force-recreate --wait --wait-timeout 35 api
        ); then
            echo "API rollback needs attention. Backups: $staging/previous.tar and $rollback_tag." >&2
            exit 1
        fi
    fi
    sudo -n docker image rm --no-prune "$rollback_tag" >/dev/null
    for file in "${files[@]}" deploy/update-notice-api.sh previous.tar; do
        rm -f -- "$staging/$file"
    done
    rmdir -- "$staging/notice-api/festival/assets" "$staging/notice-api/festival" \
        "$staging/notice-api" "$staging/deploy" "$staging"
    exit "$exit_status"
}
trap finish EXIT

for file in "${files[@]}"; do
    mkdir -p -- "$(dirname -- "$file")"
    cp -- "$staging/$file" "$file"
done
"${compose[@]}" up -d --build --no-deps --wait --wait-timeout 45 api

python3 - "$pool_size" "$staging/notice-api/festival/assets/campus-stage.webp" <<'PY'
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

base = "http://127.0.0.1:18080"
for _ in range(20):
    try:
        with urlopen(base + "/health/ready", timeout=3) as response:
            if response.status == 200:
                with urlopen(base + "/version", timeout=3) as about:
                    version = json.load(about)
                if version.get("db_pool_size") != int(sys.argv[1]):
                    raise RuntimeError("The active DB pool size does not match this deployment.")
                expected = Path(sys.argv[2]).read_bytes()
                with urlopen(base + "/festival/assets/campus-stage.webp", timeout=3) as image:
                    if image.status != 200 or not expected or image.read() != expected:
                        raise RuntimeError("The served festival image differs from the release.")
                print(json.dumps({"deployed_at_utc": datetime.now(timezone.utc).isoformat(), **version}))
                break
    except (URLError, TimeoutError):
        pass
    time.sleep(0.5)
else:
    raise RuntimeError("Updated API readiness did not recover.")
PY
completed=true

