"""Single-pass multi-threshold Silero VAD helper.

Runs the bundled Silero ONNX neural network ONCE over a 16 kHz mono waveform to compute
frame-level speech probabilities, then evaluates any number of VadOptions thresholds
in <1 ms with bit-for-bit parity to `faster_whisper.vad.get_speech_timestamps`.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Tuple
import numpy as np

SAMPLE_RATE = 16000
WINDOW_SIZE_SAMPLES = 1024


def _decode_speech_probs(
    speech_probs: List[float],
    audio_length_samples: int,
    vad_options,
    *,
    window_size_samples: int = WINDOW_SIZE_SAMPLES,
    sampling_rate: int = SAMPLE_RATE,
) -> List[Tuple[float, float]]:
    """Mirror faster_whisper.vad.get_speech_timestamps state machine on precomputed probs."""
    threshold = float(vad_options.threshold)
    min_speech_samples = sampling_rate * float(vad_options.min_speech_duration_ms) / 1000.0
    speech_pad_samples = sampling_rate * float(vad_options.speech_pad_ms) / 1000.0
    max_speech_samples = (
        sampling_rate * float(vad_options.max_speech_duration_s)
        - window_size_samples
        - 2.0 * speech_pad_samples
    )
    min_silence_samples = sampling_rate * float(vad_options.min_silence_duration_ms) / 1000.0
    min_silence_samples_at_max_speech = sampling_rate * 98.0 / 1000.0

    triggered = False
    speeches: List[dict] = []
    current_speech: dict = {}
    neg_threshold = threshold - 0.15
    temp_end = 0
    prev_end = next_start = 0

    for i, speech_prob in enumerate(speech_probs):
        cur_sample = window_size_samples * i
        if (speech_prob >= threshold) and temp_end:
            temp_end = 0
            if next_start < prev_end:
                next_start = cur_sample

        if (speech_prob >= threshold) and not triggered:
            triggered = True
            current_speech["start"] = cur_sample
            continue

        if triggered and (cur_sample - current_speech["start"]) > max_speech_samples:
            if prev_end:
                current_speech["end"] = prev_end
                speeches.append(current_speech)
                current_speech = {}
                if next_start < prev_end:
                    triggered = False
                else:
                    current_speech["start"] = next_start
                prev_end = next_start = temp_end = 0
            else:
                current_speech["end"] = cur_sample
                speeches.append(current_speech)
                current_speech = {}
                prev_end = next_start = temp_end = 0
                triggered = False
                continue

        if (speech_prob < neg_threshold) and triggered:
            if not temp_end:
                temp_end = cur_sample
            if (cur_sample - temp_end) > min_silence_samples_at_max_speech:
                prev_end = temp_end
            if (cur_sample - temp_end) < min_silence_samples:
                continue
            current_speech["end"] = temp_end
            if (current_speech["end"] - current_speech["start"]) > min_speech_samples:
                speeches.append(current_speech)
            current_speech = {}
            prev_end = next_start = temp_end = 0
            triggered = False
            continue

    if current_speech and (audio_length_samples - current_speech["start"]) > min_speech_samples:
        current_speech["end"] = audio_length_samples
        speeches.append(current_speech)

    for idx, speech in enumerate(speeches):
        if idx == 0:
            speech["start"] = int(max(0, speech["start"] - speech_pad_samples))
        if idx != len(speeches) - 1:
            silence_duration = speeches[idx + 1]["start"] - speech["end"]
            if silence_duration < 2 * speech_pad_samples:
                speech["end"] += int(silence_duration // 2)
                speeches[idx + 1]["start"] = int(
                    max(0, speeches[idx + 1]["start"] - silence_duration // 2)
                )
            else:
                speech["end"] = int(
                    min(audio_length_samples, speech["end"] + speech_pad_samples)
                )
                speeches[idx + 1]["start"] = int(
                    max(0, speeches[idx + 1]["start"] - speech_pad_samples)
                )
        else:
            speech["end"] = int(min(audio_length_samples, speech["end"] + speech_pad_samples))

    return [(sp["start"] / float(sampling_rate), sp["end"] / float(sampling_rate)) for sp in speeches]


def multi_threshold_speech_spans(
    waveform: np.ndarray,
    option_map: Mapping[str, object],
    *,
    cancel_cb=None,
) -> Optional[Dict[str, List[Tuple[float, float]]]]:
    """Run Silero VAD ONNX ONCE on `waveform` and return `{name: [(start_s, end_s), ...]}`."""
    if waveform is None or len(waveform) == 0 or not option_map:
        return {k: [] for k in option_map}
    try:
        from faster_whisper.vad import get_vad_model
        if getattr(get_vad_model, "__module__", "") != "faster_whisper.vad":
            return None
        model = get_vad_model()
    except Exception:
        return None

    audio = np.asarray(waveform, dtype=np.float32)
    audio_length_samples = int(len(audio))
    # Group requested VadOptions by window_size_samples (typically all 1024 -> 1 ONNX pass),
    # while staying 100% faithful if a caller passes 512 or 1536.
    by_win: Dict[int, List[Tuple[str, object]]] = {}
    for key, opts in option_map.items():
        w = int(getattr(opts, "window_size_samples", WINDOW_SIZE_SAMPLES) or WINDOW_SIZE_SAMPLES)
        by_win.setdefault(w, []).append((key, opts))

    out: Dict[str, List[Tuple[float, float]]] = {}
    for win, entries in by_win.items():
        state = model.get_initial_state(batch_size=1)
        speech_probs: List[float] = []
        for step, start in enumerate(range(0, audio_length_samples, win)):
            if cancel_cb and (step & 127) == 0 and cancel_cb():
                raise RuntimeError("AI cancelled by user")
            chunk = audio[start : start + win]
            if len(chunk) < win:
                chunk = np.pad(chunk, (0, int(win - len(chunk))))
            prob, state = model(chunk, state, SAMPLE_RATE)
            speech_probs.append(float(prob.item()) if hasattr(prob, "item") else float(prob))
        for key, opts in entries:
            out[key] = _decode_speech_probs(speech_probs, audio_length_samples, opts, window_size_samples=win)
    return out
