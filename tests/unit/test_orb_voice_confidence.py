from app.orb import voice_native as V


def test_confidence_score_tracks_cloud_and_local_quality():
    assert V._confidence_score(avg_lp=-1.2, no_sp=0.5, peak=0.02, strong=True) > 0.45
    assert V._confidence_score(avg_lp=-2.0, no_sp=0.95, peak=0.005, strong=False) < 0.2
    assert V._confidence_score(avg_lp=-9, no_sp=1, peak=0, strong=False, cloud_ok=True) == 0.95
