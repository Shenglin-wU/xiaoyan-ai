

def test_search_is_bounded_in_time_not_only_in_hits(tmp_path):
    """A hit cap is not a bound: a query matching few files walked the whole tree.

    On a real folder that took 181 seconds and read as a hang. A cut-short search
    must also SAY it stopped early, or a partial sweep gets reported as complete.
    """
    from app.files import service

    deep = tmp_path
    for i in range(40):
        deep = deep / f"level{i}"
        deep.mkdir()
        (deep / f"note{i}.txt").write_text("x", encoding="utf-8")

    op = service.search(str(tmp_path), "note", max_scanned=25)

    assert op.ok is True
    assert op.data["truncated"] is True
    assert op.data["scanned"] <= 80          # stopped near the cap, did not walk on


def test_search_skips_dependency_directories(tmp_path):
    from app.files import service

    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "target.txt").write_text("x", encoding="utf-8")
    (tmp_path / "target.txt").write_text("x", encoding="utf-8")

    op = service.search(str(tmp_path), "target")

    names = [m["name"] for m in op.data["matches"]]
    assert names == ["target.txt"]
    # Skipping a directory means the sweep was NOT complete, and the result says so
    # rather than implying every folder was searched.
    assert op.data["truncated"] is True


def test_a_complete_search_is_not_marked_truncated(tmp_path):
    from app.files import service

    (tmp_path / "報表.xlsx").write_text("x", encoding="utf-8")

    op = service.search(str(tmp_path), "報表")

    assert op.data["count"] == 1 and op.data["truncated"] is False


def test_unreadable_subtrees_make_the_result_honest(tmp_path, monkeypatch):
    """os.walk swallows scandir errors, so a skipped subtree still read as complete."""
    import os as _os

    from app.files import service

    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    real_walk = _os.walk

    def walk_with_error(top, **kwargs):
        onerror = kwargs.get("onerror")
        if onerror:
            onerror(PermissionError("denied"))
        yield from real_walk(top)

    monkeypatch.setattr(service.os, "walk", walk_with_error)
    op = service.search(str(tmp_path), "a")

    assert op.data["unreadable_dirs"] == 1
    assert op.data["truncated"] is True
