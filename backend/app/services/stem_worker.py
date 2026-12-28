"""Separate a song into stems. Run as a subprocess by app.services.separation:

    python -m app.services.stem_worker {vocals|stems} <audio file> <output dir>

A separate process so the GPU memory is handed back the moment a job ends, and
so a crash or timeout can't take the API down with it. Progress goes to stdout
as "NN%" lines.

The stems come from two Demucs models, each used for what it is best at:

  1. htdemucs_ft, four specialists fine-tuned on one source each, provides
     vocals, drums and bass.
  2. Subtracting those from the song leaves everything else. htdemucs_6s, the
     only Demucs model that knows guitar and piano, is weaker overall, so it
     doesn't supply audio directly: it only decides, per time-frequency bin,
     how that remainder is shared between guitar, piano and other.

Vocals and drums that htdemucs_6s would let bleed into the guitar are already
gone by step 2, and the six stems always add back up to the original song, so
the mixer with everything on sounds exactly like the record.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from demucs.apply import apply_model
from demucs.pretrained import get_model

SAMPLE_RATE = 44100
CORE_MODEL = "htdemucs_ft"
GUIDE_MODEL = "htdemucs_6s"
# Averaging over random time shifts improves quality for a linear cost, which
# is only worth paying on a GPU.
SHIFTS = 2 if torch.cuda.is_available() else 1
OVERLAP = 0.25

_N_FFT = 4096
_HOP = 1024
_REMAINDER = ("guitar", "piano", "other")


class Progress:
    """Turns "n of m model passes done" into a percentage, printed on change."""

    def __init__(self, passes: int):
        self.passes = passes
        self.done = 0
        self.last = -1

    def segment(self, fraction: float) -> None:
        pct = int(100 * (self.done + min(fraction, 1.0)) / self.passes)
        if pct != self.last:
            self.last = pct
            print(f"{pct}%", flush=True)

    def next_pass(self) -> None:
        self.done += 1
        self.segment(0.0)


def load_audio(path: str) -> torch.Tensor:
    """Decode anything ffmpeg can read to a (2, samples) float tensor."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "2", "-ar", str(SAMPLE_RATE), "-"],
        check=True, capture_output=True,
    ).stdout
    return torch.from_numpy(np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T.copy())


def save(stem: torch.Tensor, path: Path) -> None:
    """16-bit FLAC: lossless, and sample-aligned with its siblings (MP3 isn't)."""
    sf.write(str(path), stem.clamp(-1, 1).T.cpu().numpy(), SAMPLE_RATE, subtype="PCM_16")


def _run(model, mix: torch.Tensor, device: str, progress: Progress) -> torch.Tensor:
    """Apply one network to the song; returns (sources, 2, samples)."""
    mean, std = mix.mean(), mix.std() + 1e-8
    length = mix.shape[-1]

    def on_event(event: dict) -> None:
        if event.get("state") == "end":
            within = min(1.0, event["segment_offset"] / length)
            progress.segment((event["shift_idx"] + within) / SHIFTS)

    out = apply_model(model, ((mix - mean) / std)[None], shifts=SHIFTS, overlap=OVERLAP,
                      device=device, callback=on_event)[0]
    model.cpu()
    progress.next_pass()
    return out * std


def specialists(names: list[str], mix: torch.Tensor, device: str, progress: Progress) -> dict[str, torch.Tensor]:
    """Each named source, from the htdemucs_ft member fine-tuned for it."""
    bag = get_model(CORE_MODEL)
    result = {}
    for name in names:
        index = bag.sources.index(name)
        member = next(m for m, weights in zip(bag.models, bag.weights) if weights[index] > 0)
        result[name] = _run(member, mix, device, progress)[index]
    return result


def share_out(remainder: torch.Tensor, guides: dict[str, torch.Tensor], device: str) -> dict[str, torch.Tensor]:
    """Split `remainder` between the guides by their relative power in each bin."""
    window = torch.hann_window(_N_FFT, device=device)

    def stft(x):
        return torch.stft(x.to(device), _N_FFT, _HOP, window=window, return_complex=True)

    # Power summed over both channels, so an instrument's stereo image is
    # never warped by its left and right being masked differently.
    power = {name: stft(g).abs().square().sum(0, keepdim=True) for name, g in guides.items()}
    total = sum(power.values()) + 1e-10
    spec = stft(remainder)
    result = {}
    for name in guides:
        if name == "other":
            continue
        result[name] = torch.istft(spec * (power[name] / total), _N_FFT, _HOP, window=window,
                                   length=remainder.shape[-1]).cpu()
    # By subtraction rather than its own mask, so the sum stays exact.
    result["other"] = remainder - sum(result.values())
    return result


def separate(mix: torch.Tensor, device: str) -> dict[str, torch.Tensor]:
    progress = Progress(passes=5)
    stems = specialists(["vocals", "drums", "bass"], mix, device, progress)
    remainder = mix - sum(stems.values())

    guide = get_model(GUIDE_MODEL)
    guide = guide.models[0] if hasattr(guide, "models") else guide
    # The full song is what the guide was trained to hear; the remainder has
    # less to confuse it. Averaging both opinions beat either one alone.
    opinions = (_run(guide, mix, device, progress) + _run(guide, remainder, device, progress)) / 2
    guides = {name: opinions[guide.sources.index(name)] for name in _REMAINDER}
    return {**stems, **share_out(remainder, guides, device)}


def main() -> None:
    mode, source, out_dir = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    device = "cuda" if torch.cuda.is_available() else "cpu"
    mix = load_audio(source)
    out_dir.mkdir(parents=True, exist_ok=True)

    if mode == "stems":
        for name, stem in separate(mix, device).items():
            save(stem, out_dir / f"{name}.flac")
    elif mode == "vocals":
        vocals = specialists(["vocals"], mix, device, Progress(passes=1))["vocals"]
        save(mix - vocals, out_dir / "instrumental.flac")
    else:
        raise SystemExit(f"unknown mode: {mode}")


if __name__ == "__main__":
    main()
