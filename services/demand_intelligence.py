"""Customer Demand Intelligence service.

Turns free-text customer requests stored in ``unmet_requests`` into business
friendly demand groups and stocking opportunities using a lightweight local
Sentence-BERT model, cosine similarity and Agglomerative Clustering.

The model is loaded lazily and cached by sentence-transformers on disk.  When
the model is already cached, analysis works fully offline.  If it cannot be
loaded at all, the service degrades gracefully to lexical matching so the
dashboard stays usable.
"""
from __future__ import annotations

import difflib
import hashlib
import logging
import re
import threading
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np

from config import (
    DEMAND_ALLOW_MODEL_DOWNLOAD,
    DEMAND_GROUP_SIM_THRESHOLD,
    DEMAND_MATCH_THRESHOLD,
    DEMAND_MODEL_CACHE_DIR,
    DEMAND_MODEL_NAME,
    DEMAND_TREND_DAYS,
)

logger = logging.getLogger(__name__)

STATUS_MISSING = "missing_from_catalog"
STATUS_OUT = "out_of_stock"
STATUS_IN = "in_stock"

STATUS_LABELS = {
    STATUS_MISSING: "Not in catalogue",
    STATUS_OUT: "Out of stock",
    STATUS_IN: "In stock",
}

# ---------------------------------------------------------------- text helpers
_APOSTROPHE_RE = re.compile(r"['\u2018\u2019`]")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_SPACE_RE = re.compile(r"\s+")

_LEAD_PHRASE_RE = re.compile(
    r"^(?:do you (?:have|sell|keep|stock|carry)|is there|any|"
    r"i (?:need|want)|we (?:need|want)|can i get|"
    r"please (?:give|get|share|keep)|please|need|want|looking for)\s+",
    re.IGNORECASE,
)
_TRAIL_PHRASE_RE = re.compile(
    r"\s+(?:please|available|in stock|at the shop|for me)$", re.IGNORECASE
)

_STOPWORDS = {
    "a", "an", "the", "do", "does", "did", "you", "have", "has", "sell",
    "keep", "stock", "is", "are", "there", "any", "i", "we", "me", "my",
    "need", "want", "can", "get", "please", "give", "share", "of", "for",
    "in", "on", "at", "to", "some", "available", "shop", "store", "carry",
    "carrying", "looking", "looking for", "pcs", "pc", "piece", "pieces",
    "pack", "packs", "packet", "packets", "bottle", "bottles", "sachet",
    "sachets",
}


def _clean_text(text: Any) -> str:
    """Lowercase, drop apostrophes/punctuation and collapse spaces."""
    value = str(text or "").strip().lower().replace("&", " and ")
    value = _APOSTROPHE_RE.sub("", value)
    value = _NON_ALNUM_RE.sub(" ", value)
    return _SPACE_RE.sub(" ", value).strip()


# ---------------------------------------------------------------- sizes
_SIZE_RE = re.compile(
    r"(?<![a-z0-9])(\d+(?:\.\d+)?)\s*"
    r"(kilograms?|kgs?|grams?|gms?|g|"
    r"millilit(?:er|re)s?|ml|lit(?:er|re)s?|ltrs?|l|"
    r"dozens?|pieces?|pcs?|pc|packs?|packets?|sachets?)"
    r"(?![a-z])"
)


def _extract_sizes(text: Any) -> Set[str]:
    """Extract normalized pack sizes, e.g. ``500g`` -> ``g:500``."""
    raw = _APOSTROPHE_RE.sub("", str(text or "").lower())
    sizes: Set[str] = set()
    for match in _SIZE_RE.finditer(raw):
        try:
            number = float(match.group(1))
        except ValueError:
            continue
        unit = match.group(2)
        if unit.startswith(("kilogram", "kg")):
            sizes.add(f"g:{int(round(number * 1000))}")
        elif unit.startswith(("gram", "gm")) or unit == "g":
            sizes.add(f"g:{int(round(number))}")
        elif unit.startswith(("millilit", "ml")):
            sizes.add(f"ml:{int(round(number))}")
        elif unit.startswith(("lit", "ltr")) or unit == "l":
            sizes.add(f"ml:{int(round(number * 1000))}")
        elif unit.startswith("dozen"):
            sizes.add(f"ct:{int(round(number * 12))}")
        elif unit.startswith(("piece", "pcs")) or unit in ("pc", "pcs"):
            # "pcs"/"pc" are also caught by the previous branch.
            sizes.add(f"ct:{int(round(number))}")
        elif unit.startswith(("pack", "packet", "sachet")):
            sizes.add(f"pk:{int(round(number))}")
    return sizes


