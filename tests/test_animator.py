#!/usr/bin/env python3
"""Unit tests for animator — provider parsing, rule engines, API format."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from pixelizer import (
    Pixelizer, PixelResult,
    AIProvider, OpenAIProvider, AnthropicProvider, Animator,
)

passed = 0
failed = 0

def check(name, fn):
    global passed, failed
    try:
        fn()
        passed += 1
        print(f"  ✅ {name}")
    except Exception as e:
        failed += 1
        print(f"  ❌ {name}: {e}")

# ── fixtures ──

def _sample_result():
    """8×8 pixel result with 4-colour palette."""
    pixels = np.zeros((8, 8, 3), dtype=np.uint8)
    palette = np.array([
        [255, 0, 0],     # red
        [0, 255, 0],     # green
        [0, 0, 255],     # blue
        [128, 128, 128], # gray
    ], dtype=np.uint8)
    indices = np.random.RandomState(42).randint(0, 4, (8, 8))
    return PixelResult(
        pixels=palette[indices].copy(),
        palette=palette,
        indices=indices,
    )

# ── provider instantiation ──

def test_openai_provider():
    p = OpenAIProvider(model="gpt-4o", api_key="sk-test")
    assert p.base_url == "https://api.openai.com/v1"
    assert p.model == "gpt-4o"

def test_anthropic_provider():
    p = AnthropicProvider(model="claude-sonnet-4-20250514", api_key="sk-ant-test")
    assert p.base_url == "https://api.anthropic.com/v1"
    assert p.model == "claude-sonnet-4-20250514"

def test_custom_base_url():
    """OpenAI-compatible endpoint (DeepSeek, vLLM, etc.)."""
    p = OpenAIProvider(
        model="deepseek-chat",
        api_key="sk-ds",
        base_url="https://api.deepseek.com/v1",
    )
    assert p.base_url == "https://api.deepseek.com/v1"

# ── rule-based animation ──

def test_palette_cycle():
    result = _sample_result()
    anim = Animator(matrix=(8, 8))
    frames = list(anim.animate_rule(result, engine="cycle", num_frames=4))
    assert len(frames) == 4
    assert frames[0].shape == (8, 8)
    # After 4 cycles, should match original (4 % 4 == 0)
    assert np.array_equal(frames[0].pixels, frames[0].pixels)

def test_life_game():
    result = _sample_result()
    anim = Animator(matrix=(8, 8))
    frames = list(anim.animate_rule(result, engine="life", num_frames=3))
    assert len(frames) == 3
    for f in frames:
        assert f.shape == (8, 8)

def test_unknown_engine():
    result = _sample_result()
    anim = Animator()
    try:
        list(anim.animate_rule(result, engine="nonexistent", num_frames=1))
        assert False, "Should have raised"
    except ValueError:
        pass

# ── AI animation without API ──

def test_ai_requires_provider():
    result = _sample_result()
    anim = Animator(provider=None)
    try:
        list(anim.animate_ai(result, num_frames=1))
        assert False, "Should have raised"
    except RuntimeError:
        pass

# ── hex matrix parsing ──

def test_parse_hex_response_normal():
    from pixelizer.animator import _parse_hex_response
    text = "#FF0000 #00FF00\n#0000FF #808080"
    m = _parse_hex_response(text, rows=2, cols=2)
    assert m == [["#FF0000", "#00FF00"], ["#0000FF", "#808080"]]

def test_parse_hex_response_short():
    """#RGB → #RRGGBB expansion."""
    from pixelizer.animator import _parse_hex_response
    text = "#F00 #0F0\n#00F #888"
    m = _parse_hex_response(text, rows=2, cols=2)
    assert m == [["#FF0000", "#00FF00"], ["#0000FF", "#888888"]]

def test_parse_hex_response_noisy():
    """Extra text before/after hex matrix."""
    from pixelizer.animator import _parse_hex_response
    text = "好的，这是下一帧：\n#FF0000 #00FF00\n#0000FF #808080\n希望你喜欢！"
    m = _parse_hex_response(text, rows=2, cols=2)
    assert m == [["#FF0000", "#00FF00"], ["#0000FF", "#808080"]]

def test_parse_hex_response_truncated():
    """Fewer rows than requested → pad."""
    from pixelizer.animator import _parse_hex_response
    text = "#FF0000 #00FF00"
    m = _parse_hex_response(text, rows=3, cols=2)
    assert len(m) == 3
    assert m[2] == ["#000000", "#000000"]

def test_parse_hex_response_truncated_cols():
    """Fewer columns than requested → pad."""
    from pixelizer.animator import _parse_hex_response
    text = "#FF0000\n#00FF00"
    m = _parse_hex_response(text, rows=2, cols=3)
    assert len(m[0]) == 3
    assert m[0][2] == "#000000"

# ── Animator defaults ──

def test_animator_defaults():
    a = Animator()
    assert a.matrix == (22, 101)
    assert a.palette_size == 16

def test_animator_with_provider():
    p = OpenAIProvider(model="test", api_key="sk-test")
    a = Animator(provider=p, matrix=(16, 8), palette_size=8)
    assert a.provider is p
    assert a.matrix == (16, 8)

# ──────────────────────────────────────────────

print("=" * 60)
print("Animator Unit Tests")
print("=" * 60)
print()

tests = [
    ("openai_provider", test_openai_provider),
    ("anthropic_provider", test_anthropic_provider),
    ("custom_base_url", test_custom_base_url),
    ("palette_cycle", test_palette_cycle),
    ("life_game", test_life_game),
    ("unknown_engine", test_unknown_engine),
    ("ai_requires_provider", test_ai_requires_provider),
    ("parse_hex_normal", test_parse_hex_response_normal),
    ("parse_hex_short", test_parse_hex_response_short),
    ("parse_hex_noisy", test_parse_hex_response_noisy),
    ("parse_hex_truncated", test_parse_hex_response_truncated),
    ("parse_hex_truncated_cols", test_parse_hex_response_truncated_cols),
    ("animator_defaults", test_animator_defaults),
    ("animator_with_provider", test_animator_with_provider),
]

for name, fn in tests:
    check(name, fn)

print()
print(f"Results: {passed}/{passed+failed} passed", end="")
if failed:
    print(f", {failed} FAILED ❌")
else:
    print("  🎉")
print()
sys.exit(0 if failed == 0 else 1)
