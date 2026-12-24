#!/bin/bash
# Runs once, when the database is empty. A restore brings its own logins.
set -euo pipefail
sql() { psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres "$@"; }
sql -c "CREATE DATABASE openfga"
if [ -n "${DI_CARE_EMPTY:-}" ]; then
	sql -c "CREATE DATABASE keycloak"
	exit
fi
sql -v password="$KEYCLOAK_DB_PASSWORD" <<'S'
CREATE ROLE keycloak LOGIN PASSWORD :'password';
CREATE DATABASE keycloak OWNER keycloak;
S
