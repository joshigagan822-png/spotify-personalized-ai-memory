"""Small, dependency-free lexical embeddings for private local retrieval.

This is feature hashing, not a pretrained semantic language model.
"""
import hashlib
import math
import re
import unicodedata

MODEL = "local-word-char-hash-v1"
DIMENSIONS = 512

def embed(text: str) -> dict[str, float]:
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold(), re.UNICODE)
    features = {}
    for word in words:
        for feature, weight in [("w:"+word, 2.0)] + [
            ("c:"+word[i:i+3], 0.5) for i in range(max(0, len(word)-2))
        ]:
            bucket = str(int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=8).digest(), "big") % DIMENSIONS)
            features[bucket] = features.get(bucket, 0.0) + weight
    norm = math.sqrt(sum(x*x for x in features.values()))
    return {k: v/norm for k, v in features.items()} if norm else {}

def cosine(left: dict[str, float], right: dict[str, float]) -> float:
    return min(1.0, max(0.0, sum(v*right.get(k, 0.0) for k, v in left.items())))
