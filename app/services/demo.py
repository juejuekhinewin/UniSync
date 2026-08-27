"""Small, idempotent data set used by the local “Explore demo” button."""
from __future__ import annotations

import json
from datetime import date

from app.extensions import db
from app.models import (
    ActionItem, Card, Commitment, Concept, ConceptLink, Decision, MindNode,
    OpenQuestion, Origin, QuizItem, Section, Segment, Source, SourceKind,
    SourceState, Speaker, User, utcnow,
)
from app.services.quizzes import normalize_mcq


DEMO_CARDS = [
    ("What does a neural-network weight control?", "The strength and direction of a connection between units.", 55_000, 2, 0),
    ("What is the purpose of a loss function?", "It measures how far a prediction is from the correct answer.", 615_000, 2, 1),
    ("Gradient descent updates weights in which direction?", "Toward a lower value of the loss function.", 701_000, 2, 1),
    ("What mathematical rule makes backpropagation possible?", "The chain rule.", 1_242_000, 3, 2),
    ("How does validation data reveal overfitting?", "Training improves while performance on unseen validation examples stops improving or worsens.", 1_910_000, 4, 3),
    ("What does a neural network transform into a prediction?", "An input.", 0, 1, 0),
    ("What changes directly while a neural network trains?", "Its connection weights.", 38_000, 1, 0),
    ("What two values does a loss function compare?", "The model's prediction and the correct answer.", 602_000, 2, 1),
    ("What does the slope of the loss guide?", "The direction of a gradient-descent update.", 672_000, 3, 1),
    ("In which direction does backpropagation move through the layers?", "From the output layer back through earlier layers.", 1_214_000, 2, 2),
    ("What can happen when a model memorizes training examples?", "It may fail to generalize to unseen inputs.", 1_876_000, 2, 3),
    ("What does validation data test?", "How well the model performs on unseen inputs.", 1_876_000, 2, 3),
    ("Which three methods in the lecture reduce overfitting?", "Regularization, dropout, and early stopping.", 2_522_000, 2, 3),
    ("What problem does dropout help reduce?", "Overfitting.", 2_522_000, 1, 3),
    ("What problem does early stopping help reduce?", "Overfitting.", 2_522_000, 1, 3),
]

DEMO_QUIZ = [
    ("mcq", "What is changed directly during training?", ["The input data", "The weights", "The class labels", "The validation set"], "The weights", "Training adjusts weights to reduce prediction error.", 80_000, "recall"),
    ("mcq", "Which quantity tells gradient descent how to change the weights?", ["The gradient", "The class label", "The batch name", "The validation split"], "The gradient", "The gradient gives the local direction of greatest change in loss.", 690_000, "apply"),
    ("mcq", "Why can low training loss still describe a poor model?", ["The model may overfit", "The model has too few labels", "The loss cannot be measured", "The weights never change"], "The model may overfit", "A model can memorize training examples yet fail to generalize to unseen data.", 1_892_000, "analyze"),
    ("mcq", "What does a neural network produce from an input?", ["A prediction", "A validation split", "A chain rule", "A dropout mask"], "A prediction", "Connected units transform an input into a prediction.", 0, "recall"),
    ("mcq", "What does each connection in the network have?", ["A weight", "A class label", "A test score", "A fixed prediction"], "A weight", "A weight controls a connection and is adjusted during training.", 38_000, "recall"),
    ("mcq", "What does the loss function measure?", ["Prediction error", "The number of layers", "Playback speed", "Speaker confidence"], "Prediction error", "Loss measures the distance between a prediction and the correct answer.", 602_000, "recall"),
    ("mcq", "Which update would gradient descent prefer?", ["A step toward lower loss", "A step toward higher loss", "No weight change", "A random class label"], "A step toward lower loss", "Gradient descent follows the loss slope toward a lower value.", 672_000, "apply"),
    ("mcq", "Where does backpropagation begin its reverse pass?", ["The output layer", "The raw dataset", "The validation split", "The first timestamp"], "The output layer", "It applies the chain rule from the output back through earlier layers.", 1_214_000, "recall"),
    ("mcq", "Which rule is central to backpropagation?", ["The chain rule", "The product roadmap", "Early stopping", "The validation rule"], "The chain rule", "Backpropagation uses the chain rule to move error information backward.", 1_214_000, "recall"),
    ("mcq", "What does successful generalization mean?", ["Performing well on unseen inputs", "Memorizing every training example", "Always lowering training loss", "Removing all weights"], "Performing well on unseen inputs", "Generalization concerns performance beyond the training examples.", 1_876_000, "apply"),
    ("mcq", "Which data helps detect memorization?", ["Validation data", "Only training data", "Audio events", "Connection names"], "Validation data", "Validation performance shows whether learning transfers to unseen inputs.", 1_876_000, "apply"),
    ("mcq", "Which outcome most strongly suggests overfitting?", ["Training improves while validation worsens", "Training and validation both improve", "Weights receive an update", "Loss is measured"], "Training improves while validation worsens", "A widening train-validation gap is evidence of overfitting.", 1_910_000, "analyze"),
    ("mcq", "Which method named in the lecture can reduce overfitting?", ["Dropout", "Adding class labels at random", "Removing validation data", "Freezing every prediction"], "Dropout", "The lecture names dropout as one way to reduce overfitting.", 2_522_000, "recall"),
    ("mcq", "What is the shared goal of regularization and early stopping?", ["Reduce overfitting", "Increase memorization", "Remove the loss function", "Replace backpropagation"], "Reduce overfitting", "Both methods are used to limit overfitting.", 2_522_000, "analyze"),
    ("mcq", "Which sequence best describes the learning loop?", ["Predict, measure error, update weights", "Validate, delete labels, stop", "Memorize, remove loss, predict", "Drop out, rename layers, upload"], "Predict, measure error, update weights", "Training connects predictions, loss measurement, and weight updates.", 672_000, "analyze"),
]


