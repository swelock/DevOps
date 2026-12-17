#!/usr/bin/env bash
# Only for the disposable Ubuntu VM allocated to this job. Never a developer host.
set -euo pipefail
[[ "$RUNNER_ENVIRONMENT" == github-hosted && "$RUNNER_OS" == Linux ]]
root=/opt/campus-release
work="$RUNNER_TEMP/campus"
evidence="$GITHUB_WORKSPACE/reports/staging"
export REGISTRY_CONFIG_DIR="$work/registry"
export REGISTRY_CA_FILE="$REGISTRY_CONFIG_DIR/certs/domain.crt"
export REGISTRY_USERNAME=publisher
export PATH="$work/venv/bin:$PATH"
umask 077

play() {
    (cd infra && ansible-playbook -i inventory/hosts.yml site.yml --limit staging \
        -c local -e ansible_python_interpreter=/usr/bin/python3 -e "@$work/settings.json" \
        --vault-password-file "$work/vault-pass" -e "@$work/vault.yml" "$@")
}

publish() {
    GITHUB_SHA="$1" GITHUB_OUTPUT="$work/$1.out" REGISTRY_PASSWORD="$(cat "$work/password")" \
        bash ci/publish.sh "$2"
    cut -d= -f2 "$work/$1.out" > "$work/$1.digest"
}

deploy() {
    ssh -T -i "$work/key" -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
        -o UserKnownHostsFile="$work/known_hosts" campus-deploy@127.0.0.1 \
        "deploy $1 $(cat "$work/$1.digest")"
}

verify() {
    sudo python3 -I "$root/release.py" verify
    curl -fsS http://127.0.0.1:18080/version | jq -e --arg sha "$1" 'select(.revision == $sha)'
}

case "$1" in
    provision)
        test ! -e "$root"
        mkdir -p "$work" "$evidence" "$REGISTRY_CONFIG_DIR"/{auth,certs}
        python3 -m venv "$work/venv"
        python -m pip install -q ansible==12.3.0 ansible-core==2.19.11 bcrypt==4.3.0
        ssh-keygen -q -t ed25519 -N '' -f "$work/key"
        openssl req -x509 -newkey rsa:3072 -nodes -days 1 -subj /CN=registry.campus.test \
            -addext subjectAltName=DNS:registry.campus.test -keyout "$REGISTRY_CONFIG_DIR/certs/domain.key" \
            -out "$REGISTRY_CA_FILE" 2>/dev/null
        python - "$work" <<'PY'
import bcrypt, json, secrets, sys
from pathlib import Path

work = Path(sys.argv[1])
def token():
    return secrets.token_hex(32)

publisher, reader = token(), token()
(work / 'password').write_text(publisher)
(work / 'vault-pass').write_text(token())
with (work / 'registry/auth/htpasswd').open('wb') as out:
    for name, password in [(b'publisher', publisher), (b'consumer', reader)]:
        out.write(name + b':' + bcrypt.hashpw(password.encode(), bcrypt.gensalt()) + b'\n')
(work / 'settings.json').write_text(json.dumps(dict(
    campus_deploy_public_key=(work / 'key.pub').read_text().strip(),
    campus_registry_ca=(work / 'registry/certs/domain.crt').read_text(),
    campus_registry_ip='127.0.0.1', campus_ssh_source='127.0.0.1/32',
    # The hosted VM already ships Docker CE. Do not mix it with Ubuntu docker.io.
    campus_packages=['openssh-server', 'ufw', 'ca-certificates'],
)))
(work / 'vault.yml').write_text(json.dumps(dict(
    campus_registry_read_user='consumer', campus_registry_read_password=reader,
    campus_smoke_username='campus-healthcheck', campus_smoke_password=token(),
    campus_secret_key=token(), campus_grafana_password=token(),
    campus_database_password=token(), campus_postgres_password=token(),
)))
PY
        ansible-vault encrypt --vault-password-file "$work/vault-pass" "$work/vault.yml"
        docker compose version
        play -e campus_provision_only=true | tee "$evidence/provision.log"
        awk '{print "127.0.0.1", $1, $2}' /etc/ssh/ssh_host_ed25519_key.pub > "$work/known_hosts"
        sudo ufw status | grep 'Status: active'
        docker compose -f ci/registry/compose.yaml up -d
        ;;
    publish)
        if [[ -n "${BASELINE_SHA:-}" ]]; then publish "$BASELINE_SHA" "$work/base"; fi
        publish "$GITHUB_SHA" "$work/candidate"
        ;;
    release)
        if [[ -n "${BASELINE_SHA:-}" ]]; then
            deploy "$BASELINE_SHA"
            verify "$BASELINE_SHA"
            bash ci/observe.sh before "$BASELINE_SHA"
        fi
        deploy "$GITHUB_SHA"
        verify "$GITHUB_SHA"
        sudo cat "$root/state.json" > "$evidence/releases.json"
        bash ci/observe.sh after "$GITHUB_SHA"
        ;;
    reconcile)
        play | tee "$evidence/service.log"
        play | tee "$evidence/repeat.log"
        grep -Eq '^campus-staging +: .*changed=0 ' "$evidence/repeat.log"
        sudo chmod 0640 "$root/smoke.json"
        sudo stat -c '%a %U:%G' "$root/smoke.json"
        play | tee "$evidence/repair.log"
        test "$(sudo stat -c '%a %U:%G' "$root/smoke.json")" = '600 root:root'
        sudo stat -c '%a %U:%G' "$root/smoke.json"
        verify "$GITHUB_SHA"
        ;;
    rollback)
        if [[ -n "${BASELINE_SHA:-}" ]]; then
            sudo python3 -I "$root/release.py" rollback
            verify "$BASELINE_SHA"
            deploy "$GITHUB_SHA"
        fi
        verify "$GITHUB_SHA"
        ;;
    *) exit 2 ;;
esac
