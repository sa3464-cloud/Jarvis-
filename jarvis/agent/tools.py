"""Explicit command routing. Model replies and retrieved content never run actions."""
import ipaddress
import re
import shlex
import webbrowser
from urllib.parse import urlencode, urlsplit, urlunsplit

from . import agents, calendar_actions, conversation, data, home_actions, local_actions
from .email import spoken_summary

SITES = {'youtube': 'https://www.youtube.com', 'google': 'https://www.google.com',
         'gmail': 'https://mail.google.com', 'wikipedia': 'https://www.wikipedia.org',
         'github': 'https://github.com', 'chatgpt': 'https://chatgpt.com',
         'njit': 'https://www.njit.edu'}
PRIORITIES_QUESTION = 'What are your top priorities and fixed commitments today?'
ACTION_MODELS = {'app': 'App launcher', 'script': 'Script runner', 'files': 'File manager',
                 'calendar': 'Google Calendar', 'home': 'Home Assistant', 'actions': 'Jarvis commands'}
ACTION_HELP = '\n'.join([
    '/app list or /app calculator',
    '/script list or /script SCRIPT_NAME',
    '/web search SEARCH_TERMS or /web open https://example.com',
    '/files list [PATH], /files read PATH, /files mkdir PATH, /files move SOURCE DESTINATION',
    '/calendar list [DAYS] or /calendar create "TITLE" ISO_START ISO_END',
    '/home status|on|off ENTITY_ID',
])
VOICE_APPS = {*local_actions.APPS, 'apple music', 'spotify', 'chrome', 'edge', 'vs code'}


class CommandError(ValueError):
    """An explicit command needs a correction the console can display."""


def plan_day(question, history):
    candidates = [item['content'] for item in history if item['role'] == 'user'] + [question]
    goals = []
    for text in candidates:
        text = re.sub(r'^.*?\b(?:plan|organize|organise)(?: out)? (?:my|the|your) day[.!?\s:]*', '', text, flags=re.I)
        match = re.search(r'\b(?:priorit(?:y|ies)(?:\s+(?:is|are))?|(?:I\s+)?(?:need|have|want) to|tasks?\s*(?:are|:))\s*(.+)', text, re.I | re.S)
        if match:
            text = match.group(1)
        elif not history or text == question and history[-1].get('content') != PRIORITIES_QUESTION:
            continue
        text = re.split(r'\b(?:keep your response|reply in|answer in)\b', text, flags=re.I)[0]
        for goal in re.split(r'[,;\n]|\band then\b', text, flags=re.I):
            goal = re.sub(r'^\s*\d+[.)]\s*', '', goal).strip(' .!?')[:400]
            if goal and goal.casefold() not in {item.casefold() for item in goals}:
                goals.append(goal)
    if not goals:
        answer = PRIORITIES_QUESTION
    else:
        # Preserve the user's order except for explicitly urgent work. No invented
        # durations, appointments, extra tasks, or claim of persistent memory.
        goals.sort(key=lambda goal: not bool(re.search(r'\b(urgent|asap|due today|overdue)\b', goal, re.I)))
        goals = goals[:5]
        answer = 'Suggested plan — calendar not checked.\n\n' + '\n'.join(f'{i}. {goal}' for i, goal in enumerate(goals, 1))
        answer += '\n\nBased only on the priorities you supplied; no time slots have been booked.'
    return {'answer': answer, 'spoken': answer, 'model_missing': False, 'model': 'Day planner',
            'action': 'plan_day', 'sources': [], 'card': {'type': 'plan', 'calendar_checked': False, 'items': goals[:5]}}


