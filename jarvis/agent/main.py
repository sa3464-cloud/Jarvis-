"""Loopback-only voice console: python -m jarvis.agent.main."""
import json
import argparse
import secrets
import socket
from threading import Lock
from time import monotonic
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import data, voice, conversation, tools

UI = data.ROOT / 'ui'
DASHBOARD_ASSETS = data.ROOT.parent / 'public-site' / 'dist'
PUBLIC_ORIGIN = 'https://sa3464-cloud.github.io'
GMAIL_ACTIONS = {'gmail/connect', 'gmail/search', 'gmail/send', 'gmail/disconnect'}
EMBED_ACTIONS = {'chat', 'listen', 'listen/dictate', 'listen/local', 'listen/wake', 'speak', 'speak/local',
                 'inbox', 'disconnect'} | GMAIL_ACTIONS


class Pairing:
    """Short-lived invitations and revocable sessions for the local iframe."""
    code_lifetime = 5 * 60
    session_lifetime = 4 * 60 * 60
    frame_lifetime = 2 * 60
    session_limit = 32

    def __init__(self):
        self.lock = Lock()
        self.invitation = ('', 0)
        self.frames = {}
        self.sessions = {}

    def issue(self):
        with self.lock:
            code = secrets.token_urlsafe(18)
            self.invitation = (code, monotonic() + self.code_lifetime)
            return code

    @staticmethod
    def matches(value, record):
        token, expires = record
        return bool(token and monotonic() < expires and isinstance(value, str) and
                    value.isascii() and secrets.compare_digest(value, token))

    def connect(self, code):
        with self.lock:
            if not self.matches(code, self.invitation):
                return None
            self.invitation = ('', 0)
            return self._issue(self.sessions, self.session_lifetime)

    def _issue(self, records, lifetime):
        now = monotonic()
        for token, expires in list(records.items()):
            if expires <= now:
                records.pop(token)
        if len(records) >= self.session_limit:
            records.pop(next(iter(records)))
        token = secrets.token_urlsafe(32)
        records[token] = now + lifetime
        return token

    def issue_frame(self):
        with self.lock:
            return self._issue(self.frames, self.frame_lifetime)

    def connect_frame(self, ticket):
        if not isinstance(ticket, str):
            return None
        with self.lock:
            if self.frames.pop(ticket, 0) <= monotonic():
                return None
            return self._issue(self.sessions, self.session_lifetime)

    def authorized(self, token):
        with self.lock:
            return self.sessions.get(token, 0) > monotonic()

    def revoke(self, token=None):
        with self.lock:
            if token is None:
                self.invitation = ('', 0)
                self.frames.clear()
                self.sessions.clear()
            else:
                self.sessions.pop(token, None)


class GmailSessions:
    """Keep send-capable Google tokens in memory, scoped to the console session."""
    lifetime = 50 * 60

    def __init__(self):
        self.lock = Lock()
        self.active = {}
        self.pending = None

    def _prune(self):
        now = monotonic()
        for session, (_, _, expires) in list(self.active.items()):
            if expires <= now:
                self.active.pop(session)

    def connect(self, session):
        with self.lock:
            self._prune()
            if session in self.active:
                return self.active[session][1]
            if self.pending is not None:
                raise RuntimeError('A Gmail sign-in is already in progress on this PC.')
            pending = {'session': session, 'cancelled': False}
            self.pending = pending
        try:
            token, account = data.connect_email(send=True)
            with self.lock:
                if pending['cancelled']:
                    raise RuntimeError('The Gmail session was disconnected during sign-in.')
                self.active[session] = (token, account, monotonic() + self.lifetime)
            return account
        finally:
            with self.lock:
                self.pending = None

    def get(self, session):
        with self.lock:
            self._prune()
            if session in self.active:
                return self.active[session][:2]
        raise data.GmailSessionExpired('Connect Gmail to continue. Sign-in may have expired.')

    def disconnect(self, session):
        with self.lock:
            self.active.pop(session, None)
            if self.pending and self.pending['session'] == session:
                self.pending['cancelled'] = True

    def expire(self, session, token):
        with self.lock:
            current = self.active.get(session)
            if current and current[0] == token:
                self.active.pop(session)

    def disconnect_embedded(self, standalone):
        with self.lock:
            for session in list(self.active):
                if session != standalone:
                    self.active.pop(session)
            if self.pending and self.pending['session'] != standalone:
                self.pending['cancelled'] = True


class LocalServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR permits multiple servers to share a listening port,
    # leaving requests routed unpredictably between old and new app versions.
    allow_reuse_address = False

    def __init__(self, *args, auto_connect=False, **kwargs):
        self.pairing = Pairing()
        self.gmail = GmailSessions()
        self.auto_connect = auto_connect
        super().__init__(*args, **kwargs)

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body, mime='application/json', *, speech_notice=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if speech_notice:
            self.send_header('X-Jarvis-Voice-Notice', speech_notice)
        path = urlparse(self.path).path
        ancestors = PUBLIC_ORIGIN if code == 200 and path == '/embedded' else "'none'"
        weather = ' https://api.open-meteo.com' if path in ('/', '/embedded') else ''
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; "
                         f"media-src 'self' blob:; connect-src 'self'{weather}; frame-ancestors {ancestors}")
        if code == 200 and path == '/embed-ready' and self.probe_origin():
            self.send_header('Access-Control-Allow-Origin', PUBLIC_ORIGIN)
            self.send_header('Vary', 'Origin')
            if self.command == 'OPTIONS':
                self.send_header('Access-Control-Allow-Methods', 'GET')
                self.send_header('Access-Control-Allow-Private-Network', 'true')
        self.end_headers()
        self.wfile.write(body)

    def local_host(self):
        return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'

    def probe_origin(self):
        return self.local_host() and self.headers.get('Origin') == PUBLIC_ORIGIN

    def do_OPTIONS(self):
        if (urlparse(self.path).path == '/embed-ready' and self.probe_origin() and
                self.headers.get('Access-Control-Request-Method') == 'GET'):
            return self.reply(200, b'')
        return self.reply(403, {'error': 'This endpoint is local only.'})

    def console_status(self, token):
        config = voice.settings()
        recognizer = voice.transcription_provider(config)
        return {'voice_configured': recognizer != 'Windows', 'stt_provider': recognizer,
                'wake_word': config.get('JARVIS_WAKE_WORD') == '1',
                'csrf': token, 'demo': data.status()['demo'],
                'model': conversation.status(), **voice.output_status()}

    def gmail_action(self, action, payload, session):
        gmail = self.server.gmail
        token = None
        try:
            if action == 'gmail/connect':
                return self.reply(200, {'account': gmail.connect(session)})
            if action == 'gmail/disconnect':
                gmail.disconnect(session)
                return self.reply(200, {'disconnected': True})
            token, account = gmail.get(session)
            if action == 'gmail/search':
                return self.reply(200, {'messages': data.search_email(token, payload.get('query', ''))})

            recipient, body = payload.get('to'), payload.get('body')
            if not isinstance(recipient, str) or not recipient.strip():
                raise ValueError('Missing recipient.')
            if 'message_id' in payload:
                result = data.reply_email(token, account, payload['message_id'], body, expected_to=recipient)
            else:
                result = data.send_email(token, account, recipient, payload.get('subject'), body)
            return self.reply(200, result)
        except data.GmailSessionExpired as error:
            gmail.expire(session, token)
            return self.reply(409, {'code': 'gmail_reauth', 'error': str(error)})

    def do_GET(self):
        if not self.local_host():
            return self.reply(403, {'error': 'Use the printed 127.0.0.1 URL.'})
        path = urlparse(self.path).path
        if path == '/embed-ready':
            if self.probe_origin():
                return self.reply(200, {'ready': True})
            return self.reply(403, {'error': 'This endpoint is for the JARVIS site.'})
        if path == '/api/status':
            return self.reply(200, self.console_status(self.server.csrf))
        if path == '/embedded':
            html = (UI / 'voice.html').read_text(encoding='utf-8')
            attributes = 'data-mode="embedded"'
            # Only an iframe navigation from the configured site gets a ticket.
            # Frame ancestors and same-origin checks keep it inside the local frame.
            if (self.server.auto_connect and self.headers.get('Sec-Fetch-Dest') == 'iframe' and
                    self.headers.get('Referer') == PUBLIC_ORIGIN + '/'):
                attributes += f' data-auto-connect="{self.server.pairing.issue_frame()}"'
            html = html.replace('data-mode="standalone"', attributes, 1)
            return self.reply(200, html.encode('utf-8'), 'text/html; charset=utf-8')
        files = {'/': (UI / 'voice.html', 'text/html; charset=utf-8'),
                 '/voice.js': (UI / 'voice.js', 'text/javascript'),
                 '/voice.css': (DASHBOARD_ASSETS / 'style.css', 'text/css'),
                 '/jarvis-core.png': (DASHBOARD_ASSETS / 'jarvis-core.png', 'image/png'),
                 '/dashboard.js': (DASHBOARD_ASSETS / 'dashboard.js', 'text/javascript'),
                 '/voice-capture.js': (UI / 'voice-capture.js', 'text/javascript')}
        if path not in files:
            return self.reply(404, {'error': 'Not found'})
        file, mime = files[path]
        self.reply(200, file.read_bytes(), mime)

    def do_POST(self):
        origin = f'http://127.0.0.1:{self.server.server_port}'
        path = urlparse(self.path).path
        token = self.headers.get('X-Jarvis-CSRF', '')
        embedded = path.startswith('/api/embed/')
        if not self.local_host() or self.headers.get('Origin') != origin:
            return self.reply(403, {'code': 'origin_required',
                                    'error': 'Open the local JARVIS URL or use the paired console.'})
        if embedded:
            action = path.removeprefix('/api/embed/')
            if action in ('connect', 'auto-connect'):
                if self.headers.get('X-Jarvis-Embedded') != 'yes':
                    return self.reply(403, {'error': 'Connect from the embedded local console.'})
                if action == 'auto-connect' and not self.server.auto_connect:
                    return self.reply(403, {'error': 'Automatic connection is disabled on this PC.'})
            elif action not in EMBED_ACTIONS:
                return self.reply(404, {'error': 'Not found'})
            elif not self.server.pairing.authorized(token):
                return self.reply(401, {'error': 'Pair this local console again to continue.'})
        elif not token.isascii() or not secrets.compare_digest(token, self.server.csrf):
            return self.reply(403, {'code': 'stale_session',
                                    # The running desktop client may still match the older prefix.
                                    'error': 'Request must originate from the local JARVIS page. '
                                             'Your session changed; refresh the console and try again.'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            limit = 1024 if path in ('/api/embed/connect', '/api/embed/auto-connect') else voice.MAX_AUDIO
            if length <= 0 or length > limit:
                return self.reply(413, {'error': 'Request size invalid; maximum 12 MB.'})
            self.connection.settimeout(120)
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError('Incomplete request.')
            approved = self.headers.get('X-Jarvis-Voice-Approved') == 'yes'
            if path == '/api/embed-code':
                return self.reply(200, {'code': self.server.pairing.issue()})
            if path == '/api/embed-revoke':
                self.server.pairing.revoke()
                self.server.gmail.disconnect_embedded(self.server.csrf)
                return self.reply(200, {'disconnected': True})
            if embedded:
                if action == 'auto-connect':
                    session = self.server.pairing.connect_frame(json.loads(body).get('ticket'))
                    if not session:
                        return self.reply(401, {'error': 'Automatic connection expired. Reload or use a pairing code.'})
                    return self.reply(200, self.console_status(session))
                if action == 'connect':
                    session = self.server.pairing.connect(json.loads(body).get('code'))
                    if not session:
                        return self.reply(401, {'error': 'This code is invalid, expired, or used. Generate a new code on your PC.'})
                    return self.reply(200, self.console_status(session))
                if action == 'disconnect':
                    self.server.pairing.revoke(token)
                    self.server.gmail.disconnect(token)
                    return self.reply(200, {'disconnected': True})
                path = '/api/' + action
            if path in ('/api/listen', '/api/listen/dictate'):
                try:
                    transcript = voice.listen(body, self.headers.get('Content-Type', ''), approved=approved, details=True,
                                              deepgram_only=path.endswith('/dictate'))
                except voice.ElevenLabsQuotaError as error:
                    return self.reply(402, {'error': str(error)})
                return self.reply(200, transcript)
            if path == '/api/listen/local':
                return self.reply(200, {'text': voice.listen_locally(body, approved=approved)})
            if path == '/api/listen/wake':
                try:
                    sensitivity = float(voice.settings().get('JARVIS_WAKE_SENSITIVITY', '.55'))
                except ValueError:
                    sensitivity = .55
                text = voice.listen_locally(body, approved=approved, wake_sensitivity=sensitivity)
                return self.reply(200, {'detected': bool(text)})
            payload = json.loads(body)
            action = path.removeprefix('/api/')
            if action in GMAIL_ACTIONS:
                return self.gmail_action(action, payload, token)
            if path == '/api/chat':
                return self.reply(200, tools.execute(payload.get('question'), payload.get('history', []),
                                                     agent=payload.get('agent'),
                                                     voice_input=payload.get('voice_input') is True))
            if path == '/api/speak/local':
                return self.reply(200, voice.speak(payload.get('text'), approved=approved, local=True), 'audio/wav')
            if path == '/api/speak':
                speech_text = payload.get('text')
                wav = payload.get('format') == 'wav'
                try:
                    audio = voice.speak(speech_text, approved=approved, wav=wav)
                except voice.SpeechFallback as error:
                    return self.reply(200, voice.speak_locally(speech_text), 'audio/wav', speech_notice=str(error))
                return self.reply(200, audio, 'audio/wav' if wav else 'audio/mpeg')
            if path == '/api/inbox':
                result = tools.read_inbox()
                return self.reply(200, {**result['card'], 'spoken': result['spoken']})
            self.reply(404, {'error': 'Not found'})
        except PermissionError as error:
            self.reply(403, {'error': str(error)})
        except tools.CommandError as error:
            self.reply(400, {'error': str(error)})
        except (ValueError, TypeError, AttributeError):
            self.reply(400, {'error': 'Invalid request.'})
        except RuntimeError as error:
            self.reply(502, {'error': str(error)})
        except (OSError, TimeoutError):
            self.reply(502, {'error': 'Connection failed or timed out. Try again.'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8767)
    parser.add_argument('--auto-connect', action='store_true', help='Trust the configured hosted Command Center on this PC.')
    parser.add_argument('--live', action='store_true', help='Use the configured live data sources.')
    args = parser.parse_args()
    if args.live:
        data.DEMO = False
    with LocalServer(('127.0.0.1', args.port), Handler, auto_connect=args.auto_connect) as server:
        server.csrf = secrets.token_urlsafe(32)
        print(f'JARVIS voice console: http://127.0.0.1:{server.server_port}', flush=True)
        print('Voice requests are made only after approval in the app.', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
