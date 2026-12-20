from collections.abc import Sequence
import copy
from dataclasses import asdict, dataclass, is_dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader

from app.dkt.dataset import DKTSequenceDataset, pad_dkt_batch
from app.dkt.encoding import SkillVocabulary
from app.dkt.metrics import (
    compute_binary_accuracy,
    compute_brier_score,
    compute_roc_auc,
    masked_bce_loss,
)
from app.dkt.model import DeepKnowledgeTracingLSTM, extract_target_logits
from app.dkt.simulator import SimulatedStudentSequence


@dataclass(frozen=True)
class DKTTrainConfig:
    embed_dim: int = 32
    hidden_dim: int = 64
    num_layers: int = 1
    dropout: float = 0.2
    batch_size: int = 32
    epochs: int = 18
    lr: float = 1e-3
    weight_decay: float = 1e-3
    grad_clip: float = 1.0
    seed: int = 42


@dataclass(frozen=True)
class EpochMetrics:
    epoch: int
    train_loss: float
    val_loss: float
    val_acc: float
    val_auc: float | None
    val_brier: float


@torch.no_grad()
def evaluate_dkt_model(
    model: DeepKnowledgeTracingLSTM,
    data_loader: DataLoader,
    *,
    epoch: int = 0,
    train_loss: float = 0.0,
) -> EpochMetrics:
    """Evaluate DKT loss, accuracy, ROC-AUC, and Brier score strictly on real steps."""
    was_training = model.training
    model.eval()
    total_weighted_loss = 0.0
    total_real_steps = 0.0
    all_labels: list[np.ndarray] = []
    all_probs: list[np.ndarray] = []

    try:
        for inputs, target_skills, target_labels, mask in data_loader:
            logits = model(inputs)
            target_logits = extract_target_logits(logits, target_skills)
            raw_loss = F.binary_cross_entropy_with_logits(
                target_logits, target_labels, reduction="none"
            )
            total_weighted_loss += float((raw_loss * mask).sum().item())
            total_real_steps += float(mask.sum().item())

            valid_mask = mask > 0.5
            if torch.any(valid_mask):
                probs = torch.sigmoid(target_logits)[valid_mask].cpu().numpy()
                labels = target_labels[valid_mask].cpu().numpy()
                all_probs.append(probs)
                all_labels.append(labels)
    finally:
        model.train(was_training)

    if not all_labels or total_real_steps <= 0.0:
        raise ValueError("Cannot evaluate DKT model on an empty validation loader.")

    y_true = np.concatenate(all_labels)
    y_prob = np.concatenate(all_probs)
    val_loss = total_weighted_loss / total_real_steps

    return EpochMetrics(
        epoch=epoch,
        train_loss=round(train_loss, 6),
        val_loss=round(val_loss, 6),
        val_acc=round(compute_binary_accuracy(y_true, y_prob), 6),
        val_auc=(
            round(auc, 6)
            if (auc := compute_roc_auc(y_true, y_prob)) is not None
            else None
        ),
        val_brier=round(compute_brier_score(y_true, y_prob), 6),
    )


