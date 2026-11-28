"""Files the human attaches to a message: kept in a folder by their content, and named in the message's text as
`![name](upload:<id>)`, so a message keeps them whichever way it reaches the agent (steered into its turn, queued, an
answer). `prompt`, as `Config.prompt`, turns each into what the agent reads: its path, and an image block for an image."""

import base64
import hashlib
import mimetypes
import re
from pathlib import Path

ID = r"[0-9a-f]{16}\.[a-z0-9]{1,8}"
LINK = re.compile(rf"!\[([^\]]*)\]\(upload:({ID})\)")
IMAGES = {"image/png", "image/jpeg", "image/gif", "image/webp"}  # what a model reads as an image


def link(name: str, id_: str) -> str:
    return f"![{re.sub(r'[][]', '', name)}](upload:{id_})"


def kind_of(f: Path) -> str:
    return mimetypes.guess_type(f.name)[0] or "application/octet-stream"


class Uploads:
    def __init__(self, folder: Path, max_bytes: int = 20 << 20):
        self.folder, self.max = Path(folder), max_bytes

    def save(self, name: str, kind: str, data: str) -> dict:
        """A file sent base64: kept under its hash, so the same file sent twice is kept once."""
        raw = base64.b64decode(data, validate=True)
        if not raw:
            raise ValueError("an empty file")
        if len(raw) > self.max:
            raise ValueError(f"{name} is over {self.max >> 20} MB")
        ext = (Path(name).suffix[1:] or (mimetypes.guess_extension(kind) or ".bin")[1:]).lower()
        if not re.fullmatch(r"[a-z0-9]{1,8}", ext):
            ext = "bin"
        id_ = f"{hashlib.sha256(raw).hexdigest()[:16]}.{ext}"
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / id_).write_bytes(raw)
        return {"id": id_, "name": name, "type": kind, "size": len(raw), "link": link(name, id_)}

    def path_of(self, id_: str) -> Path | None:
        if not re.fullmatch(ID, id_):
            return None
        f = self.folder / id_
        return f if f.is_file() else None

    def prompt(self, text: str, images: bool = True) -> list[dict]:
        """A message as the agent's prompt: each attachment named by its path in the text, and, when the agent reads
        images, each image after the text as one."""
        blocks: list[dict] = []

        def named(m: re.Match) -> str:
            f = self.path_of(m.group(2))
            if not f:
                return f"[attachment {m.group(1)!r}: no longer kept]"
            kind = kind_of(f)
            if images and kind in IMAGES:
                blocks.append({"type": "image", "mimeType": kind, "data": base64.b64encode(f.read_bytes()).decode()})
                return f"[image {m.group(1)!r}, attached below; its file: {f}]"
            return f"[attached file {m.group(1)!r}: {f}]"

        return [{"type": "text", "text": LINK.sub(named, text)}, *blocks]
