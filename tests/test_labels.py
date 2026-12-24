"""The words shown for a printing's catalogue tags."""

from pricer.labels import variant_label


def test_a_variant_is_named_the_way_people_say_it():
    assert variant_label("borderless boosterfun showcase", "foil") == "Borderless, Showcase"
    assert variant_label("prerelease promo", "foil") == "Prerelease"
    assert variant_label("promo", "nonfoil") == "Promo"
    assert variant_label("promopack promo", "nonfoil") == "Promo pack"
    assert variant_label("surgefoil rainbowfoil", "nonfoil") == ""        # only the foil copy has those
    assert variant_label("surgefoil", "foil") == "Surge foil"
    assert variant_label("something_new", "foil") == "something new"      # a tag a later catalogue adds
    assert variant_label("", "nonfoil") == variant_label(None, "nonfoil") == ""


def test_a_fab_edition_leads_the_label():
    assert variant_label("", "cold", "first") == "1st Edition"
    assert variant_label("extendedart", "rainbow", "unlimited") == "Unlimited, Extended art"
    assert variant_label("", "standard", "none") == variant_label("", "nonfoil", None) == ""
