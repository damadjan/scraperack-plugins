# AI detector plugin

> **Experimental, parked.** Not maintained and not installed on the live cluster. On CPU the
> detector is too slow (6-18 s per check on the cluster's Xeons) and open detectors fall
> behind new models quickly. New detector models appear weekly, so it may come back with a
> better one.

Scores whether a text was written by AI with an open classifier on CPU in Scraperack
microVMs. The pool's snapshot holds the model already loaded, so a check lands in a ready VM.

## Setup

1. Build the plugin archive and install it from **Plugins → Install plugin**:

   ```sh
   tar -czf ai-detector-plugin.tar.gz -C ai-detector/plugin .
   ```

2. Build [`ai-detector/images/ai-detector`](../ai-detector/images/ai-detector) on a machine
   with at least 6 GB of RAM, push it to a registry, and import it on Scraperack's
   **Images** page. The build downloads the model, exports it to ONNX, and checks the export
   against PyTorch (see [The image](#the-image)).
3. Open **AI detector** in the Scraperack menu. On **Settings**, pick
   the image and save. The first snapshot takes a few minutes; then the page shows **Ready**.
4. To call it from code, create a Scraperack API key with the `ai-detector` scope (or `*`)
   under **API keys**.

## The model

[`desklib/ai-text-detector-v1.01`](https://huggingface.co/desklib/ai-text-detector-v1.01):
DeBERTa-v3-large (435M parameters) fine-tuned on RAID, MIT license, pinned to revision
`5fdea974`.

It was the best of the free detectors on text from 2026 models in a
[pre-registered benchmark](https://github.com/monperrus/comparison-llm-detectors): AUROC
0.964, with 81% of AI texts caught at 1% false positives. Zero-shot methods (Binoculars,
Fast-DetectGPT) did much worse on current models.

**Limits.** Newer frontier models are caught far less often. In that benchmark it caught 54%
of Claude Sonnet 5.5 texts and 66% of GPT-5.6 texts, against 96-100% for Llama, Gemma, Qwen
and Claude Haiku. Short texts are unreliable, so texts under 75 words get no score.
Academic prose and edited or paraphrased AI text produce more mistakes. Treat a score as
evidence, not proof. English only.

A small check on the live cluster flagged all 8 AI-written samples (scores 98-100). It
called 10 of 12 Wikipedia introductions human and 2 AI (scores 87 and 88).

**Speed.** The model is compute-bound: about 240 GFLOP for 400 tokens. Measured in the pool
on a Xeon E5-2620 v2 (AVX, no AVX2, nested virtualization) with 4 vCPUs:

| Text | Time in the VM |
|---|---|
| ~150 words | 2-5 s |
| 250-500 words | 6-18 s |
| ~580 words | 24 s |

A recent CPU with AVX-512 or AMX is several times faster.

A freshly restored VM brings its 1.7 GB of weights into memory on first use. With 4 KiB
pages a first check took about 100 s. The pool therefore uses huge pages, and the executor
runs a warm-up check in the background after every restore, so a warm VM is ready before a
real check arrives. Checks beyond the warm VMs start new VMs and pay part of that cost.

**Alternatives that were measured and left out:**
- **ONNX Runtime's dynamic int8 quantization** moved the logit of a human sample from -1.45 to
  +3.67, turning a human verdict into an AI one. On CPUs without AVX2 it was no faster either.
- **A second model, ModernBERT Vanguard**, would have formed a calibrated ensemble with
  better held-out results. It took 6.5 s per window and needed 1.6 GB more memory per VM.

## How a text is scored

1. The text is cut into near-equal windows of at most 768 tokens, and each window is
   scored. The logit is the token-weighted mean over the windows.
2. `probability` is the sigmoid of that logit, and `score` is the probability × 100.
3. The verdict is `ai` at 0.8 or more and `human` below 0.5 (the model card's own cut).
   Anything in between is `unclear`, which keeps false accusations down. Texts under 75
   words get `too_short`.

## API

Each request checks one text of up to 100,000 characters. Send several requests at once to
check in parallel: they spread over the pool's VMs up to **Max VMs**, and the rest queue.

```sh
curl -s http://<controller>:7070/plugins/ai-detector/api/check \
  -H "Authorization: Bearer $SCRAPERACK_KEY" \
  -H "Content-Type: application/json" \
  -d '{"text": "..."}'
```

```json
{"verdict": "ai", "score": 97, "probability": 0.9681, "words": 412,
 "models": {"desklib": {"probability": 0.9681, "logit": 3.41, "windows": 1, "tokens": 498}},
 "elapsed_ms": 9400, "total_ms": 9450}
```

- `verdict`: `ai`, `human`, `unclear`, or `too_short`. With `too_short`, `score` and
  `probability` are null and `models` is empty.
- `elapsed_ms` is the time inside the microVM. `total_ms` adds the task round trip.

| Method and path | Body | Result |
|---|---|---|
| `POST /api/check` | `{"text"}` | The check above. 400 for an empty text, 413 for a longer one, 409 before an image is set |
| `GET /api/status` | | `{settings, image, ready, vms: {busy, idle}}` |
| `GET /api/settings` | | The settings |
| `PUT /api/settings` | Any of the settings | The saved settings, and the pool is updated |
| `GET /api/images` | | Scraperack images to pick from |

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `image` | none | The Scraperack image built from `ai-detector/images/ai-detector` |
| `cpus` | 4 | vCPUs per VM. One check uses all of them |
| `memory_mib` | 2560 | Memory per VM; the loaded model takes about 1.5 GB |
| `warm_instances` | 1 | VMs kept idle and ready |
| `max_instances` | 4 | The most VMs, which is the most checks running at once |

The pool is called `ai-detector`. A new snapshot is taken when you change the image, the
size or the plugin version. The VMs have no network.

## The image

`ai-detector/images/ai-detector/Dockerfile` has two stages:

- **export:** downloads the pinned model revision and exports it to ONNX (opset 17). The
  build fails if the saved tokenizer differs from the Transformers tokenizer or the ONNX
  graph differs from PyTorch. It also prints how long a 400-token window takes on 2 and 4
  threads.
- **runtime:** Python 3.12, ONNX Runtime and `tokenizers`, plus `/opt/ai-detector` with the
  model and `models.json`. That file lists each model's file, window length and special
  tokens, plus a calibration over the models' logits and its thresholds. Each graph keeps
  its weights in a separate `model.onnx.data` file, which halves the memory needed to load
  it (1.4 GB at peak instead of 3.1 GB).

The plugin's executor reads only `models.json`. Another model, or an ensemble with a
calibration, therefore needs only a new image.
