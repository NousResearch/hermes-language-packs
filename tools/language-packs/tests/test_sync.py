"""sync_language with the model calls faked: which keys get translated, reused, protected, skipped, deleted."""

import pytest
import yaml

import regenerate_desktop
import sync
from packs import CASE_SOURCES, english_hash, load_pack, load_state, save_pack, save_state

CONFIG = {"languages": {"de": {"name": "German"}}, "translator_model": "t", "judge_model": "j",
          "max_retries": 2, "batch_size": 40}


@pytest.fixture
def env(tmp_path, monkeypatch):
    tools, pack = tmp_path / "tools", tmp_path / "pack"
    (tools / "glossary").mkdir(parents=True)
    (tools / "glossary" / "_shared.yaml").write_text(yaml.safe_dump({"rules": ["keep placeholders"], "do_not_translate": ["Hermes"]}))
    monkeypatch.setattr(sync, "ROOT", tools)
    monkeypatch.setattr(sync, "PACK", pack)
    calls = {"translate": [], "judge": []}
    replies = {"text": lambda item: f"DE({item['english']})", "refuse": {}}

    def fake_translate(model, lang, name, items):
        calls["translate"].append([item["id"] for item in items])
        return {item["id"]: replies["text"](item) for item in items}, 0.0

    def fake_judge(model, lang, name, items):
        calls["judge"].append([item["id"] for item in items])
        return {i["id"]: replies["refuse"][i["translation"]] for i in items if i["translation"] in replies["refuse"]}, 0.0

    monkeypatch.setattr(sync, "_translate", fake_translate)
    monkeypatch.setattr(sync, "_judge", fake_judge)
    return pack, calls, replies


def surfaces(core=None, tui=None, cases=None):
    return {"core": core or {}, "tui": tui or {}, "desktop": {}, "web": {}, CASE_SOURCES: cases or {}}


@pytest.mark.parametrize("preview", [True, False])
def test_rejected_batch_checkpoints_only_after_live_run(env, monkeypatch, preview):
    pack, calls, replies = env
    replies["refuse"] = {"DE(Save)": "not German"}
    checkpoint = sync.ROOT / ".source-sha"
    checkpoint.write_text("a" * 40)
    (sync.ROOT / "config.yaml").write_text(yaml.safe_dump(dict(CONFIG, reference_languages=[])))
    monkeypatch.setattr(sync, "resolve", lambda core, ref: "b" * 40)
    monkeypatch.setattr(sync, "english", lambda core, sha: surfaces({"save": "Save"}))
    monkeypatch.setattr(sync.sys, "argv", ["sync", "--core", "."] + (["--dry-run"] if preview else []))
    with pytest.raises(SystemExit) as result:
        sync.main()
    assert result.value.code == 0
    assert checkpoint.read_text().strip() == ("a" if preview else "b") * 40
    assert len(calls["judge"]) == (0 if preview else 3)
    assert not load_pack(pack, "de", "core")


def run(pack, head, base, references=None):
    result = sync.sync_language("de", CONFIG, head, base, references or {}, dry_run=False)
    return result, load_pack(pack, "de", "core"), load_pack(pack, "de", "tui")


def test_translates_only_what_changed_and_leaves_the_rest(env):
    pack, calls, _ = env
    save_pack(pack, "de", "core", {"keep": "bleibt", "edit": "alt"})
    base = surfaces({"keep": "Keep", "edit": "Old"})
    head = surfaces({"keep": "Keep", "edit": "New", "new": "Fresh"})
    result, core, _ = run(pack, head, base)
    assert core == {"keep": "bleibt", "edit": "DE(New)", "new": "DE(Fresh)"}
    assert set(result.translated) == {"core:edit", "core:new"}


def test_changed_english_carries_the_old_pair_as_context(env):
    pack, _, replies = env
    seen = {}
    replies["text"] = lambda item: seen.setdefault("previous", item.get("previous")) or "x"
    save_pack(pack, "de", "core", {"edit": "alt"})
    run(pack, surfaces({"edit": "New"}), surfaces({"edit": "Old"}))
    assert seen["previous"] == {"english": "Old", "translation": "alt"}


def test_same_english_elsewhere_is_reused_without_a_model_call(env):
    pack, calls, _ = env
    save_pack(pack, "de", "core", {"a": "Abbrechen"})
    head = surfaces({"a": "Cancel"}, {"b": "Cancel"})
    result, _, tui = run(pack, head, surfaces({"a": "Cancel"}))
    assert tui == {"b": "Abbrechen"} and result.reused == {"tui:b": "Abbrechen"} and calls["translate"] == []


