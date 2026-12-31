"""Data-bound participant guidance for sequential matrix games."""

from hashlib import sha256


def validate_experience(experiment, config):
    from .matrix_presentation import _binding

    spec = config.get("experience")
    if spec is None:
        return
    if spec != experiment.metadata.get("matrix_experience"):
        raise ValueError("Matrix experience must be declared in the experiment")
    if (
        not isinstance(spec, dict)
        or set(spec) != {"introduction", "rounds"}
        or not isinstance(spec["introduction"], list)
        or not spec["introduction"]
        or not all(isinstance(s, str) and s.strip() for s in spec["introduction"])
        or not isinstance(spec["rounds"], list)
        or not spec["rounds"]
    ):
        raise ValueError("Invalid matrix experience")
    seen = set()
    for r in spec["rounds"]:
        if not isinstance(r, dict) or set(r) != {
            "commit",
            "reply",
            "feedback",
            "message",
        }:
            raise ValueError(
                "Matrix rounds require commit, reply, feedback and message"
            )
        if any(not isinstance(v, str) for v in r.values()):
            raise ValueError("Matrix round bindings must be strings")
        if any(r[k] in seen for k in ("commit", "reply", "feedback")):
            raise ValueError("Matrix round steps must be unique")
        seen.update(r[k] for k in ("commit", "reply", "feedback"))
        first, reply = (experiment.workflow.step(r[k]) for k in ("commit", "reply"))
        feedback = config.get("feedback", {}).get(r["feedback"], {})
        if (
            r["commit"] not in config["steps"]
            or r["reply"] not in config["steps"]
            or r["commit"] not in reply.after
            or feedback.get("decision_step") != r["reply"]
        ):
            raise ValueError(
                "Matrix experience requires sequential decision dependencies"
            )
        bindings = [
            _binding(experiment, r[k], config["steps"][r[k]])
            for k in ("commit", "reply")
        ]
        if bindings[0][1:] != bindings[1][1:]:
            raise ValueError("Matrix round decisions must share one payoff expression")
        if any(
            sum(s.assignee.matches(a.traits) for a in experiment.agents) != 1
            for s in (first, reply)
        ):
            raise ValueError("Sequential matrix decisions require one player per step")
        if not any(
            q.question_name == r["message"] and q.question_type == "free_text"
            for q in first.survey.questions
        ):
            raise ValueError("Matrix message must bind a free-text question")
        # Feedback validation already checks both sources' output visibility.
        # Require this exact source pair, not an unrelated step in the same group.
        from .matrix_presentation import _sources

        if _sources(bindings[0][1].args[0]) != [r["commit"], r["reply"]]:
            raise ValueError("Matrix round sources must match commit and reply")


def attach_experience(runtime, result):
    spec = runtime.presentation.get("experience")
    if spec is None:
        return
    person = result["participant"]
    agent = runtime.agents[person]
    rounds = [
        r
        for r in spec["rounds"]
        if runtime.experiment.workflow.step(r["feedback"]).assignee.matches(
            agent.traits
        )
    ]
    if not rounds:
        return
    rows = {
        (i["step_name"], i["participant_id"]): i
        for i in runtime.store.items(runtime.instance_id)
    }
    guide = {
        "key": sha256(runtime.tokens.get(person, person).encode()).hexdigest(),
        "introduction": spec["introduction"],
        "total_rounds": len(rounds),
    }
    first = runtime.experiment.workflow.step(rounds[0]["commit"])
    reply = runtime.experiment.workflow.step(rounds[0]["reply"])
    is_leader = first.assignee.matches(agent.traits)
    other = next(
        a
        for a in runtime.agents.values()
        if (reply if is_leader else first).assignee.matches(a.traits)
    )
    guide["role"] = "Player 1" if is_leader else "Player 2"
    guide["partner"] = (
        "an AI player"
        if runtime.experiment.execution_plan.resolve(other.traits).kind == "llm"
        else "another participant"
    )
    result["game_guide"] = guide
    if result["status"] != "running":
        return
    for number, r in enumerate(rounds, 1):
        feedback_rows = [i for (step, _), i in rows.items() if step == r["feedback"]]
        if feedback_rows and all(i["status"] == "completed" for i in feedback_rows):
            continue
        first = runtime.experiment.workflow.step(r["commit"])
        leader = next(
            a.name for a in runtime.agents.values() if first.assignee.matches(a.traits)
        )
        is_leader = person == leader
        active = {i["step"] for i in result["items"]}
        own_feedback = rows.get((r["feedback"], person))
        committed = rows.get((r["commit"], leader))
        experience = {
            "round": number,
            "total_rounds": len(rounds),
            "role": "Player 1" if is_leader else "Player 2",
        }
        result["game_experience"] = experience
        if r["feedback"] in active:
            experience["status"] = "Round complete"
        elif own_feedback and own_feedback["status"] == "completed":
            experience.update(
                status="Waiting for the other player to continue",
                waiting="Your result acknowledgement is saved. The next round starts when both players continue.",
            )
        elif (r["commit"] if is_leader else r["reply"]) in active:
            experience["status"] = "Your turn"
        elif is_leader and committed and committed["status"] == "completed":
            experience.update(
                status="Choice and message saved",
                waiting="Waiting for Player 2 to choose. Your choice is final, and your message is available to them.",
            )
        else:
            experience.update(
                status="Waiting for Player 1 to commit",
                waiting="Player 1 chooses first. Their committed choice and message will appear here before you decide.",
            )
        # The leader can always see their own committed answer. The follower
        # receives it only with a released, frozen reply render; never early.
        if (
            committed
            and committed["status"] == "completed"
            and (is_leader or r["reply"] in active)
        ):
            answers = runtime.store.item_answers(committed["id"])
            if answers:
                question = runtime.presentation["steps"][r["commit"]]["question"]
                experience["commitment"] = {
                    "own": is_leader,
                    "choice": answers[question],
                    "message": answers[r["message"]],
                }
        return
