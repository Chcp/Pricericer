import pytest

from pricer.catalog import fabcube
from pricer.match.catalogue import Catalogue
from pricer.match.fab import FabMatcher


@pytest.fixture
def matcher(con, fab_files):
    fabcube.load(con, *fab_files)
    return FabMatcher(Catalogue(con, "fab"))


@pytest.mark.parametrize("title,variant,finish,number,expect", [
    ("Spinal Crush (1st Edition Normal)", "1st Edition", "Standard", "WTR044", "fab:p1a"),
    ("Spinal Crush (Normal)", "Regular", "Standard", "WTR044", "fab:p1b"),
    ("Spinal Crush (Unlimited Edition Rainbow Foil)", "Regular", "Rainbow Foil", "WTR044", "fab:p1c"),
    ("Briar, Warden of Thorns (Cold Foil)", "Marvel", "Cold Foil", "ROS254", "fab:p2a"),
    ("Truce (Rainbow Foil)", "Regular", "Rainbow Foil", "ROS219", "fab:p3b"),
    ("Truce Extended Art (Rainbow Foil)", "Extended Art", "Rainbow Foil", "ROS219", "fab:p3c"),
])
def test_fab_match(matcher, title, variant, finish, number, expect):
    res = matcher.match(title, raw_variant=variant, raw_finish=finish, raw_collector_number=number)
    assert res.status == "matched", res
    assert res.sku_id == expect


def test_fab_by_name_without_id(matcher):
    res = matcher.match("Truce (Normal)")
    assert res.sku_id == "fab:p3a"
    assert res.method == "name"


def test_fab_missing_finish(matcher):
    res = matcher.match("Briar, Warden of Thorns (Rainbow Foil)", raw_collector_number="ROS254")
    assert res.status == "unmatched"
