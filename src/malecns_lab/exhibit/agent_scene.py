"""Private context assembled immediately before each model call, never stored as a chat turn."""
import json

from .arena import HALF_EXTENTS


def decision_prompt(base, pose, tools):
    forward, left = HALF_EXTENTS
    # Only trusted map coordinates and names from this request's actual tool schemas.
    scene = {
        "pose": pose,
        "arena": {"origin": "current_calibrated_origin", "forward_m": [-forward, forward], "left_m": [-left, left]},
        "tools": [schema["function"]["name"] for schema in tools],
    }
    return (base + "\n面向观众说话时，讲完当前话题就收住，不在句尾附加行走距离、转向角度、当前位置或资料来源。"
            "观众明确问走了多远、转了多少或消息出自哪里时，直接用已核实的记录回答所问的那一项。"
            "\n本轮决策快照（仅供判断，不主动播报）：以当前标定原点为中心，"
            f"前后各 {forward:g} 米、左右各 {left:g} 米。forward_m 向前为正，left_m 向左为正；"
            "yaw_deg 以标定时的正前方为零、左转为正。pose 为 null 表示此刻位置和朝向未知，不用历史终点或指令推算。"
            "tools 是这次调用实际提供的工具；空列表表示只能回答，调用仍受参数及执行端约束。\n"
            + json.dumps(scene, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
