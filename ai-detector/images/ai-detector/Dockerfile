# AI-text detector image for the Scraperack ai-detector plugin: an open text classifier
# exported to ONNX with its tokenizer and thresholds, and a Python with ONNX Runtime to run
# it on CPU. The plugin's executor loads the model before the pool's snapshot; the image's
# command only exits 0 because Docker needs one to export the image.
#
# Model (MIT, pinned to a revision in export.py):
#   desklib/ai-text-detector-v1.01    DeBERTa-v3-large fine-tuned on RAID, 435M parameters
#
# Build with at least 6 GB of RAM: the export stage loads the model in PyTorch.
#   docker build -t ai-detector:0.1.0 .

FROM python:3.12-slim-bookworm AS export

RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.8.0 \
    && pip install --no-cache-dir transformers==4.56.2 huggingface_hub==0.35.3 \
        safetensors==0.6.2 onnx==1.18.0 onnxruntime==1.22.1 tokenizers==0.22.0 \
        sentencepiece==0.2.1 numpy==2.2.6

ENV HF_HUB_DISABLE_TELEMETRY=1 HF_HOME=/hf
COPY export.py /export.py
RUN python /export.py download
RUN python /export.py export /export

FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /usr/local/bin/python3 /usr/bin/python3 \
    && pip install --no-cache-dir onnxruntime==1.22.1 tokenizers==0.22.0 numpy==2.2.6 \
    && rm -rf /root/.cache /usr/local/lib/python3.12/site-packages/pip*

COPY --from=export /export/ /opt/ai-detector/

CMD ["/bin/true"]
