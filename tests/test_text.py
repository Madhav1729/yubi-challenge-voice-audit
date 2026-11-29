import pytest

from voice_audit.text import (compact_runs, find_pan, fold_spoken_digits, is_aadhaar, is_card, is_negated,
                              luhn_valid, mask, verhoeff_check_digit, verhoeff_valid)


def test_verhoeff_roundtrip_and_single_digit_error_detection():
    body = "23456789012"
    full = body + verhoeff_check_digit(body)
    assert verhoeff_valid(full) and is_aadhaar(full)
    for i in range(12):  # Verhoeff catches every single-digit substitution
        for d in "0123456789":
            if d != full[i]:
                assert not verhoeff_valid(full[:i] + d + full[i + 1:])


def test_aadhaar_cannot_start_with_0_or_1():
    for first in "01":
        body = first + "3456789012"
        assert not is_aadhaar(body + verhoeff_check_digit(body))


def test_luhn():
    assert luhn_valid("4111111111111111") and is_card("4111111111111111")
    assert not luhn_valid("4111111111111112")
    assert not is_card("4111")  # too short to be a card


def test_spoken_digits_and_separator_obfuscation():
    assert fold_spoken_digits("nine eight double five triple zero") == "9 8 5 5 0 0 0"
    assert "987654321098" in compact_runs("the number is 9876-5432 1098, thanks")
    assert "abcpk1234d" in compact_runs("PAN A B C P K 1 2 3 4 D")
    assert find_pan("abcpk1234d") == "abcpk1234d"
    assert find_pan("abcxk1234d") is None  # 4th char must be a valid holder type


def test_runs_do_not_glue_ordinary_words():
    assert compact_runs("please pay twenty thousand by friday") == []
    assert compact_runs("card ending in 4321") == ["4321"]


@pytest.mark.parametrize("text, phrase, expected", [
    ("we will not send anyone to your home", "send", True),
    ("nobody will tell your family", "tell", True),
    ("if you do not pay we will send people", "send", False),
    ("if you don't pay, we will send people", "send", False),
    ("I won't lie, we will send someone", "send", False),
    ("paise nahi diye toh hum ghar aa jayenge", "ghar", False),
])
def test_negation_scope(text, phrase, expected):
    assert is_negated(text, text.index(phrase)) is expected


def test_mask_keeps_only_tail():
    assert mask("234567890123") == "**********23"
