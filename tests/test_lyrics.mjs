import assert from "node:assert/strict";
import {test} from "node:test";
import {buildCues, cueAt, displayLine, dotProgress, splitLyrics, wordProgress} from "../runpod/lyrics.mjs";

test("desktop sentence breaks, connecting words, and interlude timing", () => {
  const first = {Text: "Life", Start: 5, End: 5.4};
  const sentence = [first, ...[
    ["to", 5.4, 5.7], ["survive", 5.7, 6], ["is", 6, 6.1], ["so", 6.1, 6.2],
    ["hard", 6.2, 6.6], ["beneath", 6.6, 7], ["the", 7, 7.1], ["layers", 7.1, 7.4],
    ["of", 7.4, 7.6], ["this", 7.6, 8], ["reality.”", 8, 8.6]
  ].map(([Text, Start, End]) => ({Text, Start, End}))];
  const lines = splitLyrics([...sentence, {Text: "Again.", Start: 13, End: 14}]);
  const cues = buildCues(lines, 16);
  assert.equal(lines.length, 2);
  assert.deepEqual(lines[0], sentence);
  assert.match(displayLine(lines[0]), /beneath\u00A0the\u00A0layers/u);
  assert.equal(cues.length, 4);
  assert.deepEqual(cues[0], {line: 0, start: 0, end: 5, interlude: true});
  assert.equal(cues[cueAt(cues, 10)].interlude, true);
  assert.equal(cues[cueAt(cues, 13)].interlude, false);
  assert.equal(cues[cueAt(cues, 15)].line, 1);
  assert.equal(cueAt([], 2), -1);
  assert.deepEqual([0, 1, 2].map(dot => dotProgress(cues[0], 2.5, dot)), [1, .5, 0]);
  assert.ok(Math.abs(wordProgress(first, 5.2) - .5) < 1e-10);
});

test("a long desktop phrase splits at a clause and preserves every word", () => {
  const text = "When the lights in the valley all turn to gold, we can follow the path home beneath the stars and sleep peacefully tonight.";
  const words = text.split(" ").map((Text, i) => ({Text, Start: i * .2, End: (i + 1) * .2}));
  const lines = splitLyrics(words);
  assert.equal(lines.length, 2);
  assert.equal(lines[0].at(-1).Text, "gold,");
  assert.deepEqual(lines.flat(), words);
});
