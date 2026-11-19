import hashlib
import os
from functools import lru_cache
from pathlib import Path

from backend.config import ROOT

REVISION = 'ae61bf0193ce3851dc8a45147e459b04ed783d8a'
FILES = {'model.onnx': 'f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193',
         'tokenizer.json': '0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39'}


@lru_cache(maxsize=2)
def load(directory):
    import onnxruntime as ort
    from tokenizers import Tokenizer

    for name, expected in FILES.items():
        with (directory / name).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError('Неверная контрольная сумма локальной модели.')
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(directory / 'model.onnx'), providers=['CPUExecutionProvider'], sess_options=options)
    tokenizer = Tokenizer.from_file(str(directory / 'tokenizer.json'))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding(pad_id=1, pad_token='<pad>')
    return session, tokenizer


def encode(texts, kind):
    import numpy as np

    directory = Path(os.getenv('PPR_MODEL_DIR', ROOT / '.local' / 'model'))
    if not all((directory / name).is_file() for name in FILES):
        return None
    session, tokenizer = load(directory)
    encoded = tokenizer.encode_batch([f'{kind}: {text}' for text in texts])
    mask = np.array([item.attention_mask for item in encoded], dtype=np.int64)
    inputs = {'input_ids': np.array([item.ids for item in encoded], dtype=np.int64), 'attention_mask': mask,
              'token_type_ids': np.array([item.type_ids for item in encoded], dtype=np.int64)}
    hidden, = session.run(None, inputs)
    vectors = (hidden * mask[:, :, None]).sum(1) / mask.sum(1)[:, None]
    vectors = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
    return vectors.tolist()
