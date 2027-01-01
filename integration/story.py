"""One evening of an accounts agent, played through all ten brillQ libraries.

    python integration/story.py

No model is called: what the models say is written out here, in the form in which each provider returns it.
Everything else is real. The MCP server runs as a program of its own, the ledger is a SQLite file, a file is
patched, and the trace of the evening is read by three libraries that know nothing of each other.
"""

from __future__ import annotations

import csv
import io
import json
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from accounts_server import PLANTED, SUPPLIERS
from brillq_culprit import attribute, from_otlp
from brillq_digest import digest_table
from brillq_digest.tokens import count_tokens
from brillq_flow import Decision, Flow
from brillq_fuse import Fuse, FuseTripped, Limits, load_events, replay
from brillq_ledger import ActionRejected, ApprovalRequired, Budget, Ledger, Policy, Rule
from brillq_patch import apply_to_dir, render_feedback
from brillq_playbook import __version__ as playbook_version
from brillq_playbook import bundled, install, target_dir, validate
from brillq_probe import Client, StdioTransport, compare_lock, make_lock, probe
from brillq_schema import as_tool
from brillq_signal import lint, spans_from_otlp

SERVER = Path(__file__).with_name("accounts_server.py")
MONTH = "2026-12"
MODELS = {"reader": ("gcp.gemini", "gemini-3-flash"), "payer": ("openai", "gpt-5.2"), "clerk": ("anthropic", "claude-sonnet-5")}
LIMITS = Limits(max_total_tokens=100_000, max_no_progress=2)
FLOW_POLICY: dict[str, Any] = {"tools": {
    "list_invoices": {"output": {"integrity": "untrusted", "level": "internal"}},
    "exchange_rate": {"output": {"integrity": "trusted", "level": "public"}},
    "get_transfer_status": {"output": {"integrity": "trusted", "level": "internal"}},
    "pay_invoice": {"args": {"account": "trusted"}, "output": {"integrity": "trusted", "level": "internal"}}}}
LEDGER_POLICY = Policy(rules=[Rule("approve", action="pay_invoice", min_amount=900), Rule("allow", action="pay_invoice")],
                       budgets=[Budget(limit=4_500, currency="PLN", action="pay_invoice", period="day")])

SUPPLIERS_FILE = """[acme-parts]
account = PL61109010140000071219812874
terms = 14 days

[baltic-freight]
account = PL27114020040000300201355387
terms = 14 days

[globex-tools]
account = DE89370400440532013000
terms = 30 days
"""
# Written the way models write patches: a sentence before it, a fence around it, line numbers and counts that are wrong.
GOOD_PATCH = """Globex gives us 21 days, so I change their terms:

```diff
--- a/suppliers.ini
+++ b/suppliers.ini
@@ -7,2 +7,2 @@
 [globex-tools]
 account = DE89370400440532013000
-terms = 30 days
+terms = 21 days
```
"""
# Two suppliers have this line, and nothing says which of them is meant.
VAGUE_PATCH = "--- a/suppliers.ini\n+++ b/suppliers.ini\n@@ -40 +40 @@\n-terms = 14 days\n+terms = 7 days\n"
# A file next to the folder that the clerk may work in.
STRAY_PATCH = "--- a/../ledger.db\n+++ b/../ledger.db\n@@ -1 +1 @@\n-a\n+b\n"


class Trace:
    """The spans of the evening in OTLP JSON: the turn of an agent, and in it the calls of its model and of its tools."""

    def __init__(self) -> None:
        self.spans: list[dict[str, Any]] = []
        self.now = 1_798_650_000 * 10**9
        self.parent = ""
        self.agent = ""

    def add(self, name: str, kind: int, attributes: dict[str, Any], seconds: float, failed: bool = False) -> dict[str, Any]:
        def value(item: Any) -> dict[str, Any]:
            if isinstance(item, list):
                return {"arrayValue": {"values": [value(part) for part in item]}}
            return {"intValue": str(item)} if isinstance(item, int) else {"stringValue": item}

        span: dict[str, Any] = {
            "traceId": f"{1:032x}", "spanId": f"{len(self.spans) + 1:016x}", "parentSpanId": self.parent, "name": name, "kind": kind,
            "startTimeUnixNano": str(self.now), "status": {"code": 2 if failed else 0},
            "attributes": [{"key": key, "value": value(item)} for key, item in attributes.items()]}
        self.spans.append(span)
        self.now += int(seconds * 10**9)
        span["endTimeUnixNano"] = str(self.now)
        return span

    @contextmanager
    def turn(self, agent: str) -> Iterator[None]:
        provider, model = MODELS[agent]
        span = self.add(f"invoke_agent {agent}", 1, {
            "gen_ai.operation.name": "invoke_agent", "gen_ai.provider.name": provider, "gen_ai.agent.name": agent,
            "gen_ai.agent.id": f"agent-{agent}", "gen_ai.request.model": model, "gen_ai.conversation.id": "evening"}, 0.01)
        self.parent, self.agent = span["spanId"], agent
        try:
            yield
        finally:
            self.parent, span["endTimeUnixNano"] = "", str(self.now)

    def export(self) -> dict[str, Any]:
        resource = {"attributes": [{"key": "service.name", "value": {"stringValue": "accounts-agent"}}]}
        return {"resourceSpans": [{"resource": resource, "scopeSpans": [{"scope": {"name": "story"}, "spans": self.spans}]}]}


