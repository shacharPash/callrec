#!/bin/bash
#
# Creates the free self-signed certificate that CallRec releases are signed with, in the login keychain, and lets
# codesign use its key without asking. Run it once, in Terminal, on the Mac that builds releases: it asks for your
# login keychain password once. Builds signed with it keep the same identity, so macOS keeps the Microphone and
# System Audio Recording permissions across updates. Keep a backup of the identity (Keychain Access, export the
# certificate with its key as .p12): a release signed with another certificate makes every Mac ask again.
#
# Usage: app/create-signing-cert.sh ["certificate name"]
# Prints the certificate's SHA-256, which release.sh pins in install.sh.

set -euo pipefail

NAME="${1:-shacharPash Code Signing}"
KEYCHAIN="$HOME/Library/Keychains/login.keychain-db"
KEY_LABEL="Imported Private Key"
DAYS=7300
OPENSSL=/usr/bin/openssl

die() { printf '\nError: %s\n' "$1" >&2; exit 1; }

# security import labels every imported key "Imported Private Key", so the key of this certificate shares its label
# with the keys of other imported identities. Count those keys, and those codesign may already use without asking.
labeled_keys() {
  security dump-keychain -a "$KEYCHAIN" 2>/dev/null \
    | awk -v label="0x00000001 <blob>=\"$KEY_LABEL\"" -v want="$1" '
        BEGIN { RS = "keychain: " }
        index($0, label) { n++; if ($0 ~ /description: apple-tool:, apple:\n/) silent++ }
        END { print (want == "silent" ? silent + 0 : n + 0) }'
}

if security find-certificate -c "$NAME" "$KEYCHAIN" >/dev/null 2>&1; then
  echo "Certificate '$NAME' is already in the login keychain."
else
  [ "$(labeled_keys all)" = "$(labeled_keys silent)" ] \
    || die "The login keychain has keys labeled '$KEY_LABEL' that codesign cannot use without asking. This script would change them too; set the new key's partition list by hand."
  WORK="$(mktemp -d)"
  trap 'rm -rf "$WORK"' EXIT
  umask 077
  cat > "$WORK/cert.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
x509_extensions = ext
[dn]
CN = $NAME
[ext]
basicConstraints = critical, CA:false
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
subjectKeyIdentifier = hash
EOF
  "$OPENSSL" req -x509 -newkey rsa:3072 -nodes -sha256 -days "$DAYS" -config "$WORK/cert.cnf" \
    -keyout "$WORK/key.pem" -out "$WORK/cert.pem" 2>/dev/null || die "Could not create the certificate."
  P12_PASS="$("$OPENSSL" rand -hex 24)"
  export P12_PASS
  "$OPENSSL" pkcs12 -export -inkey "$WORK/key.pem" -in "$WORK/cert.pem" -name "$NAME" \
    -passout env:P12_PASS -out "$WORK/identity.p12" || die "Could not package the certificate."
  security import "$WORK/identity.p12" -k "$KEYCHAIN" -f pkcs12 -P "$P12_PASS" -T /usr/bin/codesign >/dev/null \
    || die "Could not import the certificate into the login keychain."
  echo "Created '$NAME' in the login keychain (valid for $DAYS days)."
fi

ALL="$(labeled_keys all)"
SILENT="$(labeled_keys silent)"
if [ "$SILENT" != "$ALL" ]; then
  [ "$((ALL - SILENT))" = "1" ] \
    || die "$((ALL - SILENT)) keys labeled '$KEY_LABEL' need codesign access, expected only this certificate's. Set its partition list by hand."
  # Every other key with this label already has exactly this list, so only the new key changes.
  echo "Letting codesign use the key without asking. Enter your login keychain password when asked."
  security set-key-partition-list -S apple-tool:,apple: -s -t private -l "$KEY_LABEL" "$KEYCHAIN" >/dev/null \
    || die "Could not update the key's partition list."
fi
[ "$(labeled_keys silent)" = "$(labeled_keys all)" ] || die "The key's partition list was not updated."
echo "codesign can sign with '$NAME' without asking."

security find-certificate -c "$NAME" -Z "$KEYCHAIN" | awk '/SHA-256 hash:/ {print "SHA-256: " $3}'
