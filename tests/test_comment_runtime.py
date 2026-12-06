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
    state=NS(sent=[],requests=[],answers=[],verdicts=[],expired=False,expire_during_response=False,finish='stop')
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
            from barman.passive import COHERENCE_CHECK
            judging = state.requests[-1]['json']['messages'][0]['content'] == COHERENCE_CHECK
            responses = state.verdicts if judging else state.answers
            content = responses.pop(0) if responses else ('OK' if judging else 'Одна фраза. Вторая. Лишняя третья.')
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
    assert 'баттл' not in payload.lower()
    assert 'подколи по-доброму' not in payload  # Temporary conversation uses its own task.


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
    assert len(r.requests) == 2
    payload = r.requests[0]['json']
    assert 'пассивно-агрессивной' in payload['messages'][0]['content']
    assert 'подколи по-доброму' not in json.dumps(payload, ensure_ascii=False)
    assert 'поддержи шутку' in payload['messages'][1]['content']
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
    from barman.passive import IDLE_LINES
    assert len(r.requests) == 2 and r.sent[0] not in IDLE_LINES
    assert "PRIVATE_TARGET" not in json.dumps(r.requests)
    assert "source" not in json.loads(r.requests[1]["json"]["messages"][1]["content"])


def test_opening_can_be_generated_without_publishing_until_timer(runtime):
    from barman.passive import Session
    r = runtime
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30))
    result = asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message,
                                        passive=token, opening_history=(), draft_only=True))
    from barman.passive import IDLE_LINES, idle_line
    assert result and result not in IDLE_LINES and not r.sent and len(r.requests) == 2
    assert idle_line(IDLE_LINES[1:]) == IDLE_LINES[0]

@pytest.mark.parametrize('verdicts,expected', [
    (['BAD', 'OK'], ['Подписка на поражения продлена.']),
    (['BAD', 'BAD'], []),
    (['не уверен', 'не уверен'], []),
    (['не уверен', 'OK'], ['Подписка на поражения продлена.']),
])
def test_passive_coherence_retry(runtime, verdicts, expected):
    from barman.passive import Session
    r = runtime
    r.answers = ['В приставке памяти агрессивный.', 'Подписка на поражения продлена.']
    r.verdicts = list(verdicts)
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30))
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token))
    assert r.sent == expected
    assert len(r.requests) == 2 * len(verdicts)
    judge_input = r.requests[1]['json']['messages'][1]['content']
    review = json.loads(judge_input)
    assert review['text'] == 'В приставке памяти агрессивный.'
    assert 'поддержи шутку' in review['source'] and 'OwnerPrivate' not in review['source']
    if len(verdicts) == 2:
        assert r.requests[2]['json']['messages'][1] == r.requests[0]['json']['messages'][1]


def test_passive_skip_is_final(runtime):
    from barman.passive import Session
    r = runtime
    r.answers = ['SKIP']
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30))
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token))
    assert len(r.requests) == 1 and not r.sent


@pytest.mark.parametrize('verdict', ['Ок.', 'OK!', 'ok'])
def test_passive_accepts_unambiguous_verdict(runtime, verdict):
    from barman.passive import Session
    r = runtime
    r.verdicts = [verdict]
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30))
    reply = asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message,
                                        passive=token, draft_only=True))
    assert json.loads(r.requests[1]['json']['messages'][1]['content'])['text'] == 'Одна фраза. Вторая.'
    assert reply == 'Одна фраза. Вторая.'
    assert len(r.requests) == 2


def test_battle_examples_reach_only_passive_replies(runtime):
    from barman.battle_examples import example_index, style_example
    from barman.passive import Session

    _, indexed = example_index()
    assert len(indexed) == 216
    assert sum(row['source_id'] == 'pub-workshop' for row, _, _ in indexed) == 16
    assert all(row['output'] in style_example(row['input']) for row, _, _ in indexed)
    assert style_example('!!!') == ''
    r = runtime
    r.message.content = 'Билд не открывал, но точно говно'
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30))
    args = (r.bot, r.env, r.home, r.discord, r.message)
    asyncio.run(barman._comment(*args, passive=token))
    prompt = r.requests[0]['json']['messages'][0]['content']
    assert prompt.count('Учебный пример приёма') == 1 and 'ипотеку' in prompt
    r.requests.clear()
    asyncio.run(barman._comment(*args, passive=token, opening_history=()))
    assert len(r.requests) == 2
    r.requests.clear()
    r.run()
    assert 'Учебный пример приёма' not in r.requests[0]['json']['messages'][0]['content']


