import torch
from torch.nn import functional as F
from transformers.models.cohere_asr_v2.processing_cohere_asr_v2 import _unaligned_words


def trace_path(predecessors, states, final):
    # Compose the predecessor maps in parallel, doubling the number of frames covered each pass.
    steps = torch.stack([*predecessors, states])
    jump = 1
    while jump < len(steps):
        steps = torch.cat((steps[:-jump].gather(1, steps[jump:]), steps[-jump:]))
        jump *= 2
    return steps.gather(1, final.reshape(1, 1).expand(len(steps), 1)).squeeze(1)


def label_spans(logits, labels, blank):
    """Find the best monotonic CTC path, including blanks between repeated labels."""
    device = logits.device
    targets = torch.tensor(labels, device=device)
    symbols = torch.full((2 * len(labels) + 1,), blank, device=device)
    symbols[1::2] = targets
    states = torch.arange(len(symbols), device=device)
    can_skip = (symbols[2:] != blank) & (symbols[2:] != symbols[:-2])
    emissions = logits.index_select(1, symbols).float()
    scores = emissions[0].masked_fill(states >= 2, -torch.inf)
    predecessors = []
    for frame in emissions[1:]:
        one = F.pad(scores[:-1], (1, 0), value=-torch.inf)
        two = F.pad(scores[:-2].masked_fill(~can_skip, -torch.inf), (2, 0), value=-torch.inf)
        scores, advance = torch.stack((scores, one, two)).max(dim=0)
        scores = scores + frame
        predecessors.append(states - advance)
    path = trace_path(predecessors, states, scores[-2:].argmax() + len(symbols) - 2)
    labels_only = states[1::2].contiguous()
    return torch.stack((
        torch.searchsorted(path, labels_only),
        torch.searchsorted(path, labels_only, right=True),
    ), dim=1)


def refine_boundaries(logits, anchors, window, penalty, min_duration):
    """Score nearby word edges without allowing them to overlap."""
    device = logits.device
    anchor = anchors.flatten()
    offsets = torch.arange(-window, window + 1, device=device)
    states = offsets + window
    positions = anchor[:, None] + offsets
    edge = torch.arange(len(anchor), device=device) % 2
    scores = F.logsigmoid(logits.float())
    emissions = scores[positions.clamp(0, len(scores) - 1), edge[:, None]].double()
    emissions = emissions - penalty * offsets.abs()
    emissions = emissions.masked_fill((positions < 0) | (positions > len(scores)), -torch.inf)
    limits = positions[1:] - min_duration * edge[1:, None] - positions[:-1, :1]

    best = emissions[0]
    predecessors = []
    for frame, limit in zip(emissions[1:], limits, strict=True):
        cumulative, indices = best.cummax(dim=0)
        reachable = limit.clamp(0, len(states) - 1)
        best = frame + cumulative[reachable].masked_fill(limit < 0, -torch.inf)
        predecessors.append(indices[reachable])
    final = best.argmax()
    path = trace_path(predecessors, states, final)
    aligned = positions.gather(1, path[:, None]).reshape_as(anchors)
    return torch.where(torch.isfinite(best).any(), aligned, anchors)


def align_words(processor, transcripts, logits, attention_mask, chunk_index, language=None):
    """Time one decoded transcript per audio chunk on the logits' GPU."""
    blank = processor.alignment_tokenizer.convert_tokens_to_ids(processor.word_start_token)
    hop = processor.feature_extractor.hop_length / processor.feature_extractor.sampling_rate
    stride = processor.subsampling_factor
    aligned = []
    for row, (text, length) in enumerate(zip(transcripts, attention_mask.sum(-1).tolist(), strict=True)):
        words, labels, repeats = processor._alignment_targets(text, language)
        if not labels:
            aligned.append(([], [], None))
            continue
        frames = (length + stride - 1) // stride
        split = 2 if frames < len(labels) + repeats else 1
        if frames * split < len(labels) + repeats:
            aligned.append(([], _unaligned_words(words), "Too few audio frames to time these words."))
            continue

        row_logits = logits.word_timestamp_logits[row, :frames]
        if split == 2:
            row_logits = row_logits.repeat_interleave(split, dim=0)
        spans = label_spans(row_logits, labels, blank) * (stride // split)
        timeable = [(word, len(tokens)) for word, tokens in words if tokens]
        ends = torch.tensor([count for _, count in timeable], device=spans.device).cumsum(0)
        starts = F.pad(ends[:-1], (1, 0))
        anchors = torch.stack((spans[starts, 0], spans[ends - 1, 1]), dim=1)
        if logits.word_boundary_logits is not None:
            anchors = refine_boundaries(
                logits.word_boundary_logits[row, :length], anchors,
                processor.word_boundary_window_frames, processor.word_boundary_penalty,
                processor.word_boundary_min_duration_frames,
            )
        timed = [(word, start * hop, end * hop)
                 for (word, _), (start, end) in zip(timeable, anchors.clamp(max=length).tolist(), strict=True)]
        aligned.append((timed, [], None))

    return processor._audio_outputs(transcripts, [language] * len(transcripts), aligned, attention_mask, chunk_index)
