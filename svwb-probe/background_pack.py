"""Install the separately distributed gallery artwork using its manifest."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from zipfile import ZipFile

MANIFEST = "背景包.json"
PRODUCT = "影之诗助手背景包"
VERSION = "1.0.0"
ART_FILE = re.compile(r"hi_\d+(?:\.hd)?\.(?:webp|jpg|mp4)")
MAX_FILE = 64 * 1024**2
MAX_TOTAL = 2 * 1024**3


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def make_manifest(folder):
    renderable = {path.stem for path in folder.glob("hi_*.webp") if ART_FILE.fullmatch(path.name)}
    files = {}
    for path in sorted(folder.iterdir()):
        if not path.is_file():
            continue
        name = path.name
        if name == "names.json" or (ART_FILE.fullmatch(name) and name.split(".", 1)[0] in renderable):
            files[name] = {"size": path.stat().st_size, "sha256": digest(path)}
    manifest = {"format": 1, "product": PRODUCT, "version": VERSION, "files": files}
    validate(manifest)
    return manifest


def validate(manifest):
    if (not isinstance(manifest, dict) or manifest.get("format") != 1
            or manifest.get("product") != PRODUCT):
        raise ValueError("这是不同格式的背景包。")
    if "version" in manifest and not re.fullmatch(r"\d+\.\d+\.\d+", str(manifest["version"])):
        raise ValueError("背景包版本号无效。")
    files = manifest.get("files")
    if not isinstance(files, dict) or not any(name.endswith(".webp") for name in files):
        raise ValueError("背景包缺少可用背景图。")
    size = 0
    art = {name[:-5] for name in files if name.endswith(".webp")}
    for name, entry in files.items():
        if name != "names.json" and (not ART_FILE.fullmatch(name) or name.split(".", 1)[0] not in art):
            raise ValueError("背景包有未识别的资源文件。")
        if (not isinstance(entry, dict) or type(entry.get("size")) is not int
                or not 0 < entry["size"] <= MAX_FILE
                or not re.fullmatch(r"[a-f0-9]{64}", str(entry.get("sha256", "")))):
            raise ValueError("背景包校验信息无效。")
        size += entry["size"]
    if size > MAX_TOTAL:
        raise ValueError("背景包超出大小限制。")
    return files


@contextmanager
def source(path):
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            manifests = [entry for entry in archive.namelist()
                         if PurePosixPath(entry).name == MANIFEST]
            if len(manifests) != 1:
                raise ValueError("这份 ZIP 里没有唯一的背景包清单。")
            prefix = PurePosixPath(manifests[0]).parent
            with archive.open(manifests[0]) as stream:
                manifest = read_manifest(stream)
            yield manifest, lambda name: archive.open(str(prefix / "home" / name))
    else:
        if path.name != MANIFEST:
            raise ValueError(f"请选择 ZIP 或解压目录中的「{MANIFEST}」。")
        with path.open("rb") as stream:
            manifest = read_manifest(stream)
        home = path.parent / "home"
        yield manifest, lambda name: (home / name).open("rb")


def read_manifest(stream):
    data = stream.read(256 * 1024 + 1)
    if len(data) > 256 * 1024:
        raise ValueError("背景包清单超出大小限制。")
    return json.loads(data)


def install(path, assets):
    """Verify every image and video before placing it in the gallery."""
    path, assets = Path(path), Path(assets)
    with source(path) as (manifest, open_file):
        files = validate(manifest)
        assets.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".background-pack-", dir=assets) as temporary:
            stage = Path(temporary)
            for name, entry in files.items():
                remaining = entry["size"]
                check = hashlib.sha256()
                with open_file(name) as stream, (stage / name).open("wb") as output:
                    while remaining:
                        block = stream.read(min(1024 * 1024, remaining))
                        if not block:
                            break
                        remaining -= len(block)
                        check.update(block)
                        output.write(block)
                    if remaining or stream.read(1) or check.hexdigest() != entry["sha256"]:
                        raise ValueError(f"背景文件校验失败，请重新下载：{name}")
            target = assets / "home"
            target.mkdir(exist_ok=True)
            for name in sorted(files, key=lambda name: name == "names.json"):
                current = target / name
                if current.is_file() and current.stat().st_size == files[name]["size"]:
                    if digest(current) == files[name]["sha256"]:
                        continue
                os.replace(stage / name, current)
    return sum(name.endswith(".webp") for name in files)
