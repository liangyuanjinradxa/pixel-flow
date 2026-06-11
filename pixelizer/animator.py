"""
Animator: rule-based + AI-driven pixel animation.

Provider-agnostic design — swap Anthropic, OpenAI, or any
OpenAI-compatible endpoint without touching animation logic.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional, Iterator

import numpy as np
from pixelizer import Pixelizer, PixelResult


# ──────────────────────────────────────────────
#  Provider interface
# ──────────────────────────────────────────────

@dataclass
class AIProvider(ABC):
    """Abstract base for AI animation providers."""

    model: str
    api_key: str
    base_url: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 2048

    @abstractmethod
    def chat(self, system_prompt: str, user_prompt: str) -> str:
        """Send a prompt and return the text response."""
        ...


# ──────────────────────────────────────────────
#  Concrete providers
# ──────────────────────────────────────────────

@dataclass
class OpenAIProvider(AIProvider):
    """OpenAI and any OpenAI-compatible endpoint (DeepSeek, Groq, vLLM, etc.)."""

    base_url: str = "https://api.openai.com/v1"

    def chat(self, system_prompt: str, user_prompt: str) -> str:
        import urllib.request, json

        body = json.dumps({
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }).encode()

        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )

        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
            return data["choices"][0]["message"]["content"]


@dataclass
class AnthropicProvider(AIProvider):
    """Anthropic Claude API."""

    base_url: str = "https://api.anthropic.com/v1"
    max_tokens: int = 4096

    def chat(self, system_prompt: str, user_prompt: str) -> str:
        import urllib.request, json

        body = json.dumps({
            "model": self.model,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }).encode()

        req = urllib.request.Request(
            f"{self.base_url}/messages",
            data=body,
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
        )

        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
            return data["content"][0]["text"]


# ──────────────────────────────────────────────
#  Rule-based animation engines
# ──────────────────────────────────────────────

def _palette_cycle(result: PixelResult, phase: int) -> PixelResult:
    """Cyclically shift palette colours by `phase` positions."""
    k = result.palette_size
    shift = phase % k

    # Remap indices
    new_indices = (result.indices + shift) % k
    new_pixels = result.palette[new_indices].copy()

    return PixelResult(
        pixels=new_pixels.astype(np.uint8),
        palette=result.palette.copy(),
        indices=new_indices,
    )


def _life_game(result: PixelResult) -> PixelResult:
    """Conway's Game of Life — one generation on the pixel matrix.
    Pixels above brightness threshold are 'alive'."""
    brightness = result.pixels.astype(np.float64).mean(axis=-1)
    alive = brightness > brightness.mean()

    h, w = alive.shape
    new_alive = np.zeros_like(alive)

    for y in range(h):
        for x in range(w):
            n = 0
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    ny, nx = (y + dy) % h, (x + dx) % w
                    if alive[ny, nx]:
                        n += 1
            if alive[y, x]:
                new_alive[y, x] = n in (2, 3)
            else:
                new_alive[y, x] = n == 3

    # Map alive/dead to palette extremes
    dead_color = result.palette[result.indices.min(axis=(0, 1))]
    new_pixels = np.where(
        new_alive[:, :, None],
        result.palette[result.indices],
        dead_color,
    ).astype(np.uint8)

    return PixelResult(
        pixels=new_pixels,
        palette=result.palette.copy(),
        indices=np.where(new_alive, result.indices, 0),
    )


# ──────────────────────────────────────────────
#  Animator (orchestrator)
# ──────────────────────────────────────────────

@dataclass
class Animator:
    """
    Orchestrate animation across rule-based and AI-driven engines.

    Example:
        provider = OpenAIProvider(model="gpt-4o", api_key="sk-...")
        anim = Animator(provider=provider, matrix=(32, 32))
        for frame in anim.animate_ai(initial_result, num_frames=10):
            frame.to_pil().save(f"frame_{i}.png")
    """

    provider: Optional[AIProvider] = None
    matrix: tuple = (32, 32)
    palette_size: int = 16

    def animate_rule(
        self,
        initial: PixelResult,
        engine: str = "cycle",
        num_frames: int = 60,
        **kwargs,
    ) -> Iterator[PixelResult]:
        """
        Rule-based animation — no API calls.

        Args:
            initial: first frame (pixelized image)
            engine: 'cycle' (palette cycling) or 'life' (Game of Life)
            num_frames: total frames to generate
        """
        engines = {
            "cycle": lambda i: _palette_cycle(initial, i),
            "life": lambda i: _life_game(
                initial if i == 0 else next(iter(self.animate_rule(initial, "life", 1)))
            ),
        }
        if engine not in engines:
            raise ValueError(f"Unknown engine '{engine}'. Choose: cycle, life")

        current = initial
        for i in range(num_frames):
            if engine == "life":
                current = _life_game(current)
                yield current
            else:
                yield engines[engine](i)

    def animate_ai(
        self,
        initial: PixelResult,
        num_frames: int = 10,
        instruction: Optional[str] = None,
    ) -> Iterator[PixelResult]:
        """
        AI-driven animation — each frame is generated by the provider.

        The AI receives the current hex matrix and a system prompt
        describing the animation task. It returns a new hex matrix.

        Args:
            initial: first frame
            num_frames: frames to generate
            instruction: what the AI should animate (e.g. 'clouds drifting right')
        """
        if self.provider is None:
            raise RuntimeError("AI animation requires a provider. Set anim.provider = OpenAIProvider(...)")

        h, w = self.matrix
        instruction = instruction or "让画面产生微小的自然变化：光影流动、边缘柔化"

        system = f"""你是一个像素动画引擎。我每次给你一个 {h}×{w} 的 RGB hex 像素矩阵，
