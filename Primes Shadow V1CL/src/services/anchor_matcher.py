"""Anchor matcher — §8.

Two-phase matching: string containment first (cheap), then semantic
similarity via nomic-embed-text (only for misses). Gated by §7 function
classification and per-anchor match policy.

Tier 1: auto tentative activation.
Tier 2: surface candidates to user.
Tier 3: no activation — log only.
"""
from __future__ import annotations
import re
from typing import Optional
from pydantic import BaseModel, Field

from ..models.schemas import Anchor, MessageClassification
from ..models.enums import MatchTier, MessageFunction
from .corpus import CorpusStore
from . import ollama
from .event_log import EventLog

_event_log = EventLog()


class AnchorMatch(BaseModel):
    anchor_id: str
    tier: MatchTier
    confidence: float
    matched_phrase: str
    match_method: str  # "exact" | "partial" | "semantic"


class AnchorMatchResult(BaseModel):
    auto_activate: list[AnchorMatch] = Field(default_factory=list)
    candidates: list[AnchorMatch] = Field(default_factory=list)
    weak: list[AnchorMatch] = Field(default_factory=list)


class AnchorMatcher:

    def __init__(self, corpus: CorpusStore):
        self.corpus = corpus
        # Cached embeddings: anchor_id -> list of (phrase, embedding)
        self._embed_cache: dict[str, list[tuple[str, list[float]]]] = {}

    async def warm_cache(self) -> None:
        """Pre-embed all anchor phrases at startup. Call once from app startup."""
        for anchor in self.corpus.anchors.values():
            phrases = [anchor.canonical_phrase] + anchor.aliases
            embeddings = await ollama.embed(phrases)
            self._embed_cache[anchor.id] = list(zip(phrases, embeddings))

    def _invalidate_cache(self, anchor_id: str) -> None:
        self._embed_cache.pop(anchor_id, None)

    def gate_check(self, anchor: Anchor, classification: MessageClassification) -> bool:
        """§8 — Pure code gate. Returns True if anchor is eligible for resolution."""
        if not anchor.match_policy.gate_required:
            return True
        if classification.explicit:
            return True
        if classification.function in anchor.match_policy.allowed_functions:
            return True
        return False

    def _extract_asterisk_wrapped(self, text: str) -> list[str]:
        """Extract all *wrapped* phrases from user text."""
        return re.findall(r'\*([^*]+)\*', text)

    async def match_all(
        self,
        user_text: str,
        classification: MessageClassification,
    ) -> AnchorMatchResult:
        """Run matching against all corpus anchors. Returns tiered results."""
        result = AnchorMatchResult()

        # Detect *wrapped* phrases — these get a confidence boost
        wrapped_phrases = self._extract_asterisk_wrapped(user_text)
        wrapped_lower = [p.lower() for p in wrapped_phrases]

        for anchor in self.corpus.anchors.values():
            if not self.gate_check(anchor, classification):
                continue

            # Phase 1: string match (free)
            match = self._string_match(user_text, anchor)

            # Phase 2: semantic match (only if string missed)
            if match is None:
                match = await self._semantic_match(user_text, anchor)

            if match is None:
                continue

            # Soft format gate: *wrapped* text gets confidence boost
            # Unwrapped text with format_gate anchor gets slight penalty
            is_wrapped = any(
                match.matched_phrase.lower() in wp or wp in match.matched_phrase.lower()
                for wp in wrapped_lower
            )
            if is_wrapped:
                match.confidence = min(1.0, match.confidence + 0.15)
                match.match_method += "+wrapped"
            elif anchor.match_policy.format_gate == "asterisk_wrapped_only":
                # Soft penalty — not hard block. High confidence still passes.
                match.confidence *= 0.85

            # Tier assignment per anchor's own thresholds
            policy = anchor.match_policy
            if match.confidence >= policy.min_confidence_exact:
                match.tier = MatchTier.EXACT_OR_PARTIAL
                result.auto_activate.append(match)
            elif match.confidence >= policy.min_confidence_fuzzy:
                match.tier = MatchTier.AMBIGUOUS_FUZZY
                result.candidates.append(match)
            else:
                match.tier = MatchTier.WEAK_SEMANTIC
                result.weak.append(match)

        # Sort each tier by confidence descending
        result.auto_activate.sort(key=lambda m: m.confidence, reverse=True)
        result.candidates.sort(key=lambda m: m.confidence, reverse=True)

        # Log match events
        if result.auto_activate or result.candidates:
            _event_log.log_match_event(
                auto=[m.model_dump() for m in result.auto_activate],
                candidates=[m.model_dump() for m in result.candidates],
                weak_count=len(result.weak),
            )

        return result

    def _string_match(self, user_text: str, anchor: Anchor) -> Optional[AnchorMatch]:
        """Phase 1: exact/partial string containment. No inference cost."""
        text_lower = user_text.lower()
        phrases = [anchor.canonical_phrase] + anchor.aliases

        for phrase in phrases:
            phrase_lower = phrase.lower()

            # Exact containment
            if phrase_lower in text_lower:
                return AnchorMatch(
                    anchor_id=anchor.id,
                    tier=MatchTier.EXACT_OR_PARTIAL,  # will be re-assigned
                    confidence=1.0,
                    matched_phrase=phrase,
                    match_method="exact",
                )

            # Word-boundary partial: all words of the phrase appear in the text
            words = phrase_lower.split()
            if len(words) > 1 and all(
                re.search(r'\b' + re.escape(w) + r'\b', text_lower) for w in words
            ):
                return AnchorMatch(
                    anchor_id=anchor.id,
                    tier=MatchTier.EXACT_OR_PARTIAL,
                    confidence=0.85,
                    matched_phrase=phrase,
                    match_method="partial",
                )

        return None

    async def _semantic_match(
        self, user_text: str, anchor: Anchor
    ) -> Optional[AnchorMatch]:
        """Phase 2: embedding cosine similarity. Uses cached anchor embeddings."""
        import numpy as np

        # Embed user text
        user_vec = await ollama.embed_single(user_text)
        user_arr = np.array(user_vec)

        best_sim = 0.0
        best_phrase = ""

        # Compare against cached anchor embeddings
        cached = self._embed_cache.get(anchor.id)
        if cached:
            for phrase, emb in cached:
                anc_arr = np.array(emb)
                sim = float(np.dot(user_arr, anc_arr) / (
                    np.linalg.norm(user_arr) * np.linalg.norm(anc_arr)
                ))
                if sim > best_sim:
                    best_sim = sim
                    best_phrase = phrase
        else:
            # Fallback: compute live (cold cache)
            from . import embeddings
            phrases = [anchor.canonical_phrase] + anchor.aliases
            for phrase in phrases:
                sim = await embeddings.cosine_similarity(user_text, phrase)
                if sim > best_sim:
                    best_sim = sim
                    best_phrase = phrase

        # Only return if above minimum fuzzy threshold
        if best_sim >= anchor.match_policy.min_confidence_fuzzy * 0.8:
            return AnchorMatch(
                anchor_id=anchor.id,
                tier=MatchTier.WEAK_SEMANTIC,  # will be re-assigned by caller
                confidence=best_sim,
                matched_phrase=best_phrase,
                match_method="semantic",
            )

        return None