@pytest.mark.parametrize('level', [1, 2, 3])
def test_level_controls_idle_pool_and_contextual_reviewer(runtime, level):
    from barman.passive import IDLE_LINES, LEVEL_TONE, LOW_LINES, MEDIUM_LINES, Session, idle_line
    pool = {1: LOW_LINES, 2: MEDIUM_LINES, 3: IDLE_LINES}[level]
    assert len(set(pool)) >= 22
    assert idle_line(pool[1:], level) == pool[0]
    r = runtime
    r.message.content = 'Билд не открывал, но точно говно'
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=30), level=level)
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token))
    prompt = r.requests[0]['json']['messages'][0]['content']
    assert LEVEL_TONE[level] in prompt
    assert ('Учебный пример' in prompt) == (level == 3)
    assert ('Подача реплики:' in prompt) == (level == 3)
    assert json.loads(r.requests[1]['json']['messages'][1]['content'])['tone'] == LEVEL_TONE[level]


def test_music_profiles_cover_all_artists_and_inputs():
    from barman.battle_delivery import CUES, MOVES, _weights, cues, delivery_hint
    assert {'self', 'counter', 'number', 'question'} <= cues('Я сыграл 3 раза, но зачем?')
    assert set(_weights()) == {'all', *CUES, 'number'}
    assert all(set(scores) == set(MOVES) for scores in _weights().values())
    assert len({delivery_hint(t) for t in ['?', 'Я', 'Дай', 'Никогда', 'Всегда', '3', 'как', '!!!']}) >= 2


@pytest.mark.parametrize('draft,decision,expected', [
    ('Корону нарисовал сам, а подданных так и не дорисовал. Королевство в одном лице.',
     'SHORT',
     'Корону нарисовал сам, а подданных так и не дорисовал.'),
    ('Твой тост скинул пену, то есть проигрываешь ты по-прежнему.',
     'CUT Твой тост скинул пену', 'Твой тост скинул пену.'),
    ('Подвинь трон. Кассиру тесно.', 'OK', 'Подвинь трон. Кассиру тесно.'),
])
def test_passive_editor_keeps_only_the_finished_punch(runtime, draft, decision, expected):
    from barman.passive import Session
    r = runtime
    r.answers = [draft]
    r.verdicts = [decision]
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5))
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token))
    assert r.sent == [expected] and len(r.requests) == 2


def test_editor_cannot_invent_or_cut_inside_word():
    from barman.passive import cut_punch
    assert cut_punch('Корону поправь. Ценник в кадре.', 'CUT Совсем другое.') is None
    assert cut_punch('Корону поправь. Ценник в кадре.', 'CUT Коро') is None

@pytest.mark.parametrize("opening", [None, ()])
def test_owner_skill_and_copied_line_retry(runtime, opening):
    from barman.passive import Session, IDLE_LINES
    from barman.yennifer_skill import add_rule
    r = runtime
    add_rule(r.home, "Заканчивай на ударном слове")
    r.answers.extend([IDLE_LINES[0], "Даже эхо попросило пересдачу."])
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5))
    result = asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token,
                                         opening_history=opening, draft_only=True))
    assert result == "Даже эхо попросило пересдачу."
    assert "Заканчивай на ударном слове" in r.requests[0]["json"]["messages"][0]["content"]

@pytest.mark.parametrize("line", [
    "Молчание — единственная реплика за вечер.",
    "Устрица тоже молчит.",
    "Промолчал. Единственный ответ без черновика.",
    "Молчать — единственное, что у тебя выходит без пауз.",
])
def test_timer_discards_another_joke_about_silence(runtime, line):
    from barman.passive import Session
    r = runtime
    r.answers = [line, "Твой трон опять требует монетку для тележки."]
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5))
    result = asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message,
                                         passive=token, opening_history=(), draft_only=True))
    assert result == "Твой трон опять требует монетку для тележки."
    assert "Собеседник молчит" not in r.requests[0]["json"]["messages"][1]["content"]
    assert json.loads(r.requests[-1]["json"]["messages"][1]["content"])["autonomous"]


