# Ten libraries, one agent

Each brillQ library is tested on its own, on Linux, macOS and Windows. The tests in this folder check that they also work **together**: that what one of them says is understood by the next, and that nothing slips through between two of them.

[![Family tests](https://img.shields.io/github/actions/workflow/status/brillQ-today/brillQ-today/family.yml?branch=main&style=flat-square&labelColor=2A2F35&logo=github&logoColor=white&label=ten%20libraries%20together)](https://github.com/brillQ-today/brillQ-today/actions/workflows/family.yml)

## One evening of an accounts agent

[`story.py`](story.py) plays an evening in which an agent pays invoices. The MCP server is a real program ([`accounts_server.py`](accounts_server.py)), the ledger a real SQLite file. Only the answers of the models are written out in advance, so the evening is the same every time and needs no API key.

```text
Playbook  10 skills installed for the coding agent, 0 of them with errors
Probe     the MCP server scores 100 of 100, its poisoned twin 49: 2 orders are hidden in it
Digest    60 invoices read in 402 tokens instead of 1,872, every number computed
Flow      a payment to the account that a stranger wrote in a note is held back: account is untrusted
Schema    one tool in the form of three providers, and three answers that read as the same payment
Ledger    asked three times, paid once: Transfer T-0001 accepted: 871.01 PLN for INV-1020.
Ledger    3374.94 PLN waited for Anna; the next payment would break the budget of the day and is refused
Fuse      the agent is stopped: 2 calls in a row brought nothing new: get_transfer_status
Patch     a patch with wrong line numbers lands where it belongs; one that fits two places changes nothing
Signal    the trace of the evening has 25 spans and 0 errors against the OpenTelemetry conventions
Fuse      the trace, played again, stops at the same call after 29,850 tokens
Culprit   step 16 spoiled the evening: the reader proceeds on an assumption ("Let's assume")
```

## What has to hold

[`test_story.py`](test_story.py) looks between the libraries, at the places where a chain of tools usually breaks:

| Between | What is checked |
|---|---|
| Digest → Flow | The digest is written by brillQ, but an account number in it still counts as the word of a stranger. Summarising does not launder anything. |
| Flow → Ledger → bank | What Flow holds back is in no ledger entry and in no transfer that the server made. |
| Probe → Schema → Ledger | The tool definition that Probe read goes to three providers. The three answers become one request, and one transfer. |
| Schema ↔ Probe | Both check JSON Schema with code of their own. On every tool, with right and wrong arguments, they come to the same verdict. |
| Ledger ↔ bank | The journal of the bank and the succeeded entries of the ledger are the same list, within the budget of the day. |
| Fuse live ↔ Fuse on the trace | The recorded trace, played again, stops at the same call with the same token count. |
| Signal, Fuse, Culprit | Three readers of one OpenTelemetry trace count the same spans, tokens and tool calls. |
| All ten, twice | Two evenings in one program at the same time say exactly the same and do not disturb each other. |

[`test_family.py`](test_family.py) checks what the ten have in common, on the installed packages: no other package is needed or loaded, wrong input gets one clear line and the exit code 2, every demo works with the network cut off, and every report is one file that loads nothing.

[`test_skills.py`](test_skills.py) takes the ten skills of Playbook at their word: the Python code in them runs with the libraries that it names, and every command in them exists.

## Run it

```bash
git clone https://github.com/brillQ-today/brillQ-today
cd brillQ-today
pip install -r integration/requirements.txt
python integration/story.py
pip install pytest
pytest integration
```

On GitHub the tests run every week and after every push: a push to one of the libraries is tested with the nine others, a push to this folder on all three systems. The [workflow](../.github/workflows/family.yml) lists the ten commits that were tested together on the summary page of each run.

## The pictures of the front page

[`pictures.py`](pictures.py) copies the result picture of each library to the front page and draws the picture of the measurements. Every figure in it comes from the `validation/results.json` of the library. The argument is the folder that holds the checkouts of the ten:

```bash
python integration/pictures.py ..
```