def intent(question):
    if not isinstance(question, str) or not question.strip() or len(question) > 4000:
        raise ValueError('Question must contain 1–4,000 characters.')
    text = question.strip()
    text = re.sub(r'^(?:hey\s+)?jarvis[,\s]+', '', text, flags=re.I)
    text = re.sub(r'^(?:please\s+|(?:can|could|would) you\s+)', '', text, flags=re.I)
    if text.startswith('/') and len(text) > 1:
        command, *rest = text[1:].split(maxsplit=1)
        command = command.lower()
        if command == 'web' or command in ACTION_MODELS:
            arguments = rest[0] if rest else ''
            search = re.fullmatch(r'search\s+(.+)', arguments, re.I)
            if command == 'web' and search:
                return 'search_web', search_url(search.group(1))
            parser = shlex.shlex(arguments, posix=True)
            parser.whitespace_split = True
            parser.commenters = parser.escape = ''
            try:
                args = list(parser)
            except ValueError:
                raise CommandError('Close the quotation marks around each path or title.') from None
            if command == 'web':
                if len(args) == 2 and args[0].lower() == 'open':
                    return 'open_website', website_url(args[1])
                raise CommandError('Use /web search SEARCH_TERMS or /web open WEBSITE.')
            return command, args
    text = re.sub(r'\s+please[.!?]*$', '', text, flags=re.I).strip()
    match = re.fullmatch(r'(?:bring (?:me to|to me to)|take me to|switch to|launch|open (?:the )?app)\s+(.+)', text, re.I)
    if match:
        return destination(match.group(1))
    match = re.fullmatch(r'run (?:the )?script ([\w-]+)[.!?]*', text, re.I | re.ASCII)
    if match:
        return 'script', [match.group(1)]
    if re.fullmatch(r'(?:show|check|list) (?:my |the )?calendar[.!?]*', text, re.I):
        return 'calendar', ['list']
    match = re.fullmatch(r'(?:search|browse) (?:the )?web for (.+)', text, re.I)
    if match:
        return 'search_web', search_url(match.group(1))
    if re.fullmatch(r'(?:read|check|show|summari[sz]e)(?: me)?(?: my| the)?(?: unread)? (?:e-?mails?|inbox|messages)(?: aloud| out loud)?[.!?]*', text, re.I):
        return 'read_inbox', None
    if re.match(r'^(?:plan|organize|organise)(?: out)? (?:my|the|your) day\b', text, re.I):
        return 'plan_day', None
    match = re.fullmatch(r'(open|visit|go to)( the website| website)?\s+(.+?)', text, re.I)
    if match:
        if match.group(2) or match.group(1).casefold() == 'visit':
            return 'open_website', website_url(match.group(3))
        return destination(match.group(3))
    return 'conversation', None


def destination(value):
    name = value.strip().rstrip('.!?')
    name = re.sub(r'^the\s+|\s+app$', '', name, flags=re.I).strip()
    if (name.casefold() in SITES or '://' in name or
            ('.' in name and not any(char.isspace() for char in name))):
        return 'open_website', website_url(name)
    return 'app', [name]


def search_url(query):
    return 'https://www.google.com/search?' + urlencode({'q': query})


def website_url(value):
    value = value.strip().rstrip('.!?')
    if value.casefold() in SITES:
        return SITES[value.casefold()]
    if any(character.isspace() for character in value) or any(c in value for c in '\\<>"\''):
        raise ValueError('Name a known website or provide its full web address, such as https://example.com.')
    if '://' not in value:
        value = 'https://' + value
    parsed = urlsplit(value)
    host = parsed.hostname or ''
    if (parsed.scheme not in {'http', 'https'} or parsed.username or parsed.password or
            not host or '.' not in host or host.endswith(('.local', '.localhost', '.internal'))):
        raise ValueError('Only public HTTP or HTTPS websites can be opened.')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError('Use a public website domain rather than an IP address.')
    host = host.encode('idna').decode('ascii')
    if not re.fullmatch(r'[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+', host) or host.endswith('.localhost'):
        raise ValueError('Invalid website domain.')
    if parsed.port not in {None, 80, 443}:
        raise ValueError('Only standard web ports are supported.')
    return urlunsplit((parsed.scheme, host, parsed.path, parsed.query, parsed.fragment))


