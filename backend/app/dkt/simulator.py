from dataclasses import dataclass

import numpy as np

from app.dkt.encoding import DEFAULT_CURRICULUM_SKILLS, SkillVocabulary

DEFAULT_SKILL_DIFFICULTY: dict[str, float] = {
    "recursion_basics": -0.35,
    "cache_invalidation": 0.00,
    "bst_invariants": 0.30,
    "dp_memoization": 0.50,
}

# Prerequisite transfer weights: target_skill -> (prereq_skill, transfer_weight)
PREREQUISITE_TRANSFER: dict[str, tuple[str, float]] = {
    "bst_invariants": ("recursion_basics", 0.55),
    "dp_memoization": ("recursion_basics", 0.60),
}


@dataclass(frozen=True)
class SimulatedStudentSequence:
    skill_ids: list[str]
    correct_flags: list[bool]


def _sigmoid(x: float) -> float:
    return float(1.0 / (1.0 + np.exp(-x)))


def simulate_student_sequences(
    num_students: int = 500,
    *,
    min_len: int = 12,
    max_len: int = 30,
    seed: int = 42,
    vocab: SkillVocabulary | None = None,
) -> list[SimulatedStudentSequence]:
    """Generate reproducible synthetic student sequences with latent mastery and learning gains."""
    if num_students <= 0:
        raise ValueError("num_students must be greater than 0.")
    if min_len < 2 or max_len < min_len:
        raise ValueError("Require 2 <= min_len <= max_len.")

    resolved_vocab = vocab or SkillVocabulary(DEFAULT_CURRICULUM_SKILLS)
    skills = resolved_vocab.skills
    rng = np.random.default_rng(seed)

    sequences: list[SimulatedStudentSequence] = []
    for _ in range(num_students):
        # Global student aptitude + per-skill variation creates realistic cross-skill signal.
        student_aptitude = float(rng.normal(loc=-0.35, scale=1.05))
        latent_ability = {
            sid: student_aptitude + float(rng.normal(loc=0.0, scale=0.45))
            for sid in skills
        }
        seq_len = int(rng.integers(min_len, max_len + 1))

        skill_ids: list[str] = []
        correct_flags: list[bool] = []

        for step in range(seq_len):
            if step < 3 and "recursion_basics" in latent_ability and rng.random() < 0.45:
                skill_id = "recursion_basics"
            else:
                skill_id = str(skills[int(rng.integers(0, len(skills)))])

            theta = latent_ability[skill_id]
            if skill_id in PREREQUISITE_TRANSFER:
                prereq_id, weight = PREREQUISITE_TRANSFER[skill_id]
                if prereq_id in latent_ability:
                    theta += weight * latent_ability[prereq_id]

            difficulty = DEFAULT_SKILL_DIFFICULTY.get(skill_id, 0.0)
            # Guess lower bound = 0.05, slip upper ceiling = 0.95
            prob_correct = 0.05 + 0.90 * _sigmoid(1.35 * (theta - difficulty))
            is_correct = bool(rng.random() < prob_correct)

            skill_ids.append(skill_id)
            correct_flags.append(is_correct)

            # Practice increases latent mastery (stronger gain after successful recall).
            latent_ability[skill_id] += 0.34 if is_correct else 0.16

        sequences.append(
            SimulatedStudentSequence(skill_ids=skill_ids, correct_flags=correct_flags)
        )

    return sequences