def seed_demo() -> User:
    user = User.query.filter_by(email="demo@unisyn.local").one_or_none()
    if user is None:
        user = User(
            email="demo@unisyn.local", name="Mya", pw_hash="",
            locale="en", minutes_quota=600, minutes_used=147,
            minutes_saved=0, daily_new_cards=20,
        )
        user.set_password("demo1234")
        db.session.add(user)
        db.session.flush()
    if Source.query.filter_by(user_id=user.id).count() == 0:
        _lecture(user)
        _meeting(user)
    lecture = Source.query.filter_by(
        user_id=user.id, kind=SourceKind.LECTURE, title="How neural networks learn"
    ).one_or_none()
    if lecture:
        _ensure_demo_learning(user, lecture)
    db.session.commit()
    return user


def _lecture(user: User) -> None:
    source = Source(
        user_id=user.id, kind=SourceKind.LECTURE,
        title="How neural networks learn",
        origin=Origin.UPLOAD, duration_s=3180,
        state=SourceState.READY, pct=100, lang="en", ready_at=utcnow(),
        summary_md=(
            "Neural networks learn by comparing predictions with correct answers, "
            "measuring the error, and adjusting their internal weights. The lecture "
            "connects gradient descent, backpropagation, and generalization into one learning loop."
        ),
    )
    db.session.add(source)
    db.session.flush()
    speaker = Speaker(
        source_id=source.id, label="speaker_0", name="Dr. Lin",
        talk_ms=3_050_000, sample_start_ms=12_000, sample_end_ms=17_000,
    )
    db.session.add(speaker)
    db.session.flush()
    transcript_rows = [
        (0, 38_000, "A neural network is a collection of connected units that transform an input into a prediction."),
        (38_000, 95_000, "Each connection has a weight. Training changes those weights so the prediction becomes more useful."),
        (602_000, 665_000, "The loss function measures the distance between the model's prediction and the correct answer."),
        (672_000, 742_000, "Gradient descent follows the slope of that loss and takes a small step toward a lower value."),
        (1_214_000, 1_288_000, "Backpropagation applies the chain rule from the output layer back through every earlier layer."),
        (1_876_000, 1_956_000, "A model can memorize training examples. Validation data tells us whether it generalizes to unseen inputs."),
        (2_522_000, 2_608_000, "Regularization, dropout, and early stopping reduce overfitting in different ways."),
    ]
    for idx, (start, end, text) in enumerate(transcript_rows):
        db.session.add(Segment(
            source_id=source.id, idx=idx, start_ms=start, end_ms=end,
            speaker_id=speaker.id, text=text, confidence=.96,
        ))
    sections_data = [
        ("From neurons to predictions", 0, 590_000,
         "Layers combine weighted inputs with nonlinear activation functions. Together, these simple units can represent complex relationships.",
         [{"term": "weight", "definition": "A learned value controlling the strength of a connection."}]),
        ("Loss and gradient descent", 590_000, 1_200_000,
         "A loss function scores prediction error. Gradient descent uses the gradient to update weights in the direction that reduces that error.",
         [{"term": "gradient descent", "definition": "An optimization method that follows the loss slope downward."}]),
        ("Backpropagation", 1_200_000, 1_850_000,
         "Backpropagation efficiently computes how much each weight contributed to the final error using the chain rule.",
         [{"term": "backpropagation", "definition": "The reverse pass that computes gradients for each parameter."}]),
        ("Generalization and overfitting", 1_850_000, 3_180_000,
         "Training performance is not enough. Validation data and regularization help a model perform well on examples it has never seen.",
         [{"term": "overfitting", "definition": "Memorizing training patterns that do not generalize."}]),
    ]
    sections = []
    for order, (title, start, end, summary, terms) in enumerate(sections_data):
        row = Section(
            source_id=source.id, order=order, title=title, start_ms=start,
            end_ms=end, summary_md=summary, terms_json=json.dumps(terms),
        )
        db.session.add(row)
        sections.append(row)
    db.session.flush()
    for front, back, ts, difficulty, section in DEMO_CARDS:
        db.session.add(Card(
            source_id=source.id, section_id=sections[section].id,
            front=front, back=back, ts_ms=ts, difficulty=difficulty,
        ))
    for qtype, stem, options, answer, explanation, ts, bloom in DEMO_QUIZ:
        db.session.add(QuizItem(
            source_id=source.id, type=qtype, stem=stem,
            options_json=json.dumps(options), answer=answer,
            explanation=explanation, ts_ms=ts, bloom=bloom,
        ))


