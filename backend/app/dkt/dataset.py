from collections.abc import Sequence
import uuid

from sqlalchemy.orm import Session
import torch
from torch.utils.data import Dataset

from app.dkt.encoding import SkillVocabulary, encode_sequence_pair
from app.dkt.simulator import SimulatedStudentSequence
from app.repositories import learning_repo


class DKTSequenceDataset(Dataset[tuple[torch.Tensor, torch.Tensor, torch.Tensor]]):
    """PyTorch Dataset of shifted (input_tokens, target_skills, target_labels) sequences."""

    def __init__(
        self,
        samples: Sequence[tuple[Sequence[int], Sequence[int], Sequence[float]]],
    ) -> None:
        self._items: list[tuple[torch.Tensor, torch.Tensor, torch.Tensor]] = []
        for input_tokens, target_skills, target_labels in samples:
            self._items.append(
                (
                    torch.tensor(input_tokens, dtype=torch.long),
                    torch.tensor(target_skills, dtype=torch.long),
                    torch.tensor(target_labels, dtype=torch.float32),
                )
            )

    @classmethod
    def from_simulated(
        cls,
        sequences: Sequence[SimulatedStudentSequence],
        vocab: SkillVocabulary,
    ) -> "DKTSequenceDataset":
        samples = [
            encode_sequence_pair(
                vocab.encode_skill_ids(seq.skill_ids),
                seq.correct_flags,
                vocab.num_skills,
            )
            for seq in sequences
            if len(seq.skill_ids) >= 2
        ]
        return cls(samples)

    def __len__(self) -> int:
        return len(self._items)

    def __getitem__(self, idx: int) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        return self._items[idx]


def pad_dkt_batch(
    batch: Sequence[tuple[torch.Tensor, torch.Tensor, torch.Tensor]],
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    """Collate variable-length shifted sequences into (B, max_len) tensors + 0/1 mask."""
    if not batch:
        raise ValueError("Cannot collate an empty batch.")

    batch_size = len(batch)
    max_len = max(int(inputs.size(0)) for inputs, _, _ in batch)

    padded_inputs = torch.zeros((batch_size, max_len), dtype=torch.long)
    padded_target_skills = torch.zeros((batch_size, max_len), dtype=torch.long)
    padded_target_labels = torch.zeros((batch_size, max_len), dtype=torch.float32)
    mask = torch.zeros((batch_size, max_len), dtype=torch.float32)

    for row_idx, (inputs, target_skills, target_labels) in enumerate(batch):
        seq_len = int(inputs.size(0))
        padded_inputs[row_idx, :seq_len] = inputs
        padded_target_skills[row_idx, :seq_len] = target_skills
        padded_target_labels[row_idx, :seq_len] = target_labels
        mask[row_idx, :seq_len] = 1.0

    return padded_inputs, padded_target_skills, padded_target_labels, mask


def load_user_interaction_sequence(
    db: Session,
    user_id: uuid.UUID,
    vocab: SkillVocabulary,
) -> tuple[list[int], list[bool]]:
    """Load chronological StudentInteraction history for a user mapped through SkillVocabulary."""
    interactions = learning_repo.list_user_interactions(db, user_id)
    skill_indices: list[int] = []
    correct_flags: list[bool] = []

    for row in interactions:
        skill_idx = vocab.skill_to_index.get(row.skill_id)
        if skill_idx is None:
            continue
        skill_indices.append(skill_idx)
        correct_flags.append(bool(row.is_correct))

    return skill_indices, correct_flags
