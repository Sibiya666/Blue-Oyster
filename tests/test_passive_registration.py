import asyncio
from types import SimpleNamespace as NS

from barman.passive_runtime import sync_passive_commands


def runtime(scope=True, existing=()):
    calls=[];guild=NS(id=10)
    class Tree:
        def add_command(self, command, **kw):calls.append(('bind',kw['guild'].id))
        def remove_command(self, name, **kw):calls.append(('remove',name,kw.get('guild')))
    class HTTP:
        async def get_guild_commands(self,*args):return list(existing)
        async def upsert_guild_command(self,aid,gid,payload):calls.append(('publish',gid,payload))
        async def delete_guild_command(self,aid,gid,cid):calls.append(('delete',gid,cid))
    async def ready():pass
    bot=NS(tree=Tree(),http=HTTP(),application_id=99,wait_until_ready=ready,
           get_channel=lambda cid:NS(guild=guild) if scope else None)
    payload={'name':'душни','type':1,'description':'Banter','default_member_permissions':268435456,
             'options':[], 'dm_permission':False,'contexts':None,'integration_types':[0,1]}
    command=NS(to_dict=lambda tree:payload.copy())
    stop=NS(to_dict=lambda tree:dict(payload,name='недушни'))
    return NS(bot=bot,command=[command,stop],calls=calls,env={'BARMAN_SCOPE_CHANNEL':'50'})


def test_binds_and_publishes_only_in_scope_guild():
    r=runtime(existing=[{'name':'голос','type':1}])
    assert asyncio.run(sync_passive_commands(r.bot,r.command,r.env))
    assert ('bind',10) in r.calls
    payload=next(c[2] for c in r.calls if c[0]=='publish')
    assert payload['name']=='душни' and payload['default_member_permissions']==268435456
    assert not {'dm_permission','contexts','integration_types'} & payload.keys()


def test_missing_scope_does_not_publish_globally():
    r=runtime(scope=False)
    assert not asyncio.run(sync_passive_commands(r.bot,r.command,r.env))
    assert not r.calls


def test_unchanged_registration_does_not_write():
    r=runtime(existing=[{'name':name,'type':1,'description':'Banter',
                         'default_member_permissions':'268435456','options':[]} for name in ['душни','недушни']])
    assert asyncio.run(sync_passive_commands(r.bot,r.command,r.env))
    assert not any(c[0]=='publish' for c in r.calls)


def test_api_failure_does_not_expose_response(caplog):
    r=runtime()
    async def fail(*args):raise RuntimeError('private-provider-response')
    r.bot.http.get_guild_commands=fail
    assert not asyncio.run(sync_passive_commands(r.bot,r.command,r.env))
    assert 'private-provider-response' not in caplog.text


def test_removes_obsolete_passive_without_touching_voice():
    r=runtime(existing=[{'name':'пассив','type':1,'id':7},{'name':'голос','type':1,'id':8}])
    assert asyncio.run(sync_passive_commands(r.bot,r.command,r.env))
    assert ('delete',10,7) in r.calls
    assert ('delete',10,8) not in r.calls
