import argparse
from contextlib import nullcontext
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback
import wave


MODEL_ID = os.environ.get("CHORUS_TRANSCRIBE_MODEL", "CohereLabs/cohere-transcribe-2.0-nano")
MODEL_REVISION = os.environ.get("CHORUS_TRANSCRIBE_REVISION", "5c711e69110b7a9759876fe2e1ad4d831ab7bdc8")
SEPARATOR_MODEL = "vocals_mel_band_roformer.ckpt"
PREPARED_FILES = ("instrumental.wav", "lyrics.json")


class AudioInputError(RuntimeError):
    pass


def status(message):
    print(f"STATUS|{message}", flush=True)


def ffmpeg(source, destination, *options, input_options=(), timeout=None):
    try:
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
             "-protocol_whitelist", "file", *input_options, "-i", str(source), "-map", "0:a:0",
             *options, str(destination)],
            check=True, capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as error:
        raise RuntimeError("FFmpeg is missing. Install FFmpeg and reopen Chorus Desk.") from error
    except subprocess.CalledProcessError as error:
        detail = error.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise AudioInputError(f"Unable to decode audio. {detail[-1] if detail else ''}") from error


def separate(source, output, cache):
    import torch
    from audio_separator.separator import Separator

    if torch.cuda.is_available():
        print(f"DEVICE|GPU · {torch.cuda.get_device_name(0)}", flush=True)
    else:
        torch.set_num_threads(min(8, os.cpu_count() or 1))
        print("DEVICE|CPU", flush=True)
    separator = Separator(
        model_file_dir=str(cache), output_dir=str(output), output_format="WAV",
        use_soundfile=True, mdxc_params={"overlap": 2},
    )
    # shortcut: two overlapping windows favor short waits, raise for cleaner stem boundaries.
    separator.load_model(SEPARATOR_MODEL)
    print("SEPARATE|", flush=True)
    separator.separate(str(source), {
        "Vocals": "vocals", "Instrumental": "instrumental", "Other": "instrumental",
    })
    if not all((output / name).is_file() for name in ("vocals.wav", "instrumental.wav")):
        raise RuntimeError("Vocal separation did not return both audio tracks.")


def transcribe(source, cache):
    import soundfile
    import torch
    from huggingface_hub import hf_hub_download
    from huggingface_hub.constants import HF_HUB_OFFLINE
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cuda":
        print(f"DEVICE|GPU · {torch.cuda.get_device_name(0)}", flush=True)
    else:
        torch.set_num_threads(min(8, os.cpu_count() or 1))
        print("DEVICE|CPU · lyric timing", flush=True)
    options = dict(cache_dir=cache, revision=MODEL_REVISION)
    model_path = MODEL_ID
    if HF_HUB_OFFLINE:
        # The image caches only the files needed for inference, including the alignment tokenizer.
        weights = hf_hub_download(MODEL_ID, "model.safetensors", local_files_only=True, **options)
        model_path = Path(weights).parent
        options = {}
    processor = AutoProcessor.from_pretrained(model_path, **options)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        model_path, dtype=torch.float32, use_safetensors=True, **options
    ).to(device).eval()
    status("Transcribing the lyrics…")

    audio, rate = soundfile.read(source, dtype="float32")
    if rate != 16000:
        raise RuntimeError("The lyrics model requires a 16 kHz vocal track.")
    request_options = {}
    if device.type == "cuda":
        from transformers.models.cohere_asr.feature_extraction_cohere_asr import CohereAsrFeatureExtractor

        class GpuFeatures(CohereAsrFeatureExtractor):
            def pad(self, *args, **kwargs):
                return super().pad(*args, **kwargs).to(device)

        processor.feature_extractor = GpuFeatures.from_dict(processor.feature_extractor.to_dict())
        request_options["processor_kwargs"] = {"audio_kwargs": {"device": str(device)}}
    inputs = processor.apply_transcription_request(audio, language=None, **request_options)
    inputs = inputs.to(model.device, dtype=model.dtype)
    # Use PyTorch's GPU convolutions on AMD to avoid the Windows MIOpen lock failure.
    convolution = torch.backends.cudnn.flags(enabled=False) if torch.version.hip and device.type == "cuda" else nullcontext()
    with torch.inference_mode(), convolution:
        outputs = model.generate(**inputs, return_alignment_logits=True)
    transcripts = processor.decode(outputs.sequences, skip_special_tokens=True)
    status("Timing each word…")
    with torch.inference_mode():
        if device.type == "cuda":
            from gpu_alignment import align_words

            timestamps = align_words(
                processor, transcripts, outputs.alignment_logits, inputs["attention_mask"], inputs["audio_chunk_index"]
            )
        else:
            timestamps = processor.align_word_timestamps(
                transcripts, outputs.alignment_logits, inputs["attention_mask"],
                language=None, audio_chunk_index=inputs["audio_chunk_index"],
            )
    return [
        {"Text": word["text"].strip(), "Start": start, "End": end}
        for result in timestamps
        for word in result["chunks"]
        for start, end in [word["timestamp"]]
        if word["text"].strip() and start is not None and end is not None
        and math.isfinite(start) and math.isfinite(end) and 0 <= start < end
    ]


