#!/usr/bin/env bash
# Save the public CA chain a gateway presents, so agent containers can trust it
# (agents.<name>.extra_ca_file). Only CA certificates are kept, not the leaf.
#   scripts/fetch_gateway_ca.sh gateway.example.com data/gateway_ca.pem
set -euo pipefail
host=${1:?host}
out=${2:-data/gateway_ca.pem}
mkdir -p "$(dirname "$out")"
echo | openssl s_client -connect "$host:443" -servername "$host" -showcerts 2>/dev/null |
  python3 -c '
import re, sys
certs = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", sys.stdin.read(), re.S)
if len(certs) < 2:
    sys.exit("server sent no CA certificates")
sys.stdout.write("\n".join(certs[1:]) + "\n")
' > "$out"
openssl crl2pkcs7 -nocrl -certfile "$out" | openssl pkcs7 -print_certs -noout | grep subject
echo "-> $out"
