# Let a reader mark words in a passage

A researcher wants to know which occurrence of “very” in “very, very good”
sounds excessive. Give each occurrence its own matrix row. Keep the comma,
spaces and final word as ordinary text. A category can be used more than
once. The neutral option records words the reader left alone.

```python
from edsl import QuestionMatrix, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema

item = QuestionMatrix(
    question_name="reading",
    question_text="Which words sound excessive in ‘very, very good’?",
    question_items=["1: very", "2: very"],
    question_options=["Excessive", "Unmarked"],
    neutral_option="Unmarked", min_non_neutral=0, max_non_neutral=2,
)
survey = Survey([item])
settings = {"questions": {"reading": {
    "optional": True,
    "text_highlight": {
        "parts": [
            {"row": "1: very", "text": "very"}, ", ",
            {"row": "2: very", "text": "very"}, " good",
        ],
        "colors": {"Excessive": {"background": "#ffe18a", "foreground": "#222222"}},
    },
}}}
validate_humanize_schema(survey, settings)
answer = {"1: very": "Unmarked", "2: very": "Excessive"}
assert item._validate_answer({"answer": answer})["answer"] == answer
```

Pass the settings as the Humanize schema. Choose a category and select a
word to mark it. Select the same word again to clear it. Try changing a
category, reopening a saved answer and submitting an empty passage. For a
required highlight, set the minimum to one and remove the optional flag.
Provide contrasting text and background colors for each category.

The survey stores the ratings and the count limits. Humanize supplies the
interactive text, so include the passage in the model prompt as well.
Do not shuffle rows or sample a subset. After a QSF import, check
`data.text_highlights` and `data.archived_text_highlights`. Use `words`
and `categories` to recover the source IDs. Leave an unmarked word blank
when reconstructing the source columns.
