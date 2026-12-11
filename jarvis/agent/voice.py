"""Server-only voice providers. No third-party Python dependencies."""
from array import array
import io
import json
import os
import re
import secrets
import subprocess
import wave
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

ROOT = Path(__file__).resolve().parents[1]
MAX_AUDIO = 12 * 1024 * 1024
MAX_TEXT = 4000
MAX_OUTPUT = 20 * 1024 * 1024
FISH_TTS_MODEL = 's2.1-pro-free'


class SpeechFallback(RuntimeError):
    """Use the installed Windows voice if cloud speech is unavailable."""


class ElevenLabsQuotaError(SpeechFallback):
    """ElevenLabs cannot process the voice request with the available credits."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class WindowsSpeechError(RuntimeError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def settings():
    values = {}
    path = ROOT / '.env'
    if path.is_file():
        for line in path.read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                key, value = line.split('=', 1)
                values[key.strip()] = value.strip().strip('\"\'')
    return {**values, **os.environ}


def configured():
    return bool(settings().get('ELEVENLABS_API_KEY'))


def _output_provider(config):
    return config.get('JARVIS_TTS_PROVIDER', 'elevenlabs').strip().lower() or 'elevenlabs'


def output_status():
    config = settings()
    provider = _output_provider(config)
    if provider == 'fish_audio':
        ready = bool(config.get('FISH_API_KEY') and config.get('FISH_AUDIO_REFERENCE_ID'))
    else:
        ready = provider == 'elevenlabs' and bool(config.get('ELEVENLABS_API_KEY'))
    return {'tts_provider': provider if provider in ('fish_audio', 'elevenlabs') else 'unavailable',
            'tts_configured': ready}


def _request(path, body, content_type, accept):
    key = settings().get('ELEVENLABS_API_KEY')
    if not key:
        raise RuntimeError('ElevenLabs key missing. Set ELEVENLABS_API_KEY in jarvis/.env.')
    request = Request('https://api.elevenlabs.io' + path, data=body, headers={
        'xi-api-key': key, 'Content-Type': content_type, 'Accept': accept,
    }, method='POST')
    try:
        with urlopen(request, timeout=60) as response:
            result = response.read(MAX_OUTPUT + 1)
            if len(result) > MAX_OUTPUT:
                raise RuntimeError('ElevenLabs response exceeded the size limit.')
            return result
    except HTTPError as error:
        codes = ()
        try:
            with error:
                payload = json.loads(error.read(16384))
            detail = payload.get('detail', payload)
            if isinstance(detail, dict):
                codes = (detail.get('status'), detail.get('code'))
        except (ValueError, AttributeError, OSError):
            pass
        if error.code == 402 or 'quota_exceeded' in codes or 'insufficient_credits' in codes:
            raise ElevenLabsQuotaError('ElevenLabs credits are unavailable. Check your usage and API key credit limit.') from None
        if 'api_key_id_used_as_api_key' in codes:
            raise RuntimeError('The configured ElevenLabs value is a key ID. Replace it with the secret API key in jarvis/.env.') from None
        if 'missing_permissions' in codes or 'insufficient_permissions' in codes:
            feature = 'Speech to Text' if path == '/v1/speech-to-text' else 'Text to Speech'
            raise RuntimeError(f'The ElevenLabs API key needs the {feature} permission.') from None
        messages = {401: 'ElevenLabs rejected the key.', 403: 'ElevenLabs permission denied.',
                    429: 'ElevenLabs rate limit reached.'}
        raise RuntimeError(messages.get(error.code, f'ElevenLabs returned HTTP {error.code}.')) from None
    except (URLError, TimeoutError, OSError):
        raise RuntimeError('ElevenLabs unavailable. Check your connection and try again.') from None


def pcm_wave(pcm, sample_rate=16000):
    """Wrap signed 16-bit mono PCM in a WAV container."""
    if not pcm or len(pcm) % 2:
        raise ValueError('Invalid PCM audio.')
    output = io.BytesIO()
    with wave.open(output, 'wb') as recording:
        recording.setparams((1, 2, sample_rate, 0, 'NONE', 'not compressed'))
        recording.writeframes(pcm)
    return output.getvalue()


def _fish_speech(config, text, wav):
    key = config.get('FISH_API_KEY')
    reference_id = config.get('FISH_AUDIO_REFERENCE_ID')
    if not key:
        raise SpeechFallback('Fish Audio key missing. Set FISH_API_KEY in jarvis/.env.')
    if not reference_id:
        raise SpeechFallback('Fish Audio voice missing. Set FISH_AUDIO_REFERENCE_ID in jarvis/.env.')
    body = {'text': text, 'reference_id': reference_id, 'format': 'pcm' if wav else 'mp3'}
    if wav:
        body['sample_rate'] = 16000
    request = Request('https://api.fish.audio/v1/tts', data=json.dumps(body).encode(),
                      headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json',
                               'model': FISH_TTS_MODEL}, method='POST')
    try:
        with build_opener(NoRedirect()).open(request, timeout=60) as response:
            audio = response.read(MAX_OUTPUT + 1)
            mime = response.headers.get_content_type()
    except HTTPError as error:
        error.close()
        messages = {
            401: 'Fish Audio rejected the API key.',
            402: 'Fish Audio speech credit is unavailable.',
            403: 'Fish Audio denied access to this voice or model.',
            404: 'Fish Audio could not find the configured voice.',
            429: 'Fish Audio reached its rate limit.',
        }
        raise SpeechFallback(messages.get(error.code, f'Fish Audio returned HTTP {error.code}.')) from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise SpeechFallback('Fish Audio could not complete the speech request.') from None
    if not audio or len(audio) > MAX_OUTPUT or not (mime.startswith('audio/') or mime == 'application/octet-stream'):
        raise SpeechFallback('Fish Audio did not return usable audio.')
    if wav:
        if len(audio) % 2:
            raise SpeechFallback('Fish Audio returned incomplete PCM audio.')
        return pcm_wave(audio)
    return audio


def speak(text, *, approved=False, wav=False, local=False):
    if not approved:
        raise PermissionError('Enable voice for this session before generating speech.')
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise ValueError(f'Speech text must contain 1–{MAX_TEXT} characters.')
    if local:
        return speak_locally(text)
    config = settings()
    provider = _output_provider(config)
    if provider == 'fish_audio':
        return _fish_speech(config, text, wav)
    if provider != 'elevenlabs':
        raise SpeechFallback('JARVIS_TTS_PROVIDER must be fish_audio or elevenlabs.')
    # Eldrin — Crisp British Baritone, a male British English voice.
    voice = config.get('ELEVENLABS_VOICE_ID', '6WwXjDDEMyNmFG95zycZ')
    body = json.dumps({'text': text, 'model_id': config.get('ELEVENLABS_TTS_MODEL', 'eleven_multilingual_v2')}).encode()
    audio_format = 'pcm_16000' if wav else 'mp3_44100_128'
    accept = 'audio/pcm' if wav else 'audio/mpeg'
    audio = _request('/v1/text-to-speech/' + quote(voice, safe='') + '?output_format=' + audio_format,
                     body, 'application/json', accept)
    return pcm_wave(audio) if wav else audio


def _windows_speech(script, input_bytes, failure_message, timeout):
    if os.name != 'nt':
        raise RuntimeError('The built-in speech fallback requires Windows.')

    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    powershell /= 'System32/WindowsPowerShell/v1.0/powershell.exe'
    setup = '''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
'''
    try:
        result = subprocess.run(
            [str(powershell), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', setup + script],
            input=input_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        raise WindowsSpeechError('timeout', failure_message) from None
    except OSError:
        raise WindowsSpeechError('launch', failure_message) from None
    if result.returncode:
        reason = 'missing_recognizer' if b'JARVIS_NO_RECOGNIZER' in result.stderr else 'engine'
        raise WindowsSpeechError(reason, failure_message)
    return result.stdout


def speak_locally(text):
    """Render a WAV with the installed Windows voice, entirely in memory."""
    unavailable = 'The built-in Windows voice could not generate audio.'
    # User text is passed on stdin, separate from the PowerShell command.
    script = '''
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$audio = New-Object System.IO.MemoryStream
try {
    $voice.SetOutputToWaveStream($audio)
    $voice.Speak([Console]::In.ReadToEnd())
    $voice.SetOutputToNull()
    $audio.WriteTo([Console]::OpenStandardOutput())
} finally {
    $voice.Dispose()
    $audio.Dispose()
}
'''
    audio = _windows_speech(script, text.encode('utf-8', errors='replace'), unavailable, timeout=20)
    if audio[:4] != b'RIFF' or audio[8:12] != b'WAVE':
        raise RuntimeError(unavailable)
    return audio


def _speech_retry_wav(samples):
    """Give quiet audio a second pass with bounded gain."""
    pcm = array('h')
    pcm.frombytes(samples)
    peak = max(map(abs, pcm))
    if 0 < peak < 12000:
        gain = min(24, 12000 / peak)
        pcm = array('h', (round(sample * gain) for sample in pcm))
    return pcm_wave(pcm.tobytes() + b'\0\0' * 12000)


def listen_locally(audio, *, approved=False, wake_sensitivity=None):
    """Recognize a short 16 kHz mono WAV with the installed Windows recognizer."""
    if not approved:
        raise PermissionError('Enable voice for this session before transcribing audio.')
    invalid = 'Local transcription requires mono, 16-bit, 16 kHz WAV audio up to 31 seconds long.'
    try:
        with wave.open(io.BytesIO(audio), 'rb') as recording:
            frames = recording.getnframes()
            if (recording.getnchannels(), recording.getsampwidth(), recording.getframerate()) != (1, 2, 16000):
                raise ValueError(invalid)
            if not 0 < frames <= 31 * 16000:
                raise ValueError(invalid)
            samples = recording.readframes(frames)
    except (wave.Error, EOFError):
        raise ValueError(invalid) from None
    if len(samples) != frames * 2:
        raise ValueError(invalid)
    peak = max(map(abs, array('h', samples)))
    if peak < 24:
        return ''
    # WAV input supplies a finite stream. The extra silence lets SAPI close
    # the phrase even when the client trimmed the recording tightly.
    recording = pcm_wave(samples + b'\0\0' * 12000)
    budget = min(15, 5 + frames / 16000)

    script = '''
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try {
    $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new()
} catch {
    $installed = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()
    if ($installed.Count -eq 0) {
        [Console]::Error.WriteLine('JARVIS_NO_RECOGNIZER')
        exit 1
    }
    $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($installed[0].Id)
}
$audio = [System.IO.MemoryStream]::new()
try {
    [Console]::OpenStandardInput().CopyTo($audio)
    $audio.Position = 0
    $engine.SetInputToWaveStream($audio)
    $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    $engine.BabbleTimeout = [timespan]::FromMilliseconds(1600)
    $engine.EndSilenceTimeout = [timespan]::FromMilliseconds(650)
    $engine.EndSilenceTimeoutAmbiguous = [timespan]::FromMilliseconds(700)
    $result = $engine.Recognize([timespan]::FromMilliseconds(1200))
    if ($result) { [Console]::Write($result.Text) }
} finally {
    $engine.Dispose()
    $audio.Dispose()
}
'''
    unavailable = 'Windows could not process this recording. Try a short sentence, or type your question.'
    if wake_sensitivity is not None:
        threshold = .85 - .45 * max(0., min(1., wake_sensitivity))
        grammar = '''$builder = [System.Speech.Recognition.GrammarBuilder]::new()
    $builder.Culture = $engine.RecognizerInfo.Culture
    $builder.Append([System.Speech.Recognition.Choices]::new([string[]]@('Jarvis', 'Hey Jarvis')))
    $engine.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))'''
        script = script.replace('$engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())', grammar)
        script = script.replace('if ($result)', f'if ($result -and $result.Confidence -ge {threshold:.3f})')
        script = script.replace('FromMilliseconds(1200)', 'FromMilliseconds(2500)')
        try:
            return _windows_speech(script, recording, unavailable, timeout=12).decode('utf-8').strip()
        except WindowsSpeechError as error:
            if error.reason == 'timeout':
                return ''
            raise RuntimeError(_recognition_message(error)) from None
    try:
        result = _windows_speech(script, recording, unavailable, timeout=budget)
        transcript = result.decode('utf-8').strip()
        if transcript:
            return transcript
    except WindowsSpeechError as error:
        if error.reason == 'timeout':
            return ''
        if error.reason != 'engine':
            raise RuntimeError(_recognition_message(error)) from None
    if peak >= 12000:
        return ''
    try:
        result = _windows_speech(script, _speech_retry_wav(samples), unavailable, timeout=budget)
    except WindowsSpeechError as retry:
        if retry.reason == 'timeout':
            return ''
        raise RuntimeError(_recognition_message(retry)) from None
    return result.decode('utf-8').strip()


def _recognition_message(error):
    return {
        'launch': 'JARVIS could not start Windows transcription. You can still type a question.',
        'missing_recognizer': 'Windows has no offline speech recognizer installed. You can still type a question.',
    }.get(error.reason, str(error))


def transcription_provider(config=None):
    if config is None:
        config = settings()
    if config.get('DEEPGRAM_API_KEY', '').strip():
        return 'Deepgram'
    if config.get('GROQ_API_KEY', '').strip():
        return 'Groq Whisper'
    return 'ElevenLabs' if config.get('ELEVENLABS_API_KEY', '').strip() else 'Windows'


def _deepgram_transcript(config, audio, mime):
    model = config.get('DEEPGRAM_STT_MODEL', '').strip() or 'nova-3'
    language = config.get('DEEPGRAM_STT_LANGUAGE', '').strip() or 'en'
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', model) or not re.fullmatch(r'[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{2,8})*', language):
        raise RuntimeError('Check the Deepgram model and language in jarvis/.env.')
    query = urlencode({'model': model, 'language': language, 'smart_format': 'true'})
    request = Request('https://api.deepgram.com/v1/listen?' + query, data=audio, headers={
        'Authorization': 'Token ' + config['DEEPGRAM_API_KEY'].strip(), 'Content-Type': mime,
        'Accept': 'application/json',
    })
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError
        alternatives = json.loads(raw)['results']['channels'][0]['alternatives']
        candidate = alternatives[0] if alternatives else {'transcript': ''}
        text = candidate['transcript'].strip()
        confidence = candidate.get('confidence', 1)
        if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
            raise ValueError
        uncertain = bool(text) and confidence < .5
        return {'text': '' if uncertain else text, 'provider': 'Deepgram', 'uncertain': uncertain}
    except HTTPError as error:
        code = error.code
        error.close()
        message = ('Deepgram denied access. Check the API key and project permissions.' if code in (401, 403)
                   else f'Deepgram transcription returned HTTP {code}.')
        raise RuntimeError(message) from None
    except (URLError, OSError):
        raise RuntimeError('Deepgram transcription is unavailable.') from None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise RuntimeError('Deepgram returned an invalid transcript.') from None


def _groq_transcript(config, part):
    fields = {'model': config.get('GROQ_STT_MODEL') or 'whisper-large-v3',
              'response_format': 'verbose_json', 'temperature': '0'}
    language = config.get('GROQ_STT_LANGUAGE', 'en').strip().lower()
    if language != 'auto':
        if not re.fullmatch(r'[a-z]{2}', language):
            raise ValueError('Use a two-letter Groq transcription language code, or auto.')
        fields['language'] = language
    if prompt := config.get('GROQ_STT_PROMPT', 'JARVIS, ElevenLabs, Groq, Ollama').strip():
        fields['prompt'] = prompt[:400]
    body, content_type = part(fields)
    request = Request('https://api.groq.com/openai/v1/audio/transcriptions', data=body, headers={
        'Authorization': 'Bearer ' + config['GROQ_API_KEY'].strip(), 'Content-Type': content_type,
        'Accept': 'application/json',
    })
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError()
        result = json.loads(raw)
        text = result['text'].strip()
        segments = result.get('segments') or []
        uncertain = bool(segments) and all(
            segment.get('no_speech_prob', 0) > .6 or segment.get('avg_logprob', 0) < -1.0
            or segment.get('compression_ratio', 0) > 2.4 for segment in segments)
        return {'text': '' if uncertain else text, 'provider': 'Groq Whisper', 'uncertain': uncertain}
    except (HTTPError, URLError, OSError, AttributeError, ValueError, TypeError, KeyError):
        raise RuntimeError('Groq transcription is unavailable. Check the API key or try again.') from None


def listen(audio, mime='audio/webm', *, approved=False, details=False, deepgram_only=False):
    if not approved:
        raise PermissionError('Approve cloud speech recognition before transcription.')
    extensions = {'audio/webm': 'webm', 'audio/ogg': 'ogg', 'audio/mp4': 'mp4', 'audio/wav': 'wav', 'audio/mpeg': 'mp3'}
    mime = mime.split(';', 1)[0].strip().lower()
    if mime not in extensions or not audio or len(audio) > MAX_AUDIO:
        raise ValueError('Audio must be a supported recording under 12 MB.')
    config = settings()
    provider = transcription_provider(config)
    if deepgram_only and provider != 'Deepgram':
        raise RuntimeError('Set DEEPGRAM_API_KEY on the Windows assistant to use dictation.')
    if provider == 'Deepgram':
        result = _deepgram_transcript(config, audio, mime)
        return result if details else result['text']

    def multipart(fields):
        boundary = 'jarvis' + secrets.token_hex(16)
        prefix = ''.join(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
                         for name, value in fields.items())
        header = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="recording.{extensions[mime]}"\r\n'
                  f'Content-Type: {mime}\r\n\r\n')
        return ((prefix + header).encode() + audio + f'\r\n--{boundary}--\r\n'.encode(),
                f'multipart/form-data; boundary={boundary}')

    if provider == 'Groq Whisper':
        try:
            result = _groq_transcript(config, multipart)
            return result if details else result['text']
        except RuntimeError:
            if not config.get('ELEVENLABS_API_KEY'):
                raise
    model = config.get('ELEVENLABS_STT_MODEL', 'scribe_v2')
    if not re.fullmatch(r'[a-zA-Z0-9_]+', model):
        raise ValueError('Invalid transcription model configuration.')
    language = config.get('ELEVENLABS_STT_LANGUAGE', 'eng').strip().lower()
    fields = {'model_id': model, 'tag_audio_events': 'false'}
    if language != 'auto':
        if not re.fullmatch(r'[a-z]{2,3}', language):
            raise ValueError('Use a two- or three-letter transcription language code, or auto.')
        fields['language_code'] = language
    body, content_type = multipart(fields)
    try:
        result = json.loads(_request('/v1/speech-to-text', body, content_type, 'application/json'))
        text = result['text']
        if not isinstance(text, str):
            raise ValueError()
        return {'text': text, 'provider': 'ElevenLabs', 'uncertain': False} if details else text
    except (ValueError, KeyError, TypeError):
        raise RuntimeError('ElevenLabs returned an invalid transcript.') from None
