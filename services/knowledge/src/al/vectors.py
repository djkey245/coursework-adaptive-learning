"""Косинусна схожість ембедингів матрицею numpy (замість попарних циклів Python)."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def cosine_matrix(vectors: Sequence[Sequence[float] | None]) -> np.ndarray:
    """Матриця схожості n×n. Рядки й стовпці для `None` або нульових векторів = -1."""
    n = len(vectors)
    if n == 0:
        return np.zeros((0, 0))
    dim = next((len(v) for v in vectors if v is not None), 0)
    mat = np.zeros((n, dim), dtype=np.float32)
    valid = np.zeros(n, dtype=bool)
    for i, v in enumerate(vectors):
        if v is not None and len(v) == dim:
            mat[i] = np.asarray(v, dtype=np.float32)
            valid[i] = True
    norms = np.linalg.norm(mat, axis=1)
    valid &= norms > 0
    mat[valid] /= norms[valid, None]
    sims = mat @ mat.T
    sims[~valid, :] = -1.0
    sims[:, ~valid] = -1.0
    return sims
