"""Coherence tags for every recipe.

The random generator (`audiogen.random_gen.generate_random`) reads this dict
to pick a Recipe whose tags overlap the dials' mood/energy/brightness
preferences. Tags are organized along several loose axes — recipes may
match multiple axes, which is the point.

Axes used:
  - **genre family**:  electronic | ambient | cinematic | acoustic |
                        world | jazz | classical
  - **mode**:           major | minor | modal | blues
  - **energy**:         ambient | calm | moderate | driving | intense
  - **mood**:           dark | tense | melancholic | neutral | warm |
                        uplifting | joyful | epic | passionate | nostalgic |
                        sad | playful
  - **brightness**:     warm | lo-fi | neutral | bright | crisp
  - **texture**:        atmospheric | melodic | rhythmic | percussive |
                        chill | swung | dreamy
  - **specific genre tag**: synthwave | trap | techno | dnb | dubstep | acid |
                            industrial | house | bossa | reggae | flamenco |
                            celtic | folk | gospel | blues | classical | piano |
                            8bit | hiphop | drone | orchestral | trailer
  - **era**:            80s | 90s | modern | contemporary

Recipes are added/edited here, not in their per-genre files, which keeps the
taxonomy in one place. Every new recipe must add its tags here.
"""
from __future__ import annotations

from audiogen.thumpr_symbolic import thumpr_style_tags


