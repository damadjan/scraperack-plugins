# AI detector plugin

> **Experimental, parked.** Not maintained and not installed on the live cluster. On CPU the
> detector is too slow (6-18 s per check on the cluster's Xeons) and open detectors fall
> behind new models quickly. New detector models appear weekly, so it may come back with a
> better one.

Scores whether a text was written by AI with an open classifier (Desklib, DeBERTa-v3-large)
as ONNX on CPU, in Scraperack microVMs whose snapshot holds the model loaded. One score and
verdict per text, through the plugin's page and its HTTP API. No SDK.

```sh
tar -czf ai-detector-plugin.tar.gz -C plugin .
```

Install the archive from **Plugins → Install plugin**, build and import the
[`ai-detector`](images/ai-detector) image on the **Images** page, open **AI detector** in the
menu, and pick the image on **Settings**.

See [docs/ai-detector-plugin.md](../docs/ai-detector-plugin.md).
