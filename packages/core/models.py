"""Model snapshots. Only the explicit download command accesses the Hub."""

import shutil
from pathlib import Path
from urllib.request import urlopen

EMBED = (
    "sentence-transformers/all-MiniLM-L6-v2@1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
)
NLI = "cross-encoder/nli-deberta-v3-small@fa2804872c3b4bd748f38c0185cc85775361e735"


def download(root: Path):
    for ref in (EMBED, NLI):
        repo, sha = ref.split("@")
        directory = root / sha
        directory.mkdir(parents=True, exist_ok=True)
        for filename in ("config.json", "tokenizer.json", "onnx/model.onnx"):
            dest = directory / Path(filename).name
            if dest.exists():
                continue
            print("Downloading", repo, filename, flush=True)
            tmp = dest.with_suffix(".part")
            with (
                urlopen(
                    f"https://huggingface.co/{repo}/resolve/{sha}/{filename}",
                    timeout=120,
                ) as response,
                tmp.open("wb") as out,
            ):
                shutil.copyfileobj(response, out)
            tmp.replace(dest)


if __name__ == "__main__":
    download(Path(".models"))
