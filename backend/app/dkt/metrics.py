import numpy as np
import torch
import torch.nn.functional as F


def masked_bce_loss(
    target_logits: torch.Tensor,
    target_labels: torch.Tensor,
    mask: torch.Tensor,
) -> torch.Tensor:
    """Compute binary cross-entropy strictly over unmasked real timesteps (mask == 1.0)."""
    if target_logits.shape != target_labels.shape or target_logits.shape != mask.shape:
        raise ValueError(
            f"Shape mismatch: logits={target_logits.shape}, "
            f"labels={target_labels.shape}, mask={mask.shape}."
        )

    raw_loss = F.binary_cross_entropy_with_logits(
        target_logits, target_labels, reduction="none"
    )
    return (raw_loss * mask).sum() / mask.sum().clamp_min(1.0)


def _validate_1d_arrays(
    y_true: np.ndarray,
    y_prob: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    labels = np.asarray(y_true, dtype=np.float64).ravel()
    probs = np.asarray(y_prob, dtype=np.float64).ravel()
    if labels.shape != probs.shape:
        raise ValueError(
            f"Shape mismatch between y_true ({labels.shape}) and y_prob ({probs.shape})."
        )
    if labels.size == 0:
        raise ValueError("Cannot compute metric on empty arrays.")
    return labels, probs


def compute_binary_accuracy(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    *,
    threshold: float = 0.5,
) -> float:
    labels, probs = _validate_1d_arrays(y_true, y_prob)
    preds = (probs >= threshold).astype(np.float64)
    return float(np.mean(preds == (labels >= 0.5).astype(np.float64)))


def compute_brier_score(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    """Mean squared probability calibration error (lower is better; 0.25 = naive 0.5)."""
    labels, probs = _validate_1d_arrays(y_true, y_prob)
    return float(np.mean((probs - labels) ** 2))


def compute_roc_auc(y_true: np.ndarray, y_prob: np.ndarray) -> float | None:
    """Compute exact ROC-AUC via Wilcoxon-Mann-Whitney rank sums (tie-safe)."""
    labels, probs = _validate_1d_arrays(y_true, y_prob)
    pos_mask = labels >= 0.5
    n_pos = int(np.sum(pos_mask))
    n_neg = int(labels.size - n_pos)
    if n_pos == 0 or n_neg == 0:
        return None

    # Sort ascending and assign average ranks (1-indexed) for tied probabilities.
    order = np.argsort(probs, kind="mergesort")
    sorted_probs = probs[order]
    sorted_pos = pos_mask[order]

    ranks = np.empty(labels.size, dtype=np.float64)
    idx = 0
    while idx < labels.size:
        end = idx + 1
        while end < labels.size and sorted_probs[end] == sorted_probs[idx]:
            end += 1
        avg_rank = 0.5 * ((idx + 1) + end)
        ranks[idx:end] = avg_rank
        idx = end

    pos_rank_sum = float(np.sum(ranks[sorted_pos]))
    u_stat = pos_rank_sum - (n_pos * (n_pos + 1)) / 2.0
    return float(u_stat / (n_pos * n_neg))
