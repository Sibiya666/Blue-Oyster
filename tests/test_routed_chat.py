import asyncio
from datetime import datetime,timezone
from types import SimpleNamespace as NS

import pytest
import sys


@pytest.fixture(autouse=True)
def discord_stub(monkeypatch):
    monkeypatch.setitem(sys.modules,"discord",NS(AllowedMentions=NS(none=lambda:None)))


def runtime(tmp_path,*,source=20,target_guild=10,text='<@99> привет',uid=8,search_users='',assess=None,use_real_search=False):
    sent=[];listeners={};calls=[];search_calls=[]
    guild=NS(id=10,members=[])
    async def send(text,**kwargs):sent.append((30,text));return NS(id=500)
    target=NS(id=30,guild=NS(id=target_guild),send=send)
    async def forbidden(*args,**kwargs):pytest.fail('response leaked to original channel')
    msg=NS(id=100,author=NS(id=uid,bot=False,name='Person'),guild=guild,
           content=text,mentions=[NS(id=99)] if '<@99>' in text else [],
           attachments=[],webhook_id=None,reference=None,created_at=datetime.now(timezone.utc))
    async def fetch(mid):return msg
    msg.channel=NS(id=source,guild=guild,send=forbidden,fetch_message=fetch);msg.reply=forbidden
    bot=NS(user=NS(id=99,name='Бармен'),get_channel=lambda cid:target if cid==30 else NS(guild=guild),
        add_listener=lambda fn,event:listeners.setdefault(event,fn))
    async def generate(text,history,soul,env):calls.append((text,history));return 'Привет. Что наливаем?'
    async def search(message,text,env,home,**kwargs):
        search_calls.append((text,kwargs))
        await message.reply('Подтверждённый ответ.\n<https://example.com/source>')
        return 'Подтверждённый ответ.'
    env={'BARMAN_SCOPE_CHANNEL':'50','BARMAN_CHAT_ROUTES':'{"8":"30"}',
         'BARMAN_SEARCH_USERS':search_users,'OPENROUTER_API_KEY':'test-key'}
    (tmp_path/'SOUL.md').write_text('Персона')
    from barman.routed_chat import install_routed_chat
    install_routed_chat(bot,env,tmp_path,generate=generate,
                        search=None if use_real_search else search,assess=assess)
    return NS(message=msg,listeners=listeners,sent=sent,calls=calls,search_calls=search_calls)


@pytest.mark.parametrize('source',[20,30,40])
def test_address_from_any_channel_is_sent_only_to_destination(tmp_path,source):
    r=runtime(tmp_path,source=source)
    asyncio.run(r.listeners['on_message'](r.message))
    assert r.sent==[(30,'Привет. Что наливаем?')]


@pytest.mark.parametrize('kind',['other_user','bot','webhook','other_guild','not_addressed','command'])
def test_routing_rejects_ineligible_events(tmp_path,kind):
    r=runtime(tmp_path)
    if kind=='other_user':r.message.author.id=9
    elif kind=='bot':r.message.author.bot=True
    elif kind=='webhook':r.message.webhook_id=123
    elif kind=='other_guild':r.message.guild=NS(id=11)
    elif kind=='not_addressed':r.message.content='чужая беседа';r.message.mentions=[]
    else:r.message.content='<@99> /restart'
    asyncio.run(r.listeners['on_message'](r.message))
    assert r.sent==[] and r.calls==[]


def test_foreign_destination_fails_closed(tmp_path):
    r=runtime(tmp_path,target_guild=11)
    asyncio.run(r.listeners['on_message'](r.message))
    assert not r.sent and not r.calls


def test_name_address_and_reply_are_accepted(tmp_path):
    r=runtime(tmp_path,text='Бармен, привет')
    async def run():
        await r.listeners['on_message'](r.message)
        r.message.id=101;r.message.content='Как дела?'
        r.message.reference=NS(channel_id=20,message_id=50,resolved=NS(id=50,author=NS(id=99)))
        await r.listeners['on_message'](r.message)
    asyncio.run(run())
    assert len(r.sent)==2 and len(r.calls[1][1])==2


