"""Run a citation-checked Gemini debate on the fictional A17 filing."""

import argparse
from contextlib import suppress
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from desk import analyze
from fact_check import CLAIM_FIELDS, fact_id, verify_claim
from gemini_client import MODEL, add_key_option, generate_json, read_key, run_cli


CHECKPOINT_PATH = Path(__file__).resolve().parent / ".promptwaves" / "debate-a17.json"
ROLES = {
    "upside": ("Find the reported revenue change.", "Revenue"),
    "downside": ("Find the reported net profit change.", "Net profit"),
    "risk": ("Choose the reported result most useful for assessing uncertainty.", None),
}
RESPONSE_TARGETS = {"upside": "downside", "downside": "upside", "risk": "upside"}
EMPHASIS = {
    "growth": "The revenue increase supports the growth case. The fall in net profit limits what "
              "that growth says about overall performance.",
    "profitability": "The fall in net profit carries more weight because the revenue increase did "
                     "not translate into higher profit in this period.",
    "balanced": "The two figures tell us different things about the quarter. The revenue result "
                "supports the upside case, while lower net profit supports the downside case.",
}
FOLLOW_UP = {
    "cost_breakdown": "A reconciliation explaining how revenue and expenses contributed to net profit.",
    "margin_detail": "Segment margin disclosures for the same periods.",
    "next_results": "The next quarterly results to see whether the divergence persists.",
}


def choices(values):
    return {"type": "string", "enum": list(values)}


def require_choice(reply, field, options):
    value = reply[field]
    if not isinstance(value, str) or value not in options:
        raise ValueError(f"Gemini selected an invalid {field}.")
    return value


def read_checkpoint(path):
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        return {}
    except OSError as exc:
        raise ValueError("Could not read the local debate checkpoint.") from exc
    return saved if isinstance(saved, dict) else {}


def write_checkpoint(path, saved):
    pending = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            pending = Path(handle.name)
            json.dump(saved, handle)
        pending.replace(path)
    except OSError as exc:
        raise ValueError("Could not save the local debate checkpoint.") from exc
    finally:
        if pending is not None:
            with suppress(OSError):
                pending.unlink(missing_ok=True)


