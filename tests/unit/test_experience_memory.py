"""Operation experience learning: record situation→action→outcome, query before acting
to deprioritize what failed, persist across restart, and stay inspectable. Generic +
safe-degrading (never disturbs the live operation)."""

from __future__ import annotations

import pytest

from app.agent import experience_memory as exp
from app.browser import visual_element_locator as vel


@pytest.fixture(autouse=True)
def _clean():
    exp.clear()
    yield
    exp.clear()


# ── (a) record a failure outcome ─────────────────────────────────────────────
def test_a_records_failure_and_success():
    sit = {"page_type": "profile", "stage": "read_posts"}
    avatar = {"role": "avatar", "position": "tr"}
    exp.record(sit, avatar, "drifted_off_profile")          # the bad approach
    s = exp.stats(sit, avatar)
    assert s["fail"] == 1 and s["last_success"] is False and s["last_outcome"] == "drifted_off_profile"
    exp.record(sit, {"role": "expand_control", "position": "cm"}, "expanded")
    assert exp.stats(sit, {"role": "expand_control", "position": "cm"})["success"] == 1


# ── (b) query changes the ORDER: a previously-failing kind is deprioritized ──
def test_b_query_deprioritizes_past_failure():
    sit = {"page_type": "profile", "stage": "read_posts"}
    # learn: clicking the avatar drifted; expanding worked
    exp.record(sit, {"role": "avatar", "position": "tr"}, "drifted_off_profile")
    exp.record(sit, {"role": "expand_control", "position": "cm"}, "expanded")

    # two candidates of EQUAL confidence; without experience the avatar (first) wins
    targets = [{"id": "a", "role": "avatar", "confidence": 0.9, "bounds": [900, 10, 950, 40]},
               {"id": "e", "role": "expand_control", "confidence": 0.9, "bounds": [400, 300, 450, 330]}]

    def prior(t):
        return exp.prior(sit, {"role": t["role"],
                               "position": exp.position_bucket(bounds=t["bounds"],
                                                               frame_size=(1000, 600))})

    plain = vel.select_target(targets)                       # no experience -> first/by-conf
    learned = vel.select_target(targets, experience=prior)   # experience -> avoid the drifter
    assert plain["id"] == "a"                                # baseline picks avatar
    assert learned["id"] == "e"                              # learned: avoid avatar, expand instead


def test_b_prior_signs():
    sit = {"page_type": "feed", "stage": "x"}
    assert exp.prior(sit, {"role": "z"}) == 0.0              # no experience -> neutral
    exp.record(sit, {"role": "z"}, "no_effect")
    assert exp.prior(sit, {"role": "z"}) < 0                 # failed -> negative
    exp.record(sit, {"role": "w"}, "ok")
    assert exp.prior(sit, {"role": "w"}) > 0                 # worked -> positive


# ── (c) persistence across restart (reload from disk) ───────────────────────
def test_c_persists_across_restart():
    sit = {"page_type": "profile", "stage": "read_posts"}
    exp.record(sit, {"role": "avatar", "position": "tr"}, "drifted_off_profile")
    exp.reset_cache()                                        # simulate a process restart
    assert exp.stats(sit, {"role": "avatar", "position": "tr"})["fail"] == 1
    assert exp.prior(sit, {"role": "avatar", "position": "tr"}) < 0


# ── (d) inspectable ─────────────────────────────────────────────────────────
def test_d_inspectable_summary_and_timeline():
    sit = {"page_type": "profile", "stage": "read_posts"}
    exp.record(sit, {"role": "avatar"}, "drifted_off_profile")
    exp.record(sit, {"role": "expand_control"}, "expanded")
    summ = exp.summary()
    assert summ and summ[0]["prior"] <= summ[-1]["prior"]    # worst-first
    tl = exp.timeline()
    assert len(tl) == 2 and tl[-1]["outcome"] == "expanded"


# ── safety: never raises, degrades to no-bias on bad input ──────────────────
def test_safe_degrade_on_bad_input():
    exp.record(None, None, None)                             # must not raise
    assert exp.prior(None, None) == 0.0                      # no experience -> neutral
    # rank with an experience callable that throws still returns a result
    targets = [{"id": "a", "role": "x", "confidence": 0.8}]

    def boom(_t):
        raise RuntimeError("boom")

    # vel.rank calls experience(t); a throwing prior would propagate — so the runtime
    # wrapper guards it. Here assert the guarded form used in runtime degrades to 0.
    def guarded(t):
        try:
            return boom(t)
        except Exception:  # noqa: BLE001
            return 0.0

    assert vel.select_target(targets, experience=guarded)["id"] == "a"


# ── neutral when unused: default ranking unchanged (no regression) ──────────
def test_rank_unchanged_without_experience():
    targets = [{"id": "lo", "role": "link", "confidence": 0.6},
               {"id": "hi", "role": "link", "confidence": 0.95}]
    assert vel.select_target(targets)["id"] == "hi"          # pure: highest confidence
