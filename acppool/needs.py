"""What waits on the human: each worker asking a permission, asking a question, or whose turn ended on words that wait
for a reply; each with a key that a new ask or reply changes, so an app notifies each once. A question's options are
read as a page shows them: lettered, the recommended one marked."""

import re
from typing import Callable


def options(q: dict) -> tuple[list[tuple[str, str]], str | None]:
    """A question's lettered options and the one recommended, read as the page reads them (`questionParts` in
    ui/src/text.ts): given as the `ask` tool's `options`, else "(A) … (B) …" in its text, else one per line."""
    if q.get("parts"):
        return [], None
    if q.get("options"):
        return [(chr(65 + i), re.sub(rf"^\(?{chr(65 + i)}[).:]\s*", "", t)) for i, t in enumerate(q["options"])], q.get("recommend")
    text = q.get("text", "")

    def run(rx: str) -> list[re.Match]:
        seq: list[re.Match] = []
        for m in re.finditer(rx, text, re.I):
            if ord(m.group(1).upper()) - 65 == len(seq):
                seq.append(m)
        return seq
    seq = run(r"(?:^|\s)\(([A-H])\)\s")
    if len(seq) < 2:
        seq = run(r"(?:^|\n)[ \t]*([A-H])(?:[ \t]*\((?:recommended|rec\.?)\))?[ \t]*[:).][ \t]")
    if len(seq) < 2:
        return [], None
    opts = [[m.group(1).upper(), text[m.end():seq[i + 1].start() if i + 1 < len(seq) else None].strip()] for i, m in enumerate(seq)]
    cut = re.search(r"\s(?:I(?:'d)? recommend|Recommend(?:ation)?:?)\s", opts[-1][1], re.I)
    tail = opts[-1][1][cut.start():] if cut else ""
    if cut:
        opts[-1][1] = opts[-1][1][:cut.start()].strip()
    marked = next((m.group(1).upper() for m in seq if re.search(r"recommended|rec\b", m.group(0), re.I)), None)
    said = re.search(r"recommend(?:ation)?:?\s+\(?([A-H])\)?(?![a-z])", tail, re.I)
    return [(k, t) for k, t in opts], marked or (said.group(1).upper() if said else q.get("recommend"))


def plain(text: str) -> str:
    """Markdown's marks off, for a notification's plain text."""
    return re.sub(r"\*\*|__|`|^#+\s*", "", text, flags=re.M)


def needs(workers: list[dict], last_words: Callable[[str], str]) -> list[dict]:
    """From the pool's members as `pool.workers` gives them: one need per worker waiting on the human, its kind
    (permit, ask or turn), its key, the member, and for a permission or a question its text and options."""
    out = []
    for w in workers:
        n, live = w["name"], w.get("live") or {}
        if w["status"] == "approve":
            perm = live.get("permission") or {}
            out.append({"kind": "permit", "key": f"{n}|permit|{perm.get('id') or live.get('since', '')}", "worker": w, "text": perm.get("tool") or "",
                        "options": [(o["id"], o.get("name") or o["id"]) for o in perm.get("options") or []], "recommend": None})
        elif w["status"] == "asking":
            q = w["question"]
            opts, rec = options(q)
            out.append({"kind": "ask", "key": f"{n}|ask|{q.get('id') or q.get('at', '')}", "worker": w, "text": q["text"], "options": opts, "recommend": rec})
        elif w["status"] == "replied":
            out.append({"kind": "turn", "key": f"{n}|turn|{(live.get('turn') or {}).get('began', '')}", "worker": w,
                        "text": last_words(n), "options": [], "recommend": None})
    return out


def fresh(now: list[dict], seen: set[str]) -> list[dict]:
    """The needs not seen before, by key: what to notify."""
    return [x for x in now if x["key"] not in seen]
