"""Native MCP form controls shared by terminal adapters."""

if __package__:
    from . import forms
else:
    import forms


async def native_form(elicit, message, schema, *, boolean_checkboxes=False):
    """Use native answers directly; put navigation behind form dismissal."""
    properties = schema["properties"]
    if "navigation" not in properties:
        return await elicit(message, schema)  # Final review / cancellation.
    answer = properties["answer"]
    translated = {"type": "object", "properties": {"answer": answer}}
    options = answer.get("items", {}).get("enum", [])
    keys = [f"answer_{index:04d}" for index in range(len(options))]
    if boolean_checkboxes and answer.get("type") == "array":
        translated["properties"] = {
            key: {
                "type": "boolean",
                "title": label,
                "description": f"Include this option: {label}",
            }
            for key, label in zip(keys, options)
        }
        message += (
            "\n"
            + answer.get("description", "")
            + "\nFor each option choose True to include it or False to exclude it."
        )
    while True:
        result = await elicit(message, translated)
        if result.get("action") == "cancel":
            # Keep navigation off the normal answer path. Escape opens actions;
            # dismissing this menu pauses without submitting the current answer.
            action = await elicit(
                "Survey actions",
                forms.action_schema(
                    [
                        "Pause for later",
                        "Skip this question",
                        "Cancel survey",
                        "Back to question",
                    ]
                ),
            )
            if action.get("action") != "accept":
                return action
            choice = (action.get("content") or {}).get("action")
            if choice == "Back to question":
                continue
            if choice not in {"Pause for later", "Skip this question", "Cancel survey"}:
                return {"action": "cancel"}
            return {"action": "accept", "content": {"navigation": choice}}
        if result.get("action") != "accept":
            return result
        content = result.get("content") or {}
        if not boolean_checkboxes or answer.get("type") != "array":
            return {"action": "accept", "content": {"answer": content.get("answer")}}
        # Never interpret omitted native boolean controls as False.
        value = (
            [label for key, label in zip(keys, options) if content[key]]
            if all(type(content.get(key)) is bool for key in keys)
            else "__missing_checkbox_decisions__"
        )
        return {"action": "accept", "content": {"answer": value}}
