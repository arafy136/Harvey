"""Offline speech-to-text: OpenAI's Whisper (Apache-2.0 ONNX export by onnx-community) run with onnxruntime.

Everything runs on this PC: no API, no key, no upload. Only numpy, onnxruntime and tokenizers are used,
because this PC's Windows Application Control blocks less common native libraries.

Audio arrives as 16 kHz mono float32 samples (the dashboard resamples in the browser), so no decoder
or ffmpeg is needed. Speech that is not English is translated to English by Whisper itself, so
commands and the local brain always get English text.
"""
import json
import re
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
MODELS = ROOT / "data" / "models"
DEFAULT_MODEL = "moonshine-base"
SAMPLE_RATE = 16000
N_FFT, HOP, N_MELS, CHUNK = 400, 160, 80, 30
MAX_SECONDS = 30
MAX_NEW_TOKENS = 120
COMMON_FILES = ("config.json", "generation_config.json", "preprocessor_config.json", "tokenizer.json")
# name: (Hugging Face repo, encoder file, decoder file, label). On this PC's CPU the full-precision
# Moonshine files are faster than the int8 ones; Whisper's int8 files are the faster pair.
KNOWN_MODELS = {
    "moonshine-base": ("onnx-community/moonshine-base-ONNX", "onnx/encoder_model.onnx", "onnx/decoder_model_merged.onnx",
                       "Moonshine (English, fastest: about half a second)"),
    "whisper-base": ("onnx-community/whisper-base", "onnx/encoder_model_int8.onnx", "onnx/decoder_model_merged_int8.onnx",
                     "Whisper base (Urdu and 98 more languages, translated to English; about 3 s)"),
    "whisper-small": ("onnx-community/whisper-small", "onnx/encoder_model_int8.onnx", "onnx/decoder_model_merged_int8.onnx",
                      "Whisper small (best for Urdu and accents; slower)"),
}
DOWNLOAD_URL = "https://huggingface.co/{repo}/resolve/main/{file}"


def files_for(name):
    _repo, encoder, decoder, _label = KNOWN_MODELS[name]
    return COMMON_FILES + (encoder, decoder)


class SpeechError(RuntimeError):
    pass


def _hz_to_mel(f):
    f = np.asarray(f, dtype=np.float64)
    mel = 3.0 * f / 200.0
    log_region = f >= 1000.0
    return np.where(log_region, 15.0 + np.log(np.maximum(f, 1e-10) / 1000.0) / (np.log(6.4) / 27.0), mel)


def _mel_to_hz(m):
    m = np.asarray(m, dtype=np.float64)
    f = 200.0 * m / 3.0
    return np.where(m >= 15.0, 1000.0 * np.exp((np.log(6.4) / 27.0) * (m - 15.0)), f)


def mel_filters(sr=SAMPLE_RATE, n_fft=N_FFT, n_mels=N_MELS):
    """Slaney-style mel filterbank, the same one Whisper was trained with (librosa defaults)."""
    fft_freqs = np.linspace(0, sr / 2, 1 + n_fft // 2)
    mel_points = _mel_to_hz(np.linspace(_hz_to_mel(0.0), _hz_to_mel(sr / 2), n_mels + 2))
    fdiff = np.diff(mel_points)
    ramps = mel_points[:, None] - fft_freqs[None, :]
    weights = np.zeros((n_mels, len(fft_freqs)))
    for i in range(n_mels):
        lower = -ramps[i] / fdiff[i]
        upper = ramps[i + 2] / fdiff[i + 1]
        weights[i] = np.maximum(0, np.minimum(lower, upper))
    weights *= (2.0 / (mel_points[2:n_mels + 2] - mel_points[:n_mels]))[:, None]
    return weights.astype(np.float32)


_FILTERS = None
_WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)


