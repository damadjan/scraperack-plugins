# AI detector plugin

Scores whether a text was written by AI with an open classifier (Desklib, DeBERTa-v3-large)
as ONNX on CPU, in Scraperack microVMs whose snapshot holds the model loaded. One score and
verdict per text, through the plugin's page and its HTTP API. No SDK.

```sh
tar -czf ai-detector-plugin.tar.gz -C plugin .
```

Install the archive from **Plugins → Install plugin**, build and import the
[`ai-detector`](images/ai-detector) image on the **Images** page, click **Open AI detector**
on the plugin's entry, and pick the image on **Settings**.

See [docs/ai-detector-plugin.md](../docs/ai-detector-plugin.md).
