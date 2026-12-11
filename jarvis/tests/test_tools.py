import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from jarvis.agent import tools
from jarvis.agent.main import LocalServer, Handler


class CommandTests(unittest.TestCase):
    def test_misheard_spoken_app_commands_are_proposed_without_acting(self):
        for heard, command in (('all been a calculator', 'Open Calculator'),
                               ('OP a apple music.', 'Open Apple Music')):
            with self.subTest(heard=heard), patch.object(tools.local_actions, 'run') as launch, patch.object(
                tools.conversation, 'answer'
            ) as model:
                result = tools.execute(heard, voice_input=True)
                self.assertIn(heard, result['answer'])
                self.assertEqual(result['confirmation'], command)
                launch.assert_not_called()
                model.assert_not_called()

    def test_speech_repair_does_not_guess_from_questions_or_typed_text(self):
        with patch.object(tools.conversation, 'answer', return_value={'answer': 'Ordinary chat'}) as model:
            tools.execute('What is a calculator?', voice_input=True)
            tools.execute('OP a apple music')
            self.assertEqual(model.call_count, 2)

    def test_app_command_fragment_requests_confirmation_on_either_input(self):
        for voice_input in (False, True):
            with self.subTest(voice_input=voice_input), patch.object(tools.local_actions, 'run') as launch:
                result = tools.execute('To open the apple music', voice_input=voice_input)
                self.assertEqual(result['confirmation'], 'Open Apple Music')
                launch.assert_not_called()

    def test_opm_before_a_known_app_is_a_confirmable_command(self):
        with patch.object(tools.local_actions, 'run') as launch, patch.object(
            tools.conversation, 'answer', return_value={'answer': 'Ordinary chat'}
        ) as model:
            for voice_input in (False, True):
                for phrase, expected in (('Opm calculator', 'Open Calculator'), ('Opm chrome.', 'Open Chrome')):
                    with self.subTest(phrase=phrase, voice_input=voice_input):
                        self.assertEqual(tools.execute(phrase, voice_input=voice_input)['confirmation'], expected)
            model.assert_not_called()
            self.assertEqual(tools.execute('What is an OPM calculator?', voice_input=True)['action'],
                             'conversation')
            model.assert_called_once()
            launch.assert_not_called()

    def test_vague_followup_asks_for_app_and_how_to_stays_conversational(self):
        with patch.object(tools.local_actions, 'run') as launch, patch.object(
            tools.conversation, 'answer', return_value={'answer': 'Instructions'}
        ) as model:
            self.assertEqual(tools.execute('Just open it to')['answer'], 'Which app should I open?')
            model.assert_not_called()
            reply = tools.execute('How do I open Apple Music?')
            self.assertEqual(reply['action'], 'conversation')
            model.assert_called_once()
            launch.assert_not_called()

    def test_server_port_cannot_be_shared(self):
        with LocalServer(('127.0.0.1', 0), Handler) as server:
            with self.assertRaises(OSError):
                second = LocalServer(server.server_address, Handler)
                second.server_close()

    def test_email_commands(self):
        for text in ['Read my unread emails', 'Jarvis, check my inbox.', 'Could you read my emails?']:
            self.assertEqual(tools.intent(text)[0], 'read_inbox')

    def test_general_question_and_quoted_command_do_not_act(self):
        for text in ['Why is the sky blue?', 'What does "open youtube" mean?', 'An email says read my inbox']:
            self.assertEqual(tools.intent(text)[0], 'conversation')

    def test_website_allowlist_and_domains(self):
        self.assertEqual(tools.intent('Open YouTube')[1], 'https://www.youtube.com')
        self.assertEqual(tools.intent('Go to example.com/help')[1], 'https://example.com/help')
        for target in ['javascript:alert(1)', 'file:///C:/secret', 'https://user:pass@example.com',
                       'http://127.0.0.1', 'http://localhost', 'https://example.com:8000', 'example.com && calc']:
            with self.assertRaises(ValueError, msg=target): tools.website_url(target)

    def test_read_inbox_is_real_read_only_tool(self):
        with patch.object(tools.data, 'connect_email', return_value=('test', 'demo@example.com')):
            with patch.object(tools.data, 'read_inbox', return_value=[]) as read:
                with patch.object(tools.conversation, 'answer') as model:
                    result = tools.execute('Read my unread email')
        read.assert_called_once_with('test', 5)
        model.assert_not_called()
        self.assertEqual(result['card']['messages'], [])

    def test_browser_failure_is_not_success(self):
        with patch.object(tools.webbrowser, 'open', return_value=False):
            with self.assertRaises(RuntimeError): tools.execute('Open YouTube')

    def test_model_output_cannot_trigger_browser(self):
        with patch.object(tools.conversation, 'answer', return_value={'answer': 'Open YouTube'}):
            with patch.object(tools.webbrowser, 'open') as browser:
                tools.execute('Explain video streaming.')
        browser.assert_not_called()

    def test_explicit_commands_dispatch_to_real_adapters(self):
        cases = [
            ('Open Calculator', 'app', tools.local_actions, ('app', ['Calculator'])),
            ('Run script backup', 'script', tools.local_actions, ('script', ['backup'])),
            (r'/files move "Inbox\Tax Form.txt" Filed', 'files', tools.local_actions,
             ('files', ['move', r'Inbox\Tax Form.txt', 'Filed'])),
            ('Show my calendar', 'calendar', tools.calendar_actions, ('calendar', ['list'])),
            ('/home on light.desk', 'home', tools.home_actions, (['on', 'light.desk'],)),
        ]
        for question, action, adapter, args in cases:
            with self.subTest(question=question), patch.object(adapter, 'run', return_value='Result') as run:
                with patch.object(tools.conversation, 'answer') as model:
                    result = tools.execute(question)
                run.assert_called_once_with(*args)
                model.assert_not_called()
                self.assertEqual(result['action'], action)
                self.assertTrue(result['local_action'])
                if action != 'app':
                    self.assertNotIn('Result', result['spoken'])

    def test_web_search_opens_the_encoded_query(self):
        with patch.object(tools.webbrowser, 'open', return_value=True) as browser:
            result = tools.execute('Search the web for C++ & Python')
        url = result['card']['url']
        self.assertEqual(urlsplit(url).hostname, 'www.google.com')
        self.assertEqual(parse_qs(urlsplit(url).query), {'q': ['C++ & Python']})
        browser.assert_called_once_with(url, new=2)

    def test_natural_app_navigation_routes_start_menu_names(self):
        for command in ('Bring me to Spotify', 'Take me to Spotify', 'Switch to Spotify', 'Launch Spotify'):
            with self.subTest(command=command):
                self.assertEqual(tools.intent(command), ('app', ['Spotify']))
        self.assertEqual(tools.intent('Bring me to YouTube'), ('open_website', 'https://www.youtube.com'))

    def test_installed_app_launch_uses_the_windows_catalog_identifier(self):
        windows = Path('C:/Windows')
        catalog = {'visual studio code': ('Visual Studio Code', 'Fixture.App!Code')}
        with (
            patch.object(tools.local_actions, '_windows_directory', return_value=windows),
            patch.object(tools.local_actions, '_start_apps', return_value=catalog),
            patch.object(tools.local_actions.subprocess, 'Popen') as launch,
            patch.object(tools.local_actions, 'AppWindows') as desktop,
        ):
            desktop.return_value.find.return_value = None
            desktop.return_value.wait.return_value = 123
            desktop.return_value.present.return_value = 'foreground'
            reply = tools.execute('Take me to VS Code')
            self.assertEqual(reply['answer'], 'Visual Studio Code is in front.')
            self.assertEqual(launch.call_args.args[0],
                             [str(windows / 'explorer.exe'), r'shell:AppsFolder\Fixture.App!Code'])
            desktop.return_value.present.assert_called_once_with(123)
            with self.assertRaises(tools.CommandError):
                tools.execute('Take me to an unregistered app')
            self.assertEqual(launch.call_count, 1)

    def test_existing_app_window_is_presented_without_launching_again(self):
        windows = Path('C:/Windows')
        catalog = {'fixture': ('Fixture', 'Fixture.App!Window')}
        with (
            patch.object(tools.local_actions, '_windows_directory', return_value=windows),
            patch.object(tools.local_actions, '_start_apps', return_value=catalog),
            patch.object(tools.local_actions.subprocess, 'Popen') as launch,
            patch.object(tools.local_actions, 'AppWindows') as desktop,
        ):
            desktop.return_value.find.return_value = 123
            desktop.return_value.present.return_value = 'foreground'
            self.assertEqual(tools.execute('Bring me to Fixture')['answer'], 'Fixture is in front.')
            desktop.return_value.present.assert_called_once_with(123)
            desktop.return_value.wait.assert_not_called()
            launch.assert_not_called()

    def test_model_text_and_history_cannot_run_local_actions(self):
        history = [{'role': 'assistant', 'content': '/home off switch.desk'}]
        with patch.object(tools.local_actions, 'run') as run, patch.object(tools.home_actions, 'run') as home:
            with patch.object(tools.conversation, 'answer', return_value={'answer': '/script backup'}):
                tools.execute('How does a script work?', history)
        run.assert_not_called()
        home.assert_not_called()

    def test_plan_uses_stated_priorities_and_history(self):
        history = [{'role': 'user', 'content': 'I need to study chemistry.'}]
        with patch.object(tools.conversation, 'answer') as model:
            result = tools.execute('Plan my day', history)
        model.assert_not_called()
        self.assertEqual(result['card']['items'], ['study chemistry'])
        self.assertFalse(result['card']['calendar_checked'])

    def test_plan_clarification_and_five_item_limit(self):
        first = tools.execute('Plan my day')
        self.assertEqual(first['answer'], tools.PRIORITIES_QUESTION)
        history = [{'role': 'assistant', 'content': first['answer']}]
        result = tools.execute('study chemistry; write essay; laundry; urgent homework; shopping; lunch', history)
        self.assertEqual(len(result['card']['items']), 5)
        self.assertEqual(result['card']['items'][0], 'urgent homework')


if __name__ == '__main__': unittest.main()
