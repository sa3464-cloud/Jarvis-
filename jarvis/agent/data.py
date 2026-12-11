"""Read local source folders and connect to Gmail with explicit OAuth scopes."""
import os
import base64
import hashlib
import json
import re
import secrets
import time
import webbrowser
from email import policy
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse, quote
from urllib.request import Request, build_opener

from .voice import NoRedirect

ROOT = Path(__file__).resolve().parents[1]
DEMO = os.environ.get('JARVIS_DEMO', '1') != '0'
MAX_BYTES = 2 * 1024 * 1024
SKIP = {'.git', 'node_modules', '.venv', '__pycache__'}


def sources():
    """Return text records and explicit warnings; source folders are read-only."""
    folders = [ROOT / 'data' / 'demo'] if DEMO else [
        Path(p).expanduser() for p in os.environ.get('JARVIS_FOLDERS', '').split(os.pathsep) if p
    ]
    records, warnings = [], []
    if not folders:
        warnings.append('Real mode has no folders configured. Set JARVIS_FOLDERS.')
    for index, folder in enumerate(folders):
        if not folder.is_dir():
            warnings.append(f'Folder unavailable: {folder}')
            continue
        for current, dirs, files in os.walk(folder, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP and not (Path(current) / d).is_symlink())
            for name in sorted(files):
                path = Path(current) / name
                if path.suffix.lower() not in {'.md', '.txt', '.pdf'} or path.is_symlink():
                    continue
                try:
                    if path.stat().st_size > MAX_BYTES:
                        warnings.append(f'Skipped file over 2 MB: {name}')
                        continue
                    relative = path.relative_to(folder).as_posix()
                    if path.suffix.lower() == '.pdf':
                        # Reliable extraction of arbitrary PDFs needs a PDF engine.
                        # Index the filename without pretending its contents were read.
                        body = ''
                        warnings.append(f'PDF indexed by filename only; text extraction unavailable: {relative}')
                    else:
                        body = path.read_text(encoding='utf-8-sig', errors='replace')
                    records.append({'id': f'{index}/{relative}', 'file': relative,
                                    'title': path.stem, 'text': body,
                                    'format': path.suffix.lower()[1:]})
                except OSError as error:
                    warnings.append(f'Cannot read {name}: {error}')
    return records, warnings


def status():
    return {'demo': DEMO, 'source': 'Invented demo fixtures' if DEMO else 'Configured read-only folders'}


def profile():
    """Load the configured user profile; never load keys into model context."""
    path = ROOT / 'CLAUDE.md'
    return path.read_text(encoding='utf-8')[:6000] if path.is_file() else 'Preferred name: Seth.'


GOOGLE_ACCOUNT = 'sa3464@njit.edu'
GMAIL_SCOPE = 'https://www.googleapis.com/auth/gmail.readonly'
GMAIL_SEND_SCOPE = 'https://www.googleapis.com/auth/gmail.send'
GMAIL_URL = 'https://gmail.googleapis.com/gmail/v1/users/me/'
MESSAGE_ID = re.compile(r'<[^<>@\s]+@[^<>@\s]+>')


class GmailSessionExpired(RuntimeError):
    """Gmail rejected the current access token."""


def _google_json(url, token=None, form=None, *, payload=None):
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    body = urlencode(form).encode() if form is not None else None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        body = json.dumps(payload).encode()
    request = Request(url, data=body, headers=headers)
    try:
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            return json.load(response)
    except HTTPError as error:
        # Never expose an OAuth code, client secret, token, or message body in errors.
        code = error.code
        error.close()
        if code == 401 and token and url.startswith(GMAIL_URL):
            raise GmailSessionExpired('Gmail sign-in expired. Connect to Gmail again.') from None
        raise RuntimeError(f'Google returned HTTP {code}. Check API access, consent, and NJIT account policy.') from None
    except (URLError, TimeoutError):
        raise RuntimeError('Google could not be reached. Check your network.') from None
    except (ValueError, OSError):
        raise RuntimeError('Google returned an unusable response.') from None


