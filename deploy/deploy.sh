#!/usr/bin/env bash
# Puts one commit on the server and waits until it is healthy.
#
#   DEPLOY_SERVER=user@host DEPLOY_KEY=~/.ssh/key deploy/deploy.sh [commit]
#
# Without a commit it takes main from GitHub. An older commit works too, but the
# database keeps its newer tables.
set -euo pipefail

: "${DEPLOY_SERVER:?for example deploy@203.0.113.5}"
cd "$(git rev-parse --show-toplevel)"
git fetch --quiet origin
commit=$(git rev-parse --short "${1:-origin/main}")
ssh=(ssh -o StrictHostKeyChecking=yes ${DEPLOY_KEY:+-i "$DEPLOY_KEY" -o IdentitiesOnly=yes})

echo "Sending $commit"
git archive --format=tar "$commit" backend frontend deploy |
  "${ssh[@]}" "$DEPLOY_SERVER" 'set -e; cd ~/golden-hour; rm -rf next; mkdir next; tar -x -C next'

# The script comes in as an argument, so that no command in it can read the rest of it.
"${ssh[@]}" "$DEPLOY_SERVER" bash -c "'
  set -euo pipefail
  cd ~/golden-hour
  export GIT_COMMIT=$commit
  compose() { docker compose --env-file .env -f \"\$1/deploy/compose.yaml\" \"\${@:2}\"; }

  # Migrations only go forward, so this is the way back. The first time there is no database.
  backup() {
    mkdir -p backups
    chmod 700 backups
    file=backups/\$(date -u +%Y%m%d-%H%M%S)-before-$commit.sql.gz
    compose current up -d --wait db
    (umask 077; compose current exec -T db pg_dump -U postgres golden_hour </dev/null | gzip >\"\$file.part\")
    mv \"\$file.part\" \"\$file\"
    ls -1t backups/*.sql.gz | tail -n +6 | xargs -r rm -f
    echo \"Saved the database in \$file\"
  }

  compose next build --quiet
  if [ -d current ]; then backup; fi
  compose next run --rm -T api alembic upgrade head
  rm -rf previous; if [ -d current ]; then mv current previous; fi; mv next current
  compose current up -d --wait --wait-timeout 90 --remove-orphans
  docker image prune --force >/dev/null
  compose current ps --format \"table {{.Service}}\t{{.Status}}\"
'"
