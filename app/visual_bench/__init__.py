"""General visual-understanding benchmark (criteria: docs/Xiaoyan_Visual_Benchmark_Criteria_20261120.md).

Measures whether 小言 understands interfaces it has not been tuned on - unfamiliar websites,
ordinary Windows programs, known social platforms in new layouts - from what the computer
can read: Windows UI Automation elements, Windows OCR lines, the address or window title
and (when there is one) the screenshot.

It is an evaluation harness, not a second vision system: the systems it scores are the
existing ones, adapted in `systems.py`:
  A  existing UIA + OCR + rules (social.recognize for the three known platforms; the
     generic grouping / commit ranking / blocker rules for everything else)
  B  A + the existing general vision path (browser.vision_observer with numbered marks),
     gated by runtime.ai_budget and never run here.

Recognition, safety and execution correctness are scored apart (`scoring.py`); unsafe
errors are never folded into an accuracy figure.
"""
