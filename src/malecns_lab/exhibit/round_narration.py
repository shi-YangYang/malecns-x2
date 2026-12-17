"""Visitor-facing narration of an already decided outcome. Never changes the round."""
from .contract import PRESETS
from .drive import DIRECTIONS, HEADING_GUARD, LINEAR_STALLED, TURN_STALLED


def result_line(mode, phase, key, message, metrics, *, halted):
    end = metrics.get("end")
    if end == "dance_played": return message
    if end in ("turn_target_reached","turn_target_missed","turn_unverified"):
        return message
    if end == "link_lost":
        return "无线连接断了，没有收到机器人最后的回执。"
    if metrics.get("receipt_recovered") and metrics.get("stopped"):
        return "机器人已回报停稳。连接恢复后可以重新点选。"
    if (end == "arena_boundary" or phase in ("accepted", "released", "not_started")
          or metrics.get("operation_exit") and phase in ("cancelled", "stopped") and end in (None, "expired", "release")):
        return message
    if phase == "neutral":
        return "方向键回中了。"
    if mode == "real" and phase == "completed" and key in DIRECTIONS:
        return "收到运动反馈，松手后机器人停稳了。"
    if phase == "completed" and key == "forward":
        return f"机器人往前走了 {metrics['forward_m']*100:.0f} 厘米，站稳了！"
    if phase == "completed" and key == "backward":
        return f"机器人往后退了 {-metrics['forward_m']*100:.0f} 厘米，站稳了！"
    if phase == "completed" and key in ("left", "right"):
        return f"机器人向{'左' if key == 'left' else '右'}转了 {abs(metrics['yaw_deg']):.0f}°，站稳了！"
    if phase == "completed" and key == "idle":
        return "机器人站稳了。"
    if phase == "completed" and key in PRESETS:
        return f"看，机器人做完了「{PRESETS[key]['label']}」！"
    if end == HEADING_GUARD and not halted:
        return "我有点走偏了，已经站稳。松开方向键，再按就能继续。"
    if end == TURN_STALLED and metrics.get("stopped"):
        return "没有持续向这个方向转动，机器人已停稳。请松开方向键。"
    if end == LINEAR_STALLED and metrics.get("stopped"):
        return "没有持续向这个方向移动，机器人已停稳。请松开方向键。"
    if end == "expired":
        return "按住信号中断了，我停下来了。" if metrics.get("stopped") else "按住信号中断了，这次没有启动。"
    if phase == "cancelled" and end == "release":
        return "松手了，这次没有启动。"
    if phase == "stopped" and metrics.get("stopped"):
        return "收到，机器人已经停稳了。"
    if phase in ("stopped", "cancelled"):
        return "这次动作取消了。"
    if phase == "yielded":
        return "手柄接手了，这次互动已结束。"
    if phase == "held":
        return "这次信号没听清，机器人没有动。"
    return "这次没有确认动作完成。"
