"""Scores text with the models of an ai-detector image.

The image describes itself in /opt/ai-detector/models.json: each model's ONNX file,
tokenizer, window length and [CLS]/[SEP] ids, plus the calibration that turns the models'
logits into one probability and its thresholds. A long text is cut into near-equal windows per model; a
model's logit is the token-weighted mean over its windows.
"""
import json
import math
import os
import time
from pathlib import Path

ROOT = Path("/opt/ai-detector")
MIN_WORDS = 75  # below this the models' errors grow several times; no score is given
MAX_CHARS = 100_000


def sigmoid(x):
    return 1 / (1 + math.exp(-max(min(x, 40.0), -40.0)))


def windows(ids, max_len):
    """Near-equal chunks of at most max_len - 2 tokens (room for [CLS] and [SEP])."""
    room = max_len - 2
    if len(ids) <= room:
        return [ids]
    count = math.ceil(len(ids) / room)
    size = math.ceil(len(ids) / count)
    return [ids[i:i + size] for i in range(0, len(ids), size)]


def calibrate(logits, calibration):
    """One probability from the models' logits: a logistic regression on their z-scores."""
    z = calibration["intercept"]
    for name, mean, scale, coef in zip(calibration["features"], calibration["mean"],
                                       calibration["scale"], calibration["coef"]):
        z += coef * (logits[name] - mean) / scale
    return sigmoid(z)


def verdict(probability, thresholds):
    if probability >= thresholds["ai"]:
        return "ai"
    if probability < thresholds["human"]:
        return "human"
    return "unclear"


class Detector:
    def __init__(self, root=ROOT):
        import numpy
        import onnxruntime
        from tokenizers import Tokenizer

        self.numpy = numpy
        self.root = Path(root)
        self.spec = json.loads((self.root / "models.json").read_text())
        self.calibration = self.spec["calibration"]
        threads = len(os.sched_getaffinity(0))
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.graph_optimization_level = onnxruntime.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.models = []
        for model in self.spec["models"]:
            session = onnxruntime.InferenceSession(str(self.root / model["model"]), options,
                                                   providers=["CPUExecutionProvider"])
            tokenizer = Tokenizer.from_file(str(self.root / model["tokenizer"]))
            self.models.append((model, tokenizer, session))

    def describe(self):
        return {"models": [{key: model[key] for key in ("name", "repo", "revision", "max_len")}
                           for model, _, _ in self.models],
                "thresholds": self.calibration["thresholds"], "min_words": MIN_WORDS}

    def logit(self, model, tokenizer, session, text):
        ids = tokenizer.encode(text, add_special_tokens=False).ids
        total = weight = 0.0
        chunks = windows(ids, model["max_len"])
        for chunk in chunks:
            window = self.numpy.array([[model["cls"], *chunk, model["sep"]]], dtype=self.numpy.int64)
            output = session.run(None, {"input_ids": window,
                                        "attention_mask": self.numpy.ones_like(window)})[0]
            total += float(output.reshape(-1)[0]) * len(chunk)
            weight += len(chunk)
        return (total / weight if weight else 0.0), len(chunks), len(ids)

    def check(self, text):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")
        if len(text) > MAX_CHARS:
            raise ValueError(f"text is longer than {MAX_CHARS} characters")
        started = time.perf_counter()
        words = len(text.split())
        result = {"words": words, "score": None, "probability": None, "verdict": "too_short",
                  "models": {}}
        if words >= MIN_WORDS:
            logits = {}
            for model, tokenizer, session in self.models:
                logit, chunks, tokens = self.logit(model, tokenizer, session, text)
                logits[model["name"]] = logit
                result["models"][model["name"]] = {"probability": round(sigmoid(logit), 4),
                                                   "logit": round(logit, 4), "windows": chunks,
                                                   "tokens": tokens}
            probability = calibrate(logits, self.calibration)
            result.update(probability=round(probability, 4), score=round(probability * 100),
                          verdict=verdict(probability, self.calibration["thresholds"]))
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
        return result
