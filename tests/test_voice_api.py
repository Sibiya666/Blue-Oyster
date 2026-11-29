import asyncio
import base64
import json
import sys
from types import SimpleNamespace as NS

import pytest

from barman.voice import parse_settings
from barman.voice_api import OpenRouterVoice, VoiceAPIError

def test_elevenlabs_delivery_settings_leave_soul_and_text_intact(http):
    from dataclasses import replace
    http.api.settings = replace(http.api.settings, tts_model='elevenlabs/eleven-flash-v2.5')
    http.api.env.update(BARMAN_VOICE_TTS_STABILITY='0.4',
                        BARMAN_VOICE_TTS_SIMILARITY='0.75', BARMAN_VOICE_TTS_SPEED='1.0')
    http.replies.append((200, b'audio', 'audio/mpeg'))
    asyncio.run(http.api.speak('Ну конечно. Заходи, рассказывай.'))
    body = http.calls[0][1]['json']
    assert body['input'] == 'Ну конечно. Заходи, рассказывай.'
    assert body['provider']['options']['elevenlabs']['voice_settings'] == {
        'stability':0.4, 'similarity_boost':0.75, 'speed':1.0}
    assert http.api.soul == 'Персона Бармена'


@pytest.mark.parametrize('value', ['nan', 'inf', '-1', '1.1', 'warm'])
def test_invalid_voice_stability_is_not_sent_to_provider(http, value):
    from dataclasses import replace
    http.api.settings = replace(http.api.settings, tts_model='elevenlabs/eleven-flash-v2.5')
    http.api.env['BARMAN_VOICE_TTS_STABILITY'] = value
    with pytest.raises(VoiceAPIError): asyncio.run(http.api.speak('Привет.'))
    assert not http.calls


@pytest.fixture
def http(monkeypatch):
    calls = []; replies = []

    class Response:
        def __init__(self, status, body, mime):
            self.status, self.body, self.headers = status, body, {'Content-Type': mime}
            self.content = self
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def iter_chunked(self, size):
            for start in range(0, len(self.body), size): yield self.body[start:start + size]

    class Session:
        def __init__(self, **kwargs):
            assert kwargs['trust_env'] is False
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return Response(*replies.pop(0))

    monkeypatch.setitem(sys.modules, 'aiohttp', NS(ClientSession=Session, ClientTimeout=lambda **kw: kw))
    env = {'BARMAN_VOICE_ENABLED': 'true', 'BARMAN_VOICE_USERS': '8',
           'BARMAN_VOICE_CHANNELS': '20', 'BARMAN_SCOPE_CHANNEL': '50',
           'OPENROUTER_API_KEY': 'private-test-secret'}
    api = OpenRouterVoice(env, parse_settings(env), 'Персона Бармена')
    return NS(calls=calls, replies=replies, api=api)


def test_stt_sends_wav_and_does_not_send_ids_or_key_in_body(http):
    http.replies.append((200, b'{"text":"hello"}', 'application/json'))
    assert asyncio.run(http.api.transcribe(b'RIFF-audio')) == 'hello'
    url, request = http.calls[0]
    assert url.endswith('/audio/transcriptions')
    assert request['json']['input_audio'] == {'data': base64.b64encode(b'RIFF-audio').decode(), 'format': 'wav'}
    assert request['allow_redirects'] is False
    assert 'private-test-secret' not in json.dumps(request['json'])


def test_chat_uses_persona_and_no_tools_and_cleans_answer(http):
    body = {'choices': [{'finish_reason': 'stop', 'message': {'content': 'Привет! Как дела? Третье предложение.'}}]}
    http.replies.append((200, json.dumps(body).encode(), 'application/json'))
    assert asyncio.run(http.api.reply('привет', [])) == 'Привет! Как дела?'
    request = http.calls[0][1]['json']
    assert 'Персона Бармена' in request['messages'][0]['content']
    assert 'tools' not in request and request['stream'] is False


def test_tts_returns_binary_with_explicit_model_voice_and_format(http):
    http.replies.append((200, b'RIFF-binary-wave', 'audio/wav'))
    assert asyncio.run(http.api.speak('Ответ')) == b'RIFF-binary-wave'
    body = http.calls[0][1]['json']
    assert body['voice'] == 'Charon' and body['response_format'] == 'wav'
    assert body['model'] == 'google/gemini-2.5-flash-tts'


@pytest.mark.parametrize('status,body,mime', [
    (429, b'private provider error', 'application/json'),
    (200, b'{"url":"https://example.com/private"}', 'application/json'),
    (200, b'', 'audio/wav'),
    (200, b'x' * (8 * 1024 * 1024 + 1), 'audio/wav'),
])
def test_bad_tts_response_is_rejected_without_leaking_payload(http, status, body, mime):
    http.replies.append((status, body, mime))
    with pytest.raises(VoiceAPIError) as exc:
        asyncio.run(http.api.speak('Ответ'))
    assert 'private' not in str(exc.value)


@pytest.mark.parametrize('body', [b'{}', b'not json', b'{"text":42}', b'{"text":""}'])
def test_malformed_stt_fails_closed(http, body):
    http.replies.append((200, body, 'application/json'))
    with pytest.raises(VoiceAPIError): asyncio.run(http.api.transcribe(b'audio'))


def test_truncated_chat_is_not_spoken(http):
    body = {'choices': [{'finish_reason': 'length', 'message': {'content': 'Обрыв'}}]}
    http.replies.append((200, json.dumps(body).encode(), 'application/json'))
    with pytest.raises(VoiceAPIError): asyncio.run(http.api.reply('привет', []))
