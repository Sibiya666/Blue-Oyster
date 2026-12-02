import asyncio
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS

import pytest

from barman.common_context import collect_context


def scene():
    now=datetime.now(timezone.utc);guild=NS(id=10,members=[]);items={};reads=[]
    channel=NS(id=20,guild=guild)
    def message(mid,uid,text,*,age=0,bot=False,mentions=()):
        value=NS(id=mid,author=NS(id=uid,bot=bot,name={7:'Owner',8:'Gruzavjeg',99:'Бармен'}.get(uid,'Other')),
                 guild=guild,channel=channel,content=text,mentions=[NS(id=x) for x in mentions],
                 reference=None,webhook_id=None,attachments=[],created_at=now-timedelta(seconds=age))
        items[mid]=value;return value
    root=message(100,8,'<@99> Что раньше появилось HoN или LoL?',age=120,mentions=(99,))
    answer=message(101,99,'Жива, стойка открыта.',age=60,bot=True)
    current=message(102,7,'а че Грузу не отвечаешь')
    async def history(**kwargs):
        reads.append(kwargs)
        for item in sorted(items.values(),key=lambda m:m.id,reverse=True):
            if item.id<current.id:yield item
    async def fetch(mid):return items[mid]
    channel.history=history;channel.fetch_message=fetch
    bot=NS(user=NS(id=99,name='Бармен'),get_channel=lambda cid:channel)
    env={'BARMAN_SCOPE_CHANNEL':'20','DISCORD_ALLOWED_USERS':'7,8',
         'BARMAN_SEARCH_USERS':'7','BARMAN_CHAT_ROUTES':'{"8":"30"}',
         'BARMAN_CONTEXT_ALIASES':'{"8":["Груз","Грузу","Груза"]}'}
    return NS(bot=bot,env=env,current=current,root=root,answer=answer,items=items,
              reads=reads,message=message,channel=channel)


def test_shared_episode_resolves_local_aliases_without_exposing_identity():
    s=scene();context=asyncio.run(collect_context(s.current,s.bot,s.env))
    assert context.active and len(context.rows)==2
    assert 'Груз' not in context.text and 'Участник 1' in context.text
    assert context.rows[0]['speaker']=='Участник 1'
    assert context.rows[0]['private_destination'] is True
    assert 'HoN' in context.rows[0]['text']
    assert all('author_id' not in row for row in context.rows)
    assert s.reads[0]['limit']==12


@pytest.mark.parametrize('kind',['stale','foreign','webhook','other_bot'])
def test_untrusted_or_old_context_cannot_activate_a_reply(kind):
    s=scene();s.items.pop(101)
    if kind=='stale':s.root.created_at-=timedelta(minutes=6)
    elif kind=='foreign':s.root.guild=NS(id=11)
    elif kind=='webhook':s.root.webhook_id=1
    else:s.root.author.bot=True
    context=asyncio.run(collect_context(s.current,s.bot,s.env))
    assert not context.active and not context.rows


def test_deleted_or_edited_context_invalidates_delivery():
    s=scene()
    async def run():
        context=await collect_context(s.current,s.bot,s.env)
        assert await context.fresh()
        s.root.content='другой вопрос'
        assert not await context.fresh()
    asyncio.run(run())


def install(tmp_path,monkeypatch,s,*,decision=True):
    from barman import chat,common_context
    calls=[];assessments=[];hooks={}
    async def assess(context,env):assessments.append(context);return decision
    async def answer(message,text,env,home,**kwargs):
        calls.append((text,kwargs))
        if kwargs.get('before_send'):assert await kwargs['before_send']()
        return 'Вижу вопрос про HoN и LoL.'
    monkeypatch.setattr(common_context,'assess_addressing',assess)
    monkeypatch.setattr(chat,'answer_owner',answer)
    ctx=NS(register_hook=lambda name,fn:hooks.update({name:fn}))
    listener=chat.install_chat_hooks(ctx,s.env,tmp_path,lambda:s.bot)
    async def drain():
        if chat._tasks:await asyncio.gather(*list(chat._tasks))
    return NS(listener=listener,calls=calls,assessments=assessments,hooks=hooks,drain=drain)


@pytest.mark.parametrize('decision',[True,False])
def test_unmentioned_reminder_uses_shared_question_only_when_addressed(tmp_path,monkeypatch,decision):
    s=scene();r=install(tmp_path,monkeypatch,s,decision=decision)
    async def run():
        await r.listener(s.current);await r.drain()
    asyncio.run(run())
    assert len(r.assessments)==1 and len(r.calls)==int(decision)
    if decision:
        text,kwargs=r.calls[0]
        assert 'Грузу' not in text
        assert 'HoN' in kwargs['conversation_context']
        assert kwargs['history']==[]
        assert kwargs['skills_session'].key==('10','20','7')


