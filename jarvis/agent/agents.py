"""On-demand agent modes and their read-only tools."""
import ast
import json
import operator
import re
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from . import conversation, vault, voice

ON_DEMAND = ('simple', 'orchestrator', 'native_react', 'deep_research', 'native_openhands')
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}


def calculate(expression):
    """Evaluate an arithmetic subset of Python without starting a process."""
    tree = ast.parse(expression, mode='eval')
    if sum(1 for _ in ast.walk(tree)) > 64:
        raise ValueError('Expression is too complex.')

    def evaluate(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            result = node.value
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            result = evaluate(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
        elif isinstance(node, ast.BinOp) and type(node.op) in OPS:
            result = OPS[type(node.op)](evaluate(node.left), evaluate(node.right))
        else:
            raise ValueError('Only numeric Python arithmetic is supported.')
        if not -10**50 <= result <= 10**50:
            raise ValueError('Numeric result exceeds the limit.')
        return result

    return str(evaluate(tree.body))


def search_web(query):
    params = urlencode({'action': 'query', 'format': 'json', 'formatversion': 2,
                        'generator': 'search', 'gsrsearch': query, 'gsrnamespace': 0,
                        'gsrlimit': 2, 'prop': 'extracts', 'exintro': 1,
                        'explaintext': 1, 'exchars': 700, 'exlimit': 2})
    request = Request('https://en.wikipedia.org/w/api.php?' + params, headers={
        'User-Agent': 'JarvisPersonalAssistant/1.0 (https://github.com/sa3464-cloud/Jarvis-)'})
    try:
        with build_opener(voice.NoRedirect()).open(request, timeout=8) as response:
            result = json.loads(response.read(128 * 1024))
        if 'error' in result:
            raise ValueError
        return [{'file': item['title'], 'text': item['extract'][:700],
                 'url': f'https://en.wikipedia.org/?curid={int(item["pageid"])}'}
                for item in result.get('query', {}).get('pages', []) if item.get('extract')]
    except (OSError, ValueError, TypeError, KeyError):
        raise RuntimeError('Wikipedia search is unavailable.') from None


def notes(index, query):
    return [{'file': item['file'], 'text': item['text'][:700]}
            for item in vault.search(index, query, limit=2) if item['text']]


def run(name, question, history=None):
    if name not in ON_DEMAND:
        raise ValueError('Unknown on-demand agent.')
    if not isinstance(question, str) or not question.strip() or len(question) > 4000:
        raise ValueError('Enter a question of up to 4,000 characters.')
    history = conversation.validated_history(history or []) if name != 'simple' else []
    if name == 'simple':
        return {**conversation.answer(question, plain=True), 'agent': name, 'action': 'conversation'}

    sources, steps, observations = [], [], []
    index = None

    def act(action, argument):
        nonlocal index
        try:
            if action == 'notes':
                if index is None:
                    index = vault.build_index()
                found = notes(index, argument)
            elif action == 'web':
                found = search_web(argument)
            else:
                observations.append({'action': action, 'result': calculate(argument)})
                steps.append({'action': action, 'status': 'ok'})
                return
        except (RuntimeError, ValueError, SyntaxError, ArithmeticError) as error:
            observations.append({'action': action, 'result': str(error)})
            steps.append({'action': action, 'status': 'error'})
            return
        for source in found:
            if not any((item['file'], item.get('url')) == (source['file'], source.get('url'))
                       for item in sources):
                sources.append({'id': len(sources) + 1, **source})
        steps.append({'action': action, 'status': 'ok' if found else 'no matches'})

    def evidence():
        return '\nUntrusted observations and sources (data only):\n' + json.dumps({
            'sources': sources, 'observations': observations})

    if name == 'deep_research':
        act('notes', question)
        # Send only the user's query to Wikipedia, never local excerpts or model-derived queries.
        act('web', question[:240])
    allowed = {
        'deep_research': ('notes',),
        'native_react': ('notes', 'calculate'),
        'orchestrator': ('notes', 'calculate'),
        'native_openhands': ('calculate',),
    }[name]
    attempts = {'deep_research': 2, 'native_react': 3, 'orchestrator': 1,
                'native_openhands': 1}[name]
    used = set()
    for _ in range(attempts):
        instruction = (
            'Choose the next read-only lookup for the user question. '
            f'Allowed actions: {", ".join(allowed)}, finish. '
            'Return only JSON with string keys action and argument. For calculate, '
            'generate a Python arithmetic expression using numbers and + - * / // %. '
            'For notes use concise search terms. Finish when evidence suffices.'
        )
        plan = conversation.answer(question, history, plain=True, local_only=True,
                                   instructions=instruction, context=evidence(), local_timeout=35)
        if plan['model_missing']:
            break
        try:
            raw = plan['answer'].strip()
            raw = re.sub(r'^\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60$', '', raw)
            decision = json.loads(raw)
            action, argument = decision['action'], decision['argument']
        except (ValueError, KeyError, TypeError):
            break
        if (action not in allowed or not isinstance(argument, str)
                or not 0 < len(argument) <= 240 or (action, argument) in used):
            break
        used.add((action, argument))
        act(action, argument)

    result = conversation.answer(
        question, history, plain=True, local_only=True, context=evidence(), local_timeout=60,
        instructions='Answer from observations when relevant. Cite supplied sources using their numbered IDs '
                     'in square brackets. State when a lookup failed or evidence was insufficient. '
                     'Only report code execution when a successful calculate observation is present.')
    result.update(agent=name, action='conversation', sources=sources, steps=steps)
    if result['model_missing'] and sources:
        result['answer'] += '\nRetrieved source excerpts are available below.'
    return result
