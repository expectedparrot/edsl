"""Generate one literal free-text answer and moderate before publishing it."""

import copy

from pydantic import BaseModel, ConfigDict, Field

from ..base.data_transfer_models import EDSLResultObjectInput
from .invigilator_thinking import InvigilatorThinking


class Moderation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    source: str = Field(pattern=r"^[A-Za-z_]\w*$")
    fallback: str = Field(min_length=1)
    empty_source: str | None = Field(default=None, pattern=r"^[A-Za-z_]\w*$")

    @property
    def pipe(self):
        return "{{ " + self.source + ".answer | verbatim }}"

    def check_template(self, prompt):
        rest = prompt.replace(self.pipe, "")
        if prompt.count(self.pipe) != 1 or any(t in rest for t in ("{{", "{%", "{#")):
            raise ValueError("Expected one verbatim prior-answer pipe")


async def _flagged(model, text):
    from openai import AsyncOpenAI

    async with AsyncOpenAI(
        api_key=model.api_token, base_url="https://api.openai.com/v1"
    ) as client:
        response = await client.moderations.create(
            input=text, model="omni-moderation-latest"
        )
    (result,) = response.results
    if type(result.flagged) is not bool:
        raise ValueError("Missing moderation decision")
    return result.flagged


class InvigilatorModeratedText(InvigilatorThinking):
    def get_prompts(self):
        from ..prompts import Prompt

        policy = Moderation.model_validate(self.question._thinking_moderation)
        template = self.question.question_text
        policy.check_template(template)
        value = self.current_answers.get(policy.source)
        if value is not None and not isinstance(value, str):
            raise ValueError("Expected a prior text answer")
        if policy.empty_source and policy.empty_source not in self.current_answers:
            raise ValueError("Missing prior answer for moderation")
        return {
            "user_prompt": Prompt(template.replace(policy.pipe, value or "")),
            "system_prompt": Prompt(self.question._system_prompt),
        }

    async def async_answer_question(self):
        from ..caching import Cache

        model = copy.copy(self.question._model)
        if model.model == "text-davinci-003":
            raise ValueError(
                "Retired completion model. Set completion_model before running."
            )
        if self.key_lookup:
            model.set_key_lookup(self.key_lookup)
        policy = Moderation.model_validate(self.question._thinking_moderation)
        prompts = self.get_prompts()
        # Never put the pre-moderation text in a shared cache or an interview result.
        model.remote = False
        cache = Cache()
        cache.coop = None
        try:
            response = await model.async_get_response(
                user_prompt=prompts["user_prompt"].text,
                system_prompt=prompts["system_prompt"].text,
                cache=cache,
                iteration=self.iteration,
                question_type="free_text",
            )
        except Exception:
            raise RuntimeError("Text generation failed") from None
        outputs = response.model_outputs
        answer = error = stop = None
        try:
            (choice,) = outputs.response["choices"]
            reason = choice["finish_reason"]
            stop = (
                reason
                if reason in ("stop", "length", "content_filter", "tool_calls")
                else None
            )
            text = choice["message"]["content"]
            if not isinstance(text, str) or stop != "stop":
                raise ValueError("Missing or incomplete text")
            empty = (
                self.current_answers[policy.empty_source]
                if policy.empty_source
                else text
            )
            # Empty text has no content to moderate. The branch can test a
            # different field, so an empty generation need not trigger fallback.
            flagged = await _flagged(model, text) if text else False
            if type(flagged) is not bool:
                raise ValueError("Missing moderation decision")
            answer = policy.fallback if flagged or empty in ("", None) else text
        except Exception:
            error = RuntimeError("No valid moderated completion")
        self.raw_model_response = {"choices": [{"finish_reason": stop}]}
        return EDSLResultObjectInput(
            answer=answer,
            generated_tokens=answer,
            comment="",
            question_name=self.question.question_name,
            prompts=prompts,
            raw_model_response=self.raw_model_response,
            cached_response=None,
            cache_key=None,
            cache_used=False,
            validated=error is None,
            exception_occurred=error,
            input_tokens=outputs.input_tokens,
            output_tokens=outputs.output_tokens,
            thinking_tokens=outputs.thinking_tokens,
            input_price_per_million_tokens=outputs.input_price_per_million_tokens,
            output_price_per_million_tokens=outputs.output_price_per_million_tokens,
            total_cost=outputs.total_cost,
        )
