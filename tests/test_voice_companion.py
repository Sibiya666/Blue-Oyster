import asyncio
import json
import time
from types import SimpleNamespace as NS

import pytest

from barman.voice_companion import CompanionAPI, CompanionSession, enabled
from barman.voice_api import VoiceAPIError
from test_voice_api import http
from test_voice_runtime import runtime


def test_experiment_requires_test_profile_and_explicit_flag():
    assert not enabled({})
    assert not enabled({'BARMAN_VOICE_EXPERIMENT':'gpt-audio'})
    assert not enabled({'BARMAN_VOICE_EXPERIMENT':'gpt-audio','BARMAN_VOICE_EXPERIMENT_PROFILE':'prod'})
    assert enabled({'BARMAN_VOICE_EXPERIMENT':'gpt-audio','BARMAN_VOICE_EXPERIMENT_PROFILE':'test'})


def test_audio_model_receives_audio_and_pseudonymous_shared_context(http):
    api=CompanionAPI(http.api.env,http.api.settings,http.api.soul)
    value={'heard':['Привет'],'speak':False,'answer':''}
    result={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}
    http.replies.append((200,json.dumps(result).encode(),'application/json'))
    assert asyncio.run(api.observe([('участник_1',b'\0'*3840)],[],{})) == (['Привет'],None)
    body=http.calls[0][1]['json']
    assert body['model']=='openai/gpt-audio'
    assert 'response_format' not in body
    assert body['messages'][-1]['content'][-1]['type']=='input_audio'
    assert 'private-test-secret' not in json.dumps(body)


def test_malformed_decision_fails_closed(http):
    api=CompanionAPI(http.api.env,http.api.settings,http.api.soul)
    value={'heard':[],'speak':True,'answer':'Hello'}
    http.replies.append((200,json.dumps({'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}).encode(),'application/json'))
    with pytest.raises(VoiceAPIError):asyncio.run(api.observe([('a',b'pcm')],[],{}))


def test_receive_continues_while_busy_and_queues_separate_speakers(tmp_path):
    r=runtime(tmp_path)
    async def run():
        s=CompanionSession(r.controller,r.client,r.controller.api);r.controller.session=s
        s.busy=True
        s.receive(r.member,NS(pcm=b'\x00\x10'*1920))
        s.receive(r.other,NS(pcm=b'\x00\x10'*1920))
        assert s.revision==2
        assert len(s.buffer._turns)==2
        for _ in range(10):s.pending.append((8,b'pcm'))
        assert len(s.pending)==6
        await s.stop()
        assert not s.pending and not s.context
    asyncio.run(run())


@pytest.mark.parametrize('answer,new_speech,expected', [(None,False,0),('Привет!',False,2),('Привет!',True,0)])
def test_silence_answer_and_stale_generation(tmp_path,answer,new_speech,expected):
    r=runtime(tmp_path)
    r.client.stop_playing=lambda:None
    async def run():
        s=CompanionSession(r.controller,r.client,r.controller.api);r.controller.session=s
        async def observe(*args):
            if new_speech:s.receive(r.other,NS(pcm=b'\x00\x10'*1920))
            return ['Привет'],answer
        s.api.observe=observe
        await s.process([(8,'участник_1',b'pcm')])
        assert len(r.client.sources)==expected
        assert s.history()[0]['text']=='Привет'
        if expected:assert s.history()[-1]['speaker']=='Дракония'
        await s.stop()
    asyncio.run(run())


def test_history_expires_and_is_bounded(tmp_path):
    r=runtime(tmp_path)
    async def run():
        s=CompanionSession(r.controller,r.client,r.controller.api);r.controller.session=s
        s.context.append((time.monotonic()-91,{'text':'old'}))
        assert not s.history()
        for i in range(50):s.context.append((time.monotonic(),{'text':str(i)}))
        assert len(s.history())==20
        await s.stop()
    asyncio.run(run())


def test_flag_selects_companion_only_on_test(tmp_path):
    r=runtime(tmp_path)
    r.controller.env.update(BARMAN_VOICE_EXPERIMENT='gpt-audio',BARMAN_VOICE_EXPERIMENT_PROFILE='test')
    async def run():
        text=await r.controller.join(r.guild,r.member)
        assert isinstance(r.controller.session,CompanionSession)
        assert 'GPT Audio' in text
        await r.controller.close()
    asyncio.run(run())


def test_new_speech_during_tts_discards_answer_but_keeps_listening(tmp_path):
    r=runtime(tmp_path)
    async def run():
        s=CompanionSession(r.controller,r.client,r.controller.api);r.controller.session=s
        async def observe(*args):return ['Привет'],'Привет!'
        async def speak(text):
            s.receive(r.other,NS(pcm=b'\x00\x10'*1920))
            return b'audio'
        s.api.observe=observe;s.api.speak=speak
        await s.process([(8,'участник_1',b'pcm')])
        assert len(r.client.sources)==1  # cue only; answer became stale
        assert 9 in s.buffer._turns
        assert all(e['speaker']!='Дракония' for e in s.history())
        await s.stop()
    asyncio.run(run())


def test_new_speech_interrupts_playback_without_stopping_listener(tmp_path):
    r=runtime(tmp_path)
    async def run():
        s=CompanionSession(r.controller,r.client,r.controller.api);r.controller.session=s
        calls=[]
        r.client.stop_playing=lambda:calls.append('playback_stopped')
        s.playback=True
        s.receive(r.member,NS(pcm=b'\x00\x10'*1920))
        s.receive(r.member,NS(pcm=b'\x00\x10'*1920))
        await asyncio.sleep(0)
        assert calls==['playback_stopped']
        assert 8 in s.buffer._turns and s.active
        await s.stop()
    asyncio.run(run())