def _ensure_demo_learning(user: User, source: Source) -> None:
    """Keep old demo databases aligned with the current learning experience."""
    for item in list(source.quiz_items):
        if normalize_mcq(json.loads(item.options_json or "[]"), item.answer) is None:
            db.session.delete(item)
    db.session.flush()
    sections = {section.order: section for section in source.sections}
    existing_cards = {card.front.casefold() for card in source.cards}
    for front, back, ts_ms, difficulty, section_order in DEMO_CARDS:
        if front.casefold() not in existing_cards:
            section = sections.get(section_order)
            db.session.add(Card(
                source_id=source.id, section_id=section.id if section else None,
                front=front, back=back, ts_ms=ts_ms, difficulty=difficulty,
            ))
    existing_quiz = {item.stem.casefold() for item in source.quiz_items}
    for qtype, stem, options, answer, explanation, ts_ms, bloom in DEMO_QUIZ:
        if stem.casefold() not in existing_quiz:
            db.session.add(QuizItem(
                source_id=source.id, type=qtype, stem=stem,
                options_json=json.dumps(options), answer=answer,
                explanation=explanation, ts_ms=ts_ms, bloom=bloom,
            ))

    if MindNode.query.filter_by(source_id=source.id).count() == 0:
        root = MindNode(
            source_id=source.id, order=0, depth=0,
            label="How neural networks learn", note="The complete training loop", ts_ms=0,
        )
        db.session.add(root)
        db.session.flush()
        branches = [
            ("From neurons to predictions", 0, 0, ["Weights", "Activation functions"]),
            ("Loss and gradient descent", 1, 602_000, ["Prediction error", "Gradient updates"]),
            ("Backpropagation", 2, 1_214_000, ["Chain rule", "Reverse pass"]),
            ("Generalization", 3, 1_876_000, ["Validation data", "Overfitting", "Regularization"]),
        ]
        for order, (label, section_order, ts_ms, children) in enumerate(branches):
            branch = MindNode(
                source_id=source.id, parent_id=root.id, section_id=sections[section_order].id,
                order=order, depth=1, label=label, ts_ms=ts_ms,
            )
            db.session.add(branch)
            db.session.flush()
            for child_order, child in enumerate(children):
                db.session.add(MindNode(
                    source_id=source.id, parent_id=branch.id,
                    section_id=sections[section_order].id, order=child_order,
                    depth=2, label=child, ts_ms=ts_ms,
                ))

    for name in ("Neural networks", "Gradient descent", "Generalization"):
        slug = "-".join(name.lower().split())
        concept = Concept.query.filter_by(user_id=user.id, slug=slug).one_or_none()
        if concept is None:
            concept = Concept(user_id=user.id, name=name, slug=slug)
            db.session.add(concept)
            db.session.flush()
        if ConceptLink.query.filter_by(
            concept_id=concept.id, source_id=source.id, section_id=None
        ).one_or_none() is None:
            db.session.add(ConceptLink(
                concept_id=concept.id, source_id=source.id, section_id=None, weight=1.0,
            ))


