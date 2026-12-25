#!/usr/bin/env bash
# Publishes Camp Desk (campdesk/) on Vercel with today's unit files. Used by wa-camp.yml after each list and by
# campdesk-web.yml. Does nothing when the live page already has the same files, logins and code.
set -euo pipefail
export PROJECT="${PROJECT:-sanchu-campdesk}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SITE="$(dirname "$ROOT")/$PROJECT"          # the folder name becomes the Vercel project name
[ -n "${VERCEL_TOKEN:-}" ] || { echo "::error::Add the VERCEL_TOKEN repository secret to publish on Vercel."; exit 1; }

rm -rf "$SITE"; mkdir -p "$SITE"; cp -r "$ROOT/campdesk/." "$SITE/"
CAMPDESK_ENV="$(mktemp)"; export CAMPDESK_ENV
cd "$ROOT"; python tools/camp_portal.py pack "$SITE"
# shellcheck disable=SC1090
. "$CAMPDESK_ENV"; rm -f "$CAMPDESK_ENV"
[ "$PUBLISH" = "yes" ] || exit 0

cd "$SITE"
scope=(); if [ -n "${VERCEL_SCOPE:-}" ]; then scope=(--scope "$VERCEL_SCOPE"); fi
npx --yes vercel@65.2.0 --version >/dev/null
url=""
for try in 1 2 3; do                          # Vercel sometimes hangs: 4 minutes per try
  url=$(timeout 240 npx --yes vercel@65.2.0 deploy --prod --yes --token "$VERCEL_TOKEN" "${scope[@]}" \
        --env CAMP_KEY="$CAMP_KEY" --env SESSION_KEY="$SESSION_KEY") && break
  echo "Vercel try $try did not finish - trying again"; url=""
done
rm -rf "$SITE/api/_data"
[ -n "$url" ] || { echo "::error::Vercel did not publish after 3 tries"; exit 1; }
echo "Published: https://$PROJECT.vercel.app"

cd "$ROOT"
python tools/camp_portal.py check
python tools/camp_portal.py clean || echo "::warning::old versions were not removed"
