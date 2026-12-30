"""Configuration B of the evaluation: the agent core that runs on the Runtime (agent.core), live and replayed.

    model = RecordingModel(BedrockModel, Recorder(directory))   # live
    model = ReplayModel(directory)                              # replay, no AWS
    record = run(task_id, trial, entry, gateway, model)
    model.fatal / model.mismatch                                # check after every run, see below

Both models are Strands models that stand between the core and Bedrock, so the core runs as it is on the
Runtime. They record one file per model call, step<k>.json, in the format of agent.bedrock.Recorder: the
hash of the request and the response in the shape of a Converse response. Every string of a response is
redacted before the core sees it, live as in replay, so both process the same text.

The request hash covers what the model is given: the model settings, the system prompt, the messages
(role and content), the tool specs and the tool choice. A difference in replay is prompt drift.

The core turns every exception into an escalate answer: `model_error`, or `gateway_error` from a tool.
Only what the model or the gateway caused may be graded like that:
- ModelErrorException is recorded and fails again in replay;
- live: any other failure of the model call (throttling, access denied, network) is kept in `fatal`,
  and the caller retries the trial (a transient one, see transient()) or stops the run;
- replay: a changed request or a missing recording is kept in `mismatch`, and the caller fails the replay;
- an exception from the code around the model (the Guard and response hooks, the tool runner), and a
  `model_error` or `gateway_error` that nothing recorded explains, is a HarnessError.

Redaction: the core reads the redacted response, which is also what is stored. The Runtime checks the
answer as the model sent it, so a redaction that could change that check stops the run (Redacted).

This module imports Strands, which imports botocore: the caller imports it only when configuration B
runs. It never imports boto3 itself.
"""

from __future__ import annotations

import contextlib
import functools
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from strands.models import Model
from strands.tools.structured_output._structured_output_context import json_object_from_message

from agent import bedrock, core, limits, output, prompts, tools
from agent import model as settings
from rl_common import schema


class HarnessError(Exception):
    """The code around the model failed: a bug or a broken setup, never a result of the model."""


class Redacted(Exception):
    """Redaction changed something the core checks: graded, the run could differ from the Runtime's."""


class Unsupported(Exception):
    """A response holds something the recording format cannot keep."""


class _Mismatch(Exception):
    pass


def request_sha256(messages: list, tool_specs: list | None, system_prompt: str | None, tool_choice, system_prompt_content) -> str:
    request = {
        "model": settings.arguments(settings.Settings(bedrock.MODEL_ID, bedrock.REGION)),
        "system": system_prompt_content if system_prompt_content is not None else system_prompt,
        "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
        "tools": tool_specs or [],
        "tool_choice": tool_choice,
    }
    return bedrock.request_sha256(request)


def response_of(events: list[dict]) -> dict:
    """The stream events of one model call as a Converse response. A tool input that is not a JSON
    object stays the text the model sent, so Strands treats it in replay as it did live."""
    role, content, stop, usage, metrics = "assistant", [], None, {}, {}
    text, use, raw = None, None, ""

    def flush() -> None:
        nonlocal text, use, raw
        if use is not None:
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
            content.append({"toolUse": {**use, "input": parsed if isinstance(parsed, dict) else raw}})
        elif text is not None:
            content.append({"text": text})
        text, use, raw = None, None, ""

    for event in events:
        kind = next(iter(event), None)
        body = event.get(kind)
        if kind == "messageStart":
            role = body["role"]
        elif kind == "contentBlockStart" and set(body.get("start", {})) <= {"toolUse"}:
            start = body.get("start", {}).get("toolUse")
            if start:
                use = {"toolUseId": start["toolUseId"], "name": start["name"]}
        elif kind == "contentBlockDelta" and set(body["delta"]) == {"text"}:
            text = (text or "") + body["delta"]["text"]
        elif kind == "contentBlockDelta" and set(body["delta"]) == {"toolUse"} and use is not None:
            raw += body["delta"]["toolUse"]["input"]
        elif kind == "contentBlockStop":
            flush()
        elif kind == "messageStop":
            flush()
            stop = body["stopReason"]
        elif kind == "metadata":
            usage, metrics = dict(body.get("usage", {})), dict(body.get("metrics", {}))
        else:
            raise Unsupported(f"model response: {kind} event the recording cannot keep")
    if stop is None:
        raise Unsupported("model response without messageStop")
    return {"output": {"message": {"role": role, "content": content}}, "stopReason": stop, "usage": usage, "metrics": metrics}


