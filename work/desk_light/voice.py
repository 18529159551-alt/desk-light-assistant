import math
import threading

import numpy as np
import sherpa_onnx
import sounddevice as sd

from .paths import VOICE_MODEL_DIR as MODEL_DIR

RATE = 16000


def prepare_audio(samples, source_rate):
    data = np.asarray(samples, dtype=np.float32)
    if data.ndim == 2:
        data = data.mean(axis=1)
    if data.ndim != 1 or len(data) == 0 or source_rate <= 0:
        raise ValueError("录音为空或采样格式无效。")
    if source_rate != RATE:
        indexes = np.arange(round(len(data) * RATE / source_rate)) * source_rate / RATE
        data = np.interp(indexes, np.arange(len(data)), data).astype(np.float32)
    if len(data) < RATE // 4 or np.sqrt(np.mean(data * data)) < 0.0008:
        raise ValueError("没有检测到清晰的声音。请检查麦克风后再试。")
    return np.ascontiguousarray(data)


class VoiceInput:
    def __init__(self):
        self.recognizer = None
        self._loading = threading.Lock()
        self.stream = None
        self.chunks = []
        self.source_rate = RATE
        self.frames = 0
        self.max_frames = None

    def start(self, *, max_seconds=15):
        if self.stream is not None:
            raise RuntimeError("正在录音。")
        self._model_paths()
        self.chunks.clear()
        self.frames = 0
        try:
            sd.check_input_settings(channels=1, samplerate=RATE, dtype="float32")
            self.source_rate = RATE
        except sd.PortAudioError:
            self.source_rate = math.ceil(sd.query_devices(kind="input")["default_samplerate"])
        self.max_frames = None if max_seconds is None else self.source_rate * max_seconds
        stream = sd.InputStream(channels=1, samplerate=self.source_rate, dtype="float32", callback=self._record)
        try:
            stream.start()
        except Exception:
            stream.close()
            raise
        self.stream = stream

    def _record(self, data, frames, _time, _status):
        if self.max_frames is None or self.frames < self.max_frames:
            self.chunks.append(data.copy())
            self.frames += frames

    def stop(self):
        stream, self.stream = self.stream, None
        if stream is None:
            raise RuntimeError("当前没有录音。")
        try:
            stream.stop()
        finally:
            stream.close()
        samples = np.concatenate(self.chunks) if self.chunks else np.array([], dtype=np.float32)
        self.chunks.clear()
        return samples, self.source_rate

    def prepare(self):
        """Load the recognizer once. Recording starts this so a release only waits for decoding."""
        with self._loading:
            if self.recognizer is None:
                model, tokens = self._model_paths()
                self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(model), tokens=str(tokens),
                    num_threads=2, language="zh", use_itn=True,
                )
        return self.recognizer

    def transcribe(self, samples, rate):
        data = prepare_audio(samples, rate)
        recognizer = self.prepare()
        stream = recognizer.create_stream()
        stream.accept_waveform(RATE, data)
        recognizer.decode_stream(stream)
        text = stream.result.text.strip()
        if not text:
            raise ValueError("这次没有识别出指令。")
        return text

    @staticmethod
    def _model_paths():
        model, tokens = MODEL_DIR / "model.int8.onnx", MODEL_DIR / "tokens.txt"
        if not (model.is_file() and tokens.is_file()):
            raise ValueError("语音模型文件缺失，请检查数据目录下的 desk-light-voice。")
        return model, tokens
