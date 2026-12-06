import asyncio
from datetime import datetime,timedelta,timezone
import json
import sys
from types import SimpleNamespace as NS

import pytest

import barman
from barman.comments import CommentSettings


@pytest.fixture
def runtime(tmp_path,monkeypatch):
    state=NS(sent=[],requests=[],expired=False,expire_during_response=False,finish='stop')
    owner=NS(id=1,bot=False,name='OwnerPrivate',display_name='OwnerPrivate',global_name=None)
    author=NS(id=2,bot=False,name='FidelPrivate',display_name='FidelPrivate',global_name=None)
    guild=NS(members=[owner,author])
    async def history(**kwargs):
        yield NS(author=owner,content='FidelPrivate, это просто шутка')
    async def reply(text,**kwargs):state.sent.append(text)
    message=NS(id=100,guild=guild,author=author,content='OwnerPrivate, поддержи шутку',
               webhook_id=None,channel=NS(id=30,history=history),reply=reply)
    env={'BARMAN_COMMENT_USERS':'2','BARMAN_COMMENT_CHANNELS':'30','BARMAN_COMMENT_OWNER':'1',
         'BARMAN_COMMENT_UNTIL':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),
         'OPENROUTER_API_KEY':'synthetic-api-key-long-enough'}
    (tmp_path/'SOUL.md').write_text('Friendly persona')
    class Response:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        def raise_for_status(self):pass
        async def json(self):
            if state.expire_during_response:state.expired=True
            content = (state.responses.pop(0) if getattr(state, 'responses', None)
                       else 'Одна фраза. Вторая. Лишняя третья.')
            return {'choices':[{'finish_reason':state.finish,'message':{'content':content}}]}
    class Session:
        def __init__(self,*args,**kwargs):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        def post(self,url,**kwargs):state.requests.append(kwargs);return Response()
    monkeypatch.setitem(sys.modules,'aiohttp',NS(ClientSession=Session,ClientTimeout=lambda **kwargs:None))
    active=CommentSettings.active_at
    monkeypatch.setattr(CommentSettings,'active_at',lambda self,now:not state.expired and active(self,now))
    discord=NS(AllowedMentions=NS(none=lambda:None))
    state.message=message
    state.run=lambda:asyncio.run(barman._comment(NS(user=NS(id=3,name='BotPrivate',display_name='Бармен',global_name=None)),env,tmp_path,discord,message))
    state.env=env
    state.home=tmp_path
    state.bot=NS(user=NS(id=3,name="BotPrivate",display_name="Бармен",global_name=None))
    state.discord=discord
    return state


def test_comment_context_is_anonymized_and_reply_is_at_most_two_sentences(runtime):
    runtime.run()
    payload=json.dumps(runtime.requests[0]['json'],ensure_ascii=False)
    assert 'OwnerPrivate' not in payload and 'FidelPrivate' not in payload
    assert runtime.sent==['Одна фраза. Вторая.']


def test_comment_permission_expiring_during_generation_prevents_send(runtime):
    runtime.expire_during_response=True
    runtime.run()
    assert len(runtime.requests)==1 and runtime.sent==[]


def test_expired_comment_permission_does_not_call_model(runtime):
    runtime.env['BARMAN_COMMENT_UNTIL']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
    runtime.run()
    assert runtime.requests==[] and runtime.sent==[]


def test_truncated_comment_response_is_not_posted(runtime):
    runtime.finish='length'
    runtime.run()
    assert runtime.sent==[]


def test_anonymization_preserves_an_implicit_address_to_the_bot(runtime):
    runtime.message.content="BotPrivate, что скажешь?"
    runtime.run()
    payload=json.dumps(runtime.requests[0]["json"],ensure_ascii=False)
    assert "BotPrivate" not in payload
    assert "Бармен, что скажешь?" in payload