# ---------------------------------------------------------------- brands & types
# Brand aliases are matched longest-first and consumed so sub-aliases such as
# "tata" do not double match "tata tea".
_BRAND_ALIASES: Dict[str, List[str]] = {
    "amul": ["amul"],
    "parle": ["parle", "parle g", "parle g biscuits"],
    "good day": ["good day", "goodday"],
    "britannia": ["britannia"],
    "maggi": ["maggi"],
    "haldiram": ["haldiram", "haldirams"],
    "lays": ["lays", "lay s"],
    "aashirvaad": ["aashirvaad", "ashirvaad"],
    "fortune": ["fortune"],
    "dettol": ["dettol"],
    "clinic plus": ["clinic plus"],
    "tata": ["tata", "tata tea"],
    "mother dairy": ["mother dairy"],
    "quaker": ["quaker"],
    "nestle": ["nestle"],
    "nescafe": ["nescafe"],
    "bru": ["bru"],
    "red label": ["red label"],
    "taj mahal": ["taj mahal"],
    "society": ["society tea", "society"],
    "patanjali": ["patanjali"],
    "himalaya": ["himalaya"],
    "colgate": ["colgate"],
    "pepsodent": ["pepsodent"],
    "lifebuoy": ["lifebuoy"],
    "lux": ["lux"],
    "santoor": ["santoor"],
    "head shoulders": ["head shoulders", "head and shoulders"],
    "pantene": ["pantene"],
    "dove": ["dove"],
    "nivea": ["nivea"],
    "vaseline": ["vaseline"],
    "saffola": ["saffola"],
    "dalda": ["dalda"],
    "pillsbury": ["pillsbury"],
    "bikaji": ["bikaji"],
    "bingo": ["bingo"],
    "kurkure": ["kurkure"],
    "uncle chipps": ["uncle chipps"],
    "real": ["real juice", "real"],
    "tropicana": ["tropicana"],
    "coca cola": ["coca cola", "coke"],
    "pepsi": ["pepsi"],
    "sprite": ["sprite"],
    "frooti": ["frooti"],
    "surf excel": ["surf excel"],
    "surf": ["surf"],
    "ariel": ["ariel"],
    "tide": ["tide"],
}

# Unambiguous brand -> product type hints.  Brands that span several product
# types (Amul, Tata, Dettol, Fortune, Nestle, Dove, Real) intentionally do not
# force a type here.
_BRAND_TYPES: Dict[str, Set[str]] = {
    "parle": {"biscuit"},
    "good day": {"biscuit"},
    "britannia": {"biscuit"},
    "maggi": {"noodles"},
    "haldiram": {"namkeen"},
    "lays": {"snack"},
    "aashirvaad": {"flour"},
    "clinic plus": {"shampoo"},
    "quaker": {"oats"},
    "colgate": {"toothpaste"},
    "pepsodent": {"toothpaste"},
    "lifebuoy": {"soap"},
    "lux": {"soap"},
    "santoor": {"soap"},
    "head shoulders": {"shampoo"},
    "pantene": {"shampoo"},
    "saffola": {"oil"},
    "surf excel": {"detergent"},
    "surf": {"detergent"},
    "ariel": {"detergent"},
    "tide": {"detergent"},
    "nescafe": {"coffee"},
    "bru": {"coffee"},
    "red label": {"tea"},
    "taj mahal": {"tea"},
    "society": {"tea"},
}

_TYPE_ALIASES: Dict[str, List[str]] = {
    "milk": ["milk", "doodh", "dudh"],
    "paneer": ["paneer", "cottage cheese"],
    "curd": ["curd", "dahi", "yogurt", "yoghurt"],
    "soap": ["soap", "sabun"],
    "handwash": ["handwash", "hand wash", "hand sanitizer", "sanitizer"],
    "shampoo": ["shampoo", "shampo"],
    "toothpaste": ["toothpaste", "tooth paste"],
    "detergent": ["detergent", "washing powder", "detergent powder"],
    "oil": ["oil", "tel", "cooking oil", "refined oil", "mustard oil", "sunflower oil"],
    "rice": ["rice", "chawal", "basmati rice", "basmati", "pulao rice"],
    "flour": ["atta", "flour", "wheat flour", "maida"],
    "dal": ["dal", "daal", "lentils", "toor dal", "moong dal", "chana dal", "urad dal"],
    "sugar": ["sugar", "cheeni", "shakkar"],
    "tea": ["tea", "chai", "patti", "tea leaves"],
    "biscuit": ["biscuit", "biscuits", "cookie", "cookies"],
    "noodles": ["noodles", "noodle", "ramen", "instant noodles"],
    "bread": ["bread", "pav", "bun", "buns", "milk bread"],
    "snack": ["chips", "crisps", "wafers", "snack", "snacks"],
    "namkeen": ["namkeen", "bhujia", "mixture", "sev"],
    "oats": ["oats", "oat", "daliya"],
    "ghee": ["ghee"],
    "butter": ["butter"],
    "cheese": ["cheese"],
    "egg": ["egg", "eggs", "anda", "ande"],
    "juice": ["juice"],
    "soft drink": ["soft drink", "cold drink", "soda", "cola"],
    "beverage": ["beverage", "beverages"],
    "bakery": ["bakery"],
    "dairy": ["dairy"],
    "staples": ["staples"],
    "instant food": ["instant food"],
    "personal care": ["personal care"],
    "coffee": ["coffee"],
}

_CATEGORY_TYPES: Dict[str, Set[str]] = {
    "Biscuits": {"biscuit"},
    "Instant Food": {"instant food"},
    "Snacks": {"snack"},
    "Bakery": {"bakery"},
    "Dairy": {"dairy"},
    "Staples": {"staples"},
    "Personal Care": {"personal care"},
    "Beverages": {"beverage"},
}

