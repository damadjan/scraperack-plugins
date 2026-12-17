# Writing a plugin

A plugin adds a workload type to Scraperack without changing the core. It is a folder with
a manifest, a program that serves HTTP on a Unix socket, and optionally files for the
microVMs. Any language works. Plugins are trusted: they run with the controller's
permissions and can use the whole core API.

The [Python plugin](../python/plugin) is a complete, dependency-free example.

## Manifest

```toml
# scraperack-plugin.toml
name = "browser"                 # 1-32 lowercase letters, digits, dashes
version = "0.1.0"                # 1-32 letters, digits, . - _ +
description = "Headless browser fleet"
install = ["pip", "install", "--target", "vendor", "-r", "requirements.txt"]  # optional
run = ["python3", "service.py"]  # started in the plugin folder, restarted if it exits
gui = true                       # serve /gui/ to get a page in the Scraperack sidebar
icon = '<svg viewBox="0 0 24 24" ...>...</svg>'  # optional menu icon for the page
guest = "guest"                  # optional folder, becomes a read-only disk for microVMs
```

`icon` is one `<svg>` element of at most 4096 bytes. Draw it like the core menu icons: a
24x24 view box, no fill, `stroke="currentColor"`, `stroke-width="1.75"`, round caps and joins,
and no colors of its own, so the menu can color it. Without `icon` the menu shows a generic
plugin icon.

`/gui/` fills the page beside the menu: use the full width, 12px padding and 12px gaps
between blocks, with no `max-width` or centered column. Corners are 3px on controls, menu links,
chips, pills and toasts, and 5px on cards, panels, tables and dialogs. Links stay in the same frame; do not
open the plugin's page in a new tab.

Colors come from the core too. Link the brand colors in the page's `<head>` and never set an
accent of your own:

```html
<link rel="stylesheet" href="/brand.css">
```

It defines `--accent` (buttons, active tabs, focus, progress), `--accent-dark` and
`--accent-light` (accent text and links on the dark background). Flat colors only: no accent
gradients or glows. See [Brand](https://github.com/damadjan/scraperack/blob/main/docs/brand/README.md).

## Process contract

The controller starts `run` in the plugin folder with:

| Variable | Meaning |
|---|---|
| `SCRAPERACK_PLUGIN_SOCKET` | Unix socket the plugin must serve HTTP on |
| `SCRAPERACK_CORE_SOCKET` | Unix socket of the core API; requests on it act as this plugin |
| `SCRAPERACK_PLUGIN_DATA` | Persistent directory kept across updates |
| `SCRAPERACK_PLUGIN_GUEST_DISK` | Disk key of the built `guest` folder, if any |
| `SCRAPERACK_PLUGIN_NAME`, `SCRAPERACK_PLUGIN_VERSION` | From the manifest |

The plugin must answer `GET /health` with a 2xx status. It may serve:

- `/gui/...`: shown in an iframe on its GUI page (`gui = true`)
- `/api/...`: public at `http://<controller>:7070/plugins/<name>/api/...`

Paths, methods, query strings, and bodies are proxied unchanged. Output goes to the
plugin's log on its card.

Scraperack checks API keys before a request reaches the plugin: on port 7070 a key needs the
plugin's scope (or `*`). The plugin gets the request without `Authorization` and with
`X-Scraperack-Key: <key name>`; requests from the GUI and from other plugins (through their
core socket) carry no key. A plugin never manages keys itself.

When the plugin starts it should read its state from the core and make its pools match,
so it recovers from crashes, restarts, and missed changes.

## Core API from a plugin

Requests on `SCRAPERACK_CORE_SOCKET` use the normal
[core API](https://github.com/damadjan/scraperack/blob/main/docs/api.md) and act as the
plugin:

- Pools it creates get `managed_by: "plugin:<name>"`. Only it can change or delete them, and
  they are removed with the plugin.
- Disks it uploads are owned by it and removed with it.
- Volumes it creates are owned by it: only it can attach or delete them.
- Tasks on its pools record `owner: "plugin:<name>"`; list them with
  `GET /v1/tasks?owner=plugin:<name>`.

| Core API | Use |
|---|---|
| `/v1/pools` | Pools with `disks`, `executor`, `aliases`, `display_name`, `preload` |
| `/v1/disks` | Upload read-only ext4 disks; nodes fetch them on demand |
| `/v1/images` | Root filesystems imported from Docker images |
| `/v1/tasks` | Send payloads to a pool's executor and read results, logs, metrics |
| `/v1/volumes` | Persistent disks a task mounts at its pool's `volume_mount`; suspend and resume with `POST /v1/tasks/{id}/stop` |
| `/v1/vms`, `/v1/nodes` | Live inventory |
| `/v1/settings/timezone` | The cluster's display timezone |

Never keep a timezone setting of your own. Times a plugin shows, on its page or formatted on
the server, use the core's display timezone. A page fetches `/v1/settings/timezone` from its
own origin and passes it as `timeZone` to `toLocaleString`. See
[Display timezone](https://github.com/damadjan/scraperack/blob/main/docs/api.md#display-timezone).

A plugin that turns tasks into something users recognize (executions, crawls, sessions)
should own that view: list its tasks, describe their payloads, and show them on its page.
The core GUI does not show tasks.

## Guest disk and executor

The `guest` folder is built into an ext4 disk. Attach it to a pool and point the pool's
`executor` at a program on it:

```json
{"disks": [{"key": "<SCRAPERACK_PLUGIN_GUEST_DISK>", "mount": "/tmp/scraperack/browser"}],
 "executor": ["/usr/bin/python3", "/tmp/scraperack/browser/executor.py"]}
```

The executor protocol (a Unix socket with length-prefixed JSON) is described in
[scraperack/docs/executors.md](https://github.com/damadjan/scraperack/blob/main/docs/executors.md).

## Runners

A plugin that runs work can let the [queue plugin](queue-plugin.md) feed it by serving the
[runner contract](queue-plugin.md#runner-contract): `POST /runs {key, input}`,
`GET /runs?ids=`, `GET /runs/{id}` and `POST /runs/{id}/stop` under its `/api/`. Plugins reach
each other's APIs through the core socket at `/plugins/<name>/api/...`.

## SDK

If users call the plugin from code, ship an SDK next to it (for example `python/sdk`) that
talks to `/plugins/<name>/api/` and builds on the core client
[`scraperack`](https://github.com/damadjan/scraperack/blob/main/docs/sdk.md).