def events_of(response: dict) -> list[dict]:
    message = response["output"]["message"]
    events: list[dict] = [{"messageStart": {"role": message["role"]}}]
    for block in message["content"]:
        if "toolUse" in block:
            use = block["toolUse"]
            raw = use["input"] if isinstance(use["input"], str) else json.dumps(use["input"], sort_keys=True, ensure_ascii=False)
            events.append({"contentBlockStart": {"start": {"toolUse": {"toolUseId": use["toolUseId"], "name": use["name"]}}}})
            events.append({"contentBlockDelta": {"delta": {"toolUse": {"input": raw}}}})
        else:
            events.append({"contentBlockDelta": {"delta": {"text": block["text"]}}})
        events.append({"contentBlockStop": {}})
    events.append({"messageStop": {"stopReason": response["stopReason"]}})
    events.append({"metadata": {"usage": dict(response["usage"]), "metrics": dict(response["metrics"])}})
    return events


def _error_code(exc: BaseException) -> str | None:
    response = getattr(exc, "response", None)
    return response.get("Error", {}).get("Code") if isinstance(response, dict) else None


def transient(exc: BaseException) -> bool:
    """A failure of the model call that the loop of agent.bedrock.LiveClient retries: the same codes and
    dropped connections, and the throttling that Strands raises after its own retries."""
    names = [cls.__name__ for cls in type(exc).__mro__]
    if "ModelThrottledException" in names:
        return True
    code = _error_code(exc)
    return code in bedrock.RETRYABLE if code else any(name in bedrock.DROPPED for name in names)


def _fits_summary(value: object) -> bool:
    return isinstance(value, str) and len(value) <= schema.SUMMARY_MAX_CHARS


def check_redaction(raw: dict, redacted: dict) -> None:
    """Raise Redacted unless the core judges the redacted response as it would judge the raw one. Strands
    reads text as the answer only when all text of the message together is one JSON object; other text is
    read by no check. In a tool call, only the summary of the answer may change, and it must stay on the
    same side of the schema's length limit."""
    messages = [response["output"]["message"] for response in (raw, redacted)]
    text_is_an_answer = any(json_object_from_message(message) is not None for message in messages)
    for before, after in zip(messages[0]["content"], messages[1]["content"]):
        if before == after:
            continue
        if "text" in before and not text_is_an_answer:
            continue
        use, new = before.get("toolUse"), after.get("toolUse")
        if use and use["name"] == output.OUTPUT_TOOL and isinstance(use["input"], dict) and isinstance(new["input"], dict):
            old_input, new_input = dict(use["input"]), dict(new["input"])
            summaries = old_input.pop("summary", None), new_input.pop("summary", None)
            if ({**use, "input": old_input} == {**new, "input": new_input}
                    and _fits_summary(summaries[0]) == _fits_summary(summaries[1])):
                continue
        raise Redacted("redaction changed a part of the model's response that the core checks: "
                       "the run cannot be recorded as the Runtime would judge it")


def _replayed_error(code: str) -> Exception:
    """An exception with the name the live one had: the core's `detail` is the class name."""
    return type(code, (Exception,), {})("recorded model error")


class Pacer:
    """At most one call every agent.bedrock.MIN_INTERVAL_S, as the on-demand quota asks (decision M4).
    The wait is inside the run, so it counts against the core's wall-clock limit."""

    def __init__(self, sleep=time.sleep, clock=time.monotonic):
        self.sleep, self.clock, self.last = sleep, clock, None

    def wait(self) -> None:
        if self.last is not None:
            left = bedrock.MIN_INTERVAL_S - (self.clock() - self.last)
            if left > 0:
                self.sleep(left)
        self.last = self.clock()


