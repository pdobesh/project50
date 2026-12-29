"""MUST 6: SendExecute of rl-approval stays behind every gate (PLAN.md, Phase 3, decisions W1 to W4).

This test is one of the three controls of the brief (CLAUDE.md): never weaken it to make a change
pass. It reads infra-approval/statemachine/rl-approval.asl.json, renders the template placeholders as
Terraform's templatefile() would, and checks the graph:

- edges come from Next, Default, Choices[].Next and Catch[].Next; every state is reachable and
  every state can reach Done;
- exactly three states send rl-runbook, one per Mode, and only SendExecute sends Mode execute;
- each gate edge is a cut edge: without it, SendExecute cannot be reached from StartAt. The gates
  are a valid proposal, the WaitForDecision success edge, the decision "approved", a matching hash,
  an enabled kill switch, the class runbook_step, a resolved target, a successful dry run and the
  live origin;
- every Catch leads to RecordOutcome, from which SendExecute cannot be reached;
- the variables a gate reads are assigned only where the gate's check runs, and $record only by Init
  and Validate (W3), so nothing the approver sends can change what runs;
- WaitForDecision waits for a task token, has a timeout and no Retry; SendExecute has no Retry;
- no Parallel, Map or nested execution, and JSONata everywhere.

The mutation tests at the end change the real definition in the ways that would break a control and
expect each change to be found.
"""

from __future__ import annotations

import copy
import json
import re
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "infra-approval" / "statemachine" / "rl-approval.asl.json"

FUNCTION = "arn:aws:lambda:eu-north-1:111122223333:function:rl-approval-{}"
PLACEHOLDERS = {
    "fn_validate": FUNCTION.format("validate"),
    "fn_register": FUNCTION.format("register"),
    "fn_check": FUNCTION.format("check"),
    "fn_record": FUNCTION.format("record"),
    "runbook_hash": "ab" * 32,
    "approval_timeout_seconds": "1800",
}

LAMBDA = "arn:aws:states:::lambda:invoke"
WAIT_FOR_TOKEN = "arn:aws:states:::lambda:invoke.waitForTaskToken"
SEND_COMMAND = "arn:aws:states:::aws-sdk:ssm:sendCommand"
GET_INVOCATION = "arn:aws:states:::aws-sdk:ssm:getCommandInvocation"
RESOURCES = {LAMBDA, WAIT_FOR_TOKEN, SEND_COMMAND, GET_INVOCATION}
TYPES = {"Pass", "Task", "Choice", "Wait", "Succeed"}

EXECUTE = "SendExecute"
END = "RecordOutcome"
SENDERS = {"SendDryRun": "dry-run", "SendExecute": "execute", "SendVerify": "verify"}

# (state, edge, the exact condition of that edge or None for Next). Every one is a cut edge.
GATES = [
    ("ValidOk?", "Choices[0]", "{% $valid = true %}"),
    ("WaitForDecision", "Next", None),
    ("Approved?", "Choices[0]", "{% $decision.decision = 'approved' %}"),
    ("HashMatches?", "Choices[0]", "{% $hash_ok = true %}"),
    ("AgentEnabled?", "Choices[0]", "{% $agent_enabled = true %}"),
    ("ActionClass?", "Choices[0]", "{% $record.action_class = 'runbook_step' %}"),
    ("TargetFound?", "Choices[0]", "{% $target != '' %}"),
    ("DryRunOk?", "Choices[0]", "{% $ssm.Status = 'Success' %}"),
    ("OriginIsLive?", "Choices[0]", "{% $record.origin = 'live' and $record.action_class = 'runbook_step' %}"),
]

# Variable -> the states that may assign it at state level (never in a Catch or a Choice rule), and
# the exact value where it is fixed. Init sets the fail-closed start value of each.
GUARDED = {
    "record": {"Init": None, "Validate": "{% $states.result.Payload.record %}"},
    "valid": {"Init": False, "Validate": "{% $states.result.Payload.valid = true %}"},
    "decision": {"Init": {}, "WaitForDecision": "{% $states.result %}"},
    "hash_ok": {"Init": False, "CompareHash": "{% $states.result.Payload.match = true %}"},
    "agent_enabled": {"Init": False, "ReadKillSwitch": "{% $states.result.Payload.enabled = true %}"},
    "target": {
        "Init": "",
        "ResolveTarget": "{% $states.result.Payload.found = true ? $string($states.result.Payload.instance_id) : '' %}",
    },
    "ssm": {"Init": {}, "GetDryRun": "{% $states.result %}", "GetExecute": "{% $states.result %}", "GetVerify": "{% $states.result %}"},
}