_TYPE_CATEGORY: Dict[str, str] = {
    "milk": "Dairy",
    "paneer": "Dairy",
    "curd": "Dairy",
    "dairy": "Dairy",
    "ghee": "Dairy",
    "butter": "Dairy",
    "cheese": "Dairy",
    "egg": "Dairy",
    "soap": "Personal Care",
    "handwash": "Personal Care",
    "shampoo": "Personal Care",
    "toothpaste": "Personal Care",
    "detergent": "Personal Care",
    "personal care": "Personal Care",
    "biscuit": "Biscuits",
    "noodles": "Instant Food",
    "instant food": "Instant Food",
    "snack": "Snacks",
    "namkeen": "Snacks",
    "bread": "Bakery",
    "bakery": "Bakery",
    "rice": "Staples",
    "flour": "Staples",
    "dal": "Staples",
    "sugar": "Staples",
    "oil": "Staples",
    "oats": "Staples",
    "staples": "Staples",
    "tea": "Beverages",
    "coffee": "Beverages",
    "beverage": "Beverages",
    "juice": "Beverages",
    "soft drink": "Beverages",
}


def _build_alias_entries(aliases: Dict[str, List[str]]) -> List[Tuple[str, str]]:
    entries: List[Tuple[str, str]] = []
    for canonical, values in aliases.items():
        for alias in values:
            cleaned = _clean_text(alias)
            if cleaned:
                entries.append((cleaned, canonical))
    entries.sort(key=lambda item: len(item[0]), reverse=True)
    return entries


_BRAND_ENTRIES = _build_alias_entries(_BRAND_ALIASES)
_TYPE_ENTRIES = _build_alias_entries(_TYPE_ALIASES)


def _extract_aliases(clean_text: str, entries: Sequence[Tuple[str, str]]) -> Set[str]:
    remaining = f" {clean_text} "
    found: Set[str] = set()
    for alias, canonical in entries:
        pattern = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"
        if re.search(pattern, remaining):
            found.add(canonical)
            remaining = re.sub(pattern, " ", remaining)
    return found


def _extract_brands(clean_text: str) -> Set[str]:
    return _extract_aliases(clean_text, _BRAND_ENTRIES)


def _extract_types(clean_text: str, brands: Optional[Set[str]] = None) -> Set[str]:
    types = _extract_aliases(clean_text, _TYPE_ENTRIES)
    for brand in brands or set():
        types |= _BRAND_TYPES.get(brand, set())
    return types


# Variant words that should not be merged together.
_VARIANT_LABELS: List[Tuple[Tuple[str, ...], Tuple[str, ...]]] = [
    (("salted",), ("unsalted",)),
    (("sugar free", "sugarfree"), ("regular",)),
    (("diet",), ("regular",)),
    (("red",), ("green",)),
    (("small",), ("large",)),
    (("spicy",), ("mild",)),
    (("thin",), ("thick",)),
    (("fresh",), ("frozen",)),
]


def _contains_label(clean_text: str, label: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(label) + r"(?![a-z0-9])", clean_text) is not None


def _variant_conflict(clean_a: str, clean_b: str) -> bool:
    for group_a, group_b in _VARIANT_LABELS:
        a_has_a = any(_contains_label(clean_a, label) for label in group_a)
        a_has_b = any(_contains_label(clean_a, label) for label in group_b)
        b_has_a = any(_contains_label(clean_b, label) for label in group_a)
        b_has_b = any(_contains_label(clean_b, label) for label in group_b)
        if (a_has_a and b_has_b) or (a_has_b and b_has_a):
            return True
    return False


def _profile(text: Any) -> Dict[str, Any]:
    clean = _clean_text(text)
    brands = _extract_brands(clean)
    return {
        "clean": clean,
        "sizes": _extract_sizes(text),
        "brands": brands,
        "types": _extract_types(clean, brands),
    }


