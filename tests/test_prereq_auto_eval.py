from unitree.prereq.auto_eval import text_numbers, tree_numbers
from unitree.prereq.tree import course


def test_extractor_handles_series_pairs_quantities_and_ranges():
    assert text_numbers("Chemistry 107A-B-C or 109A") == {"107A", "107B", "107C", "109A"}
    assert text_numbers("MCDB 1A-AL and EEMB 2-2L") == {"1A", "1AL", "2", "2L"}
    assert text_numbers("completion of 2 upper division courses and 3.0 units; GPA 3.5") == set()
    assert text_numbers("Writing 109AA-ZZ or Writing 2") == {"2"}
    assert text_numbers("(1) standing (2) consent; AP 36 >=4") == set()


def test_tree_numbers():
    assert tree_numbers({"op": "OR", "args": [course("CMPSC 130A"), course("CH E 5")]}) == {"130A", "5"}


def test_extractor_handles_lab_letter_series():
    assert text_numbers("Music 209LA-B-C") == {"209LA", "209LB", "209LC"}
    assert text_numbers("MAT 276LA-LB-LC.") == {"276LA", "276LB", "276LC"}
    assert text_numbers("Physics 6A-AL-B-BL") == {"6A", "6AL", "6B", "6BL"}