@pytest.mark.parametrize('kind',['unauthorized','routed_user','other_guild','bot','webhook','command'])
def test_permissions_are_checked_before_reading_any_channel_context(tmp_path,monkeypatch,kind):
    s=scene()
    if kind=='unauthorized':s.current.author.id=66
    elif kind=='routed_user':s.current.author.id=8
    elif kind=='other_guild':s.current.guild=NS(id=11)
    elif kind=='bot':s.current.author.bot=True
    elif kind=='webhook':s.current.webhook_id=1
    else:s.current.content='/restart'
    r=install(tmp_path,monkeypatch,s)
    async def run():
        await r.listener(s.current);await r.drain()
    asyncio.run(run())
    assert not s.reads and not r.calls and not r.assessments


def test_explicit_mention_has_context_but_is_not_duplicated_by_listener(tmp_path,monkeypatch):
    s=scene();s.current.mentions=[NS(id=99)]
    r=install(tmp_path,monkeypatch,s)
    async def run():
        await r.listener(s.current)
        await r.hooks['pre_gateway_dispatch'](event=NS(source=NS(platform=NS(value='discord')),raw_message=s.current))
        await r.drain()
    asyncio.run(run())
    assert len(r.calls)==1 and not r.assessments
    assert 'HoN' in r.calls[0][1]['conversation_context']


@pytest.mark.parametrize("tag", ["<@99>", "<@!99>"])
def test_gateway_stripped_mention_survives_freshness_check(tmp_path, monkeypatch, tag):
    s = scene()
    s.current.mentions = [NS(id=99)]
    s.current.content = "поясни"
    stored = NS(**vars(s.current))
    stored.content = f"{tag} поясни"
    s.items[stored.id] = stored
    r = install(tmp_path, monkeypatch, s)

    async def run():
        event = NS(source=NS(platform=NS(value="discord")), raw_message=s.current)
        await r.hooks["pre_gateway_dispatch"](event=event)
        await r.drain()
        assert len(r.calls) == 1
        fresh = r.calls[0][1]["before_send"]
        stored.content = f"{tag} другой вопрос"
        assert not await fresh()
        stored.content = "поясни"
        stored.edited_at = datetime.now(timezone.utc)
        assert not await fresh()

    asyncio.run(run())


def test_channel_read_failure_does_not_invent_addressing(tmp_path,monkeypatch):
    s=scene()
    async def broken(**kwargs):
        raise PermissionError('history unavailable')
        yield
    s.channel.history=broken;r=install(tmp_path,monkeypatch,s)
    async def run():
        await r.listener(s.current);await r.drain()
    asyncio.run(run())
    assert not r.calls and not r.assessments


def test_routed_implicit_request_in_common_channel_keeps_private_destination(tmp_path,monkeypatch):
    import sys
    from barman import common_context
    from barman.routed_chat import install_routed_chat
    s=scene();s.current.author=s.root.author;s.current.content='а че мне не отвечаешь'
    sent=[];calls=[];listeners={}
    async def assess(context,env):return True
    async def send(text,**kwargs):sent.append((30,text));return NS(id=500)
    async def generate(text,history,soul,env):calls.append((text,history));return 'Вижу вопрос про HoN и LoL.'
    target=NS(id=30,guild=s.current.guild,send=send)
    s.bot.get_channel=lambda cid:target if cid==30 else s.channel
    s.bot.add_listener=lambda fn,event:listeners.update({event:fn})
    monkeypatch.setattr(common_context,'assess_addressing',assess)
    monkeypatch.setitem(sys.modules,'discord',NS(AllowedMentions=NS(none=lambda:None)))
    (tmp_path/'SOUL.md').write_text('Персона')
    install_routed_chat(s.bot,s.env,tmp_path,generate=generate)
    asyncio.run(listeners['on_message'](s.current))
    assert sent==[(30,'Вижу вопрос про HoN и LoL.')]
    assert 'HoN' in calls[0][1][-1]['content']


def test_context_does_not_leak_known_secrets_contacts_or_cross_channel_roots():
    s=scene();secret='private-api-key-1234567890';s.env['OPENROUTER_API_KEY']=secret
    s.root.content+=' '+secret+' me@example.com <@123456789012345678>'
    context=asyncio.run(collect_context(s.current,s.bot,s.env))
    prompt=context.render()
    assert secret not in prompt and 'me@example.com' not in prompt
    assert '123456789012345678' not in prompt and 'Gruzavjeg' not in prompt


