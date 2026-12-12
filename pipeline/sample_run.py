"""Write a hand-scripted SAMPLE deliberation and SAMPLE run metrics for the web demo.

This is a stand-in until the simulation engine exists. It uses the real seated
jury from web/public/data/jury.json, but every line of dialogue, every shift and
every metric below is written by hand. Files are tagged "source": "sample" and
the UI shows that tag; when the engine writes runs with "source": "engine" the
tag goes away.

The file format is the contract the engine should write:

    run.events[]  each event carries the full 12-seat leaning vector after it
                  (−100 certain not guilty … +100 certain guilty of murder 2)

    uv run python -m pipeline.sample_run
"""

from __future__ import annotations

import json

from pipeline.config import ROOT

DATA = ROOT / "web" / "public" / "data"

# kind, who, text, cites, {seat: delta}
SCRIPT: list[tuple] = [
    ("phase", None, "Opening statements", [], {}),
    ("argument", "P2", None, ["E5", "E6", "E10", "E11"],
     {1: 4, 2: 20, 3: 8, 4: 2, 5: 5, 6: 6, 7: 8, 8: 6, 9: 6, 10: 5, 11: 10, 12: 6}),
    ("argument", "P1", None, ["E2", "F1"],
     {1: 2, 2: 3, 3: 6, 5: 12, 8: 6, 9: 14, 10: 10, 11: 5, 12: 4}),
    ("argument", "D1", None, ["W8", "W9", "F5"],
     {1: -10, 2: -4, 3: -8, 4: -12, 5: -4, 6: -1, 7: -14, 8: -2, 9: -10, 10: -3, 11: -6, 12: -3}),
    ("argument", "D2", None, ["F1"],
     {1: -6, 2: -4, 3: -3, 4: -8, 5: 2, 6: 2, 7: -3, 8: 1, 9: -6, 11: -4}),
    ("argument", "P4", None, ["E9", "W5"],
     {1: -4, 2: -3, 3: 2, 4: -6, 5: 3, 6: 5, 7: 4, 8: 6, 9: 2, 10: 4, 11: 3, 12: 8}),
    ("phase", None, "Deliberation", [], {}),
    ("turn", 5, "Let's start where the instructions start. It comes down to whether it was reasonable for him to think "
               "someone was forcing their way in. The door was deadbolted and there isn't a scratch on it. "
               "That's what I keep coming back to.", ["P1", "E2"], {9: 3}),
    ("turn", 1, "I've lived out past the county line for sixty years. At two in the morning nobody knocks. "
               "Pounding on your door in a blizzard, you don't stop to think about scratches.", ["D1"], {4: -3, 2: -2}),
    ("turn", 6, "I work nights at the plant. If my car went in the ditch out there, I'd walk to the first light I saw too. "
               "He texted 'gonna find a house'. He was looking for help.", ["P2", "E6"], {2: 10, 3: 3, 11: 4}),
    ("turn", 4, "Then why go round to the window first? If I'm asking for help I knock and I wait. "
               "Walking around the house is what the guys who hit those farms in December did.", ["D5", "D4"], {1: -3, 9: -4}),
    ("turn", 11, "Because nobody answered. You check if anyone's awake. The kitchen light was on, "
                "so he went to look. I'd have done the same.", ["F2", "E11"], {9: 3, 12: 2}),
    ("turn", 2, "I keep thinking about my grandson. He drives those gravel roads to Alta. If he went in the ditch and "
               "somebody shot him through a door... I'm not saying Dale's a murderer. But that boy didn't deserve it.",
     ["P2"], {2: 24, 1: 5, 3: 4}),
    ("turn", 7, "I live alone too. Since my husband passed I sleep with the hall light on, so I understand being scared. "
               "But scared isn't the same thing as reasonable.", ["D1", "P5"], {7: 6, 9: 4, 2: 4}),
    ("turn", 3, "He called 911 and he warned him, I'll give him that. Deputies were on the way. "
               "If he'd stayed back from that door for twenty minutes, that boy is alive.", ["D3", "P5"], {3: 14, 4: 3, 2: 4}),
    ("turn", 4, "Twenty minutes is a long time when someone's trying your knob. The law says he doesn't have to "
               "wait and find out.", ["D8", "D2"], {1: -2, 11: -3}),
    ("turn", 10, "We don't know anyone tried the knob. That's only his word. The marks on the knob are from gloves, "
                "and Mateo had work gloves on because it was four degrees out.", ["F1", "E2", "E5"], {9: 6, 4: 4}),
    ("turn", 12, "And he never turned on a light. Not one. He had time to call and time to shout, "
                "but not to look out the window.", ["P3"], {5: 8, 8: 3}),
    ("turn", 1, "I don't think it's murder. Murder is when you mean to. That man was terrified, "
               "you can hear it on the tape.", ["D7", "E1"], {6: -12, 12: -10, 8: -6}),
    ("turn", 8, "Maybe not murder. But firing blind through a door at chest height? "
               "That's reckless. That's the manslaughter instruction word for word.", ["P3", "E2"],
     {2: 6, 3: 3, 9: 4, 7: 2}),
    ("turn", 2, "Reckless. Yes. I can say that much.", ["P3"], {2: 8}),
    ("turn", 9, "I was leaning his way when we sat down. I'm at manslaughter now. Fear explains it. "
               "It doesn't excuse firing without looking.", ["P3"], {9: 3}),
    ("turn", 4, "I can't get there. Alone, someone pounding, won't answer when you say you're armed. "
               "I'd have done the same thing.", ["D3", "D1"], {}),
    ("turn", 1, "I'm with Wayne.", [], {}),
    ("phase", None, "Vote", [], {}),
]

