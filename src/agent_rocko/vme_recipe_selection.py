"""Deterministic donor recipe matching, without donor setup or file writes."""

from collections.abc import Mapping
import math
from typing import Any


def select_recipe(options: Any, seed: int, recipes: Mapping, *, allow_fluidsynth: bool):
    from audiogen.recipes.tags import GENRE_FAMILIES, RECIPE_TAGS
    import numpy as np

    if not isinstance(options, Mapping) or set(options) - {"family", "mood", "energy", "brightness"}:
        raise ValueError("random must contain only family, mood, energy and brightness")
    family = options.get("family")
    if family is not None and (not isinstance(family, str) or family not in GENRE_FAMILIES):
        raise ValueError("Choose a supported recipe family or all families")
    dials = {}
    for name in ("mood", "energy", "brightness"):
        value = options.get(name, 0.5)
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f"random.{name} must be between 0 and 1")
        dials[name] = float(value)
    mood = ({"dark", "tense", "melancholic", "sad"} if dials["mood"] < .35 else
            {"uplifting", "joyful", "bright", "epic", "playful"} if dials["mood"] > .65 else {"neutral", "warm", "nostalgic"})
    energy = ({"ambient", "calm", "atmospheric", "chill"} if dials["energy"] < .35 else
              {"intense", "driving", "rhythmic"} if dials["energy"] > .65 else {"moderate", "swung"})
    brightness = ({"warm", "lo-fi", "dark"} if dials["brightness"] < .35 else
                  {"bright", "crisp"} if dials["brightness"] > .65 else {"neutral", "warm"})
    candidates = []
    # Keep donor tag order for stable score ties and the same selection stream.
    for identity, tags in RECIPE_TAGS.items():
        recipe = recipes.get(identity)
        if recipe is None or recipe.kind != "music" or recipe.backend not in ({"numpy", "fluidsynth"} if allow_fluidsynth else {"numpy"}):
            continue
        if family and family not in tags:
            continue
        score = 3 * len(tags & mood) + 2 * len(tags & energy) + len(tags & brightness)
        candidates.append((score, identity))
    if not candidates:
        raise ValueError("No qualified music recipes match this family; choose another family")
    top = sorted(candidates, key=lambda item: -item[0])[:3]
    weights = [max(1, score) ** 2 for score, _ in top]
    rng = np.random.default_rng(np.random.SeedSequence(seed).spawn(1)[0])
    draw = float(rng.random()) * sum(weights)
    score, identity = top[-1]
    for weight, candidate in zip(weights, top):
        draw -= weight
        if draw < 0:
            score, identity = candidate
            break
    render_seed = int(np.random.SeedSequence([seed, *[int(dials[k] * 1000) for k in ("mood", "energy", "brightness")]]).generate_state(1)[0])
    wanted = mood | energy | brightness
    return identity, render_seed, {
        "algorithm": "donor_weighted_top3_v1", "master_seed": seed, "family": family, **dials,
        "match_score": score, "wanted_tags": sorted(wanted),
        "matched_tags": sorted(RECIPE_TAGS[identity] & wanted), "recipe_tags": sorted(RECIPE_TAGS[identity]),
    }
