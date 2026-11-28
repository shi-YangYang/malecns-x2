"""Prepare two private TLS identities offline; does not contact or configure either machine."""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from malecns_lab.exhibit.pc2_wire import ident


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--ip",type=ipaddress.IPv4Address,required=True,help="PC2 Wi-Fi IPv4 address")
    p.add_argument("--port",type=int,default=8843)
    p.add_argument("--media-port",type=int,help="Separate paired camera/head-screen port (default: motion port + 1)")
    p.add_argument("--pc2-state-dir",type=Path,required=True,help="Absolute path inside the approved PC2 runtime")
    p.add_argument("--build-report",type=Path,default=ROOT/"data/malecns_v2/build_report.json")
    a=p.parse_args();out=a.out.resolve();g=json.loads(a.build_report.read_text())["graph_sha256"]
    media_port=a.port+1 if a.media_port is None else a.media_port
    if not 1024<=media_port<=65535 or media_port==a.port: p.error("需要独立的媒体端口")
    if (ROOT in (*out.parents,out) or not ident(g,64) or not a.pc2_state_dir.is_absolute()
            or not 1024<=a.port<=65535 or a.ip.is_unspecified or a.ip.is_multicast or a.ip.is_reserved):
        p.error("请选择仓库外的新目录、有效的图身份、端口及单台 PC2 地址")
    os.umask(0o077);out.mkdir(mode=0o700)
    try:
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            w=Path(tmp)
            def run(*args):subprocess.run(["openssl",*map(str,args)],cwd=w,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True)
            (w/"ca.cnf").write_text("[req]\ndistinguished_name=dn\n[dn]\n[ca]\nbasicConstraints=critical,CA:true,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n")
            new=["-newkey","rsa:3072","-nodes"]
            run("req","-x509","-sha256",*new,"-subj","/CN=MaleCNS offline pair","-days","366","-config","ca.cnf","-extensions","ca",
                "-keyout","ca.key","-out","ca.pem")
            pins={}
            for name,usage in (("pc2","serverAuth"),("9000p","clientAuth")):
                d=out/name;d.mkdir()
                run("req","-new","-sha256",*new,"-subj","/CN="+name,"-keyout",d/"key.pem","-out","leaf.csr")
                (w/"ext").write_text("basicConstraints=critical,CA:false\nkeyUsage=critical,digitalSignature\n"
                    +"extendedKeyUsage="+usage+"\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n"
                    +("subjectAltName=DNS:pc2.malecns.invalid\n" if name=="pc2" else ""))
                run("x509","-req","-sha256","-in","leaf.csr","-CA","ca.pem","-CAkey","ca.key","-set_serial","0x"+secrets.token_hex(16),
                    "-days","365","-extfile","ext","-out",d/"cert.pem")
                shutil.copyfile(w/"ca.pem",d/"ca.pem")
                pins[name]=hashlib.sha256(ssl.PEM_cert_to_DER_cert((d/"cert.pem").read_text())).hexdigest()
            for name,peer in (("pc2","9000p"),("9000p","pc2")):
                cfg=dict(ip=str(a.ip),port=a.port,media_port=media_port,ca="ca.pem",key="key.pem",cert="cert.pem",peer_sha256=pins[peer])
                if name=="pc2": cfg.update(state_dir=str(a.pc2_state_dir),graph_sha256=g)
                else: cfg["server_name"]="pc2.malecns.invalid"
                (out/name/"site.json").write_text(json.dumps(cfg,indent=2)+"\n")
    except BaseException:
        shutil.rmtree(out);raise
    print("配对文件已写入",out/"9000p","和",out/"pc2","；未连接任何设备。")


if __name__=="__main__":main()
