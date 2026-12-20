"""Rank verified catalog metadata by IDF-weighted term overlap + lexical embeddings (#102).

Topical relevance to the node decides the order; the seven-criteria score only decides
whether a source may be shown. ``CatalogIndex`` prepares the catalog once per catalog
version (title terms, stacked vectors, subject and audience masks), so each node costs
array operations over its pool plus MMR over at most ``CANDIDATES`` sources, not Python
work per (node, source) pair.
"""

import hashlib
from collections import Counter
from functools import lru_cache
from threading import Lock

import numpy as np

from app.catalog.proficiency import (
    classify_proficiency_heuristic,
    proficiency_fit,
    target_proficiency_from_learner,
)
from app.catalog.taxonomy import alias_subject_names, encode, normalize
from app.retrieval.bm25 import _PositiveIdfBM25
from app.vetting.policy import DomainTier
from app.vetting.score import THRESHOLD, authority, total

NODE_KEYS = ("title", "language", "level")
ALLOWED_LANGUAGES = frozenset({"en", "vi"})
OTHER_LANGUAGE = 0.9  # ranking multiplier for an allowed non-preferred language (#558)
MIN_COVERAGE = 0.25  # term weight a title must share with the node, of either side's total
MIN_SIMILARITY = 0.3  # a title below that coverage must be this close in meaning
CANDIDATES = 25  # MMR reranks the most topical eligible sources, not the whole pool
MEMO_SIZE = 4096  # entries per memo an index keeps (terms, subjects, pools, matches)
REASON = "Matches the stage topic, level, and language; verified source."
# English and (diacritic-free) Vietnamese function words, as ``normalize`` leaves them.
FUNCTION_WORDS = frozenset({
    "a", "an", "and", "or", "of", "the", "in", "on", "to", "for", "with", "by", "at",
    "from", "into", "via", "vs", "as", "is", "are", "its",
    "va", "cua", "cac", "trong", "cho", "voi", "la", "mot", "nhung", "duoc", "ve",
})


def stem(word):
    """Harman's S-stemmer, so "Transactions" matches "Transaction" and "Queries" "Query"."""
    if word.endswith("ies") and not word.endswith(("eies", "aies")):
        return word[:-3] + "y"
    if word.endswith("es") and not word.endswith(("aes", "ees", "oes")):
        return word[:-1]
    if word.endswith("s") and not word.endswith(("us", "ss")):
        return word[:-1]
    return word


@lru_cache(maxsize=16384)
def _title(text):
    """(normalized text, stemmed content terms, lexical vector); titles recur across requests.

    Function words are not terms: in a small pool BM25 gives "and" a positive IDF, and
    a title sharing only "and" with the node then looked fully on topic.
    """
    words = normalize(text)
    vector = np.asarray(encode(text))
    vector.setflags(write=False)  # shared by every caller of the cache
    return words, tuple(stem(w) for w in words.split() if w not in FUNCTION_WORDS), vector


def match_sources(node, resources, *, limit=5):
    """Rank ``verified_resources`` rows for one node context (``node_sources`` builds it).

    The node must carry ``NODE_KEYS``; a missing language or level fails loudly
    rather than defaulting, which would rank sources for the wrong audience.
    Matching several nodes against one catalog: build a ``CatalogIndex`` once.
    """
    return CatalogIndex(resources).match(node, limit=limit)


def _digest(array):
    """A short key for an array: a pool or a vector can be kilobytes long."""
    return hashlib.blake2b(array.tobytes(), digest_size=16).digest()


class _Memo:
    """Values derived from an index, bounded and safe to share between threads.

    An index lives until the catalog changes, so its memos must not grow with every
    query term or pool a request brings. Shared arrays are read-only.
    """

    def __init__(self, size=MEMO_SIZE):
        self._items, self._size, self._lock = {}, size, Lock()

    def get(self, key, compute):
        with self._lock:
            if key in self._items:
                return self._items[key]
        value = compute()
        if isinstance(value, np.ndarray):
            value.setflags(write=False)
        with self._lock:
            self._items[key] = value
            while len(self._items) > self._size:
                del self._items[next(iter(self._items))]  # the oldest
        return value


