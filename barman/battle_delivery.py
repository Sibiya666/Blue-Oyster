"""Choose a line-to-line rhetorical move using the fitted lyric corpus."""
from functools import lru_cache
import json
import random
from pathlib import Path
import re


MOVES = {
    'answer': 'Ответь на вопрос буквально, затем покажи, чем этот ответ неудобен автору. Если вопроса нет, обыграй подразумеваемый.',
    'pivot': 'На миг согласись с одной деталью и поверни её против исходного тезиса. Оставь самое неудобное слово в конце.',
    'image': 'Вытащи из реплики один предмет и помести его в смешную, но понятную сцену. Одного образа достаточно.',
    'echo': 'Подхвати одно слово собеседника и верни его во втором значении. Новая фраза должна поменять смысл первой.',
    'cut': 'Начни как серьёзный ответ, оборви разгон и дай короткую концовку, которую можно выкрикнуть на одном дыхании.',
}

CUES = {
    'self': {'я', 'мое', 'моя', 'мой', 'сам', 'меня', 'мне', 'i', 'my', 'mine', 'myself', 'me'},
    'address': {'ты', 'вы', 'твой', 'твоя', 'твое', 'тебя', 'тебе', 'your', 'yours', 'you'},
    'neg': {'не', 'нет', 'никогда', 'никто', 'no', 'never', 'not', 'nobody'},
    'absolute': {'все', 'всегда', 'каждый', 'every', 'all', 'always', 'everyone'},
    'compare': {'как', 'будто', 'словно', 'like', 'than'},
    'command': {'дай', 'давай', 'держи', 'смотри', 'слушай', 'look', 'give', 'listen', 'come', 'get'},
    'counter': {'зато', 'но', 'хотя', 'but', 'yet', 'though'},
    'question': {'кто', 'зачем', 'сколько', 'почему', 'когда', 'who', 'why', 'when', 'how'},
}


def cues(text):
    words = set(re.findall(r'[a-zа-я0-9]+', text.casefold().replace('ё', 'е')))
    active = {cue for cue, vocabulary in CUES.items() if words & vocabulary}
    if '?' in text:
        active.add('question')
    if re.search(r'\d', text):
        active.add('number')
    return active


@lru_cache(maxsize=1)
def _weights():
    return json.loads(Path(__file__).with_name('battle_delivery.json').read_text(encoding='utf-8'))['weights']


def delivery_hint(text):
    weights = _weights()
    active = sorted(cues(text)) or ['all']
    scores = {move: sum(weights[cue][move] for cue in active) for move in MOVES}
    move = max(scores, key=scores.get)
    return 'Подача реплики: ' + MOVES[move]

def choose_idle_move(moves):
    available = sorted(moves)
    prior = _weights()['all']
    return random.choices(available, weights=[prior[move] for move in available], k=1)[0]
