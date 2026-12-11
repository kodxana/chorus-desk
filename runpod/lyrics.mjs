// Keep phrase and cue behavior in step with the desktop player in Lyrics.cs.
const minimumInterlude = 2.4;
const lineHold = 0.45;
const longPhrase = 92;
const needsNextWord = new Set((
  "a an the my your our their his her its this that these those " +
  "at by for from in into of on over to under with without beneath between above about than " +
  "and or but because if when is are was were will can could would should"
).split(" "));
const clauseStarters = new Set("and but because when while until though before after so".split(" "));
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const trailingMark = text => text.replace(/["'”’)\]」』]+$/u, "").at(-1) ?? "";

export function keepWithNext(word) {
  return needsNextWord.has(word.Text.toLowerCase());
}

function addPhrases(lines, sentence) {
  if (!sentence.length) return;

  let remaining = sentence.reduce((length, word) => length + word.Text.length + 1, -1);
  let start = 0;
  while (remaining > longPhrase) {
    let best = -Infinity;
    let cut = start;
    let lengthAtCut = 0;
    let length = 0;
    for (let i = start + 1; i < sentence.length - 1; i++) {
      const previous = sentence[i - 1];
      length += previous.Text.length + (i === start + 1 ? 0 : 1);
      if (length > longPhrase) break;
      if (length < 25 || remaining - length < 13 || keepWithNext(previous)) continue;

      const next = sentence[i];
      let score = -Math.abs(length - 52) + clamp(next.Start - previous.End, 0, 1) * 28;
      if (",;:—，；、：".includes(trailingMark(previous.Text) || "\0")) score += 30;
      if (clauseStarters.has(next.Text.toLowerCase())) score += 16;
      if (score > best) {
        best = score;
        cut = i;
        lengthAtCut = length;
      }
    }
    if (cut === start) break;
    lines.push(sentence.slice(start, cut));
    start = cut;
    remaining -= lengthAtCut + 1;
  }
  lines.push(sentence.slice(start));
}

export function splitLyrics(words) {
  const lines = [];
  let sentence = [];
  for (const word of [...words].sort((a, b) => a.Start - b.Start)) {
    const previous = sentence.at(-1);
    if (previous) {
      const gap = word.Start - previous.End;
      if (".!?…。！？؟।".includes(trailingMark(previous.Text) || "\0") || gap >= minimumInterlude ||
          (gap >= 1.25 && sentence.length >= 3 && !keepWithNext(previous))) {
        addPhrases(lines, sentence);
        sentence = [];
      }
    }
    sentence.push(word);
  }
  addPhrases(lines, sentence);
  return lines;
}

export function displayLine(line) {
  return line?.map((word, i) => (i === 0 ? "" : keepWithNext(line[i - 1]) ? "\u00A0" : " ") + word.Text).join("") ?? "";
}

export function buildCues(lines, duration) {
  const cues = [];
  let start = 0;
  for (let i = 0; i < lines.length && start < duration; i++) {
    const entrance = lines[i][0].Start;
    const lastWordEnd = i === 0 ? 0 : lines[i - 1].at(-1).End;
    if (entrance - lastWordEnd >= minimumInterlude) {
      const end = Math.min(entrance, duration);
      cues.push({line: i, start, end, interlude: true});
      start = end;
    }

    const next = i + 1 === lines.length ? duration
      : Math.min(duration, lines[i].at(-1).End + lineHold, lines[i + 1][0].Start);
    if (next > start) cues.push({line: i, start, end: next, interlude: false});
    start = Math.max(start, next);
  }
  return cues;
}

export function cueAt(cues, position) {
  let low = 0;
  let high = cues.length;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (cues[middle].start <= position) low = middle + 1;
    else high = middle;
  }
  return low - 1;
}

export function dotProgress(cue, position, dot) {
  return clamp(3 * (position - cue.start) / (cue.end - cue.start) - dot, 0, 1);
}

export function wordProgress(word, position) {
  return word.End > word.Start ? clamp((position - word.Start) / (word.End - word.Start), 0, 1)
    : Number(position >= word.End);
}
