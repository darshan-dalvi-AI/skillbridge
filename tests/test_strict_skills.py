"""Strict skill matching for live job ads (no more "C" from "C-suite", "Strategy" etc.)."""
import jobs_api
from analyzer import extract_skills, extract_skills_strict


def test_one_letter_c_needs_programming_context():
    assert "C" not in extract_skills_strict("Report to the C-suite. Grade C hotel.", "AI Engineer")
    assert "C" in extract_skills_strict("Strong C/C++ skills required", "Firmware Engineer")
    assert "C" in extract_skills_strict("Experience in C and Python", "Firmware Engineer")
    assert "C" in extract_skills_strict("C programming for microcontrollers", None)
    # the forgiving résumé matcher is unchanged
    assert "C" in extract_skills("Report to the C-suite")


def test_one_letter_r_needs_programming_context():
    assert "R" not in extract_skills_strict("Grade R school. Plan R&D.", "Data Scientist")
    assert "R" in extract_skills_strict("Statistics in R/Python", "Data Scientist")
    assert "R" in extract_skills_strict("Use Python, R and SQL daily", "Data Scientist")


def test_generic_words_only_count_for_roles_that_need_them():
    ad = "Define AI strategy, testing and planning; routing of requests; analytics."
    got = extract_skills_strict(ad, "AI Engineer")
    assert not {"Strategy", "Testing", "Planning", "Routing", "Analytics"} & set(got)
    assert "Routing" in extract_skills_strict("BGP routing and switching", "Telecom Network Engineer")
    assert "Strategy" in extract_skills_strict("Own the go-to-market strategy", "Management Consultant")


def test_product_names_that_are_english_words_need_capitals():
    assert "React" not in extract_skills_strict("Able to react quickly to incidents", "Frontend Developer")
    assert "React" in extract_skills_strict("Build UIs with React and Redux", "Frontend Developer")
    assert "Excel" not in extract_skills_strict("Candidates who excel at teamwork", "Data Analyst")
    assert "Excel" in extract_skills_strict("Advanced MS Excel and SQL", "Data Analyst")


def test_real_tech_skills_still_found():
    got = set(extract_skills_strict(
        "We need Python, PyTorch, Docker and AWS. NLP with LangChain.", "AI Engineer"))
    assert {"Python", "PyTorch", "Docker", "AWS", "NLP", "LangChain"} <= got


def test_live_counter_uses_role(monkeypatch):
    ads = [{"title": "AI Engineer", "description": "Python, NLP. Report to the C-suite on strategy."},
           {"title": "ML Engineer", "description": "Python and PyTorch; testing and planning."}]
    counts = jobs_api._skills_from_results(ads, "AI Engineer")
    assert counts["Python"] == 2
    assert not {"C", "Strategy", "Testing", "Planning"} & set(counts)
