"""Lexical embeddings for category suggestion — B2.

Turns free text ("TMT sariya 12mm", "red eent", "GI tin sheet") into the
closest taxonomy categories, without a model call or an external service.

How it works:
  - every text becomes a vector of character trigrams (counts, L2-normalised),
    which tolerates typos, plurals and transliteration ("sariya" / "saria")
  - each category is represented by several phrases: its key words plus the
    synonyms below; a category's similarity is its best-matching phrase
  - similarity is cosine between the vectors

Used to put "did you mean" suggestions into the parser's retry prompt, and
usable by the web app for search-as-you-type. It is lexical, not semantic:
"bricks" and "masonry units" share no letters and will not match. Swapping in
semantic embeddings (e.g. Voyage) means replacing `embed` and keeping the rest.

Synonyms are B2-internal on purpose: adding them to taxonomy.v1.json would
change the frozen contract.
"""

import math
import re
from collections import Counter
from functools import lru_cache

from app.contract_store import taxonomy_for_country

Vector = dict[str, float]

# Keyed by category. English trade terms, Indian trade terms, Hindi
# transliterations, a few German ones for DE listings.
CATEGORY_SYNONYMS: dict[str, list[str]] = {
    "brick.clay.solid": [
        "brick",
        "bricks",
        "red brick",
        "clay brick",
        "burnt brick",
        "eent",
        "inth",
        "ziegel",
        "mauerziegel",
    ],
    "block.concrete.hollow": [
        "hollow block",
        "concrete block",
        "cement block",
        "cinder block",
        "hollow brick",
        "betonstein",
        "hohlblock",
    ],
    "cement.opc": [
        "cement",
        "opc",
        "ordinary portland cement",
        "cement bag",
        "opc 53",
        "opc 43",
        "zement",
        "portland zement",
    ],
    "steel.rebar": [
        "rebar",
        "tmt",
        "tmt bar",
        "steel bar",
        "reinforcement bar",
        "saria",
        "sariya",
        "sarya",
        "betonstahl",
        "bewehrungsstahl",
    ],
    "aggregate.sand": [
        "sand",
        "river sand",
        "m sand",
        "manufactured sand",
        "reti",
        "ret",
        "balu",
    ],
    "timber.plank": [
        "timber",
        "plank",
        "planks",
        "wooden planks",
        "boards",
        "wood",
        "wooden plank",
        "lumber",
        "lakdi",
        "holz",
        "brett",
    ],
    "roofing.sheet.metal": [
        "roofing sheet",
        "metal sheet",
        "gi sheet",
        "tin sheet",
        "corrugated sheet",
        "patra",
        "chadar",
        "trapezblech",
        "wellblech",
    ],
    "tile.floor.ceramic": [
        "tile",
        "tiles",
        "floor tile",
        "ceramic tile",
        "vitrified tile",
        "fliese",
        "fliesen",
    ],
    # Taxonomy 1.1.0 additions: the rest of a basic house bill of materials.
    "mortar.dry_mix": ["mortar", "dry mortar", "masala", "mortel", "mörtel", "trockenmörtel"],
    "aggregate.gravel": ["gravel", "coarse aggregate", "stone chips", "gitti", "kies", "schotter"],
    "timber.plywood": ["plywood", "ply", "ply board", "marine ply", "sperrholz", "multiplex"],
    "timber.beam": ["beam", "timber beam", "rafter", "joist", "batten", "balken", "kantholz"],
    "steel.mesh": ["mesh", "wire mesh", "reinforcement mesh", "baustahlmatte", "matte"],
    "pipe.pvc": ["pvc pipe", "pipe", "plumbing pipe", "drain pipe", "rohr", "kg rohr"],
    "wire.electrical": ["wire", "cable", "electrical wire", "copper wire", "kabel", "leitung"],
    "door.wooden": ["door", "wooden door", "darwaza", "tür", "tuer", "holztür"],
    "window.frame": ["window", "window frame", "khidki", "fenster"],
    "roofing.tile.clay": ["roof tile", "clay roof tile", "mangalore tile", "dachziegel"],
    "insulation.mineral_wool": [
        "insulation",
        "mineral wool",
        "rock wool",
        "glass wool",
        "dämmung",
        "mineralwolle",
    ],
    "board.gypsum": [
        "plasterboard",
        "gypsum board",
        "drywall",
        "gyproc",
        "gipskarton",
        "rigips",
    ],
    "paint.emulsion": ["paint", "emulsion", "wall paint", "distemper", "farbe", "wandfarbe"],
}


def _normalise_text(text: str) -> str:
    text = text.lower().replace("_", " ").replace(".", " ")
    return re.sub(r"[^a-z0-9äöüß ]+", " ", text).strip()


def embed(text: str) -> Vector:
    """Character-trigram vector, L2-normalised. Words are padded so prefixes
    and suffixes count ("bar" at the start of a word is a distinct feature)."""
    grams: Counter[str] = Counter()
    for word in _normalise_text(text).split():
        padded = f" {word} "
        for i in range(len(padded) - 2):
            grams[padded[i : i + 3]] += 1
    norm = math.sqrt(sum(c * c for c in grams.values()))
    return {g: c / norm for g, c in grams.items()} if norm else {}


def cosine(a: Vector, b: Vector) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(k, 0.0) for k, v in a.items())


@lru_cache
def _index(country: str) -> tuple[tuple[str, tuple[Vector, ...]], ...]:
    """(category key, phrase vectors) for every category the country has."""
    entries = []
    for cat in taxonomy_for_country(country).categories:
        phrases = [cat.key, *CATEGORY_SYNONYMS.get(cat.key, [])]
        entries.append((cat.key, tuple(embed(p) for p in phrases)))
    return tuple(entries)


def suggest_categories(
    text: str, *, country: str, k: int = 3, min_score: float = 0.2
) -> list[tuple[str, float]]:
    """Top-k (category key, similarity 0..1), best first; ties by key.

    For a phrase longer than the synonym (a whole listing line), each word is
    also compared on its own, so "20 bags opc cement" still finds cement.opc.
    """
    whole = embed(text)
    words = [embed(w) for w in _normalise_text(text).split() if len(w) > 1]
    scored = []
    for key, vectors in _index(country.upper()):
        best = 0.0
        for v in vectors:
            best = max(best, cosine(whole, v), *(cosine(w, v) for w in words))
        if best >= min_score:
            scored.append((key, round(best, 4)))
    scored.sort(key=lambda kv: (-kv[1], kv[0]))
    return scored[:k]
