from pathlib import Path

import pytest

from barman.identity import SELF_REFERENCE_RULE


@pytest.mark.parametrize('name',['angmar','drakonia','fidel','malfoy','sibiya'])
def test_every_persona_uses_feminine_self_reference(name):
    text=Path('persona',f'SOUL.{name}.md').read_text()
    assert SELF_REFERENCE_RULE in text
    assert 'Говоришь о себе в мужском роде' not in text


def test_core_chat_and_comment_prompts_keep_the_gender_invariant():
    from barman.chat import RULES
    from barman.comments import build_messages
    assert SELF_REFERENCE_RULE in RULES
    messages=build_messages('Test persona','Собеседник','Привет',[])
    assert SELF_REFERENCE_RULE in messages[0]['content']


def test_role_management_statuses_use_feminine_self_reference():
    from barman.reaction_roles import UNBIND_DONE, bind_done_text
    assert 'Отвязала' in UNBIND_DONE
    assert 'Привязала' in bind_done_text('<@&1>',seeded=True)
    assert 'не смогла' in bind_done_text('<@&1>',seeded=False)