def run_debate(api_key, progress=None, *, checkpoint=None):
    practice = analyze("A17")
    facts = {fact_id(fact): fact for fact in practice["facts"]}
    facts_by_metric = {fact["metric"]: id_ for id_, fact in facts.items()}
    citations = {
        id_: {"document_id": fact["source"], "passage": fact["passage"], "span": fact["span"],
              "quote": fact["quote"]}
        for id_, fact in facts.items()
    }
    profit_id = facts_by_metric["Net profit"]
    revenue_id = facts_by_metric["Revenue"]
    saved = read_checkpoint(checkpoint) if checkpoint is not None else {}
    signatures = {}
    resumed = []

    def ask(stage, task, packet, fields):
        prompt = f"{stage}. {task}\nUse only the fictional evidence below.\n{json.dumps(packet)}"
        signature = sha256(json.dumps([MODEL, prompt, fields], sort_keys=True).encode("utf-8")).hexdigest()
        signatures[stage] = signature
        prior = saved.get(stage)
        if isinstance(prior, dict) and prior.get("signature") == signature:
            response = prior.get("response")
            if isinstance(response, dict) and response.keys() == fields.keys():
                resumed.append(stage)
                if progress is not None:
                    progress(f"{stage} (resuming saved response)")
                return response
        if progress is not None:
            progress(stage)
        try:
            return generate_json(api_key, prompt, fields)
        except ValueError as exc:
            raise ValueError(f"{stage}: {exc}") from None

    def remember(stage, response):
        if checkpoint is not None and stage not in resumed:
            saved[stage] = {"signature": signatures[stage], "response": response}
            write_checkpoint(checkpoint, saved)

    openings = {}
    for role, (instruction, required_metric) in ROLES.items():
        claim = ask(
            f"{role} opening",
            instruction + " Extract one reported fact. Copy its document ID into citation_id and "
            "use a positive percentage magnitude with direction separate.",
            citations,
            CLAIM_FIELDS,
        )
        selected_metric = require_choice(claim, "metric", facts_by_metric)
        if required_metric is not None and selected_metric != required_metric:
            raise ValueError(f"{role} opening selected the wrong metric.")
        id_ = facts_by_metric[selected_metric]
        try:
            verified = verify_claim(claim, facts[id_])
        except ValueError as exc:
            raise ValueError(f"{role} opening rejected: {exc}") from None
        note = verified["quote"]
        if role == "risk":
            note += " These cited figures alone do not explain what drove the profit change."
        remember(f"{role} opening", claim)
        openings[role] = {
            "id": f"{role}-opening", "role": role, "evidence_id": id_, "note": note, "claim": verified,
        }

    replies = {}
    for role, opposition in RESPONSE_TARGETS.items():
        target = openings[opposition]
        reply = ask(
            f"{role} response",
            "Respond to the specific opening in target. Choose concede if its fact should stand on "
            "its own, rebut if a different verified fact qualifies it, or unresolved if the "
            "passage is insufficient to explain the relationship. Use target's ID. For rebut, "
            "select an evidence ID different from target's. For concede or unresolved, cite "
            "target's evidence ID.",
            {"your_opening": openings[role], "target": target, "evidence": citations},
            {
                "target_id": choices([target["id"]]),
                "disposition": choices(["concede", "rebut", "unresolved"]),
                "evidence_id": choices(citations),
            },
        )
        require_choice(reply, "target_id", [target["id"]])
        disposition = require_choice(reply, "disposition", ["concede", "rebut", "unresolved"])
        evidence_id = require_choice(reply, "evidence_id", citations)
        target_evidence_id = target["evidence_id"]
        needs_counterevidence = disposition == "rebut"
        if needs_counterevidence != (evidence_id != target_evidence_id):
            raise ValueError(f"{role} response chose evidence that does not support its disposition.")
        remember(f"{role} response", reply)
        notes = {
            "concede": f"I accept the cited result: {citations[target_evidence_id]['quote']}",
            "rebut": f"I accept the reported figure, and weigh it alongside this result: {citations[evidence_id]['quote']}",
            "unresolved": "The results are documented. The two figures alone leave the cause unresolved.",
        }
        reply_id = f"{role}-reply"
        replies[reply_id] = {
            "id": reply_id, "role": role, "responds_to": target["id"], "disposition": disposition,
            "evidence_ids": list(dict.fromkeys([target_evidence_id, evidence_id])),
            "note": notes[disposition],
        }
        if disposition == "unresolved":
            replies[reply_id]["evidence_ids"] = [revenue_id, profit_id]

    # A rebuttal or open question is a material objection. If every analyst
    # concedes, select which opposing opening the verdict should still preserve.
    objections = {id_: reply for id_, reply in replies.items() if reply["disposition"] != "concede"}
    if not objections:
        objections = {opening["id"]: opening for opening in openings.values()}
    decision = ask(
        "judge decision",
        "Weigh the verified openings and replies. Select the emphasis of your verdict, the most "
        "important objection to preserve, and the new evidence most likely to change your view. "
        "Use only the supplied IDs and choices.",
        {"openings": openings, "replies": replies, "objections": objections, "emphasis_choices": EMPHASIS,
         "evidence_needed_choices": FOLLOW_UP},
        {
            "emphasis": choices(EMPHASIS),
            "strongest_objection_id": choices(objections),
            "evidence_needed": choices(FOLLOW_UP),
        },
    )
    emphasis = require_choice(decision, "emphasis", EMPHASIS)
    objection_id = require_choice(decision, "strongest_objection_id", objections)
    follow_up = require_choice(decision, "evidence_needed", FOLLOW_UP)
    remember("judge decision", decision)
    return {
        "dataset": practice["dataset"], "company": practice["company"], "model": MODEL,
        "resumed_stages": resumed,
        "evidence": citations, "openings": list(openings.values()), "replies": list(replies.values()),
        "judge": {
            "emphasis": emphasis,
            "thesis": f"{citations[revenue_id]['quote']} {citations[profit_id]['quote']} "
                      f"{EMPHASIS[emphasis]} These figures alone do not establish why profit fell.",
            "evidence_ids": [revenue_id, profit_id],
            "strongest_objection": objections[objection_id],
            "what_would_change_the_view": FOLLOW_UP[follow_up],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_key_option(parser)
    parser.add_argument("--restart", action="store_true", help="Start over and discard any saved turns.")
    args = parser.parse_args()
    api_key = read_key(parser, args.prompt_key)

    def run():
        if args.restart:
            try:
                CHECKPOINT_PATH.unlink(missing_ok=True)
            except OSError as exc:
                raise ValueError("Could not discard the local debate checkpoint.") from exc
        return run_debate(api_key, progress=lambda stage: print(stage, file=sys.stderr), checkpoint=CHECKPOINT_PATH)

    status = run_cli(run)
    if status == 0:
        try:
            CHECKPOINT_PATH.unlink(missing_ok=True)
        except OSError:
            print("Could not clear the local debate checkpoint.", file=sys.stderr)
    elif CHECKPOINT_PATH.exists():
        print("Rerun the same command without --restart to resume the verified turns.", file=sys.stderr)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
