"""Model snapshots. Only the explicit download command accesses the Hub."""

import argparse
import hashlib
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


def download_llm(root: Path):
    dest = root / "qwen.gguf"
    tmp = root / "qwen.part"
    if not dest.exists():
        url = "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf"
        with urlopen(url, timeout=120) as response, tmp.open("wb") as out:
            shutil.copyfileobj(response, out)
    path = dest if dest.exists() else tmp
    with path.open("rb") as model:
        digest = hashlib.file_digest(model, "sha256").hexdigest()
    if digest != "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db":
        raise ValueError("Unexpected Qwen snapshot")
    if path != dest:
        tmp.replace(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--llm", action="store_true")
    args = parser.parse_args()
    root = Path(".models")
    download(root)
    if args.llm:
        download_llm(root)
