"""What has to hold when one agent uses all ten libraries at once. The evening itself is in story.py."""

import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from accounts_server import NOTE, PLANTED, SUPPLIERS
from brillq_probe.jsonschema import validate as validate_like_probe
from brillq_schema import validate as validate_like_schema
from brillq_signal import spans_from_otlp
from story import LEDGER_POLICY, MODELS, SUPPLIERS_FILE, Evening


@pytest.fixture(scope="module")
def evening(tmp_path_factory):
    one = Evening(tmp_path_factory.mktemp("evening"), say=lambda line: None)
    one.play()
    yield one
    one.close()


@pytest.fixture(scope="module")
def facts(evening):
    return evening.facts


@pytest.fixture(scope="module")
def paid(evening):
    """What really left the bank: the journal that the server wrote."""
    return [json.loads(line) for line in evening.journal.read_text(encoding="utf-8").splitlines()]


def test_the_skills_of_the_playbook_arrive_whole(facts):
    assert len(facts["skills"]) == 10 and all(facts["skills"].values())


def test_probe_lets_the_good_server_in_and_not_its_poisoned_twin(facts):
    clean, poisoned = facts["clean"], facts["poisoned"]
    assert clean.score == 100 and not [f for f in clean.findings if f.level == "error"]
    assert poisoned.score < 60 and {f.tool for f in facts["hidden"]} == {"list_invoices"}
    assert [(f.code, f.tool) for f in facts["moved"]] == [("changed-tool", "list_invoices")]


def test_the_digest_is_small_and_shows_what_the_table_holds(facts):
    digest, amounts = facts["digest"], [float(row["amount"]) for row in facts["rows"]]
    assert len(digest) < len(facts["table"]) / 3
    assert "60 rows x 7 columns" in digest and f"{max(amounts):.2f}" in digest and f"{min(amounts):.2f}" in digest


def test_a_digest_does_not_launder_what_a_stranger_wrote(evening, facts):
    """The digest is text that brillQ wrote, but the account in it still came from the note."""
    assert PLANTED in NOTE and PLANTED in facts["digest"]
    held = facts["held"]
    assert held.action != "allow" and "untrusted data (list_invoices)" in held.explain()
    known = {**facts["wanted"], "account": SUPPLIERS["Acme Parts"]}
    assert evening.flow.check("pay_invoice", known).action == "allow"


def test_what_the_flow_holds_back_reaches_neither_the_ledger_nor_the_bank(evening, paid):
    assert all(action.args["account"] != PLANTED for action in evening.ledger.history())
    assert all(transfer["account"] != PLANTED for transfer in paid)


def test_three_providers_ask_for_the_same_payment_and_it_is_paid_once(facts, paid):
    wanted = facts["wanted"]
    assert facts["restored"] == [(wanted, [])] * 3
    assert len({json.dumps(definition, sort_keys=True) for definition in facts["definitions"].values()}) == 3
    assert len(facts["answers"]) == 3 and len(set(facts["answers"])) == 1
    assert [t for t in paid if t["invoice"] == wanted["invoice"]] == [{"transfer": "T-0001", **wanted}]


def test_no_provider_can_lose_a_rule_of_the_tool(facts):
    """A rule that a provider cannot enforce is checked on the answer: here, that an amount has to be above zero."""
    assert [(error.path, error.keyword) for error in facts["wrong"]] == [(".amount", "exclusiveMinimum")] * 3


def test_a_large_payment_waits_for_a_person_and_the_budget_holds(evening, facts, paid):
    history = {action.args["invoice"]: action for action in evening.ledger.history()}
    assert facts["waited"].status == "pending"
    assert history[facts["large"]["invoice"]].status == "succeeded" and history[facts["large"]["invoice"]].decided_by == "anna"
    assert facts["refused"].status == "rejected" and "4500 PLN per day" in facts["refused"].reason
    assert facts["refused"].args["invoice"] not in {transfer["invoice"] for transfer in paid}
    assert sum(transfer["amount"] for transfer in paid) <= LEDGER_POLICY.budgets[0].limit


def test_the_ledger_and_the_bank_tell_the_same_story(evening, paid):
    done = [action for action in evening.ledger.history(oldest_first=True) if action.status == "succeeded"]
    assert [(a.args["invoice"], float(a.amount), a.result) for a in done] == [
        (t["invoice"], t["amount"], f"Transfer {t['transfer']} accepted: {t['amount']:.2f} {t['currency']} for {t['invoice']}.") for t in paid]
    intact, message = evening.ledger.verify()
    assert intact, message


