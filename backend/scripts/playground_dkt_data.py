"""Inspect simulated student learning curves and padded DKT DataLoader batches."""

from pathlib import Path
import sys

import numpy as np
from torch.utils.data import DataLoader

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.dkt.dataset import DKTSequenceDataset, pad_dkt_batch
from app.dkt.encoding import SkillVocabulary
from app.dkt.simulator import simulate_student_sequences


def main() -> None:
    vocab = SkillVocabulary()
    print(f"SkillVocabulary: num_skills={vocab.num_skills}, vocab_size={vocab.vocab_size}")
    print(f"Mapping: {vocab.skill_to_index}\n")

    sequences = simulate_student_sequences(
        num_students=500,
        min_len=14,
        max_len=28,
        seed=42,
        vocab=vocab,
    )

    early_acc = float(np.mean([flag for seq in sequences for flag in seq.correct_flags[:5]]))
    late_acc = float(np.mean([flag for seq in sequences for flag in seq.correct_flags[-5:]]))
    print(f"Simulated {len(sequences)} students:")
    print(f"  First-5 attempts avg accuracy: {early_acc * 100:.2f}%")
    print(f"  Last-5  attempts avg accuracy: {late_acc * 100:.2f}%")
    print(f"  Learning gain delta:          +{(late_acc - early_acc) * 100:.2f}%\n")

    dataset = DKTSequenceDataset.from_simulated(sequences, vocab)
    loader = DataLoader(dataset, batch_size=8, shuffle=True, collate_fn=pad_dkt_batch)

    inputs, target_skills, target_labels, mask = next(iter(loader))
    print("Batch 0 Tensor Shapes & Dtypes:")
    print(f"  inputs:        {tuple(inputs.shape)} {inputs.dtype}")
    print(f"  target_skills: {tuple(target_skills.shape)} {target_skills.dtype}")
    print(f"  target_labels: {tuple(target_labels.shape)} {target_labels.dtype}")
    print(f"  mask:          {tuple(mask.shape)} {mask.dtype} | real_steps={int(mask.sum().item())}")
    print(f"\nSample Row 0 inputs: {inputs[0].tolist()}")
    print(f"Sample Row 0 mask:   {mask[0].tolist()}")


if __name__ == "__main__":
    main()