你需要根据用户指令返回一个新的 {h}×{w} hex 矩阵作为下一帧。

严格遵从以下格式：
- 输出 {h} 行，每行 {w} 个 hex 颜色（如 #FF8040）
- 用空格分隔
- 不要输出任何解释、标点或其他文字
- 颜色的变化应该微小而自然"""

        current = initial.to_hex_matrix()
        for _ in range(num_frames):
            # Build prompt: current frame as matrix text
            matrix_text = "\n".join(" ".join(row) for row in current)

            user = f"{instruction}\n\n当前帧：\n{matrix_text}"
            response = self.provider.chat(system_prompt=system, user_prompt=user)

            # Parse response back to hex matrix
            new_matrix = _parse_hex_response(response, h, w)

            # Convert to PixelResult
            pixels = np.zeros((h, w, 3), dtype=np.uint8)
            for y in range(h):
                for x in range(w):
                    hex_color = new_matrix[y][x].lstrip("#")
                    pixels[y, x, 0] = int(hex_color[0:2], 16)
                    pixels[y, x, 1] = int(hex_color[2:4], 16)
                    pixels[y, x, 2] = int(hex_color[4:6], 16)

            yield PixelResult(
                pixels=pixels,
                palette=initial.palette.copy(),
                indices=np.zeros((h, w), dtype=np.int32),  # AI frames have no palette mapping
            )

            current = new_matrix


# ──────────────────────────────────────────────
#  Helpers
# ──────────────────────────────────────────────

def _parse_hex_response(text: str, rows: int, cols: int) -> list:
    """Parse AI response into a rows×cols hex matrix."""
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    # Filter: only keep lines that look like hex rows
    hex_lines = []
    for line in lines:
        if line.startswith("#") or all(
            t.startswith("#") and len(t) in (4, 7) for t in line.split()
        ):
            hex_lines.append(line)

    # Take first `rows` valid lines
    hex_lines = hex_lines[:rows]

    # Pad if too few
    while len(hex_lines) < rows:
        hex_lines.append(" ".join(["#000000"] * cols))

    matrix = []
    for line in hex_lines:
        tokens = line.split()
        row = []
        for t in tokens:
            if t.startswith("#"):
                if len(t) == 4:  # #RGB → #RRGGBB
                    t = f"#{t[1]*2}{t[2]*2}{t[3]*2}"
                row.append(t)
        while len(row) < cols:
            row.append("#000000")
        matrix.append(row[:cols])

    return matrix
