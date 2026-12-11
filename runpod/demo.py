import asyncio
import base64
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
import errno
import hmac
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import ClientDisconnect
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from processing import AudioInputError, prepare_demo


CHUNK_BYTES = 4 * 1024 * 1024
UPLOAD_IDLE_SECONDS = 600
RESULT_IDLE_SECONDS = 3600
RESULT_FILES = {"instrumental.mp3": "audio/mpeg", "original.mp3": "audio/mpeg", "lyrics.json": "application/json"}


@dataclass
class TrackJob:
    size: int
    workspace: TemporaryDirectory = field(default_factory=TemporaryDirectory)
    received: int = 0
    state: str = "uploading"
    touched: float = field(default_factory=monotonic)
    error: str | None = None

    @property
    def path(self):
        return Path(self.workspace.name)

    def snapshot(self):
        return {"received": self.received, "state": self.state, "error": self.error}


def expire_jobs(state):
    now = monotonic()
    for key, job in list(state.jobs.items()):
        if job.state == "processing" or (job.state == "uploading" and state.uploading.locked()):
            continue
        lifetime = UPLOAD_IDLE_SECONDS if job.state == "uploading" else RESULT_IDLE_SECONDS
        if now - job.touched >= lifetime:
            state.jobs.pop(key).workspace.cleanup()


@asynccontextmanager
async def lifespan(app):
    app.state.jobs = {}
    app.state.uploading = asyncio.Lock()

    async def reap():
        while True:
            await asyncio.sleep(60)
            expire_jobs(app.state)

    cleaner = asyncio.create_task(reap())
    try:
        yield
    finally:
        cleaner.cancel()
        with suppress(asyncio.CancelledError):
            await cleaner
        for job in app.state.jobs.values():
            if job.state != "processing":
                job.workspace.cleanup()


async def home(request):
    return FileResponse(Path(__file__).with_name("demo.html"))


async def script(request):
    return FileResponse(Path(__file__).with_name(request.url.path.rsplit("/", 1)[-1]), media_type="text/javascript")


def karaoke(job):
    source = job.path / "upload"
    try:
        prepare_demo(source, job.path)
    except AudioInputError as error:
        return str(error)
    except OSError as error:
        if error.errno == errno.ENOSPC:
            return "The Pod ran out of disk space. Use a larger container disk for this recording."
        logging.exception("Could not write karaoke files")
        return "Could not write the karaoke files. Check the Pod logs for details."
    except Exception:
        logging.exception("Karaoke processing failed")
        return "Karaoke processing failed. Check the Pod logs for details."
    finally:
        with suppress(OSError):
            source.unlink(missing_ok=True)


async def create_job(request):
    state = request.app.state
    expire_jobs(state)
    if any(job.state in {"uploading", "processing"} for job in state.jobs.values()):
        return JSONResponse({"error": "Another track is uploading or processing. Try again shortly."}, status_code=409)
    try:
        size = int(request.headers.get("upload-length", ""))
    except ValueError:
        size = 0
    if size <= 0:
        return JSONResponse({"error": "Choose a nonempty audio file."}, status_code=400)
    key = uuid4().hex
    state.jobs[key] = TrackJob(size)
    return JSONResponse({"id": key, "chunk_bytes": CHUNK_BYTES}, status_code=201)


async def track_job(request):
    state = request.app.state
    key = request.path_params["job"]
    job = state.jobs.get(key)
    if job is None:
        return JSONResponse({"error": "This track has expired. Upload it again."}, status_code=404)
    job.touched = monotonic()
    if request.method == "GET":
        return JSONResponse(job.snapshot())
    if request.method == "DELETE":
        if job.state == "uploading" and not state.uploading.locked():
            state.jobs.pop(key).workspace.cleanup()
        return JSONResponse(job.snapshot())
    if job.state != "uploading" or request.headers.get("upload-offset") != str(job.received):
        return JSONResponse(job.snapshot())
    if request.headers.get("content-type") != "application/octet-stream":
        return JSONResponse({"error": "Send the audio chunk as a binary upload."}, status_code=415)
    if state.uploading.locked():
        return JSONResponse({"error": "The previous chunk is still uploading."}, status_code=409)

    async with state.uploading:
        chunk = bytearray()
        allowed = min(CHUNK_BYTES, job.size - job.received)
        try:
            async with asyncio.timeout(90):
                async for data in request.stream():
                    if len(chunk) + len(data) > allowed:
                        return JSONResponse({"error": "This upload chunk is too large."}, status_code=413)
                    chunk.extend(data)
        except (ClientDisconnect, TimeoutError):
            return JSONResponse({"error": "The upload was interrupted."}, status_code=408)
        if not chunk:
            return JSONResponse({"error": "Send a nonempty audio chunk."}, status_code=400)

        try:
            with (job.path / "upload").open("ab") as recording:
                recording.write(chunk)
        except OSError as error:
            job.state = "error"
            job.workspace.cleanup()
            if error.errno == errno.ENOSPC:
                job.error = "The Pod ran out of disk space. Use a larger container disk for this recording."
                return JSONResponse(job.snapshot(), status_code=507)
            logging.exception("Could not save an upload chunk")
            job.error = "Could not save the upload. Check the Pod logs for details."
            return JSONResponse(job.snapshot(), status_code=500)

        job.received += len(chunk)
        job.touched = monotonic()
        if job.received == job.size:
            job.state = "processing"
            work = asyncio.get_running_loop().run_in_executor(None, karaoke, job)

            def finish(completed):
                job.error = completed.result()
                job.state = "error" if job.error else "ready"
                job.touched = monotonic()

            work.add_done_callback(finish)
        return JSONResponse(job.snapshot())


async def download(request):
    job = request.app.state.jobs.get(request.path_params["job"])
    name = request.path_params["file"]
    if job is None or job.state != "ready" or name not in RESULT_FILES:
        return JSONResponse({"error": "The requested result is unavailable."}, status_code=404)
    job.touched = monotonic()
    return FileResponse(job.path / name, media_type=RESULT_FILES[name])


app = Starlette(routes=[
    Route("/", home),
    Route("/lyrics.mjs", script),
    Route("/player.mjs", script),
    Route("/health", lambda request: JSONResponse({"status": "ok"})),
    Route("/api/jobs", create_job, methods=["POST"]),
    Route("/api/jobs/{job}", track_job, methods=["GET", "PATCH", "DELETE"]),
    Route("/api/jobs/{job}/{file}", download),
], lifespan=lifespan)


async def protect_demo(request, call_next):
    password = os.environ.get("CHORUS_DEMO_PASSWORD")
    if password and request.url.path != "/health":
        scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
        expected = base64.b64encode(f"chorus:{password}".encode("utf-8"))
        if scheme.lower() != "basic" or not hmac.compare_digest(credentials.encode(), expected):
            return JSONResponse({"error": "Sign in to Chorus Desk."}, status_code=401,
                                headers={"WWW-Authenticate": 'Basic realm="Chorus Desk", charset="UTF-8"'})

    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


app.add_middleware(BaseHTTPMiddleware, dispatch=protect_demo)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=7860)