RECIPE_TAGS: dict[str, frozenset[str]] = {
    # ── Electronic / dance ─────────────────────────────────────────
    "synthwave":   frozenset({"electronic", "minor", "moderate", "warm",
                                "driving", "nostalgic", "synthwave", "80s"}),
    "chiptune":    frozenset({"electronic", "major", "driving", "bright",
                                "playful", "8bit", "rhythmic"}),
    "trap":        frozenset({"electronic", "minor", "moderate", "dark",
                                "modern", "trap", "hiphop", "rhythmic"}),
    "lo_fi_house": frozenset({"electronic", "minor", "moderate", "warm",
                                "lo-fi", "house", "chill", "swung"}),
    "tense_pulse": frozenset({"electronic", "modal", "intense", "dark",
                                "tense", "cinematic", "rhythmic"}),
    "techno":      frozenset({"electronic", "minor", "intense", "driving",
                                "dark", "techno", "rhythmic", "modern"}),
    "deep_house":  frozenset({"electronic", "minor", "moderate", "warm",
                                "house", "chill", "swung"}),
    "dnb":         frozenset({"electronic", "minor", "intense", "driving",
                                "modern", "dnb", "rhythmic"}),
    "dubstep":     frozenset({"electronic", "minor", "intense", "dark",
                                "modern", "dubstep", "rhythmic"}),
    "acid":        frozenset({"electronic", "minor", "moderate", "neutral",
                                "acid", "house", "rhythmic"}),
    "industrial":  frozenset({"electronic", "modal", "intense", "dark",
                                "tense", "industrial", "rhythmic"}),

    # ── Ambient / pad / texture ────────────────────────────────────
    "drone":             frozenset({"ambient", "calm", "warm", "modal",
                                      "atmospheric", "drone", "neutral"}),
    "cinematic_ambient": frozenset({"ambient", "cinematic", "calm", "warm",
                                      "atmospheric", "neutral"}),
    "ambient_evolving":  frozenset({"ambient", "calm", "neutral", "modal",
                                      "atmospheric", "uplifting"}),
    "dreamy_pad":        frozenset({"ambient", "calm", "warm", "uplifting",
                                      "atmospheric", "dreamy", "major"}),

    # ── Solo piano ─────────────────────────────────────────────────
    "solo_piano_sad":    frozenset({"acoustic", "piano", "minor", "calm",
                                      "melancholic", "sad", "warm"}),
    "solo_piano_upbeat": frozenset({"acoustic", "piano", "major", "moderate",
                                      "uplifting", "warm", "joyful"}),
    "classical_solo_piano": frozenset({"classical", "acoustic", "piano",
                                         "moderate", "warm", "neutral"}),

    # ── Acoustic + jazz ────────────────────────────────────────────
    "lofi_chillhop":  frozenset({"acoustic", "minor", "moderate", "warm",
                                   "lo-fi", "chill", "swung"}),
    "jazz_lounge":    frozenset({"jazz", "acoustic", "major", "moderate",
                                   "warm", "swung"}),
    "acoustic_folk":  frozenset({"acoustic", "folk", "major", "calm",
                                   "warm", "uplifting"}),
    "blues_walking":  frozenset({"jazz", "blues", "acoustic", "moderate",
                                   "warm", "swung"}),
    "gospel_uplifting": frozenset({"acoustic", "gospel", "major", "moderate",
                                    "uplifting", "joyful", "warm"}),

    # ── Cinematic / orchestral ─────────────────────────────────────
    "cinematic_orchestral": frozenset({"cinematic", "orchestral", "minor",
                                          "moderate", "epic", "warm"}),
    "trailer_epic":         frozenset({"cinematic", "orchestral", "minor",
                                          "intense", "epic", "warm",
                                          "trailer"}),

    # ── World music ────────────────────────────────────────────────
    "bossa_nova":  frozenset({"world", "bossa", "major", "moderate",
                                "warm", "swung"}),
    "samba":       frozenset({"world", "samba", "major", "driving",
                                "joyful", "warm"}),
    "reggae":      frozenset({"world", "reggae", "minor", "moderate",
                                "warm", "chill"}),
    "flamenco":    frozenset({"world", "flamenco", "modal", "intense",
                                "warm", "passionate"}),
    "celtic_folk": frozenset({"world", "celtic", "modal", "moderate",
                                "uplifting", "warm"}),

    # ── SFX (kind='sfx') ───────────────────────────────────────────
    "riser":         frozenset({"sfx", "transition", "rising", "tense",
                                  "atmospheric", "neutral"}),
    "impact":        frozenset({"sfx", "transition", "dark", "intense",
                                  "atmospheric", "warm"}),
    "whoosh":        frozenset({"sfx", "transition", "atmospheric",
                                  "moderate", "neutral"}),
    "ambient_rain":  frozenset({"sfx", "ambient", "calm", "atmospheric",
                                  "neutral", "warm"}),
    "ambient_wind":  frozenset({"sfx", "ambient", "calm", "atmospheric",
                                  "neutral", "warm"}),
    "vinyl_crackle": frozenset({"sfx", "ambient", "calm", "atmospheric",
                                  "warm", "lo-fi", "nostalgic"}),
    "drone_sub":     frozenset({"sfx", "ambient", "calm", "dark",
                                  "atmospheric", "tense", "warm"}),

    # ── Cinematic / dark trailer (ported as music-engine recipe) ───
    "dark_trailer":  frozenset({"cinematic", "minor", "moderate", "dark",
                                  "tense", "atmospheric", "warm",
                                  "trailer", "epic"}),
}


# ── Genre family helpers ────────────────────────────────────────────
RECIPE_TAGS.update(thumpr_style_tags())


GENRE_FAMILIES = frozenset({
    "electronic", "ambient", "cinematic", "acoustic", "world", "jazz",
    "classical",
})


def all_genres() -> set[str]:
    """Return the set of recognized "specific genre" tags across all recipes
    (e.g. {'synthwave', 'trap', 'techno', 'house', 'jazz', ...})."""
    common = set()
    for tags in RECIPE_TAGS.values():
        common |= tags
    # Subtract the high-level axes
    return common - GENRE_FAMILIES - {
        "minor", "major", "modal", "blues",
        "ambient", "calm", "moderate", "driving", "intense",
        "dark", "tense", "melancholic", "neutral", "warm", "uplifting",
        "joyful", "epic", "passionate", "nostalgic", "sad", "playful",
        "lo-fi", "bright", "crisp",
        "atmospheric", "melodic", "rhythmic", "percussive", "chill",
        "swung", "dreamy",
        "80s", "90s", "modern", "contemporary",
    }
