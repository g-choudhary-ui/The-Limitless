"""Train DeepKnowledgeTracingLSTM on 1,200 simulated students and run prerequisite sanity check."""

from pathlib import Path
import sys

import torch

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.dkt.encoding import SkillVocabulary, encode_inference_inputs
from app.dkt.simulator import simulate_student_sequences
from app.dkt.trainer import (
    DKTTrainConfig,
    load_dkt_checkpoint,
    save_dkt_checkpoint,
    train_dkt_model,
)


def main() -> None:
    vocab = SkillVocabulary()
    sequences = simulate_student_sequences(
        num_students=1200,
        min_len=14,
        max_len=28,
        seed=42,
        vocab=vocab,
    )

    split_idx = int(len(sequences) * 0.8)  # Student-level 80/20 split (960 train / 240 val)
    train_seqs = sequences[:split_idx]
    val_seqs = sequences[split_idx:]
    print(f"Student split -> train={len(train_seqs)}, val={len(val_seqs)}\n")

    config = DKTTrainConfig(epochs=18, batch_size=32, lr=1.5e-3, seed=42)
    model, history = train_dkt_model(train_seqs, val_seqs, vocab, config=config)

    for m in history:
        auc_str = f"{m.val_auc:.4f}" if m.val_auc is not None else "None"
        print(
            f"Epoch {m.epoch:02d} | train_loss={m.train_loss:.4f} | "
            f"val_loss={m.val_loss:.4f} | val_acc={m.val_acc:.4f} | "
            f"val_auc={auc_str} | val_brier={m.val_brier:.4f}"
        )

    best_epoch = min(history, key=lambda item: item.val_loss)
    ckpt_path = BACKEND_DIR / "data" / "dkt" / "dkt_checkpoint.pt"
    save_dkt_checkpoint(ckpt_path, model, vocab, metrics=best_epoch)
    print(f"\nSaved best checkpoint (epoch {best_epoch.epoch}, val_loss={best_epoch.val_loss:.4f}) to: {ckpt_path}")

    loaded_model, loaded_vocab, loaded_metrics = load_dkt_checkpoint(ckpt_path)
    print(f"Reloaded checkpoint metrics: {loaded_metrics}\n")

    # Sanity check: Student failing recursion_basics 3x vs succeeding 4x
    rec_idx = loaded_vocab.skill_to_index["recursion_basics"]
    fail_tokens = torch.tensor(
        encode_inference_inputs([rec_idx] * 3, [False] * 3, loaded_vocab.num_skills),
        dtype=torch.long,
    )
    pass_tokens = torch.tensor(
        encode_inference_inputs([rec_idx] * 4, [True] * 4, loaded_vocab.num_skills),
        dtype=torch.long,
    )

    fail_probs = loaded_model.predict_latest_skill_probs(fail_tokens).tolist()
    pass_probs = loaded_model.predict_latest_skill_probs(pass_tokens).tolist()

    print("=== Prerequisite & Mastery Sanity Check ===")
    print("Skill               | After 3x FAIL recursion | After 4x PASS recursion | Delta")
    print("-" * 78)
    for idx, skill_id in loaded_vocab.index_to_skill.items():
        p_fail = fail_probs[idx]
        p_pass = pass_probs[idx]
        print(
            f"{skill_id:<19} | {p_fail * 100:21.2f}% | {p_pass * 100:21.2f}% | {(p_pass - p_fail) * 100:+.2f}%"
        )


if __name__ == "__main__":
    main()
