"""Results of 小言's ongoing work, and what they suggest (Phase 3, M7).

Generic on purpose: an "owner" is one long-term job (a social account today; a newsletter,
a shop listing or a weekly report later), an "item" is one thing it produced (a post),
and a "reading" is a set of numbers about that item at a moment, with where the numbers
came from (simulated / entered by the owner / read back from the platform).

  store.py     readings kept on disk (SQLite), duplicates refused, a version that moves
               whenever the results change
  analysis.py  each item compared with the job's own typical result, groups with a small-
               sample shrink, verdicts with a confidence, items that keep doing badly

The meaning of the numbers (which metric matters how much, which attributes to compare)
belongs to the job: see app/social/performance.py.
"""
