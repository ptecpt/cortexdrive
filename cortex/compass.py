"""Mathematical Compass: zero-vocabulary feature hashing, orthogonal projection,
and Morton (Z-order) space-filling curve addressing.

Maps any natural-language query or atomic fact into:
1. A compact L2-normalized semantic vector (for exact sub-cell scoring).
2. A 1D Morton (Z-order) cell coordinate in [0, 2^bits - 1] so that
   semantically close facts are physically contiguous on the HDD.
"""

from __future__ import annotations

import re
import unicodedata
import numpy as np
import xxhash

# Common Portuguese & English function words downweighted so coordinates
# are driven by entities, concepts, numbers, and predicates.
STOPWORDS = frozenset({
    "a", "o", "os", "as", "um", "uma", "uns", "umas", "de", "do", "da", "dos", "das",
    "em", "no", "na", "nos", "nas", "por", "para", "com", "sem", "sob", "sobre",
    "e", "ou", "mas", "que", "qual", "quais", "quem", "onde", "quando", "como",
    "porque", "porquê", "é", "são", "era", "foi", "ser", "estar", "está", "estão",
    "ter", "tem", "têm", "há", "the", "an", "and", "or", "of", "in", "on", "at",
    "to", "for", "with", "by", "from", "is", "are", "was", "were", "be", "been",
    "what", "which", "who", "where", "when", "how", "why", "does", "do", "did",
    "this", "that", "these", "those", "it", "its", "their", "his", "her",
})

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")


def normalize_text(text: str) -> str:
    """Lowercase and strip diacritics for accent-invariant math hashing."""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def extract_weighted_features(text: str) -> list[tuple[str, float]]:
    """Extract weighted word, bigram, and character-trigram features."""
    norm = normalize_text(text)
    tokens = _TOKEN_RE.findall(norm)
    features: list[tuple[str, float]] = []

    content_tokens: list[str] = []
    for tok in tokens:
        if tok in STOPWORDS or len(tok) == 1:
            features.append((f"w:{tok}", 0.08))
            continue

        # Numbers, alphanumeric IDs (e.g. kepler-992b), and long rare words
        # carry the highest addressing signal.
        has_digit = any(c.isdigit() for c in tok)
        weight = 2.6 if has_digit else (1.5 if len(tok) >= 6 else 1.2)
        features.append((f"w:{tok}", weight))
        content_tokens.append(tok)

        # Character 3-grams & 4-grams capture morphology and subwords
        if len(tok) >= 4:
            padded = f"<{tok}>"
            for i in range(len(padded) - 2):
                features.append((f"c3:{padded[i:i+3]}", 0.35))

    # Content word bigrams capture compound concepts
    for i in range(len(content_tokens) - 1):
        features.append((f"b:{content_tokens[i]}_{content_tokens[i+1]}", 1.3))

    return features


def _morton_interleave_3d(x: int, y: int, z: int, bits_per_axis: int) -> int:
    """Interleave bits of 3 integers into a 1D Morton (Z-order) code."""
    code = 0
    for i in range(bits_per_axis):
        code |= ((x >> i) & 1) << (3 * i)
        code |= ((y >> i) & 1) << (3 * i + 1)
        code |= ((z >> i) & 1) << (3 * i + 2)
    return code


