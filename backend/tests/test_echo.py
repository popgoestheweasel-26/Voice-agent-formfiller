"""The assistant must not mistake its own voice, picked up by the microphone, for the user."""

from __future__ import annotations

from app.voice_ws import is_own_echo

QUESTION = ("I found two clients called Rahul Sharma. Did you mean Rahul Sharma from ABC Technologies, "
            "or Rahul Sharma from Sunrise Capital?")
# Roughly 7.5 seconds of speech at a normal speaking rate.
TOTAL = 7.5


def test_echo_of_the_words_playing_at_the_interruption_is_discarded():
    assert is_own_echo("Rahul Sharma from Sunrise Capital", QUESTION, 6.5, TOTAL)
    assert is_own_echo("or rahul sharma from sunrise capital", QUESTION, 7.5, TOTAL)


def test_a_misheard_word_in_the_echo_still_counts_as_echo():
    assert is_own_echo("Rahul Sharma from Sunrise Capitol", QUESTION, 7.0, TOTAL)


def test_user_choosing_an_option_from_earlier_in_the_question_is_kept():
    # The user interrupts near the end and answers with the first option: same words
    # appear in the reply, but not in what was playing when they spoke.
    assert not is_own_echo("Rahul Sharma from ABC Technologies", QUESTION, 6.5, TOTAL)
    assert not is_own_echo("The one from ABC Technologies please", QUESTION, 7.0, TOTAL)


def test_short_answers_are_never_treated_as_echo():
    for answer in ("yes", "the second one", "Sunrise Capital", "no"):
        assert not is_own_echo(answer, QUESTION, 7.0, TOTAL)


def test_unrelated_speech_is_kept():
    assert not is_own_echo("I had a meeting with Contoso about the bond issue", QUESTION, 4.0, TOTAL)


def test_without_a_playback_position_only_long_exact_repeats_count():
    # Browser voice: no timing, so the rule is stricter.
    assert is_own_echo("did you mean Rahul Sharma from ABC Technologies", QUESTION)
    assert not is_own_echo("Rahul Sharma from ABC Technologies", QUESTION)   # a 5-word answer
    assert not is_own_echo("yes Rahul Sharma but from the Sunrise office", QUESTION)


def test_nothing_to_compare_against():
    assert not is_own_echo("Rahul Sharma from Sunrise Capital", "", 1.0, 2.0)
    assert not is_own_echo("", QUESTION, 1.0, TOTAL)
    assert not is_own_echo("Rahul Sharma from Sunrise Capital", QUESTION, 1.0, 0)
