# Scraperack plugins

Plugins for [Scraperack](https://github.com/damadjan/scraperack). The core only runs
microVMs; a plugin adds a workload type: what runs in the microVMs, its own page in the
GUI, its own API, and an SDK.

| Plugin | What it adds | SDK |
|---|---|---|
| [`python`](python/) | Warm Python environments: pip packages built once, modules imported before the snapshot, so every call lands in a ready interpreter; each call is kept as an execution with its output | `pip install scraperack-python` |
| [`queue`](queue/) | Queues that feed jobs to runner plugins (Python today) as long as each has room: concurrency, start rate, retries; jobs keep only their status | through `scraperack-python` |
| [`workspaces`](workspaces/) | Long-lived XFCE desktops in the browser, with a persistent volume, suspend and resume, and moves to a node with room | none |
| [`proxies`](proxies/) | Free public proxies scraped from your sources, tested in microVMs, and served through an API with keys | none |
| [`ai-detector`](ai-detector/) | **Experimental, parked.** Scores whether text was written by AI with an open classifier on CPU, the model loaded in the snapshot | none |

## Quick start

```sh
tar -czf python-plugin.tar.gz -C python/plugin .
```

Install the archive from **Plugins → Install plugin** in the Scraperack GUI, create an
environment on the plugin's page, then:

```python
from scraperack_python import Python


def status(url):
    import httpx
    return httpx.get(url).status_code


with Python("http://controller:7070") as py:
    print(py.call("scrapers", status, "https://example.com"))
```

## Documentation

- [Installing plugins](docs/installing-plugins.md)
- [Writing a plugin](docs/writing-plugins.md)
- [Python plugin](docs/python-plugin.md)
- [Python SDK](docs/python-sdk.md)
- [Queue plugin](docs/queue-plugin.md)
- [Workspaces plugin](docs/workspaces-plugin.md)
- [Proxies plugin](docs/proxies-plugin.md)
- [AI detector plugin](docs/ai-detector-plugin.md) (experimental)

## License

[Apache License 2.0](LICENSE).
