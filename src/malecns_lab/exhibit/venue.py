"""External Ubuntu sender: restrict DDS to the commissioned direct Ethernet link.

No service discovery, robot command, network reconfiguration, or peer probing here.
"""
import ipaddress
import json
import os
import platform
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def wired_profile(site, route, sysnet=Path("/sys/class/net")):
    nic=site["interface"]
    if not isinstance(nic,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,15}",nic):
        raise ValueError("现场有线网口名称无效")
    local,peer=(ipaddress.IPv4Address(site[k]) for k in ("local_ip","robot_ip"))
    if local==peer or any(a.is_loopback or a.is_unspecified or a.is_multicast or a.is_reserved for a in (local,peer)):
        raise ValueError("需要两个不同的单播开发网地址")
    dev=sysnet/nic
    if ((dev/"wireless").exists() or (dev/"phy80211").exists() or not (dev/"device").exists()
            or (dev/"type").read_text().strip()!="1" or (dev/"carrier").read_text().strip()!="1"):
        raise ValueError("请接入已配置的物理以太网口，不使用无线或虚拟网口")
    if (len(route)!=1 or route[0].get("dev")!=nic or route[0].get("prefsrc")!=str(local)
            or route[0].get("dst") not in (str(peer),f"{peer}/32") or route[0].get("gateway")
            or route[0].get("type","unicast")!="unicast"):
        raise ValueError("到 X2 的直连路由与现场有线配置不符")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<profiles xmlns="http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles">
  <transport_descriptors><transport_descriptor>
    <transport_id>x2_wired</transport_id><type>UDPv4</type>
    <interfaceWhiteList><address>{local}</address></interfaceWhiteList>
  </transport_descriptor></transport_descriptors>
  <participant profile_name="x2_venue" is_default_profile="true"><rtps>
    <builtin>
      <metatrafficUnicastLocatorList><locator><udpv4><address>{local}</address></udpv4></locator></metatrafficUnicastLocatorList>
      <initialPeersList><locator><udpv4><address>{peer}</address></udpv4></locator></initialPeersList>
    </builtin>
    <userTransports><transport_id>x2_wired</transport_id></userTransports><useBuiltinTransports>false</useBuiltinTransports>
  </rtps></participant>
</profiles>
"""


def bind_wired_dds(state_dir, output_dir):
    if (sys.platform!="linux" or platform.machine()!="x86_64" or os.getenv("ROS_DOMAIN_ID","0")!="0"
            or os.getenv("ROS_DISCOVERY_SERVER")):
        raise RuntimeError("现场需要 x86-64 Linux 开发机、已核验的 DDS 域 0 和直连发现")
    try:
        site=json.loads((state_dir/"venue-network.json").read_text())
        peer=str(ipaddress.IPv4Address(site["robot_ip"]))
        data=subprocess.run(["ip","-j","-4","route","get",peer],capture_output=True,check=True,timeout=2)
        xml=wired_profile(site,json.loads(data.stdout))
        with tempfile.NamedTemporaryFile("w",dir=output_dir,suffix=".xml",prefix="wired-",delete=False) as f:
            f.write(xml)
        for key in ("FASTRTPS_DEFAULT_PROFILES_FILE","FASTDDS_DEFAULT_PROFILES_FILE"): os.environ[key]=f.name
    except (KeyError,TypeError,ValueError,OSError,subprocess.SubprocessError) as exc:
        raise RuntimeError(f"现场有线预检未通过：{exc}") from exc
