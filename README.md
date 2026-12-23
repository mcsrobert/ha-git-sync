# ha-git-sync

Run Home Assistant from a configuration in Git. GitHub Actions checks every change on `main` before it reaches Home
Assistant, and Home Assistant picks it up by itself. Custom integrations and cards are pinned in the repository instead
of installed through HACS.

It is for Home Assistant in Docker or Kubernetes: the deploying half is a container next to Home Assistant, so Home
Assistant OS is not supported.

## Guarantees

- **Only checked changes reach Home Assistant.** A commit reaches `/config` only after `check` passed on it: no leaked
  secrets, `check_config` passes, YAML dashboards load and card resources match the pinned cards.
- **`/config` follows the repository.** Every file and folder in the repository is linked into `/config`, and the
  integrations and cards pinned in `hacs.yaml` are installed. That includes dashboards kept in YAML.
- **Changes apply themselves.** Home Assistant reloads, or restarts when a change needs it: when custom integrations
  changed, the configuration uses an integration Home Assistant has not loaded, or configuration it reads only at
  startup changed, such as `logger:`, `http:` or `recorder:`.
- **Failures leave Home Assistant running.** A failed check deploys nothing. A failed reload or restart keeps the last
  deploy and raises a notification in Home Assistant.
- **Home Assistant's own state stays its own:** `secrets.yaml`, `.storage/`, the database, logs and the rest of `www/`.

## Not covered

- **Access control.** Anyone who can write to the repository can change Home Assistant.
- **What the UI stores in `.storage/`**, such as devices, helpers and dashboards edited in the UI.
- **Runtime behavior.** `check` validates the configuration, not what integrations do once loaded.
- **Git hosts other than GitHub.**

## How it works

```text
pull request ─> check
main ─────────> check ─> promote ─> deployed ─> sidecar ─> /config ─> reload or restart
```

- **`check`** (GitHub Action) scans for secrets, downloads what `hacs.yaml` pins and runs `check_config` on the result.
  It notes which parts of the configuration Home Assistant reads only at startup, so the sidecar knows when to restart.
- **`promote`** (GitHub Action) commits that tree to the `deployed` branch, with a `Source-Commit:` trailer naming the
  `main` commit.