VOTES = {1: "C", 2: "B", 3: "B", 4: "C", 5: "B", 6: "B", 7: "B", 8: "B", 9: "B", 10: "B", 11: "B", 12: "B"}

ARG_TITLES = {
    "P1": "The locked door", "P2": "A stranded kid asking for help", "P3": "He never looked",
    "P4": "He said he would do it", "P5": "Help was coming", "P6": "“Please... help...”",
    "P7": "He grew up here", "D1": "Alone in the dark", "D2": "The doorknob", "D3": "He warned him",
    "D4": "The break-ins were real", "D5": "Circling the house", "D6": "Nobody can say what was said",
    "D7": "Coffee talk isn't intent", "D8": "No duty to retreat at home",
}

# SAMPLE aggregate metrics, written by hand to show the dashboard shape.
METRICS = {
    "source": "sample",
    "juries_simulated": 1000,
    "parallel_workers": 64,
    "wall_clock_minutes": 22,
    "deliberation_turns": 38417,
    "juror_agents": 12000,
    "arguments_scripted": 15,
    "arguments_surfaced_by_jurors": 212,
    "cost_usd_total": 410,
    "outcomes": [
        {"id": "hung", "label": "Hung jury", "pct": 41},
        {"id": "B", "label": "Involuntary manslaughter", "pct": 37},
        {"id": "C", "label": "Not guilty", "pct": 17},
        {"id": "A", "label": "Murder 2nd degree", "pct": 5},
    ],
    # mean leaning shift after the argument, overall and by community
    "argument_impact": [
        {"id": "P1", "all": 9.8, "rural": 6.1, "town": 13.4},
        {"id": "P2", "all": 8.1, "rural": 7.9, "town": 8.3},
        {"id": "P3", "all": 6.0, "rural": 4.2, "town": 7.8},
        {"id": "P5", "all": 5.2, "rural": 3.9, "town": 6.5},
        {"id": "P7", "all": 4.0, "rural": 0.8, "town": 7.2},
        {"id": "P6", "all": 3.4, "rural": 1.9, "town": 4.9},
        {"id": "P4", "all": 1.2, "rural": -4.6, "town": 7.0},
        {"id": "D6", "all": -2.7, "rural": -3.5, "town": -1.9},
        {"id": "D7", "all": -3.1, "rural": -5.0, "town": -1.2},
        {"id": "D4", "all": -4.9, "rural": -8.2, "town": -1.6},
        {"id": "D5", "all": -5.5, "rural": -7.1, "town": -3.9},
        {"id": "D3", "all": -5.8, "rural": -6.9, "town": -4.7},
        {"id": "D2", "all": -6.4, "rural": -8.8, "town": -4.0},
        {"id": "D8", "all": -6.8, "rural": -10.3, "town": -3.3},
        {"id": "D1", "all": -9.1, "rural": -11.0, "town": -7.2},
    ],
    "findings": [
        {"title": "P2 crosses the line", "body": "The stranded-kid argument moves rural jurors over 60 almost as much as town jurors. It is the prosecution's only argument that does."},
        {"title": "P4 backfires out of town", "body": "“He said he would do it” pulls rural jurors toward the defense. They hear coffee talk, not intent."},
        {"title": "Manslaughter is the landing zone", "body": "Juries that reach a verdict settle on involuntary manslaughter more than twice as often as on murder."},
    ],
}


def main() -> None:
    metrics = DATA / "metrics.json"
    if metrics.exists() and json.loads(metrics.read_text()).get("source") == "engine":
        raise SystemExit("web/public/data holds real engine results; pipeline.results_export writes them. Not overwriting.")
    jury = json.loads((DATA / "jury.json").read_text())
    lean = {j["seat"]: j["gut_leaning"] for j in jury["jurors"]}
    names = {j["seat"]: j["name"] for j in jury["jurors"]}

    def snapshot() -> list[int]:
        return [max(-100, min(100, lean[s])) for s in range(1, 13)]

    events = [{"i": 0, "kind": "phase", "label": "Gut reaction",
               "text": "Each juror reads the neutral case packet.", "leanings": snapshot()}]
    for kind, who, text, cites, deltas in SCRIPT:
        for seat, d in deltas.items():
            lean[seat] += d
        ev: dict = {"i": len(events), "kind": kind, "leanings": snapshot(),
                    "shifts": [{"seat": s, "delta": d} for s, d in deltas.items() if d]}
        if kind == "phase":
            ev["label"] = text
        elif kind == "argument":
            ev.update({"argument": who, "side": "prosecution" if who.startswith("P") else "defense",
                       "title": ARG_TITLES[who], "cites": cites})
        else:
            ev.update({"seat": who, "speaker": names[who], "text": text, "cites": cites})
        events.append(ev)

    events[-1]["votes"] = {str(k): v for k, v in VOTES.items()}
    run = {
        "run_id": "sample-0001",
        "source": "sample",
        "case_id": "night-knock",
        "jury_index": jury["typical_jury_index"],
        "argument_order": [e["argument"] for e in events if e["kind"] == "argument"],
        "outcome": {"verdict": "hung", "split": "10 manslaughter, 2 not guilty"},
        "events": events,
    }
    (DATA / "runs").mkdir(exist_ok=True)
    (DATA / "runs" / "sample-0001.json").write_text(json.dumps(run, indent=1, ensure_ascii=False))
    (DATA / "metrics.json").write_text(json.dumps(METRICS, indent=1, ensure_ascii=False))
    final = events[-1]["leanings"]
    print("final leanings:", dict(zip(range(1, 13), final)))
    print("votes:", VOTES)


if __name__ == "__main__":
    main()
