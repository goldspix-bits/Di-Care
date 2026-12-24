#!/bin/sh
# Point the settings of an installation at the release in this folder. Run it after
# you copied .env, config and certs from the earlier one. See README.md.
set -eu
cd "$(dirname "$0")"
[ -f .env ] || { echo "Copy .env, config and certs here first" >&2; exit 1; }
release=$(sed -n 's/^RELEASE = "\(.*\)"$/\1/p' ../../app/release.py)
before=$(sed -n 's/^DI_CARE_RELEASE=//p' .env)
sed "s/^DI_CARE_RELEASE=.*/DI_CARE_RELEASE=$release/" .env >.env.new
chmod 600 .env.new
mv .env.new .env
echo "This installation goes from $before to $release at its next start."