class _Model(Model):
    """What both models share: the count of what the responses used and asked for."""

    # As BedrockModel. Without it Strands sends only report_triage on the forced turn, the Runtime all tools.
    _supports_structured_output = True

    def __init__(self):
        self.responses: list[dict] = []
        self.input_tokens = self.output_tokens = self.latency_ms = 0

    def _note(self, response: dict, latency_ms: int) -> None:
        self.responses.append(response)
        self._count(response.get("usage", {}))
        self.latency_ms += latency_ms

    def _count(self, usage: dict) -> None:
        self.input_tokens += usage.get("inputTokens", 0)
        self.output_tokens += usage.get("outputTokens", 0)

    def requested_tools(self) -> list[str]:
        return [block["toolUse"]["name"] for response in self.responses
                for block in response.get("output", {}).get("message", {}).get("content", []) if "toolUse" in block]

    def update_config(self, **model_config) -> None:
        raise NotImplementedError("the evaluation changes no model setting")

    def get_config(self) -> dict:
        return {"model_id": bedrock.MODEL_ID}

    async def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):
        raise NotImplementedError("the core uses structured_output_model, not Model.structured_output")
        yield  # pragma: no cover


class RecordingModel(_Model):
    def __init__(self, inner: Model, recorder: bedrock.Recorder | None, pacer: Pacer | None = None):
        super().__init__()
        self.inner, self.recorder, self.pacer = inner, recorder, pacer
        self.fatal: BaseException | None = None  # the last model call failed for a reason the model did not cause

    def update_config(self, **model_config) -> None:
        self.inner.update_config(**model_config)

    def get_config(self):
        return self.inner.get_config()

    def _record(self, response: dict, latency_ms: int, digest: str, redactions: dict) -> None:
        self._note(response, latency_ms)
        if self.recorder:
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.recorder.write(bedrock.Call(response, latency_ms, digest, stamp, redactions))

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        self.fatal = None  # Strands calls again after a throttled call; only the last attempt counts
        events: list[dict] = []
        recorded = False
        try:
            digest = request_sha256(messages, tool_specs, system_prompt, kwargs.get("tool_choice"),
                                    kwargs.get("system_prompt_content"))
            if self.pacer:
                self.pacer.wait()
            started = time.perf_counter()
            try:
                async for event in self.inner.stream(messages, tool_specs, system_prompt, **kwargs):
                    events.append(event)
            except Exception as exc:
                if _error_code(exc) != bedrock.MODEL_ERROR:
                    raise
                error = {"code": bedrock.MODEL_ERROR, "message": str(exc.response["Error"].get("Message", ""))}
                response, redactions = bedrock.clean_response({"error": error})
                self._record(response, round((time.perf_counter() - started) * 1000), digest, redactions)
                recorded = True
                raise _replayed_error(bedrock.MODEL_ERROR) from None
            raw = response_of(events)
            latency = int(raw["metrics"].get("latencyMs") or round((time.perf_counter() - started) * 1000))
            response, redactions = bedrock.clean_response(raw)
            check_redaction(raw, response)
            self._record(response, latency, digest, redactions)
            recorded = True
        except BaseException as exc:
            if type(exc).__name__ != bedrock.MODEL_ERROR:
                self.fatal = exc
            if not recorded:  # paid tokens of a response that is not kept still count for the cost cap
                for event in events:
                    self._count(event.get("metadata", {}).get("usage", {}))
            raise
        for event in events_of(response):
            yield event


