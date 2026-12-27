"""A shared task list followed by open discussion and threaded replies."""

from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    append,
    arg,
    choose,
    constant,
    current_value,
    expr,
    field,
    filter_items,
    local,
    map_sequence,
    put,
    record,
    require,
    state_field,
    when,
)

NEW_THREAD = "New thread"


def build_machine(tasks):
    """Each task is claimed with its opening post. Replies inherit its topic."""
    if isinstance(tasks, str):
        raise ValueError("Provide a collection of tasks")
    tasks = list(tasks)
    if (
        not tasks
        or any(
            not isinstance(t, str)
            or not t.strip()
            or t == NEW_THREAD
            or t.startswith("Post ")
            for t in tasks
        )
        or len(set(tasks)) != len(tasks)
    ):
        raise ValueError("Use distinct task names outside 'New thread' and 'Post …'")

    messages, owners = field("messages"), field("owners")
    author, target = arg("author"), arg("target")
    body = arg("body").stripped()
    remaining = filter_items(
        constant("tasks"), item="task", predicate=~owners.contains(local("task"))
    )
    others = filter_items(
        messages, item="m", predicate=local("m").get("author") != current_value("name")
    )
    # A solo traveler can follow up on their own posts.
    visible = choose(others.length() > 0, others, messages)
    ids = map_sequence(visible, item="m", value_expr=local("m").get("id"))
    options = choose(remaining.length() > 0, remaining, ids.appended(NEW_THREAD))
    claim = constant("tasks").contains(target)
    parent = filter_items(
        messages, item="m", predicate=local("m").get("id") == target
    ).first({})
    text = StateType.text()
    turn = StateType.integer(minimum=1)
    message = StateType.record(
        {
            "id": text,
            "author": text,
            "round": turn,
            "body": text,
            "topic": text,
            "reply_to": StateType.optional(text),
        }
    )
    return Machine(
        name="MessageBoard",
        constants={"tasks": tasks},
        fields={
            "messages": state_field(StateType.sequence(message), []),
            "owners": state_field(StateType.map(StateType.choice(tasks), text), {}),
        },
        commands={
            "post": Command(
                inputs={"author": text, "round": turn, "target": text, "body": text},
                effects=(
                    require(author.stripped().length() > 0, code="missing_author"),
                    require(body.length() > 0, code="empty_post"),
                    require(options.contains(target), code="unavailable_target"),
                    when(claim, put("owners", target, author, once=True)),
                    append(
                        "messages",
                        record(
                            id=expr("concat", "Post ", messages.length() + 1),
                            author=author,
                            round=arg("round"),
                            body=body,
                            topic=choose(claim, target, parent.get("topic", "General")),
                            reply_to=parent.get("id"),
                        ),
                    ),
                ),
            )
        },
        view={
            "messages": messages,
            "owners": owners,
            "options": options,
            "remaining": remaining,
        },
    )
