import pytest
import torch

from app.dkt.model import DeepKnowledgeTracingLSTM, extract_target_logits


@pytest.mark.parametrize(
    "kwargs",
    [
        {"num_skills": 0},
        {"num_skills": 4, "embed_dim": 0},
        {"num_skills": 4, "hidden_dim": -1},
        {"num_skills": 4, "num_layers": 0},
        {"num_skills": 4, "dropout": -0.1},
        {"num_skills": 4, "dropout": 1.0},
    ],
)
def test_model_constructor_guards(kwargs: dict) -> None:
    """Invalid hyperparameter values raise ValueError immediately."""
    with pytest.raises(ValueError):
        DeepKnowledgeTracingLSTM(**kwargs)


def test_shapes_probability_bounds_and_mode_restoration() -> None:
    """Forward produces (B, L, K) logits and predict_mastery returns (0, 1) probabilities."""
    torch.manual_seed(42)
    model = DeepKnowledgeTracingLSTM(num_skills=4, embed_dim=16, hidden_dim=32, dropout=0.3)
    model.train()

    inputs = torch.randint(1, 9, size=(8, 20), dtype=torch.long)
    logits = model(inputs)
    assert logits.shape == (8, 20, 4)

    probs = model.predict_mastery(inputs)
    assert probs.shape == (8, 20, 4)
    assert torch.all((probs > 0.0) & (probs < 1.0))
    # predict_mastery must restore prior training mode
    assert model.training is True

    latest_1d = model.predict_latest_skill_probs(inputs[0])
    assert latest_1d.shape == (4,)
    assert torch.allclose(latest_1d, probs[0, -1], atol=1e-6)

    latest_2d = model.predict_latest_skill_probs(inputs)
    assert latest_2d.shape == (8, 4)
    assert torch.allclose(latest_2d, probs[:, -1], atol=1e-6)


def test_extract_target_logits_exactness() -> None:
    """extract_target_logits gathers exact target skill logits along dim=2."""
    logits = torch.tensor(
        [
            [
                [0.1, 0.2, 0.9, -0.5],
                [1.4, -0.3, 0.0, 0.7],
            ]
        ],
        dtype=torch.float32,
    )
    target_skills = torch.tensor([[2, 0]], dtype=torch.long)

    gathered = extract_target_logits(logits, target_skills)
    assert gathered.shape == (1, 2)
    assert torch.allclose(gathered, torch.tensor([[0.9, 1.4]]))


def test_causal_independence_zero_future_leakage() -> None:
    """Mutating the last token must NOT alter predictions at earlier timesteps."""
    torch.manual_seed(7)
    model = DeepKnowledgeTracingLSTM(num_skills=4, embed_dim=16, hidden_dim=32, num_layers=2)
    model.eval()

    seq_a = torch.tensor([[1, 5, 2, 6]], dtype=torch.long)
    seq_b = torch.tensor([[1, 5, 2, 3]], dtype=torch.long)

    with torch.no_grad():
        out_a = model(seq_a)
        out_b = model(seq_b)

    assert torch.allclose(out_a[:, :3, :], out_b[:, :3, :], atol=1e-6)
    assert not torch.allclose(out_a[:, 3, :], out_b[:, 3, :], atol=1e-6)


def test_batch_independence_with_padding() -> None:
    """Student A outputs match identically whether run alone or padded inside a batch with B."""
    torch.manual_seed(11)
    model = DeepKnowledgeTracingLSTM(num_skills=4, embed_dim=16, hidden_dim=32)
    model.eval()

    student_a_solo = torch.tensor([[1, 6, 2, 7]], dtype=torch.long)
    batched = torch.tensor(
        [
            [1, 6, 2, 7, 0, 0, 0, 0, 0],
            [4, 8, 1, 5, 2, 6, 3, 7, 8],
        ],
        dtype=torch.long,
    )

    with torch.no_grad():
        solo_out = model(student_a_solo)
        batch_out = model(batched)

    assert torch.allclose(solo_out[0, :4, :], batch_out[0, :4, :], atol=1e-6)

    # Also verify predict_latest_skill_probs picks the last non-PAD step for padded rows
    latest_batched = model.predict_latest_skill_probs(batched)
    latest_solo = model.predict_latest_skill_probs(student_a_solo[0])
    assert torch.allclose(latest_batched[0], latest_solo, atol=1e-6)


def test_gradient_flow_and_padding_idx_weight_zero() -> None:
    """Backward pass flows gradients to all active layers while keeping PAD row 0 frozen at zero."""
    torch.manual_seed(19)
    model = DeepKnowledgeTracingLSTM(num_skills=4, embed_dim=16, hidden_dim=32, dropout=0.1)
    model.train()

    inputs = torch.tensor([[1, 6, 0, 0], [2, 5, 3, 8]], dtype=torch.long)
    target_skills = torch.tensor([[1, 2, 0, 0], [0, 3, 1, 2]], dtype=torch.long)

    logits = model(inputs)
    selected = extract_target_logits(logits, target_skills)
    loss = selected.sum()
    loss.backward()

    assert model.embedding.weight.grad is not None
    assert model.readout.weight.grad is not None
    assert any(p.grad is not None for p in model.lstm.parameters())

    # padding_idx=0 embedding row and its gradient must stay strictly all zeros
    assert torch.all(model.embedding.weight[0] == 0.0)
    assert torch.all(model.embedding.weight.grad[0] == 0.0)
    # Non-padding tokens used in batch should have non-zero gradients
    assert torch.any(model.embedding.weight.grad[1] != 0.0)
