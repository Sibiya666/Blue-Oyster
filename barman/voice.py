"""Opt-in voice settings and bounded PCM turns. No Discord or network imports."""
from __future__ import annotations

from array import array
from dataclasses import dataclass
import io
import sys
import threading
import time
import wave

PCM_RATE = 48000
PCM_BYTES_PER_SECOND = PCM_RATE * 2 * 2


@dataclass(frozen=True)
class VoiceSettings:
    users: frozenset[int]
    channels: frozenset[int]
    scope_channel: int
    stt_model: str
    chat_model: str
    tts_model: str
    tts_voice: str
    tts_format: str


def parse_settings(env) -> VoiceSettings | None:
    if env.get('BARMAN_VOICE_ENABLED', '').lower() != 'true':
        return None

    def ids(raw):
        parts = raw.split(',')
        if len(parts) > 32 or not all(p.isascii() and p.isdecimal() and 0 < int(p) < 2**64 for p in parts):
            raise ValueError('invalid ID list')
        return frozenset(map(int, parts))

    try:
        # These IDs control joining/leaving; speakers are SDK members of the channel.
        users = ids(env.get('BARMAN_VOICE_MANAGERS', env.get('BARMAN_VOICE_USERS', '')))
        channels = ids(env.get('BARMAN_VOICE_CHANNELS', ''))
        scope = ids(env.get('BARMAN_SCOPE_CHANNEL') or env.get('BARMAN_ROLES_CHANNEL', ''))
        fmt = env.get('BARMAN_VOICE_TTS_FORMAT', 'wav')
        if len(scope) != 1 or fmt not in ('wav', 'mp3') or not env.get('OPENROUTER_API_KEY', '').strip():
            return None
        models = [env.get('BARMAN_VOICE_STT_MODEL', 'openai/whisper-1'),
                  env.get('BARMAN_VOICE_CHAT_MODEL') or env.get('BARMAN_COMMENT_MODEL') or 'anthropic/claude-haiku-5.5',
                  env.get('BARMAN_VOICE_TTS_MODEL', 'google/gemini-2.5-flash-tts'),
                  env.get('BARMAN_VOICE_TTS_VOICE', 'Charon')]
        if not all(isinstance(m, str) and m.strip() and len(m) <= 200 for m in models):
            return None
        return VoiceSettings(users, channels, next(iter(scope)), *models, fmt)
    except (ValueError, TypeError):
        return None


class PCMBuffer:
    """Thread-safe per-speaker buffers; noisy/overlong turns never grow unbounded."""
    def __init__(self, *, max_seconds=15, min_seconds=.3, silence=.8, threshold=600):
        self.max_bytes = int(max_seconds * PCM_BYTES_PER_SECOND)
        self.min_bytes = int(min_seconds * PCM_BYTES_PER_SECOND)
        self.max_seconds, self.silence, self.threshold = max_seconds, silence, threshold
        self._turns = {}
        self._lock = threading.Lock()

    def feed(self, uid: int, pcm: bytes, *, now=None):
        if not pcm or len(pcm) > 3840 or len(pcm) % 4:
            return
        samples = array('h', pcm)
        if sys.byteorder != 'little':
            samples.byteswap()
        if sum(s * s for s in samples) / len(samples) < self.threshold**2:
            return
        now = time.monotonic() if now is None else now
        with self._lock:
            turn = self._turns.get(uid)
            if turn is not None and now - turn[1] >= self.silence:
                # Polling normally flushes first; never merge separated utterances.
                self._turns.pop(uid)
                turn = None
            if turn is None:
                if len(self._turns) >= 4:
                    return
                turn = self._turns[uid] = [now, now, bytearray(), False]
            turn[1] = now
            if turn[3]:
                return
            if now - turn[0] > self.max_seconds or len(turn[2]) + len(pcm) > self.max_bytes:
                turn[2].clear()
                turn[3] = True
            else:
                turn[2].extend(pcm)

    def ready(self, *, now=None):
        now = time.monotonic() if now is None else now
        ready = []
        with self._lock:
            for uid, (_, last, pcm, dropped) in list(self._turns.items()):
                if now - last >= self.silence:
                    del self._turns[uid]
                    if not dropped and len(pcm) >= self.min_bytes:
                        ready.append((uid, bytes(pcm)))
        return ready

    def clear(self):
        with self._lock:
            self._turns.clear()


def pcm_wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, 'wb') as audio:
        audio.setnchannels(2)
        audio.setsampwidth(2)
        audio.setframerate(PCM_RATE)
        audio.writeframes(pcm)
    return out.getvalue()