def test_gateway_never_handles_routed_user_in_original_channel(tmp_path):
    from barman.chat import install_chat_hooks
    hooks={};ctx=NS(register_hook=lambda name,fn:hooks.update({name:fn}))
    bot=NS(user=NS(id=99),get_channel=lambda cid:NS(guild=NS(id=10)))
    install_chat_hooks(ctx,{'BARMAN_SCOPE_CHANNEL':'50','BARMAN_CHAT_ROUTES':'{"8":"30"}'},tmp_path,lambda:bot)
    msg=NS(author=NS(id=8),guild=NS(id=10),mentions=[NS(id=99)])
    result=asyncio.run(hooks['pre_gateway_dispatch'](event=NS(source=NS(platform=NS(value='discord')),raw_message=msg)))
    assert result['action']=='skip'


@pytest.mark.parametrize('raw',['{','[]','{"8":"*"}','{"8":"0"}','{"8":["30"]}'])
def test_bad_routes_cannot_grant_access(raw):
    from barman.routed_chat import parse_routes
    assert parse_routes(raw) is None


def test_deleted_or_edited_source_does_not_publish(tmp_path):
    r=runtime(tmp_path)
    async def deleted(mid):raise LookupError('deleted')
    r.message.channel.fetch_message=deleted
    asyncio.run(r.listeners['on_message'](r.message))
    assert r.sent==[]


def test_model_gets_anonymized_own_dialogue_not_channel_history(tmp_path):
    r=runtime(tmp_path,text='<@99> Person mail@example.com привет')
    asyncio.run(r.listeners['on_message'](r.message))
    assert 'Person' not in r.calls[0][0] and 'mail@example.com' not in r.calls[0][0]
    assert r.calls[0][1]==[]


def test_routed_search_permission_does_not_require_general_chat_access(tmp_path):
    r=runtime(tmp_path,search_users='7,8',text='<@99> Person найди даты')
    asyncio.run(r.listeners['on_message'](r.message))
    assert not r.calls and len(r.search_calls)==1
    assert 'Person' not in r.search_calls[0][0]
    assert r.search_calls[0][1]['skills_session'].key==('10','30','8')
    assert r.sent==[(30,'Подтверждённый ответ.\n<https://example.com/source>')]


@pytest.mark.parametrize('users',['0','7','8,invalid'])
def test_search_permission_fails_closed(tmp_path,users):
    r=runtime(tmp_path,search_users=users)
    asyncio.run(r.listeners['on_message'](r.message))
    assert r.calls and not r.search_calls


@pytest.mark.parametrize('decision',[True,False])
def test_implicit_continuation_in_destination_requires_semantic_assessment(tmp_path,decision):
    assessments=[]
    async def assess(text,history,env):
        assessments.append((text,history));return decision
    r=runtime(tmp_path,source=30,assess=assess)
    async def run():
        await r.listeners['on_message'](r.message)
        r.message.id=101;r.message.content='а открытая бета?';r.message.mentions=[]
        await r.listeners['on_message'](r.message)
    asyncio.run(run())
    assert len(assessments)==1 and len(assessments[0][1])==2
    assert len(r.sent)==(2 if decision else 1)


def test_implicit_continuation_never_uses_another_source_channel(tmp_path):
    async def assess(*args):pytest.fail('must not inspect unrelated source conversation')
    r=runtime(tmp_path,assess=assess)
    async def run():
        await r.listeners['on_message'](r.message)
        r.message.content='а открытая бета?';r.message.mentions=[]
        await r.listeners['on_message'](r.message)
    asyncio.run(run())
    assert len(r.sent)==1


def test_implicit_attention_expires_without_extending_on_ignored_messages(tmp_path,monkeypatch):
    import barman.routed_chat as chat
    clock=[1000.0]
    monkeypatch.setattr(chat.time,'monotonic',lambda:clock[0])
    async def assess(*args):pytest.fail('expired attention must not call a model')
    r=runtime(tmp_path,source=30,assess=assess)
    async def run():
        await r.listeners['on_message'](r.message)
        clock[0]+=180
        r.message.content='и что дальше?';r.message.mentions=[]
        await r.listeners['on_message'](r.message)
        await r.listeners['on_message'](r.message)
    asyncio.run(run())
    assert len(r.sent)==1


