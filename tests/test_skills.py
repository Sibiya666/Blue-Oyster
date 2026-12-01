import asyncio,json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from barman.skills import SkillSession,authorize_skills


def turn(tmp_path,*,uid=7,channel=20,guild=10,routed=False):
    g=NS(id=guild,members=[]);ch=NS(id=channel,guild=g)
    m=NS(id=100,author=NS(id=uid,bot=False,name='Person'),guild=g,channel=ch,
         content='Объясни проверку',mentions=[],role_mentions=[],webhook_id=None)
    async def fetch(mid):return m
    ch.fetch_message=fetch
    env={'DISCORD_ALLOWED_USERS':'7','BARMAN_CHAT_ROUTES':'{"8":"30"}' if routed else '',
         'OPENROUTER_API_KEY':'private-api-key-123456789'}
    target=NS(id=30,guild=g) if routed else ch
    session=authorize_skills(m,env,tmp_path,scope_guild=NS(id=10),destination=target)
    return NS(message=m,env=env,session=session,channel=ch,target=target)


def native(home,action,name=None,content=None):
    root=Path(home)/'skills'
    if action=='view':
        p=root/name/'SKILL.md'
        return {'success':True,'content':p.read_text(),'path':str(p)}
    p=root/name/'SKILL.md';p.parent.mkdir(parents=True,exist_ok=True);p.write_text(content)
    return {'success':True,'path':str(p)}


def proposal(name='question-check',steps='Уточни вопрос. Проверь источник и ответ.'):
    return {'name':name,'description':'Проверка результата','steps':steps}


def test_scope_and_persistence(tmp_path):
    r=turn(tmp_path);r.session.native=native
    async def run():
        assert await r.session.save(proposal())
        assert r.session.inventory()[0]['name']=='question-check'
        second=turn(tmp_path).session;second.native=native
        assert 'Проверь источник' in second.read('question-check')
        assert not turn(tmp_path,channel=21).session.inventory()
        assert turn(tmp_path,uid=8).session is None
        routed=turn(tmp_path,uid=8,routed=True).session
        assert routed.key==('10','30','8') and not routed.inventory()
    asyncio.run(run())


@pytest.mark.parametrize('kind',['dm','foreign','bot','webhook','unknown','command','wrong_destination'])
def test_authorization_is_not_taken_from_model_text(tmp_path,kind):
    r=turn(tmp_path);m=r.message
    if kind=='dm':m.guild=None
    elif kind=='foreign':m.guild=NS(id=11)
    elif kind=='bot':m.author.bot=True
    elif kind=='webhook':m.webhook_id=1
    elif kind=='unknown':m.author.id=66
    elif kind=='command':m.content='<@99> /restart'
    else:r.target=NS(id=31,guild=m.guild)
    assert authorize_skills(m,r.env,tmp_path,scope_guild=NS(id=10),destination=r.target) is None
    assert not (tmp_path/'barman').exists()


@pytest.mark.parametrize('name',['../.env','/etc/passwd','x/y','.env','a'*65,'UPPER',''])
def test_invalid_names_cannot_read_or_write(tmp_path,name):
    r=turn(tmp_path);calls=[]
    r.session.native=lambda *args: calls.append(args)
    async def run():
        assert not await r.session.save(proposal(name))
        assert r.session.read(name) is None
    asyncio.run(run())
    assert calls==[]


def test_symlinks_are_rejected_before_native_handler(tmp_path):
    r=turn(tmp_path);r.session.native=native
    scope=r.session.root();(scope/'skills'/'escape').symlink_to(tmp_path,target_is_directory=True)
    async def run():assert not await r.session.save(proposal('escape'))
    asyncio.run(run())
    assert r.session.read('escape') is None
    assert not (tmp_path/'SKILL.md').exists()


def test_profile_symlink_is_rejected(tmp_path):
    (tmp_path/'barman').symlink_to(tmp_path,target_is_directory=True)
    r=turn(tmp_path);r.session.native=native
    async def run():assert not await r.session.save(proposal())
    asyncio.run(run())
    assert not (tmp_path/'skills').exists()


