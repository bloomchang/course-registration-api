"""Schedule Kahn's topological-sort levels in successive academic terms."""

from collections import defaultdict
from datetime import datetime, timezone

from audit import COURSE_CODE, SEASON_ORDER, normalize_code, term_key


def next_term(key):
    year, season = key
    return (year + 1, 0) if season == 3 else (year, season + 1)


def build_recommendations(student_id, student, catalog, today=None):
    today = today or datetime.now(timezone.utc)
    season = (
        0
        if today.month <= 4
        else 1 if today.month <= 6 else 2 if today.month <= 8 else 3
    )
    first_term = (today.year % 100, season)
    completed = {
        normalize_code(item.course_code)
        for item in student.history
        if item.status == "Completed"
    }
    for item in student.history:
        first_term = max(first_term, next_term(term_key(item.term)))

    remaining = set(catalog) - completed
    successors = defaultdict(set)
    indegree = {}
    for code in remaining:
        prerequisites = {
            normalize_code(item) for item in catalog[code]["prerequisites"]
        } - completed
        indegree[code] = len(prerequisites)
        for prerequisite in prerequisites:
            successors[prerequisite].add(code)

    ready = sorted(code for code, degree in indegree.items() if degree == 0)
    pathway = []
    term = first_term
    scheduled = 0
    seasons = list(SEASON_ORDER)
    while ready:
        courses = []
        following = []
        for code in ready:
            match = COURSE_CODE.fullmatch(code)
            courses.append(" ".join(match.groups()) if match else code)
            scheduled += 1
            for dependent in successors[code]:
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    following.append(dependent)
        pathway.append({"term": f"{term[0]:02d}{seasons[term[1]]}", "courses": courses})
        ready = sorted(following)
        term = next_term(term)

    if scheduled != len(remaining):
        raise ValueError(
            "Catalog contains a prerequisite cycle or an unavailable prerequisite"
        )
    return {"student_id": student_id, "recommended_pathway": pathway}
