"""Render workflow-authored templates once; substituted participant data is literal."""

from edsl.questions.question_base_gen_mixin import TemplateRenderer


class WorkflowTemplateRenderer(TemplateRenderer):
    def render_string(self, value, replacement_dict, exception_class=Exception):
        if not isinstance(value, str):
            return value
        return self.jinja_env.from_string(value).render(replacement_dict)