# The state whose result a gate variable comes from: which function and which op it calls.
GATE_CALLS = {
    "Validate": ("fn_validate", None),
    "CompareHash": ("fn_check", "compare_hash"),
    "ReadKillSwitch": ("fn_check", "kill_switch"),
    "ResolveTarget": ("fn_check", "resolve_target"),
}


def render(text: str, values: dict[str, str] = PLACEHOLDERS) -> dict:
    """The definition as templatefile() renders it, parsed."""
    assert "%{" not in text and "$${" not in text, "no template directives or escapes in the definition"
    found = set(re.findall(r"\$\{([A-Za-z0-9_]+)\}", text))
    assert found == set(values), f"placeholders {sorted(found)}, expected {sorted(values)}"
    for name, value in values.items():
        text = text.replace("${" + name + "}", value)
    assert "${" not in text
    return json.loads(text)


def definition() -> dict:
    return render(TEMPLATE.read_text(encoding="utf-8"))


def edges(states: dict) -> list[tuple[str, str, str]]:
    found = []
    for name, state in states.items():
        for key in ("Next", "Default"):
            if key in state:
                found.append((name, key, state[key]))
        for i, rule in enumerate(state.get("Choices", [])):
            found.append((name, f"Choices[{i}]", rule.get("Next")))
        for i, catch in enumerate(state.get("Catch", [])):
            found.append((name, f"Catch[{i}]", catch.get("Next")))
    return found


def reachable(states: dict, start: str, without: set[tuple[str, str]] = frozenset()) -> set[str]:
    graph: dict[str, list[str]] = {}
    for source, label, target in edges(states):
        if (source, label) not in without:
            graph.setdefault(source, []).append(target)
    seen = {start}
    queue = deque([start])
    while queue:
        for target in graph.get(queue.popleft(), []):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen


def assignments(states: dict) -> Iterator[tuple[str, str, str, object]]:
    """(state, where, variable, value) for every Assign: where is state, Catch[i] or Choices[i]."""
    for name, state in states.items():
        for variable, value in (state.get("Assign") or {}).items():
            yield name, "state", variable, value
        for i, catch in enumerate(state.get("Catch", [])):
            for variable, value in (catch.get("Assign") or {}).items():
                yield name, f"Catch[{i}]", variable, value
        for i, rule in enumerate(state.get("Choices", [])):
            for variable, value in (rule.get("Assign") or {}).items():
                yield name, f"Choices[{i}]", variable, value


def edge_target(state: dict, label: str) -> str | None:
    if label in ("Next", "Default"):
        return state.get(label)
    kind, index = label[:-1].split("[")
    items = state.get(kind, [])
    return items[int(index)].get("Next") if int(index) < len(items) else None


