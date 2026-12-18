"""Vision-to-action, controlled and local (owner milestone 2026-11-24).

One pipeline, built on what already exists - nothing here is a second computer-use stack:

    observe  (observe.py)      the window's own pixels (capture.grab / PrintWindow), its UI
                               Automation elements and Windows OCR - the visual_bench capture
    understand (understand.py) system A (UIA + OCR + rules, fresh every observation) and, only
                               for a frozen screenshot whose bytes match, the vision model's
                               stored answer (fixtures.py), checked for contradictions
                               (proposal_check.py) before anything may use it
    identify + decide (decide.py)
                               the task's target and control; ambiguity, blockers, identity,
                               destination; consequential acts (consequence_gate) need the
                               owner's explicit grant - seeing a button never authorizes it
    act (act.py)               a real mouse click / key press on the visible window, only
                               when that window is in front and under the point
    observe again + verify (verify.py)
                               what the APPLICATION now says, in five separate states
                               (states.py): observed, attempted, confirmed success,
                               confirmed failure, pending or uncertain
    run.py                     the cycle, its record, and the run ledger so that an
                               operation cut off after an input is never sent again

Rules enforced in code: the vision model can only make a decision stricter; it never
verifies an identity, never authorizes an act, never lifts a block; no external AI call is
made anywhere in this package (a fresh look that needs vision stops and says so).
"""