def train_dkt_model(
    train_sequences: Sequence[SimulatedStudentSequence],
    val_sequences: Sequence[SimulatedStudentSequence],
    vocab: SkillVocabulary,
    config: DKTTrainConfig | None = None,
) -> tuple[DeepKnowledgeTracingLSTM, list[EpochMetrics]]:
    """Train DeepKnowledgeTracingLSTM with masked BCE + AdamW and restore best val_loss weights."""
    cfg = config or DKTTrainConfig()
    torch.manual_seed(cfg.seed)

    train_dataset = DKTSequenceDataset.from_simulated(train_sequences, vocab)
    val_dataset = DKTSequenceDataset.from_simulated(val_sequences, vocab)
    if len(train_dataset) == 0 or len(val_dataset) == 0:
        raise ValueError("Both train and validation datasets must be non-empty.")

    gen = torch.Generator().manual_seed(cfg.seed)
    train_loader = DataLoader(
        train_dataset,
        batch_size=cfg.batch_size,
        shuffle=True,
        collate_fn=pad_dkt_batch,
        generator=gen,
    )
    val_loader = DataLoader(
        val_dataset,
        batch_size=cfg.batch_size,
        shuffle=False,
        collate_fn=pad_dkt_batch,
    )

    model = DeepKnowledgeTracingLSTM(
        num_skills=vocab.num_skills,
        embed_dim=cfg.embed_dim,
        hidden_dim=cfg.hidden_dim,
        num_layers=cfg.num_layers,
        dropout=cfg.dropout,
    )
    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=cfg.lr,
        weight_decay=cfg.weight_decay,
    )

    best_val_loss = float("inf")
    best_state_dict: dict[str, torch.Tensor] | None = None
    history: list[EpochMetrics] = []

    for epoch in range(1, cfg.epochs + 1):
        model.train()
        epoch_weighted_loss = 0.0
        epoch_real_steps = 0.0

        for inputs, target_skills, target_labels, mask in train_loader:
            optimizer.zero_grad()
            logits = model(inputs)
            target_logits = extract_target_logits(logits, target_skills)
            loss = masked_bce_loss(target_logits, target_labels, mask)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=cfg.grad_clip)
            optimizer.step()

            real_steps = float(mask.sum().item())
            epoch_weighted_loss += float(loss.item()) * real_steps
            epoch_real_steps += real_steps

        avg_train_loss = epoch_weighted_loss / max(epoch_real_steps, 1.0)
        val_metrics = evaluate_dkt_model(
            model,
            val_loader,
            epoch=epoch,
            train_loss=avg_train_loss,
        )
        history.append(val_metrics)

        if val_metrics.val_loss < best_val_loss:
            best_val_loss = val_metrics.val_loss
            best_state_dict = copy.deepcopy(model.state_dict())

    if best_state_dict is not None:
        model.load_state_dict(best_state_dict)
    model.eval()
    return model, history


def save_dkt_checkpoint(
    path: str | Path,
    model: DeepKnowledgeTracingLSTM,
    vocab: SkillVocabulary,
    metrics: EpochMetrics | dict[str, Any] | None = None,
) -> Path:
    """Persist state_dict, SkillVocabulary skills, architecture config, and metrics safely."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    serialized_metrics: dict[str, Any] | None
    if metrics is None:
        serialized_metrics = None
    elif is_dataclass(metrics):
        serialized_metrics = asdict(metrics)
    else:
        serialized_metrics = dict(metrics)

    payload = {
        "model_state_dict": model.state_dict(),
        "skills": list(vocab.skills),
        "config": {
            "num_skills": model.num_skills,
            "embed_dim": model.embed_dim,
            "hidden_dim": model.hidden_dim,
            "num_layers": model.num_layers,
            "dropout": model.dropout_rate,
        },
        "metrics": serialized_metrics,
    }
    torch.save(payload, target)
    return target


def load_dkt_checkpoint(
    path: str | Path,
) -> tuple[DeepKnowledgeTracingLSTM, SkillVocabulary, dict[str, Any]]:
    """Reconstruct DeepKnowledgeTracingLSTM + SkillVocabulary safely using weights_only=True."""
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"DKT checkpoint not found at '{source}'.")

    payload = torch.load(source, map_location="cpu", weights_only=True)
    vocab = SkillVocabulary(payload["skills"])
    cfg = payload["config"]
    if int(cfg["num_skills"]) != vocab.num_skills:
        raise ValueError(
            "Checkpoint config num_skills does not match SkillVocabulary length."
        )

    model = DeepKnowledgeTracingLSTM(
        num_skills=int(cfg["num_skills"]),
        embed_dim=int(cfg["embed_dim"]),
        hidden_dim=int(cfg["hidden_dim"]),
        num_layers=int(cfg["num_layers"]),
        dropout=float(cfg["dropout"]),
    )
    model.load_state_dict(payload["model_state_dict"])
    model.eval()
    return model, vocab, dict(payload.get("metrics") or {})