def test_passive_uses_current_message_only_and_overrides_friendly_task(runtime):
    from barman.passive import Session
    r = runtime
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30))
    async def no_history(**kwargs):
        raise AssertionError('passive must not read channel history')
        yield
    r.message.channel.history = no_history
    r.env.pop('BARMAN_COMMENT_USERS')
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token))
    assert len(r.requests) == 1
    payload = r.requests[0]['json']
    assert 'пассивно-агрессивной' in payload['messages'][0]['content']
    assert 'будь на стороне Владелец' not in payload['messages'][0]['content']
    assert 'FidelPrivate' not in json.dumps(payload)
    assert 'OwnerPrivate' not in json.dumps(payload)
    assert r.sent == ['Одна фраза. Вторая.']


@pytest.mark.parametrize('when', ['before', 'during'])
def test_passive_stop_blocks_model_or_delivery(runtime, when):
    from barman.passive import Session
    r = runtime
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30))
    active = lambda: when != 'before' and not r.requests
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message,
                                passive=token, still_active=active))
    assert len(r.requests) == (0 if when == 'before' else 1)
    assert not r.sent


def test_generated_opening_uses_only_recent_roasts_not_target_message(runtime):
    from barman.passive import Session
    r = runtime
    r.message.content = 'PRIVATE_TARGET_MESSAGE_MUST_NOT_GO_TO_OPENING'
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30))
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token,
                                opening_history=('Предыдущая колкость.',)))
    payload = r.requests[0]['json']
    assert 'PRIVATE_TARGET_MESSAGE_MUST_NOT_GO_TO_OPENING' not in json.dumps(payload)
    assert json.loads(payload['messages'][1]['content']) == {'recent_openings': ['Предыдущая колкость.']}
    assert r.sent


def test_opening_can_be_generated_without_publishing_until_timer(runtime):
    from barman.passive import Session
    r = runtime
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30))
    result = asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message,
                                        passive=token, opening_history=(), draft_only=True))
    assert result == 'Одна фраза. Вторая.' and not r.sent


@pytest.mark.parametrize("opening", [None, ()])
def test_rubi_banter_uses_kimi_with_deepseek_fallback_and_checks_the_reply(runtime, monkeypatch, opening):
    from barman.passive import Session

    r = runtime
    (r.home / "SOUL.md").write_text("Ты — Руби.\n## Рамки Руби в Discord\n")
    r.env["BARMAN_COMMENT_MODEL"] = "anthropic/claude-haiku-5.5"
    checks = []

    async def allow(text, env, *, timeout=3, recent_openings=(), banter=False):
        checks.append((text, timeout, banter))
        return True

    monkeypatch.setattr("barman.rubi_discord.reply_allowed", allow)
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5))
    result = asyncio.run(barman._comment(
        r.bot, r.env, r.home, r.discord, r.message, passive=token, opening_history=opening, draft_only=True
    ))

    body = r.requests[0]["json"]
    assert body["models"] == ["moonshotai/kimi-k3.1-pro", "deepseek/deepseek-v4.1-flash-1017"]
    assert "model" not in body
    assert checks == [(result, 7, True)]
    if opening is not None:
        assert "Импровизируй" in body["messages"][0]["content"]
    assert not r.sent


def test_rubi_opening_suppresses_a_rephrased_joke_with_the_same_premise(runtime):
    from barman.passive import Session

    r = runtime
    (r.home / 'SOUL.md').write_text('Ты — Руби.\n## Рамки Руби в Discord\n')
    r.responses = ['Наконец-то нашёл выход из королевства дивана.', '{"allow": false}']
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5))
    result = asyncio.run(barman._comment(
        r.bot, r.env, r.home, r.discord, r.message, passive=token,
        opening_history=('Ой, кто вспомнил дорогу! Диван отпустил?',)
    ))
    generation, check = [request['json'] for request in r.requests]
    assert check['models'] == generation['models']
    context = json.loads(generation['messages'][1]['content'])
    verdict_input = json.loads(check['messages'][1]['content'])
    assert verdict_input['recent_openings'] == context['recent_openings']
    assert 'даже другими словами' in check['messages'][0]['content']
    assert verdict_input['candidate'] == 'Наконец-то нашёл выход из королевства дивана.'
    assert result is False
    assert r.sent == []
