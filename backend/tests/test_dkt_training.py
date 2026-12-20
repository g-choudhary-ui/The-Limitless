from pathlib import Path

import numpy as np
import pytest
import torch

from app.dkt.encoding import SkillVocabulary
from app.dkt.metrics import (
    compute_binary_accuracy,
    compute_brier_score,
    compute_roc_auc,
    masked_bce_loss,
)
from app.dkt.simulator import simulate_student_sequences
from app.dkt.trainer import (
    DKTTrainConfig,
    load_dkt_checkpoint,
    save_dkt_checkpoint,
    train_dkt_model,
)


def test_masked_bce_loss_padding_invariance() -> None:
    """Extra padded columns with huge junk logits and mask=0.0 leave loss and gradients identical."""
    logits_base = torch.tensor([[0.8, -1.2], [0.3, 1.5]], dtype=torch.float32, requires_grad=True)
    labels_base = torch.tensor([[1.0, 0.0], [0.0, 1.0]], dtype=torch.float32)
    mask_base = torch.tensor([[1.0, 1.0], [1.0, 0.0]], dtype=torch.float32)

    loss_base = masked_bce_loss(logits_base, labels_base, mask_base)
    loss_base.backward()
    assert logits_base.grad is not None
    grad_base = logits_base.grad.clone()

    # Append 3 padded columns with extreme junk logits (100.0 / -100.0) and mask=0.0
    junk_logits = torch.tensor([[100.0, -100.0, 50.0], [80.0, 99.0, -80.0]], dtype=torch.float32)
    logits_padded_init = torch.cat([logits_base.detach(), junk_logits], dim=1)
    logits_padded = logits_padded_init.clone().detach().requires_grad_(True)
    labels_padded = torch.tensor(
        [[1.0, 0.0, 1.0, 0.0, 1.0], [0.0, 1.0, 1.0, 1.0, 0.0]],
        dtype=torch.float32,
    )
    mask_padded = torch.tensor(
        [[1.0, 1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0, 0.0]],
        dtype=torch.float32,
    )

    loss_padded = masked_bce_loss(logits_padded, labels_padded, mask_padded)
    loss_padded.backward()
    assert logits_padded.grad is not None

    assert torch.isclose(loss_base, loss_padded, atol=1e-6)
    assert torch.allclose(logits_padded.grad[:, :2], grad_base, atol=1e-6)
    assert torch.all(logits_padded.grad[:, 2:] == 0.0)


def test_metric_functions_exactness() -> None:
    """ROC-AUC, Brier Score, and binary accuracy match analytical values and guard edge cases."""
    y_true = np.array([0, 0, 1, 1])
    perfect_probs = np.array([0.1, 0.3, 0.7, 0.9])
    inverted_probs = np.array([0.9, 0.7, 0.3, 0.1])
    tied_probs = np.array([0.5, 0.5, 0.5, 0.5])

    assert compute_roc_auc(y_true, perfect_probs) == pytest.approx(1.0)
    assert compute_roc_auc(y_true, inverted_probs) == pytest.approx(0.0)
    assert compute_roc_auc(y_true, tied_probs) == pytest.approx(0.5)
    assert compute_roc_auc(np.array([1, 1, 1]), np.array([0.2, 0.5, 0.8])) is None

    assert compute_binary_accuracy(y_true, perfect_probs) == pytest.approx(1.0)
    assert compute_binary_accuracy(y_true, inverted_probs) == pytest.approx(0.0)

    # Brier: ((0.1-0)^2 + (0.3-0)^2 + (0.7-1)^2 + (0.9-1)^2) / 4 = (0.01+0.09+0.09+0.01)/4 = 0.05
    assert compute_brier_score(y_true, perfect_probs) == pytest.approx(0.05)


def test_end_to_end_mini_training_learns_and_calibrates() -> None:
    """Mini training on 250 students lowers validation loss and achieves AUC >= 0.65 & Brier < 0.25."""
    vocab = SkillVocabulary()
    sequences = simulate_student_sequences(
        num_students=250,
        min_len=14,
        max_len=24,
        seed=42,
        vocab=vocab,
    )
    train_seqs, val_seqs = sequences[:200], sequences[200:]

    cfg = DKTTrainConfig(epochs=10, batch_size=32, lr=3e-3, seed=42)
    model, history = train_dkt_model(train_seqs, val_seqs, vocab, config=cfg)

    assert len(history) == 10
    first_val_loss = history[0].val_loss
    best_epoch = min(history, key=lambda m: m.val_loss)

    assert best_epoch.val_loss < first_val_loss
    assert best_epoch.val_auc is not None and best_epoch.val_auc >= 0.65
    assert best_epoch.val_brier < 0.25
    assert model.training is False


def test_checkpoint_save_and_load_parity(tmp_path: Path) -> None:
    """save_dkt_checkpoint -> load_dkt_checkpoint restores vocab, config, and exact probabilities."""
    vocab = SkillVocabulary()
    sequences = simulate_student_sequences(num_students=80, min_len=10, max_len=16, seed=7, vocab=vocab)
    cfg = DKTTrainConfig(epochs=3, batch_size=16, seed=7)
    model, history = train_dkt_model(sequences[:64], sequences[64:], vocab, config=cfg)

    ckpt_path = tmp_path / "dkt_test_ckpt.pt"
    save_dkt_checkpoint(ckpt_path, model, vocab, metrics=history[-1])

    restored_model, restored_vocab, restored_metrics = load_dkt_checkpoint(ckpt_path)
    assert restored_vocab.skills == vocab.skills
    assert restored_metrics["epoch"] == 3

    sample_tokens = torch.tensor([1, 5, 2, 8, 4], dtype=torch.long)
    orig_probs = model.predict_latest_skill_probs(sample_tokens)
    restored_probs = restored_model.predict_latest_skill_probs(sample_tokens)
    assert torch.allclose(orig_probs, restored_probs, atol=1e-6)