def _compatible(profile_a: Dict[str, Any], profile_b: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Hard guard against merging/ matching different variants."""
    reasons: List[str] = []
    if profile_a["sizes"] and profile_b["sizes"] and not (profile_a["sizes"] & profile_b["sizes"]):
        reasons.append("size")
    if profile_a["brands"] and profile_b["brands"] and not (profile_a["brands"] & profile_b["brands"]):
        reasons.append("brand")
    if profile_a["types"] and profile_b["types"] and not (profile_a["types"] & profile_b["types"]):
        reasons.append("type")
    if _variant_conflict(profile_a["clean"], profile_b["clean"]):
        reasons.append("variant")
    return len(reasons) == 0, reasons


# ---------------------------------------------------------------- similarity & model
_MODEL = None
_MODEL_ATTEMPTED = False
_MODEL_LOCK = threading.Lock()
_EMBEDDING_LOCK = threading.Lock()
_EMBEDDING_CACHE: Dict[Tuple[str, str], np.ndarray] = {}


def _get_model():
    global _MODEL, _MODEL_ATTEMPTED
    if _MODEL_ATTEMPTED:
        return _MODEL
    with _MODEL_LOCK:
        if _MODEL_ATTEMPTED:
            return _MODEL
        try:
            from sentence_transformers import SentenceTransformer

            kwargs: Dict[str, Any] = {}
            if DEMAND_MODEL_CACHE_DIR:
                kwargs["cache_folder"] = DEMAND_MODEL_CACHE_DIR
            try:
                # Prefer the already cached local model for offline operation.
                _MODEL = SentenceTransformer(
                    DEMAND_MODEL_NAME, local_files_only=True, **kwargs
                )
            except Exception:
                if not DEMAND_ALLOW_MODEL_DOWNLOAD:
                    raise
                _MODEL = SentenceTransformer(DEMAND_MODEL_NAME, **kwargs)
        except Exception as exc:  # pragma: no cover - depends on local model cache
            logger.warning(
                "Demand Intelligence embedding model unavailable (%s); "
                "falling back to local text matching.",
                exc,
            )
            _MODEL = None
        _MODEL_ATTEMPTED = True
    return _MODEL


def _embed_texts(texts: Sequence[str]) -> Optional[np.ndarray]:
    """Returns normalized embeddings or None when the local model is unavailable."""
    if not texts:
        return None
    keys = [_clean_text(text) or str(text).strip().lower() for text in texts]
    model = _get_model()
    if model is None:
        return None

    def _missing_keys() -> List[str]:
        seen: Set[str] = set()
        missing: List[str] = []
        for key in keys:
            cache_key = (DEMAND_MODEL_NAME, key)
            if cache_key not in _EMBEDDING_CACHE and key not in seen:
                missing.append(key)
                seen.add(key)
        return missing

    missing = _missing_keys()
    if missing:
        with _EMBEDDING_LOCK:
            missing = _missing_keys()
            if missing:
                try:
                    vectors = model.encode(
                        missing,
                        normalize_embeddings=True,
                        show_progress_bar=False,
                        batch_size=32,
                    )
                except Exception as exc:  # pragma: no cover
                    logger.warning("Embedding request failed (%s); using lexical fallback.", exc)
                    return None
                for key, vector in zip(missing, vectors):
                    _EMBEDDING_CACHE[(DEMAND_MODEL_NAME, key)] = np.asarray(
                        vector, dtype=np.float32
                    )

    rows = []
    for key in keys:
        vector = _EMBEDDING_CACHE.get((DEMAND_MODEL_NAME, key))
        if vector is None:
            return None
        rows.append(vector)
    return np.vstack(rows)


def _lexical_ratio(clean_a: str, clean_b: str) -> float:
    if not clean_a or not clean_b:
        return 0.0
    if clean_a == clean_b:
        return 1.0
    return difflib.SequenceMatcher(None, clean_a, clean_b).ratio()


def _content_tokens(clean_text: str) -> Set[str]:
    return {token for token in clean_text.split() if token and token not in _STOPWORDS}


def _lexical_match_score(group_clean: str, product_clean: str) -> float:
    ratio = _lexical_ratio(group_clean, product_clean)
    group_tokens = _content_tokens(group_clean)
    product_tokens = _content_tokens(product_clean)
    if group_tokens and product_tokens:
        overlap = len(group_tokens & product_tokens) / len(group_tokens)
        return max(ratio, overlap * 0.95)
    return ratio


def _normalize(vec: np.ndarray) -> Optional[np.ndarray]:
    norm = float(np.linalg.norm(vec))
    if norm <= 0:
        return None
    return vec / norm


# ---------------------------------------------------------------- clustering
def _agglomerative_labels(distance_matrix: np.ndarray, distance_threshold: float) -> np.ndarray:
    from sklearn.cluster import AgglomerativeClustering

    try:
        model = AgglomerativeClustering(
            n_clusters=None,
            metric="precomputed",
            linkage="average",
            distance_threshold=distance_threshold,
        )
    except TypeError:  # pragma: no cover - older scikit-learn
        model = AgglomerativeClustering(
            n_clusters=None,
            affinity="precomputed",
            linkage="average",
            distance_threshold=distance_threshold,
        )
    return model.fit_predict(distance_matrix)


def _split_by_attribute(
    indices: List[int],
    profiles: Sequence[Dict[str, Any]],
    attr_name: str,
) -> List[List[int]]:
    """Splits a cluster only when it contains disjoint variant signatures."""
    non_empty: List[Tuple[int, Set[str]]] = []
    empty: List[int] = []
    for idx in indices:
        value = profiles[idx].get(attr_name) or set()
        if value:
            non_empty.append((idx, set(value)))
        else:
            empty.append(idx)

    if len(non_empty) <= 1:
        return [indices]

    groups: List[Dict[str, Any]] = []
    for idx, value in non_empty:
        placed = False
        for group in groups:
            if group["sig"] & value:
                group["sig"] |= value
                group["members"].append(idx)
                placed = True
                break
        if not placed:
            groups.append({"sig": set(value), "members": [idx]})

    # Merge groups that overlap (bridging values).
    merged = True
    while merged:
        merged = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                if groups[i]["sig"] & groups[j]["sig"]:
                    groups[i]["sig"] |= groups[j]["sig"]
                    groups[i]["members"].extend(groups[j]["members"])
                    groups.pop(j)
                    merged = True
                    break
            if merged:
                break

    if len(groups) <= 1:
        return [indices]

    result = [group["members"] for group in groups]
    if empty:
        result.append(empty)
    return result


def _split_cluster(indices: List[int], profiles: Sequence[Dict[str, Any]]) -> List[List[int]]:
    parts = [indices]
    for attr_name in ("sizes", "brands", "types"):
        next_parts: List[List[int]] = []
        for part in parts:
            next_parts.extend(_split_by_attribute(part, profiles, attr_name))
        parts = next_parts
    return parts


def _cluster_indices(
    texts: Sequence[str],
    embeddings: Optional[np.ndarray],
) -> List[List[int]]:
    n = len(texts)
    if n == 0:
        return []
    if n == 1:
        return [[0]]

    profiles = [_profile(text) for text in texts]
    similarity = np.eye(n, dtype=float)
    for i in range(n):
        for j in range(i + 1, n):
            compatible, _ = _compatible(profiles[i], profiles[j])
            if not compatible:
                similarity[i, j] = similarity[j, i] = 0.0
                continue
            cosine = (
                float(np.dot(embeddings[i], embeddings[j]))
                if embeddings is not None
                else 0.0
            )
            lexical = _lexical_ratio(profiles[i]["clean"], profiles[j]["clean"])
            similarity[i, j] = similarity[j, i] = max(0.0, min(1.0, max(cosine, lexical)))

    distance = np.clip(1.0 - similarity, 0.0, 1.0)
    threshold = max(0.0, min(1.0, 1.0 - DEMAND_GROUP_SIM_THRESHOLD))
    labels = _agglomerative_labels(distance, threshold)

    raw_clusters: Dict[int, List[int]] = {}
    for idx, label in enumerate(labels):
        raw_clusters.setdefault(int(label), []).append(idx)

    clusters: List[List[int]] = []
    for indices in raw_clusters.values():
        clusters.extend(_split_cluster(indices, profiles))
    return clusters


# ---------------------------------------------------------------- matching
def _merge_profiles(profiles: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    if not profiles:
        return {"clean": "", "sizes": set(), "brands": set(), "types": set()}
    merged = {
        "clean": profiles[0]["clean"],
        "sizes": set(),
        "brands": set(),
        "types": set(),
    }
    for profile in profiles:
        merged["sizes"] |= profile["sizes"]
        merged["brands"] |= profile["brands"]
        merged["types"] |= profile["types"]
    return merged


def _friendly_name(raw_text: str) -> str:
    clean = _clean_text(raw_text)
    if not clean:
        return str(raw_text or "").strip()
    cleaned = _LEAD_PHRASE_RE.sub("", clean).strip()
    cleaned = _TRAIL_PHRASE_RE.sub("", cleaned).strip()
    cleaned = _SPACE_RE.sub(" ", cleaned)
    if not cleaned:
        cleaned = clean
    return cleaned[:1].upper() + cleaned[1:]


def _parse_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:26], fmt).date()
        except ValueError:
            continue
    return None


def _category_prices(products: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, float], float]:
    totals: Dict[str, float] = {}
    counts: Dict[str, int] = {}
    total_price = 0.0
    for product in products:
        category = str(product.get("category") or "General")
        try:
            price = float(product.get("selling_price") or 0.0)
        except (TypeError, ValueError):
            price = 0.0
        totals[category] = totals.get(category, 0.0) + price
        counts[category] = counts.get(category, 0) + 1
        total_price += price
    averages = {cat: totals[cat] / counts[cat] for cat in totals if counts[cat]}
    overall = total_price / max(len(products), 1)
    return averages, overall


def _guess_category(profile: Dict[str, Any], known_categories: Iterable[str]) -> str:
    known = {str(c) for c in known_categories}
    for type_name in (
        "milk", "paneer", "curd", "ghee", "butter", "cheese", "egg", "dairy",
        "soap", "handwash", "shampoo", "toothpaste", "detergent", "personal care",
        "biscuit", "noodles", "instant food", "namkeen", "snack",
        "bread", "bakery",
        "rice", "flour", "dal", "sugar", "oil", "oats", "staples",
        "tea", "coffee", "juice", "soft drink", "beverage",
    ):
        if type_name in profile["types"]:
            category = _TYPE_CATEGORY.get(type_name)
            if category and category in known:
                return category
            if category and not known:
                return category
    for category in known_categories:
        if category.lower() in profile["clean"]:
            return category
    return "General"


def _build_product_profiles(
    products: Sequence[Dict[str, Any]],
    live_stocks: Dict[str, int],
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, np.ndarray]]]:
    product_embeddings: Optional[np.ndarray] = None
    embedding_texts = [
        f"{product.get('name', '')} {product.get('category', '')}".strip()
        for product in products
    ]
    if embedding_texts:
        product_embeddings = _embed_texts(embedding_texts)

    profiles: List[Dict[str, Any]] = []
    for idx, product in enumerate(products):
        name = str(product.get("name") or "")
        category = str(product.get("category") or "General")
        profile = _profile(name)
        profile["types"] |= _CATEGORY_TYPES.get(category, set())
        product_id = str(product.get("product_id") or "")
        profiles.append({
            "product": product,
            "name": name,
            "clean": _clean_text(name),
            "profile": profile,
            "embedding": product_embeddings[idx] if product_embeddings is not None else None,
            "stock": int(live_stocks.get(product_id, product.get("stock") or 0) or 0),
        })
    return profiles, None


def _score_product_match(
    group_profile: Dict[str, Any],
    group_cleans: Sequence[str],
    group_embedding: Optional[np.ndarray],
    product_info: Dict[str, Any],
) -> Dict[str, Any]:
    product_profile = product_info["profile"]
    compatible, conflicts = _compatible(group_profile, product_profile)

    cosine = 0.0
    if group_embedding is not None and product_info["embedding"] is not None:
        cosine = float(np.dot(group_embedding, product_info["embedding"]))

    lexical = 0.0
    for clean in group_cleans:
        lexical = max(lexical, _lexical_match_score(clean, product_info["clean"]))

    brand_match = bool(group_profile["brands"] & product_profile["brands"])
    type_match = bool(group_profile["types"] & product_profile["types"])
    size_match = bool(group_profile["sizes"] & product_profile["sizes"])

    clamped_cos = max(0.0, min(1.0, cosine))
    score = max(clamped_cos, lexical)
    if brand_match and type_match:
        score = max(score, 0.96 + 0.04 * clamped_cos)
    elif brand_match:
        score = max(score, 0.72 + 0.18 * clamped_cos)
    elif type_match:
        score = max(score, 0.82 + 0.14 * clamped_cos)
    if size_match and (brand_match or type_match):
        score = max(score, 0.98)
    elif size_match and score >= 0.5:
        score = min(1.0, score + 0.05)

    return {
        "product_info": product_info,
        "score": round(max(0.0, min(1.0, score)), 4),
        "cosine": round(cosine, 4),
        "lexical": round(lexical, 4),
        "compatible": compatible,
        "conflicts": conflicts,
        "brand_match": brand_match,
        "type_match": type_match,
        "size_match": size_match,
    }


def _describe_conflict(conflicts: Sequence[str]) -> str:
    if "size" in conflicts:
        return "this size/variant is not carried"
    if "brand" in conflicts:
        return "a different brand is carried"
    if "type" in conflicts:
        return "the catalogue has a different product type"
    if "variant" in conflicts:
        return "a different variant is carried"
    return "it differs from the catalogue item"


def _status_from_stock(stock: int) -> str:
    return STATUS_OUT if stock <= 0 else STATUS_IN


def _note_for_group(
    status: str,
    product_name: Optional[str],
    stock: Optional[int],
    closest: Optional[Dict[str, Any]],
    manual_override: bool,
) -> str:
    if status == STATUS_MISSING:
        if manual_override:
            return "Marked as not in your catalogue by you."
        if closest:
            reason = _describe_conflict(closest.get("conflicts") or [])
            return f"Not carried in your catalogue ({reason}). Closest item: {closest['name']}."
        return "Not in your catalogue yet."
    if status == STATUS_OUT:
        if manual_override:
            return f"Matched to {product_name} by you — currently out of stock (0 on shelf)."
        return f"In your catalogue but out of stock (0 on shelf). Matched item: {product_name}."
    if manual_override:
        return f"Matched to {product_name} by you — in stock ({stock} units on shelf)."
    return f"In your catalogue and in stock ({stock} units on shelf). Matched item: {product_name}."


def _build_group_objects(
    requests: Sequence[Dict[str, Any]],
    clusters: Sequence[Sequence[int]],
    embeddings: Optional[np.ndarray],
    products: Sequence[Dict[str, Any]],
    live_stocks: Dict[str, int],
    overrides: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    profiles = [_profile(r.get("raw_text", "")) for r in requests]
    product_infos, _ = _build_product_profiles(products, live_stocks)
    cat_averages, overall_avg = _category_prices(products)
    known_categories = list(cat_averages.keys())
    product_by_id = {
        str(info["product"].get("product_id")): info for info in product_infos
    }

    groups: List[Dict[str, Any]] = []
    for cluster in clusters:
        member_indices = sorted(cluster, key=lambda i: int(requests[i].get("id") or i))
        member_requests = [requests[i] for i in member_indices]
        if not member_requests:
            continue
        oldest = member_requests[0]
        canonical_norm = _clean_text(oldest.get("normalized_text") or oldest.get("raw_text"))
        group_key = hashlib.sha1(canonical_norm.encode("utf-8")).hexdigest()[:16]
        name = _friendly_name(oldest.get("raw_text", ""))

        member_profiles = [profiles[i] for i in member_indices]
        group_profile = _merge_profiles(member_profiles)
        group_cleans = [profile["clean"] for profile in member_profiles if profile["clean"]]
        group_embedding = None
        if embeddings is not None:
            vectors = [embeddings[i] for i in member_indices]
            if vectors:
                group_embedding = _normalize(np.mean(np.vstack(vectors), axis=0))

        request_count = len(member_requests)
        total_qty = sum(int(r.get("qty") or 1) for r in member_requests)

        scores = [
            _score_product_match(group_profile, group_cleans, group_embedding, info)
            for info in product_infos
        ]
        compatible_matches = sorted(
            [s for s in scores if s["compatible"]],
            key=lambda s: s["score"],
            reverse=True,
        )
        incompatible_matches = sorted(
            [s for s in scores if not s["compatible"]],
            key=lambda s: s["score"],
            reverse=True,
        )

        override = overrides.get(group_key) or {}
        override_type = str(override.get("override_type") or "").strip().lower()
        override_product_id = str(override.get("product_id") or "").strip()
        manual_override = False
        forced_product: Optional[Dict[str, Any]] = None

        if override_type == "missing":
            manual_override = True
        elif override_type == "match" and override_product_id in product_by_id:
            manual_override = True
            forced_product = product_by_id[override_product_id]

        matched_info: Optional[Dict[str, Any]] = None
        best_match = compatible_matches[0] if compatible_matches else None
        second_match = compatible_matches[1] if len(compatible_matches) > 1 else None
        best_incompatible = incompatible_matches[0] if incompatible_matches else None
        closest: Optional[Dict[str, Any]] = None
        needs_review = False
        confidence = "none"

        if manual_override and override_type == "match" and forced_product is not None:
            matched_info = forced_product
            confidence = "manual"
            needs_review = False
        elif manual_override and override_type == "missing":
            matched_info = None
            confidence = "manual"
            needs_review = False
        else:
            if best_match and best_match["score"] >= DEMAND_MATCH_THRESHOLD:
                matched_info = best_match["product_info"]
                margin = (
                    best_match["score"] - second_match["score"]
                    if second_match is not None
                    else best_match["score"]
                )
                strong = (
                    (best_match["brand_match"] and best_match["type_match"])
                    or best_match["lexical"] >= 0.93
                    or best_match["cosine"] >= 0.85
                )
                if best_match["score"] >= 0.90 and strong and margin >= 0.04:
                    confidence = "high"
                elif best_match["score"] >= 0.82 and margin >= 0.02:
                    confidence = "medium"
                else:
                    confidence = "low"
                needs_review = confidence != "high" or margin < 0.04
            else:
                nearest = None
                if best_match and best_match["score"] >= DEMAND_MATCH_THRESHOLD - 0.12:
                    nearest = best_match
                    needs_review = True
                elif (
                    best_incompatible
                    and best_incompatible["score"] >= DEMAND_MATCH_THRESHOLD
                ):
                    needs_review = True
                if nearest is not None:
                    product = nearest["product_info"]["product"]
                    closest = {
                        "product_id": str(product.get("product_id")),
                        "name": str(product.get("name")),
                        "score": nearest["score"],
                        "conflicts": [],
                    }
                elif best_incompatible is not None and best_incompatible["score"] >= DEMAND_MATCH_THRESHOLD - 0.05:
                    product = best_incompatible["product_info"]["product"]
                    closest = {
                        "product_id": str(product.get("product_id")),
                        "name": str(product.get("name")),
                        "score": best_incompatible["score"],
                        "conflicts": list(best_incompatible["conflicts"]),
                    }

        if matched_info is not None:
            product = matched_info["product"]
            product_id = str(product.get("product_id"))
            product_name = str(product.get("name"))
            stock = int(matched_info["stock"])
            status = _status_from_stock(stock)
            category = str(product.get("category") or "General")
            selling_price = float(product.get("selling_price") or 0.0)
            estimated_price = selling_price
            estimated_lost_sales = (
                round(total_qty * selling_price, 2) if status == STATUS_OUT else 0.0
            )
            similarity = (
                None
                if manual_override
                else round(best_match["score"], 3) if best_match else None
            )
            closest = None
            fields_product = {
                "product_id": product_id,
                "matched_product": product_name,
                "stock": stock,
                "selling_price": round(selling_price, 2),
                "estimated_price": round(estimated_price, 2),
            }
        else:
            status = STATUS_MISSING
            product_id = None
            product_name = None
            stock = None
            category = _guess_category(group_profile, known_categories)
            estimated_price = round(cat_averages.get(category, overall_avg), 2)
            selling_price = None
            estimated_lost_sales = round(total_qty * estimated_price, 2)
            similarity = (
                None
                if manual_override
                else round(best_match["score"], 3) if best_match else None
            )
            fields_product = {
                "product_id": None,
                "matched_product": None,
                "stock": None,
                "selling_price": None,
                "estimated_price": estimated_price,
            }

        note = _note_for_group(
            status=status,
            product_name=product_name,
            stock=stock,
            closest=closest,
            manual_override=manual_override,
        )

        request_payloads = [
            {
                "id": r.get("id"),
                "raw_text": r.get("raw_text"),
                "normalized_text": r.get("normalized_text"),
                "qty": int(r.get("qty") or 1),
                "created_at": (
                    r.get("created_at").isoformat()
                    if isinstance(r.get("created_at"), (datetime, date))
                    else r.get("created_at")
                ),
            }
            for r in member_requests
        ]
        variants = Counter(
            str(r.get("raw_text") or "").strip() for r in member_requests if r.get("raw_text")
        )
        variant_list = [
            {"text": text, "count": count}
            for text, count in variants.most_common(5)
        ]

        group = {
            "group_key": group_key,
            "name": name,
            "request_count": request_count,
            "total_qty": total_qty,
            "count": total_qty,
            "status": status,
            "status_label": STATUS_LABELS.get(status, status),
            "category": category,
            "similarity": similarity,
            "confidence": confidence,
            "needs_review": bool(needs_review),
            "manual_override": manual_override,
            "note": note,
            "estimated_lost_sales": estimated_lost_sales,
            "estimated_price": fields_product["estimated_price"],
            "requests": request_payloads,
            "variants": variant_list,
            "closest_match": closest,
            **fields_product,
        }
        groups.append(group)

    groups.sort(
        key=lambda g: (
            0 if g["status"] in (STATUS_MISSING, STATUS_OUT) else 1,
            -int(g["request_count"]),
            -int(g["total_qty"]),
            -float(g["estimated_lost_sales"]),
            str(g["name"]).lower(),
        )
    )
    return groups


# ---------------------------------------------------------------- recommendations & trend
def _build_recommendations(groups: Sequence[Dict[str, Any]]) -> List[str]:
    recommendations: List[str] = []
    actionable = [g for g in groups if g["status"] in (STATUS_MISSING, STATUS_OUT)]
    if not groups:
        return [
            "No customer requests logged yet. Start logging requests in Unmet Demand "
            "to see what to stock next."
        ]

    for group in actionable[:5]:
        asks = int(group["request_count"])
        units = int(group["total_qty"])
        times_label = "time" if asks == 1 else "times"
        if group["status"] == STATUS_MISSING:
            item_name = group["name"]
            recommendations.append(
                f"Consider adding {item_name} to your catalogue — asked {asks} {times_label} "
                f"({units} units requested)."
            )
        else:
            product_name = group.get("matched_product") or group["name"]
            recommendations.append(
                f"Restock {product_name} — asked {asks} {times_label} while out of stock "
                f"({units} units requested)."
            )

    if not recommendations:
        recommendations.append(
            "All requested items are currently in stock. Keep them available during peak hours."
        )
    return recommendations


def _build_trend(requests: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not requests:
        return []
    today = datetime.now(timezone.utc).date()
    dated: List[Tuple[date, int]] = []
    for request in requests:
        req_date = _parse_date(request.get("created_at"))
        if req_date is not None:
            dated.append((req_date, int(request.get("qty") or 1)))
    if not dated:
        return []

    max_date = max(d for d, _ in dated)
    end_date = today if max_date >= today - timedelta(days=DEMAND_TREND_DAYS - 1) else max_date
    start_date = end_date - timedelta(days=DEMAND_TREND_DAYS - 1)

    counts: Dict[date, int] = {}
    quantities: Dict[date, int] = {}
    for req_date, qty in dated:
        if start_date <= req_date <= end_date:
            counts[req_date] = counts.get(req_date, 0) + 1
            quantities[req_date] = quantities.get(req_date, 0) + qty

    series: List[Dict[str, Any]] = []
    cursor = start_date
    while cursor <= end_date:
        series.append({
            "date": cursor.isoformat(),
            "label": cursor.strftime("%d %b"),
            "count": counts.get(cursor, 0),
            "qty": quantities.get(cursor, 0),
        })
        cursor += timedelta(days=1)
    return series


def _catalog_payload(
    products: Sequence[Dict[str, Any]],
    live_stocks: Dict[str, int],
) -> List[Dict[str, Any]]:
    catalog = []
    for product in products:
        product_id = str(product.get("product_id") or "")
        catalog.append({
            "product_id": product_id,
            "name": str(product.get("name") or ""),
            "category": str(product.get("category") or "General"),
            "stock": int(live_stocks.get(product_id, product.get("stock") or 0) or 0),
            "selling_price": float(product.get("selling_price") or 0.0),
        })
    catalog.sort(key=lambda item: item["name"].lower())
    return catalog


# ---------------------------------------------------------------- public API
def invalidate_demand_cache() -> None:
    """Hook called when new requests/overrides arrive.

    The analysis is recomputed from the database on every request, so there is
    no stale aggregate cache to clear.  Embeddings remain cached because they
    are deterministic per text.
    """
    return None


def get_demand_intelligence() -> Dict[str, Any]:
    """Builds the complete business-friendly demand intelligence payload."""
    from db import (
        get_all_products,
        get_demand_overrides,
        get_live_stock,
        get_unmet_requests,
    )

    raw_requests = list(get_unmet_requests() or [])
    products = list(get_all_products() or [])
    live_stocks = dict(get_live_stock() or {})
    overrides = dict(get_demand_overrides() or {})
    catalog_products = _catalog_payload(products, live_stocks)
    generated_at = datetime.now(timezone.utc).isoformat()

    if not raw_requests:
        return {
            "total_requests": 0,
            "total_quantity": 0,
            "total_groups": 0,
            "missing_groups": 0,
            "out_of_stock_groups": 0,
            "in_stock_groups": 0,
            "missing_requests": 0,
            "out_of_stock_requests": 0,
            "in_stock_requests": 0,
            "estimated_lost_sales_total": 0.0,
            "most_requested": [],
            "demand_trend": [],
            "groups": [],
            "opportunities": [],
            "recommendations": _build_recommendations([]),
            "catalog_products": catalog_products,
            "generated_at": generated_at,
            "has_data": False,
        }

    requests = sorted(raw_requests, key=lambda r: int(r.get("id") or 0))
    texts = [str(r.get("raw_text") or "") for r in requests]
    embeddings = _embed_texts(texts)
    clusters = _cluster_indices(texts, embeddings)
    groups = _build_group_objects(
        requests=requests,
        clusters=clusters,
        embeddings=embeddings,
        products=products,
        live_stocks=live_stocks,
        overrides=overrides,
    )

    missing_groups = [g for g in groups if g["status"] == STATUS_MISSING]
    out_groups = [g for g in groups if g["status"] == STATUS_OUT]
    in_groups = [g for g in groups if g["status"] == STATUS_IN]
    opportunities = [g for g in groups if g["status"] in (STATUS_MISSING, STATUS_OUT)]

    most_requested_groups = sorted(
        groups,
        key=lambda g: (-int(g["request_count"]), -int(g["total_qty"]), str(g["name"]).lower()),
    )[:8]
    most_requested = [
        {
            "group_key": g["group_key"],
            "name": g["name"],
            "request_count": g["request_count"],
            "total_qty": g["total_qty"],
            "status": g["status"],
            "status_label": g["status_label"],
        }
        for g in most_requested_groups
    ]

    return {
        "total_requests": len(requests),
        "total_quantity": sum(int(r.get("qty") or 1) for r in requests),
        "total_groups": len(groups),
        "missing_groups": len(missing_groups),
        "out_of_stock_groups": len(out_groups),
        "in_stock_groups": len(in_groups),
        "missing_requests": sum(int(g["request_count"]) for g in missing_groups),
        "out_of_stock_requests": sum(int(g["request_count"]) for g in out_groups),
        "in_stock_requests": sum(int(g["request_count"]) for g in in_groups),
        "estimated_lost_sales_total": round(
            sum(float(g["estimated_lost_sales"]) for g in groups), 2
        ),
        "most_requested": most_requested,
        "demand_trend": _build_trend(requests),
        "groups": groups,
        "opportunities": opportunities,
        "recommendations": _build_recommendations(groups),
        "catalog_products": catalog_products,
        "generated_at": generated_at,
        "has_data": True,
    }
