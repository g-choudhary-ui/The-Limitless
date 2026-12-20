from collections.abc import Generator
from datetime import datetime, timedelta, timezone
import uuid

import numpy as np
import pytest
from sqlalchemy.orm import Session
import torch

from app.db.seed import seed_curriculum
from app.db.session import engine
from app.dkt.dataset import (
    DKTSequenceDataset,
    load_user_interaction_sequence,
    pad_dkt_batch,
)
from app.dkt.encoding import (
    SkillVocabulary,
    encode_inference_inputs,
    encode_interaction_token,
    encode_sequence_pair,
)
from app.dkt.simulator import simulate_student_sequences
from app.models import StudentInteraction, User


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Run PostgreSQL sequence loader test inside a rolled-back outer transaction."""
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        seed_curriculum(session)
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


def test_token_encoding_bounds_and_vocabulary() -> None:
    """Interaction tokens map wrong->[1..K], right->[K+1..2K], never 0, and reject invalid indices."""
    vocab = SkillVocabulary()
    k = vocab.num_skills
    assert k == 4
    assert vocab.vocab_size == 2 * k + 1 == 9

    seen_tokens: set[int] = set()
    for skill_idx in range(k):
        wrong_tok = encode_interaction_token(skill_idx, False, k)
        right_tok = encode_interaction_token(skill_idx, True, k)
        assert 1 <= wrong_tok <= k
        assert k + 1 <= right_tok <= 2 * k
        assert wrong_tok != 0 and right_tok != 0
        seen_tokens.update((wrong_tok, right_tok))

    assert seen_tokens == set(range(1, 2 * k + 1))

    with pytest.raises(ValueError):
        encode_interaction_token(-1, False, k)
    with pytest.raises(ValueError):
        encode_interaction_token(k, True, k)
    with pytest.raises(ValueError):
        encode_interaction_token(0, True, 0)


def test_manual_shift_by_1_and_inference_encoding() -> None:
    """Shift-by-1 aligns [x_1..x_{T-1}] -> [(s_2, y_2)..(s_T, y_T)] and rejects length < 2."""
    k = 4
    skills = [0, 1, 2]
    flags = [False, True, False]

    inputs, target_skills, target_labels = encode_sequence_pair(skills, flags, k)
    # Step 0: (0, False) -> 1 + 0 + 0 = 1
    # Step 1: (1, True)  -> 1 + 1 + 4 = 6
    assert inputs == [1, 6]
    assert target_skills == [1, 2]
    assert target_labels == [1.0, 0.0]

    # Inference uses all T >= 1 interactions (Step 2: (2, False) -> 1 + 2 + 0 = 3)
    assert encode_inference_inputs(skills, flags, k) == [1, 6, 3]
    assert encode_inference_inputs([0], [True], k) == [5]

    with pytest.raises(ValueError):
        encode_sequence_pair([0], [True], k)
    with pytest.raises(ValueError):
        encode_sequence_pair([], [], k)
    with pytest.raises(ValueError):
        encode_sequence_pair([0, 1], [True], k)


def test_pad_dkt_batch_shapes_dtypes_and_mask() -> None:
    """pad_dkt_batch pads variable-length sequences (2 and 6) into (2, 6) tensors with mask.sum == 8."""
    seq_short = ([1, 5], [1, 2], [1.0, 0.0])
    seq_long = ([1, 2, 3, 4, 5, 6], [1, 2, 3, 0, 1, 2], [0.0, 1.0, 1.0, 0.0, 1.0, 0.0])

    dataset = DKTSequenceDataset([seq_short, seq_long])
    assert len(dataset) == 2

    padded_inputs, padded_skills, padded_labels, mask = pad_dkt_batch(
        [dataset[0], dataset[1]]
    )

    assert padded_inputs.shape == (2, 6)
    assert padded_skills.shape == (2, 6)
    assert padded_labels.shape == (2, 6)
    assert mask.shape == (2, 6)

    assert padded_inputs.dtype == torch.long
    assert padded_skills.dtype == torch.long
    assert padded_labels.dtype == torch.float32
    assert mask.dtype == torch.float32

    assert float(mask.sum().item()) == 8.0
    assert torch.equal(mask[0], torch.tensor([1.0, 1.0, 0.0, 0.0, 0.0, 0.0]))
    assert torch.equal(padded_inputs[0, 2:], torch.zeros(4, dtype=torch.long))
    assert torch.equal(padded_labels[0, 2:], torch.zeros(4, dtype=torch.float32))


def test_simulator_reproducibility_and_positive_learning_delta() -> None:
    """Simulator is reproducible by seed and exhibits genuine accuracy growth from practice."""
    vocab = SkillVocabulary()
    run_a = simulate_student_sequences(num_students=500, min_len=14, max_len=24, seed=42, vocab=vocab)
    run_b = simulate_student_sequences(num_students=500, min_len=14, max_len=24, seed=42, vocab=vocab)

    assert run_a == run_b
    assert len(run_a) == 500

    first_5_acc = float(np.mean([f for s in run_a for f in s.correct_flags[:5]]))
    last_5_acc = float(np.mean([f for s in run_a for f in s.correct_flags[-5:]]))
    assert last_5_acc > first_5_acc + 0.05


def test_load_user_interaction_sequence_from_postgres(db_session: Session) -> None:
    """Loads StudentInteraction rows chronologically through SkillVocabulary."""
    vocab = SkillVocabulary()
    user = User(
        email=f"dkt.{uuid.uuid4().hex[:8]}@limitless.test",
        hashed_password="hashed_password",
        full_name="DKT Student",
    )
    db_session.add(user)
    db_session.flush()

    t0 = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
    # Insert out of chronological order intentionally to verify ORDER BY
    records = [
        ("bst_invariants", True, 3, t0 + timedelta(minutes=10)),
        ("recursion_basics", False, 1, t0),
        ("recursion_basics", True, 2, t0 + timedelta(minutes=5)),
    ]
    for skill_id, is_corr, seq_num, ts in records:
        db_session.add(
            StudentInteraction(
                user_id=user.id,
                skill_id=skill_id,
                question_id=None,
                selected_answer="A",
                is_correct=is_corr,
                attempt_sequence=seq_num,
                created_at=ts,
            )
        )
    db_session.commit()

    skill_indices, correct_flags = load_user_interaction_sequence(db_session, user.id, vocab)
    assert skill_indices == [
        vocab.skill_to_index["recursion_basics"],
        vocab.skill_to_index["recursion_basics"],
        vocab.skill_to_index["bst_invariants"],
    ]
    assert correct_flags == [False, True, True]
