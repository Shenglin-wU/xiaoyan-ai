"""The research desk (Phase 3, M1-M2, owner approval 2026-11-16).

A general research layer: given a research PROFILE (what it is about, who reads it, what
to stay away from, and which sources the owner authorised), it collects from those
sources only, keeps every item with its evidence (address, publisher, date when known,
when it was read, a short excerpt, how far it can be trusted), and finds candidate topics
in what was collected - with the reasons, and with a review mark when the material is
thin, old, contradictory or unverifiable.

It does not know what a post is. Social media management is its first user (a standing
assignment's `spec["research"]`); a weekly market note or 「keep an eye on this subject」
can use the same profile, collector and topic finder.

  sources.py   the authorised source list and what each kind of source is
  fetch.py     polite public reading: robots.txt, spacing per site, size and time caps
  feeds.py     RSS / Atom / page text → items (pure, offline-testable)
  store.py     one SQLite file per profile: items, source state, runs, topic snapshots
  collector.py one collection round over the authorised sources
  topics.py    rule-based topic discovery (NO AI) with explanations and review marks

No step here calls an AI service or spends money.
"""
