#!/bin/bash

# setup.sh installs the 84codes toolchain in a Claude Code cloud environment: the Ubuntu
# sandbox that runs Claude Code sessions on claude.ai. The Setup script field of the
# environment downloads and runs this file once, then the sandbox caches the result.
# See README.md for the Setup script text and the environment variable that it needs.
set -euo pipefail
trap 'printf "at=error event=setup_failed line=%s\n" "$LINENO" >&2' ERR

mise_version=2026.12.8
# SHA-256 of mise-v$mise_version-linux-x64, from SHASUMS256.txt in the mise release.
mise_sha256=c2857f0ac537563ddd883127d8f7f8278d9cce7bf3705559eb4bf19ff7116b1d

# The Crystal and LavinMQ apt repositories below are for Ubuntu 24.04 (noble) only.
# shellcheck source=/dev/null
source /etc/os-release
if [[ $(id -u) != 0 || $ID != ubuntu || $VERSION_CODENAME != noble ]]; then
  echo 'at=error msg="This setup requires root on Ubuntu 24.04 (noble)"' >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
setup_tmp=$(mktemp -d)
trap 'rm -rf "$setup_tmp"' EXIT

download() {
  curl --fail --silent --show-error --location --retry 3 \
    --connect-timeout 15 --max-time 120 "$@"
}

printf 'at=info event=add_apt_repositories\n'
# Each key signs only its own packagecloud repository.
install -d -m 755 /usr/share/keyrings
for entry in 84codes/crystal cloudamqp/lavinmq; do
  name=${entry##*/}
  keyring="/usr/share/keyrings/84codes-$name.gpg"
  download "https://packagecloud.io/$entry/gpgkey" --output "$setup_tmp/$name.asc"
  gpg --batch --yes --dearmor --output "$keyring" "$setup_tmp/$name.asc"
  chmod 644 "$keyring"
  printf 'deb [signed-by=%s] https://packagecloud.io/%s/ubuntu noble main\n' \
    "$keyring" "$entry" >"/etc/apt/sources.list.d/84codes-$name.list"
done

# Ubuntu 24.04 has only RabbitMQ 3.12. The RabbitMQ team's repositories have the
# current RabbitMQ and the Erlang that it needs.
rabbitmq_keyring=/usr/share/keyrings/com.rabbitmq.team.gpg
download https://keys.openpgp.org/vks/v1/by-fingerprint/0A9AF2115F4687BD29803A206B73A36E6026DFCA \
  --output "$setup_tmp/rabbitmq.asc"
gpg --batch --yes --dearmor --output "$rabbitmq_keyring" "$setup_tmp/rabbitmq.asc"
chmod 644 "$rabbitmq_keyring"
for repo in rabbitmq-erlang rabbitmq-server; do
  printf 'deb [arch=amd64 signed-by=%s] https://deb1.rabbitmq.com/%s/ubuntu/noble noble main\n' \
    "$rabbitmq_keyring" "$repo"
done >/etc/apt/sources.list.d/rabbitmq.list
# Without this pin, apt can mix Erlang packages from Ubuntu and from the RabbitMQ team.
cat >/etc/apt/preferences.d/rabbitmq <<'PIN'
Package: erlang* rabbitmq-server
Pin: release o=RabbitMQ
Pin-Priority: 1001
PIN

printf 'at=info event=install_packages\n'
# The image already has Node 22, PostgreSQL 16, Redis, Docker, git, jq and ripgrep.
# The -dev packages are for gems and Crystal shards with native extensions.
# --force-confold keeps the image's own configuration files on a conflict.
apt-get update -qq
apt-get -o Dpkg::Options::=--force-confold install -y --no-install-recommends \
  build-essential crystal lavinmq libcurl4-openssl-dev libffi-dev libgmp-dev \
  liblz4-dev libpq-dev libreadline-dev libsqlite3-dev libssl-dev libxml2-dev \
  libyaml-dev pkg-config rabbitmq-server zlib1g-dev erlang-base erlang-asn1 erlang-crypto \
  erlang-eldap erlang-ftp erlang-inets erlang-mnesia erlang-os-mon erlang-parsetools \
  erlang-public-key erlang-runtime-tools erlang-snmp erlang-ssl erlang-syntax-tools \
  erlang-tftp erlang-tools erlang-xmerl

# LavinMQ and RabbitMQ use the same AMQP port. Claude starts the one that a test needs.
for service in lavinmq rabbitmq-server; do
  service "$service" stop || true
  systemctl disable "$service"
done
# The sandbox has no IPv6, and LavinMQ stops on startup when it cannot bind to "::".
sed -i 's/^bind = ::$/bind = 127.0.0.1/' /etc/lavinmq/lavinmq.ini
if grep -Eq '^[[:space:]]*bind[[:space:]]*=[[:space:]]*\[?::' /etc/lavinmq/lavinmq.ini; then
  echo 'at=error msg="lavinmq.ini still binds to ::, change the sed for its new format"' >&2
  exit 1
fi

printf 'at=info event=install_mise\n'
mise_url="https://github.com/jdx/mise/releases/download/v$mise_version"
download "$mise_url/mise-v$mise_version-linux-x64" --output "$setup_tmp/mise"
echo "$mise_sha256  $setup_tmp/mise" | sha256sum --check --strict
install -m 755 "$setup_tmp/mise" /usr/local/bin/mise

# mise reads this system-wide file in every folder. A folder's .ruby-version selects
# its Ruby. If that Ruby is missing, the mise shim installs a prebuilt build on first use.
# trusted_config_paths lets mise read a mise.toml file in any cloned repository.
install -d -m 755 /etc/mise
cat >/etc/mise/config.toml <<'TOML'
[settings]
idiomatic_version_file_enable_tools = ["ruby"]
trusted_config_paths = ["/"]

[tools]
ruby = ["3.4.13", "3.4.12", "4.0.10"]
actionlint = "1.7.12"
ast-grep = "0.51.4"
fd = "10.5.2"
hadolint = "2.16.1"
shellcheck = "0.12.0"
shfmt = "3.15.0"
zizmor = "1.33.1"
TOML

# CLAUDE_ENV_FILE names this file, so that Claude Code runs it before each Bash command.
# It puts the mise shims before the Rubies of the image. Login shells also read it.
cat >/etc/profile.d/mise.sh <<'SH'
export MISE_DATA_DIR=/opt/mise
case ":$PATH:" in
  *":/opt/mise/shims:"*) ;;
  *) export PATH="/opt/mise/shims:$PATH" ;;
esac
SH
# shellcheck source=/dev/null
source /etc/profile.d/mise.sh

printf 'at=info event=install_mise_tools\n'
mise install --yes
mise reshim
mise cache clear

printf 'at=info event=check_versions\n'
for version in 3.4.13 3.4.12 4.0.10; do
  mise exec "ruby@$version" -- ruby --version
done
crystal --version
lavinmq --version
rabbitmqctl version
actionlint --version
ast-grep --version
fd --version
hadolint --version
shellcheck --version
shfmt --version
zizmor --version
printf 'at=info event=setup_complete\n'
