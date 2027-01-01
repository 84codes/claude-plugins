# 84codes Claude Code Plugins

A marketplace of [Claude Code](https://claude.com/claude-code) plugins maintained
by [84codes](https://github.com/84codes).

## Install the marketplace

```
/plugin marketplace add 84codes/claude-plugins
```

Then install any plugin from it:

```
/plugin install <plugin-name>@84codes
```

Both steps are needed: the first trusts the marketplace, the second enables a
specific plugin. A marketplace can host many plugins, so the steps are separate.

If the plugin's commands don't show up in the `/` menu, run `/reload-plugins`.

## Plugins

| Plugin | Description |
| --- | --- |
| [gem](plugins/gem) | Ruby gem helpers. Includes `/gem:bump` for changelog-rich dependency bumps. |
| [pr-template](plugins/pr-template) | Tells Claude to fix pull requests in 84codes enterprise repositories whose body does not follow the PR template, and adds PR description rules to the session context. |
| [workflow](plugins/workflow) | The 84codes pull request workflow: org rules, a local review with the built-in /code-review before a pull request goes ready, and checks that ask for the review when a pull request goes ready without it or gets large fixes later. |

## Cloud environment

[cloud-environment](cloud-environment) has the setup script for the 84codes Claude Code cloud environment. The script installs mise with prebuilt Rubies, Crystal, LavinMQ, RabbitMQ and lint tools in the sandbox that runs Claude Code sessions on claude.ai.

## Organization sync

The claude.ai organization plugin sync reads only private repositories. So the [Mirror](.github/workflows/mirror.yml) workflow pushes `main` to the private [84codes/claude-plugins-mirror](https://github.com/84codes/claude-plugins-mirror) after each merge, and the Plugins page in the claude.ai admin settings syncs from that repository. Make every change here. The workflow overwrites `main` in the mirror.

The workflow pushes with a deploy key that has write access to the mirror only. The private key is the `MIRROR_DEPLOY_KEY` secret in this repository.

## Developing plugins

You can try the marketplace locally before pushing to the remote. Point
`marketplace add` at a local checkout instead of the `owner/repo` form:

```
/plugin marketplace add /path/to/claude-plugins
/plugin install <plugin-name>@84codes
```

After any change to a plugin or to `marketplace.json` (edits, renames, new
plugins), refresh the cache:

```
/plugin marketplace update 84codes
```

Without this, Claude Code keeps using the cached marketplace and you'll see
errors like `Plugin "<name>" not found in any marketplace`.

To pick up edits to an installed plugin's commands, agents, or hooks without
reinstalling, run `/reload-plugins`.

Once everything works, push to GitHub and users can install via
`/plugin marketplace add 84codes/claude-plugins`.

## License

MIT
