"""Visitor chat and one-use suggestions. Only the player can confirm real movement."""
from malecns_lab.exhibit.agent import action_name, confirmation
from malecns_lab.exhibit.agent_policy import choose
from malecns_lab.exhibit.live import Unavailable


def chat(server, body, *, emit=None):
    app = server.app
    state = app.snapshot()
    answer = server.agent.reply(body, state, on_text=(lambda text: emit("delta", text=text)) if emit else None)
    if "suggest" not in answer and "face" not in answer:
        return 200, answer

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
    return 200, answer


def dismiss(server, body):
    return 200, {"dismissed": server.app.dismiss_suggestion(body.get("id"))}