class CatalogIndex:
    """Verified catalog rows prepared once for every node matched against them."""

    def __init__(self, resources):
        self.rows = [r for r in resources if r.get("verification_status") == "verified"]
        self.position = {r["id"]: i for i, r in enumerate(self.rows)}
        self.titles = [_title(r["title"]) for r in self.rows]
        self.proficiencies = [
            r.get("proficiency_level")
            or classify_proficiency_heuristic(
                r.get("title", ""), url=r.get("url", ""), fmt=r.get("format", "")
            )
            for r in self.rows
        ]
        self.terms = [frozenset(terms) for _, terms, _ in self.titles]
        self.lexical = (
            np.stack([vector for _, _, vector in self.titles])
            if self.rows
            else np.zeros((0, 0))
        )
        self._audiences, self._subjects, self._models = _Memo(), _Memo(), _Memo()
        self._terms, self._bm25, self._weights = _Memo(), _Memo(), _Memo()
        self._matches = _Memo()

    def match(self, node, *, limit=5, exclude=()):
        """Up to ``limit`` sources for ``node``; ids in ``exclude`` are never chosen.

        Ranking costs the size of the node's pool, so the result is remembered under
        everything it depends on: a node asked for again costs nothing per catalog row.
        """
        missing = [key for key in NODE_KEYS if not node.get(key)]
        if missing:
            raise ValueError(f"node context is missing {', '.join(missing)}")
        subjects = frozenset(node.get("subjects", []))
        excluded = frozenset(i for i in exclude if i in self.position)
        target_level = target_proficiency_from_learner(
            mastery=node.get("mastery"),
            test_score=node.get("best_test_score"),
            explicit_level=node.get("target_proficiency"),
        )
        vector = node.get("vector")
        key = (node["language"], node["level"], subjects, excluded, node["title"],
               target_level, tuple(node.get("textbooks", [])), limit,
               None if vector is None else (node.get("vector_model"),
                                            _digest(np.asarray(vector))))
        ranked = self._matches.get(
            key, lambda: self._rank(node, subjects, excluded, limit, target_level)
        )
        return [{**r, "breakdown": dict(r["breakdown"])} for r in ranked]

    def _rank(self, node, subjects, excluded, limit, target_level=None):
        mask = self._audience(node["language"], node["level"]) & self._any_subject(subjects)
        for identifier in excluded:
            mask[self.position[identifier]] = False
        pool = np.flatnonzero(mask)
        if not len(pool):
            return ()
        eligible_indices, lexical, similarity, vector_of = self._resolve_query(
            node, pool, subjects
        )
        if not len(eligible_indices):
            return ()
        topical = (lexical + similarity) / 2
        eligible_pool = pool[eligible_indices]
        textbook = self._textbook(node, eligible_pool)
        fits = np.array(
            [
                proficiency_fit(self.proficiencies[idx], target_level)
                for idx in eligible_pool
            ],
            dtype=float,
        )
        preferred_lang = node["language"]
        is_preferred_lang = np.array(
            [self.rows[idx].get("lang") == preferred_lang for idx in eligible_pool],
            dtype=bool,
        )
        lang_fits = np.where(is_preferred_lang, 1.0, OTHER_LANGUAGE)
        # Textbooks first; for K-12 prefer the primary language (vi) ahead of fallback
        # language while still filling gaps when vi sources are insufficient (#558).
        weighted_topic = topical[eligible_indices] * lang_fits
        is_k12 = node["level"] in {"k12", "high_school"}
        sort_keys = (
            (-(weighted_topic + 0.2 * fits), -is_preferred_lang.astype(int), -textbook.astype(int))
            if is_k12
            else (-(weighted_topic + 0.2 * fits), -textbook.astype(int))
        )
        ranked = []
        for pos in np.lexsort(sort_keys):
            at = eligible_indices[pos]
            row_idx = eligible_pool[pos]
            resource = self.rows[row_idx]
            resource_level = self.proficiencies[row_idx]
            fit = float(fits[pos])
            lang_fit = float(lang_fits[pos])
            overlap = _overlap(subjects, resource["subjects"])
            breakdown = {
                "relevance": min(
                    1.0, 0.6 * overlap + 0.2 * float(lexical[at]) + 0.2 * float(similarity[at])
                ),
                "authority": authority(DomainTier(resource.get("tier", 3))),
                "level_fit": fit,
                "pedagogy": 0.5,
                "freshness": 0.5,
                "accessibility": 1.0 if resource.get("is_free") else 0.0,
                "community": 0.5,
            }
            score = total(breakdown)
            if score < THRESHOLD:
                continue
            ranked.append(
                {
                    **resource,
                    "proficiency_level": resource.get("proficiency_level") or resource_level,
                    "score": score,
                    "breakdown": breakdown,
                    "reason": REASON,
                    "textbook": bool(textbook[pos]),
                    "_topic": float(topical[at]) * lang_fit,
                    "_preferred_lang": bool(is_preferred_lang[pos]),
                    "_level_fit": fit,
                    "_is_free": resource.get("is_free") is not False,
                    "_vector": vector_of(at),
                }
            )
            if len(ranked) == CANDIDATES:
                break
        return tuple(
            {k: v for k, v in r.items() if not k.startswith("_")}
            for r in _diversify(
                ranked,
                limit,
                target_level=target_level,
                prefer_language=is_k12,
            )
        )

    def _score_query(self, node, pool, query):
        """Compute lexical coverage, similarity, and topical eligibility for ``query``.

        Eligibility is gated strictly on MIN_COVERAGE / MIN_SIMILARITY before
        proficiency_fit influences ordering, so level fit never promotes off-topic hits.
        """
        _, query_terms, query_vector = _title(query)
        lexical = self._coverage(pool, query_terms)
        similarity, vector_of = self._similarity(node, pool, query_vector)
        eligible_mask = (lexical >= MIN_COVERAGE) | (similarity >= MIN_SIMILARITY)
        return np.flatnonzero(eligible_mask), lexical, similarity, vector_of

    def _resolve_query(self, node, pool, subjects):
        """Score ``pool`` against the node title, falling back lazily to subject names.

        The node's own title is the primary query: outcomes describe the whole course, so
        adding them made every source look relevant to every node. Only when a title names
        a tagged subject solely by alias and matches nothing do we retry with that
        subject's canonical name ("Orientation" -> "Problem framing", #526).
        """
        result = self._score_query(node, pool, node["title"])
        if len(result[0]):
            return result
        fallbacks = alias_subject_names(node["title"], subjects, node["language"])
        if not fallbacks:
            return result
        # node["vector"] encodes the alias title, not the fallback subject name.
        fallback_node = {
            k: v for k, v in node.items() if k not in ("vector", "vector_model")
        }
        for fallback in fallbacks:
            candidate = self._score_query(fallback_node, pool, fallback)
            if len(candidate[0]):
                return candidate
        return result

    def _audience(self, language, level):
        allowed = ALLOWED_LANGUAGES if language in ALLOWED_LANGUAGES else frozenset({language})
        return self._audiences.get((allowed, level), lambda: np.array(
            [r.get("lang") in allowed and r.get("level") == level for r in self.rows],
            dtype=bool,
        )).copy()

    def _any_subject(self, subjects):
        mask = np.zeros(len(self.rows), dtype=bool)
        for subject in subjects:
            mask |= self._subjects.get(subject, lambda subject=subject: np.array(
                [subject in r.get("subjects", ()) for r in self.rows], dtype=bool
            ))
        return mask

    def _coverage(self, pool, terms):
        """IDF-weighted term overlap of each pooled title with the node, in [0, 1].

        Absolute, unlike BM25 divided by the pool's best score: there, a title sharing
        one word out of seven with the node scored 1.0 whenever nothing matched better.
        The larger of the two sides counts, so a short exact title ("Functional
        requirement") still matches a long syllabus node that names it among others.
        """
        model, title_weights = self._pool_weights(pool)
        # The pool says nothing about how rare a term no title has is: average weight.
        weights = {term: model.idf.get(term, model.average_idf) for term in terms}
        shared = np.zeros(len(pool))
        for term, weight in weights.items():
            shared += weight * self._term(term)[pool]
        of_node = shared / max(sum(weights.values()), 1e-9)
        of_title = shared / np.maximum(title_weights, 1e-9)
        return np.maximum(of_node, of_title)

    def _pool_weights(self, pool):
        """The pool's BM25 model and each pooled title's total term weight."""
        model = self._pool_bm25(pool)
        return model, self._weights.get(_digest(pool), lambda: np.array(
            [sum(model.idf.get(t, 0.0) for t in self.terms[i]) for i in pool]
        ))

    def _term(self, term):
        """Which rows' titles contain ``term``; shared by every node that uses it."""
        return self._terms.get(term, lambda: np.array(
            [term in terms for terms in self.terms], dtype=bool
        ))

    def _pool_bm25(self, pool):
        """Positive IDF over the pool's titles, shared by the nodes with the same pool.

        Okapi's IDF drops to zero or below in the few-title pools the subject filter
        leaves, where a term in every title would then weigh nothing.
        """
        return self._bm25.get(_digest(pool), lambda: _PositiveIdfBM25(
            [self.titles[i][1] or ("_",) for i in pool]
        ))

    def _similarity(self, node, pool, query_vector):
        """Similarity of each pooled source to the node, and the vector it was taken from.

        A source embedded by the node's model compares semantically; any other source
        compares by the lexical vectors of the two titles.
        """
        lexical = self.lexical[pool]
        similarity = lexical @ query_vector
        semantic, matrix = np.zeros(len(pool), dtype=bool), None
        model = node.get("vector_model") if node.get("vector") is not None else None
        if model is not None:
            has, matrix = self._model(model)
            node_vector = np.asarray(node["vector"])
            if node_vector.shape[0] == matrix.shape[1]:
                semantic = has[pool]
                similarity[semantic] = matrix[pool[semantic]] @ node_vector

        def vector_of(at):
            return matrix[pool[at]] if semantic[at] else lexical[at]

        return np.maximum(similarity, 0), vector_of

    def _model(self, model):
        """(rows embedded by ``model``, their vectors stacked; zeros elsewhere)."""
        return self._models.get(model, lambda: self._stack(model))

    def _stack(self, model):
        found = {
            i: np.asarray(r["vector"])
            for i, r in enumerate(self.rows)
            if r.get("vector") is not None and r.get("vector_model") == model
        }
        size = Counter(v.shape[0] for v in found.values()).most_common(1)
        width = size[0][0] if size else 0
        has = np.zeros(len(self.rows), dtype=bool)
        matrix = np.zeros((len(self.rows), width))
        for i, vector in found.items():
            if vector.shape[0] == width:
                has[i], matrix[i] = True, vector
        has.setflags(write=False)
        matrix.setflags(write=False)
        return has, matrix

    def _textbook(self, node, pool):
        textbooks = [normalize(title) for title in node.get("textbooks", [])]
        if not textbooks:
            return np.zeros(len(pool), dtype=bool)
        return np.array(
            [
                bool(words) and any(words in title for title in textbooks)
                for words, _, _ in (self.titles[i] for i in pool)
            ],
            dtype=bool,
        )


