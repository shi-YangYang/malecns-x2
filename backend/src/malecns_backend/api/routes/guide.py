"""Visitor chat and one-use suggestions. HTTP chat can only offer robot effects; microphone admission is out of band."""
from contextlib import nullcontext
import re

from ...chat_context import ContextBusy, ContextStale
from ...chat_history import TurnFailure
from malecns_lab.exhibit.agent import command_label, requested_action
from malecns_lab.exhibit.agent_policy import normal, remember_turn
from .media import preview_cue
from malecns_lab.exhibit.agent_tools import local_call
from malecns_lab.exhibit.agent_provider import ProviderError, VisitorGone
from malecns_lab.exhibit.live import Unavailable
from malecns_lab.exhibit.agent_receipts import asks_position, position


def reset_context(server, body):
    server.chat_contexts.reset(body.get("session"))
    if voice := getattr(server, "voice", None):
        voice.reset(body.get("session"))
    return 200, {"reset": True}


def _show_narration(server):
    guard = getattr(server, "autonomy", None)
    if not guard: return False
    with guard.lock:
        return guard.mode == "free" and getattr(getattr(server, "voice", None), "owner", None) == "free:"+guard.rev


def voice_input(server, body, *, read_only=False):
    dialogue = getattr(server, "voice_input", None)
    result = dialogue.command(body, **({"read_only":True} if read_only else {})) if dialogue is not None else {"state":"offline"}
    # Output is independent of mic availability. No grant or subscription is created by a read.
    if body.get("op") == "status" and (voice := getattr(server, "voice", None)) and voice.busy():
        result = {**result, "speaking":True}
        if _show_narration(server) and not (dialogue and dialogue.interacting()):
            result["background"] = True   # The mic waits for quiet; text doesn't.
    return 200, result


def history(server, body):
    return 200, server.chat_contexts.history(body.get("session"), before=body.get("before"), after=body.get("after"))


def follow(server, body, *, emit=None):
    if emit is None:
        raise ValueError("需要流式读取")
    return 200, server.chat_contexts.follow(body.get("session"), body.get("turn"), emit, body.get("offset", 0))


def chat(server, body, *, emit=None, transient=False, voice_ticket=None, spoken=None, admitted_read_only=None, restrict_body=False):
    guard = getattr(server, "autonomy", None)
    admission = (guard.admission(internal=True, visitor=True, priority=True, body_effect=not restrict_body)
                 if guard and admitted_read_only is None else nullcontext(admitted_read_only))
    with admission as read_only:
        return _visitor_chat(server, body, emit=emit, transient=transient, voice_ticket=voice_ticket,
                             spoken=spoken, read_only=bool(read_only or restrict_body))


