#!/usr/bin/env bash
# Dedicated lab servers only. Never flush Docker, UFW or another project's chains.
set -euo pipefail
SSH_CONNECTION=${SSH_CONNECTION:-}
role=${1:?app or db}
source_net=${2:?client CIDR or app IPv4}
admin=${3:?SSH CIDR}
case "$role" in
  app) port=8000 ;;
  db) port=5432; source_net="$source_net/32" ;;
  *) exit 2 ;;
esac
python3 - "$source_net" "$admin" "${SSH_CONNECTION%% *}" <<'PY'
from ipaddress import IPv4Address, IPv4Network
import sys
service, admin = map(IPv4Network, sys.argv[1:3])
if not service.prefixlen or not admin.prefixlen:
    raise SystemExit("Unrestricted ingress is forbidden")
if sys.argv[3] and IPv4Address(sys.argv[3]) not in admin:
    raise SystemExit("Current SSH client would lose access")
PY

rules() {
  echo '*filter'
  echo ':CAMPUS_INPUT - [0:0]'
  echo '-F CAMPUS_INPUT'
  echo '-A CAMPUS_INPUT -i lo -j ACCEPT'
  echo '-A CAMPUS_INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT'
  if [[ "$1" == iptables ]]; then
    echo '-A CAMPUS_INPUT -p icmp -j ACCEPT'
    echo "-A CAMPUS_INPUT -p tcp -s $admin --dport 22 -j ACCEPT"
    echo "-A CAMPUS_INPUT -p tcp -s $source_net --dport $port -j ACCEPT"
  else
    echo '-A CAMPUS_INPUT -p ipv6-icmp -j ACCEPT'
  fi
  echo '-A CAMPUS_INPUT -j DROP'
  echo COMMIT
}

if [[ ${4:-} == apply ]]; then
  for tool in iptables ip6tables; do
    rules "$tool" | "$tool-restore" -w 5 --noflush --test
  done
  for tool in iptables ip6tables; do
    rules "$tool" | "$tool-restore" -w 5 --noflush
    "$tool" -w 5 -C INPUT -j CAMPUS_INPUT 2>/dev/null || "$tool" -w 5 -I INPUT 1 -j CAMPUS_INPUT
  done
  exit
fi
install -m 0755 "$0" /usr/local/sbin/campus-firewall
cat >/etc/systemd/system/campus-firewall.service <<UNIT
[Unit]
Description=Campus IPv4 and IPv6 input rules
DefaultDependencies=no
After=local-fs.target ufw.service
Before=network-pre.target
Wants=network-pre.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/campus-firewall $role $2 $admin apply
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable campus-firewall.service
systemctl restart campus-firewall.service