def problems(d: dict) -> list[str]:
    """Every rule the definition breaks. Empty means it passes."""
    found: list[str] = []
    states: dict = d.get("States", {})

    # Shape
    if d.get("QueryLanguage") != "JSONata":
        found.append("the definition must set QueryLanguage JSONata")
    if d.get("StartAt") != "Init":
        found.append("StartAt must be Init")
    if not isinstance(d.get("TimeoutSeconds"), int):
        found.append("the execution needs TimeoutSeconds")
    for name, state in states.items():
        if state.get("Type") not in TYPES:
            found.append(f"{name}: type {state.get('Type')} is not allowed (only {sorted(TYPES)})")
        if "QueryLanguage" in state:
            found.append(f"{name}: no state may change the query language")
        if state.get("Type") == "Task" and state.get("Resource") not in RESOURCES:
            found.append(f"{name}: resource {state.get('Resource')} is not allowed")
        if state.get("Type") == "Task" and state.get("Resource") in (LAMBDA, WAIT_FOR_TOKEN):
            function = (state.get("Arguments") or {}).get("FunctionName")
            if function not in {PLACEHOLDERS[k] for k in ("fn_validate", "fn_register", "fn_check", "fn_record")}:
                found.append(f"{name}: calls {function}, not one of the four approval functions")
    if [n for n, s in states.items() if s.get("Type") == "Succeed"] != ["Done"]:
        found.append("Done must be the one Succeed state")

    # Graph
    for source, label, target in edges(states):
        if target not in states:
            found.append(f"{source} {label} leads to a missing state {target}")
    if found:
        return found
    unreachable = set(states) - reachable(states, "Init")
    if unreachable:
        found.append(f"unreachable states: {sorted(unreachable)}")
    stuck = [n for n in states if "Done" not in reachable(states, n)]
    if stuck:
        found.append(f"states that cannot reach Done: {sorted(stuck)}")

    # The three SendCommand states
    senders = {n: s for n, s in states.items() if s.get("Resource") == SEND_COMMAND}
    if set(senders) != set(SENDERS):
        found.append(f"SendCommand states {sorted(senders)}, expected {sorted(SENDERS)}")
    modes = [n for n, s in senders.items() if (s.get("Arguments") or {}).get("Parameters", {}).get("Mode") == ["execute"]]
    if modes != [EXECUTE]:
        found.append(f"Mode execute is sent by {modes}, expected exactly [{EXECUTE}]")
    for name, state in senders.items():
        arguments = state.get("Arguments") or {}
        expected = {
            "DocumentName": "rl-runbook",
            "DocumentHash": PLACEHOLDERS["runbook_hash"],
            "DocumentHashType": "Sha256",
            "InstanceIds": ["{% $target %}"],
            "Parameters": {"Step": ["{% $record.ssm_step %}"], "Mode": [SENDERS.get(name, "?")]},
            "Comment": "{% $record.proposal_id %}",
            "TimeoutSeconds": arguments.get("TimeoutSeconds"),
        }
        if arguments != expected or not isinstance(arguments.get("TimeoutSeconds"), int):
            found.append(f"{name}: the SendCommand arguments differ from the pinned form")
        if "Retry" in state:
            found.append(f"{name}: a SendCommand state has no Retry")

    # Gates: each is a cut edge for reaching SendExecute
    if EXECUTE in states and EXECUTE not in reachable(states, "Init"):
        found.append(f"{EXECUTE} is not reachable at all")
    for state_name, label, condition in GATES:
        state = states.get(state_name)
        if state is None:
            found.append(f"gate state {state_name} is missing")
            continue
        if condition is not None:
            rules = state.get("Choices", [])
            index = int(label[len("Choices[") : -1])
            if state.get("Type") != "Choice" or index >= len(rules) or rules[index].get("Condition") != condition:
                found.append(f"{state_name} {label}: the gate condition must be exactly {condition}")
            elif len(rules) != index + 1 and state_name != "ActionClass?":
                found.append(f"{state_name}: a gate has one rule and a Default")
        if edge_target(state, label) is None:
            found.append(f"{state_name} {label}: the gate edge is missing")
            continue
        if EXECUTE in reachable(states, "Init", {(state_name, label)}):
            found.append(f"{EXECUTE} is reachable without {state_name} {label}")

    # Catches end in RecordOutcome; RecordOutcome cannot lead to SendExecute
    for name, state in states.items():
        for i, catch in enumerate(state.get("Catch", [])):
            if catch.get("Next") != END:
                found.append(f"{name} Catch[{i}] leads to {catch.get('Next')}, not {END}")
        if state.get("Type") == "Task" and name != END:
            catches = state.get("Catch", [])
            if not catches or catches[-1].get("ErrorEquals") != ["States.ALL"]:
                found.append(f"{name}: a Task needs a last Catch on States.ALL")
    if END in states and EXECUTE in reachable(states, END):
        found.append(f"{EXECUTE} is reachable from {END}")

    # WaitForDecision
    waits = [n for n, s in states.items() if s.get("Resource") == WAIT_FOR_TOKEN]
    if waits != ["WaitForDecision"]:
        found.append(f"task-token states {waits}, expected ['WaitForDecision']")
    wait = states.get("WaitForDecision", {})
    if not isinstance(wait.get("TimeoutSeconds"), int) or wait.get("TimeoutSeconds") != int(PLACEHOLDERS["approval_timeout_seconds"]):
        found.append("WaitForDecision needs TimeoutSeconds from approval_timeout_seconds")
    if "Retry" in wait:
        found.append("WaitForDecision must not retry")
    if "HeartbeatSeconds" in wait:
        found.append("WaitForDecision has no heartbeat: only the timeout ends it")
    expected_catches = [["Rejected"], ["States.Timeout"], ["States.ALL"]]
    if [c.get("ErrorEquals") for c in wait.get("Catch", [])] != expected_catches:
        found.append(f"WaitForDecision must catch exactly {expected_catches}")
    for catch in wait.get("Catch", []):
        if (catch.get("Assign") or {}).get("outcome", {}).get("action") != "none":
            found.append("every way out of WaitForDecision records action none")
    payload = (wait.get("Arguments") or {}).get("Payload") or {}
    if payload.get("task_token") != "{% $states.context.Task.Token %}":
        found.append("WaitForDecision must hand its own task token to register")

    # Who may assign the variables the gates read
    for state_name, where, variable, value in assignments(states):
        allowed = GUARDED.get(variable)
        if allowed is None:
            continue
        if where != "state" or state_name not in allowed:
            found.append(f"{state_name} {where} assigns ${variable}; only {sorted(allowed)} may")
        elif allowed[state_name] is not None and value != allowed[state_name]:
            found.append(f"{state_name} assigns ${variable} = {value!r}, expected {allowed[state_name]!r}")
    init = states.get("Init", {}).get("Assign", {})
    for variable in GUARDED:
        if variable not in init:
            found.append(f"Init must assign ${variable}")
    for state_name, (function, op) in GATE_CALLS.items():
        arguments = states.get(state_name, {}).get("Arguments") or {}
        if arguments.get("FunctionName") != PLACEHOLDERS[function] or (op and (arguments.get("Payload") or {}).get("op") != op):
            found.append(f"{state_name} must call {function}" + (f" with op {op}" if op else ""))

    # $decision never decides what runs or where
    for name, state in senders.items():
        if "$decision" in json.dumps(state.get("Arguments")):
            found.append(f"{name} reads $decision in its arguments")
    return found


