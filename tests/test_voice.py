import struct

import pytest

from barman.voice import PCMBuffer, parse_settings, pcm_wav


def config(**values):
    return dict(BARMAN_VOICE_ENABLED='true', BARMAN_VOICE_USERS='8,9',
                BARMAN_VOICE_CHANNELS='20', BARMAN_SCOPE_CHANNEL='50',
                OPENROUTER_API_KEY='test-key', **values)


def frame(level=1800):
    return struct.pack('<h', level) * 1920


@pytest.mark.parametrize('flag', ['', 'false', '0', 'TRUE!', 'yes'])
def test_voice_disabled_by_default(flag):
    assert parse_settings({'BARMAN_VOICE_ENABLED': flag}) is None


@pytest.mark.parametrize('key,value', [
    ('BARMAN_VOICE_USERS', ''), ('BARMAN_VOICE_USERS', '*'),
    ('BARMAN_VOICE_USERS', '8,0'), ('BARMAN_VOICE_USERS', '8,,9'),
    ('BARMAN_VOICE_CHANNELS', '0'), ('BARMAN_SCOPE_CHANNEL', ''),
    ('OPENROUTER_API_KEY', ''), ('BARMAN_VOICE_TTS_FORMAT', 'pcm'),
])
def test_invalid_configuration_fails_closed(key, value):
    env = config(); env[key] = value
    assert parse_settings(env) is None


def test_models_and_voice_are_configurable():
    settings = parse_settings(config(BARMAN_VOICE_STT_MODEL='stt/model',
                                    BARMAN_VOICE_TTS_VOICE='Puck'))
    assert settings.users == frozenset({8, 9})
    assert settings.stt_model == 'stt/model' and settings.tts_voice == 'Puck'
    assert settings.tts_format == 'wav'


def test_pcm_ends_after_silence_and_ignores_noise_and_short_blips():
    buf = PCMBuffer()
    for i in range(20): buf.feed(8, frame(), now=i * .02)
    assert buf.ready(now=.7) == []
    assert buf.ready(now=1.2) == [(8, frame() * 20)]
    buf.feed(8, frame(), now=2)
    buf.feed(9, frame(10), now=2)
    assert buf.ready(now=3) == []


def test_pcm_is_bounded_and_drops_overlong_turn_until_pause():
    buf = PCMBuffer(max_seconds=.4, min_seconds=.1)
    for i in range(100): buf.feed(8, frame(), now=i * .02)
    assert buf.ready(now=2.9) == []
    for i in range(10): buf.feed(8, frame(), now=4 + i * .02)
    assert buf.ready(now=5.2) == [(8, frame() * 10)]


def test_buffers_do_not_mix_speakers_and_can_be_cleared():
    buf = PCMBuffer()
    for i in range(20):
        buf.feed(8, frame(1800), now=i * .02)
        buf.feed(9, frame(2200), now=i * .02)
    assert dict(buf.ready(now=2)) == {8: frame(1800) * 20, 9: frame(2200) * 20}
    buf.feed(8, frame(), now=3); buf.clear()
    assert not buf.ready(now=5)


def test_wav_has_discord_pcm_format():
    import io
    import wave
    with wave.open(io.BytesIO(pcm_wav(frame())), 'rb') as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (2, 2, 48000)
        assert audio.readframes(960) == frame()