def _overlap(node_subjects, source_subjects):
    """How fully a source and a node share subjects, from whichever side is narrower.

    A weekly node names several concepts (#94): a source that teaches one of them is
    wholly on topic, though it covers only part of the node.
    """
    shared = len(node_subjects.intersection(source_subjects))
    return shared / max(1, min(len(node_subjects), len(source_subjects)))


def _similar(left, right):
    return float(left @ right) if left.shape == right.shape else 0.0


def _diversify(ranked, limit, *, target_level=None, prefer_language=False):
    """MMR: relevance to the node minus redundancy with what is chosen, two per domain."""
    chosen, per_domain, formats = [], Counter(), set()
    # Each candidate's highest similarity to a chosen source; only a new pick can raise
    # it, so one pick costs one product per candidate instead of one per chosen source.
    redundancy = dict.fromkeys(range(len(ranked)), 0.0)

    def mmr(index):
        resource = ranked[index]
        fmt = resource.get("format") or ""
        diversity = 0.05 if fmt and fmt not in formats else 0
        level_boost = (
            0.25 * (resource.get("_level_fit", 1.0) - 1.0)
            if target_level is not None
            else 0.0
        )
        oer_boost = 0.03 if resource.get("_is_free", True) else 0.0
        # MMR's relevance term combines topic similarity, diversity, proficiency fit, and free OER.
        return (
            bool(resource.get("textbook")),
            bool(resource.get("_preferred_lang", True)) if prefer_language else True,
            0.7 * resource["_topic"]
            - 0.3 * redundancy[index]
            + diversity
            + level_boost
            + oer_boost,
            resource["id"],
        )

    while redundancy and len(chosen) < limit:
        allowed = [i for i in redundancy if per_domain[ranked[i].get("domain") or ""] < 2]
        if not allowed:
            break
        pick = max(allowed, key=mmr)
        del redundancy[pick]
        best = ranked[pick]
        chosen.append(best)
        per_domain[best.get("domain") or ""] += 1
        if best.get("format"):
            formats.add(best["format"])
        for i in redundancy:
            redundancy[i] = max(redundancy[i], _similar(ranked[i]["_vector"], best["_vector"]))
    return chosen
