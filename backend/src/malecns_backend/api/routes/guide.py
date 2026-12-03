"""Visitor chat and one-use suggestions. Only the player can confirm real movement."""
from contextlib import nullcontext

from ...chat_context import ContextStale
from ...chat_history import TurnFailure
from malecns_lab.exhibit.agent import action_name, confirmation
from malecns_lab.exhibit.agent_policy import choose, remember_turn
from malecns_lab.exhibit.agent_provider import ProviderError, VisitorGone
from malecns_lab.exhibit.live import Unavailable


def reset_context(server, body):
    server.chat_contexts.reset(body.get("session"))
    if voice := getattr(server, "voice", None):
        voice.reset(body.get("session"))
    return 200, {"reset": True}


def history(server, body):
    return 200, server.chat_contexts.history(body.get("session"), before=body.get("before"), after=body.get("after"))


def follow(server, body, *, emit=None):
    if emit is None:
        raise ValueError("需要流式读取")
    return 200, server.chat_contexts.follow(body.get("session"), body.get("turn"), emit, body.get("offset", 0))


def chat(server, body, *, emit=None, transient=False, voice_ticket=None):
    # Legacy clients are stateless. Never use the shared exhibit/display token
    # or the robot session as the visitor's conversation identity.
    contexts = server.chat_contexts if "session" in body else None
    resumable = body.get("resumable") is True
    if resumable and (not contexts or not emit or not body.get("turn")):
        raise ValueError("无效的上下文请求")
    ticket = contexts.begin(body["session"], turn=body.get("turn") if resumable else None,
                            question=body.get("text"), transient=transient) if contexts else None
    voice = getattr(server, "voice", None)
    if voice and voice_ticket is None:
        voice_ticket = voice.begin(body.get("session"), thinking=True)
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
        kwargs = {"memory": ticket.memory} if ticket else {}
        answer = server.agent.reply(body, state, on_text=delta if emit else None, **kwargs)
        if "suggest" in answer or "face" in answer:
            # Reset and committing an effect for this conversation are ordered;
            # a delayed tool result must not act on behalf of the next visitor.
            with contexts.guard(ticket) if ticket else nullcontext():
                if voice and "face" in answer:
                    voice.finish_thinking(voice_ticket)
                spoken_face = _perform_intent(app, state, body, answer, publish if emit else None)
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


def _perform_intent(app, state, body, answer, emit):
    if emit:
        emit("status", state="working")  # Last disconnect check before applying a completed, validated intent.
    lang = answer["lang"]
    cue, face = answer.pop("suggest", None), answer.pop("face", None)
    try:
        app.claim_agent_turn(body.get("turn"), state["seq"])
        if face:
            result = app.agent_expression(face, state["session"], state["seq"])
            if result["status"] == "preview":
                answer["text"] = choose(lang, "已把表情预览发到控制屏。", "I sent the expression preview to the control screen.")
            else:
                answer["text"] = choose(lang, "头屏已接收这次表情请求。", "The head display accepted the expression request.")
            if result.get("speech_accepted") is False:
                answer["text"] = choose(lang, "头屏已接收表情，语音未确认。", "Expression accepted; audio was not confirmed.")
            return face if result["status"] in ("preview", "accepted") else None
        elif app.mode == "real":
            app.offer_suggestion(cue, state["seq"])
            answer["text"] = confirmation(cue, lang, True)
        else:
            app.simulate_agent_action(cue, state["seq"])
            label = action_name(cue, lang)
            answer["text"] = choose(
                lang, f"已请仿真里的 X2 试试「{label}」，看控制屏上的反馈吧。",
                f"I asked the simulated X2 to try “{label}”. Watch the control screen for feedback.",
            )
    except Unavailable:
        answer["text"] = confirmation(cue, lang, False) if cue else choose(
            lang, "这次没有收到头屏确认。", "There was no confirmation from the head display.",
        )


def dismiss(server, body):
    return 200, {"dismissed": server.app.dismiss_suggestion(body.get("id"))}
