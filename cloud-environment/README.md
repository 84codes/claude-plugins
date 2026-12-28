# Claude Code cloud environment

A cloud environment is the Ubuntu 24.04 x86_64 sandbox that runs Claude Code sessions on claude.ai. [setup.sh](setup.sh) installs the toolchain that most 84codes repositories need to run their tests.

## The default image

The [default image](https://code.claude.com/docs/en/cloud-environments.md#installed-tools) of a cloud environment includes:

| Category | Default image |
| --- | --- |
| Ruby | 3.1, 3.2 and 3.3, with gem, bundler and rbenv |
| Node.js | 22 (default) and 24, with npm, yarn, pnpm and bun |
| Other languages | Python 3, PHP 8.3, Java 21, Go, Rust, GCC and Clang |
| Services | PostgreSQL 16, Redis 7 and Docker (installed, not running) |
| Tools | git, gh, jq, yq, ripgrep, tmux, vim and Chrome |

The image has no Ruby 3.4, 4.0 or 4.1, no Crystal and no message broker. Without this script, a session compiles each of these Rubies from source before it can run tests.

## What the script installs, and why

| Install | Reason |
| --- | --- |
| [mise](https://mise.jdx.dev), with Ruby 3.4.13, 3.4.12, 4.0.10 and 4.1.0 | Most of our Ruby repositories pin one of these versions. |
| Crystal | The Crystal repositories need it for builds and specs. |
| LavinMQ | Many repositories start LavinMQ in their tests. It installs from apt in a few seconds. |
| RabbitMQ, from the apt repositories of the RabbitMQ team | The AMQP client libraries also test against RabbitMQ. Ubuntu 24.04 has only RabbitMQ 3.12, and the RabbitMQ team has the current release and the Erlang that it needs. |
| -dev libraries, such as libpq, liblz4 and libyaml | Gems and Crystal shards with native extensions need them. |
| actionlint, zizmor | Lint for GitHub Actions workflows. |
| shellcheck, shfmt | Lint for shell scripts. |
| hadolint | Lint for Dockerfiles. |
| ast-grep, fd | Code search tools. |

The script stops LavinMQ and RabbitMQ and disables their services, because both use the AMQP port 5672. Claude starts the broker that a test needs: `service rabbitmq-server start`, or `lavinmq &` for LavinMQ, which has no init script in the sandbox. The sandbox has no IPv6, so the script makes LavinMQ listen on 127.0.0.1.

The script also gives root a superuser role in PostgreSQL, because tests run `createdb` as root. PostgreSQL does not run at the start of a session either, so Claude starts it with `service postgresql start`.

A tool that only 1 or 2 repositories need does not go in this script, for example .NET or Terraform. Install it in a [SessionStart hook](https://code.claude.com/docs/en/cloud-environments.md#setup-scripts-vs-sessionstart-hooks) of that repository.

## Why mise, and not rbenv or rv

- **rbenv** is in the default image and reads `.ruby-version`. But rbenv has no prebuilt Rubies. For each missing version, it compiles Ruby from source, which takes minutes.
- **rv** installs prebuilt Rubies in seconds. But rv selects the Ruby of a folder only from a shell prompt hook. Claude runs each command in a non-interactive shell with no prompt, so the hook does not run. rv also manages only Ruby.
- **mise** installs prebuilt Rubies and checks their GitHub artifact attestations. The mise shims are small programs on `PATH` that stand for `ruby`, `bundle` and the other commands. The shims read `.ruby-version` each time they run, so they work in non-interactive shells. mise also installs the lint tools at pinned versions.

A folder's `.ruby-version` file selects its Ruby. If that Ruby is not installed, the mise shim installs a prebuilt build the first time a command runs `ruby`, which takes about 10 seconds. The installed Ruby stays only for that session. Add a Ruby version to `setup.sh` when many repositories use it.

The environment variable `CLAUDE_ENV_FILE` puts the shims first on `PATH`. The environment variables of a cloud environment cannot expand `$PATH`. So the script writes the change to `/etc/profile.d/mise.sh`, and Claude Code runs the file that `CLAUDE_ENV_FILE` names before each Bash command. Commands that those commands start get the same `PATH`. `BASH_ENV` does not work for this: the shell of the Bash tool does not read it.

## The 5-minute cache limit

The setup script runs when the first session starts. If it finishes in about 5 minutes, Claude Code saves a snapshot of the file system. Each later session starts from that snapshot and skips the setup script. If the script takes longer, Claude Code saves no snapshot, and the script runs again at the start of each session.

The snapshot also expires after about 2 days. Then the next session runs the script again and saves a new snapshot.

This limit decides what goes in the script. Each tool adds download and install time, so the script installs only what many repositories need. In container tests, the script took 40 to 50 seconds in 3 runs and 6 minutes in 1 run.

The snapshot keeps files only. Services do not run at the start of a session, and a Ruby that mise installs during a session is gone in the next session. A change to the Setup script field makes Claude Code run the script and save a new snapshot.

## Set up the environment

Only an organization Owner can make an organization environment.

1. In Claude Code on claude.ai, make a new cloud environment or edit one.
2. Set **Network access** to **Full**.
3. Add this line to **Environment variables**. It makes Claude Code run `/etc/profile.d/mise.sh` before each Bash command, which puts the mise shims first on `PATH`:

   ```text
   CLAUDE_ENV_FILE=/etc/profile.d/mise.sh
   ```

4. For private gems, add the token line in [Private gems](#private-gems) to **Environment variables**.
5. Paste this text into the **Setup script** field:

```bash
#!/bin/bash
# Change this line to rebuild the cache now: 1
set -euo pipefail

script=$(mktemp)
trap 'rm -f "$script"' EXIT
curl --fail --silent --show-error --location --retry 3 \
  --connect-timeout 15 --max-time 120 \
  https://raw.githubusercontent.com/84codes/claude-plugins/main/cloud-environment/setup.sh \
  --output "$script"
bash "$script"
```

To check the environment, start a session in a repository with a `.ruby-version` file and ask Claude to run `command -v ruby` and `ruby -v`. The first command must show `/opt/mise/shims/ruby`, and the second must show the version in `.ruby-version`.

### Private gems

A session can get a repository from GitHub only when the repository is attached to the session. So `bundle install` cannot clone a gem from a private repository that is not attached. Bundler uses a token in `BUNDLE_GITHUB__COM` for those clones:

```text
BUNDLE_GITHUB__COM=x-access-token:<token>
```

- Make the token on a bot account that has only the Read role on the repositories of the private gems. All users of the environment can read its environment variables.
- Use a classic personal access token with the `repo` scope if the bot is an outside collaborator. A fine-grained token cannot get to private repositories of an organization for an outside collaborator. The `repo` scope also gives write access, so the Read role of the bot sets the limit.
- Bundler uses the token only for HTTPS sources. In the Gemfile, use `github:` or an `https://github.com/` URL. An SSH source such as `git@github.com:` fails.
- A network secret cannot hold this token. Claude Code never adds a network secret to a request to GitHub.

## Update the toolchain

1. Change `setup.sh` in a pull request. The `[tools]` table sets the Ruby versions and the tool versions. For a new mise version, change `mise_version` and set `mise_sha256` to the line for `mise-v<version>-linux-x64` in `SHASUMS256.txt` of that mise release.
2. Merge the pull request.

The Setup script field downloads `setup.sh` from `main`. New sessions get the change when the cache expires, after about 2 days. To get the change at once, an Owner changes the number in the comment line of the Setup script field. Then the next session runs the script again.

A broken `setup.sh` on `main` breaks the setup of each new session. The `Cloud environment` workflow runs the script in an Ubuntu 24.04 container on each pull request that changes it.

## Test the script

The script must run as root on Ubuntu 24.04. You can test it in a container:

```bash
docker run --rm -v "$PWD/cloud-environment:/ce:ro" ubuntu:24.04 bash -c '
  apt-get update -qq && apt-get install -y -qq curl ca-certificates gnupg systemd postgresql-16
  bash /ce/setup.sh'
```