def test_case_insensitive_name_collision_is_not_assigned_to_one_participant():
    s=scene();s.current.author.name='ALICE';s.root.author.name='alice'
    s.current.content='Alice, почему не отвечаешь?'
    context=asyncio.run(collect_context(s.current,s.bot,s.env))
    assert context.text.startswith('[участник],')


def test_edit_during_addressing_assessment_cancels_the_answer(tmp_path,monkeypatch):
    from barman import common_context
    s=scene();r=install(tmp_path,monkeypatch,s)
    async def assess(context,env):s.root.content='изменённый вопрос';return True
    monkeypatch.setattr(common_context,'assess_addressing',assess)
    async def run():
        await r.listener(s.current);await r.drain()
    asyncio.run(run())
    assert not r.calls


def test_contextual_conversation_does_not_grant_search_to_nonsearch_user(tmp_path,monkeypatch):
    import sys
    from barman import routed_chat
    s=scene();s.env['BARMAN_SEARCH_USERS']='0';r=install(tmp_path,monkeypatch,s)
    generated=[];sent=[]
    async def generate(text,history,soul,env,**kwargs):generated.append(history);return 'Вижу его вопрос.'
    async def reply(text,**kwargs):sent.append((text,kwargs))
    monkeypatch.setattr(routed_chat,'generate_reply',generate)
    monkeypatch.setitem(sys.modules,'discord',NS(AllowedMentions=NS(none=lambda:None)))
    s.current.reply=reply;(tmp_path/'SOUL.md').write_text('Персона')
    async def run():
        await r.listener(s.current);await r.drain()
    asyncio.run(run())
    assert len(sent)==1 and not r.calls
    assert 'HoN' in generated[0][-1]['content']
    assert sent[0][1]['mention_author'] is False


def test_own_managed_bot_role_addresses_the_bot_and_activates_the_episode():
    from barman.routed_chat import addressed
    s=scene();s.items.pop(101)
    role=NS(id=55,guild=s.current.guild,managed=True,tags=NS(bot_id=99))
    s.root.mentions=[];s.root.role_mentions=[role]
    s.root.content='<@&55> Что раньше появилось HoN или LoL?'
    async def run():
        assert await addressed(s.root,s.bot)
        context=await collect_context(s.current,s.bot,s.env)
        assert context.active and context.rows[0]['addressed_bot']
        assert context.rows[0]['text'].startswith('Бармен ')
    asyncio.run(run())


@pytest.mark.parametrize('kind',['other_bot','unmanaged','other_guild','no_tags'])
def test_other_roles_do_not_address_the_bot(kind):
    from barman.common_context import bot_mentioned
    s=scene();s.current.mentions=[];s.current.content='<@&55> вопрос'
    role=NS(id=55,guild=s.current.guild,managed=True,tags=NS(bot_id=99))
    if kind=='other_bot':role.tags.bot_id=88
    elif kind=='unmanaged':role.managed=False
    elif kind=='other_guild':role.guild=NS(id=11)
    else:role.tags=None
    s.current.role_mentions=[role]
    assert not bot_mentioned(s.current,s.bot)


def test_managed_role_uses_sdk_listener_once_and_strips_role_id(tmp_path,monkeypatch):
    s=scene();s.current.content='<@&55> объясни вопрос';s.current.role_mentions=[
        NS(id=55,guild=s.current.guild,managed=True,tags=NS(bot_id=99))]
    r=install(tmp_path,monkeypatch,s)
    async def run():
        await r.hooks['pre_gateway_dispatch'](event=NS(source=NS(platform=NS(value='discord')),raw_message=s.current))
        await r.listener(s.current);await r.drain()
    asyncio.run(run())
    assert len(r.calls)==1 and not r.assessments
    assert '<@&55>' not in r.calls[0][0]


def test_role_ping_without_text_does_not_start_a_reply(tmp_path,monkeypatch):
    s=scene();s.current.content='<@&55>';s.current.role_mentions=[
        NS(id=55,guild=s.current.guild,managed=True,tags=NS(bot_id=99))]
    r=install(tmp_path,monkeypatch,s)
    async def run():
        await r.listener(s.current);await r.drain()
    asyncio.run(run())
    assert not s.reads and not r.calls


def test_local_aliases_preserve_dative_and_nominative_without_revealing_name():
    s=scene();s.env['BARMAN_CONTEXT_ALIASES']='{"8":{"Груз":"nom","Грузу":"dat","Груза":"gen"}}'
    async def run():
        context=await collect_context(s.current,s.bot,s.env)
        assert context.text=='а че Участнику 1 не отвечаешь'
        assert context.rows[0]['speaker']=='Участник 1'
        s.current.content='Груз, ответь человеку'
        context=await collect_context(s.current,s.bot,s.env)
        assert context.text=='Участник 1, ответь человеку'
    asyncio.run(run())
