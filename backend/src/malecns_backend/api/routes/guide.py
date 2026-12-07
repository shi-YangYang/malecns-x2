"""Visitor chat and one-use suggestions. HTTP chat can only offer robot effects; microphone admission is out of band."""
from contextlib import nullcontext
import re

from ...chat_context import ContextBusy, ContextStale
from ...chat_history import TurnFailure
from malecns_lab.exhibit.agent import command_label, confirmation, free_refusal, requested_action
from malecns_lab.exhibit.agent_policy import choose, normal, remember_turn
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
        if read_only and ("suggest" in answer or "face" in answer):
            answer = {"lang":answer["lang"], "question":None, "text":free_refusal(answer["lang"])}
        elif "suggest" in answer or "face" in answer:
            # Reset and committing an effect for this conversation are ordered;
            # a delayed tool result must not act on behalf of the next visitor.
            with contexts.guard(ticket) if ticket else nullcontext():
                if voice and "face" in answer:
                    voice.finish_thinking(voice_ticket)
                spoken_face = _perform_intent(app, state, body, answer, publish if emit else None, spoken)
        if ticket:
            keep = not answer.get("error") and remember_turn(body["text"], answer["text"])
            if not contexts.finish(ticket, body["text"], answer["text"], reply=answer, remember=keep):
                raise ContextStale()
        if voice and not answer.get("error"):
            # Speak the committed answer, not its token deltas or a restored history page.
            if spoken_face:
                if server.app.mode == "dev": voice.cue(voice_ticket, spoken_face)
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
    try:
        app.claim_agent_turn(body.get("turn"), state["seq"])
        if spoken is None:
            app.offer_suggestion(target, state["seq"])
            answer["text"] = confirmation(target, lang, True)
            return
        # Recommendations can open a typed ticket but are not voice orders. Bind
        # the effect to this utterance, never to the conversation or the model alone.
        q = normal(body["text"]).strip(" .!?。！？")
        intent = local_call(q, requested_action(q), None)
        expected = ("play_expression", {"face":face}) if face else ("request_motion", {"cue":cue})
        if intent != expected or re.search(r"推荐|建议|\b(?:suggest|recommend)\b", q):
            answer["text"] = choose(lang,"这次没有执行。想试的话，直接说动作或表情的名字就好。",
                                  "Nothing was sent. Say the move or expression you want to try.")
            return
        result = app.execute_spoken(target, spoken, state["seq"])
        if result["status"] == "confirmation_required":
            answer["text"] = confirmation(target, lang, True)
            return
        if face:
            answer["text"] = (choose(lang,"控制屏已收到表情预览。","The expression preview is ready.")
                              if result["status"]=="preview" else
                              choose(lang,"头屏已接收这次表情请求。","The head display accepted the expression."))
            if result.get("speech_accepted") is False:
                answer["text"] = choose(lang,"头屏已接收表情，语音未确认。","Expression accepted; audio was not confirmed.")
            return face
        label = command_label(target, lang)
        answer["text"] = choose(lang,f"已请求「{label}」。",f"Requested: {label}.")
    except Unavailable:
        if cue in ("left", "right"):
            current = app.snapshot()
            status = current.get("target_status")
            if status != "ready" or not current.get("session"):
                device = choose(lang, "机器人", "the robot") if current.get("mode") == "real" else choose(lang, "仿真", "the simulator")
                why = choose(lang, f"{device}尚未就绪，等连接就绪后再试。", f"Wait for {device} to connect and become ready.")
            elif current.get("face_busy") or (current.get("current") or {}).get("phase") in {"stimulus", "decoded", "sent", "measured", "stopping"}:
                why = choose(lang, "当前互动还没结束，请稍后再试。", "An interaction is still in progress. Try again when it finishes.")
            else:
                why = choose(lang, "现场控制状态已变化，请查看控制页后再试。", "The control state changed. Check the control screen and try again.")
            label = command_label(cue, lang)
            answer["text"] = choose(lang, f"我听懂了，是「{label}」。{why}这次没有发出动作。",
                                    f"You asked for “{label}”. {why} No motion was sent.")
            return
        answer["text"] = (confirmation(target,lang,False) if spoken is None else
                          choose(lang,"这次指令未获确认，不会自动重试。","This request was not confirmed and won’t be retried."))


def accept(server, body):
    if set(body) != {"id", "session"}:
        raise ValueError("无效的确认请求")
    result = server.app.accept_suggestion(body.get("id"), body.get("session"))
    if result.get("status")=="preview" and (voice := getattr(server, "voice", None)):
        voice.cue(voice.begin(), result["face"])
    return 200, result


def dismiss(server, body):
    if set(body) != {"id"}:
        raise ValueError("无效的取消请求")
    return 200, {"dismissed": server.app.dismiss_suggestion(body.get("id"))}
