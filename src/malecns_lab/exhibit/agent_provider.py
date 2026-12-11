"""OpenAI-compatible Chat Completions transport for Pip; no retries or response-token budget."""
import json
import logging
import re
from http.client import HTTPException
from urllib import error, request


class ProviderError(Exception):
    """Safe to report the code to an operator, never the provider body, key or URL."""
    def __init__(self, code, status=None):
        self.code, self.status = code, status
        super().__init__(f"HTTP {status}: {code}" if status else code)


class VisitorGone(Exception):
    """The local response closed. In particular, do not replay an interrupted tool turn."""


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _error_code(obj):
    err = obj.get("error", obj) if isinstance(obj, dict) else {}
    code = err.get("code") if isinstance(err, dict) else None
    return code if isinstance(code, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", code) else "provider_error"


def _events(response):
    data = []
    for raw in response:
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            yield "\n".join(data)
            data.clear()
    if data:
        raise ProviderError("incomplete_event")


def _assemble(response, offered, on_text):
    text, reasoning = [], []
    finish = None
    ids, names, args = [], [], []
    call_type = None
    for data in _events(response):
        if data == "[DONE]":
            if finish == "stop" and not ids and not names and not args:
                answer = "".join(text)
                if answer.strip():
                    return answer
            if finish == "tool_calls" and offered and call_type == "function":
                call_id, name = "".join(ids), "".join(names)
                if (re.fullmatch(r"[A-Za-z0-9_-]{1,128}", call_id)
                        and name in {t["function"]["name"] for t in offered}):
                    return {"id": call_id, "name": name, "args": json.loads("".join(args)),
                            "reasoning_content": "".join(reasoning), "content": "".join(text) or None}
            raise ProviderError("incomplete_completion")
        event = json.loads(data)
        if "error" in event:
            raise ProviderError(_error_code(event))
        choices = event["choices"]
        if not choices:  # Usage-only event after finish_reason.
            continue
        if len(choices) != 1 or finish is not None or choices[0].get("index", 0) != 0:
            raise ProviderError("unexpected_choice")
        choice = choices[0]
        delta = choice.get("delta") or {}
        if delta.get("refusal") or delta.get("function_call"):
            raise ProviderError("unsupported_delta")
        # Keep reasoning private and only for the same tool loop, as required by DeepSeek.
        if offered and delta.get("reasoning_content"):
            reasoning.append(delta["reasoning_content"])
        content = delta.get("content")
        if content is not None:
            if not isinstance(content, str):
                raise ProviderError("unexpected_content")
            if content:
                text.append(content)
                if on_text and not offered:
                    on_text(content)
        for part in delta.get("tool_calls") or []:
            if not offered or part.get("index") != 0:
                raise ProviderError("unexpected_tool_call")
            if part.get("type"):
                if part["type"] != "function":
                    raise ProviderError("unexpected_tool_type")
                call_type = part["type"]
            fn = part.get("function") or {}
            ids.append(part.get("id") or "")
            names.append(fn.get("name") or "")
            args.append(fn.get("arguments") or "")
        finish = choice.get("finish_reason")
        if finish not in (None, "stop", "tool_calls"):
            raise ProviderError("unfinished_" + (finish if finish in ("length", "content_filter") else "answer"))
    raise ProviderError("incomplete_stream")


_last_delivery = None


def _delivery(status):
    # Observe real requests only. Never log prompts, credentials or provider bodies.
    global _last_delivery
    if status != _last_delivery:
        logging.getLogger(__name__).log(logging.INFO if status == "ready" and _last_delivery is None
                                        else logging.WARNING, "cloud conversation: %s", status)
        _last_delivery = status


def complete(url, model, key, prompt, context, *, tools=None, trail=(), on_text=None):
    try:
        answer = _request(url, model, key, prompt, context, tools=tools, trail=trail, on_text=on_text)
    except ProviderError as exc:
        _delivery(f"HTTP {exc.status}" if exc.status else exc.code)
        raise
    _delivery("ready")
    return answer


def _request(url, model, key, prompt, context, *, tools, trail, on_text):
    messages = [{"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)}, *trail]
    payload = {"model": model, "messages": messages, "stream": True, "reasoning_effort": "low"}
    if tools:
        payload.update(tools=tools, tool_choice="auto")
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = request.Request(url, json.dumps(payload, ensure_ascii=False).encode(), headers)
    try:
        # Socket idle timeout, not an overall limit on a long, healthy answer.
        with request.build_opener(_NoRedirect()).open(req, timeout=40) as res:
            if res.headers.get_content_type() != "text/event-stream":
                raise ProviderError("expected_event_stream")
            return _assemble(res, tools, on_text)
    except error.HTTPError as exc:
        with exc:
            try:
                code = _error_code(json.loads(exc.read(8192)))
            except (ValueError, UnicodeError):
                code = "provider_http_error"
        raise ProviderError(code, exc.code) from None
    except (OSError, HTTPException):
        raise ProviderError("provider_connection") from None
    except (ValueError, TypeError, AttributeError, KeyError, IndexError):
        raise ProviderError("invalid_provider_stream") from None
