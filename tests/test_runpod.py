import base64
from importlib.util import find_spec
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
import wave


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "runpod")]


@unittest.skipUnless(find_spec("starlette"), "Requires the demo dependencies")
class DemoAccessTest(unittest.IsolatedAsyncioTestCase):
    async def test_password_is_optional(self):
        from demo import protect_demo
        from starlette.requests import Request
        from starlette.responses import Response

        async def home(request):
            return Response()

        def request(headers=()):
            return Request({"type": "http", "path": "/", "headers": headers})

        with patch.dict("os.environ", CHORUS_DEMO_PASSWORD=""):
            self.assertEqual((await protect_demo(request(), home)).status_code, 200)

        with patch.dict("os.environ", CHORUS_DEMO_PASSWORD="test-password"):
            self.assertEqual((await protect_demo(request(), home)).status_code, 401)
            auth = b"Basic " + base64.b64encode(b"chorus:test-password")
            self.assertEqual((await protect_demo(request([(b"authorization", auth)]), home)).status_code, 200)


@unittest.skipUnless(find_spec("starlette") and (find_spec("httpx2") or find_spec("httpx")),
                     "Requires the demo test client")
class DemoUploadTest(unittest.TestCase):
    def test_large_upload_retries_and_streams_result(self):
        from demo import app, CHUNK_BYTES
        from starlette.testclient import TestClient

        payload = b"a" * CHUNK_BYTES + b"b" * CHUNK_BYTES + b"last"

        def fake_prepare(source, output):
            self.assertEqual(source.read_bytes(), payload)
            (output / "instrumental.mp3").write_bytes(b"0123456789")
            (output / "original.mp3").write_bytes(b"abcdefghij")
            (output / "lyrics.json").write_text('[{"Text":"hello","Start":0.1,"End":0.5}]', encoding="utf-8")

        with patch.dict("os.environ", CHORUS_DEMO_PASSWORD=""), patch("demo.prepare_demo", fake_prepare):
            with TestClient(app) as client:
                job = client.post("/api/jobs", headers={"Upload-Length": str(len(payload))})
                self.assertEqual(job.status_code, 201)
                url = f"/api/jobs/{job.json()['id']}"

                def send(offset, data):
                    return client.patch(url, headers={"Content-Type": "application/octet-stream",
                                                      "Upload-Offset": str(offset)}, content=data)

                self.assertEqual(send(0, payload[:CHUNK_BYTES + 1]).status_code, 413)
                self.assertEqual(send(0, payload[:CHUNK_BYTES]).json()["received"], CHUNK_BYTES)
                self.assertEqual(send(0, payload[:CHUNK_BYTES]).json()["received"], CHUNK_BYTES)
                self.assertEqual(send(CHUNK_BYTES, payload[CHUNK_BYTES:2 * CHUNK_BYTES]).json()["received"],
                                 2 * CHUNK_BYTES)
                self.assertEqual(send(2 * CHUNK_BYTES, b"last").json()["received"], len(payload))
                for _ in range(100):
                    status = client.get(url).json()
                    if status["state"] != "processing":
                        break
                    time.sleep(0.01)
                self.assertEqual(status["state"], "ready", status)
                audio = client.get(f"{url}/instrumental.mp3", headers={"Range": "bytes=1-3"})
                self.assertEqual((audio.status_code, audio.content), (206, b"123"))
                original = client.get(f"{url}/original.mp3", headers={"Range": "bytes=1-3"})
                self.assertEqual((original.status_code, original.content), (206, b"bcd"))
                self.assertEqual(client.get(f"{url}/lyrics.json").json()[0]["Text"], "hello")


@unittest.skipUnless(shutil.which("ffmpeg"), "Requires FFmpeg")
class DemoProcessingTest(unittest.TestCase):
    def test_long_recording_keeps_lyrics_aligned_across_sections(self):
        from processing import prepare_demo

        elapsed = []

        def fake_prepare(source, output, models, **options):
            shutil.copyfile(source, output / "instrumental.wav")
            (output / "lyrics.json").write_text('[{"Text":"hello","Start":0.1,"End":0.5}]', encoding="utf-8")
            with wave.open(str(source), "rb") as audio:
                elapsed.append(audio.getnframes() / audio.getframerate())

        with TemporaryDirectory() as directory:
            output = Path(directory)
            source = output / "upload.wav"
            with wave.open(str(source), "wb") as audio:
                audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                for _ in range(305):
                    audio.writeframesraw(b"\0" * 16000)
            with patch("processing.prepare", side_effect=fake_prepare):
                prepare_demo(source, output)
            words = json.loads((output / "lyrics.json").read_text(encoding="utf-8"))
            self.assertEqual(len(words), 3)
            self.assertAlmostEqual(sum(elapsed), 305, places=2)
            self.assertAlmostEqual(words[-1]["Start"], sum(elapsed[:-1]) + 0.1)
            self.assertGreater((output / "instrumental.mp3").stat().st_size, 1_000_000)
            self.assertGreater((output / "original.mp3").stat().st_size, 1_000_000)