def prepared_path(source, models):
    with source.open("rb") as audio_file:
        fingerprint = hashlib.file_digest(audio_file, "sha256").hexdigest()
    return models.parent / "prepared" / "v1" / fingerprint


def save_prepared(output, cached):
    cached.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cached.parent) as temp:
        for file in PREPARED_FILES:
            shutil.copyfile(output / file, Path(temp) / file)
        try:
            Path(temp).rename(cached)
        except FileExistsError:
            # Another window finished preparing this song first.
            if not all((cached / file).is_file() for file in PREPARED_FILES):
                raise


def prepare(source, output, models, require_gpu=False, *, max_seconds=None, cache_prepared=True):
    output.mkdir(parents=True, exist_ok=True)
    status("Reading the audio file…")
    original = output / "original.wav"
    pcm = ("-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le")
    if max_seconds is None:
        ffmpeg(source, original, *pcm)
    else:
        try:
            ffmpeg(source, original, *pcm, "-t", str(max_seconds + 1), timeout=30,
                   input_options=("-format_whitelist", "mp3,wav,flac,ogg,mov,aac,matroska,webm"))
        except (AudioInputError, subprocess.TimeoutExpired) as error:
            raise AudioInputError("Could not read the audio. Try an MP3, WAV, FLAC, OGG, M4A, AAC, or WebM file.") from error
        with wave.open(str(original), "rb") as audio:
            if not audio.getnframes():
                raise AudioInputError("The uploaded file contains no audio.")
            if audio.getnframes() > max_seconds * audio.getframerate():
                raise AudioInputError(f"Audio must be {max_seconds // 60} minutes or shorter.")

    cached = prepared_path(source, models) if cache_prepared else None
    if cached is not None and all((cached / file).is_file() for file in PREPARED_FILES):
        status("Opening the saved karaoke track…")
        for file in PREPARED_FILES:
            shutil.copyfile(cached / file, output / file)
        return

    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    if require_gpu:
        import torch

        if not torch.cuda.is_available():
            if os.name == "nt":
                raise RuntimeError("The GPU runtime could not access the Radeon. Check the graphics driver and reopen the app.")
            raise RuntimeError("PyTorch could not access a CUDA GPU.")
    models_bundled = os.environ.get("HF_HUB_OFFLINE") == "1"
    status("Loading the bundled separator…" if models_bundled else "Loading the separator. First use may download the model…")
    separate(original, output, models / "separator")

    status("Loading the bundled lyrics model…" if models_bundled else "Loading the lyrics model. First use may download the model…")
    voice = output / "voice-16k.wav"
    ffmpeg(output / "vocals.wav", voice, "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le")
    words = transcribe(voice, models / "transcribe")
    (output / "lyrics.json").write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    if cached is not None:
        save_prepared(output, cached)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prepare a song for Chorus Desk")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("models", type=Path)
    parser.add_argument("--gpu", action="store_true")
    arguments = parser.parse_args()
    try:
        prepare(arguments.source.resolve(), arguments.output.resolve(), arguments.models.resolve(), arguments.gpu)
    except Exception as error:
        traceback.print_exc()
        print(f"ERROR|{type(error).__name__}: {' '.join(str(error).split())}", flush=True)
        sys.exit(1)
