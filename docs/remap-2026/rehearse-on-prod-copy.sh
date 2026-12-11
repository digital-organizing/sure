#!/bin/sh
# Rehearse the release and the recode on a copy of prod, on appserver, so the data
# never leaves the servers. Restores a nightly backup of prod into a throwaway
# Postgres and runs the new image against it: migrate, dry run, commit, check.
# Prod and its database are not touched.
#
# 1. The backup, from maintenance straight to appserver over the internal network
#    (restic snapshots of /postgres.psql.sure.dump: see "Restoring" in sure-infra):
#
#   ssh debian@maintenance 'sudo bash -s' <<'EOF'
#   set -euo pipefail; set -a; . /etc/sure-backup/backup.env; set +a
#   restic dump --host maintenance --path /postgres.psql.sure.dump e8d14d02 /postgres.psql.sure.dump |
#     ssh -i /etc/sure-backup/id_ed25519 -o BatchMode=yes -o UserKnownHostsFile=/etc/sure-backup/known_hosts \
#       debian@192.168.12.209 'mkdir -p -m 700 /home/debian/sure/rehearsal && cat > /home/debian/sure/rehearsal/prod.dump'
#   EOF
#
# 2. This script and the sheet to appserver, and run it:
#
#   scp docs/remap-2026/rehearse-on-prod-copy.sh docs/remap-2026/SURE_Remap_2026_confirmed.xlsx \
#       debian@appserver-sure:/home/debian/sure/rehearsal/
#   ssh debian@appserver-sure 'cd /home/debian/sure/rehearsal && sh rehearse-on-prod-copy.sh SURE_Remap_2026_confirmed.xlsx'
#
# Reports land in /home/debian/sure/rehearsal/. KEEP=1 leaves the copy running to look
# at it (docker exec -it sure-rehearsal-db psql -U postgres sure), run it again
# without KEEP to clean up. The dump is deleted at the end either way.
set -eu

SHEET=$(realpath "${1:?usage: $0 SURE_Remap_2026_confirmed.xlsx}")
IMAGE=${IMAGE:-ghcr.io/digital-organizing/sure:dev}
PROD_ENV=/home/debian/sure/prod/.env
DIR=/home/debian/sure/rehearsal
NET=sure-rehearsal
DB=sure-rehearsal-db
REDIS=sure-rehearsal-redis

log() { echo "[$(date -u +%H:%M:%S) UTC] $*"; }

cleanup() {
    if [ "${KEEP:-0}" = 1 ]; then
        log "KEEP=1: copy left running, run the script again without KEEP to clean up"
        return
    fi
    docker rm -fv "$DB" "$REDIS" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    # The dump and the env hold prod data and secrets, the reports do not.
    rm -f "$DIR/prod.dump" "$DIR/rehearsal.env" "$DIR/remap.xlsx"
}
trap cleanup EXIT

# Leftovers of an earlier run
docker rm -fv "$DB" "$REDIS" >/dev/null 2>&1 || true
docker network rm "$NET" >/dev/null 2>&1 || true

mkdir -p "$DIR"
chmod 700 "$DIR"
cd "$DIR"
cp "$SHEET" remap.xlsx
chmod 644 remap.xlsx

log "pulling $IMAGE and postgres:17"
docker pull -q "$IMAGE" >/dev/null
docker pull -q postgres:17 >/dev/null
log "image $(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$IMAGE")"

# 1. The backup, fetched from maintenance beforehand (see the top)
[ -s prod.dump ] || {
    log "no $DIR/prod.dump, fetch the backup first (see the top of this script)"
    exit 1
}
log "backup: $(du -h prod.dump | cut -f1), $(docker run --rm -i postgres:17 pg_restore --list <prod.dump | grep -m1 'Archive created at')"

# 2. Throwaway Postgres and Redis on their own network
docker network create "$NET" >/dev/null
docker run -d --name "$REDIS" --network "$NET" redis:latest >/dev/null
docker run -d --name "$DB" --network "$NET" -e POSTGRES_PASSWORD=rehearsal postgres:17 >/dev/null
until docker exec "$DB" pg_isready -q -h 127.0.0.1 -U postgres; do sleep 1; done
docker exec "$DB" createdb -U postgres sure
log "restoring"
docker exec -i "$DB" pg_restore -U postgres -d sure --no-owner --no-acl <prod.dump 2>restore-errors.txt ||
    log "pg_restore reported $(grep -c 'error:' restore-errors.txt) errors, see restore-errors.txt"

# 3. The app against the copy: prod settings, but nothing reaches prod, clients or Sentry
sed -E \
    -e "s#^DATABASE_URL=.*#DATABASE_URL=psql://postgres:rehearsal@$DB:5432/sure#" \
    -e "s#^REDIS_HOST=.*#REDIS_HOST=$REDIS#" \
    -e 's#^SENTRY_DSN=.*#SENTRY_DSN=#' \
    -e 's#^SMSUP_API_TOKEN=.*#SMSUP_API_TOKEN=#' \
    -e 's#^EMAIL_URL=.*#EMAIL_URL=consolemail://#' \
    -e 's#^S3_(ACCESS_KEY|SECRET_KEY|ENDPOINT)=.*#S3_\1=#' \
    "$PROD_ENV" >rehearsal.env
chmod 644 rehearsal.env
grep -q "^DATABASE_URL=psql://postgres:rehearsal@$DB" rehearsal.env || {
    log "DATABASE_URL not replaced, stopping"
    exit 1
}

app() {
    docker run --rm --network "$NET" \
        -v "$DIR/rehearsal.env:/home/app/web/.env:ro" \
        -v "$DIR/remap.xlsx:/tmp/remap.xlsx:ro" \
        "$IMAGE" "$@"
}

log "pending migrations: $(app python manage.py showmigrations --plan | grep -c '\[ \]')"
start=$(date +%s)
app python manage.py migrate >migrate.txt 2>&1
log "migrate: $(($(date +%s) - start)) s"

log "dry run"
app python manage.py remap_questionnaire apply /tmp/remap.xlsx >rehearsal-dry-run.txt 2>&1 || true

log "commit"
start=$(date +%s)
app python manage.py remap_questionnaire apply /tmp/remap.xlsx --commit >rehearsal-commit.txt 2>&1 || true
log "commit: $(($(date +%s) - start)) s"

left=$(app sh -c 'python manage.py remap_questionnaire template /tmp/after.xlsx >/dev/null &&
    python manage.py remap_questionnaire apply /tmp/after.xlsx' | grep -c -- '->' || true)

# 4. Verdict
ok=1
check() { if eval "$2"; then echo "  ok    $1"; else echo "  FAIL  $1"; ok=0; fi; }
echo
echo "Checks:"
check "dry run ends with 'Dry run, nothing was saved.'" "tail -1 rehearsal-dry-run.txt | grep -q 'Dry run, nothing was saved'"
check "commit ends with 'Saved.'" "tail -1 rehearsal-commit.txt | grep -q '^Saved'"
check "no WARNING lines of the remap" "! grep -q '^WARNING:' rehearsal-dry-run.txt rehearsal-commit.txt"
check "nothing split" "! grep -q 'moved to the archived' rehearsal-commit.txt"
check "commit report equals dry run" '[ "$(sed \$d rehearsal-dry-run.txt | md5sum)" = "$(sed \$d rehearsal-commit.txt | md5sum)" ]'
check "nothing left to recode ($left)" "[ '$left' = 0 ]"
echo
[ "$ok" = 1 ] && log "rehearsal passed" || log "rehearsal FAILED, see the reports in $DIR"