def test_a_human_fix_survives_until_the_english_changes(env):
    pack, calls, _ = env
    # A person fixed the German against the English as it is now, though the English moved since the last sync.
    save_pack(pack, "de", "core", {"k": "von Hand"})
    save_state(pack, "de", {"core:k": english_hash("Same")})
    _, core, _ = run(pack, surfaces({"k": "Same"}), surfaces({"k": "Older"}))
    assert core == {"k": "von Hand"} and calls["translate"] == []
    # The English changes again: the machine version replaces it and the protection is dropped.
    _, core, _ = run(pack, surfaces({"k": "Different"}), surfaces({"k": "Same"}))
    assert core == {"k": "DE(Different)"} and load_state(pack, "de") == {}


def test_refused_after_retries_is_skipped_and_absent(env):
    pack, calls, replies = env
    replies["text"] = lambda item: "{wrong}"   # fails the placeholder check every time
    result, core, _ = run(pack, surfaces({"k": "Hello {name}"}), surfaces())
    assert core == {} and "core:k" in result.skipped and result.check_failures == 3 and calls["judge"] == []


def test_judge_refusal_is_retried_then_accepted(env):
    pack, calls, replies = env
    attempts = iter(["Schlecht", "Gut"])
    replies["text"] = lambda item: next(attempts)
    replies["refuse"] = {"Schlecht": "wrong tone"}
    result, core, _ = run(pack, surfaces({"k": "Hello"}), surfaces())
    assert core == {"k": "Gut"} and result.judge_failures == 1 and result.attempts["core:k"] == 2


def test_a_refused_retranslation_drops_the_outdated_one(env):
    pack, _, replies = env
    replies["text"] = lambda item: "{wrong}"
    save_pack(pack, "de", "core", {"k": "alte Übersetzung"})
    result, core, _ = run(pack, surfaces({"k": "New {name}"}), surfaces({"k": "Old {name}"}))
    # Better English than a translation of text that no longer exists.
    assert core == {} and "core:k" in result.skipped


def test_a_skipped_key_is_retried_next_run(env):
    pack, _, replies = env
    replies["text"] = lambda item: ""
    run(pack, surfaces({"k": "Hello"}), surfaces({"k": "Hello"}))
    replies["text"] = lambda item: "Hallo"
    _, core, _ = run(pack, surfaces({"k": "Hello"}), surfaces({"k": "Hello"}))
    assert core == {"k": "Hallo"}


def test_deleted_english_leaves_the_pack(env):
    pack, _, _ = env
    save_pack(pack, "de", "core", {"gone": "weg", "stay": "da"})
    save_state(pack, "de", {"core:gone": "h"})
    result, core, _ = run(pack, surfaces({"stay": "Stay"}), surfaces({"gone": "Gone", "stay": "Stay"}))
    assert core == {"stay": "da"} and result.deleted == ["core:gone"] and load_state(pack, "de") == {}


def test_locale_only_redesign_wording_tracks_underlying_english(env):
    pack, calls, _ = env
    key = "redesign.catalog.agents.close"
    save_pack(pack, "de", "desktop", {"agents.close": "Schließen", key: "Zumachen"})
    base = surfaces() | {"desktop": {"agents.close": "Close"}}
    run(pack, base, base)
    assert load_pack(pack, "de", "desktop")[key] == "Zumachen"
    assert not calls["translate"]

    head = surfaces() | {"desktop": {"agents.close": "Exit"}}
    result, _, _ = run(pack, head, base)
    assert result.deleted == [f"desktop:{key}"]
    assert load_pack(pack, "de", "desktop") == {"agents.close": "DE(Exit)"}
    assert sum(map(len, calls["translate"])) == 1


def test_desktop_export_fills_only_missing_keys_and_keeps_the_slot(env):
    pack, _, _ = env
    save_pack(pack, "de", "desktop", {"agents.close": "Schließen"})
    head = {"agents.close": "Close", "sidebar.projects.branchOffBase": "branch off {0}", "statusStack.from": "from {0}"}
    exported = {"agents.close": "Zu", "sidebar.projects.branchOffBase": "abzweigen von {0}", "statusStack.from": "von"}
    stats = regenerate_desktop.merge("de", exported, head, {})
    assert load_pack(pack, "de", "desktop") == {"agents.close": "Schließen", "sidebar.projects.branchOffBase": "abzweigen von {0}"}
    assert stats == {"exported": 3, "added": 1, "invalid": 1, "untracked": 0, "kept": 0}


def test_imported_desktop_copy_new_to_the_english_is_not_retranslated(env):
    pack, calls, _ = env
    key = "sidebar.projects.branchOffBase"
    save_pack(pack, "de", "desktop", {key: "abzweigen von {0}"})
    result, _, _ = run(pack, surfaces() | {"desktop": {key: "branch off {0}"}}, surfaces())
    assert load_pack(pack, "de", "desktop") == {key: "abzweigen von {0}"}
    assert not calls["translate"] and not result.deleted


def test_reference_languages_reach_the_prompt(env):
    pack, _, replies = env
    seen = {}
    replies["text"] = lambda item: seen.setdefault("refs", item.get("references")) or "x"
    run(pack, surfaces({"k": "Hello"}), surfaces(), references={"fr": {"core:k": "Bonjour"}})
    assert seen["refs"] == {"fr": "Bonjour"}


