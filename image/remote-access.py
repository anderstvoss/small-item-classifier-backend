#!/usr/bin/env python3
"""Validate local build options and stage only public keys/password hashes."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--enable-remote-access", action="store_true")
    parser.add_argument("--ssh-auth", choices=("key", "password", "none"), default="key")
    parser.add_argument("--ssh-public-key", type=Path)
    parser.add_argument("--ssh-password-file", type=Path)
    parser.add_argument("--ssh-user", default="classifier-debug")
    parser.add_argument("--remote-desktop", choices=("both", "vnc", "rdp", "off"), default="both")
    parser.add_argument("--rdp-password-file", type=Path, help="Separate RDP account password for key/none SSH")
    parser.add_argument("--ethernet-mode", choices=("direct", "dhcp"), default="direct")
    parser.add_argument("--hostname", default="classifier-pi")
    parser.add_argument("--ethernet-interface", default="eth0")
    parser.add_argument("--remote-sudo", action="store_true")
    args = parser.parse_args(argv)
    if not args.enable_remote_access:
        parser.error("remote options require --enable-remote-access")
    if (not re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", args.ssh_user)
            or args.ssh_user in {"root", "classifier", "nobody", "sshd"}):
        parser.error("choose a separate, non-system login name")
    if not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", args.hostname):
        parser.error("hostname must be a single DNS label")
    if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}", args.ethernet_interface)
            or args.ethernet_interface == "lo"):
        parser.error("invalid Ethernet interface")
    if args.ssh_auth == "none" and args.ethernet_mode != "direct":
        parser.error("credential-free SSH is only allowed in direct mode")
    if bool(args.ssh_public_key) != (args.ssh_auth == "key"):
        parser.error("provide --ssh-public-key only and always in key mode")
    if bool(args.ssh_password_file) != (args.ssh_auth == "password"):
        parser.error("provide --ssh-password-file only and always in password mode")

    if args.rdp_password_file and (args.remote_desktop not in {"both", "rdp"} or args.ssh_auth == "password"):
        parser.error("separate RDP password only applies to RDP with key/none SSH")
    if args.remote_desktop in {"both", "rdp"} and args.ssh_auth != "password" and args.ssh_user == "sic-rdp":
        parser.error("sic-rdp is reserved for the separate RDP login")

    credential = ""
    rdp_credential = ""
    try:
        if args.ssh_auth == "key":
            credential = args.ssh_public_key.read_text().strip()
            if not re.fullmatch(r"(?:ssh-(?:ed25519|rsa)|ecdsa-sha2-\S+|sk-\S+) [A-Za-z0-9+/=]+(?: [^\r\n]*)?", credential):
                parser.error("expected one OpenSSH public key (not a private key)")
            subprocess.run(["ssh-keygen", "-l", "-f", str(args.ssh_public_key)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif args.ssh_auth == "password":
            password = args.ssh_password_file.read_bytes().rstrip(b"\r\n")
            if not password or any(c in password for c in (b"\n", b"\r", b"\0")):
                parser.error("password file must contain one nonempty line")
            credential = subprocess.run(
                ["openssl", "passwd", "-6", "-stdin"], input=password + b"\n",
                check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            ).stdout.decode("ascii").strip()
            if not credential.startswith("$6$"):
                parser.error("could not hash password")
        if args.rdp_password_file:
            password = args.rdp_password_file.read_bytes().rstrip(b"\r\n")
            if not password or any(c in password for c in (b"\n", b"\r", b"\0")):
                parser.error("RDP password file must contain one nonempty line")
            rdp_credential = subprocess.run(
                ["openssl", "passwd", "-6", "-stdin"], input=password + b"\n",
                check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            ).stdout.decode("ascii").strip()
            if not rdp_credential.startswith("$6$"):
                parser.error("could not hash RDP password")
    except (OSError, UnicodeError, subprocess.CalledProcessError):
        parser.error("could not read or validate credential; check path and host tools")

    os.umask(0o077)
    args.stage.mkdir(mode=0o700)
    try:
        for name, value in {
            "auth": args.ssh_auth, "user": args.ssh_user, "desktop": args.remote_desktop,
            "mode": args.ethernet_mode, "hostname": args.hostname.lower(),
            "interface": args.ethernet_interface, "sudo": str(int(args.remote_sudo)),
            "credential": credential, "rdp-credential": rdp_credential,
        }.items():
            (args.stage / name).write_text(value + "\n", encoding="utf-8")
        here = Path(__file__).resolve().parent
        for name in ("install-remote-access.sh", "remote-account.sh", "remote-desktop.sh", "remote-preview.py"):
            shutil.copyfile(here / name, args.stage / {
                "install-remote-access.sh": "install.sh",
                "remote-account.sh": "account.sh",
                "remote-desktop.sh": "desktop.sh",
                "remote-preview.py": "preview.py",
            }[name])
    except BaseException:
        shutil.rmtree(args.stage)
        raise
    if args.remote_desktop in {"both", "rdp"} and args.ssh_auth != "password" and not rdp_credential:
        print("RDP account sic-rdp remains locked until a password is provisioned; VNC/SSH are unaffected.")
    if args.ssh_auth == "none":
        print("WARNING: any permitted Ethernet peer can log in without credentials.")
    if args.remote_sudo:
        print("WARNING: remote account has passwordless root privileges.")


if __name__ == "__main__":
    main()