def test_search_cannot_publish_after_source_is_deleted(tmp_path):
    r=runtime(tmp_path,search_users='8')
    async def deleted(mid):raise LookupError('deleted')
    r.message.channel.fetch_message=deleted
    asyncio.run(r.listeners['on_message'](r.message))
    assert not r.search_calls and not r.sent


def test_search_cannot_publish_if_source_disappears_during_generation(tmp_path):
    r=runtime(tmp_path,search_users='8');reads=[]
    async def fetch(mid):
        reads.append(mid)
        if len(reads)>1:raise LookupError('deleted during generation')
        return r.message
    r.message.channel.fetch_message=fetch
    asyncio.run(r.listeners['on_message'](r.message))
    assert len(r.search_calls)==1 and not r.sent


def test_real_search_pipeline_routes_verified_source_and_masks_persona(tmp_path,monkeypatch):
    import json
    posts=[]
    quote='The release date is 27 October 2009.'
    payload={'kind':'fact','answer':'Релиз — 27 октября 2009 года.',
             'source_url':'https://example.com/release','quote':quote}
    data={'id':'test-generation','usage':{'server_tool_use_details':{'web_search_requests':1}},
          'choices':[{'finish_reason':'stop','message':{'content':json.dumps(payload),
          'annotations':[{'type':'url_citation','url_citation':{
              'url':payload['source_url'],'content':quote,'title':'Release'}}]}}]}
    class Context:
        def __init__(self,value):self.value=value
        async def __aenter__(self):return self.value
        async def __aexit__(self,*args):return False
    async def response_json():return data
    def post(url,**kwargs):
        posts.append(kwargs['json'])
        return Context(NS(status=200,raise_for_status=lambda:None,json=response_json))
    monkeypatch.setitem(sys.modules,'aiohttp',NS(
        ClientSession=lambda **kwargs:Context(NS(post=post)),ClientTimeout=lambda **kwargs:None))
    r=runtime(tmp_path,search_users='8',use_real_search=True)
    (tmp_path/'SOUL.md').write_text('Person говорит по-русски')
    asyncio.run(r.listeners['on_message'](r.message))
    assert r.sent==[(30,'Релиз — 27 октября 2009 года.\n<https://example.com/release>')]
    assert len(posts)==2 and posts[0]['tools'][0]['type']=='openrouter:web_search'
    assert 'Person' not in posts[0]['messages'][0]['content']


@pytest.mark.parametrize('content,finish,expected',[
    ('{"addressed":true}','stop',True),
    ('{"addressed":false}','stop',False),
    ('{"addressed":"true"}','stop',False),
    ('{"addressed":true}','length',False),
    ('not JSON','stop',False),
])
def test_real_continuation_classifier_rejects_ambiguous_or_broken_decisions(monkeypatch,content,finish,expected):
    from barman.routed_chat import assess_continuation
    posts=[]
    class Context:
        def __init__(self,value):self.value=value
        async def __aenter__(self):return self.value
        async def __aexit__(self,*args):return False
    async def response_json():
        return {'choices':[{'finish_reason':finish,'message':{'content':content}}]}
    def post(url,**kwargs):
        posts.append(kwargs)
        return Context(NS(raise_for_status=lambda:None,json=response_json))
    monkeypatch.setitem(sys.modules,'aiohttp',NS(
        ClientSession=lambda **kwargs:Context(NS(post=post)),ClientTimeout=lambda **kwargs:None))
    assert asyncio.run(assess_continuation('а открытая бета?',[],{'OPENROUTER_API_KEY':'test-key'})) is expected
    assert 'tools' not in posts[0]['json']


@pytest.mark.parametrize("verdict", [True, False])
def test_rubi_in_text_only_room_keeps_search_disabled(tmp_path, monkeypatch, verdict):
    from pathlib import Path

    r = runtime(tmp_path, search_users="7")
    soul = Path("persona/SOUL.rubi.md").read_text()
    (tmp_path / "SOUL.md").write_text(soul)

    async def allow(text, env):
        assert text == "Привет. Что наливаем?"
        return verdict

    monkeypatch.setattr("barman.routed_chat.reply_allowed", allow)
    asyncio.run(r.listeners["on_message"](r.message))
    assert len(r.calls) == 1 and not r.search_calls
    expected = "Привет. Что наливаем?" if verdict else "Давай без такого. О чём ещё поговорим?"
    assert r.sent == [(30, expected)]
