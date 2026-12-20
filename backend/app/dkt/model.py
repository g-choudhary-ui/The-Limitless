import torch
import torch.nn as nn


def extract_target_logits(
    logits: torch.Tensor,
    target_skills: torch.Tensor,
) -> torch.Tensor:
    """Select the predicted logit for target_skills[b, t] -> shape (B, L)."""
    if logits.ndim != 3:
        raise ValueError(f"Expected 3D logits (B, L, K), got {logits.ndim}D.")
    if target_skills.ndim != 2:
        raise ValueError(
            f"Expected 2D target_skills (B, L), got {target_skills.ndim}D."
        )
    if logits.shape[:2] != target_skills.shape:
        raise ValueError(
            f"Shape mismatch: logits[:2]={logits.shape[:2]} vs target_skills={target_skills.shape}."
        )

    return torch.gather(
        logits, dim=2, index=target_skills.unsqueeze(-1)
    ).squeeze(-1)


class DeepKnowledgeTracingLSTM(nn.Module):
    """Causal LSTM tracking latent student mastery across K curriculum skills."""

    def __init__(
        self,
        num_skills: int,
        embed_dim: int = 32,
        hidden_dim: int = 64,
        num_layers: int = 1,
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        if num_skills <= 0:
            raise ValueError("num_skills must be greater than 0.")
        if embed_dim <= 0:
            raise ValueError("embed_dim must be greater than 0.")
        if hidden_dim <= 0:
            raise ValueError("hidden_dim must be greater than 0.")
        if num_layers < 1:
            raise ValueError("num_layers must be >= 1.")
        if not (0.0 <= dropout < 1.0):
            raise ValueError("dropout must be in [0.0, 1.0).")

        self.num_skills = num_skills
        self.embed_dim = embed_dim
        self.hidden_dim = hidden_dim
        self.num_layers = num_layers
        self.dropout_rate = dropout

        self.embedding = nn.Embedding(
            num_embeddings=2 * num_skills + 1,
            embedding_dim=embed_dim,
            padding_idx=0,
        )
        self.lstm = nn.LSTM(
            input_size=embed_dim,
            hidden_size=hidden_dim,
            num_layers=num_layers,
            batch_first=True,
            bidirectional=False,
            dropout=dropout if num_layers > 1 else 0.0,
        )
        self.dropout = nn.Dropout(dropout)
        self.readout = nn.Linear(hidden_dim, num_skills)

    def forward(self, input_tokens: torch.Tensor) -> torch.Tensor:
        if input_tokens.ndim != 2:
            raise ValueError(
                f"Expected 2D input_tokens (B, L), got shape {tuple(input_tokens.shape)}."
            )
        embedded = self.embedding(input_tokens)
        lstm_out, _ = self.lstm(embedded)
        return self.readout(self.dropout(lstm_out))

    @torch.no_grad()
    def predict_mastery(self, input_tokens: torch.Tensor) -> torch.Tensor:
        """Return mastery probabilities in (0, 1) of shape (B, L, K) in eval mode."""
        was_training = self.training
        self.eval()
        try:
            logits = self.forward(input_tokens)
            return torch.sigmoid(logits)
        finally:
            self.train(was_training)

    @torch.no_grad()
    def predict_latest_skill_probs(self, input_tokens: torch.Tensor) -> torch.Tensor:
        """Return latest non-padded timestep skill probabilities: (K,) for 1D or (B, K) for 2D."""
        if input_tokens.ndim == 1:
            squeeze_batch = True
            tokens_2d = input_tokens.unsqueeze(0)
        elif input_tokens.ndim == 2:
            squeeze_batch = False
            tokens_2d = input_tokens
        else:
            raise ValueError(
                f"Expected 1D or 2D input_tokens, got {input_tokens.ndim}D."
            )

        if tokens_2d.size(1) == 0:
            raise ValueError("input_tokens sequence length must be >= 1.")

        probs = self.predict_mastery(tokens_2d)  # (B, L, K)
        lengths = (tokens_2d != 0).sum(dim=1)
        last_indices = (lengths - 1).clamp(min=0)
        batch_indices = torch.arange(tokens_2d.size(0), device=tokens_2d.device)
        latest = probs[batch_indices, last_indices]  # (B, K)

        return latest.squeeze(0) if squeeze_batch else latest
