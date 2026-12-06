"""Generate test-local-survey-v2.html with all 26 offline Humanize question controls."""

from edsl import Question, Survey


def library_survey():
    def q(kind, name, text, **kwargs):
        return Question(kind, question_name=name, question_text=text, **kwargs)

    survey = Survey(
        [
            q(
                "multiple_choice",
                "branch",
                "Which library would you like to spend an afternoon in?",
                question_options=["Riverside", "Central", "East End"],
            ),
            q(
                "yes_no",
                "visited",
                "Have you visited the {{ branch.answer }} library before?",
            ),
            q(
                "free_text",
                "first_impression",
                "What do you remember most about your visit?",
            ),
            q(
                "likert_five",
                "welcome",
                "A library should be a place where I can spend time without buying anything.",
            ),
            q(
                "linear_scale",
                "quiet",
                "How important is a quiet place to read?",
                question_options=[1, 2, 3, 4, 5],
                option_labels={1: "Not important", 5: "Very important"},
            ),
            q(
                "checkbox",
                "activities",
                "What would you do during your visit?",
                question_options=[
                    "Read",
                    "Meet a friend",
                    "Use a computer",
                    "Browse the shelves",
                ],
                min_selections=1,
            ),
            q(
                "multiple_choice_with_other",
                "travel",
                "How would you get there?",
                question_options=["Walk", "Cycle", "Take the bus", "Drive"],
            ),
            q(
                "checkbox_with_other",
                "collections",
                "Which collections would you browse?",
                question_options=["Fiction", "Local history", "Music"],
                min_selections=1,
            ),
            q(
                "dropdown",
                "workshop",
                "Which workshop would you try first?",
                question_options=[
                    "Bookbinding",
                    "Creative writing",
                    "Digital photography",
                    "Drawing",
                    "Oral history",
                    "Printmaking",
                ],
            ),
            q(
                "list",
                "wishlist",
                "Which books would you put on a wish list? Enter one title per line.",
                max_list_items=5,
            ),
            q(
                "numerical",
                "visit_minutes",
                "How many minutes would you spend at the library?",
                min_value=1,
                max_value=480,
            ),
            q(
                "numerical_range",
                "ticket",
                "What price range in dollars seems reasonable for a workshop?",
                min_value=0,
                max_value=100,
            ),
            q(
                "rank",
                "priorities",
                "Rank the two improvements you would most like to see.",
                question_options=[
                    "Longer hours",
                    "More seating",
                    "More workshops",
                    "A larger collection",
                ],
                num_selections=2,
            ),
            q(
                "top_k",
                "events",
                "Choose two events for opening weekend.",
                question_options=[
                    "Author reading",
                    "Film night",
                    "Poetry circle",
                    "Music performance",
                ],
                min_selections=2,
                max_selections=2,
            ),
            q(
                "matrix",
                "ratings",
                "How useful would these spaces be to you?",
                question_items=["Reading room", "Recording studio"],
                question_options=["Not useful", "Somewhat useful", "Very useful"],
            ),
            q(
                "checkbox_matrix",
                "schedule",
                "When could you attend each activity?",
                question_items=["Book club", "Workshop"],
                question_options=["Morning", "Afternoon", "Evening"],
                min_selections=1,
            ),
            q(
                "budget",
                "funding",
                "How would you divide $100 of library funding?",
                question_options=["Books", "Events", "Equipment"],
                budget_sum=100,
            ),
            q(
                "demand",
                "passes",
                "How many workshop passes would you buy at each price?",
                prices=[2, 5, 10],
            ),
            q(
                "distribution",
                "attendance",
                "How likely is each level of attendance on opening day?",
                question_options=["A quiet day", "A steady stream", "A full house"],
            ),
            q(
                "dict",
                "book",
                "Suggest a book for the collection.",
                answer_keys=["title", "copies"],
                value_types=["str", "int"],
                value_descriptions=["Book title", "Number of copies"],
            ),
            q(
                "edit",
                "announcement",
                "How would you word the invitation?",
                text_to_edit="Join us at the library for an afternoon of books and conversation.",
            ),
            q("date", "open_date", "Which date would work for opening day?"),
            q(
                "date_time",
                "arrival_time",
                "When would you like your workshop to start?",
            ),
            q(
                "url",
                "website",
                "What website would you recommend for the library’s resource list?",
            ),
            q(
                "email",
                "contact",
                "What example email address should appear on the invitation?",
            ),
            q(
                "survey_message",
                "thanks",
                "Thank you for sharing your ideas for the {{ branch.answer }} library.",
            ),
        ]
    )
    survey.add_skip_rule("first_impression", "{{ visited.answer }} == 'No'")
    return survey


if __name__ == "__main__":
    library_survey().to_offline_html(
        "test-local-survey-v2.html",
        title="An afternoon at the library",
        survey_id="library-question-gallery",
    )
