#!/usr/bin/env python3
"""Read-only audit of a raw Pi 4 disk image; no loop mounts or sudo needed."""
import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys


def run(*argv):
    return subprocess.run(argv, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True).stdout.strip()


def field(image, part, sector, name):
    return run("blkid", "-p", "-O", str(part["start"] * sector),
               "-S", str(part["size"] * sector), "-s", name, "-o", "value", str(image))


def partition_id(table, part, index):
    if table["label"] == "dos":
        return f"{int(table['id'], 16):08x}-{index:02x}"
    if table["label"] == "gpt":
        return part["uuid"].lower()
    raise ValueError("Unsupported partition table: " + table["label"])


def audit(image):
    image = image.resolve(strict=True)
    if not image.is_file():
        raise ValueError("Expected uncompressed regular disk image")
    table = json.loads(run("sfdisk", "--json", str(image)))["partitiontable"]
    sector = table.get("sectorsize", 512)
    parts = table["partitions"]
    if len(parts) != 2:
        raise ValueError("Expected Pi OS boot + root partition layout")
    boot, root = parts
    if not (0 < boot["start"] < boot["start"] + boot["size"] <= root["start"]
            and (root["start"] + root["size"]) * sector <= image.stat().st_size):
        raise ValueError("Partition layout overlaps or exceeds raw image")
    if field(image, boot, sector, "TYPE") != "vfat":
        raise ValueError("First partition is not FAT")
    if field(image, root, sector, "TYPE") != "ext4":
        raise ValueError("Second partition is not ext4")
    fat = f"{image}@@{boot['start'] * sector}"
    def read(name):
        return run("mcopy", "-i", fat, "::/" + name, "-")
    def exists(name):
        return subprocess.run(["mdir", "-i", fat, "::/" + name],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    cmdline = read("cmdline.txt")
    if len(cmdline.splitlines()) != 1:
        raise ValueError("cmdline.txt must contain exactly one kernel command line")
    config = read("config.txt")
    required = ("start4.elf", "fixup4.dat", "bcm2711-rpi-4-b.dtb", "kernel8.img")
    missing = [name for name in required if not exists(name)]
    if missing:
        raise ValueError("Missing standard Pi 4 boot artifacts: " + ", ".join(missing))
    if not exists("overlays"):
        raise ValueError("Missing firmware overlays")
    roots = [arg[5:] for arg in shlex.split(cmdline) if arg.startswith("root=")]
    if len(roots) != 1:
        raise ValueError("Expected exactly one root= argument")
    partuuid = partition_id(table, root, 2)
    rootarg = roots[0]
    if rootarg.upper().startswith("PARTUUID="):
        expected = "PARTUUID=" + partuuid
    elif rootarg.upper().startswith("UUID="):
        expected = "UUID=" + field(image, root, sector, "UUID")
    elif rootarg.startswith("LABEL="):
        expected = "LABEL=" + field(image, root, sector, "LABEL")
    else:
        raise ValueError("Use a partition/filesystem identifier for root=, not a device path")
    if rootarg.lower() != expected.lower():
        raise ValueError(f"Incorrect root mapping: {rootarg}; expected {expected}")
    # Configuration may contain conditional sections; show settings rather
    # than interpreting firmware conditionals or guessing the selected kernel.
    settings = [line.strip() for line in config.splitlines()
                if re.match(r"\s*(\[|(?:kernel|arm_64bit|auto_initramfs|camera_auto_detect|dtoverlay|enable_uart|dtparam|include)\s*=)", line)]
    return {"image": str(image), "partition_table": table["label"],
            "boot_mib": round(boot["size"] * sector / 2**20, 1),
            "root_mib": round(root["size"] * sector / 2**20, 1),
            "root_argument": rootarg, "root_partuuid": partuuid,
            "pi4_files": list(required), "initramfs8_present": exists("initramfs8"),
            "boot_config_settings": settings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--reference-image", type=Path,
                        help="Known-booting raw Pi OS image; compare layout/settings, not UUIDs")
    args = parser.parse_args()
    try:
        result = {"candidate": audit(args.image)}
        if args.reference_image:
            result["reference"] = audit(args.reference_image)
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"Boot image audit failed: {exc}", file=sys.stderr)
        return 1
    print("PASS: raw FAT boot files and root target are structurally consistent; physical boot not proven.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
