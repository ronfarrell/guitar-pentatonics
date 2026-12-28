"""Chord recognition with BTC, a bi-directional transformer for chords.

Inference-only port of "A Bi-Directional Transformer for Musical Chord
Recognition" (Park et al., ISMIR 2019, https://github.com/jayg996/BTC-ISMIR19,
MIT licensed). Module names mirror the original so its checkpoint loads as is.

The large-vocabulary checkpoint scores 14 chord qualities on every root, plus
"no chord". This module turns audio into per-frame log-probabilities;
app.services.dsp decodes those into a timeline.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import threading
import urllib.request
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

logger = logging.getLogger(__name__)

MODELS_DIR = Path(__file__).parent.parent.parent / "data" / "models"
WEIGHTS_PATH = MODELS_DIR / "btc_model_large_voca.pt"
WEIGHTS_URL = (
    "https://raw.githubusercontent.com/jayg996/BTC-ISMIR19/"
    "2682317be668032e6e4b269ded36adaa2ad57df0/test/btc_model_large_voca.pt"
)
WEIGHTS_SHA256 = "1673d23f8f9a55ae7f9e8b80a51da616debb22675b8d8b67ea6ce0ef37b0ab51"

SAMPLE_RATE = 22050
HOP = 2048
N_BINS = 144
BINS_PER_OCTAVE = 24
CLIP_SECONDS = 10.0  # the model was trained on features cut from 10 s clips
TIMESTEPS = 108  # ... each of which is 108 frames
FRAME_SECONDS = CLIP_SECONDS / TIMESTEPS

_ROOTS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_QUALITIES = ["m", "", "dim", "aug", "m6", "6", "m7", "mMaj7", "maj7", "7",
              "dim7", "m7b5", "sus2", "sus4"]
NO_CHORD = "N.C."
# Index 168 of the checkpoint is "unknown chord": nothing we could display.
_UNKNOWN = 168
LABELS = [root + quality for root in _ROOTS for quality in _QUALITIES] + [NO_CHORD]


# ------------------------------------------------------------------ network

class _LayerNorm(nn.Module):
    def __init__(self, features: int):
        super().__init__()
        self.gamma = nn.Parameter(torch.ones(features))
        self.beta = nn.Parameter(torch.zeros(features))

    def forward(self, x):
        # Not nn.LayerNorm: the checkpoint was trained with the unbiased std.
        return self.gamma * (x - x.mean(-1, keepdim=True)) / (x.std(-1, keepdim=True) + 1e-6) + self.beta


class _Attention(nn.Module):
    def __init__(self, dim: int, heads: int):
        super().__init__()
        self.heads = heads
        self.query_linear = nn.Linear(dim, dim, bias=False)
        self.key_linear = nn.Linear(dim, dim, bias=False)
        self.value_linear = nn.Linear(dim, dim, bias=False)
        self.output_linear = nn.Linear(dim, dim, bias=False)

    def forward(self, x, mask):
        batch, steps, dim = x.shape

        def split(t):
            return t.view(batch, steps, self.heads, dim // self.heads).transpose(1, 2)

        q, k, v = split(self.query_linear(x)), split(self.key_linear(x)), split(self.value_linear(x))
        scores = q @ k.transpose(2, 3) * (dim // self.heads) ** -0.5 + mask
        out = (F.softmax(scores, dim=-1) @ v).transpose(1, 2).reshape(batch, steps, dim)
        return self.output_linear(out)


class _Conv(nn.Module):
    def __init__(self, dim: int):
        super().__init__()
        self.conv = nn.Conv1d(dim, dim, kernel_size=3, padding=1)

    def forward(self, x):
        return self.conv(x.transpose(1, 2)).transpose(1, 2)


class _FeedForward(nn.Module):
    def __init__(self, dim: int):
        super().__init__()
        self.layers = nn.ModuleList([_Conv(dim), _Conv(dim)])

    def forward(self, x):
        for layer in self.layers:
            x = F.relu(layer(x))
        return x


class _AttentionBlock(nn.Module):
    def __init__(self, dim: int, heads: int):
        super().__init__()
        self.multi_head_attention = _Attention(dim, heads)
        self.positionwise_convolution = _FeedForward(dim)
        self.layer_norm_mha = _LayerNorm(dim)
        self.layer_norm_ffn = _LayerNorm(dim)

    def forward(self, x, mask):
        x = x + self.multi_head_attention(self.layer_norm_mha(x), mask)
        return x + self.positionwise_convolution(self.layer_norm_ffn(x))


class _BiDirectionalLayer(nn.Module):
    def __init__(self, dim: int, heads: int):
        super().__init__()
        self.attn_block = _AttentionBlock(dim, heads)
        self.backward_attn_block = _AttentionBlock(dim, heads)
        self.linear = nn.Linear(dim * 2, dim)

    def forward(self, x, mask):
        past = self.attn_block(x, mask)
        future = self.backward_attn_block(x, mask.transpose(0, 1))
        return self.linear(torch.cat((past, future), dim=2))


class _Encoder(nn.Module):
    def __init__(self, features: int, dim: int, layers: int, heads: int):
        super().__init__()
        self.embedding_proj = nn.Linear(features, dim, bias=False)
        self.self_attn_layers = nn.ModuleList(_BiDirectionalLayer(dim, heads) for _ in range(layers))
        self.layer_norm = _LayerNorm(dim)

        rates = torch.exp(-math.log(1e4) / (dim // 2 - 1) * torch.arange(dim // 2, dtype=torch.float32))
        phase = torch.arange(TIMESTEPS, dtype=torch.float32)[:, None] * rates[None]
        self.register_buffer("timing", torch.cat([phase.sin(), phase.cos()], dim=1), persistent=False)
        mask = torch.full((TIMESTEPS, TIMESTEPS), float("-inf")).triu(1)
        self.register_buffer("mask", mask, persistent=False)

    def forward(self, x):
        x = self.embedding_proj(x) + self.timing
        for layer in self.self_attn_layers:
            x = layer(x, self.mask)
        return self.layer_norm(x)


class _Output(nn.Module):
    def __init__(self, dim: int, classes: int):
        super().__init__()
        self.output_projection = nn.Linear(dim, classes)


class BTC(nn.Module):
    def __init__(self):
        super().__init__()
        self.self_attn_layers = _Encoder(N_BINS, dim=128, layers=8, heads=4)
        self.output_layer = _Output(128, 170)

    def forward(self, x):
        return self.output_layer.output_projection(self.self_attn_layers(x))


# ------------------------------------------------------------------ weights

_loaded: tuple[BTC, float, float] | None = None
_load_lock = threading.Lock()


def _ensure_weights() -> Path:
    """Download the checkpoint once, refusing anything but the pinned file."""
    if WEIGHTS_PATH.exists():
        return WEIGHTS_PATH
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("[CHORDS] Downloading chord model (12 MB)...")
    with urllib.request.urlopen(WEIGHTS_URL, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != WEIGHTS_SHA256:
        raise RuntimeError("Chord model download failed its checksum")
    partial = WEIGHTS_PATH.with_suffix(".part")
    partial.write_bytes(data)
    os.replace(partial, WEIGHTS_PATH)
    return WEIGHTS_PATH


def _load() -> tuple[BTC, float, float]:
    global _loaded
    with _load_lock:
        if _loaded is None:
            path = _ensure_weights()
            # The checkpoint stores its normalisation stats as numpy scalars.
            allowed = [
                (np._core.multiarray.scalar, "numpy.core.multiarray.scalar"),
                np.dtype, type(np.dtype("float64")), type(np.dtype("float32")),
            ]
            with torch.serialization.safe_globals(allowed):
                checkpoint = torch.load(path, map_location="cpu", weights_only=True)
            model = BTC()
            # The original also carries an LSTM its forward pass never uses.
            state = {k: v for k, v in checkpoint["model"].items() if ".lstm." not in k}
            model.load_state_dict(state)
            model.eval()
            _loaded = (model, float(checkpoint["mean"]), float(checkpoint["std"]))
        return _loaded


# ---------------------------------------------------------------- inference

def _features(audio: np.ndarray) -> np.ndarray:
    """Log-CQT frames, computed per 10 s clip exactly as in training."""
    import librosa

    clip = int(SAMPLE_RATE * CLIP_SECONDS)
    frames = []
    for start in range(0, len(audio), clip):
        piece = audio[start:start + clip]
        wanted = min(TIMESTEPS, max(1, round(len(piece) / clip * TIMESTEPS)))
        if len(piece) < clip:
            piece = np.pad(piece, (0, clip - len(piece)))
        cqt = librosa.cqt(piece, sr=SAMPLE_RATE, n_bins=N_BINS,
                          bins_per_octave=BINS_PER_OCTAVE, hop_length=HOP)
        frames.append(np.log(np.abs(cqt[:, :wanted]) + 1e-6).T)
    return np.concatenate(frames).astype(np.float32)


def chord_log_probs(audio: np.ndarray) -> np.ndarray:
    """
    Per-frame log-probabilities over LABELS, one row per FRAME_SECONDS.

    `audio` is mono at SAMPLE_RATE. Windows overlap and are cross-faded: the
    model is least sure at a window's edges, where it has context on one side
    only, so each frame is dominated by the window that has it nearest centre.
    """
    model, mean, std = _load()
    x = (_features(audio) - mean) / std
    total = len(x)

    step = TIMESTEPS // 4
    padded = max(total, TIMESTEPS)
    starts = list(range(0, padded - TIMESTEPS, step)) + [padded - TIMESTEPS]
    x = np.pad(x, ((0, padded - total), (0, 0)))
    windows = torch.from_numpy(np.stack([x[s:s + TIMESTEPS] for s in starts]))

    with torch.inference_mode():
        logits = torch.cat([model(batch) for batch in windows.split(32)])
        # Drop "unknown chord" before normalising, so its share goes to the
        # best nameable chord instead of leaving a hole in the timeline.
        logits = torch.cat([logits[..., :_UNKNOWN], logits[..., _UNKNOWN + 1:]], dim=-1)
        probs = F.softmax(logits, dim=-1).numpy()

    fade = np.hanning(TIMESTEPS + 2)[1:-1, None]
    summed = np.zeros((padded, probs.shape[-1]))
    weight = np.zeros((padded, 1))
    for start, window in zip(starts, probs):
        summed[start:start + TIMESTEPS] += window * fade
        weight[start:start + TIMESTEPS] += fade
    return np.log(summed[:total] / weight[:total] + 1e-9)
