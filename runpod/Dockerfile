FROM pytorch/pytorch:2.9.1-cuda12.8-cudnn9-runtime@sha256:7b324d212a4450795b49edba9949b7cdc72429148a64e974334bfe5774d51385 AS base

ENV PYTHONPATH=/app/backend \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CHORUS_MODELS=/opt/chorus-models \
    HF_HUB_DISABLE_TELEMETRY=1
WORKDIR /app

# The separator's diffq dependency compiles a C extension on Linux.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libsndfile1 gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt backend/
RUN python -m pip install --no-cache-dir -r backend/requirements.txt

# Cache the weights in a shared layer so a new worker can start without downloading them.
ENV CHORUS_TRANSCRIBE_MODEL=CohereLabs/cohere-transcribe-2.0 \
    CHORUS_TRANSCRIBE_REVISION=48365bd792a8542f8a833ee468c261106a9dc80d
COPY backend/worker.py backend/
RUN python -c "import os; from pathlib import Path; from worker import MODEL_ID, MODEL_REVISION, SEPARATOR_MODEL; from huggingface_hub import snapshot_download; from audio_separator.separator import Separator; cache = Path(os.environ['CHORUS_MODELS']); Separator(model_file_dir=str(cache / 'separator')).download_model_files(SEPARATOR_MODEL); snapshot_download(MODEL_ID, revision=MODEL_REVISION, cache_dir=cache / 'transcribe', allow_patterns=['model.safetensors', '*config.json', '*tokenizer.json', 'special_tokens_map.json', 'chat_template.jinja', 'README.md'])"
ENV HF_HUB_OFFLINE=1
COPY backend/gpu_alignment.py backend/
COPY runpod/processing.py runpod/
COPY runpod/THIRD_PARTY_NOTICES.md .

FROM base AS demo
RUN python -m pip install --no-cache-dir starlette==1.10.0 uvicorn==0.56.0
COPY runpod/demo.py runpod/demo.html runpod/lyrics.mjs runpod/player.mjs runpod/
EXPOSE 7860
CMD ["python", "runpod/demo.py"]