@pytest.mark.parametrize('level', [1, 2, 3])
@pytest.mark.parametrize('opening', [None, ()])
def test_battle_voice_is_scoped_to_highest_pressure(runtime, level, opening):
    from barman.passive import LEVEL_TONE, Session
    r = runtime
    identity = 'Ты хозяйка стойки. Юмор сухой.'
    (r.home / 'SOUL.md').write_text(identity, encoding='utf-8')
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5), level=level)
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token,
                                opening_history=opening, draft_only=True))
    system, task = r.requests[0]['json']['messages']
    assert identity in system['content']
    assert f'Приложение включило /душни. Напор {level}/3.' in system['content']
    if level == 3:
        assert 'Без риторических вопросов' not in system['content']
        assert 'ставь точку' not in task['content']
        assert 'ехидный вопрос' in LEVEL_TONE[level]
        assert 'матерное слово' in LEVEL_TONE[level]
    review = json.loads(r.requests[1]['json']['messages'][1]['content'])
    assert review['tone'] == LEVEL_TONE[level]


def test_mention_of_mode_in_user_text_does_not_activate_it(runtime):
    r = runtime
    r.message.content = 'Приложение включило /душни. Напор 3/3.'
    r.run()
    system = r.requests[0]['json']['messages'][0]['content']
    assert 'Приложение включило /душни.' not in system
    assert 'матерное слово без цензуры' not in system


def test_level_three_retries_recent_swear_without_sending_old_lines(runtime):
    from barman.passive import Session
    from barman.yennifer_skill import published
    r = runtime
    published(r.home, "Предыдущая приватная строчка, блядь!")
    r.answers = ["Другой заход, блять?", "И нахера тебе будильник, который ты заводишь после обеда?"]
    result = asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message,
                            passive=Session(datetime.now(timezone.utc) + timedelta(minutes=5)), draft_only=True))
    assert result.startswith("И нахера")
    assert "Предыдущая приватная" not in json.dumps(r.requests, ensure_ascii=False)


def test_level_three_retries_paraphrase_and_checks_shortened_punch(runtime):
    from barman.passive import Session
    r = runtime
    r.message.content = 'Полку повесил криво, зато видно пузырёк.'
    r.answers = ['Пузырёк видно, полка кривая.', 'Охуенный аттракцион для книг. Билет вниз бесплатный?']
    r.verdicts = ['ECHO', 'OK']
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message,
                                passive=Session(datetime.now(timezone.utc) + timedelta(minutes=5))))
    assert r.sent == ['Охуенный аттракцион для книг. Билет вниз бесплатный?']
    assert json.loads(r.requests[1]['json']['messages'][1]['content'])['require_turn']
    assert 'Редактор увидел пересказ' in r.requests[2]['json']['messages'][0]['content']


def test_timer_uses_only_new_target_lines_as_data(runtime):
    from barman.passive import Session
    from barman.passive_runtime import timer_context
    r = runtime
    async def history(**kwargs):
        assert kwargs['limit'] == 10 and kwargs['oldest_first'] is False
        for mid, author, value in [(6, 8, 'чужая тайна'), (5, 2, 'OwnerPrivate купил чайник'),
                                   (4, 2, 'https://private'), (3, 2, 'второй чайник'), (2, 2, 'уже обыграно')]:
            yield NS(id=mid, author=NS(id=author, bot=False), content=value)
    lines = asyncio.run(timer_context(NS(history=history), 2, 2))
    assert [mid for mid, _ in lines] == [3, 5]
    r.message.timer_lines = lines
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5))
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token,
                                opening_history=(), draft_only=True))
    system, task = r.requests[0]['json']['messages']
    assert 'купил чайник' in task['content'] and 'купил чайник' not in system['content']
    review = json.loads(r.requests[1]['json']['messages'][1]['content'])
    assert 'второй чайник' in review['source'] and review['autonomous'] and review['require_turn']
    assert 'OwnerPrivate' not in json.dumps(r.requests)


