"""Compatibility entry for turn-only callers; the exhibit uses the four-axis HeldStick."""
from .joystick import HeldStick, STICK, TURN_PROGRESS as PROGRESS_RAD

ENTRY_RAD_S = STICK["left"][0]


class HeldPivot(HeldStick):
    def __init__(self, entry, sensor):
        if abs(entry) != ENTRY_RAD_S:
            raise ValueError("未知的转向起步指令")
        super().__init__("left" if entry > 0 else "right", sensor)

    def command(self, now, sensor, odom_stamp, *, walking, yaw):
        return super().command(now, sensor, odom_stamp, walking=walking, progress=self.sign*yaw)
