#!/usr/bin/env python3
"""Once on a commissioned PC2: install a restricted key, not a shared login password."""
import argparse
import base64
import getpass
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import socket
import stat
import subprocess

from pc2_verify_publishers import CONF, PEER, local_ids


def require(value, message):
    if not value: raise ValueError(message)


def fingerprint(key):
    return "SHA256:"+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


# Only byte-verified previous read-only probes are eligible for upgrade.
PRE_ARENA_SHA = "de3daacdd8cc6229f173e83788a7c45dae956ea90da1f4106ee9213d892bae24"


PRE_ROTATION_SHA = "c7c5bc99491cea461570b49796198ac48bba419aac45eb3e6c69cdb9f047b486"


def previous_probe(remote, target, line, found):
    for digest in (PRE_ARENA_SHA, PRE_ROTATION_SHA):
        previous = remote.parent/("source-proof-"+digest[:16])/"probe.py"
        old = line.replace(str(target).encode(), str(previous).encode())
        if found == [old]:
            return previous, digest, old
    raise ValueError("不改动其他用途的公钥")


def swap_project_line(original, old, new):
    rows = original.splitlines(keepends=True)
    require(sum(r.rstrip(b"\r\n")==old for r in rows)==1,"旧核验器授权不唯一")
    return b"".join(new+r[len(old):] if r.rstrip(b"\r\n")==old else r for r in rows)


def main():
    import paramiko  # Only commissioning needs it; normal operation uses OpenSSH.
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("fingerprint", help="SOC0 Ed25519 SHA256 fingerprint verified at commissioning")
    cli.add_argument("--upgrade-probe",action="store_true",help="升级本项目先前登记的只读采样器，保留主机登记、公钥和限制")
    args = cli.parse_args()
    os.umask(0o077)
    CONF.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(CONF.resolve()==CONF and CONF.stat().st_uid==os.getuid() and not CONF.stat().st_mode & 0o077, "登记目录权限不符")
    probe = (Path(__file__).resolve().parents[1]/"deploy/soc0_readonly_probe.py").read_bytes()
    sha = hashlib.sha256(probe).hexdigest()
    with socket.create_connection((PEER,22),timeout=6,source_address=("10.0.1.41",0)) as sock, paramiko.Transport(sock) as t:
        t.get_security_options().key_types = ("ssh-ed25519",)
        t.start_client(timeout=6)
        key = t.get_remote_server_key()
        require(fingerprint(key)==args.fingerprint, "运控板主机指纹不匹配，未发送登录凭据")
        known = CONF/"known_hosts"
        expected = f"{PEER} ssh-ed25519 {key.get_base64()}\n"
        if known.exists(): require(known.read_text()==expected, "已有不同的运控板主机登记")
        password = getpass.getpass("仅本次使用的 SOC0 run 密码：")
        t.auth_password("run", password, fallback=False); del password
        with paramiko.SFTPClient.from_transport(t) as s:
            def read(path, n):
                with s.open(str(path), "rb") as f: data=f.read(n+1)
                require(len(data)<=n, "文件超出预期"); return data
            home = PurePosixPath(s.normalize("."))
            require(str(home)=="/home/run", "不是已核验的二开用户")
            require(hashlib.sha256(read("/agibot/protected/sn",256).strip()).hexdigest()==local_ids()[0], "两块板的机器人序列号不符")
            require(read("/etc/ssh/ssh_host_ed25519_key.pub",2048).split()[:2]==[b"ssh-ed25519",key.get_base64().encode()], "SOC0 主机公钥不符")
            owner = s.stat(str(home)).st_uid
            def owned(path, isdir):
                st=s.lstat(str(path)); require(st.st_uid==owner and not st.st_mode & 0o022 and
                  (stat.S_ISDIR(st.st_mode) if isdir else stat.S_ISREG(st.st_mode)), "二开目录或文件权限不符")
            def directory(path):
                try: owned(path, True)
                except FileNotFoundError: s.mkdir(str(path),mode=0o700); owned(path,True)
            remote = home
            for part in (".local","share","malecns-x2","source-proof-"+sha[:16]):
                remote=remote/part; directory(remote)
            def newfile(path, data, mode):
                with s.open(str(path),"wx") as f: f.write(data)
                s.chmod(str(path),mode)
            target=remote/"probe.py"
            try: owned(target,False)
            except FileNotFoundError: newfile(target,probe,0o500)
            require(read(target,len(probe))==probe, "已存在不同的只读核验器")
            private=CONF/"identity"
            if args.upgrade_probe:
                require(private.is_file() and private.with_suffix(".pub").is_file(), "升级需要原有登记")
            if not private.exists():
                subprocess.run(["ssh-keygen","-q","-t","ed25519","-N","","-C","malecns-read-writers","-f",str(private)],check=True)
            pub=private.with_suffix(".pub").read_text().strip().split()
            require(len(pub)>=2 and pub[0]=="ssh-ed25519" and re.fullmatch("[A-Za-z0-9+/=]+",pub[1]),"项目公钥不符")
            line=(f'restrict,from="10.0.1.41",command="/usr/bin/python3 -I -B {target}" '
                  f'{pub[0]} {pub[1]} malecns-read-writers').encode()
            directory(home/".ssh")
            auth=home/".ssh/authorized_keys"
            try: owned(auth,False); original=read(auth,1024*1024)
            except FileNotFoundError:
                require(not args.upgrade_probe, "升级需要原有授权")
                newfile(auth,b"",0o600); original=b""
            found=[x for x in original.splitlines() if pub[1].encode() in x.split()]
            if args.upgrade_probe:
                require(found, "升级需要原有只读公钥")
            if found and found!=[line] and args.upgrade_probe:
                previous, digest, old = previous_probe(remote, target, line, found)
                owned(previous,False)
                require(hashlib.sha256(read(previous,65536)).hexdigest()==digest,"旧只读采样器字节不符")
                backup=remote/"authorized_keys.before"
                try: newfile(backup,original,0o600)
                except OSError: require(read(backup,1024*1024)==original,"授权备份不匹配")
                updated=swap_project_line(original,old,line)
                tmp=auth.parent/("malecns-authorized-"+os.urandom(12).hex())
                newfile(tmp,updated,0o600)
                try:
                    require(read(auth,1024*1024)==original and read(tmp,1024*1024)==updated,"授权列表正在变更")
                    s.posix_rename(str(tmp),str(auth))
                finally:
                    try: s.remove(str(tmp))
                    except FileNotFoundError: pass
                require(read(auth,1024*1024)==updated,"只读核验器切换结果不符")
            elif found:
                require(found==[line],"该公钥已有不同用途，未修改；升级本项目旧核验器须显式 --upgrade-probe")
            else:
                backup=remote/"authorized_keys.before"
                try: newfile(backup,original,0o600)
                except OSError:
                    require(read(backup,1024*1024)==original,"已有不同的备份，未改动授权")
                require(read(auth,1024*1024)==original,"授权列表正在变更，未改动")
                with s.open(str(auth),"ab") as f:
                    f.write((b"\n" if original and not original.endswith(b"\n") else b"")+line+b"\n")
                after=read(auth,1024*1024)
                require(after.startswith(original) and after.splitlines().count(line)==1, "公钥追加结果不符")
            if not known.exists():
                with known.open("x") as f: f.write(expected)
    print("只读核验公钥已配置。原有授权保留；私钥只在 PC2。")


if __name__=="__main__": main()
