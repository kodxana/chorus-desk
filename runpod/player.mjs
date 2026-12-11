import {buildCues, cueAt, displayLine, dotProgress, keepWithNext, splitLyrics, wordProgress} from "./lyrics.mjs";

const byId = id => document.getElementById(id);
const audio = byId("instrumental");
const original = byId("original");
const input = byId("track");
const open = byId("open");
const play = byId("play");
const seek = byId("seek");
const vocals = byId("vocals");
const volume = byId("volume");
const previous = byId("previous");
const current = byId("line");
const next = byId("next");
const dots = byId("dots");
const stage = document.querySelector(".stage");
const spectrum = byId("spectrum");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

let lines = [];
let cues = [];
let shownCue = -2;
let frame;
let lastSync = 0;
let lastSpectrum = 0;
let mixer;

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const wait = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));

function setFill(range) {
  const percent = 100 * (range.valueAsNumber - Number(range.min)) / (Number(range.max) - Number(range.min));
  range.style.setProperty("--fill", `${percent}%`);
}

function timeLabel(seconds) {
  const whole = Math.max(0, Math.floor(seconds || 0));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

function animateLine(element, distance, opacity) {
  element.animate(
    [{opacity, transform: `translateY(${distance}px)`}, {opacity: 1, transform: "translateY(0)"}],
    {duration: 230, easing: "cubic-bezier(.33,1,.68,1)"}
  );
}

function showCue(cue, animate) {
  const index = cue?.line ?? -1;
  const interlude = cue?.interlude === true;
  for (const element of [previous, current, dots, next]) {
    for (const animation of element.getAnimations()) animation.cancel();
  }
  previous.textContent = displayLine(lines[index - 1]);
  next.textContent = displayLine(lines[interlude ? index : index + 1]);
  if (!cue) next.textContent = "";
  current.hidden = interlude;
  dots.hidden = !interlude;
  current.replaceChildren();

  if (!cue) {
    current.textContent = "No lyrics detected";
  } else if (!interlude) {
    const words = lines[index];
    words.forEach((word, i) => {
      if (i > 0) current.append(keepWithNext(words[i - 1]) ? "\u00A0" : " ");
      const span = document.createElement("span");
      span.className = "word";
      span.textContent = word.Text;
      current.append(span);
    });
  }
  if (animate && !reducedMotion.matches) {
    animateLine(previous, 10, .45);
    animateLine(interlude ? dots : current, 18, .52);
    animateLine(next, 12, .35);
  }
}

function renderPosition(position = audio.currentTime, animate = false) {
  seek.value = position;
  setFill(seek);
  byId("elapsed").textContent = timeLabel(position);

  const i = cueAt(cues, position);
  const cue = cues[i];
  if (i !== shownCue) {
    showCue(cue, animate && shownCue >= 0 && i === shownCue + 1);
    shownCue = i;
  }
  if (!cue) return;
  if (cue.interlude) {
    [...dots.children].forEach((dot, index) => {
      const progress = dotProgress(cue, position, index);
      const pulse = !reducedMotion.matches && progress > 0 && progress < 1
        ? .12 * Math.sin(Math.PI * ((position - cue.start) % 1))
        : 0;
      dot.style.opacity = .27 + .73 * progress;
      dot.style.transform = `scale(${.88 + .12 * progress + pulse})`;
    });
    return;
  }
  lines[cue.line].forEach((word, index) => {
    const progress = wordProgress(word, position);
    const span = current.children[index];
    const active = progress > 0 && progress < 1;
    if (active) {
      span.style.setProperty("--sweep", `${136 * progress - 18}%`);
      span.style.setProperty("--emphasis", Math.sin(Math.PI * progress));
    }
    span.toggleAttribute("data-active", active);
    span.toggleAttribute("data-complete", progress === 1);
  });
}

function updateGains() {
  setFill(vocals);
  setFill(volume);
  const percent = vocals.valueAsNumber;
  byId("vocal-value").value = `${percent}%`;
  vocals.setAttribute("aria-valuetext", percent === 0 ? "Instrumental" : percent === 100 ? "Original mix" : `${percent}% vocals`);
  if (!mixer) return;

  const mix = percent / 100;
  const now = mixer.context.currentTime;
  mixer.backing.gain.setTargetAtTime(1 - mix, now, .02);
  mixer.original.gain.setTargetAtTime(mix, now, .02);
  mixer.master.gain.setTargetAtTime(volume.valueAsNumber / 100, now, .02);
}

function startMixer() {
  if (mixer) return mixer.context.resume();
  const context = new AudioContext();
  const backingGain = context.createGain();
  const originalGain = context.createGain();
  const master = context.createGain();
  const analyser = context.createAnalyser();
  analyser.fftSize = 2048;
  analyser.minDecibels = -82;
  analyser.maxDecibels = -18;
  analyser.smoothingTimeConstant = .68;
  const bins = new Uint8Array(analyser.frequencyBinCount);
  const hzPerBin = context.sampleRate / analyser.fftSize;
  const bass = bins.subarray(1, Math.max(2, Math.ceil(220 / hzPerBin)));
  const bandCount = 24;
  const highestBand = Math.min(8500, context.sampleRate / 2);
  const edge = index => Math.floor(50 * (highestBand / 50) ** (index / bandCount) / hzPerBin);
  const bands = Array.from({length: bandCount}, (_, index) => {
    const bar = document.createElement("span");
    const start = Math.max(1, edge(index));
    const end = Math.max(start + 1, edge(index + 1));
    return {bar, bins: bins.subarray(start, end)};
  });
  spectrum.replaceChildren(...bands.map(({bar}) => bar));
  mixer = {context, backing: backingGain, original: originalGain, master, analyser, bins, bass, bands};
  backingGain.gain.value = 1 - vocals.valueAsNumber / 100;
  originalGain.gain.value = vocals.valueAsNumber / 100;
  master.gain.value = volume.valueAsNumber / 100;
  context.createMediaElementSource(audio).connect(backingGain).connect(master);
  context.createMediaElementSource(original).connect(originalGain).connect(master);
  master.connect(analyser).connect(context.destination);
  return context.resume();
}

function renderSpectrum() {
  mixer.analyser.getByteFrequencyData(mixer.bins);
  const bassLevel = mixer.bass.reduce((sum, bin) => sum + bin, 0) / (mixer.bass.length * 255);
  let peakLevel = 0;
  for (const {bar, bins} of mixer.bands) {
    const level = bins.reduce((highest, bin) => Math.max(highest, bin), 0) / 255;
    bar.style.setProperty("--energy", level.toFixed(3));
    peakLevel = Math.max(peakLevel, level);
  }
  stage.style.setProperty("--music-glow", Math.min(1, .9 * bassLevel + .4 * peakLevel).toFixed(3));
}

function resetSpectrum() {
  stage.style.removeProperty("--music-glow");
  for (const bar of spectrum.children) bar.style.removeProperty("--energy");
}

function seekTo(position) {
  audio.currentTime = position;
  original.currentTime = Math.min(position, original.duration);
  original.playbackRate = 1;
  renderPosition(position);
}

function playOriginal() {
  original.currentTime = Math.min(audio.currentTime, original.duration);
  original.playbackRate = 1;
  original.play().catch(() => {});
}

function tick(now) {
  renderPosition(audio.currentTime, true);
  if (!reducedMotion.matches && !audio.seeking && audio.readyState >= HTMLMediaElement.HAVE_FUTURE_DATA && now - lastSpectrum >= 33) {
    renderSpectrum();
    lastSpectrum = now;
  }
  if (now - lastSync > 200 && !audio.seeking && !original.seeking && !original.paused) {
    const drift = original.currentTime - audio.currentTime;
    if (Math.abs(drift) > .09) original.currentTime = Math.min(audio.currentTime, original.duration);
    original.playbackRate = 1 - clamp(drift * .5, -.035, .035);
    lastSync = now;
  }
  if (!audio.paused && !audio.ended) frame = requestAnimationFrame(tick);
}

function showPlayback(playing) {
  play.setAttribute("aria-label", playing ? "Pause" : "Play");
  play.dataset.playing = String(playing);
}

play.addEventListener("click", async () => {
  if (!audio.paused) {
    audio.pause();
    return;
  }
  if (audio.ended || audio.currentTime >= audio.duration - .075) seekTo(0);
  try {
    const mixerReady = startMixer();
    playOriginal();
    await Promise.all([mixerReady, audio.play()]);
  } catch (error) {
    audio.pause();
    original.pause();
    if (error.name !== "AbortError") showError("Could not start playback. Open the song and try again.");
  }
});

audio.addEventListener("playing", () => {
  if (original.paused && !audio.ended) playOriginal();
  showPlayback(true);
  cancelAnimationFrame(frame);
  frame = requestAnimationFrame(tick);
});
audio.addEventListener("waiting", () => {
  original.pause();
  resetSpectrum();
});
audio.addEventListener("seeking", resetSpectrum);
audio.addEventListener("pause", () => {
  original.pause();
  showPlayback(false);
  cancelAnimationFrame(frame);
  resetSpectrum();
  renderPosition();
});
audio.addEventListener("ended", () => {
  original.pause();
  showPlayback(false);
  cancelAnimationFrame(frame);
  resetSpectrum();
  renderPosition(audio.duration);
});
reducedMotion.addEventListener("change", resetSpectrum);
seek.addEventListener("input", () => seekTo(seek.valueAsNumber));
vocals.addEventListener("input", updateGains);
volume.addEventListener("input", updateGains);
updateGains();

async function getJSON(url, options, retries = 0) {
  for (let attempt = 0; ; attempt++) {
    try {
      const response = await fetch(url, options);
      const data = response.headers.get("content-type")?.includes("application/json") ? await response.json() : null;
      if (!response.ok || !data || data.error) {
        const error = new Error(data?.error ?? "The connection closed. Try again.");
        error.retryable = response.status >= 500 || response.status === 408 || response.status === 409;
        throw error;
      }
      return data;
    } catch (error) {
      if (attempt === retries || error.retryable === false) throw error;
      await wait(750 * (attempt + 1));
    }
  }
}

function loadMedia(media, url) {
  return new Promise((resolve, reject) => {
    const events = new AbortController();
    media.addEventListener("loadedmetadata", () => {
      events.abort();
      resolve();
    }, {signal: events.signal});
    media.addEventListener("error", () => {
      events.abort();
      reject(new Error("Could not load the prepared audio."));
    }, {signal: events.signal});
    media.src = url;
  });
}

function showError(message) {
  byId("work-title").textContent = "Couldn’t open this song";
  byId("status").classList.add("error");
  byId("status").textContent = message;
  byId("preparation").hidden = true;
  byId("empty").hidden = true;
  byId("lyrics-panel").hidden = true;
  byId("transport").hidden = true;
  byId("export").hidden = true;
  byId("work").hidden = false;
}

async function openTrack(file) {
  if (open.disabled || !file) return;
  if (!file.size) {
    showError("Choose a nonempty audio file.");
    return;
  }
  open.disabled = true;
  audio.pause();
  original.pause();
  const title = file.name.replace(/\.[^.]+$/, "");
  const status = byId("status");
  const progress = byId("preparation");
  byId("track-title").textContent = title;
  byId("work-title").textContent = title;
  status.classList.remove("error");
  status.textContent = "Starting upload…";
  progress.value = 0;
  progress.hidden = false;
  byId("empty").hidden = true;
  byId("lyrics-panel").hidden = true;
  byId("transport").hidden = true;
  byId("export").hidden = true;
  byId("work").hidden = false;

  let url;
  let uploaded = 0;
  try {
    const {id, chunk_bytes} = await getJSON("./api/jobs", {
      method: "POST",
      headers: {"Upload-Length": String(file.size)}
    });
    url = `./api/jobs/${id}`;
    let job;
    while (uploaded < file.size) {
      status.textContent = `Uploading… ${Math.floor(100 * uploaded / file.size)}%`;
      progress.value = uploaded / file.size;
      job = await getJSON(url, {
        method: "PATCH",
        headers: {"Content-Type": "application/octet-stream", "Upload-Offset": String(uploaded)},
        body: file.slice(uploaded, uploaded + chunk_bytes)
      }, 3);
      if (job.received <= uploaded) throw new Error("The upload could not advance. Try again.");
      uploaded = job.received;
    }

    status.textContent = "Separating vocals and timing lyrics…";
    progress.removeAttribute("value");
    while (job.state === "processing") {
      await wait(2500);
      job = await getJSON(url, {}, 3);
    }
    if (job.state !== "ready") throw new Error("Could not prepare the song.");
    status.textContent = "Opening audio…";
    const [words] = await Promise.all([
      getJSON(`${url}/lyrics.json`),
      loadMedia(audio, `${url}/instrumental.mp3`),
      loadMedia(original, `${url}/original.mp3`)
    ]);

    lines = splitLyrics(words);
    cues = buildCues(lines, audio.duration);
    shownCue = -2;
    vocals.value = 0;
    updateGains();
    seek.max = audio.duration;
    byId("total").textContent = timeLabel(audio.duration);
    byId("backing").href = `${url}/instrumental.mp3`;
    byId("lyrics-download").href = `${url}/lyrics.json`;
    byId("export").open = false;
    byId("export").hidden = false;
    byId("work").hidden = true;
    byId("lyrics-panel").hidden = false;
    byId("transport").hidden = false;
    renderPosition(0);
  } catch (error) {
    if (url && uploaded < file.size) fetch(url, {method: "DELETE"}).catch(() => {});
    showError(error.message || "Could not prepare the song.");
  } finally {
    open.disabled = false;
  }
}

open.addEventListener("click", () => input.click());
input.addEventListener("change", () => {
  openTrack(input.files[0]);
  input.value = "";
});
window.addEventListener("dragover", event => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  stage.classList.toggle("dragging", !open.disabled);
});
window.addEventListener("dragleave", event => {
  if (!event.relatedTarget) stage.classList.remove("dragging");
});
window.addEventListener("drop", event => {
  if (!event.dataTransfer.files.length) return;
  event.preventDefault();
  stage.classList.remove("dragging");
  openTrack(event.dataTransfer.files[0]);
});
