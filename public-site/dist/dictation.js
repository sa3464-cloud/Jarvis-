const dictationButton = document.getElementById('dictation');
const dictationStatus = document.getElementById('dictation-status');
const dictationInput = document.getElementById('question');
const SpeechRecognizer = window.SpeechRecognition || window.webkitSpeechRecognition;
const keyboardHint = 'You can also use the microphone on your phone keyboard.';
let activeRecognition;

function resetDictation(message) {
  activeRecognition = null;
  dictationButton.disabled = false;
  dictationButton.textContent = 'Dictate';
  dictationButton.setAttribute('aria-pressed', 'false');
  dictationStatus.textContent = message;
}

if (!window.isSecureContext || !SpeechRecognizer) {
  dictationButton.hidden = true;
  dictationStatus.textContent = keyboardHint;
} else {
  dictationButton.addEventListener('click', () => {
    if (activeRecognition) {
      activeRecognition.stop();
      dictationButton.disabled = true;
      return;
    }

    const recognition = new SpeechRecognizer();
    activeRecognition = recognition;
    recognition.lang = document.documentElement.lang || navigator.language;
    dictationButton.textContent = 'Stop dictation';
    dictationButton.setAttribute('aria-pressed', 'true');
    dictationStatus.textContent = 'Starting microphone…';
    recognition.onstart = () => {
      dictationStatus.textContent = 'Listening…';
    };
    let resultMessage = 'No speech was captured. Try again.';
    recognition.onresult = event => {
      const spoken = Array.from(event.results, result => result[0].transcript).join(' ').trim();
      if (!spoken) return;
      dictationInput.value = [dictationInput.value.trimEnd(), spoken]
        .filter(Boolean).join(' ').slice(0, dictationInput.maxLength);
      resultMessage = 'Review your message, then tap Send when ready.';
    };
    recognition.onerror = event => {
      resultMessage = event.error === 'not-allowed'
        ? 'Allow microphone access in your browser settings and try again.'
        : 'Dictation was interrupted. Try again.';
      resetDictation(resultMessage + ' ' + keyboardHint);
    };
    recognition.onend = () => {
      if (activeRecognition === recognition) resetDictation(resultMessage);
    };
    try {
      recognition.start();
    } catch {
      resetDictation('Could not start dictation. ' + keyboardHint);
    }
  });
  window.addEventListener('pagehide', () => activeRecognition?.abort());
}
