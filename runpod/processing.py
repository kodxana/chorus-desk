import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import wave

from worker import AudioInputError, ffmpeg, prepare


def encode_mix(parts, playlist, destination):
    playlist.write_text("".join(f"file '{part.name}'\n" for part in parts), encoding="utf-8")
    ffmpeg(playlist, destination, "-c:a", "libmp3lame", "-b:a", "128k", input_options=("-f", "concat"))


def prepare_demo(source, output):
    models = Path(os.environ.get("CHORUS_MODELS", "/opt/chorus-models"))
    with TemporaryDirectory(dir=output) as directory:
        work = Path(directory)
        try:
            ffmpeg(
                source, work / "part-%08d.wav", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
                "-f", "segment", "-segment_time", "120", "-reset_timestamps", "1",
                input_options=("-format_whitelist", "mp3,wav,flac,ogg,mov,aac,matroska,webm"),
            )
        except AudioInputError as error:
            if "No space left on device" in str(error):
                raise AudioInputError("The Pod ran out of disk space. Use a larger container disk for this recording.") from error
            raise AudioInputError("Could not read the audio. Try an MP3, WAV, FLAC, OGG, M4A, AAC, or WebM file.") from error

        segments = []
        for segment in sorted(work.glob("part-*.wav")):
            with wave.open(str(segment), "rb") as audio:
                frames = audio.getnframes()
            if frames:
                segments.append((segment, frames))
        if not segments:
            raise AudioInputError("The uploaded file contains no audio.")
        encode_mix([segment for segment, _ in segments], work / "original.txt", output / "original.mp3")

        stems = []
        words = []
        elapsed_frames = 0
        for segment, frames in segments:
            offset = elapsed_frames / 44100
            stem = segment.with_name(f"{segment.stem}-instrumental.wav")
            with TemporaryDirectory(dir=work) as chunk_directory:
                chunk = Path(chunk_directory)
                prepare(segment, chunk, models, require_gpu=True, cache_prepared=False)
                for word in json.loads((chunk / "lyrics.json").read_text(encoding="utf-8")):
                    words.append({"Text": word["Text"], "Start": word["Start"] + offset, "End": word["End"] + offset})
                (chunk / "instrumental.wav").replace(stem)
            stems.append(stem)
            segment.unlink()
            elapsed_frames += frames

        encode_mix(stems, work / "instrumental.txt", output / "instrumental.mp3")
        (output / "lyrics.json").write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
