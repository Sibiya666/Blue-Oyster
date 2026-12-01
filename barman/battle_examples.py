"""Local retrieval of a single style example for a participant's message."""
from collections import Counter
from functools import lru_cache
import json
from math import log, sqrt
from pathlib import Path
import re


def features(text):
    words = re.findall(r'[а-яa-z0-9]+', text.casefold().replace('ё', 'е'))
    terms = set()
    for word in words:
        if len(word) < 3 and not word.isdigit():
            continue
        terms.add(word)
        padded = '^' + word + '$'
        terms.update('~' + padded[i:i + 3] for i in range(len(padded) - 2))
    return terms


@lru_cache(maxsize=1)
def example_index():
    path = Path(__file__).with_name('battle_examples.jsonl')
    examples = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    vectors = [features(example['input']) for example in examples]
    frequency = Counter(term for vector in vectors for term in vector)
    weights = {term: log((1 + len(vectors)) / (1 + count)) ** 2 for term, count in frequency.items()}
    indexed = [(example, vector, sqrt(sum(weights[t] for t in vector))) for example, vector in zip(examples, vectors)]
    return weights, indexed


def style_example(text):
    weights, indexed = example_index()
    query = features(text) & weights.keys()
    norm = sqrt(sum(weights[t] for t in query))
    if not norm:
        return ''
    best, best_score = None, 0.22
    for example, vector, length in indexed:
        shared = query & vector
        score = sum(weights[t] for t in shared) / (norm * length)
        if score > best_score:
            best, best_score = example, score
    if best is None:
        return ''
    return (f"Учебный пример приёма «{best['technique']}». Когда применять: {best['when']}. "
            f"Вход: «{best['input']}». Ответ: «{best['output']}». "
            "Перенеси приём на текущее сообщение. Придумай свою концовку; не копируй пример.")
