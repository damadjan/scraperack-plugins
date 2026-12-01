"""Export the detector model to ONNX for the ai-detector image.

    python export.py download        fetch the pinned model revisions into HF_HOME
    python export.py export <out>    write <out> as the image's /opt/ai-detector folder
                                     (models.json, the ONNX model and its tokenizer)

The export checks itself: the tokenizer files must match the Transformers tokenizers, and
the ONNX graph must match PyTorch. It prints how long a window of 400 tokens takes on 2
and 4 threads.

models.json can list several models with a calibration that combines their logits; this
image ships one, Desklib, whose probability is its own sigmoid. A second model (ModernBERT
Vanguard) was measured too: 6.5 s per window on 4 threads of a Xeon E5-2620 v2, more than
doubling a check and the memory for a small gain, so it was left out.

The weights are stored next to the graph (model.onnx.data), not inside it: loading an
inline 1.7 GB graph peaked at 3.1 GB of memory, external weights at 1.4 GB.

Weights stay fp32: ONNX Runtime's dynamic int8 quantization moved Desklib's logit on a
human sample from -1.45 to +3.67, and on CPUs without AVX2 it was no faster.
"""
import gc
import json
import math
import sys
import time
from pathlib import Path

MODELS = [
    {"name": "desklib", "repo": "desklib/ai-text-detector-v1.01",
     "revision": "5fdea974cd4287c61674951ec78803aa274e2fb7", "max_len": 768, "license": "MIT"},
]

# A logistic regression over the models' standardized logits. With Desklib alone it is the
# model's own sigmoid. Its card calls 0.5 AI; the band from 0.5 to 0.8 is "unclear" to keep
# false accusations down.
CALIBRATION = {
    "features": ["desklib"], "mean": [0.0], "scale": [1.0], "coef": [1.0], "intercept": 0.0,
    "thresholds": {"ai": 0.8, "human": 0.5},
}

SAMPLES = [
    "The council met on Tuesday to argue, again, about the bridge. Half the room wanted it "
    "repaired before winter and the other half wanted to know who would pay for it. Nobody "
    "had brought the engineer's report, so the meeting ended the way it always does: with a "
    "vote to meet again next month and a plate of biscuits nobody touched.",
    "Artificial intelligence has transformed the way organizations approach decision-making. "
    "By leveraging advanced algorithms and vast datasets, businesses can uncover valuable "
    "insights, streamline operations, and enhance customer experiences. However, it is "
    "important to recognize the ethical considerations that accompany these innovations, "
    "including data privacy, algorithmic bias, and transparency. Ultimately, a balanced "
    "approach that combines technological capabilities with human oversight will be "
    "essential for sustainable success in an increasingly digital world. " * 12,
]


def download():
    from huggingface_hub import snapshot_download
    for model in MODELS:
        snapshot_download(model["repo"], revision=model["revision"])


def local(model):
    from huggingface_hub import snapshot_download
    return Path(snapshot_download(model["repo"], revision=model["revision"], local_files_only=True))


def load_torch(model, path):
    import torch
    from safetensors.torch import load_file
    from transformers import AutoConfig, AutoModel

    class Desklib(torch.nn.Module):
        """desklib's model: DeBERTa, mean pooling over the mask, one logit."""

        def __init__(self):
            super().__init__()
            config = AutoConfig.from_pretrained(path)
            self.model = AutoModel.from_config(config)
            self.classifier = torch.nn.Linear(config.hidden_size, 1)

        def forward(self, input_ids, attention_mask):
            hidden = self.model(input_ids, attention_mask=attention_mask)[0]
            mask = attention_mask.unsqueeze(-1).to(hidden.dtype)
            pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
            return self.classifier(pooled)

    if model["name"] != "desklib":
        raise SystemExit(f"no loader for {model['name']}")
    network = Desklib()
    network.load_state_dict(load_file(path / "model.safetensors"), strict=True)
    return network.eval()