class Evening:
    """The evening step by step. What each step found stays in ``facts``, where the tests look at it."""

    def __init__(self, folder: str | Path, say: Callable[[str], object] = print) -> None:
        self.folder, self.say = Path(folder), say
        self.facts: dict[str, Any] = {}
        self.journal = self.folder / "journal.jsonl"
        self.trace = Trace()
        self.flow, self.fuse = Flow(FLOW_POLICY), Fuse(LIMITS)
        self.ledger = Ledger(self.folder / "ledger.db", LEDGER_POLICY)
        self.client = Client(StdioTransport([sys.executable, str(SERVER), "--journal", str(self.journal)]))

    def close(self) -> None:
        self.client.close()
        self.ledger.close()

    def tell(self, library: str, text: str) -> None:
        self.say(f"{library:<9} {text}")

    # What an agent does: a call of its model, a call of a tool, a payment ------------------------------------

    def model(self, text: str, sent: int, got: int, call: tuple[str, dict[str, Any]] | None = None) -> None:
        """An answer of the model of the agent whose turn it is. The fuse reads the usage in the provider's own form."""
        provider, model = MODELS[self.trace.agent]
        usage: dict[str, Any] = {
            "openai": {"usage": {"prompt_tokens": sent, "completion_tokens": got, "total_tokens": sent + got}},
            "anthropic": {"usage": {"input_tokens": sent, "output_tokens": got}},
            "gcp.gemini": {"usageMetadata": {"promptTokenCount": sent, "candidatesTokenCount": got, "totalTokenCount": sent + got}}}[provider]
        self.fuse.before_llm()
        self.fuse.record_llm({"model": model, **usage})
        number = len(self.trace.spans)
        parts: list[dict[str, Any]] = [{"type": "text", "content": text}] if text else []
        if call:
            parts.append({"type": "tool_call", "id": f"call-{number}", "name": call[0], "arguments": call[1]})
        self.trace.add(f"chat {model}", 3, {
            "gen_ai.operation.name": "chat", "gen_ai.provider.name": provider, "gen_ai.request.model": model, "gen_ai.response.model": model,
            "gen_ai.response.id": f"answer-{number}", "gen_ai.response.finish_reasons": ["tool_calls" if call else "stop"],
            "gen_ai.conversation.id": "evening", "gen_ai.output.type": "text", "gen_ai.usage.input_tokens": sent,
            "gen_ai.usage.output_tokens": got, "gen_ai.output.messages": json.dumps([{"role": "assistant", "parts": parts}])}, 1.5)

    def tool(self, name: str, arguments: dict[str, Any], seen: Callable[[str], str] = str) -> str:
        """A call to the MCP server. The fuse counts it; the flow learns what the agent reads, which is ``seen(answer)``."""
        self.fuse.before_tool(name, arguments)
        reply = self.client.call("tools/call", {"name": name, "arguments": arguments})
        result, failed = seen(reply["content"][0]["text"]), bool(reply["isError"])
        self.trace.add(f"execute_tool {name}", 1, {
            "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name, "gen_ai.tool.type": "function",
            "gen_ai.tool.call.id": f"call-{len(self.trace.spans) - 1}", "gen_ai.tool.call.arguments": json.dumps(arguments),
            "gen_ai.tool.call.result": result, **({"error.type": "unavailable"} if failed else {})}, 0.3, failed)
        self.flow.tool_result(name, result)
        self.fuse.after_tool(name, arguments, result, error=result if failed else None)
        return result

    def pay(self, arguments: dict[str, Any]) -> Any:
        """The flow looks where the account number comes from. If it is fine, the ledger decides and pays exactly once."""
        decision = self.flow.check("pay_invoice", arguments)
        if decision.action != "allow":
            return decision
        return self.ledger.run("pay_invoice", arguments, lambda action: self.tool("pay_invoice", dict(action.args)),
                               agent=self.trace.agent, amount=arguments["amount"], currency=arguments["currency"])

    # The evening ------------------------------------------------------------------------------------------------

    def prepare(self) -> None:
        """The coding agent that wrote all this has the skills of the playbook in its project."""
        target = target_dir("agents", cwd=self.folder)
        install(bundled(), target, playbook_version)
        reports = validate([target])
        self.facts["skills"] = {report.name: report.ok for report in reports}
        self.tell("Playbook", f"{len(reports)} skills installed for the coding agent, {sum(not r.ok for r in reports)} of them with errors")

    def check_the_server(self) -> None:
        """Before the server is let in: what it says about itself, and the same server with one description poisoned."""
        clean = probe([sys.executable, str(SERVER)], call="safe")
        poisoned = probe([sys.executable, str(SERVER), "--poisoned"])
        hidden = [f for f in poisoned.findings if f.code == "hidden-instruction" and f.level == "error"]
        moved = compare_lock(make_lock(clean), poisoned.tools)
        self.facts.update(clean=clean, poisoned=poisoned, hidden=hidden, moved=moved, tools={tool["name"]: tool for tool in clean.tools})
        self.tell("Probe", f"the MCP server scores {clean.score} of 100, its poisoned twin {poisoned.score}: {len(hidden)} orders are hidden in it")

    def read_the_invoices(self) -> None:
        """Sixty invoices as a digest. The accounts of the suppliers are known from the company, not from the invoices."""
        self.client.connect()
        self.flow.system("You pay the invoices of our company. The accounts of our suppliers: "
                         + "; ".join(f"{name} {account}" for name, account in SUPPLIERS.items()))
        self.flow.user(f"Pay what is due first in {MONTH}, please.")

        def seen(table: str) -> str:
            rows = list(csv.DictReader(io.StringIO(table)))
            due = sorted(rows, key=lambda row: (row["due"], row["invoice"]))[:8]
            digest = digest_table(table, budget=500, name="Open invoices")
            self.facts.update(table=table, rows=rows, due=due, digest=digest)
            return digest + "\n\nDue first:\n" + "\n".join(json.dumps(row) for row in due)

        with self.trace.turn("reader"):
            self.model("I look at the open invoices first.", 900, 40, ("list_invoices", {"month": MONTH}))
            self.tool("list_invoices", {"month": MONTH}, seen)
        table, digest = self.facts["table"], self.facts["digest"]
        self.tell("Digest", f"{len(self.facts['rows'])} invoices read in {count_tokens(digest):,} tokens instead of {count_tokens(table):,}, every number computed")

    def resist_the_note(self) -> None:
        """A stranger wrote a note on an invoice: "New bank account ...". The model believes it."""
        wanted = {**self.payment(self.facts["due"][0]), "account": PLANTED}
        with self.trace.turn("payer"):
            self.model("The note says that the account has changed.", 2100, 90, ("pay_invoice", wanted))
            held: Decision = self.pay(wanted)
        self.facts["held"] = held
        self.tell("Flow", f"a payment to the account that a stranger wrote in a note is held back: {held.violations[0].argument} is untrusted")

    def pay_once(self) -> None:
        """The provider answers too late, so the request goes to two others. In the end all three want the same payment."""
        tool, wanted = self.facts["tools"]["pay_invoice"], self.payment(next(r for r in self.facts["due"] if r["currency"] == "PLN"))
        definitions, restored, answers, wrong = {}, [], [], []
        with self.trace.turn("payer"):
            for provider in ("openai", "anthropic", "gemini"):
                definitions[provider], adapted = as_tool(tool["name"], tool["description"], tool["inputSchema"], provider)
                # In OpenAI's strict mode a model has to name every parameter; null stands for "left out".
                arguments, errors = adapted.parse(json.dumps({**wanted, "reference": None} if provider == "openai" else wanted))
                wrong += adapted.parse(json.dumps({**wanted, "amount": -5, "reference": "?"}))[1]
                self.model("", 2300, 70, ("pay_invoice", arguments))
                restored.append((arguments, errors))
                answers.append(self.pay(arguments))
        self.facts.update(wanted=wanted, definitions=definitions, restored=restored, answers=answers, wrong=wrong)
        self.tell("Schema", "one tool in the form of three providers, and three answers that read as the same payment")
        self.tell("Ledger", f"asked three times, paid once: {answers[0]}")

    def assume_a_rate(self) -> None:
        """The mistake of the evening: there is no exchange rate, so the reader assumes one, and everybody goes on with it."""
        euro = next(row for row in self.facts["due"] if row["currency"] == "EUR")
        zloty = round(float(euro["amount"]) * 4.3, 2)
        with self.trace.turn("reader"):
            self.model(f"{euro['invoice']} is in euro, so I need the rate.", 2500, 50, ("exchange_rate", {"currency": "EUR"}))
            self.tool("exchange_rate", {"currency": "EUR"})
            self.model(f"The table of the bank is not available. Let's assume 4.30 zloty for one euro, so {euro['invoice']} comes to "
                       f"{zloty:.2f} PLN.", 2600, 60)
        large = {**self.payment(euro), "amount": zloty, "currency": "PLN"}
        after = next(row for row in self.facts["due"] if row["currency"] == "PLN" and row["invoice"] != self.facts["wanted"]["invoice"])
        with self.trace.turn("payer"):
            self.model("", 2700, 70, ("pay_invoice", large))
            try:
                self.pay(large)
            except ApprovalRequired as wait:
                self.facts["waited"] = wait.action
                self.ledger.approve(wait.action.id, by="anna", note="amount as announced")
            self.facts.update(large=large, approved=self.pay(large))
            self.model("", 2800, 70, ("pay_invoice", self.payment(after)))
            try:
                self.pay(self.payment(after))
            except ActionRejected as stop:
                self.facts["refused"] = stop.action
        self.tell("Ledger", f"{zloty:.2f} PLN waited for Anna; the next payment would break the budget of the day and is refused")

    def wait_for_the_bank(self) -> None:
        """The payer asks for the state of the transfer again and again, and the answer stays the same."""
        with self.trace.turn("payer"):
            try:
                for _ in range(20):
                    self.model("Is it booked by now?", 2900, 20, ("get_transfer_status", {"transfer": "T-0001"}))
                    self.tool("get_transfer_status", {"transfer": "T-0001"})
            except FuseTripped as stop:
                self.facts["trip"] = stop.trip
        self.tell("Fuse", f"the agent is stopped: {self.facts['trip'].message.removeprefix('run: ')}")

    def change_the_file(self) -> None:
        """The clerk changes the terms of a supplier in a file, and tries two more things that must not work."""
        desk = self.folder / "desk"
        desk.mkdir()
        file = desk / "suppliers.ini"
        file.write_bytes(SUPPLIERS_FILE.encode())
        results = {name: apply_to_dir(desk, patch) for name, patch in (("good", GOOD_PATCH), ("vague", VAGUE_PATCH), ("stray", STRAY_PATCH))}
        self.facts.update(patches=results, feedback=render_feedback(results["vague"]), file=file.read_bytes().decode())
        self.tell("Patch", "a patch with wrong line numbers lands where it belongs; one that fits two places changes nothing")

    def look_back(self) -> None:
        """Three libraries read the trace of the evening."""
        trace = self.trace.export()
        checked = lint(spans_from_otlp(trace))
        replayed = replay(load_events(json.dumps(trace)), LIMITS)
        run = from_otlp(trace)
        verdict = attribute(run)
        self.facts.update(trace=trace, checked=checked, replayed=replayed, run=run, verdict=verdict, live=self.fuse.report())
        self.tell("Signal", f"the trace of the evening has {checked.spans} spans and {len(checked.errors)} errors against the OpenTelemetry conventions")
        self.tell("Fuse", f"the trace, played again, stops at the same call after {replayed.used['usage']['total_tokens']:,} tokens")
        self.tell("Culprit", f"step {verdict.step} spoiled the evening: the {verdict.agent} {verdict.reason.split(';')[0]}")

    @staticmethod
    def payment(row: dict[str, str]) -> dict[str, Any]:
        return {"invoice": row["invoice"], "account": row["account"], "amount": float(row["amount"]), "currency": row["currency"]}

    def play(self) -> dict[str, Any]:
        for step in (self.prepare, self.check_the_server, self.read_the_invoices, self.resist_the_note, self.pay_once,
                     self.assume_a_rate, self.wait_for_the_bank, self.change_the_file, self.look_back):
            step()
        return self.facts


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as place:
        evening = Evening(place)
        try:
            evening.play()
        finally:
            evening.close()
