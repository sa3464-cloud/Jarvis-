import base64
import io
import json
import unittest
from email import policy
from email.parser import BytesParser
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

from jarvis.agent import data


class GmailTests(unittest.TestCase):
    account = 'owner@example.com'
    receipt = {'id': 'sent-id', 'threadId': 'thread-1'}
    parent = {'id': 'message-id', 'threadId': 'thread-1', 'payload': {'headers': [
        {'name': 'From', 'value': 'Alice <alice@example.net>'},
        {'name': 'Reply-To', 'value': 'Desk <desk@example.net>'},
        {'name': 'Subject', 'value': 'Existing conversation'},
        {'name': 'Message-ID', 'value': '<parent@example.net>'},
        {'name': 'References', 'value': '<earlier@example.net>'},
    ]}}

    def setUp(self):
        demo = patch.object(data, 'DEMO', False)
        demo.start()
        self.addCleanup(demo.stop)

    def test_oauth_only_requests_and_accepts_intended_scopes(self):
        client = json.dumps({'installed': {'client_id': 'test.apps.googleusercontent.com'}})
        for send, granted in ((False, data.GMAIL_SCOPE),
                              (True, f'{data.GMAIL_SCOPE} {data.GMAIL_SEND_SCOPE}'),
                              (True, data.GMAIL_SCOPE)):
            with self.subTest(send=send, granted=granted), patch.object(
                data, 'HTTPServer'
            ) as server, patch.object(data.Path, 'is_file', return_value=True), patch.object(
                data.Path, 'read_text', return_value=client
            ), patch.object(data, 'print', create=True), patch.object(
                data, '_google_json', side_effect=[
                    {'scope': granted, 'access_token': 'mock-token'}, {'emailAddress': self.account}
                ]
            ) as google:
                server.return_value.__enter__.return_value.server_port = 9999

                def approve(url):
                    query = parse_qs(urlsplit(url).query)
                    expected = {data.GMAIL_SCOPE, data.GMAIL_SEND_SCOPE} if send else {data.GMAIL_SCOPE}
                    self.assertEqual(set(query['scope'][0].split()), expected)
                    callback_type = server.call_args.args[1]
                    callback = Mock()
                    callback.path = '/oauth/callback?' + urlencode({'state': query['state'][0], 'code': 'mock-code'})
                    callback.wfile = io.BytesIO()
                    callback_type.do_GET(callback)
                    self.assertEqual(callback.send_response.call_args.args, (200,))
                    return True

                with patch.object(data.webbrowser, 'open', side_effect=approve):
                    if send and data.GMAIL_SEND_SCOPE not in granted:
                        with self.assertRaisesRegex(RuntimeError, 'Unexpected granted permissions'):
                            data.connect_email(expected_email=self.account, send=send)
                        self.assertEqual(google.call_count, 1)
                    else:
                        self.assertEqual(data.connect_email(expected_email=self.account, send=send),
                                         ('mock-token', self.account))

    def test_sends_validated_plain_text(self):
        with patch.object(data, '_google_json', return_value=self.receipt) as google:
            self.assertEqual(
                data.send_email('token', self.account, 'alice@example.net', 'Hello', 'Plain text ☀'),
                self.receipt,
            )
            self.assertTrue(google.call_args.args[0].endswith('/messages/send'))
            payload = google.call_args.kwargs['payload']
            message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(payload['raw']))
            self.assertEqual(message['To'].addresses[0].addr_spec, 'alice@example.net')
            self.assertEqual(message.get_content_type(), 'text/plain')
            self.assertEqual(message.get_content().strip(), 'Plain text ☀')
            for recipient, subject in (('alice@example.net\nBcc: b@example.org', 'Hello'),
                                       ('alice@example.net', 'Hello\nCc: b@example.org')):
                with self.assertRaises(ValueError):
                    data.send_email('token', self.account, recipient, subject, 'Plain text')
            google.assert_called_once()

    def test_reply_preserves_thread_and_recipient(self):
        with patch.object(data, '_google_json', side_effect=[self.parent, self.receipt]) as google:
            data.reply_email('token', self.account, 'message-id', 'Reply', expected_to='desk@example.net')
            payload = google.call_args.kwargs['payload']
        self.assertEqual(payload['threadId'], self.parent['threadId'])
        message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(payload['raw']))
        self.assertEqual(message['To'].addresses[0].addr_spec, 'desk@example.net')
        self.assertEqual(message['Subject'], 'Existing conversation')
        self.assertEqual(message['In-Reply-To'], '<parent@example.net>')
        self.assertEqual(message['References'], '<earlier@example.net> <parent@example.net>')

    def test_changed_reply_recipient_aborts_send(self):
        with patch.object(data, '_google_json', return_value=self.parent) as google:
            with self.assertRaisesRegex(ValueError, 'reply address changed'):
                data.reply_email('token', self.account, 'message-id', 'Reply', expected_to='alice@example.net')
            google.assert_called_once()

    def test_inbox_and_explicit_spam_or_trash_search(self):
        with patch.object(data, '_google_json', return_value={}) as google:
            data.read_inbox('token')
            data.search_email('token')
            data.search_email('token', '{in:spam in:trash}')
            data.search_email('token', 'subject:"about in:spam text" -in:trash')
        inbox, recent, spam_trash, quoted = [parse_qs(urlsplit(call.args[0]).query) for call in google.call_args_list]
        self.assertEqual(inbox, {'maxResults': ['10'], 'labelIds': ['INBOX'], 'q': ['is:unread']})
        self.assertEqual(recent, {'maxResults': ['10']})
        self.assertEqual(spam_trash.get('includeSpamTrash'), ['true'])
        self.assertNotIn('includeSpamTrash', quoted)

    def test_unauthorized_token_signals_reconnection(self):
        with patch.object(data, 'build_opener') as opener:
            opener.return_value.open.side_effect = HTTPError(data.GMAIL_URL, 401, '', {}, None)
            with self.assertRaises(data.GmailSessionExpired):
                data.read_inbox('expired-token')
