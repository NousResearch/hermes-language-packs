import pytest

from checks import check, check_case


@pytest.mark.parametrize("english,translation", [
    ("⚠️ Did not connect: {names}", "⚠️ Nicht verbunden: {names}"),
    ("Type /logs and report.", "Geben Sie /logs ein und melden Sie es."),
    ("Usage: `/resume <session name>`", "Verwendung: `/resume <Sitzungsname>`"),   # example argument may be translated
    ("Use `/title My Session` to name it", "Verwenden Sie `/title Meine Sitzung`"),
    (" only", "만"),                                                                 # suffix without leading space
    ("{0} · {1}/mo", "{0} · {1}/Monat"),
    ("  [o]nce  |  [s]ession", "  [o]nce  |  [s]itzung"),
    ("  ", "  "),
])
def test_accepts(english, translation):
    assert check(english, translation) == []


@pytest.mark.parametrize("english,translation,fragment", [
    ("{turns} more turns", "Noch {runden} Runden", "placeholders differ"),
    ("{turns} more turns", "Noch Runden", "placeholders differ"),
    ("{0} of {1}", "{0} von", "positional placeholders differ"),
    ("Run `hermes doctor`", "Führen Sie `hermes diagnose` aus", "code"),
    ("Type /logs now", "Geben Sie /protokolle ein", "slash commands"),
    ("Line one.\nLine two.", "Zeile eins. Zeile zwei.", "line breaks"),
    ("Hello", "Hallo\\n", "literal"),
    ("    indented", "indented", "indentation"),
    ("Hello", "", "empty"),
    ("Hello", None, "not text"),
    ("Hi", "x" * 200, "too long"),
])
def test_refuses(english, translation, fragment):
    problems = check(english, translation)
    assert problems and any(fragment in p for p in problems), problems


FUNCTION = '{"arity": 2, "rows": []}'


@pytest.mark.parametrize("key,text", [
    ("k#*", "{0} Dateien in {1}"),
    ("k#0:one", "1 Datei"),
    ("k#0=0&1:none", "Keine Dateien"),
    ("k#1:few&0:other", "{1}"),
])
def test_case_lines_accepted(key, text):
    assert check_case(FUNCTION, key, text) == []


@pytest.mark.parametrize("source,key,text,fragment", [
    (FUNCTION, "k#٣=1", "x", "unknown case"),
    (FUNCTION, "k#*", "{٣}", "positional"),
    (FUNCTION, "k#*", "{name}", "positional"),
    (FUNCTION, "k#0>1", "x", "unknown case"),
    (FUNCTION, "k#0:plural", "x", "unknown case"),
    (FUNCTION, "k#2:one", "x", "out of range"),
    (FUNCTION, "k#*", "{2} x", "out of range"),
    ("{0} files", "k#0:one&1:none", "x", "out of range"),   # a template's arguments are the ones it names
    (FUNCTION, "k#*", "  ", "empty"),
    (FUNCTION, "k", "x", "not a case line"),
])
def test_case_lines_refused(source, key, text, fragment):
    assert any(fragment in problem for problem in check_case(source, key, text))
