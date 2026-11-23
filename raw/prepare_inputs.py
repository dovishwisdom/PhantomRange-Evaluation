"""Verify and safely unpack the four original Windows evidence archives.

No experiment is executed. ZIP bytes and member bytes are preserved; Windows
backslash member paths are normalized only in the separate extracted directory.
"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import zipfile

ARCHIVES = {
    "D4-20261027-194245.zip": ("original-pilot", "8f6753e8a3c309e5ba4145648adb95dda9eadbf07bb1e0fe22a51f761a39106d"),
    "D4-original-core.zip": ("original-core", "f7993fee31270f2b43c8cccf767344444e24c26652797bb72da0830ee2ee7a37"),
    "D4-r2-followup-evidence.zip": ("r2-followup", "a2bafa3ebf6907969dc916c23d337afaf0b06631945ee72a14f999533e89c0a8"),
    "D4-r2-crypto-20261029-171048.zip": ("aesgcm", "0c7a9e6f1dfc9b1584be0c98df88be9f25b30752b77683d87800855c56f4da79"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    for name, (_, expected) in ARCHIVES.items():
        path = args.archives / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Archive identity differs: {name}")
    args.output.mkdir(parents=True, exist_ok=False)
    inventory = []
    for name, (folder, expected) in ARCHIVES.items():
        source = (args.archives / name).resolve()
        destination = (args.output / folder).resolve()
        members = []
        with zipfile.ZipFile(source) as archive:
            if archive.testzip() is not None:
                raise ValueError(f"ZIP CRC error: {name}")
            if sum(i.file_size for i in archive.infolist()) > 100 * 2**20:
                raise ValueError("Unexpected extraction size")
            for info in archive.infolist():
                relative = PurePosixPath(info.filename.replace("\\", "/"))
                if (relative.is_absolute() or ".." in relative.parts or
                        any(":" in p for p in relative.parts) or
                        stat.S_ISLNK(info.external_attr >> 16)):
                    raise ValueError(f"Unsafe ZIP member: {info.filename}")
                target = destination / relative
                if (info.filename.endswith(("/", "\\")) or
                        stat.S_ISDIR(info.external_attr >> 16) or info.external_attr & 16):
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                data = archive.read(info)
                with target.open("xb") as stream:
                    stream.write(data)
                members.append({"archive_member": info.filename,
                                "relative_path": relative.as_posix(), "bytes": len(data),
                                "sha256": hashlib.sha256(data).hexdigest()})
        inventory.append({"archive": str(source), "sha256": expected,
                          "extracted_root": str(destination), "members": members})
    (args.output / "extraction-manifest.json").write_text(
        json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
    print("Verified four archives; original files unchanged.")


if __name__ == "__main__":
    main()
