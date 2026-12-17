from collections.abc import Sequence

DEFAULT_CURRICULUM_SKILLS: tuple[str, ...] = (
    "bst_invariants",
    "cache_invalidation",
    "dp_memoization",
    "recursion_basics",
)


class SkillVocabulary:
    """Bijective mapping between curriculum skill IDs and integer indices 0..K-1."""

    def __init__(self, skill_ids: Sequence[str] = DEFAULT_CURRICULUM_SKILLS) -> None:
        if not skill_ids:
            raise ValueError("SkillVocabulary requires at least one skill ID.")
        if len(set(skill_ids)) != len(skill_ids):
            raise ValueError("SkillVocabulary skill IDs must be unique.")

        self.skills: tuple[str, ...] = tuple(skill_ids)
        self.skill_to_index: dict[str, int] = {
            sid: idx for idx, sid in enumerate(self.skills)
        }
        self.index_to_skill: dict[int, str] = {
            idx: sid for idx, sid in enumerate(self.skills)
        }

    @property
    def num_skills(self) -> int:
        return len(self.skills)

    @property
    def vocab_size(self) -> int:
        # Token 0 is strictly reserved for sequence padding (padding_idx=0).
        return 2 * self.num_skills + 1

    def encode_skill_ids(self, skill_ids: Sequence[str]) -> list[int]:
        indices: list[int] = []
        for sid in skill_ids:
            if sid not in self.skill_to_index:
                raise ValueError(f"Unknown skill ID '{sid}' in SkillVocabulary.")
            indices.append(self.skill_to_index[sid])
        return indices


def encode_interaction_token(skill_idx: int, is_correct: bool, num_skills: int) -> int:
    """Encode (skill_idx, is_correct) into 1..2K, reserving 0 for PAD."""
    if num_skills <= 0:
        raise ValueError("num_skills must be greater than 0.")
    if not (0 <= skill_idx < num_skills):
        raise ValueError(
            f"skill_idx {skill_idx} out of bounds for num_skills={num_skills}."
        )
    return 1 + skill_idx + (num_skills if is_correct else 0)


def encode_sequence_pair(
    skill_indices: Sequence[int],
    correct_flags: Sequence[bool],
    num_skills: int,
) -> tuple[list[int], list[int], list[float]]:
    """Build shift-by-1 DKT training tuple: inputs[0..T-2] -> targets[1..T-1]."""
    if len(skill_indices) != len(correct_flags):
        raise ValueError("skill_indices and correct_flags must have identical lengths.")
    if len(skill_indices) < 2:
        raise ValueError("At least 2 interactions are required to build a shifted DKT pair.")

    for s_idx in skill_indices:
        if not (0 <= s_idx < num_skills):
            raise ValueError(
                f"skill_idx {s_idx} out of bounds for num_skills={num_skills}."
            )

    input_tokens = [
        encode_interaction_token(s_idx, bool(flag), num_skills)
        for s_idx, flag in zip(skill_indices[:-1], correct_flags[:-1])
    ]
    target_skills = list(skill_indices[1:])
    target_labels = [1.0 if bool(flag) else 0.0 for flag in correct_flags[1:]]
    return input_tokens, target_skills, target_labels


def encode_inference_inputs(
    skill_indices: Sequence[int],
    correct_flags: Sequence[bool],
    num_skills: int,
) -> list[int]:
    """Encode all T >= 1 recorded interactions into [x_1 .. x_T] for live prediction."""
    if len(skill_indices) != len(correct_flags):
        raise ValueError("skill_indices and correct_flags must have identical lengths.")
    if len(skill_indices) < 1:
        raise ValueError("At least 1 interaction is required for DKT inference.")

    return [
        encode_interaction_token(s_idx, bool(flag), num_skills)
        for s_idx, flag in zip(skill_indices, correct_flags)
    ]
