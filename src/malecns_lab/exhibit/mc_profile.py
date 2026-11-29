"""Wire contract of the commissioned LX2501 MC publisher, not the SDK header enum."""
import json
import os
from pathlib import Path
import re
import stat


PROFILE = "lx2501-t2d5-v1.1.5-mc-stand4-move5"
STABLE, MOVING, SAFE = 4, 5, 6
MC, ODOM = "/aima/mc/common/state", "/aima/mc/leg_odometry"
TYPES = ("aimdk_msgs/msg/McCommonState", "nav_msgs/msg/Odometry")


class WireProfile:
    def __init__(self, endpoints):
        self.endpoints = endpoints

    @classmethod
    def read(cls, runs):
        # Commissioning is an operator-side operation. Never learn a whitelist from
        # seeing a 4, or use these numbers with an unidentified robot/firmware.
        p = Path(runs) / ".x2-mc-wire.json"
        try:
            s = p.lstat()
            if (p.resolve() != p or not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid()
                    or s.st_mode & 0o077 or s.st_size > 4096):
                return None
            return cls.parse(json.loads(p.read_bytes()))
        except (OSError, ValueError, RuntimeError):
            return None

    @classmethod
    def parse(cls, v):
        try:
            if v["profile"] != PROFILE: return None
            ends = []
            for key, typ in zip(("mc", "odom"), TYPES):
                e = v[key]
                if (e["type"] != typ or e["ns"] != "/" or not re.fullmatch(r"mc_ros2_node[0-9]+",e["name"])
                        or not re.fullmatch(r"[0-9a-f]{48}",e["gid"]) or not int(e["gid"][:24],16)):
                    return None
                ends.append((e["name"], e["ns"], e["gid"], typ))
            if (ends[0][0] != ends[1][0] or ends[0][2][:24] != ends[1][2][:24]
                    or ends[0][2] == ends[1][2]):
                return None
            return cls(tuple(ends))
        except (KeyError, TypeError, ValueError):
            return None

    def matches(self, node):
        for topic, expected in zip((MC, ODOM), self.endpoints):
            writers = node.get_publishers_info_by_topic(topic)
            if len(writers) != 1: return False
            i = writers[0]
            if (i.node_name, i.node_namespace, bytes(i.endpoint_gid).hex(), i.topic_type) != expected:
                return False
        return True
