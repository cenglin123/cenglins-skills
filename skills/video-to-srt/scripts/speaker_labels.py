"""Match the local 10 ms activity grid to aligned words, including short replies."""

from pathlib import Path


class ActivityError(ValueError):
    """A bad shared timeline cannot be fixed by changing the ASR engine or device."""


def load_activity(path):
    import numpy as np

    try:
        scores = np.load(Path(path), mmap_mode="r", allow_pickle=False)
    except (OSError, EOFError, ValueError, OverflowError) as exc:
        raise ActivityError(f"说话人时间轴读取失败：{exc}") from exc
    if not isinstance(scores, np.ndarray):
        scores.close()
        raise ActivityError("说话人时间轴须为单个数组")
    if (scores.ndim != 2 or scores.shape[1] != 8 or not len(scores)
            or scores.dtype != np.float32 or not np.isfinite(scores).all()
            or scores.min() < 0 or scores.max() > 1):
        raise ActivityError("无效的说话人时间轴")
    return scores


def _slice(scores, start, end):
    lo = max(0, round(start * 100))
    hi = max(lo + 1, round(end * 100))
    return scores[lo:hi]


def tag(scores, start, end, speaker=None):
    """Flag sustained simultaneous activity without claiming to separate the voices."""
    frames = _slice(scores, start, end)
    if not len(frames):
        return "【未确定】"
    if speaker is None:
        speaker = int(frames.sum(axis=0).argmax())
    if frames[:, speaker].max() <= .5:
        return "【未确定】"
    active = (frames > .5).sum(axis=1)
    overlap = (active >= 2).sum()
    threshold = min(40, max(16, .2 * (active > 0).sum()))
    marker = "·重叠" if overlap >= threshold else ""
    return f"【说话人{speaker + 1}{marker}】"


def assign_words(spans, scores, offset):
    """Maximize cumulative evidence, with cheaper speaker changes at phrase boundaries."""
    import numpy as np

    # Sum frame probabilities over each word. Cap long aligned vowels to avoid
    # turning an adjoining pause into overwhelming evidence for a speaker.
    starts = np.rint([(offset + a) * 100 for a, _, _ in spans]).astype(int)
    stops = np.rint([(offset + b) * 100 for _, b, _ in spans]).astype(int)
    starts = np.clip(starts, 0, len(scores))
    stops = np.clip(np.maximum(starts + 1, stops), 0, len(scores))
    start = starts.min()
    frames = scores[start:stops.max()]
    cumulative = np.zeros((len(frames) + 1, scores.shape[1]), dtype=np.float64)
    np.cumsum(np.maximum(frames - .25, 0), axis=0, out=cumulative[1:])
    votes = (cumulative[stops - start] - cumulative[starts - start]) / .75
    votes *= np.minimum(1., 45 / np.maximum(1., votes.max(axis=1)))[:, None]

    best = votes[0]
    history = []
    ids = np.arange(scores.shape[1])
    for i in range(1, len(spans)):
        prev = spans[i - 1][2].rstrip().rstrip('”’」』）】"')
        gap = starts[i] - stops[i - 1]
        if gap >= 15 and prev.endswith(("。", "！", "？", "!", "?", "，", ",", "…")):
            cost = 2
        elif gap >= 20 or prev.endswith(("。", "！", "？", "!", "?", ".", "…")):
            cost = 4
        elif gap >= 8 or prev.endswith(("，", "、", "：", ",", "；", ";")):
            cost = 8
        else:
            cost = 16
        leader = int(best.argmax())
        # Never create a zero-duration cue for words with identical timestamps.
        if starts[i] <= starts[i - 1] or starts[i] == len(scores):
            choices = ids
        else:
            choices = np.where(best < best[leader] - cost, leader, ids)
        history.append(choices)
        best = best[choices] - (choices != ids) * cost + votes[i]
    labels = [int(best.argmax())]
    for indices in reversed(history):
        labels.append(int(indices[labels[-1]]))
    return labels[::-1]


def labeled_cues(spans, length, scores, offset, group):
    """Split at a speaker change first, then apply the regular subtitle line breaks."""
    if not spans:
        return []
    # The aligner can place a zero-length final character at the first
    # timestamp of the next answer. Keep that ending with its own phrase.
    words = []
    for start, stop, text in spans:
        if (words and start == stop and words[-1][2].rstrip()[-1:].isalnum()
                and text.rstrip().rstrip('”’」』）】"').endswith(
                    ("。", "！", "？", "!", "?", "，", ",", ".", "；", ";", "…"))):
            a, b, prev = words[-1]
            words[-1] = a, b, prev + text
        else:
            words.append((start, stop, text))
    spans = words
    labels = assign_words(spans, scores, offset)
    result = []
    first = 0
    for i in range(1, len(spans) + 1):
        if i < len(spans) and (labels[i] == labels[first] or spans[i][0] >= length):
            continue
        limit = spans[i][0] if i < len(spans) else length
        for left, right, text in group(spans[first:i], limit):
            prefix = tag(scores, offset + left, offset + right, labels[first])
            result.append((left, right, prefix + text))
        first = i
    return result


def pad_short(cues):
    """Make quick replies readable without dropping turns or overlapping cues (ms)."""
    out = list(cues)
    for i, (start, stop, text) in enumerate(out):
        need = 450 - (stop - start)
        if need <= 0:
            continue
        # Use real gaps first. Stay within the original recording. Only borrow
        # from a neighbouring cue if it can retain at least 650 ms of its own.
        left = out[i - 1][1] if i else 0
        right = out[i + 1][0] if i + 1 < len(out) else stop
        end_pad = min(need, 200, right - stop)
        start_pad = min(need - end_pad, 200, start - left)
        need -= end_pad + start_pad
        if need and i + 1 < len(out):
            a, b, body = out[i + 1]
            shift = min(need, 200 - end_pad, max(0, b - a - 650))
            out[i + 1] = a + shift, b, body
            need -= shift
            end_pad += shift
        if need and i:
            a, b, body = out[i - 1]
            shift = min(need, 200 - start_pad, max(0, b - a - 650))
            out[i - 1] = a, b - shift, body
            start_pad += shift
        out[i] = start - start_pad, stop + end_pad, text
    return out
