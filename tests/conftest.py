import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SUBJECTS = pd.DataFrame([
    ("CMPSC", "Computer Science"), ("MATH", "Mathematics"), ("PSTAT", "Statistics and Applied Probability"),
    ("ECE", "Electrical and Computer Engineering"), ("CH E", "Chemical Engineering"), ("CHEM", "Chemistry"),
    ("EARTH", "Earth Science"), ("WRIT", "Writing"), ("ENGL", "English"), ("PSY", "Psychological and Brain Sciences"),
    ("COMM", "Communication"), ("PHYS", "Physics"), ("FAMST", "Film and Media Studies"), ("ECON", "Economics"),
    ("SPAN", "Spanish and Portuguese"), ("PORT", "Spanish and Portuguese"), ("HIST", "History"),
    ("ITAL", "Italian"), ("EEMB", "Ecology, Evolution and Marine Biology"), ("MCDB", "Molecular, Cellular and Developmental Biology"),
], columns=["subject_code", "name"])


@pytest.fixture(scope="session")
def subjects():
    return SUBJECTS


@pytest.fixture(scope="session")
def rules(subjects):
    from unitree.prereq.rules import RuleParser
    return RuleParser(subjects)
