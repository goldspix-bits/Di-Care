#!/bin/sh
# Make the settings, passwords and certificates of a new installation:
#   sh secrets.sh care.example login.care.example
# It never changes what exists.
set -eu
cd "$(dirname "$0")"
[ $# -eq 2 ] || { echo "Give two names: one for the application, one for the sign-in" >&2; exit 2; }
care=$1 login=$2
for name in "$care" "$login"; do
	case $name in
	*[!a-z0-9.-]* | .* | *. | -* | '') echo "This is no host name: $name" >&2; exit 2 ;;
	esac
done
[ "$care" != "$login" ] || { echo "The two names must differ" >&2; exit 2; }
for file in .env config/care.json certs/ca.crt certs/site.key; do
	[ ! -e "$file" ] || { echo "$file exists already. Nothing was changed." >&2; exit 1; }
done
umask 077
release=$(sed -n 's/^RELEASE = "\(.*\)"$/\1/p' ../../app/release.py)
random() { openssl rand -hex 32; }
mkdir -p certs config

# A certificate authority of your own. Replace the files with your real ones if you
# have them. Give the devices certs/ca.crt, and never certs/ca.key.
openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 825 \
	-subj "/CN=Di-Care $care" -keyout certs/ca.key -out certs/ca.crt \
	-addext "basicConstraints=critical,CA:TRUE" \
	-addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
openssl req -newkey rsa:3072 -sha256 -nodes -subj "/CN=$care" \
	-keyout certs/site.key -out certs/site.csr 2>/dev/null
printf '%s\n' "subjectAltName=DNS:$care,DNS:$login" "basicConstraints=CA:FALSE" \
	"extendedKeyUsage=serverAuth" >certs/site.ext
openssl x509 -req -sha256 -days 397 -in certs/site.csr -CA certs/ca.crt \
	-CAkey certs/ca.key -CAcreateserial -extfile certs/site.ext \
	-out certs/site.crt 2>/dev/null
rm certs/site.csr certs/site.ext
# The service reads these two. They hold no secret.
sed -e "s/care\.example/$care/" -e "s/login\.example/$login/" care.example.json >config/care.json
chmod 755 config certs
chmod 644 config/care.json certs/ca.crt

cat >.env <<E
DI_CARE_RELEASE=$release
CARE_HOST=$care
LOGIN_HOST=$login
OWNER_DB_PASSWORD=$(random)
KEYCLOAK_DB_PASSWORD=$(random)
APP_DB_PASSWORD=$(random)
USAGE_DB_PASSWORD=$(random)
JOBS_DB_PASSWORD=$(random)
SIGN_IN_PASSWORD=$(random)
E
echo "Made .env, config/care.json and certs. Keep .env and certs/ca.key secret."