def connect_google(scopes, *, service, access, expected_email=GOOGLE_ACCOUNT, client_path=None, timeout=180):
    """Obtain a scope-bound Google access token through interactive desktop OAuth."""
    if DEMO:
        raise RuntimeError(f'Demo mode does not access {service}. Set JARVIS_DEMO=0 to opt in.')
    path = Path(client_path) if client_path else ROOT / '.secrets' / 'google-oauth.json'
    if not path.is_file():
        raise RuntimeError('Missing Google Desktop OAuth client file. Set up jarvis/.secrets/google-oauth.json.')
    try:
        client = json.loads(path.read_text(encoding='utf-8-sig'))['installed']
        client_id = client['client_id']
        client_secret = client.get('client_secret', '')
        if not isinstance(client_id, str) or not client_id.endswith('.apps.googleusercontent.com'):
            raise ValueError('Invalid client ID')
    except (OSError, ValueError, KeyError, TypeError):
        raise RuntimeError('Invalid client file. Download OAuth credentials of type Desktop app.') from None

    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Default access logs would disclose the authorization code.

        def do_GET(self):
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            valid = (parsed.path == '/oauth/callback' and
                     secrets.compare_digest(query.get('state', [''])[0], state))
            if not valid:
                self.send_error(400, 'Invalid sign-in callback')
                return
            if 'error' in query:
                result['error'] = 'Google sign-in was declined or blocked by your organization.'
            elif query.get('code'):
                result['code'] = query['code'][0]
            else:
                self.send_error(400, 'Missing authorization code')
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.end_headers()
            self.wfile.write(b'Sign-in response received. Return to JARVIS to check the connection.')

    with HTTPServer(('127.0.0.1', 0), Callback) as server:
        server.timeout = 1
        redirect = f'http://127.0.0.1:{server.server_port}/oauth/callback'
        url = 'https://accounts.google.com/o/oauth2/v2/auth?' + urlencode({
            'client_id': client_id, 'redirect_uri': redirect, 'response_type': 'code',
            'scope': ' '.join(scopes), 'state': state, 'code_challenge': challenge,
            'code_challenge_method': 'S256', 'access_type': 'online',
            'prompt': 'consent', 'login_hint': expected_email,
        })
        print(f'Sign in to Google in your browser. Requesting permission to {access}.')
        if not webbrowser.open(url):
            print('Open this sign-in URL in your browser:\n' + url)
        deadline = time.monotonic() + timeout
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if result.get('error'):
        raise RuntimeError(result['error'])
    if not result.get('code'):
        raise RuntimeError('Sign-in timed out. Run the command again when ready.')
    token_data = _google_json('https://oauth2.googleapis.com/token', form={
        'client_id': client_id, 'client_secret': client_secret, 'code': result['code'],
        'code_verifier': verifier, 'redirect_uri': redirect, 'grant_type': 'authorization_code',
    })
    if set(token_data.get('scope', '').split()) != set(scopes):
        raise RuntimeError('Unexpected granted permissions. Connection refused; review Google account app access.')
    token = token_data.get('access_token')
    if not token:
        raise RuntimeError('Google did not return an access token.')
    return token


def connect_email(client_path=None, expected_email=GOOGLE_ACCOUNT, timeout=180, *, send=False):
    """Authorize and verify the configured Gmail account."""
    scopes = (GMAIL_SCOPE, GMAIL_SEND_SCOPE) if send else (GMAIL_SCOPE,)
    token = connect_google(scopes, service='Gmail', access='read and send Gmail' if send else 'read Gmail',
                           expected_email=expected_email, client_path=client_path, timeout=timeout)
    profile = _google_json(GMAIL_URL + 'profile', token=token)
    if profile.get('emailAddress', '').casefold() != expected_email.casefold():
        raise RuntimeError('Signed into a different account. Run again and select your NJIT account.')
    return token, profile['emailAddress']


