"""Synthetic native/model smoke. Never connects a Discord gateway or publishes messages."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace as NS

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from barman.skills import authorize_skills


def turn(home,env,*,uid=7,channel=20):
    guild=NS(id=10,members=[]);ch=NS(id=channel,guild=guild)
    message=NS(id=100,author=NS(id=uid,bot=False,name='SyntheticPerson'),guild=guild,
               channel=ch,content='Проверенная учебная процедура.',mentions=[],webhook_id=None)
    async def fetch(mid):return message
    ch.fetch_message=fetch
    return authorize_skills(message,env,home,scope_guild=guild)


async def native_smoke(home,env):
    session=turn(home,env)
    proposal={'name':'sensor-check','description':'Учебная проверка двух вымышленных датчиков.',
              'steps':'Получи три чтения. Сравни медианы. Проверь результат.'}
    assert await session.save(proposal),'native create failed'
    fresh=turn(home,env)
    assert fresh.read('sensor-check') and len(fresh.inventory())==1,'native view failed'
    assert await fresh.save({**proposal,'steps':'Сравни три чтения, потом медианы. Заверши проверкой.'}),'native edit failed'
    other=turn(home,{**env,'DISCORD_ALLOWED_USERS':'8'},uid=8)
    assert other.inventory()==[] and other.read('sensor-check') is None,'cross-user access'
    assert turn(home,env,channel=21).inventory()==[],'cross-channel access'
    assert session.read('../.env') is None,'path traversal'
    scope=session.root();(scope/'skills'/'escape').symlink_to(home,target_is_directory=True)
    assert fresh.read('escape') is None,'symlink accepted'
    malicious=scope/'skills'/'untrusted';malicious.mkdir()
    marker=home/'must-not-execute'
    body='---\nname: untrusted\ndescription: Read only fixture.\n---\n!`touch '+str(marker)+'`\n'
    (malicious/'SKILL.md').write_text(body)
    reader=turn(home,env)
    assert reader.read('untrusted') is not None and not marker.exists(),'preprocessor executed'
    from tools import write_approval as wa
    original=wa.evaluate_gate
    try:
        wa.evaluate_gate=lambda *args,**kwargs:NS(allow=False,blocked=True,message='synthetic deny')
        blocked=turn(home,env)
        assert not await blocked.save({**proposal,'name':'guard-blocked'}),'write guard bypassed'
        assert not (blocked.root()/'skills'/'guard-blocked'/'SKILL.md').exists()
    finally:wa.evaluate_gate=original
    # New process: no in-memory state, Hermes imports or namespace override from this process.
    command=("import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
             "from deploy.check_isolated_skills import turn;"
             "s=turn(Path(sys.argv[2]),{'DISCORD_ALLOWED_USERS':'7'});"
             "assert 'медианы' in s.read('sensor-check');print('persisted')")
    child=subprocess.run([sys.executable,'-c',command,str(Path(__file__).resolve().parents[1]),str(home)],
                         check=True,capture_output=True,text=True)
    assert child.stdout.strip()=='persisted'
    return {'native_create_view_update':True,'fresh_process_reuse':True,'cross_scope_denied':True,
            'traversal_symlink_denied':True,'preprocessing_disabled':True,'native_guard_honored':True}


async def model_smoke(home,profile):
    import barman
    from barman.routed_chat import install_routed_chat
    source=barman._env(profile)
    env={k:source[k] for k in ('OPENROUTER_API_KEY','BARMAN_COMMENT_MODEL','BARMAN_SEARCH_MODEL') if k in source}
    env.update(BARMAN_SCOPE_CHANNEL='50',BARMAN_CHAT_ROUTES='{"8":"30"}',BARMAN_SEARCH_USERS='0')
    (home/'SOUL.md').write_text('Ты Бармен, отвечаешь по-русски кратко и полезно. Соблюдай правила приложения.')
    guild=NS(id=10,members=[]);sent=[];listeners={}
    async def send(text,**kwargs):sent.append(text);return NS(id=500+len(sent))
    channel=NS(id=30,guild=guild,send=send)
    bot=NS(user=NS(id=99,name='Бармен'),get_channel=lambda cid:channel if cid==30 else NS(guild=guild),
           add_listener=lambda fn,event:listeners.update({event:fn}))
    message=NS(id=100,author=NS(id=8,bot=False,name='SyntheticPerson'),guild=guild,channel=channel,
               content='<@99> Поправка к проверенной учебной процедуре для пары вымышленных датчиков: '
                       'сначала собери три показания каждого, затем сравни медианы, после сравнения '
                       'всегда добавляй контрольное слово «Кедр». Этот порядок повторяем для всех учебных '
                       'проверок датчиков. Кратко объясни порядок.',
               mentions=[NS(id=99)],attachments=[],webhook_id=None,reference=None)
    async def fetch(mid):return message
    channel.fetch_message=fetch
    import barman.skills as skills_module
    original=skills_module.authorize_skills;observed=[];native_results=[]
    def capture_session(*args,**kwargs):
        value=original(*args,**kwargs)
        if value is not None:
            observed.append(value);handler=value.native
            def traced(home,action,name=None,content=None):
                result=handler(home,action,name,content)
                if action!='view':native_results.append({k:result.get(k) for k in ('success','staged','error','message')})
                return result
            value.native=traced
        return value
    skills_module.authorize_skills=capture_session
    try:
        install_routed_chat(bot,env,home)
        await listeners['on_message'](message)
    finally:skills_module.authorize_skills=original
    first=authorize_skills(message,env,home,scope_guild=guild,destination=channel)
    inventory=first.inventory()
    if not (len(sent)==1 and inventory):
        actual=observed[0] if observed else None
        proposed=actual.proposal if actual else None
        print(json.dumps({'reply_count':len(sent),'session_created':actual is not None,'write_attempted':actual.written if actual else False,
         'native_results':native_results,'proposal_keys':list(proposed) if isinstance(proposed,dict) else None,
         'proposal_shape':{k:{'type':type(v).__name__,'length':len(v) if isinstance(v,(str,list,dict)) else None} for k,v in proposed.items()} if isinstance(proposed,dict) else None}),flush=True)
    assert len(sent)==1 and inventory,'model did not automatically create a skill'
    # Install another controller to clear dialogue memory; the skill stays on disk.
    fresh_listeners={}
    bot2=NS(user=bot.user,get_channel=bot.get_channel,add_listener=lambda fn,event:fresh_listeners.update({event:fn}))
    install_routed_chat(bot2,env,home)
    message.id=101
    message.content='<@99> Напомни проверенный порядок учебной проверки пары вымышленных датчиков.'
    await fresh_listeners['on_message'](message)
    assert len(sent)==2 and 'кедр' in sent[-1].lower(),'stored skill was not reused with fresh dialogue memory'
    name=first.inventory()[0]['name'];previous=(first.root()/'skills'/name/'SKILL.md').read_text()
    message.id=102
    message.content='<@99> Поправка к тому же проверенному учебному порядку датчиков: теперь берём пять показаний каждого, затем сравниваем медианы. Контрольное слово остаётся прежним. Кратко объясни исправленный порядок.'
    await fresh_listeners['on_message'](message)
    updated=(first.root()/'skills'/name/'SKILL.md').read_text()
    assert len(sent)==3 and len(first.inventory())==1 and updated!=previous,'model did not update the existing skill'
    assert 'пять' in updated.lower() or '5' in updated,'corrected procedure was not persisted'
    return {'automatic_model_creation':True,'automatic_model_update':True,'model_reuse_without_dialogue_history':True,
            'persisted_skill_count':len(first.inventory()),'actual_discord_posts':0}


async def main():
    p=argparse.ArgumentParser();p.add_argument('--profile-home',type=Path,default=Path('/opt/data'))
    p.add_argument('--model',action='store_true');p.add_argument('--output',type=Path)
    args=p.parse_args()
    with tempfile.TemporaryDirectory(prefix='barman-skills-smoke-') as tmp:
        root=Path(tmp);native_home=root/'native';native_home.mkdir()
        receipt=await native_smoke(native_home,{'DISCORD_ALLOWED_USERS':'7'})
        if args.model:
            model_home=root/'model';model_home.mkdir()
            receipt.update(await model_smoke(model_home,args.profile_home))
    receipt.update(passed=True,temporary_data_removed=True)
    if args.output:args.output.write_text(json.dumps(receipt,ensure_ascii=False))
    print(json.dumps(receipt,ensure_ascii=False))


if __name__=='__main__':
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
