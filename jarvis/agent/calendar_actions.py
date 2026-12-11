"""Explicit commands for the verified account's primary Google Calendar."""

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from . import data

EVENTS_URL = 'https://www.googleapis.com/calendar/v3/calendars/primary/events'
USERINFO_URL = 'https://openidconnect.googleapis.com/v1/userinfo'
EMAIL_SCOPE = 'https://www.googleapis.com/auth/userinfo.email'
LIST_SCOPE = 'https://www.googleapis.com/auth/calendar.events.owned.readonly'
CREATE_SCOPE = 'https://www.googleapis.com/auth/calendar.events.owned'
TIMESTAMP = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})')
USAGE = 'Use /calendar list [1–31 days] or /calendar create "Title" START END.'


def _calendar_token(scope, access):
    token = data.connect_google(('openid', EMAIL_SCOPE, scope), service='Google Calendar',
                                access=access, timeout=150)
    identity = data._google_json(USERINFO_URL, token=token)
    email = identity.get('email')
    if (identity.get('email_verified') is not True or not isinstance(email, str)
            or email.casefold() != data.GOOGLE_ACCOUNT.casefold()):
        raise RuntimeError('Signed into a different Google account. Try again with your NJIT account.')
    return token


def _list_events(days):
    token = _calendar_token(LIST_SCOPE, 'read events on your primary Google Calendar')
    now = datetime.now(timezone.utc)
    query = urlencode({'timeMin': now.isoformat(timespec='seconds'),
                       'timeMax': (now + timedelta(days=days)).isoformat(timespec='seconds'),
                       'singleEvents': 'true', 'orderBy': 'startTime', 'maxResults': 10,
                       'fields': 'nextPageToken,items(summary,start)'})
    result = data._google_json(EVENTS_URL + '?' + query, token=token)
    events = result.get('items', [])
    if not events:
        return f'No events on your primary Google Calendar in the next {days} days.'
    lines = [f'Upcoming events on your primary Google Calendar, next {days} days']
    for event in events:
        start = event.get('start', {})
        when = start.get('dateTime') or start.get('date', 'Time unavailable')
        if 'date' in start:
            when += ' (all day)'
        title = ' '.join(event.get('summary', '').split())[:200] or 'Untitled event'
        lines.append(f'- {when} · {title}')
    if result.get('nextPageToken'):
        lines.append('Showing the first 10 events.')
    return '\n'.join(lines)


def _timestamp(value):
    try:
        if TIMESTAMP.fullmatch(value):
            return datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        pass
    raise ValueError('Use an ISO 8601 time with an offset, such as 2026-12-10T14:00:00-05:00.')


def _create_event(title, start, end):
    title = title.strip()
    if not title or len(title) > 200 or any(ord(char) < 32 for char in title):
        raise ValueError('Enter a single-line calendar title of 1–200 characters.')
    starts_at, ends_at = _timestamp(start), _timestamp(end)
    if ends_at <= starts_at:
        raise ValueError('The calendar event must end after it starts.')
    token = _calendar_token(CREATE_SCOPE, 'add an event to your primary Google Calendar')
    try:
        result = data._google_json(EVENTS_URL, token=token, payload={
            'summary': title, 'start': {'dateTime': starts_at.isoformat()},
            'end': {'dateTime': ends_at.isoformat()},
        })
    except RuntimeError as error:
        raise RuntimeError(f'Could not confirm event creation. Check Google Calendar before retrying. {error}') from None
    if not result.get('id'):
        raise RuntimeError('Could not confirm event creation. Check Google Calendar before retrying.')
    return f'Added "{title}" to your primary Google Calendar for {starts_at.isoformat(timespec="minutes")}.'


def run(action, args):
    """Interpret the arguments of an explicit /calendar command."""
    if action != 'calendar' or not args:
        raise ValueError(USAGE)
    if args[0].casefold() == 'list' and len(args) <= 2:
        days = 7
        if len(args) == 2:
            if not re.fullmatch(r'[1-9]\d?', args[1]) or int(args[1]) > 31:
                raise ValueError('Choose 1–31 days for the calendar view.')
            days = int(args[1])
        return _list_events(days)
    if args[0].casefold() == 'create' and len(args) == 4:
        return _create_event(*args[1:])
    raise ValueError(USAGE)
