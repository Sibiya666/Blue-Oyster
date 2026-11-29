import asyncio
from types import SimpleNamespace as NS

from barman.voice_registration import sync_voice_commands


def runtime(*, existing=(), scope=True):
    calls = []
    guild = NS(id=10)
    class Tree:
        def add_command(self, command, **kwargs):
            calls.append(('bind', command.name, kwargs['guild'].id))
        def remove_command(self, name, **kwargs):
            calls.append(('remove', name, getattr(kwargs.get('guild'), 'id', None)))
    class HTTP:
        async def get_guild_commands(self, aid, gid):
            calls.append(('get', aid, gid)); return list(existing)
        async def upsert_guild_command(self, aid, gid, payload):
            calls.append(('upsert', gid, payload))
        async def delete_guild_command(self, aid, gid, cid):
            calls.append(('delete', gid, cid))
    async def ready(): calls.append(('ready',))
    bot = NS(application_id=99, tree=Tree(), http=HTTP(), wait_until_ready=ready,
             get_channel=lambda cid: NS(guild=guild) if scope else None)
    env = {'BARMAN_SCOPE_CHANNEL': '50'}
    payload = {'name':'голос', 'type':1, 'description':'Voice', 'options':[],
               'dm_permission':False, 'integration_types':[0,1], 'contexts':None}
    cmd = NS(name='голос', to_dict=lambda tree: dict(payload))
    return NS(bot=bot, env=env, command=cmd, calls=calls)


def test_voice_is_bound_and_published_only_to_its_scope_guild():
    r = runtime()
    assert asyncio.run(sync_voice_commands(r.bot, [r.command], r.env)) is True
    assert ('bind', 'голос', 10) in r.calls
    request = next(c for c in r.calls if c[0] == 'upsert')
    assert request[1] == 10
    assert not {'dm_permission', 'contexts', 'integration_types'} & request[2].keys()


def test_disabled_voice_removes_only_its_guild_command():
    r = runtime(existing=[{'id':7,'name':'голос','type':1}, {'id':8,'name':'other','type':1}])
    assert asyncio.run(sync_voice_commands(r.bot, [], r.env)) is True
    assert ('delete',10,7) in r.calls
    assert ('delete',10,8) not in r.calls
    assert not any(c[0] in ('bind','upsert') for c in r.calls)


def test_missing_scope_never_publishes_a_global_fallback():
    r = runtime(scope=False)
    assert asyncio.run(sync_voice_commands(r.bot, [r.command], r.env)) is False
    assert not any(c[0] in ('bind','get','upsert') for c in r.calls)


def test_unchanged_guild_command_does_not_trigger_another_write():
    r = runtime(existing=[{'id':7,'name':'голос','type':1,'description':'Voice','options':[]}])
    assert asyncio.run(sync_voice_commands(r.bot, [r.command], r.env)) is True
    assert not any(c[0] in ('upsert','delete') for c in r.calls)


def test_api_error_is_reported_without_payload_or_credentials(caplog):
    r = runtime()
    async def fail(*args): raise RuntimeError('private-provider-body')
    r.bot.http.get_guild_commands = fail
    assert asyncio.run(sync_voice_commands(r.bot, [r.command], r.env)) is False
    assert 'private-provider-body' not in caplog.text