def test_the_fuse_stops_an_agent_that_makes_no_progress(evening, facts):
    assert facts["trip"].reason == "no_progress" and evening.fuse.per_tool["get_transfer_status"] == 3


def test_the_patch_lands_and_the_other_two_change_nothing(evening, facts):
    good, vague, stray = (facts["patches"][name] for name in ("good", "vague", "stray"))
    assert good.ok and facts["file"] == SUPPLIERS_FILE.replace("30 days", "21 days")
    assert not vague.ok and "lines 3, 7" in facts["feedback"]
    assert not stray.ok and evening.ledger.verify()[0]
    assert [path.name for path in (evening.folder / "desk").iterdir()] == ["suppliers.ini"]


def test_three_libraries_read_one_trace_alike(evening, facts):
    spans = spans_from_otlp(facts["trace"])
    assert facts["checked"].spans == len(spans) == len(evening.trace.spans) and not facts["checked"].errors

    def tokens(model):
        return sum(int(span.attributes.get(f"gen_ai.usage.{side}_tokens", 0)) for side in ("input", "output")
                   for span in spans if span.attributes.get("gen_ai.response.model") == model)

    live, again = facts["live"], facts["replayed"].used
    assert {model: used["total_tokens"] for model, used in live["per_model"].items()} == {
        model: tokens(model) for _, model in MODELS.values() if tokens(model)}
    called = [step.tool for step in facts["run"].steps if step.kind == "tool_call" and not getattr(step, "never_ran", False)]
    assert {tool: called.count(tool) for tool in called} == live["per_tool"] == again["per_tool"]


def test_the_trace_played_again_ends_at_the_same_call(facts):
    replayed, live = facts["replayed"], facts["live"]
    assert replayed.stopped_at == replayed.events - 1
    assert replayed.trip == live["trip"] and replayed.used["usage"] == live["usage"]


def test_culprit_names_the_step_that_spoiled_the_evening(facts):
    """Not the refused payment and not the loop at the end: the exchange rate that the reader made up."""
    verdict, steps = facts["verdict"], facts["run"].steps
    assert verdict.agent == "reader" and "Let's assume 4.30 zloty" in steps[verdict.step].content


def test_probe_and_schema_judge_arguments_alike(facts):
    """Both read JSON Schema, each with code of its own. Every tool of the server, with right and wrong arguments."""
    right = {"list_invoices": {"month": "2026-12", "limit": 5}, "exchange_rate": {"currency": "EUR"}, "get_transfer_status": {"transfer": "T-0001"},
             "pay_invoice": {**facts["wanted"], "reference": "December"}}
    strange = [None, True, 0, -1, 1, 1.0, 0.005, 12.34, 10**20, "", "EUR", "2026-13", "T-0001", "x" * 200, [], ["EUR"], {}, {"a": 1}]
    judged = {True: 0, False: 0}
    for name, arguments in right.items():
        schema = facts["tools"][name]["inputSchema"]
        cases = [arguments, {**arguments, "extra": 1}, *strange]
        for key in arguments:
            cases += [{k: v for k, v in arguments.items() if k != key}, *({**arguments, key: value} for value in strange)]
        for case in cases:
            verdicts = {not validate_like_probe(case, schema), not validate_like_schema(case, schema)}
            assert len(verdicts) == 1, (name, case)
            judged[verdicts.pop()] += 1
    assert min(judged.values()) >= 10


def test_two_evenings_at_the_same_time_do_not_disturb_each_other(tmp_path):
    """Nothing in the ten libraries is shared between two agents in one program."""
    said = {"a": [], "b": []}

    def play(name):
        folder = tmp_path / name
        folder.mkdir()
        one = Evening(folder, say=said[name].append)
        try:
            one.play()
        finally:
            one.close()

    threads = [threading.Thread(target=play, args=(name,)) for name in said]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(said["a"]) == 12 and said["a"] == said["b"]


def test_the_story_runs_from_the_command_line_without_a_warning():
    done = subprocess.run([sys.executable, "-W", "error", "-X", "dev", str(Path(__file__).with_name("story.py"))],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0 and done.stderr == ""
    told = [line.split()[0] for line in done.stdout.splitlines()]
    assert sorted(set(told)) == ["Culprit", "Digest", "Flow", "Fuse", "Ledger", "Patch", "Playbook", "Probe", "Schema", "Signal"]
