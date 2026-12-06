from collections import Counter

from analystmock.db import Answer, Store
from analystmock.roles import ROLES
from analystmock.vacancies import CONFIRMATION_SCORE

RUBRIC = (
    ("correctness", "Правильность", 5),
    ("completeness", "Полнота", 3),
    ("clarity", "Понятность", 2),
)


def assessment_state(answer: Answer) -> str:
    if answer.feedback.mode == "self_check":
        return "self_check"
    if answer.flagged or answer.feedback.uncertain:
        return "uncertain"
    return "scored"


def latest_training_summary(store: Store, user_id: int) -> dict | None:
    completed = store.latest_completed(user_id)
    if completed is None:
        return None

    session, answers = completed
    graded = []
    questions = []
    topic_scores: dict[str, list[int]] = {}
    error_counts: Counter[str] = Counter()
    error_labels: dict[str, str] = {}
    for answer in answers:
        feedback = answer.feedback
        state = assessment_state(answer)
        scored = state == "scored"
        questions.append({
            "id": answer.id,
            "position": answer.position,
            "topic": answer.question.topic,
            "prompt": answer.question.prompt,
            "state": state,
            "score": feedback.score if scored else None,
            "errors": feedback.errors if scored else [],
            "criteria": [
                {"name": label, "score": getattr(feedback, field), "max": maximum}
                for field, label, maximum in RUBRIC
            ] if scored else [],
        })
        if not scored:
            continue
        graded.append(feedback)
        topic_scores.setdefault(answer.question.topic, []).append(feedback.score)
        seen_errors = set()
        for error in feedback.errors:
            label = " ".join(error.split())
            key = label.casefold().rstrip(" .!?")
            if key:
                error_labels.setdefault(key, label)
                seen_errors.add(key)
        error_counts.update(sorted(seen_errors))

    topics = [
        {"name": topic, "count": len(scores), "average": sum(scores) / len(scores)}
        for topic, scores in topic_scores.items()
    ]
    topics.sort(key=lambda topic: (topic["average"], -topic["count"], topic["name"]))
    next_topic = next(
        (topic for topic in topics
         if topic["name"] in ROLES[session.role].topics and topic["average"] < CONFIRMATION_SCORE),
        None,
    )
    losses = [
        {"name": label, "count": sum(getattr(feedback, field) < maximum for feedback in graded)}
        for field, label, maximum in RUBRIC
    ]
    return {
        "id": session.id,
        "label": session.label,
        "total": len(session.quiz.questions),
        "answered": len(answers),
        "graded": len(graded),
        "average": sum(item.score for item in graded) / len(graded) if graded else None,
        "topics": topics,
        "losses": [item for item in losses if item["count"]],
        "repeated_errors": [
            {"text": error_labels[key], "count": count}
            for key, count in error_counts.most_common(2) if count >= 2
        ],
        "next_topic": next_topic,
        "questions": questions,
    }
