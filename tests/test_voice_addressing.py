import asyncio
import json

import pytest

from test_voice_api import http
from barman.voice_api import VoiceAPIError


def result(value):
    return json.dumps({'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}).encode()


def test_addressed_voice_reply_has_feminine_rule_and_trusted_context(http):
    http.replies.append((200,result({'addressed':True,'answer':'Я рада тебя видеть.'}),'application/json'))
    ctx = {'bot_names':['Дракония'], 'other_humans':1, 'recent_reply':False}
    assert asyncio.run(http.api.reply('Дракония, привет',[],voice_context=ctx)) == 'Я рада тебя видеть.'
    body=http.calls[0][1]['json']
    assert body['response_format'] == {'type':'json_object'}
    assert 'женском роде' in body['messages'][0]['content']
    assert json.loads(body['messages'][-1]['content'])['voice_context'] == ctx


def test_other_peoples_conversation_returns_no_answer(http):
    http.replies.append((200,result({'addressed':False,'answer':'Не произносить'}),'application/json'))
    assert asyncio.run(http.api.reply('Фидель, как дела?',[],voice_context={})) is None


@pytest.mark.parametrize('value',[{}, {'addressed':'yes','answer':'Привет'}, {'addressed':True,'answer':None}])
def test_ambiguous_voice_decision_fails_closed(http,value):
    http.replies.append((200,result(value),'application/json'))
    with pytest.raises(VoiceAPIError):
        asyncio.run(http.api.reply('Привет',[],voice_context={}))


@pytest.mark.parametrize('addressed', [True, False])
def test_separate_address_check_never_generates_answer(http, addressed):
    http.replies.append((200,result({'addressed': addressed}),'application/json'))
    assert asyncio.run(http.api.addressed('Дракония, привет', [], voice_context={'bot_names':['Дракония']})) is addressed
    body = http.calls[0][1]['json']
    assert body['max_tokens'] <= 256 and body['temperature'] == 0
    assert body['response_format'] == {'type':'json_object'}
    assert 'Не генерируй ответ' in body['messages'][0]['content']


@pytest.mark.parametrize('value', [{}, {'addressed':'true'}, {'addressed':None}, []])
def test_separate_address_check_rejects_ambiguous_decisions(http, value):
    http.replies.append((200,result(value),'application/json'))
    with pytest.raises(VoiceAPIError):
        asyncio.run(http.api.addressed('Привет', [], voice_context={}))