def _meeting(user: User) -> None:
    source = Source(
        user_id=user.id, kind=SourceKind.MEETING,
        title="UniSyn product review · August 22",
        origin=Origin.UPLOAD, duration_s=2840,
        state=SourceState.READY, pct=100, lang="en", ready_at=utcnow(),
        summary_md=(
            "The team agreed to focus the first release on the lecture workflow, "
            "while keeping the shared pipeline ready for meetings. Upload reliability "
            "and clear processing progress are the immediate priorities."
        ),
        speaker_count=3,
    )
    db.session.add(source)
    db.session.flush()
    people = []
    for idx, (name, talk) in enumerate((("Mya", 960_000), ("Aung", 740_000), ("Thiri", 610_000))):
        person = Speaker(
            source_id=source.id, label=f"speaker_{idx}", name=name,
            talk_ms=talk, sample_start_ms=idx * 25_000, sample_end_ms=idx * 25_000 + 5_000,
            is_self=idx == 0,
        )
        db.session.add(person)
        people.append(person)
    db.session.flush()
    lines = [
        ("Mya", people[0], 0, 42_000, "Today we need to choose the smallest release that still proves the learning loop."),
        ("Aung", people[1], 56_000, 116_000, "The upload path is reliable enough to demonstrate the complete learning workflow."),
        ("Thiri", people[2], 840_000, 910_000, "I will finish the mobile upload error states by Friday."),
        ("Mya", people[0], 1_420_000, 1_490_000, "We have decided to ship lecture mode first and keep meeting mode behind the same pipeline."),
    ]
    for idx, (_, person, start, end, text) in enumerate(lines):
        db.session.add(Segment(
            source_id=source.id, idx=idx, start_ms=start, end_ms=end,
            speaker_id=person.id, text=text, confidence=.93,
        ))
    db.session.add_all([
        ActionItem(source_id=source.id, text="Finish mobile upload error states",
                   owner_speaker_id=people[2].id, due_date=date(2026, 8, 28),
                   ts_ms=840_000, confidence=.96, confirmed=True),
        ActionItem(source_id=source.id, text="Test three real Burmese lecture recordings",
                   owner_speaker_id=people[0].id, due_date=None,
                   ts_ms=2_020_000, confidence=.68, confirmed=False),
        Decision(source_id=source.id, text="Ship lecture mode before expanding the meeting experience.", ts_ms=1_420_000),
        Decision(source_id=source.id, text="Use the same ingest and transcription pipeline for both modules.", ts_ms=1_462_000),
        OpenQuestion(source_id=source.id, text="What upload failure rate should trigger resumable uploads?", ts_ms=2_330_000),
        Commitment(source_id=source.id, text="Share the latest onboarding copy",
                   owner_speaker_id=people[1].id, soft_deadline="tomorrow", ts_ms=2_510_000),
    ])