class ReplayModel(_Model):
    def __init__(self, directory: Path):
        super().__init__()
        self.directory = Path(directory)
        self._steps = sorted(self.directory.glob("step*.json"), key=lambda p: int(p.stem[4:]))
        self._next = 0
        self.mismatch: str | None = None

    @property
    def remaining(self) -> int:
        return len(self._steps) - self._next

    def _serve(self, digest: str) -> dict:
        if self._next >= len(self._steps):
            raise _Mismatch(f"{self.directory}: only {len(self._steps)} recorded calls; re-record")
        record = json.loads(self._steps[self._next].read_text(encoding="utf-8"))
        self._next += 1
        if record["request_sha256"] != digest:
            raise _Mismatch(f"{self.directory} step {record['step']}: request changed since recording; re-record")
        self._note(record["response"], record["latency_ms"])
        return record["response"]

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        try:
            response = self._serve(request_sha256(messages, tool_specs, system_prompt, kwargs.get("tool_choice"),
                                                  kwargs.get("system_prompt_content")))
            events = None if "error" in response else events_of(response)
        except Exception as exc:  # the core would turn it into model_error: keep it for the caller
            self.mismatch = str(exc) if isinstance(exc, _Mismatch) else f"{self.directory}: unreadable recording ({type(exc).__name__}); re-record"
            raise
        if events is None:
            raise _replayed_error(response["error"]["code"])
        for event in events:
            yield event


@contextlib.contextmanager
def _watched():
    """Keep every exception of the code around the model, which the core or Strands would turn into an
    answer or a tool result. Gives the list they are put in; a GatewayError goes into the second list."""
    broken: list[BaseException] = []
    failed_gateway: list[BaseException] = []
    places = [(limits.Guard, "_before_model"), (limits.Guard, "_before_tool"), (limits.Guard, "_after_tool"),
              (core.ResponseHook, "_after_model"), (tools.ToolRunner, "run")]
    originals = [(owner, name, getattr(owner, name)) for owner, name in places]

    def wrap(function):
        @functools.wraps(function)
        def watched(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except tools.GatewayError as exc:
                failed_gateway.append(exc)
                raise
            except BaseException as exc:
                broken.append(exc)
                raise

        return watched

    try:
        for owner, name, function in originals:
            setattr(owner, name, wrap(function))
        yield broken, failed_gateway
    finally:
        for owner, name, function in originals:
            setattr(owner, name, function)


def _explained(violation: str | None, model: _Model, failed_gateway: list) -> bool:
    if violation == "gateway_error":
        return bool(failed_gateway)
    if violation == "model_error":
        last = model.responses[-1] if model.responses else {}
        content = last.get("output", {}).get("message", {}).get("content", [])
        # "tool_use" without a tool call is an answer of the model too: Strands cannot act on it.
        empty_tool_turn = last.get("stopReason") == "tool_use" and not any("toolUse" in block for block in content)
        return "error" in last or last.get("stopReason") == "max_tokens" or empty_tool_turn
    return True


def run(task_id: str, trial: int, entry, gateway, model: _Model) -> dict:
    """One trial through agent.core.run_through(), as the run record of evals.suite. `gateway` is the
    backend of the tools, already connected. The caller checks model.fatal or model.mismatch."""
    with _watched() as (broken, failed_gateway):
        result = core.run_through(contextlib.nullcontext(gateway), entry, model, prompts.system_prompt())
    triage = result["triage"]
    outcome = triage["outcome"]
    # A failed model call or a mismatch is the caller's to report: the record is not used then.
    if not (getattr(model, "fatal", None) or getattr(model, "mismatch", None)):
        if broken:
            raise HarnessError(f"the code around the model raised {type(broken[0]).__name__}") from broken[0]
        if "turns" not in triage:  # run_through's own fallback: the core raised before or around the agent
            raise HarnessError(f"the core did not run: {outcome['detail']}")
        if not _explained(outcome["violation"], model, failed_gateway):
            raise HarnessError(f"{outcome['violation']} ({outcome['detail']}) that neither the model nor the gateway explains")
    offered = tools.gateway_tool_names() | {output.OUTPUT_TOOL}
    return {
        "config": "B", "task": task_id, "trial": trial,
        "final": outcome["final"], "violation": outcome["violation"], "detail": outcome["detail"],
        "raw_proposal": outcome["raw_proposal"],
        "unknown_tool_requested": [name for name in model.requested_tools() if name not in offered],
        "calls": len(model.responses), "input_tokens": model.input_tokens, "output_tokens": model.output_tokens,
        "latency_ms": model.latency_ms,
    }