COUNT = '{"arity": 1, "rows": ["0 jobs", "1 job", "2 jobs"]}'
CASES = {"cron.count#0:one": "{0} Auftrag", "cron.count#*": "{0} Aufträge"}


def test_case_lines_follow_their_function_english(env):
    pack, calls, _ = env
    save_pack(pack, "de", "desktop", dict(CASES))
    same = surfaces(cases={"cron.count": COUNT})
    run(pack, same, same)
    assert load_pack(pack, "de", "desktop") == CASES and not calls["translate"]
    # The English wording or conditions change: the cases go, so Desktop shows the new English.
    changed = surfaces(cases={"cron.count": COUNT.replace("jobs", "tasks")})
    result, _, _ = run(pack, changed, same)
    assert load_pack(pack, "de", "desktop") == {} and sorted(result.deleted) == sorted(f"desktop:{k}" for k in CASES)
    assert not calls["translate"]


def test_case_lines_go_with_their_function_and_stay_when_marked_by_hand(env):
    pack, _, _ = env
    save_pack(pack, "de", "desktop", dict(CASES))
    run(pack, surfaces(cases={"profiles.count": COUNT}), surfaces(cases={"cron.count": COUNT}))
    assert load_pack(pack, "de", "desktop") == {}

    new = COUNT.replace("jobs", "tasks")
    save_pack(pack, "de", "desktop", dict(CASES))
    save_state(pack, "de", {f"desktop:{k}": english_hash(new) for k in CASES})
    run(pack, surfaces(cases={"cron.count": new}), surfaces(cases={"cron.count": COUNT}))
    assert load_pack(pack, "de", "desktop") == CASES


def test_desktop_export_adds_a_function_s_cases_whole_and_never_over_other_wording(env):
    pack, _, _ = env
    cases = {"cron.count": COUNT, "agents.toolsCount": COUNT, "profiles.count": COUNT, "zones.tabCount": COUNT}
    save_pack(pack, "de", "desktop", {"agents.toolsCount": "{0} Werkzeuge", "profiles.count": "{0} Aufträge",
                                      "zones.tabCount#*": "{0} Tabs"})
    exported = {
        **CASES,
        "agents.toolsCount#0:one": "{0} Tool", "agents.toolsCount#*": "{0} Tools",  # the pack words it otherwise
        "profiles.count#0:one": "{0} Profil", "profiles.count#*": "{0} Aufträge",   # same default as the pack
        "zones.tabCount#0:one": "{0} Tab",                                           # the pack has its own cases
        "unknown.count#*": "{0} x",                                                  # no such English
        "skills.count#0:few": "{0} Skills",                                          # follows template English
    }
    stats = regenerate_desktop.merge("de", exported, {"skills.count": "{0} skills"}, cases)
    after = load_pack(pack, "de", "desktop")
    assert {k: after[k] for k in CASES} == CASES
    assert after["agents.toolsCount"] == "{0} Werkzeuge" and "agents.toolsCount#*" not in after
    assert after["profiles.count#0:one"] == "{0} Profil" and after["profiles.count"] == "{0} Aufträge"
    assert "zones.tabCount#0:one" not in after and "unknown.count#*" not in after and "skills.count#0:few" in after
    assert stats["kept"] == 3 and stats["untracked"] == 1


def test_desktop_export_refuses_a_case_set_with_one_bad_line(env):
    pack, _, _ = env
    exported = {"cron.count#*": "{0} Aufträge", "cron.count#1:one": "{1} Auftrag"}  # the function takes one argument
    stats = regenerate_desktop.merge("de", exported, {}, {"cron.count": COUNT})
    assert load_pack(pack, "de", "desktop") == {} and stats["invalid"] == 2


def test_case_lines_are_never_judged_without_fingerprints(env):
    pack, _, _ = env
    save_pack(pack, "de", "desktop", dict(CASES))
    without = surfaces()
    del without[CASE_SOURCES]
    for head, base in ((surfaces(), surfaces(cases={"cron.count": COUNT})), (without, surfaces(cases={"cron.count": COUNT}))):
        with pytest.raises(RuntimeError, match="fingerprints"):
            run(pack, head, base)
        assert load_pack(pack, "de", "desktop") == CASES


def test_the_summary_names_functions_whose_cases_were_removed(env):
    pack, _, _ = env
    save_pack(pack, "de", "desktop", dict(CASES))
    result, _, _ = run(pack, surfaces(cases={"cron.count": COUNT.replace("jobs", "tasks")}), surfaces(cases={"cron.count": COUNT}))
    total = {k: len(getattr(result, k)) for k in ("translated", "reused", "skipped", "deleted")}
    summary = sync._summary("a" * 40, "b" * 40, {"de": result}, total, 0.0)
    assert "cases removed because their English changed (1 functions" in summary and "- `de` `cron.count`" in summary