def _visitor_chat(server, body, *, emit=None, transient=False, voice_ticket=None, spoken=None, read_only=False):
    # Legacy clients are stateless. Never use the shared exhibit/display token
    # or the robot session as the visitor's conversation identity.
    contexts = server.chat_contexts if "session" in body else None
    resumable = body.get("resumable") is True
    if resumable and (not contexts or not emit or not body.get("turn")):
        raise ValueError("无效的上下文请求")
    voice = getattr(server, "voice", None)
    if resumable and spoken is None and voice_ticket is None:
        mic = getattr(server, "voice_input", None)
        background = read_only and _show_narration(server)
        if ((voice and voice.busy() and not background) or
                (mic and (mic.interacting() if background else mic.command({"op":"status"})["state"] == "occupied"))):
            raise ContextBusy("正在回答上一条消息")
    ticket = contexts.begin(body["session"], turn=body.get("turn") if resumable else None,
                            question=body.get("text"), transient=transient) if contexts else None
    if voice and voice_ticket is None:
        voice_ticket = voice.begin(body.get("session"), thinking=not read_only)
    queued_speech = False
    spoken_face = None
    failure = "chat_error"
    try:
        def publish(kind, **fields):
            if ticket and ticket.live:
                ticket.live.publish(kind, fields)
            emit(kind, **fields)

        def delta(text):
            if contexts and not contexts.is_current(ticket):
                raise ContextStale()
            publish("delta", text=text)

        if emit:
            publish("status", state="thinking")  # Admission is visible to reloads before the first frame.
        app = server.app
        state = app.snapshot()
        if asks_position(body.get("text")):
            state["visitor_position"] = position(app, state.get("session"))
        kwargs = {"memory": ticket.memory} if ticket else {}
        if read_only: kwargs["read_only"] = True
        if spoken is not None:
            kwargs["microphone"] = True  # Exact voice commands run the local tool graph without a model round trip.
        answer = server.agent.reply(body, state, on_text=delta if emit else None, **kwargs)
        receipt = None
        if read_only and ("suggest" in answer or "face" in answer):
            answer = {"lang":answer["lang"],"text":"","question":body["text"]}
            receipt = {"status":"free_mode_declined","dispatched":False}
        elif "suggest" in answer or "face" in answer:
            # Commit exactly once. Never hold the state lock during language generation.
            with contexts.guard(ticket) if ticket else nullcontext():
                if voice and "face" in answer:
                    voice.finish_thinking(voice_ticket)
                receipt, spoken_face = _perform_intent(app,state,body,answer,publish if emit else None,spoken)
        if receipt is not None:
            # A writer failure cannot turn an accepted action into a failed/retriable command.
            answer["receipt"] = receipt
            try:
                words = server.agent.describe(body["text"],answer["lang"],state,receipt,
                                              read_only=read_only,on_text=delta if emit else None)
                answer.update(words)
            except ProviderError as exc:
                answer.update(text="",error=exc.code)
        if ticket:
            keep = not answer.get("error") and remember_turn(body["text"], answer["text"])
            if not contexts.finish(ticket, body["text"], answer["text"], reply=answer, remember=keep):
                raise ContextStale()
        if voice and not answer.get("error"):
            # Speak the committed answer, not its token deltas or a restored history page.
            if spoken_face:
                if server.app.mode == "dev": preview_cue(voice,voice_ticket,spoken_face,answer["lang"])
            else:
                queued_speech = voice.say(voice_ticket, answer["text"])
                if queued_speech is True:
                    answer["speech_queued"] = True  # Live receipt, not part of replayable history.
        return 200, answer
    except (ProviderError, TurnFailure) as exc:
        failure = exc.code
        raise
    except VisitorGone:
        failure = "visitor_gone"
        raise
    finally:
        if voice and not queued_speech:
            voice.finish_thinking(voice_ticket)
        if ticket:
            contexts.cancel(ticket, failure)


def _perform_intent(app, state, body, answer, emit, spoken):
    if emit:
        emit("status", state="working")
    lang = answer["lang"]
    cue, face = answer.pop("suggest", None), answer.pop("face", None)
    target = face or cue
    def outcome(status, **facts):
        return {"action":target,"label":command_label(target,lang),"status":status,**facts}
    pending=outcome("awaiting_visitor_confirmation",expires_in_seconds=60,dispatched=False)
    try:
        app.claim_agent_turn(body.get("turn"), state["seq"])
        if spoken is None:
            app.offer_suggestion(target, state["seq"])
            return pending, None
        q = normal(body["text"]).strip(" .!?。！？")
        intent = local_call(q, requested_action(q), None)
        expected = ("play_expression", {"face":face}) if face else ("request_motion", {"cue":cue})
        if intent != expected or re.search(r"推荐|建议|\b(?:suggest|recommend)\b", q):
            return outcome("not_an_explicit_order",dispatched=False), None
        result = app.execute_spoken(target, spoken, state["seq"])
        if result["status"] == "confirmation_required":
            return pending, None
        if face:
            return outcome(result["status"],speech_accepted=result.get("speech_accepted")),face
        return outcome("request_accepted",completion_confirmed=False),None
    except Unavailable:
        current = app.snapshot()
        return outcome("not_confirmed", target_status=current.get("target_status"),
                       busy=bool(current.get("face_busy") or (current.get("current") or {}).get("phase") in
                                 {"stimulus","decoded","sent","measured","stopping"}),retry=False),None


def accept(server, body):
    if set(body) != {"id", "session"}:
        raise ValueError("无效的确认请求")
    result = server.app.accept_suggestion(body.get("id"), body.get("session"))
    if result.get("status")=="preview" and (voice := getattr(server, "voice", None)):
        preview_cue(voice,voice.begin(),result["face"],server.app.speech_language)
    return 200, result


def dismiss(server, body):
    if set(body) != {"id"}:
        raise ValueError("无效的取消请求")
    return 200, {"dismissed": server.app.dismiss_suggestion(body.get("id"))}