def encode(tokenizer, text, max_len):
    """Token ids of each window the detector scores: [CLS] chunk [SEP], near-equal chunks."""
    ids = tokenizer.encode(text, add_special_tokens=False)
    room = max_len - 2
    count = max(1, math.ceil(len(ids) / room))
    size = max(1, math.ceil(len(ids) / count))
    return [[tokenizer.cls_token_id] + ids[i:i + size] + [tokenizer.sep_token_id]
            for i in range(0, max(len(ids), 1), size)]


def session(file, threads):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(str(file), options, providers=["CPUExecutionProvider"])


def run(sess, window):
    import numpy as np
    ids = np.array([window], dtype=np.int64)
    return float(sess.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0].reshape(-1)[0])


def export(out):
    import onnx
    import torch
    from tokenizers import Tokenizer
    from transformers import AutoTokenizer

    torch.set_grad_enabled(False)
    out = Path(out)
    described = []
    for model in MODELS:
        name, path = model["name"], local(model)
        print(f"== {name} ({model['repo']}@{model['revision'][:10]})", flush=True)
        hf_tokenizer = AutoTokenizer.from_pretrained(path)
        target = out / name
        target.mkdir(parents=True, exist_ok=True)
        backend = hf_tokenizer.backend_tokenizer
        backend.no_truncation()  # the detector cuts windows itself
        backend.no_padding()
        backend.save(str(target / "tokenizer.json"))
        fast = Tokenizer.from_file(str(target / "tokenizer.json"))
        for text in SAMPLES:
            mine = fast.encode(text, add_special_tokens=False).ids
            theirs = hf_tokenizer.encode(text, add_special_tokens=False)
            if mine != theirs:
                raise SystemExit(f"{name}: tokenizer.json does not match the Transformers tokenizer")
        windows = [w for text in SAMPLES for w in encode(hf_tokenizer, text, model["max_len"])]

        network = load_torch(model, path)
        reference = [float(network(torch.tensor([w]), torch.ones(1, len(w), dtype=torch.long)).reshape(-1)[0])
                     for w in windows]
        dummy = torch.tensor([windows[0]])
        file = target / "model.onnx"
        torch.onnx.export(network, (dummy, torch.ones_like(dummy)), str(file),
                          input_names=["input_ids", "attention_mask"], output_names=["logits"],
                          dynamic_axes={"input_ids": {0: "batch", 1: "sequence"},
                                        "attention_mask": {0: "batch", 1: "sequence"},
                                        "logits": {0: "batch"}},
                          opset_version=17, do_constant_folding=True, dynamo=False)
        del network
        gc.collect()
        graph = onnx.load(str(file))
        onnx.save_model(graph, str(file), save_as_external_data=True, all_tensors_to_one_file=True,
                        location="model.onnx.data", size_threshold=1024)
        del graph
        gc.collect()

        timings = {}
        timed = encode(hf_tokenizer, SAMPLES[1], model["max_len"])[0][:400]  # ~300 words
        for threads in (2, 4):
            sess = session(file, threads=threads)
            logits = [run(sess, w) for w in windows]
            start = time.perf_counter()
            for _ in range(3):
                run(sess, timed)
            timings[f"{threads}_threads"] = round((time.perf_counter() - start) / 3, 3)
            del sess
        drift = max(abs(a - b) for a, b in zip(logits, reference))
        print(f"   onnx: logits={[round(x, 3) for x in logits]} drift={drift:.5f} "
              f"seconds per 400 tokens={timings}", flush=True)
        print(f"   torch: logits={[round(x, 3) for x in reference]}", flush=True)
        if drift > 0.01:
            raise SystemExit(f"{name}: the ONNX graph does not match PyTorch")
        described.append({**model, "model": f"{name}/model.onnx", "tokenizer": f"{name}/tokenizer.json",
                          "cls": hf_tokenizer.cls_token_id, "sep": hf_tokenizer.sep_token_id})
    (out / "models.json").write_text(json.dumps({"models": described, "calibration": CALIBRATION},
                                                indent=2))


if __name__ == "__main__":
    if sys.argv[1:2] == ["download"]:
        download()
    elif sys.argv[1:2] == ["export"] and len(sys.argv) == 3:
        export(sys.argv[2])
    else:
        raise SystemExit(__doc__)