class MathCompass:
    """Pure mathematical router mapping text -> semantic vector + 21-bit Morton cell ID."""

    def __init__(
        self,
        dim: int = 256,
        bits_per_axis: int = 7,
        seed: int = 20261203,
    ) -> None:
        """Initialize the compass.

        Args:
            dim: Compact vector dimension (stored as int8 on disk).
            bits_per_axis: Bits per 3D Morton axis. 7 bits/axis = 21 bits = 2,097,152 cells.
            seed: Deterministic seed so index and query always share the exact same geometry.
        """
        self.dim = dim
        self.bits_per_axis = bits_per_axis
        self.total_bits = bits_per_axis * 3
        self.num_cells = 1 << self.total_bits
        self.seed = seed

        rng = np.random.default_rng(seed)
        # Orthonormal 3-axis coarse projection matrix (dim x 3) via QR decomposition
        raw = rng.standard_normal((dim, 3), dtype=np.float64)
        q, _ = np.linalg.qr(raw)
        self.axis_proj = q.astype(np.float32)  # shape (dim, 3)

        # 64 orthonormal/random hyperplanes for SimHash64 fast Hamming filter
        self.simhash_proj = rng.standard_normal((dim, 64), dtype=np.float32)

        self.max_coord = (1 << bits_per_axis) - 1

    def simhash64(self, vec: np.ndarray) -> int:
        """Compute a 64-bit locality-sensitive SimHash signature for a unit vector."""
        bits = (vec @ self.simhash_proj) >= 0.0
        sig = 0
        for i in range(64):
            if bits[i]:
                sig |= 1 << i
        return sig

    def encode_vector(self, text: str) -> np.ndarray:
        """Encode text into an L2-normalized float32 vector using CountSketch hashing."""
        vec = np.zeros(self.dim, dtype=np.float32)
        for feat, weight in extract_weighted_features(text):
            h = xxhash.xxh64_intdigest(feat.encode("utf-8"), seed=self.seed)
            idx = h % self.dim
            sign = 1.0 if ((h >> 32) & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = float(np.linalg.norm(vec))
        if norm > 1e-9:
            vec /= norm
        return vec

    def quantize_int8(self, vec: np.ndarray) -> np.ndarray:
        """Quantize a unit float32 vector to int8 [-127, 127] for compact HDD storage."""
        scaled = np.clip(np.round(vec * 127.0), -127, 127)
        return scaled.astype(np.int8)

    def vector_to_morton_coords(self, vec: np.ndarray) -> tuple[int, int, int]:
        """Project unit vector onto 3 orthonormal axes and quantize uniformly."""
        coords_f = vec @ self.axis_proj
        # Scale by sqrt(dim) so unit vectors spread uniformly across [-1, 1]
        scaled = 0.5 + 0.5 * np.tanh(coords_f * (np.sqrt(self.dim) * 0.75))
        scaled = np.clip(scaled, 0.0, 0.999999)
        ints = (scaled * (self.max_coord + 1)).astype(np.int32)
        return int(ints[0]), int(ints[1]), int(ints[2])

    def top_anchor_tokens(self, text: str, k: int = 3) -> list[str]:
        """Return the top-k most salient anchor tokens (entities, IDs, proper nouns)."""
        # Track which normalized tokens appeared capitalized in original text (proper nouns)
        cap_tokens: set[str] = set()
        for raw_tok in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]+(?:[._-][A-Za-zÀ-ÖØ-öø-ÿ0-9]+)*", text):
            if raw_tok[0].isupper():
                cap_tokens.add(normalize_text(raw_tok))

        norm = normalize_text(text)
        tokens = _TOKEN_RE.findall(norm)
        scored: list[tuple[float, str]] = []
        seen: set[str] = set()
        for tok in tokens:
            if tok in STOPWORDS or len(tok) <= 2 or tok in seen:
                continue
            seen.add(tok)
            has_digit = any(c.isdigit() for c in tok)
            has_alpha = any(c.isalpha() for c in tok)
            has_hyphen = "-" in tok or "_" in tok
            is_entity_id = has_alpha and (has_digit or has_hyphen)
            is_proper = tok in cap_tokens
            score = (
                len(tok) * 0.25
                + (8.0 if is_entity_id else (1.0 if has_digit else 0.0))
                + (2.0 if has_hyphen else 0.0)
                + (3.0 if is_proper else 0.0)
            )
            scored.append((score, tok))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [tok for _, tok in scored[:k]]

    def vector_to_cell(self, vec: np.ndarray) -> int:
        """Compute the 1D Morton (Z-order) cell ID for a semantic vector."""
        x, y, z = self.vector_to_morton_coords(vec)
        return _morton_interleave_3d(x, y, z, self.bits_per_axis)

    def neighbor_cells(self, vec: np.ndarray, radius: int = 1) -> list[int]:
        """Return primary Morton cell followed by immediate 3D spatial neighbors.

        Because Morton codes preserve 3D locality, most neighbors are close on disk.
        """
        cx, cy, cz = self.vector_to_morton_coords(vec)
        primary = _morton_interleave_3d(cx, cy, cz, self.bits_per_axis)
        if radius <= 0:
            return [primary]

        # Prioritize face-adjacent (Manhattan distance 1) then edge/corner neighbors
        coords_f = vec @ self.axis_proj
        scaled_f = ((coords_f + 0.55) / 1.10) * (self.max_coord + 1)
        frac = scaled_f - np.floor(scaled_f)  # position within cell [0, 1)

        # Determine which side of each axis the point is closer to
        candidates: list[tuple[float, int]] = []
        for dx in range(-radius, radius + 1):
            nx = cx + dx
            if not (0 <= nx <= self.max_coord):
                continue
            for dy in range(-radius, radius + 1):
                ny = cy + dy
                if not (0 <= ny <= self.max_coord):
                    continue
                for dz in range(-radius, radius + 1):
                    nz = cz + dz
                    if not (0 <= nz <= self.max_coord):
                        continue
                    if dx == 0 and dy == 0 and dz == 0:
                        continue
                    # Distance from query point to neighbor cell center
                    dist = (
                        (nx + 0.5 - scaled_f[0]) ** 2
                        + (ny + 0.5 - scaled_f[1]) ** 2
                        + (nz + 0.5 - scaled_f[2]) ** 2
                    )
                    cell = _morton_interleave_3d(nx, ny, nz, self.bits_per_axis)
                    candidates.append((float(dist), cell))

        candidates.sort(key=lambda item: item[0])
        return [primary] + [c for _, c in candidates]
