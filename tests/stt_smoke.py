"""Offline regression checks for speech recognition cleanup (no Whisper model needed). Run: python tests/stt_smoke.py"""
import pathlib, sys
from types import SimpleNamespace
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.modules.setdefault("mlx_whisper", SimpleNamespace(transcribe=None))
from linda.voice.stt import FAST_PROMPT, STT  # noqa: E402


def recognized(text, language="en", segments=None):
    result = {"text": text, "language": language}
    if segments is not None:
        result["segments"] = segments
    return result


def main():
    # ---- fast mode (default): one pass, language read from the text
    stt = STT({"model": "unused"})
    assert stt.mode == "fast"
    calls = []
    stt._run = lambda audio, lang: calls.append(lang) or recognized("Привет, какие у меня задачи?")
    assert stt.transcribe([]) == ("Привет, какие у меня задачи?", "ru")
    assert calls == ["en"]                                  # one pass only
    calls = []
    stt.transcribe([], hint="uz")
    assert calls == ["uz"]                                  # the UI language is passed as the token

    # junk: outros, subtitles credits, silence echoing the prompt, no-speech segments
    for junk in ("We'll see you next time.", "Thanks for watching!", "Субтитры сделал DimaTorzok", FAST_PROMPT):
        stt._run = lambda audio, lang, j=junk: recognized(j)
        assert stt.transcribe([])[0] == "", junk
    stt._run = lambda audio, lang: recognized(
        "unclear words", segments=[{"no_speech_prob": 0.9, "avg_logprob": -1.5}])
    assert stt.transcribe([])[0] == ""

    # ---- auto mode: Whisper picks the language; Uzbek mislabelled as a Turkic language gets a second pass
    stt = STT({"model": "unused", "language_mode": "auto"})
    calls = []
    def uzbek_retry(audio, lang):
        calls.append(lang)
        return recognized("salom", "tr") if lang is None else recognized("salom", "uz")
    stt._run = uzbek_retry
    assert stt.transcribe([]) == ("salom", "uz")
    assert calls == [None, "uz"]

    calls = []                                              # other languages: retry in the hint (or English)
    stt._run = lambda audio, lang: calls.append(lang) or recognized("bonjour", "fr")
    assert stt.transcribe([], hint="ru") == ("bonjour", "ru")
    assert calls == [None, "ru"]

    # ---- hint mode: trust the UI language, never retry
    stt = STT({"model": "unused", "language_mode": "hint"})
    calls = []
    stt._run = lambda audio, lang: calls.append(lang) or recognized("salom", "tr")
    assert stt.transcribe([], hint="uz") == ("salom", "uz") and calls == ["uz"]

    print("STT smoke checks passed")


if __name__ == "__main__":
    main()
