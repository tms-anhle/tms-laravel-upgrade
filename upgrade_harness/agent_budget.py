"""Ngân sách cho agent mỗi hop (tách riêng để chế độ --agent none không cần import SDK)."""
from dataclasses import dataclass


@dataclass
class Budget:
    max_steps: int = 40
    max_cost_usd: float = 5.0