def test_secrets_and_contacts_are_masked_and_unknown_fields_rejected(tmp_path):
    r=turn(tmp_path);r.session.native=native
    async def run():
        assert not await r.session.save({**proposal(),'file_path':'../../.env'})
        assert await r.session.save(proposal(steps='Person private-api-key-123456789 mail@example.com'))
    asyncio.run(run())
    text=r.session.read('question-check')
    assert 'Person' not in text and 'private-api-key' not in text and 'mail@example.com' not in text


def test_staged_or_failed_native_writes_are_not_success(tmp_path):
    r=turn(tmp_path);r.session.native=lambda *a,**kw:{'success':True,'staged':True}
    assert asyncio.run(r.session.save(proposal())) is False
    assert not r.session.inventory()


def test_edited_or_deleted_turn_cannot_save(tmp_path):
    r=turn(tmp_path);r.session.native=native;r.message.content='изменено'
    assert asyncio.run(r.session.save(proposal())) is False
    assert not (tmp_path/'barman').exists()


def test_one_write_and_bounded_selection(tmp_path):
    r=turn(tmp_path);r.session.native=native
    async def run():
        assert await r.session.save(proposal())
        assert not await r.session.save(proposal('another'))
        fresh=turn(tmp_path).session;fresh.native=native
        calls=[]
        async def request(body):
            calls.append(body)
            return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'use':['question-check','../.env','missing','question-check']})}}]}
        context=await fresh.select(request,'model','как проверить?')
        assert len(context)==1 and len(calls)==1
        assert 'tools' not in calls[0]
    asyncio.run(run())


def test_no_selector_request_for_empty_inventory(tmp_path):
    r=turn(tmp_path)
    async def request(body):pytest.fail('empty inventory must not call model')
    assert asyncio.run(r.session.select(request,'model','привет'))==[]


def test_corrupt_and_oversized_skills_fail_closed(tmp_path):
    r=turn(tmp_path);r.session.native=native
    async def run():
        assert not await r.session.save(proposal(steps='x'*4097))
        root=r.session.root();p=root/'skills'/'broken';p.mkdir();(p/'SKILL.md').write_bytes(b'\xff')
        assert r.session.inventory()==[] and r.session.read('broken') is None
    asyncio.run(run())


def test_update_requires_reading_existing_skill_and_respects_quota(tmp_path):
    r=turn(tmp_path);r.session.native=native
    async def run():
        assert await r.session.save(proposal())
        second=turn(tmp_path).session;second.native=native
        assert not await second.save(proposal(steps='Новая процедура.'))
        assert second.read('question-check')
        assert await second.save(proposal(steps='Новая процедура.'))
        fresh=turn(tmp_path).session;fresh.native=native
        for i in range(31):(fresh.root()/'skills'/f'item-{i}').mkdir()
        assert not await fresh.save(proposal('over-quota'))
    asyncio.run(run())


def test_plain_generation_uses_hidden_envelope_and_defers_save_until_delivery(tmp_path,monkeypatch):
    import sys
    from barman.routed_chat import generate_reply
    r=turn(tmp_path);r.session.native=native
    payload={'answer':'Проверю вопрос и источник.','skill_update':proposal()}
    posts=[]
    class Context:
        def __init__(self,value):self.value=value
        async def __aenter__(self):return self.value
        async def __aexit__(self,*args):return False
    async def response_json():return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps(payload)}}]}
    def post(url,**kwargs):
        posts.append(kwargs['json']);return Context(NS(raise_for_status=lambda:None,json=response_json))
    monkeypatch.setitem(sys.modules,'aiohttp',NS(ClientSession=lambda **kw:Context(NS(post=post)),ClientTimeout=lambda **kw:None))
    value=asyncio.run(generate_reply('как проверить?',[],'Персона',r.env,skills_session=r.session))
    assert value=='Проверю вопрос и источник.'
    assert r.session.proposal==payload['skill_update'] and not r.session.inventory()
    assert 'tools' not in posts[0] and posts[0]['response_format']=={'type':'json_object'}


def test_description_respects_installed_hermes_sixty_character_contract(tmp_path):
    r=turn(tmp_path);r.session.native=native
    async def run():
        assert not await r.session.save({**proposal(),'description':'x'*61})
        assert await r.session.save(proposal())
    asyncio.run(run())
    text=r.session.read('question-check')
    line=next(x for x in text.splitlines() if x.startswith('description:'))
    description=json.loads(line.split(':',1)[1])
    assert len(description)<=60 and description.endswith('.')
