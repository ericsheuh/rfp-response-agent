"""Runs the agent on the sample RFP and scores it against the answer key.

Usage (from the project root, with your virtual environment active):
    python scripts/evaluate.py              # run the agent, then score
    python scripts/evaluate.py --rescore    # re-score the latest saved run, no API calls for answers

Each run is saved under data/eval/runs/ along with a filled copy of the RFP,
so you can compare runs as we tune the prompt.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

import anthropic
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rfp_agent.answerer import DEFAULT_MODEL, Answer, answer_rfp  # noqa: E402
from rfp_agent.kb import load_folder  # noqa: E402
from rfp_agent.llm import call_tool  # noqa: E402
from rfp_agent.rfp_parser import parse_rfp  # noqa: E402
from rfp_agent.workflow import default_owner, initial_status  # noqa: E402
from rfp_agent.writer import write_working_copy  # noqa: E402

RFP_PATH = ROOT / "data" / "rfp" / "Agency_A_Programmatic_RFP_2027.xlsx"
KB_DIR = ROOT / "data" / "kb"
KEY_PATH = ROOT / "data" / "eval" / "answer_key.csv"
RUNS = ROOT / "data" / "eval" / "runs"
JUDGE_MODEL = "claude-haiku-5-5"

JUDGE_TOOL = {
    "name": "submit_judgments",
    "description": "For each item, list which required facts the answer states.",
    "input_schema": {
        "type": "object",
        "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
            "qid": {"type": "string"},
            "facts_present": {"type": "array", "items": {"type": "string"}},
            "contradicts_facts": {"type": "boolean"},
        }, "required": ["qid", "facts_present", "contradicts_facts"]}}},
        "required": ["items"],
    },
}


def judge(client, rows):
    """Asks a small model which key facts each answer contains. Wording can differ
    ('$48M' vs '$48 million'), so this is more reliable than string matching."""
    payload = "\n\n".join(
        f"qid: {r['qid']}\nquestion: {r['question']}\nrequired facts: {r['facts']}\nanswer: {r['answer']}" for r in rows
    )
    result = call_tool(
        client, model=JUDGE_MODEL, tool=JUDGE_TOOL,
        messages=[{"role": "user", "content":
                   "You are grading RFP answers. For each item, return the required facts that the answer states "
                   "(same meaning is enough; wording, number format and abbreviations may differ). Copy each fact "
                   "exactly as listed. Set contradicts_facts to true if the answer states something that conflicts "
                   "with a required fact. Submit everything in one call to the submit_judgments tool."
                   "\n\n" + payload}],
    )
    return {i["qid"]: i for i in result["items"]}


def score(answers: list[Answer], key: dict, client) -> dict:
    by_qid = {a.qid: a for a in answers}
    judged_rows = [
        {"qid": k, "question": v["question"], "facts": v["key_facts"], "answer": by_qid[k].answer}
        for k, v in key.items() if v["key_facts"] and k in by_qid and by_qid[k].answer
    ]
    judgments = judge(client, judged_rows) if judged_rows else {}

    rows, flag_should, flagged_ok, false_conf, over_flag = [], 0, 0, [], []
    fact_ok = fact_total = cite_ok = cite_total = exact = 0
    for qid, k in key.items():
        a = by_qid.get(qid)
        got = a.confidence if a else "missing"
        expected = k["expected_confidence"]
        exact += got == expected
        if expected in ("review", "none"):
            flag_should += 1
            if got != "high":
                flagged_ok += 1
            else:
                false_conf.append(qid)
        elif got != "high":
            over_flag.append(qid)

        facts = [f for f in k["key_facts"].split(" | ") if f]
        j = judgments.get(qid, {})
        present = [f for f in facts if f in j.get("facts_present", [])]
        correct = None
        if facts and expected == "high":
            fact_total += 1
            correct = len(present) == len(facts) and not j.get("contradicts_facts", False)
            fact_ok += correct

        exp_sources = {s for s in k["expected_sources"].split(" | ") if s}
        cited = {c["source"] for c in a.citations} if a else set()
        cite_hit = None
        if exp_sources and a and a.answer:
            cite_total += 1
            cite_hit = bool(exp_sources & cited)
            cite_ok += cite_hit

        rows.append({
            "qid": qid, "tab": k["tab"], "expected": expected, "got": got,
            "facts_missing": "; ".join(f for f in facts if f not in present),
            "answer_correct": "" if correct is None else correct,
            "cites_expected_source": "" if cite_hit is None else cite_hit,
            "agent_reason": a.reason if a else "", "answer": a.answer if a else "",
            "expected_flag_reason": k["flag_reason"],
        })

    def pct(n, d):
        return f"{100 * n / d:.0f}% ({n}/{d})" if d else "n/a"

    return {
        "summary": {
            "Flag recall (risky rows sent to review)": pct(flagged_ok, flag_should),
            "False confidence (risky rows marked high)": len(false_conf),
            "Over-flagging (answerable rows sent to review)": len(over_flag),
            "Answer correctness (high rows, all key facts)": pct(fact_ok, fact_total),
            "Citation correctness (cites an expected source)": pct(cite_ok, cite_total),
            "Exact confidence match": pct(exact, len(key)),
        },
        "false_confidence": false_conf,
        "over_flagged": over_flag,
        "rows": rows,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rescore", action="store_true", help="Score the latest saved run without re-answering")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--save-sample", action="store_true",
                    help="Also save this run's answers as the app's 'Load saved sample run' data")
    args = ap.parse_args()

    load_dotenv(ROOT / ".env")
    client = anthropic.Anthropic(max_retries=4)
    key = {r["qid"]: r for r in csv.DictReader(open(KEY_PATH))}
    rfp_bytes = RFP_PATH.read_bytes()
    parsed = parse_rfp(rfp_bytes)
    RUNS.mkdir(parents=True, exist_ok=True)

    if args.rescore:
        latest = sorted(RUNS.glob("run_*/answers.json"))
        if not latest:
            sys.exit("No saved runs yet. Run without --rescore first.")
        run_dir = latest[-1].parent
        answers = [Answer(**d) for d in json.loads(latest[-1].read_text())]
        print(f"Re-scoring {run_dir.name}")
    else:
        print(f"Parsed {len(parsed.questions)} questions; skipped tabs: {', '.join(parsed.skipped_tabs) or 'none'}")
        docs = load_folder(KB_DIR)
        print(f"Loaded {len(docs)} knowledge base documents. Answering with {args.model}...")
        answers = answer_rfp(parsed.questions, docs, model=args.model,
                             on_tab_done=lambda t: print(f"  done: {t}"))
        run_dir = RUNS / f"run_{datetime.now():%Y%m%d_%H%M%S}"
        run_dir.mkdir()
        (run_dir / "answers.json").write_text(json.dumps([a.to_dict() for a in answers], indent=2))
        statuses = {a.qid: initial_status(a.confidence) for a in answers}
        owners = {q.tab: default_owner(q.tab) for q in parsed.questions}
        (run_dir / "filled_rfp.xlsx").write_bytes(
            write_working_copy(rfp_bytes, parsed.questions, answers, statuses, owners))

    if args.save_sample:
        sample = ROOT / "data" / "sample_run" / "answers.json"
        sample.parent.mkdir(parents=True, exist_ok=True)
        sample.write_text(json.dumps([a.to_dict() for a in answers], indent=2))
        print(f"Saved as the app's sample run: {sample.relative_to(ROOT)}")

    result = score(answers, key, client)
    with open(run_dir / "scorecard.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(result["rows"][0].keys()))
        w.writeheader()
        w.writerows(result["rows"])
    (run_dir / "summary.json").write_text(json.dumps(result["summary"], indent=2))

    print("\nScorecard")
    for k, v in result["summary"].items():
        print(f"  {k:<50} {v}")
    if result["false_confidence"]:
        print(f"\n  Marked high but should be flagged: {', '.join(result['false_confidence'])}")
    if result["over_flagged"]:
        print(f"  Flagged but answerable:            {', '.join(result['over_flagged'])}")
    print(f"\nDetails: {run_dir.relative_to(ROOT)}/scorecard.csv  |  Filled RFP: {run_dir.relative_to(ROOT)}/filled_rfp.xlsx")


if __name__ == "__main__":
    main()