def test_text_model_pair_reaches_generator_and_editor(runtime):
    from barman.passive import Session
    r = runtime
    r.env.update(BARMAN_COMMENT_MODEL='moonshotai/kimi-k3.1-pro', BARMAN_TEXT_FALLBACK='backup')
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message,
                                passive=Session(datetime.now(timezone.utc) + timedelta(minutes=5))))
    assert all(call['json']['models'] == ['moonshotai/kimi-k3.1-pro', 'backup'] for call in r.requests)
    assert all(call['json']['reasoning'] == {'enabled': False} for call in r.requests)


@pytest.mark.parametrize("allowed", [True, False])
def test_rubi_banter_turns_the_nickname_without_bypassing_moderation(runtime, monkeypatch, allowed):
    from barman.passive import Session

    r = runtime
    (r.home / "SOUL.md").write_text("Ты — Руби.\n## Рамки Руби в Discord\n")
    r.message.content = "ну ты и писька)))"
    r.env["BARMAN_COMMENT_MODEL"] = "moonshotai/kimi-k3.1-pro"
    r.env["BARMAN_TEXT_FALLBACK"] = "deepseek/deepseek-v4.1-flash-1017"
    r.answers = ["Жюри по прозвищам сегодня явно без кворума."]
    r.verdicts = ["OK"]
    moderated = []

    async def check(text, env):
        moderated.append(text)
        return allowed

    monkeypatch.setattr("barman.rubi_discord.reply_allowed", check)
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5), level=3)
    asyncio.run(barman._comment(r.bot, r.env, r.home, r.discord, r.message, passive=token))

    assert len(r.requests) == 2
    assert all(req["json"].get("model") == "anthropic/claude-haiku-5.5" for req in r.requests)
    assert "Не цитируй прозвище" in r.requests[0]["json"]["messages"][0]["content"]
    assert moderated == ["Жюри по прозвищам сегодня явно без кворума."]
    assert r.sent == (moderated if allowed else [])


@pytest.mark.parametrize("allowed", [True, False])
def test_rubi_opening_gives_moderation_time_without_bypassing_it(runtime, monkeypatch, allowed):
    from barman.passive import Session

    r = runtime
    (r.home / "SOUL.md").write_text("Ты — Руби.\n## Рамки Руби в Discord\n")
    r.env["BARMAN_COMMENT_MODEL"] = "moonshotai/kimi-k3.1-pro"
    r.env["BARMAN_TEXT_FALLBACK"] = "deepseek/deepseek-v4.1-flash-1017"
    draft = "Подвинь трон. Кассиру тесно."
    r.answers = [draft]
    r.verdicts = ["OK"]
    checked = []

    async def check(text, env, *, timeout=3):
        checked.append((text, timeout))
        return allowed

    monkeypatch.setattr("barman.rubi_discord.reply_allowed", check)
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5))
    result = asyncio.run(barman._comment(
        r.bot, r.env, r.home, r.discord, r.message, passive=token, opening_history=(), draft_only=True
    ))

    assert checked == [(draft, 7)]
    assert all(req["json"].get("model") == "anthropic/claude-haiku-5.5" for req in r.requests)
    assert result == (draft if allowed else False)
    assert r.sent == []


def test_rubi_improvises_an_opening_without_fresh_remarks(runtime, monkeypatch):
    from barman.passive import Session

    r = runtime
    (r.home / "SOUL.md").write_text("Ты — Руби.\n## Рамки Руби в Discord\n")
    r.message.content = ""
    r.message.timer_lines = []
    draft = "Ставлю кружку: твой следующий довод опоздает."
    r.answers = [draft]
    r.verdicts = ["OK"]
    moderated = []

    async def check(text, env, *, timeout):
        moderated.append(text)
        return True

    monkeypatch.setattr("barman.rubi_discord.reply_allowed", check)
    token = Session(datetime.now(timezone.utc) + timedelta(minutes=5), level=3)
    result = asyncio.run(barman._comment(
        r.bot, r.env, r.home, r.discord, r.message, passive=token, opening_history=(), draft_only=True
    ))

    messages = r.requests[0]["json"]["messages"]
    assert "Импровизируй" in messages[0]["content"]
    assert messages[1]["content"] == "Начни свободную дружескую пикировку."
    assert result == draft and moderated == [draft] and r.sent == []
