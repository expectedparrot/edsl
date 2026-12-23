"""Tiny deterministic, untrained neural policy; no EDSL imports or ML dependency.

Replace NeuralPlayer.__call__ with your own inference implementation. The same
callable can stay resident via experiment.run(players={"tiny-network-v1": player}).
The command-line entry point reads one request and writes one response.
"""

import json
import math
import sys
from pathlib import Path


class NeuralPlayer:
    def __init__(self, weights):
        self.weights = weights

    def __call__(self, request):
        count = request["state"]["decisions"]
        answers = {}
        for question in request["observation"]["questions"]:
            name = question["question_name"]
            if name == "acknowledge":
                answers[name] = "Continue"
                continue
            if name != "action" or question["question_options"] != [
                "Opera",
                "Football",
            ]:
                raise ValueError(
                    "This example policy supports the two-action matrix game only"
                )
            # A two-layer network over a bias and the decision index. These
            # illustrative weights are fixed, not learned or claimed optimal.
            inputs = [1.0, float(count)]
            hidden = [
                math.tanh(sum(w * x for w, x in zip(row, inputs)))
                for row in self.weights["hidden"]
            ]
            scores = [
                sum(w * x for w, x in zip(row, hidden))
                for row in self.weights["output"]
            ]
            action = max(range(len(scores)), key=lambda i: (scores[i], -i))
            answers[name] = question["question_options"][action]
            count += 1
        return {"answers": answers, "state": {"decisions": count}}


if __name__ == "__main__":
    request = json.load(sys.stdin)
    weights = json.loads(Path(request["config"]["weights"]).read_text())
    print(json.dumps(NeuralPlayer(weights)(request), allow_nan=False))