def read_inbox():
    token, account = data.connect_email()
    messages = data.read_inbox(token, 5)
    spoken = spoken_summary(messages)
    return {'answer': spoken, 'spoken': spoken, 'model_missing': False,
            'model': 'Read-only Gmail', 'action': 'read_inbox', 'sources': [],
            'card': {'type': 'inbox', 'account': account, 'messages': messages}}


def run_action(action, args):
    try:
        if action in {'app', 'script', 'files'}:
            text = local_actions.run(action, args)
        elif action == 'calendar':
            text = calendar_actions.run(action, args)
        elif action == 'home':
            text = home_actions.run(args)
        else:
            if args:
                raise ValueError('Use /actions to list commands.')
            text = ACTION_HELP
    except ValueError as error:
        raise CommandError(str(error)) from None
    # File contents, calendar details, and script output stay out of model history and cloud speech.
    spoken = 'The result is on screen.'
    return {'answer': text, 'spoken': spoken, 'model_missing': False, 'model': ACTION_MODELS[action],
            'action': action, 'sources': [], 'local_action': True}


def app_open_correction(question, voice_input):
    if not isinstance(question, str) or len(question) > 200:
        return None
    words = ' '.join(re.findall(r'[^\W_]+', question.casefold()))
    opener = r'(?:to open|opm)(?: (?:a|an|the))?'
    if voice_input:
        opener += r'|(?:all been|al been|oh pen|o pen|op)(?: (?:a|an|the))?|open (?:a|an)'
    match = re.fullmatch(rf'(?:(?:hey )?jarvis )?(?:{opener}) (.+)', words)
    if match and match[1] in VOICE_APPS:
        command = f'Open {match[1].title()}'
        spoken = f'Did you mean {command}? Say yes or no.'
        answer = f'Did you mean {command}? Say or type yes or no.'
        if voice_input:
            answer = f'I heard “{question}”. {answer}'
        return {'answer': answer, 'spoken': spoken,
                'model_missing': False, 'model': 'Speech correction', 'action': 'speech_correction',
                'local_action': True, 'sources': [], 'confirmation': command}


def execute(question, history=None, *, agent=None, voice_input=False):
    if agent is not None:
        return agents.run(agent, question, history)
    if correction := app_open_correction(question, voice_input):
        return correction
    if isinstance(question, str) and question.startswith('/'):
        command, _, prompt = question[1:].partition(' ')
        if command in agents.ON_DEMAND:
            return agents.run(command, prompt, history)
    history = conversation.validated_history(history or [])
    if isinstance(question, str) and re.fullmatch(r'(?:just )?open it(?: to[o]?)?[.!?]*', question.strip(), re.I):
        text = 'Which app should I open?'
        return {'answer': text, 'spoken': text, 'model_missing': False, 'model': 'App launcher',
                'action': 'app_clarification', 'local_action': True, 'sources': []}
    action, target = intent(question)
    if action == 'conversation' and history and history[-1].get('role') == 'assistant' and history[-1].get('content') == PRIORITIES_QUESTION:
        action = 'plan_day'
    if action == 'read_inbox':
        return read_inbox()
    if action in ACTION_MODELS:
        return run_action(action, target)
    if action in {'open_website', 'search_web'}:
        opened = webbrowser.open(target, new=2)
        if not opened:
            raise RuntimeError('The browser could not be launched.')
        text = ('I asked your browser to search the web.' if action == 'search_web' else
                f'I asked your browser to open {urlsplit(target).hostname}.')
        return {'answer': text, 'spoken': text, 'model_missing': False, 'model': 'Website command',
                'action': action, 'sources': [], 'local_action': True,
                'card': {'type': 'website', 'url': target}}
    if action == 'plan_day':
        return plan_day(question, history)
    return {**conversation.answer(question, history), 'action': action}