def log_mel(audio):
    """Whisper's log-mel spectrogram of a 30-second (padded) clip: shape (80, 3000)."""
    global _FILTERS
    if _FILTERS is None:
        _FILTERS = mel_filters()
    audio = np.asarray(audio, dtype=np.float32)[: SAMPLE_RATE * CHUNK]
    audio = np.pad(audio, (0, SAMPLE_RATE * CHUNK - len(audio)))
    padded = np.pad(audio, (N_FFT // 2, N_FFT // 2), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT)[::HOP]
    spectrum = np.abs(np.fft.rfft(frames * _WINDOW, axis=1)) ** 2
    mel = _FILTERS @ spectrum[:-1].T
    log_spec = np.log10(np.maximum(mel, 1e-10))
    log_spec = np.maximum(log_spec, log_spec.max() - 8.0)
    return ((log_spec + 4.0) / 4.0).astype(np.float32)


def model_dir(name=DEFAULT_MODEL):
    return MODELS / name


def installed(name=DEFAULT_MODEL):
    if name not in KNOWN_MODELS:
        return False
    folder = model_dir(name)
    return all((folder / f).exists() for f in files_for(name))


def download(name=DEFAULT_MODEL, progress=lambda text: None):
    """Fetch the model files once from Hugging Face (onnx-community). After that it runs offline."""
    import urllib.request
    if name not in KNOWN_MODELS:
        raise SpeechError("Choose one of the listed speech models.")
    folder = model_dir(name)
    (folder / "onnx").mkdir(parents=True, exist_ok=True)
    for file in files_for(name):
        target = folder / file
        if target.exists() and target.stat().st_size > 0:
            continue
        progress(f"Downloading {name}: {file}")
        partial = target.with_suffix(target.suffix + ".part")
        request = urllib.request.Request(DOWNLOAD_URL.format(repo=KNOWN_MODELS[name][0], file=file),
                                         headers={"User-Agent": "Harvey"})
        with urllib.request.urlopen(request, timeout=60) as response, open(partial, "wb") as out:
            while True:
                block = response.read(1 << 20)
                if not block:
                    break
                out.write(block)
        partial.replace(target)
    return installed(name)


class SpeechModel:
    """An encoder-decoder speech model (Whisper or Moonshine) with a cached greedy decoder."""

    def __init__(self, name=DEFAULT_MODEL):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        folder = model_dir(name)
        if not installed(name):
            raise SpeechError(f"The speech model {name} is not downloaded yet. Press 'Download speech model' on the Voice page.")
        options = ort.SessionOptions()
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        options.intra_op_num_threads = 0
        self.encoder = ort.InferenceSession(str(folder / KNOWN_MODELS[name][1]), options, providers=["CPUExecutionProvider"])
        self.decoder = ort.InferenceSession(str(folder / KNOWN_MODELS[name][2]), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        generation = json.loads((folder / "generation_config.json").read_text(encoding="utf-8"))
        self.whisper = name.startswith("whisper")
        self.sot = generation["decoder_start_token_id"]
        self.eot = generation["eos_token_id"]
        if self.whisper:
            self.no_timestamps = generation["no_timestamps_token_id"]
            self.languages = generation["lang_to_id"]
            self.tasks = generation["task_to_id"]
            self.suppress = set(generation.get("suppress_tokens") or []) | set(generation.get("begin_suppress_tokens") or [])
            self.layers = config["decoder_layers"]
            self.heads = config["decoder_attention_heads"]
            self.head_dim = config["d_model"] // self.heads
        else:
            self.suppress = set()
            self.layers = config["decoder_num_hidden_layers"]
            self.heads = config["decoder_num_key_value_heads"]
            self.head_dim = config["hidden_size"] // config["decoder_num_attention_heads"]
        self.inputs = {i.name for i in self.decoder.get_inputs()}
        self.output_names = [o.name for o in self.decoder.get_outputs()]
        self.name = name
        self.lock = threading.Lock()

    def _empty_past(self):
        empty = np.zeros((1, self.heads, 0, self.head_dim), dtype=np.float32)
        past = {}
        for layer in range(self.layers):
            for part in ("decoder.key", "decoder.value", "encoder.key", "encoder.value"):
                past[f"past_key_values.{layer}.{part}"] = empty
        return past

    def _step(self, ids, hidden, past, first):
        feed = {"input_ids": np.array([ids], dtype=np.int64), "encoder_hidden_states": hidden, **past}
        if "use_cache_branch" in self.inputs:
            feed["use_cache_branch"] = np.array([not first], dtype=bool)
        out = dict(zip(self.output_names, self.decoder.run(None, feed)))
        new_past = {}
        for layer in range(self.layers):
            for part in ("decoder.key", "decoder.value", "encoder.key", "encoder.value"):
                key = f"past_key_values.{layer}.{part}"
                present = out[f"present.{layer}.{part}"]
                if part.startswith("encoder") and not first:
                    present = past[key]          # cross-attention keys are computed once
                new_past[key] = present
        return out["logits"][0, -1], new_past

    def transcribe(self, audio, language="auto", translate=True):
        """Returns {text, language, seconds}. Non-English speech is translated to English when asked."""
        start = time.perf_counter()
        audio = np.asarray(audio, dtype=np.float32)
        if audio.size < SAMPLE_RATE * 0.2:
            return {"text": "", "language": "", "seconds": 0.0}
        peak = float(np.max(np.abs(audio))) or 1.0
        if peak > 1.0:
            audio = audio / peak
        with self.lock:
            if not self.whisper:
                return self._moonshine(audio, start)
            hidden = self.encoder.run(None, {"input_features": log_mel(audio)[None]})[0]
            past = self._empty_past()
            if language in ("", "auto", None):
                logits, _ = self._step([self.sot], hidden, past, True)
                lang_ids = {tok: idx for tok, idx in self.languages.items()}
                best = max(lang_ids.items(), key=lambda item: logits[item[1]])
                language = best[0].strip("<|>")
            lang_token = self.languages.get(f"<|{language}|>", self.languages["<|en|>"])
            task = self.tasks["translate" if translate and language != "en" else "transcribe"]
            prompt = [self.sot, lang_token, task, self.no_timestamps]
            logits, past = self._step(prompt, hidden, self._empty_past(), True)
            tokens = []
            for _ in range(MAX_NEW_TOKENS):
                logits = logits.copy()
                for token in self.suppress:
                    if token < len(logits):
                        logits[token] = -np.inf
                if not tokens and audio.size > SAMPLE_RATE:
                    logits[self.eot] = -np.inf                     # a second of audio is never empty
                logits[self.no_timestamps + 1:] = -np.inf          # no timestamp tokens
                token = int(np.argmax(logits))
                if token == self.eot:
                    break
                tokens.append(token)
                if len(tokens) > 8 and tokens[-4:] == tokens[-8:-4]:
                    break                                          # stuck repeating
                if len(tokens) >= 3 and tokens[-1] == tokens[-2] == tokens[-3]:
                    break
                logits, past = self._step([token], hidden, past, False)
        return {"text": _clean(self.tokenizer.decode(tokens, skip_special_tokens=True)), "language": language,
                "seconds": round(time.perf_counter() - start, 2)}

    def _moonshine(self, audio, start):
        hidden = self.encoder.run(None, {"input_values": audio[None]})[0]
        limit = min(MAX_NEW_TOKENS, int(len(audio) / SAMPLE_RATE * 6.5) + 4)
        logits, past = self._step([self.sot], hidden, self._empty_past(), True)
        tokens = []
        for _ in range(limit):
            token = int(np.argmax(logits))
            if token == self.eot:
                break
            tokens.append(token)
            if len(tokens) > 8 and tokens[-4:] == tokens[-8:-4]:
                break
            logits, past = self._step([token], hidden, past, False)
        return {"text": _clean(self.tokenizer.decode(tokens, skip_special_tokens=True)), "language": "en",
                "seconds": round(time.perf_counter() - start, 2)}


def _clean(text):
    """Drop the trailing filler some models add after speech ends (". . . ." or repeated words)."""
    text = re.sub(r"(?:\s*[.,!?]\s*){2,}$", ".", (text or "").strip())
    text = re.sub(r"(\b\w+\b)(?:\s+\1\b){3,}", r"\1", text, flags=re.I)
    return text.strip()


_MODEL = {"instance": None}
_MODEL_LOCK = threading.Lock()


def engine(name=DEFAULT_MODEL):
    with _MODEL_LOCK:
        current = _MODEL["instance"]
        if current is None or current.name != name:
            _MODEL["instance"] = SpeechModel(name)
        return _MODEL["instance"]


def warm_up(name=DEFAULT_MODEL):
    """Load the model in the background so the first command is instant."""
    def run():
        try:
            engine(name).transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))
        except Exception:
            pass
    threading.Thread(target=run, name="whisper-warm-up", daemon=True).start()


def transcribe_pcm(raw_bytes, language="auto", translate=True, name=DEFAULT_MODEL):
    """raw_bytes: little-endian float32 mono samples at 16 kHz."""
    if len(raw_bytes) % 4:
        raise SpeechError("The audio was not in the expected format.")
    audio = np.frombuffer(raw_bytes, dtype="<f4")
    if audio.size > SAMPLE_RATE * MAX_SECONDS:
        audio = audio[: SAMPLE_RATE * MAX_SECONDS]
    if not np.all(np.isfinite(audio)):
        raise SpeechError("The audio was not in the expected format.")
    return engine(name).transcribe(audio, language=language, translate=translate)