- **The sidecar** runs [git-sync](https://github.com/kubernetes/git-sync) on `deployed`. Its hook links each commit
  with a trailer into `/config` and reloads or restarts Home Assistant. It ignores commits without one, so a stray push
  to `deployed` never reaches Home Assistant.

## Setup

Each release publishes the image and the actions under one version. Replace `X.Y.Z` below with the
[latest release](https://github.com/mcsrobert/ha-git-sync/releases/latest).

### Workflow

Add `.github/workflows/deploy.yaml` to your configuration repository:

```yaml
name: Deploy

on:
  pull_request:
  push:
    branches: [main]
  workflow_dispatch:

permissions: {}

concurrency:
  group: deploy-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  check:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: mcsrobert/ha-git-sync/check@vX.Y.Z
        with:
          home-assistant-version: 2026.10.4

  promote:
    if: github.ref == 'refs/heads/main' && github.event_name != 'pull_request'
    needs: check
    runs-on: ubuntu-latest
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: mcsrobert/ha-git-sync/promote@vX.Y.Z
```

Set `home-assistant-version` to the release you run. `check` validates with placeholder secrets; for secrets that must
not be strings, such as `home_latitude: 52.3`, point the optional `secrets` input at a YAML file with typed values.

To have Renovate update `hacs.yaml` and `home-assistant-version`, extend the preset:

```json
{ "extends": ["config:recommended", "github>mcsrobert/ha-git-sync#vX.Y.Z"] }
```

Pin the preset to the release of the actions: Renovate then updates both in one pull request.

### Sidecar

The sidecar mounts Home Assistant's `/config` and reads two files from `/etc/git-secret`:

- `ssh`: a read-only deploy key for the repository.
- `ha-token`: a long-lived access token of an administrator.

On Kubernetes, add it to the Home Assistant pod as a native sidecar. Its startup probe holds Home Assistant back until
the first deploy is in place. The image runs as user 65533, so set the pod's `fsGroup` to Home Assistant's group.

```yaml
initContainers:
  - name: git-sync
    image: ghcr.io/mcsrobert/ha-git-sync:X.Y.Z
    restartPolicy: Always
    env:
      - name: GITSYNC_REPO
        value: git@github.com:you/home-assistant-config.git
    startupProbe:
      exec: { command: [/ha-git-sync/ready] }
      periodSeconds: 5
      failureThreshold: 120
    securityContext:
      readOnlyRootFilesystem: true
    volumeMounts:
      - { name: config, mountPath: /config }
      - { name: git-secret, mountPath: /etc/git-secret, readOnly: true }
      - { name: tmp, mountPath: /tmp }
```

With Docker Compose, run it as Home Assistant's user, which is root for the official image. For any other user, also
set `GITSYNC_ADD_USER: "true"`, because SSH needs the user in `/etc/passwd`.

```yaml
services:
  homeassistant:
    image: ghcr.io/home-assistant/home-assistant:2026.10.4
    network_mode: host
    volumes:
      - ./config:/config
    depends_on:
      git-sync:
        condition: service_healthy
  git-sync:
    image: ghcr.io/mcsrobert/ha-git-sync:X.Y.Z
    user: '0:0'
    network_mode: host
    environment:
      GITSYNC_REPO: git@github.com:you/home-assistant-config.git
    volumes:
      - ./config:/config
      - ./git-secret:/etc/git-secret:ro
```

## Your repository

Lay it out like `/config`, with `configuration.yaml` at the root. `check` fails when the repository contains:

- `secrets.yaml`. Keep it in `/config`.
- `automations.yaml`, `scripts.yaml` or `scenes.yaml` at the root. These belong to the UI editors; use folders such as
  `automations/` with `!include_dir_merge_list`.
- `www/`. Pin cards in `hacs.yaml`.
- `blueprints/` without a blueprint in each of `automation/`, `script/` and `template/`, since Home Assistant would
  write its defaults into it.
- Symlinks, submodules, or files directly inside `custom_components/`.

Commit your own integrations to `custom_components/`. Pin the rest in `hacs.yaml`, as a release asset (verified against
GitHub's SHA-256 digest) or as the commit a tag points to:

```yaml
integrations:
  - repository: amitfin/retry
    version: v4.2.0
    asset: retry.zip

cards:
  - repository: mlamberts78/weather-chart-card
    version: V2.4.11
    commit: 71be08feeced42427ac69954168ff4ba05990dfc
    path: dist/weather-chart-card.js
```

GitHub publishes digests only for assets uploaded since mid-2025. For older assets, or to pin the exact file, add
`sha256` before `asset`.

Load cards from `/local/community/<owner>/<repository>/<file>` with YAML resources, ending each URL in `?v=` and the
card's version: browsers cache `/local` for a month. `check` fails when a card has no resource, a resource names no
installed file, or its `?v=` differs from `hacs.yaml`. The Renovate preset updates `?v=` with the card, except for a card
pinned by `commit` to a tag without a GitHub release: change that one by hand.

```yaml
lovelace:
  resource_mode: yaml
  resources:
    - url: /local/community/RomRider/apexcharts-card/apexcharts-card.js?v=v2.2.3
      type: module
```

Keep dashboards in YAML too, with `mode: yaml` under `lovelace: dashboards:`; `check` loads each one, which
`check_config` does not. An edited dashboard or changed resource shows on the next page load. Adding or removing a
dashboard restarts Home Assistant.

## When something goes wrong

The sidecar raises a notification in Home Assistant when:

- A reload or restart fails. Home Assistant checks the configuration against the integrations it is running, so when a
  change needs new versions of custom integrations, restart it yourself. A refused restart stays due for the next
  deploy.
- `deployed` holds a commit `promote` did not make. Nothing is installed until `promote` runs again.
- The UI editors saved `automations.yaml`, `scripts.yaml` or `scenes.yaml`. Your configuration does not load them: move
  the change into Git and delete the file.

To roll back, revert on `main`. To skip CI, push an earlier deploy: `git push --force origin <commit>:deployed`. The next
run on `main` deploys `main` again.

## Moving from HACS and the UI editors

1. Move the automations, scripts and scenes the UI made into folders, for example `automations/imported.yaml`.
2. Pin your HACS integrations and cards in `hacs.yaml`, and remove HACS.
3. Change resources from `/hacsfiles/<repository>/<file>` to
   `/local/community/<owner>/<repository>/<file>`.
4. Start the sidecar. Whatever it replaces in `/config` is kept as `<name>.pre-git`; delete those once Home Assistant
   runs on the new configuration.

## Reference

### When the sidecar restarts

Home Assistant reloads every integration that has a reload service, its core settings, themes and dashboard resources.
The sidecar restarts it instead when the deploy changes:

- `custom_components/`.
- The integrations Home Assistant loads, when it needs a new one, such as for a first `template:` or
  `- platform: rest`. Those it loads anyway, such as `input_boolean`, or as a dependency, such as `recorder` with
  `default_config:`, only reload. Integrations set up in the UI are not known to `check`, so adding YAML for one
  restarts once. An integration the configuration no longer uses goes with the reload if it has a reload service,
  and with a restart otherwise.
- The configuration of an integration without a reload service, such as `logger:`, `http:` or `recorder:`, and of a
  platform whose integration has none.
- The parts of `homeassistant:`, `frontend:` and `lovelace:` the reloads leave out, such as `auth_providers:`,
  `extra_module_url:` and `dashboards:`.

The first deploy of a new setup, and the first after upgrading to a release that does this, restart Home Assistant
once: the sidecar cannot tell what Home Assistant loaded before it.

### What the sidecar writes in `/config`

| Path | What |
| --- | --- |
| `<name>` | A link into `.git-sync/current/` for each top-level entry in `deployed`, except hidden ones and `www`. |
| `www/community/` | Copies of the pinned cards; Home Assistant does not serve `www/` through links. |
| `<name>.pre-git` | What a link or install replaced, including HACS's folders and, on the first deploy, the UI editors' files. |
| `.git-sync/` | git-sync's clone and the hook's state. Files Home Assistant wrote into replaced integrations collect in `state/trash`; delete them when you like. |

### Settings

`GITSYNC_REPO` is the only required setting.

| Variable | Default | |
| --- | --- | --- |
| `HA_URL` | `http://localhost:8123` | Home Assistant's address. |
| `HA_TOKEN_FILE` | `/etc/git-secret/ha-token` | The access token. |
| `GITSYNC_PERIOD` | `1m` | How often to fetch. |
| `GITSYNC_SSH_KNOWN_HOSTS_FILE` | GitHub's keys | |

Other [git-sync settings](https://github.com/kubernetes/git-sync#parameters) work too, but keep the image's
`GITSYNC_ROOT`, `GITSYNC_LINK`, `GITSYNC_REF` and `GITSYNC_EXECHOOK_COMMAND`.

To clone over HTTPS, set `GITSYNC_REPO` to the `https://` URL and leave out `ssh`. Then either set
`GITSYNC_GITHUB_APP_APPLICATION_ID`, `GITSYNC_GITHUB_APP_INSTALLATION_ID` and `GITSYNC_GITHUB_APP_PRIVATE_KEY_FILE` for a
GitHub App that can read the repository, or `GITSYNC_USERNAME` and `GITSYNC_PASSWORD_FILE` for a token.

## Development

```sh
mise run test   # unit tests
mise run e2e    # builds the image and runs it against a fake Home Assistant in Docker
mise run lint
mise run check-config -- ../home-assistant-config 2026.10.4  # runs the check action locally
```

Releases come from the pull request [release-please](https://github.com/googleapis/release-please) keeps open.