def _mailbox(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 320 or any(
        ord(char) < 32 or ord(char) == 127 for char in value
    ):
        raise ValueError('Enter one valid email address.')
    try:
        address = Address(addr_spec=value.strip())
        if address.username and address.domain:
            return address
    except (ValueError, HeaderParseError):
        pass
    raise ValueError('Enter one valid email address.')


def _reply_to(headers):
    value = headers.get('reply-to', headers.get('from', ''))
    value = re.sub(r'\r?\n[ \t]+', ' ', value)
    if '\r' in value or '\n' in value:
        return ''
    try:
        field = policy.default.header_factory('To', value)
        if not field.defects and len(field.addresses) == 1:
            return _mailbox(field.addresses[0].addr_spec).addr_spec
    except (ValueError, HeaderParseError):
        pass
    return ''


def _message_metadata(token, message_id, fields):
    if not isinstance(message_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', message_id):
        raise ValueError('Select a valid Gmail message.')
    query = urlencode({'format': 'metadata', 'metadataHeaders': fields}, doseq=True)
    message = _google_json(GMAIL_URL + 'messages/' + quote(message_id, safe='') + '?' + query, token=token)
    headers = {header['name'].casefold(): header['value']
               for header in message.get('payload', {}).get('headers', [])}
    return message, headers


def _list_messages(token, limit, **filters):
    if DEMO:
        raise RuntimeError('Real inbox access is disabled in demo mode.')
    if type(limit) is not int or not 1 <= limit <= 25:
        raise ValueError('Inbox limit must be between 1 and 25.')
    listing = _google_json(GMAIL_URL + 'messages?' + urlencode({'maxResults': limit, **filters}), token=token)
    messages = []
    for item in listing.get('messages', []):
        message, headers = _message_metadata(token, item['id'], ('From', 'Reply-To', 'Subject', 'Date'))
        messages.append({'id': message['id'], 'from': headers.get('from', ''),
                         'subject': headers.get('subject', '(no subject)'),
                         'date': headers.get('date', ''), 'snippet': message.get('snippet', ''),
                         'reply_to': _reply_to(headers)})
    return messages


def read_inbox(token, limit=10):
    """List unread inbox messages without marking them as read."""
    return _list_messages(token, limit, labelIds='INBOX', q='is:unread')


def search_email(token, query='', limit=10):
    """Find recent messages or match a Gmail search query."""
    if not isinstance(query, str) or len(query) > 1000:
        raise ValueError('Gmail search must be 1,000 characters or fewer.')
    query = query.strip()
    if not query:
        return _list_messages(token, limit)
    terms = re.sub(r'"(?:\\.|[^"\\])*"', '', query)
    filters = {'q': query}
    if re.search(r'(?:^|[\s{(])in:(?:spam|trash|anywhere)(?=$|[\s})])', terms, re.I):
        filters['includeSpamTrash'] = 'true'
    return _list_messages(token, limit, **filters)


def _text_message(account, to, subject, body):
    if DEMO:
        raise RuntimeError('Gmail sending is disabled in demo mode.')
    if not isinstance(subject, str) or any(
        ord(char) < 32 or ord(char) == 127 for char in subject
    ):
        raise ValueError('Email subject must be a single line.')
    if not isinstance(body, str) or not body.strip() or len(body) > 20_000 or '\x00' in body:
        raise ValueError('Email body must contain text and be 20,000 characters or fewer.')
    message = EmailMessage(policy=policy.SMTP)
    message['From'] = _mailbox(account)
    message['To'] = _mailbox(to)
    message['Subject'] = subject
    message.set_content(body)
    return message


def _send_email(token, message, **metadata):
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode('ascii')
    try:
        result = _google_json(GMAIL_URL + 'messages/send', token=token, payload={'raw': raw, **metadata})
    except GmailSessionExpired:
        raise
    except RuntimeError as error:
        raise RuntimeError('Could not confirm sending. Check Gmail Sent before retrying. ' + str(error)) from None
    if not isinstance(result, dict) or not result.get('id') or not result.get('threadId'):
        raise RuntimeError('Could not confirm sending. Check Gmail Sent before retrying.')
    return {'id': result['id'], 'threadId': result['threadId']}


def send_email(token, account, to, subject, body):
    """Send the caller's exact plain-text content to the selected address."""
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 250:
        raise ValueError('Enter an email subject of 250 characters or fewer.')
    return _send_email(token, _text_message(account, to, subject, body))


def prepare_reply(token, message_id):
    """Resolve a single reply recipient and the original Gmail thread."""
    if DEMO:
        raise RuntimeError('Gmail replies are disabled in demo mode.')
    message, headers = _message_metadata(
        token, message_id, ('From', 'Reply-To', 'Subject', 'Message-ID', 'References', 'In-Reply-To'))
    to = _reply_to(headers)
    if not to:
        raise ValueError('This message has no single valid reply address.')
    parent = headers.get('message-id', '').strip()
    thread_id = message.get('threadId')
    if not MESSAGE_ID.fullmatch(parent) or not thread_id:
        raise ValueError('This message is missing Gmail thread or Message-ID information.')
    references = MESSAGE_ID.findall(headers.get('references', ''))
    if not references:
        previous_parent = MESSAGE_ID.findall(headers.get('in-reply-to', ''))
        references = previous_parent if len(previous_parent) == 1 else []
    references = list(dict.fromkeys(reference for reference in references if reference != parent))
    subject = re.sub(r'\r?\n[ \t]+', ' ', headers.get('subject', ''))
    return {'to': to, 'subject': subject, 'threadId': thread_id,
            'in_reply_to': parent, 'references': ' '.join([*references, parent])}


def reply_email(token, account, message_id, body, *, expected_to=None):
    """Reply in the selected thread after checking the approved recipient."""
    target = prepare_reply(token, message_id)
    if expected_to is not None and _mailbox(expected_to).addr_spec != target['to']:
        raise ValueError('The reply address changed. Refresh Gmail and review the recipient.')
    # Gmail requires the original subject, RFC message headers, and threadId together.
    message = _text_message(account, target['to'], target['subject'], body)
    message['In-Reply-To'] = target['in_reply_to']
    message['References'] = target['references']
    return _send_email(token, message, threadId=target['threadId'])
