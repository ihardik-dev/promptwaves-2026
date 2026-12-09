"""Gemini analyst roles over a catalogue of already verified Reliance findings."""

import json
import re

from gemini_client import MODEL, generate_json


ROLES = {
    "upside": "Look for evidence that supports business performance or reduces downside.",
    "downside": "Look for a cost, drag, or reason the existing performance may not carry forward.",
    "risk": "Distinguish what the issuer reported from what remains unproven.",
}
RESPONDS_TO = {"upside": "downside", "downside": "upside", "risk": "upside"}
STANCES = ("supports", "challenges", "uncertain")
REPLIES = ("qualifies", "challenges", "concedes")
DECISIONS = ("update the view", "keep the view", "wait for more evidence")
QUESTION_RULE = (
    "Write one short follow-up question for an investor to test. "
    "Use a question beginning with What, Which, When, How, Would, Could, Does, Do, Is, Are or Can. "
    "Use only letters, punctuation and spaces. Avoid figures, links or unsupported premises."
)


def enum(values):
    return {"type": "string", "enum": list(values)}


def request_turn(generate, api_key, prompt, choices):
    fields = {name: enum(values) for name, values in choices.items()}
    fields["question"] = {"type": "string"}
    response = generate(api_key, prompt + "\n" + QUESTION_RULE, fields)
    if not isinstance(response, dict) or response.keys() != fields.keys():
        raise ValueError("The model did not return the expected debate fields.")
    if any(response[key] not in values for key, values in choices.items()):
        raise ValueError("The model returned a debate choice outside the verified evidence.")
    question = response["question"]
    if not isinstance(question, str) or len(question) > 220 or not re.fullmatch(
        r"(?:What|Which|When|How|Would|Could|Does|Do|Is|Are|Can) [A-Za-z ,.'’&()\-]+\?", question,
        flags=re.IGNORECASE,
    ):
        # The citation and decision fields have already passed validation.
        response["question"] = None
    return response


def run_live_debate(api_key, prior, fresh, *, generate=None, progress=lambda _: None):
    """Run three independent role openings, three replies, and a cited judge decision."""
    generate = generate or generate_json
    evidence = {f"prior:{finding.id}": finding for finding in prior}
    new_evidence = {f"new:{finding.id}": finding for finding in fresh}
    evidence.update(new_evidence)
    if not prior or not new_evidence or len(evidence) < 3:
        raise ValueError("The debate needs new verified evidence and at least three available findings.")
    ids = tuple(evidence)
    # Only our paraphrased, verified facts go into the prompt. Source URLs and PDFs stay local.
    catalogue = json.dumps({id_: finding.statement for id_, finding in evidence.items()}, ensure_ascii=False)
    context = (
        "You are evaluating Reliance Industries for an educational research desk. "
        "The app will quote the factual summary linked to your selected evidence ID. "
        "Use only this evidence ledger. The entries beginning new: are from the newest verified filing. "
        "Do not assert new facts, set a probability, or recommend a trade.\n"
        f"Verified facts: {catalogue}\n"
    )
    openings = {}
    for role, brief in ROLES.items():
        progress(f"{role.title()} opening")
        openings[role] = request_turn(
            generate, api_key, context + f"Act as the {role} analyst. {brief} Select a key evidence ID and stance.",
            {"evidence_id": ids, "stance": STANCES},
        )

    replies = {}
    for role, target in RESPONDS_TO.items():
        progress(f"{role.title()} reply")
        opening = openings[target]
        choices = tuple(id_ for id_ in ids if id_ != opening["evidence_id"])
        replies[role] = request_turn(
            generate, api_key,
            context + f"As the {role} analyst, {ROLES[role]} Reply to {target}'s opening. "
            f"Their evidence ID was {opening['evidence_id']} and stance was {opening['stance']}. "
            "Pick different evidence to qualify, challenge, or concede their point.",
            {"evidence_id": choices, "reply": REPLIES},
        )
    progress("Judge decision")
    judge = request_turn(
        generate, api_key,
        context + f"Act as the judge. Consider the openings {json.dumps(openings)} and replies {json.dumps(replies)}. "
        "Select the most relevant new evidence ID, the prior filing evidence that matters most, "
        "the analyst making the strongest objection, and a decision.",
        {
            "new_evidence_id": tuple(new_evidence),
            "prior_evidence_id": tuple(id_ for id_ in ids if id_ not in new_evidence),
            "strongest_objection": tuple(ROLES), "decision": DECISIONS,
        },
    )
    return {"model": MODEL, "evidence": evidence, "openings": openings, "replies": replies, "judge": judge}