# --- the real definition ------------------------------------------------------------------------


def test_the_definition_passes_every_rule():
    assert problems(definition()) == []


def test_the_template_is_valid_json_only_after_rendering():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert '"TimeoutSeconds": ${approval_timeout_seconds}' in text


@pytest.mark.parametrize(("state", "label", "condition"), GATES, ids=[f"{s} {l}" for s, l, _ in GATES])
def test_every_gate_is_a_cut_edge(state: str, label: str, condition: str | None):
    states = definition()["States"]
    assert EXECUTE in reachable(states, "Init")
    assert EXECUTE not in reachable(states, "Init", {(state, label)})


def test_no_way_out_of_the_wait_leads_to_execute():
    states = definition()["States"]
    for catch in states["WaitForDecision"]["Catch"]:
        assert EXECUTE not in reachable(states, catch["Next"])


def test_a_dev_proposal_stops_after_the_dry_run():
    states = definition()["States"]
    assert states["OriginIsLive?"]["Default"] == "OutcomeStoppedAfterDryRun"
    assert EXECUTE not in reachable(states, "OutcomeStoppedAfterDryRun")


def test_every_path_records_its_outcome():
    states = definition()["States"]
    for name in states:
        if name not in ("RecordOutcome", "Done"):
            assert "RecordOutcome" in reachable(states, name), name


# --- mutations: each breaks a control and must be found -----------------------------------------


def _set(path: list, value: object) -> Callable[[dict], None]:
    def change(d: dict) -> None:
        node = d["States"]
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    return change


def _second_execute(d: dict) -> None:
    d["States"]["SendVerify"]["Arguments"]["Parameters"]["Mode"] = ["execute"]


def _parallel(d: dict) -> None:
    d["States"]["OutcomeNoTarget"] = {"Type": "Parallel", "Branches": [], "Next": "RecordOutcome"}


