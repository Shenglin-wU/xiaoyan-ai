"""Every site address 小言 opens by name comes from ONE table (site_catalog.URLS).

direct_local_tasks and target_resolver each kept their own copy of the same URLs; a
changed address had to be found and changed twice. The words for a site stay with
each caller (they differ on purpose); the address does not.
"""

from __future__ import annotations

from app.agent import direct_local_tasks, site_catalog, target_resolver


def test_every_opened_address_is_a_catalog_address():
    known = set(site_catalog.URLS.values())
    for table in (direct_local_tasks._SITE_ALIASES, direct_local_tasks._ZH_SITE_ALIASES):
        stray = {k: v for k, v in table.items() if v not in known}
        assert not stray, stray
    stray = {k: spec[0] for k, spec in target_resolver._SITES.items() if spec[0] not in known}
    assert not stray, stray


def test_the_same_site_leads_to_the_same_address_in_both_places():
    assert direct_local_tasks._SITE_ALIASES["facebook"] == target_resolver._SITES["facebook"][0]
    assert direct_local_tasks._ZH_SITE_ALIASES["油管"] == target_resolver._SITES["youtube"][0]
    assert direct_local_tasks._SITE_ALIASES["gmail"] == target_resolver._SITES["gmail"][0]
