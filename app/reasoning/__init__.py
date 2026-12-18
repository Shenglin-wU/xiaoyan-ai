"""小言's guarded reasoning engine (Phase 3, M8-A) - reusable beyond social media.

One way for any long-running job to ask a model to UNDERSTAND something (not to act):

  engine.py     ask(task, mode): the request built once, the answer read and validated
                once. mode `simulated` answers from a local stand-in (nothing leaves the
                computer, nothing is spent, labelled 模擬); mode `ai` goes through the
                existing provider layer with the owner's ONE pinned model, only after the
                budget controller (app/runtime/ai_budget) accepts the worst case (the prompt
                plus the provider's whole output allowance). A refused, failed, unreadable
                or invalid answer is an error with a reason - the caller falls back to its
                rules and says so; it is never quietly replaced.
  untrusted.py  material from outside (pages, feeds, documents) is DATA: cleaned, every
                sentence that talks to an assistant removed and the item flagged, fenced
                and numbered so an answer can point at it - never instructions.
  citations.py  every statement offered as a fact must point at given material; a fact
                with no reference, a reference to material that was not given, or a number
                the cited material does not hold is not a fact.

The jobs give the meaning (prompts, answer shapes, what a stand-in answers): the first is
app/social/ai_editor.py.
"""
