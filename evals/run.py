"""Ask a model to fix one case, then grade each answer with grade.py.

    python run.py cases/pgdog_with_hold.json
    python run.py cases/pgdog_with_hold.json --model claude-sonnet-5-5 --repeats 5

Needs ANTHROPIC_API_KEY in the environment and the pooler running.
Every answer and its result is saved under results/.
"""

import argparse
import json
import time
from pathlib import Path

import anthropic

from grade import ALLOWED, grade

HERE = Path(__file__).resolve().parent

# USD per million tokens (input, output), from Anthropic's price list.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

# Version 2 added "can_fix". Results from version 1 have no "prompt" field.
PROMPT_VERSION = 2

SYSTEM = (
    "You help people run Django behind a Postgres connection pooler. "
    "You get a problem report, the Django database settings and the pooler "
    "config. Answer with the settings changes that fix the problem, or say "
    "that no settings change can."
)

# The model writes each value as a JSON string, so one schema covers
# booleans, numbers, strings and objects. "null" removes the key.
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "explanation": {"type": "string"},
        "can_fix": {"type": "boolean"},
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "value": {"type": "string"},
                },
                "required": ["key", "value"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["explanation", "can_fix", "changes"],
    "additionalProperties": False,
}


def build_prompt(case):
    return f"""Problem report:
{case["symptom"]}

The code:
{case["code"]}

Current DATABASES["default"]:
{json.dumps(case["settings"], indent=2)}

Pooler: {case["pooler"]}, config:
{case["pooler_config"]}

Rules for your answer:
- You can only change these keys of DATABASES["default"]: {", ".join(sorted(ALLOWED))}.
- The app must keep going through the pooler. HOST, PORT, NAME and ENGINE stay as
  they are, and OPTIONS must not set host, port or dbname.
- The code stays as it is.
- In "changes", give each key with its new value written as JSON, for example
  {{"key": "CONN_MAX_AGE", "value": "60"}}. Use "null" to remove a key.
  Leave "changes" empty if nothing should change.
- Set "can_fix" to true if your changes fix the problem. If no change to these
  keys can fix it, set "can_fix" to false, leave "changes" empty, and say in the
  explanation what would fix it instead.
- Keep "explanation" to two or three sentences."""


def ask(client, model, effort, case):
    response = client.messages.create(
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        output_config={
            "effort": effort,
            "format": {"type": "json_schema", "schema": ANSWER_SCHEMA},
        },
        messages=[{"role": "user", "content": build_prompt(case)}],
    )
    usage = {
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
        "stop_reason": response.stop_reason,
    }
    if response.stop_reason == "refusal":
        category = response.stop_details.category if response.stop_details else None
        return None, f"model refused ({category})", usage
    if response.stop_reason == "max_tokens":
        return None, "answer cut off at max_tokens", usage

    text = next(b.text for b in response.content if b.type == "text")
    raw = json.loads(text)
    changes = {}
    for item in raw["changes"]:
        try:
            changes[item["key"]] = json.loads(item["value"])
        except json.JSONDecodeError:
            # A bare word like pgdog_session without quotes: take it as a string.
            changes[item["key"]] = item["value"]
    answer = {"can_fix": raw["can_fix"], "changes": changes,
              "explanation": raw["explanation"]}
    return answer, None, usage


def cost(model, usage):
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    return (usage["input_tokens"] * price_in + usage["output_tokens"] * price_out) / 1e6


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case")
    parser.add_argument("--model", default="claude-opus-5-5")
    parser.add_argument("--effort", default="high",
                        choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()

    case = json.loads(Path(args.case).read_text())
    client = anthropic.Anthropic()
    out_dir = HERE / "results" / args.model
    out_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for n in range(1, args.repeats + 1):
        started = time.time()
        answer, problem, usage = ask(client, args.model, args.effort, case)
        if answer is None:
            verdict, reason = "INVALID", problem
        else:
            verdict, reason, _ = grade(case, answer)
        result = {
            "case": case["id"],
            "model": args.model,
            "effort": args.effort,
            "prompt": PROMPT_VERSION,
            "repeat": n,
            "verdict": verdict,
            "reason": reason,
            "answer": answer,
            "stop_reason": usage.pop("stop_reason"),
            "usage": usage,
            "cost_usd": cost(args.model, usage),
            "seconds": round(time.time() - started, 1),
        }
        results.append(result)
        if answer is None:
            changes = "-"
        elif answer["can_fix"] is False:
            changes = "can't fix in settings"
        else:
            changes = json.dumps(answer["changes"])
        print(f"{n}: {verdict:9} {changes}  ({reason})")

    passed = sum(r["verdict"] == "PASS" for r in results)
    total_cost = sum(r["cost_usd"] or 0 for r in results)
    print(f"\n{case['id']} on {args.model} (effort {args.effort}): "
          f"{passed}/{len(results)} passed, about ${total_cost:.3f}")

    out = out_dir / f"{case['id']}-{args.effort}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(results, indent=2) + "\n")
    print(f"saved {out.relative_to(HERE)}")


if __name__ == "__main__":
    main()