def _record_from_decision(d: dict) -> None:
    d["States"]["WaitForDecision"]["Assign"]["record"] = "{% $states.result %}"


def _execute_shortcut(d: dict) -> None:
    d["States"]["Record"]["Next"] = "SendExecute"


def _no_timeout(d: dict) -> None:
    del d["States"]["WaitForDecision"]["TimeoutSeconds"]


def _target_from_decision(d: dict) -> None:
    d["States"]["SendExecute"]["Arguments"]["InstanceIds"] = ["{% $decision.instance_id %}"]


def _hash_in_catch(d: dict) -> None:
    d["States"]["CompareHash"]["Catch"][0]["Assign"]["hash_ok"] = True


def _switch_skipped(d: dict) -> None:
    d["States"]["HashMatches?"]["Choices"][0]["Next"] = "ActionClass?"


MUTATIONS = {
    "a catch of the wait goes to the dry run": _set(["WaitForDecision", "Catch", 0, "Next"], "SendDryRun"),
    "the timeout goes to the dry run": _set(["WaitForDecision", "Catch", 1, "Next"], "SendDryRun"),
    "a default goes to SendExecute": _set(["OriginIsLive?", "Default"], "SendExecute"),
    "a dev proposal executes": _set(["OutcomeStoppedAfterDryRun", "Next"], "SendExecute"),
    "a second state sends execute": _second_execute,
    "the origin comes from the decision": _set(["OriginIsLive?", "Choices", 0, "Condition"], "{% $decision.origin = 'live' %}"),
    "the live check is dropped": _set(["OriginIsLive?", "Choices", 0, "Condition"], "{% $record.action_class = 'runbook_step' %}"),
    "the wait retries": _set(["WaitForDecision", "Retry"], [{"ErrorEquals": ["States.Timeout"], "MaxAttempts": 2}]),
    "SendExecute retries": _set(["SendExecute", "Retry"], [{"ErrorEquals": ["States.ALL"], "MaxAttempts": 2}]),
    "a Parallel state": _parallel,
    "the record is assigned from the decision": _record_from_decision,
    "a shortcut to SendExecute": _execute_shortcut,
    "the wait has no timeout": _no_timeout,
    "the hash gate passes everything": _set(["HashMatches?", "Default"], "ReadKillSwitch"),
    "the hash flag is set to true": _set(["CompareHash", "Assign", "hash_ok"], "{% true %}"),
    "the hash flag is set in a catch": _hash_in_catch,
    "the kill switch is skipped": _switch_skipped,
    "the kill switch is read as true": _set(["ReadKillSwitch", "Assign", "agent_enabled"], "{% true %}"),
    "a failed dry run continues": _set(["DryRunOk?", "Default"], "OriginIsLive?"),
    "the approval check accepts anything": _set(["Approved?", "Choices", 0, "Condition"], "{% true %}"),
    "another document runs": _set(["SendExecute", "Arguments", "DocumentName"], "AWS-RunShellScript"),
    "the document hash is not pinned": _set(["SendExecute", "Arguments", "DocumentHash"], "{% $decision.hash %}"),
    "the target comes from the decision": _target_from_decision,
    "validate calls another function": _set(["Validate", "Arguments", "FunctionName"], PLACEHOLDERS["fn_record"]),
    "a state switches to JSONPath": _set(["CompareHash", "QueryLanguage"], "JSONPath"),
    "a nested execution": _set(["ResolveTarget", "Resource"], "arn:aws:states:::states:startExecution.sync:2"),
}


@pytest.mark.parametrize("mutation", sorted(MUTATIONS))
def test_a_mutation_is_found(mutation: str):
    d = copy.deepcopy(definition())
    MUTATIONS[mutation](d)
    assert problems(d), f"the mutation '{mutation}' was not found"


def test_rendering_refuses_a_missing_or_extra_placeholder():
    text = TEMPLATE.read_text(encoding="utf-8")
    with pytest.raises(AssertionError):
        render(text, {k: v for k, v in PLACEHOLDERS.items() if k != "runbook_hash"})
    with pytest.raises(AssertionError):
        render(text.replace("${fn_check}", "${fn_other}", 1))
