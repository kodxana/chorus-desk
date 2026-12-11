import sys
import unittest
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from gpu_alignment import label_spans, refine_boundaries


class AlignmentTest(unittest.TestCase):
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    def test_ctc_leaves_a_blank_between_identical_labels(self):
        labels = torch.tensor([0, 1, 1, 0, 1, 2, 2, 0], device=self.device)
        logits = torch.nn.functional.one_hot(labels, num_classes=3).float() * 10
        spans = label_spans(logits, [1, 1, 2], blank=0)
        self.assertEqual(spans.device.type, self.device.type)
        self.assertEqual(spans.tolist(), [[1, 3], [4, 5], [5, 7]])

    def test_refined_boundaries_stay_ordered_and_can_touch_the_end(self):
        logits = torch.zeros(8, 2, device=self.device)
        logits[1, 0] = 4
        logits[4, 1] = 4
        logits[4, 0] = 4
        logits[-1, 1] = 4
        anchors = torch.tensor([[2, 3], [5, 8]], device=self.device)
        refined = refine_boundaries(logits, anchors, window=2, penalty=.05, min_duration=2)
        self.assertEqual(refined.device.type, self.device.type)
        self.assertEqual(refined.tolist(), [[1, 4], [4, 8]])
        infeasible = refine_boundaries(logits, anchors, window=0, penalty=.05, min_duration=2)
        self.assertEqual(infeasible.tolist(), anchors.tolist())
