"""Count conversation content with the pinned 1017 tokenizer, entirely offline."""
from functools import lru_cache
import gzip
from hashlib import sha256
from importlib.resources import files

from tokenizers import Tokenizer


@lru_cache(maxsize=1)
def _tokenizer() -> Tokenizer:
    asset = files("malecns_backend").joinpath("tokenizer_data", "deepseek-v4.1-flash-1017.json.gz")
    data = gzip.decompress(asset.read_bytes())
    if sha256(data).hexdigest() != "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b":
        raise ValueError("Bundled DeepSeek-V4.1-Flash-1017 tokenizer failed its integrity check")
    return Tokenizer.from_buffer(data)


def count_tokens(text: str) -> int:
    """Count one text field, without BOS/EOS, chat templates or hidden provider prompts."""
    return len(_tokenizer().encode(text, add_special_tokens=False)) if text else 0
