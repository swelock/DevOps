#!/usr/bin/env bash
# Ubuntu 24.04 ARM64 lab VM. Run from a reviewed Git archive as root.
set -euo pipefail
test "$EUID" = 0
test "$(uname -m)" = aarch64
root=/opt/campus-release
runner=/opt/campus-actions
seed=/var/lib/campus-bootstrap
test -s "$seed/signing.pub"
test -s "$seed/runner.tar.gz"
for account in campus-actions campus-delivery; do
  id "$account" >/dev/null 2>&1 || useradd -r -d "/opt/$account" -s /bin/bash "$account"
done
install -d -o campus-actions -g campus-actions -m 0700 "$runner"
install -d -m 0755 /etc/campus-actions /usr/local/libexec
if [[ ! -x "$runner/config.sh" ]]; then
  tar -xzf "$seed/runner.tar.gz" -C "$runner"
  cp "$runner/bin/runsvc.sh" "$runner/runsvc.sh"
  chmod +x "$runner/runsvc.sh"
  chown -R campus-actions:campus-actions "$runner"
fi
install -m 0755 deploy/runner/guard.sh /usr/local/libexec/campus-guard.sh
install -m 0755 deploy/runner/receive.sh /usr/local/sbin/campus-receive
install -m 0644 deploy/runner/campus-actions.service /etc/systemd/system/
if [[ "${CAMPUS_CONNECT_RETRY:-0}" == 1 ]]; then
  install -m 0755 deploy/runner/transport/campus-connect.py /usr/local/libexec/
  install -m 0644 deploy/runner/transport/campus-connect.service /etc/systemd/system/
  install -D -m 0644 deploy/runner/transport/transport.conf /etc/systemd/system/campus-actions.service.d/transport.conf
fi
systemctl daemon-reload
if [[ "${CAMPUS_CONNECT_RETRY:-0}" == 1 ]]; then
  systemctl enable --now campus-connect.service
fi
install -d -m 0700 "$root" "$root/docker-credentials" "$root/container" "$root/release"
install -m 0600 release/release.py compose.yaml "$root/"
install -m 0644 container/nginx.conf "$root/container/nginx.conf"
install -m 0600 release/compose.yaml "$root/release/"
# Expose the staging frontend only on the two explicit lab endpoints.
cat >>"$root/release/compose.yaml" <<'YAML'
  nginx:
    ports: !override
      - "127.0.0.1:18080:8080"
      - "172.16.114.10:18080:8080"
YAML
printf 'campus %s\n' "$(cat "$seed/signing.pub")" >"$root/allowed_signers"
install -d -m 0755 /opt/campus-delivery /opt/campus-delivery/.ssh
if [[ ! -e /etc/campus-actions/transport ]]; then
  ssh-keygen -q -N '' -t ed25519 -f /etc/campus-actions/transport
fi
chown campus-actions:campus-actions /etc/campus-actions/transport
chmod 0400 /etc/campus-actions/transport
printf 'from="127.0.0.1",restrict,command="sudo -n /usr/local/sbin/campus-receive" %s\n' "$(cat /etc/campus-actions/transport.pub)" >/opt/campus-delivery/.ssh/authorized_keys
chmod 0644 /opt/campus-delivery/.ssh/authorized_keys
awk '{print "127.0.0.1", $1, $2}' /etc/ssh/ssh_host_ed25519_key.pub >/etc/campus-actions/known_hosts
echo 'campus-delivery ALL=(root) NOPASSWD: /usr/local/sbin/campus-receive ""' >/etc/sudoers.d/campus-delivery
chmod 0440 /etc/sudoers.d/campus-delivery
visudo -cf /etc/sudoers.d/campus-delivery
umask 077
registry=/etc/campus-registry
install -d -m 0700 "$registry"/{auth,certs} /etc/docker/certs.d/127.0.0.1:5000
if [[ ! -f "$registry/certs/domain.crt" ]]; then
  openssl req -newkey rsa:3072 -nodes -x509 -days 730 -subj /CN=localhost \
    -addext subjectAltName=IP:127.0.0.1 -keyout "$registry/certs/domain.key" \
    -out "$registry/certs/domain.crt" 2>/dev/null
fi
install -m 0644 "$registry/certs/domain.crt" /etc/docker/certs.d/127.0.0.1:5000/ca.crt
python3 - <<'PY'
import bcrypt, json, secrets
from pathlib import Path
root = Path('/opt/campus-release')
reg = Path('/etc/campus-registry')
def write(path, data):
    if not path.exists():
        path.write_text(data + '\n')
write(reg/'password', secrets.token_hex(32))
password = (reg/'password').read_text().strip().encode()
write(reg/'auth/htpasswd', 'publisher:'+bcrypt.hashpw(password,bcrypt.gensalt()).decode())
write(root/'runtime.env', '\n'.join(f'{name}={secrets.token_hex(32)}' for name in
      ['POSTGRES_PASSWORD','APP_DATABASE_PASSWORD','SECRET_KEY']))
write(root/'settings.json', json.dumps(dict(project='campus-vm',port=18080,registry='127.0.0.1:5000')))
write(root/'smoke.json', json.dumps(dict(username='campus-healthcheck',password=secrets.token_hex(30))))
PY
install -m 0600 ci/registry/compose.yaml "$registry/compose.yaml"
docker compose -p campus-vm-registry -f "$registry/compose.yaml" up -d
for n in {1..20}; do
  if curl --cacert "$registry/certs/domain.crt" -s -o /dev/null -w '%{http_code}' https://127.0.0.1:5000/v2/ | grep -q 401; then break; fi
  sleep 1
done
DOCKER_CONFIG="$root/docker-credentials" docker login 127.0.0.1:5000 -u publisher --password-stdin <"$registry/password"
