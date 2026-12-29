"""Optional local CPU inference. Do not silently truncate a premise or hypothesis."""

import json
from functools import lru_cache
from pathlib import Path

from packages.core.models import EMBED, NLI


class Encoder:
    def __init__(self, root, ref):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        folder = Path(root) / ref.split("@")[1]
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.config = json.loads((folder / "config.json").read_text())
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.model = ort.InferenceSession(
            str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )

    def run(self, text, pair=None):
        import numpy as np

        tokens = self.tokenizer.encode(text, pair)
        if len(tokens.ids) > (512 if pair else 256):
            return None
        values = {
            "input_ids": tokens.ids,
            "attention_mask": tokens.attention_mask,
            "token_type_ids": tokens.type_ids,
        }
        return self.model.run(
            None,
            {
                x.name: np.asarray([values[x.name]], dtype=np.int64)
                for x in self.model.get_inputs()
            },
        )[0][0]


class Local:
    verifier = NLI
    embedding = EMBED

    def __init__(self, root):
        self.encoder = Encoder(root, EMBED)
        self.classifier = Encoder(root, NLI)
        self.labels = self.classifier.config["id2label"]
        if set(self.labels.values()) != {"neutral", "contradiction", "entailment"}:
            raise ValueError("Unknown NLI labels")

    def vector(self, text):
        import numpy as np

        hidden = self.encoder.run(text)
        if hidden is None:
            return None
        mean = hidden.mean(axis=0)
        return mean / np.linalg.norm(mean)

    def scores(self, premise, hypothesis):
        import numpy as np

        logits = self.classifier.run(premise, hypothesis)
        if logits is None:
            return None
        exp = np.exp(logits - logits.max())
        return {self.labels[str(i)]: float(v) for i, v in enumerate(exp / exp.sum())}


@lru_cache(maxsize=1)
def load_models(root):
    return Local(root)
